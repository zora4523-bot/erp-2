"""收银、原单退款和积分兑换。小票只标识来源，库存、成本和钱仍由货单审核处理。"""
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import docs, engine
from .auth import route
from .db import Work
from .rules import ZERO, Stop, cents, spread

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
    walkin = p.get("walkin", p["is_default"])
    if member and walkin:
        raise Stop(422, "散客不能兑换积分，请选择已建档的客户")
    return walkin


async def balance(w: Work, party: int) -> Decimal:
    """有会员流水时只补上未记入该流水的历史小票，避免累计两次。"""
    if await customer(w, party):
        return ZERO
    score = (await engine.wallet_of(w, party))[1] if hasattr(engine, "wallet_of") else ZERO
    return score + await w.db.fetchval(
        """SELECT coalesce(sum(t.points),0) FROM retail_ticket t JOIN doc d ON d.id=t.doc
           WHERE t.party=$1 AND NOT t.native AND d.status='done'""", party)


@route(router, "GET", "/points/{party}")
async def available_points(w: Work, party: int):
    return {"party": party, "points": await balance(w, party)}


async def prior(w, key, kind, mark):
    """先核对归属和请求内容。重试返回第一次结果，不按现有价格或剩余数量再算。"""
    r = await w.db.fetchrow("""SELECT d.id,d.no,d.status,d.warehouse,d.maker,d.salesman,d.paid,t.kind,t.points,t.hash
        FROM doc d LEFT JOIN retail_ticket t ON t.doc=d.id WHERE d.key=$1""", key)
    if not r:
        return None
    w.in_warehouse(r["warehouse"])
    if r["maker"] != w.account or r["kind"] != kind or r["hash"] != mark:
        raise Stop(409, "这个提交编号已经用过，请先核对原单")
    return {k: r[k] for k in ("id", "no", "status", "paid", "points")} | {"repeated": True}


async def record(w, result, party, kind, mark, points, line_points, native):
    if result.get("repeated"):
        raise Stop(409, "这个提交编号已经用过，请核对原单并重试")
    await w.db.execute("""INSERT INTO retail_ticket(company,doc,party,kind,hash,points,line_points,native)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8)""", w.company, result["id"], party, kind, mark, points, line_points, native)
    return result | {"points": points}


@route(router, "POST", "/checkout")
async def checkout(w: Work, body: docs.DocIn):
    w.need("sale.view", "sale.edit")
    if body.type != "sale" or not body.party or body.src or body.fee or body.to_warehouse or body.salesman or getattr(body, "prepared_by", None):
        raise Stop(422, "零售收银请选择客户和仓库，不支持转单、额外费用或代开")
    if any(g.price_type != "retail" for g in body.kits):
        raise Stop(422, "零售收银请使用套餐零售价")
    if any(getattr(x, "warehouse", None) not in (None, body.warehouse) for x in body.lines):
        raise Stop(422, "同一张零售小票请使用同一仓库")
    if any(x.src_line for x in body.lines) or getattr(body, "redeem", 0) or getattr(body, "expenses", None):
        raise Stop(422, "零售收银不支持引用明细、储值抵扣或额外费用")
    await engine.lock_party(w, body.party)
    walkin = await customer(w, body.party)
    mark = docs.digest(body)
    if seen := await prior(w, body.key, "sale", mark):
        return seen
    changes = {"approve": True}
    if "price_level" in docs.DocIn.model_fields:
        changes["price_level"] = "retail"
    result = await docs.create(w, body.model_copy(update=changes))
    d = await w.db.fetchrow("SELECT * FROM doc WHERE id=$1", result["id"])
    if d["total"] != d["paid"] or d["status"] != "done":
        raise Stop(422, "请核对实收金额，零售小票须当场结清")
    lines = await w.db.fetch("SELECT * FROM doc_line WHERE doc=$1 ORDER BY n", result["id"])
    if any(x["base"] <= 0 for x in lines):
        raise Stop(422, "商品数量过小")
    native = "points" in d and hasattr(engine, "wallet_of")
    if native:
        points, shares = d["points"], [x["points"] for x in lines]
    else:
        points = ZERO if walkin else cents(d["paid"] * Decimal(str(w.settings.get("points_rate", 0))))
        shares = spread(points, [x["net"] for x in lines])
    return await record(w, result | {"paid": d["paid"]}, body.party, "sale", mark, points, shares, native)


class ReturnLine(BaseModel):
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
    d = await engine.lock_doc(w, b.src)
    if not docs.mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    ticket = await w.db.fetchrow("SELECT * FROM retail_ticket WHERE doc=$1 AND kind='sale'", b.src)
    if not ticket or d["type"] != "sale" or d["status"] != "done":
        raise Stop(409, "请选择有效的零售小票")
    return d, ticket


async def quote(w, b, d, ticket):
    """按原单每一行的剩余净额和积分分摊。最后一份退清尾差，作废的退货不占份额。"""
    rows = await w.db.fetch("""SELECT l.*,coalesce(r.paid,0) AS refunded,coalesce(r.points,0) AS deducted
        FROM doc_line l LEFT JOIN (
          SELECT c.src_line,sum(c.net) AS paid,-sum(t.line_points[c.n]) AS points FROM doc x
          JOIN doc_line c ON c.doc=x.id JOIN retail_ticket t ON t.doc=x.id
          WHERE x.src=$1 AND x.status='done' AND t.kind='sale_return' GROUP BY c.src_line
        ) r ON r.src_line=l.n WHERE l.doc=$1""", b.src)
    by_number = {x["n"]: x for x in rows}
    lines, values, shares = [], [], []
    for i in b.lines:
        x = by_number.pop(i.src_line, None)
        if not x or i.qty <= 0:
            raise Stop(422, "退货明细不存在、重复或数量不正确")
        unit = Decimal(1).scaleb(-max(6, getattr(w, "qty_digits", 6)))
        base = (i.qty * x["factor"]).quantize(unit, ROUND_HALF_UP)
        left = x["base"] - x["done"]
        if not 0 < base <= left:
            raise Stop(409, f"{x['name']} 超过可退数量或数量过小")
        values.append(cents((x["net"] - x["refunded"]) * base / left))
        original = ticket["line_points"][x["n"] - 1]
        if ticket["native"]:
            # 会员流水以原行已退数量累计舍入，与审核时的扣回规则一致。
            shares.append(cents(original * x["done"] / x["base"]) - cents(original * (x["done"] + base) / x["base"]))
        else:
            shares.append(-cents((original - x["deducted"]) * base / left))
        lines.append(docs.LineIn(product=x["product"], qty=i.qty, price=x["price"], rate=x["rate"],
                                 unit=x["unit"], gift=x["gift"], src_line=x["n"]))
    paid = sum(values, ZERO)
    goods = sum(cents(x.qty * x.price * x.rate / 100) for x in lines)
    body = docs.DocIn(key=b.key, type="sale_return", party=d["party"], src=b.src, lines=lines, warehouse=d["warehouse"],
                      paid=paid, paid_fund=b.paid_fund or d["paid_fund"], discount=max(goods-paid, ZERO),
                      fee=max(paid-goods, ZERO), note=b.note, approve=True)
    if "price_level" in docs.DocIn.model_fields:
        body.price_level = "retail"
    return body, values, shares


@route(router, "POST", "/return/preview")
async def preview_return(w: Work, body: ReturnIn):
    d, ticket = await return_info(w, body)
    b, values, shares = await quote(w, body, d, ticket)
    return {"paid": b.paid, "paid_fund": b.paid_fund, "points": sum(shares), "amounts": values}


@route(router, "POST", "/return")
async def return_sale(w: Work, body: ReturnIn):
    d, ticket = await return_info(w, body)
    mark = docs.digest(body)
    if seen := await prior(w, body.key, "sale_return", mark):
        return seen
    b, values, shares = await quote(w, body, d, ticket)
    if body.paid is not None and b.paid != body.paid:
        raise Stop(409, "应退金额已变化，请重新核对")
    result = await docs.save_new(w, b, retail_refunds=values)
    if ticket["native"]:
        shares = [x["points"] for x in await w.db.fetch("SELECT * FROM doc_line WHERE doc=$1 ORDER BY n", result["id"])]
    return await record(w, result | {"paid": b.paid}, b.party, "sale_return", mark, sum(shares), shares, ticket["native"])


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
    await record(w, result, party, "exchange", mark, -points, [], hasattr(engine, "change_wallet"))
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
    if t["native"] and (do == "approve" or d["status"] == "done"):
        delta = t["points"] if do == "approve" else -t["points"]
        await engine.change_wallet(w, t["party"], d["date"], ZERO, delta, doc=ref, undo=do != "approve", note="积分兑换")
    await w.log({"approve": "审核", "unapprove": "反审核", "void": "作废"}[do] + "积分兑换", d["no"])
    return result
