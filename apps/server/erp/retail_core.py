"""收银、原单退款和积分兑换。小票只标识来源，库存、成本和钱仍由货单审核处理。"""
from decimal import Decimal, ROUND_HALF_UP
from typing import NamedTuple

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import docs, engine
from .auth import route
from .db import Work
from .rules import ZERO, Stop, cents

router = APIRouter(prefix="/api/retail")


async def customer(w: Work, party: int, *, member=False):
    w.need("sale.view")
    p = await w.db.fetchrow("SELECT * FROM party WHERE id=$1 AND kind='customer'", party)
    if not p:
        raise Stop(404, "找不到这个客户")
    if w.warehouses == [] or w.own and p["salesman"] not in (None, w.account):
        raise Stop(403, "这个客户不在你的范围内")
    if not p["active"]:
        raise Stop(409, "客户已停用")
    walkin = p["walkin"]
    if member and walkin:
        raise Stop(422, "散客不能兑换积分，请选择已建档的客户")
    return walkin


async def balance(w: Work, party: int) -> Decimal:
    if await customer(w, party):
        return ZERO
    return (await engine.wallet_of(w, party))[1]


@route(router, "GET", "/points/{party}")
async def available_points(w: Work, party: int):
    return {"party": party, "points": await balance(w, party)}


async def prior(w, key, kind, mark, body=None):
    """先核对归属和请求内容。重试返回第一次结果，不按现有价格或剩余数量再算。"""
    r = await w.db.fetchrow("""SELECT d.id,d.no,d.status,d.warehouse,d.maker,d.salesman,d.paid,t.kind,t.points,t.hash
        FROM doc d LEFT JOIN retail_ticket t ON t.doc=d.id WHERE d.key=$1""", key)
    if not r:
        return None
    w.in_warehouse(r["warehouse"])
    if r["maker"] != w.account or r["kind"] != kind or not docs.same_doc(r["hash"], mark, body):
        raise Stop(409, "这个提交编号已经用过，请先核对原单")
    return {k: r[k] for k in ("id", "no", "status", "paid", "points")} | {"repeated": True}


async def record(w, result, party, kind, mark, points, line_points):
    if result.get("repeated"):
        raise Stop(409, "这个提交编号已经用过，请核对原单并重试")
    await w.db.execute("""INSERT INTO retail_ticket(company,doc,party,kind,hash,points,line_points,native)
        VALUES($1,$2,$3,$4,$5,$6,$7,true)""", w.company, result["id"], party, kind, mark, points, line_points)
    return result | {"points": points}


@route(router, "POST", "/checkout")
async def checkout(w: Work, body: docs.DocIn):
    w.need("sale.view", "sale.edit")
    if body.type != "sale" or not body.party or body.src or body.fee or body.to_warehouse or body.salesman or body.prepared_by:
        raise Stop(422, "零售收银请选择客户和仓库，不支持转单、额外费用或代开")
    if any(g.price_type != "retail" for g in body.kits):
        raise Stop(422, "零售收银请使用套餐零售价")
    if any(x.warehouse not in (None, body.warehouse) for x in body.lines):
        raise Stop(422, "同一张零售小票请使用同一仓库")
    if any(x.src_line for x in body.lines) or body.redeem or body.expenses:
        raise Stop(422, "零售收银不支持引用明细、储值抵扣或额外费用")
    await engine.lock_party(w, body.party)
    await customer(w, body.party)
    mark = docs.digest(body)
    if seen := await prior(w, body.key, "sale", mark, body):
        return seen
    result = await docs.create(w, body.model_copy(update={"approve": True, "price_level": "retail"}))
    d = await w.db.fetchrow("SELECT * FROM doc WHERE id=$1", result["id"])
    if d["total"] != d["paid"] or d["status"] != "done":
        raise Stop(422, "请核对实收金额，零售小票须当场结清")
    lines = await w.db.fetch("SELECT * FROM doc_line WHERE doc=$1 ORDER BY n", result["id"])
    if any(x["base"] <= 0 for x in lines):
        raise Stop(422, "商品数量过小")
    return await record(w, result | {"paid": d["paid"]}, body.party, "sale", mark, d["points"], [x["points"] for x in lines])


class TraceLine(BaseModel):
    """跟踪字段未填写时仍使用旧版的请求摘要。"""
    batch: str = Field("", max_length=80, exclude_if=lambda v: not v)
    serials: docs.Serials = Field(default_factory=list, max_length=1000, exclude_if=lambda v: not v)
    secondary: docs.Qty | None = Field(None, exclude_if=lambda v: v is None)


class ReturnLine(TraceLine):
    src_line: int = Field(ge=1, le=500)
    qty: docs.Qty


class ReturnIn(BaseModel):
    key: docs.Key
    src: int
    lines: list[ReturnLine] = Field(min_length=1, max_length=500)
    paid_fund: int | None = None
    paid: docs.Money | None = None
    note: str = Field(default="", max_length=500)


async def return_info(w, b):
    w.need("sale.view", "sale.edit")
    if w.warehouses == []:
        raise Stop(403, "这个仓库不在你的范围内")
    d = await engine.lock_doc(w, b.src)
    if not docs.mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    ticket = await w.db.fetchval("SELECT 1 FROM retail_ticket WHERE doc=$1 AND kind='sale'", b.src)
    if not ticket or d["type"] != "sale" or d["status"] != "done":
        raise Stop(409, "请选择有效的零售小票")
    return d


class Refund(NamedTuple):
    net: Decimal
    tax: Decimal
    points: Decimal


async def quote(w, b, d):
    """按原单每一行的剩余净额和积分分摊。最后一份退清尾差，作废的退货不占份额。"""
    rows = await w.db.fetch(
        """SELECT n,product,name,unit,qty,base,base AS original_base,done,factor,net,tax,tax_rate,tax_included,
                  points,price,rate,gift,secondary,batches,tracking
           FROM doc_line WHERE doc=$1 AND n=ANY($2)""", b.src, [i.src_line for i in b.lines])
    by_number = {x["n"]: dict(x, serials=x["tracking"].get("serials", [])) for x in rows}
    await engine.remaining_source(w, b.src, by_number)
    lines, refunds = [], []
    unit = Decimal(1).scaleb(-max(6, w.qty_digits))
    for i in b.lines:
        x = by_number.pop(i.src_line, None)
        if not x or i.qty <= 0:
            raise Stop(422, "退货明细不存在、重复或数量不正确")
        left = x["base"]
        raw = i.qty * x["factor"]
        if i.qty == x["qty"]:
            base = x["original_base"]
        elif raw == left:
            base = left
        else:
            if i.qty != round(i.qty, w.qty_digits):
                raise Stop(422, f"退货数量最多 {w.qty_digits} 位小数")
            base = raw.quantize(unit, ROUND_HALF_UP)
        if not 0 < base <= left:
            raise Stop(409, f"{x['name']} 超过可退数量或数量过小")
        whole = base == left
        secondary = i.secondary
        if secondary is None:
            if x["secondary"] and not whole:
                raise Stop(422, f"{x['name']} 请填写本次实退副数量")
            secondary = x["secondary"] if whole else ZERO
        if secondary > x["secondary"] or (whole and secondary != x["secondary"]):
            raise Stop(409, f"{x['name']} 请核对剩余副数量，全部退货须一同退完")
        serials = [v.strip() for v in i.serials] or (x["serials"] if whole else [])
        if x["tracking"].get("serialized") and len(serials) != base:
            raise Stop(422, f"{x['name']} 请按实退数量填写原单串码")
        if len(set(serials)) != len(serials) or not set(serials).issubset(x["serials"]):
            raise Stop(409, f"{x['name']} 串码重复、已退或不属于这张小票")
        batch = i.batch.strip() or x["tracking"].get("batch", "")
        if batch and not any(p["batch"] == batch and Decimal(p["qty"]) >= base for p in x["batches"]):
            raise Stop(409, f"{x['name']} 请核对原批号和可退数量")
        refunds.append(Refund(cents(x["net"] * base / left), cents(x["tax"] * base / left),
                              -cents(x["points"] * base / left)))
        lines.append(docs.LineIn(product=x["product"], qty=i.qty, price=x["price"], rate=x["rate"],
                                 tax_rate=x["tax_rate"], tax_included=x["tax_included"],
                                 serials=serials, secondary=secondary, batch=batch,
                                 unit=x["unit"], gift=x["gift"], src_line=x["n"]))
    paid = sum((r.net for r in refunds), ZERO)
    goods = sum(docs.line_amount(x.qty, x.price, x.rate, x.tax_rate, x.tax_included) for x in lines)
    body = docs.DocIn(key=b.key, type="sale_return", party=d["party"], src=b.src, lines=lines, warehouse=d["warehouse"],
                      paid=paid, paid_fund=b.paid_fund or d["paid_fund"], discount=max(goods-paid, ZERO),
                      fee=max(paid-goods, ZERO), note=b.note, approve=True)
    body.price_level = "retail"
    return body, refunds


@route(router, "POST", "/return/preview")
async def preview_return(w: Work, body: ReturnIn):
    d = await return_info(w, body)
    b, refunds = await quote(w, body, d)
    return {"paid": b.paid, "paid_fund": b.paid_fund, "points": sum(r.points for r in refunds), "amounts": [r.net for r in refunds]}


@route(router, "POST", "/return")
async def return_sale(w: Work, body: ReturnIn):
    d = await return_info(w, body)
    mark = docs.digest(body)
    if seen := await prior(w, body.key, "sale_return", mark):
        return seen
    b, refunds = await quote(w, body, d)
    if body.paid is not None and b.paid != body.paid:
        raise Stop(409, "应退金额已变化，请重新核对")
    result = await docs.save_new(w, b, retail_refunds=refunds)
    shares = [r.points for r in refunds]
    return await record(w, result | {"paid": b.paid}, b.party, "sale_return", mark, sum(shares), shares)


def exchange_access(w):
    w.need("sale.view", "sale.edit", "stock.view", "stock.edit")


async def redeem(w: Work, body: docs.DocIn, party: int, points: Decimal, mark: str):
    """兑换单只出库一次。mark 是包含商品、客户和三种积分的完整请求摘要。"""
    exchange_access(w)
    if body.type != "stock_out" or body.reason != "gift" or body.party or body.src or points <= 0 or points != cents(points):
        raise Stop(422, "兑换须使用赠送出库并收取正数积分")
    await engine.lock_party(w, party)
    await customer(w, party, member=True)
    if seen := await prior(w, body.key, "exchange", mark):
        return seen
    result = await docs.create(w, body.model_copy(update={"approve": False}))
    await record(w, result, party, "exchange", mark, -points, [])
    if body.approve:
        return await change_exchange(w, result["id"], "approve")
    return result | {"points": -points}


async def change_exchange(w: Work, ref: int, do: str):
    exchange_access(w)
    t = await w.db.fetchrow("SELECT * FROM retail_ticket WHERE doc=$1 AND kind='exchange'", ref)
    if not t:
        raise Stop(404, "找不到这张兑换单")
    await engine.lock_party(w, t["party"])
    d = await engine.lock_doc(w, ref)
    if not docs.mine(w, d):
        raise Stop(403, "这张兑换单不是你经手的")
    status = {"approve": "done", "unapprove": "draft", "void": "void"}.get(do)
    if status is None:
        raise Stop(422, "仅支持审核、反审核与作废")
    if do == "approve":
        if not docs.may_approve(w, "stock_out"):
            w.need("stock.approve")
    elif d["status"] == "done":
        w.need("stock.approve")
    result = {"id": ref, "no": d["no"], "status": status, "points": t["points"]}
    if d["status"] == status:
        return result | {"repeated": True}
    if d["status"] == "void":
        raise Stop(409, "兑换单已作废")
    if do == "approve":
        await customer(w, t["party"], member=True)
        if await balance(w, t["party"]) < -t["points"]:
            raise Stop(409, "可用积分不足")
        await engine.approve(w, ref)
    elif do == "unapprove":
        await engine.unapprove(w, ref)
    else:
        await engine.void_doc(w, ref)
    if do == "approve" or d["status"] == "done":
        delta = t["points"] if do == "approve" else -t["points"]
        await engine.change_wallet(w, t["party"], d["date"], ZERO, delta, doc=ref, undo=do != "approve", note="积分兑换")
    await w.log({"approve": "审核", "unapprove": "反审核", "void": "作废"}[do] + "积分兑换", d["no"])
    return result
