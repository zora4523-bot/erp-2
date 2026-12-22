"""资金接口：收款、付款、退款、日常收支、账户互转、核销、往来对账。"""
import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from . import engine
from .auth import route
from .catalog import Page, Size, opening_of, party_mine, words
from .db import Args, Work
from .docs import Key, Money, again, digest
from .docs import mine as mine_doc
from .report_scope import DOC_HANDLERS, MEMBERS, person_filter
from .rules import CASHES, CENT, DOCS, ZERO, Stop

router = APIRouter(prefix="/api")


class FundPart(BaseModel):
    fund: int
    amount: Money


class AllocPart(BaseModel):
    doc: int
    amount: Money


class CashIn(BaseModel):
    key: Key
    type: str
    date: dt.date | None = None
    party: int | None = None
    item: int | None = None
    funds: list[FundPart] = Field(default=[], max_length=10)
    discount: Money = ZERO
    allocs: list[AllocPart] = Field(default=[], max_length=500)
    newest: bool = False
    quick: bool = False
    auto: bool = False                # 自动从最早的单开始核销
    note: str = Field(default="", max_length=500)


def cash_gate(w: Work, type: str):
    """付给供应商的钱能推出进价，没有成本权限的人不能碰。"""
    if CASHES[type].party == "supplier" or type in ("sale_fee","purchase_fee"):
        w.need_cost()


async def validate(w, body):
    k = CASHES[body.type]
    day = body.date or w.today
    if day > w.today + dt.timedelta(days=1):
        raise Stop(422, "日期不能是将来")
    if body.quick and body.type not in ("receive", "pay"):
        raise Stop(422, "便捷收付只支持收款、付款")
    if body.auto and body.allocs:
        raise Stop(422, "请选择自动核销或手动分配")
    if any(p.amount <= 0 for p in [*body.funds, *body.allocs]):
        raise Stop(422, "账户和核销明细金额必须大于零")
    if k.party:
        p = await w.db.fetchrow("SELECT kind,salesman FROM party WHERE id=$1", body.party)
        if not p or p["kind"] != k.party:
            raise Stop(409, "往来单位不对")
        if not party_mine(w, p):
            raise Stop(403, "往来单位不在你的范围内")
    funds = [(f.fund, f.amount) for f in body.funds if f.amount > 0]
    if len({f for f, _ in funds}) != len(funds):
        raise Stop(422, "同一个账户只能填一行")
    if await w.db.fetchval("SELECT count(*) FROM fund WHERE id = ANY($1) AND active", [f for f, _ in funds]) != len(funds):
        raise Stop(422, "资金账户不存在或已停用")
    total = sum((a for _, a in funds), ZERO)
    if body.type == "move":
        if len(funds) != 2 or funds[0][1] != funds[1][1]:
            raise Stop(422, "互转要选转出和转入两个账户，金额一样")
    elif not k.party and not funds:
        raise Stop(422, "金额要大于 0")
    elif k.party and not (total + body.discount) and not body.allocs:
        raise Stop(422, "金额要大于 0")
    if body.discount and body.type not in ("receive", "pay"):
        raise Stop(422, "只有收款和付款能填优惠")
    if body.type in ("income", "expense"):
        if await w.db.fetchval("SELECT kind FROM cash_item WHERE id = $1 AND active", body.item) != body.type:
            raise Stop(422, "请选择收支项目")
    if len({x.doc for x in body.allocs}) != len(body.allocs):
        raise Stop(422, "同一张单只能核销一行")
    return day, funds


async def prior_payment(w: Work, key: str):
    # 重发也按原单（而非新请求）的经手人、供应商和费用权限核对，避免返回不可见的单号。
    ref = await w.db.fetchval("SELECT id FROM cash WHERE key=$1 FOR NO KEY UPDATE", key)
    if ref is None:
        return None
    seen = await mine(w, ref)
    if seen["maker"] != w.account:
        raise Stop(403, "只能重试自己提交的收付款单")
    return seen


@route(router, "POST", "/cash", "cash.edit")
async def create(w: Work, body: CashIn):
    k, mark = CASHES.get(body.type), digest(body)
    if k is None or k.inner or body.type.startswith("pre_"):  # 期初预收预付在客户、供应商资料里填
        raise Stop(422, "没有这种收付款单")
    cash_gate(w, body.type)
    seen = await prior_payment(w, body.key)
    if seen:
        # 旧版请求没有这两个选项，变更核销方向或收付模式必须另行提交。
        if seen["hash"] != mark and not body.model_fields_set & {"newest", "quick"}:
            mark = digest(body, omit=("newest", "quick"))
        return again(seen, mark)
    day, funds = await validate(w, body)
    if not w.settings["auto_approve"]:
        w.need("cash.approve")
    try:
        async with w.db.transaction():
            ref = await engine.post_cash(
                w,
                type=body.type,
                key=body.key,
                day=day,
                party=body.party if k.party else None,
                item=body.item if body.type in ("income", "expense") else None,
                funds=funds or [(0, ZERO)],
                discount=body.discount,
                allocs=[(x.doc, x.amount) for x in body.allocs if x.amount > 0],
                auto=body.auto,
                newest=body.newest,
                quick=body.quick,
                note=body.note,
                hash=mark,
            )
    except Exception as e:
        if getattr(e, "constraint_name", "") != "cash_company_key_key":
            raise
        return again(await prior_payment(w, body.key), mark)
    return {"id": ref, "no": await w.db.fetchval("SELECT no FROM cash WHERE id = $1", ref)}


class AllocationVersion(BaseModel):
    allocation_version: int | None = Field(default=None, ge=1)


@route(router, "POST", "/cash/{ref}/void", "cash.edit")
async def void(w: Work, ref: int, body: AllocationVersion | None = None):
    c = await mine(w, ref, change=True)
    w.need("cash.approve")
    if c["type"] in ("pre_in", "pre_out"):
        raise Stop(409, "请在往来单位资料里更正期初")
    if c["type"] == "recharge":
        raise Stop(409, "请在储值流水里撤销充值")
    await engine.void_cash(w, ref, allocation_version=body.allocation_version if body else None)
    return {"ok": True}


async def mine(w: Work, ref: int, *, change=False):
    """取一张收付款单，顺便核对这个人能不能碰它。"""
    c = await w.db.fetchrow("SELECT c.*, p.salesman, p.kind FROM cash c LEFT JOIN voucher v ON v.id=c.voucher LEFT JOIN party p ON p.id = coalesce(c.party,v.party) WHERE c.id = $1", ref)
    if c is None:
        raise Stop(404, "找不到这张收付款单")
    cash_gate(w, c["type"])
    if c["kind"]=="supplier":
        w.need_cost()
    if w.own and c["maker"] != w.account and (change or not (c["party"] and party_mine(w, c))):
        raise Stop(403, "这张单不是你经手的")
    return c


async def lock_allocation(w, c, version):
    # 同一往来单位的分配和冲回按顺序执行，等锁后再查一次。老页面也不能覆盖等锁时的变更。
    await engine.lock_party(w, c["party"])
    row = await w.db.fetchrow(
        "SELECT used, allocation_version, last_manual FROM cash WHERE id=$1 AND status='done'", c["id"]
    )
    if not row or row["allocation_version"] != (version if version is not None else c["allocation_version"]):
        raise Stop(409, "核销记录已变化，请刷新后核对", code="changed")
    return row


class SettleIn(AllocationVersion):
    newest: bool = False
    allocs: list[AllocPart] = Field(default=[], max_length=500)
    auto: bool = False


@route(router, "POST", "/cash/{ref}/settle", "cash.edit")
async def settle(w: Work, ref: int, body: SettleIn):
    """把还没用完的预收或预付核销到单据上。"""
    if body.auto and body.allocs:
        raise Stop(422, "请选择自动核销或手动分配")
    if not w.settings["auto_approve"]:
        w.need("cash.approve")
    c = await mine(w, ref, change=True)
    if c["status"] != "done" or not CASHES[c["type"]].party:
        raise Stop(409, "这张单不能核销")
    if len({x.doc for x in body.allocs}) != len(body.allocs) or any(x.amount <= 0 for x in body.allocs):
        raise Stop(422, "核销单据不能重复，核销金额必须大于零")
    now = await lock_allocation(w, c, body.allocation_version)
    mark = None
    if body.allocs and body.allocation_version is None:
        # 无版本的手工核销必须区分追加和断线重试。行顺序及小数表示不影响分配结果。
        ordered = sorted(body.allocs, key=lambda x: x.doc)
        mark = digest(SettleIn(allocs=[AllocPart(doc=x.doc, amount=x.amount.quantize(CENT)) for x in ordered]))
        if mark == now["last_manual"]:
            raise Stop(409, "上次已按这些金额分配，请刷新核对后带版本追加", code="changed")
    value = c["amount"] + c["discount"]
    if c["type"] in engine.SPARE:
        value = min(value, now["used"] + await engine.spare_of(w, c["party"]))
    if await engine.settle(w, ref, c["party"], value, CASHES[c["type"]], [(x.doc, x.amount) for x in body.allocs],
                           body.auto, body.newest, manual_mark=mark):
        await w.log("核销", c["no"])
    return {"ok": True}


@route(router, "POST", "/cash/{ref}/release", "cash.edit")
async def release(w: Work, ref: int, body: AllocationVersion | None = None):
    w.need("cash.approve")
    c = await mine(w, ref, change=True)
    if c["doc"]:
        raise Stop(409, "这笔钱是开单时一起收付的，请对那张单反审核")
    if c["voucher"]:
        raise Stop(409,"请先反审核原收付款凭证")
    await lock_allocation(w, c, body.allocation_version if body else None)
    if n := await engine.release(w, ref):
        await w.log("取消核销", c["no"], f"{n} 张单")
    return {"ok": True}


def visible(w: Work, d) -> bool:
    """往来账里的这张单能不能细看。只看自己单据的人遇到同事给公共客户开的单：金额照列，账才对得上；单号和买了什么不给看。"""
    return d["type"] == "debt" or (d["type"] in DOCS and w.can(DOCS[d["type"]].module + ".view") and mine_doc(w, d))


def linked_doc(w, args):
    """保留随单款项，用与往来明细相同的条件控制来源单号和链接。"""
    kinds = [t for t, k in DOCS.items() if t == "debt" or w.can(k.module + ".view")]
    join = f"LEFT JOIN doc d ON d.id=c.doc AND d.type=ANY({args(kinds)})"
    if w.own:
        join += f" AND (d.type='debt' OR {args(w.account)} IN ({DOC_HANDLERS}))"
    return join


def veiled(w: Work, d) -> dict:
    out = dict(d) | {"type_name": DOCS[d["type"]].name, "no": d["no"] if visible(w, d) else None}
    out.pop("maker"), out.pop("salesman")
    out.pop("prepared_by", None)
    return out


@route(router, "GET", "/cash/{ref}", "cash.view")
async def read(w: Work, ref: int):
    await mine(w, ref)
    args = Args(ref)
    c = await w.db.fetchrow(f"""SELECT c.*, p.name AS party_name, i.name AS item_name, m.name AS maker_name, d.no AS doc_no FROM cash c LEFT JOIN voucher v ON v.id=c.voucher LEFT JOIN party p ON p.id = coalesce(c.party,v.party) LEFT JOIN cash_item i ON i.id = c.item
        LEFT JOIN {MEMBERS} m ON m.account = c.maker {linked_doc(w, args)} WHERE c.id = $1""", *args.values)
    spare = c["amount"] + c["discount"] - c["used"] if CASHES[c["type"]].party else ZERO
    if c["type"] in engine.SPARE and c["status"] == "done":
        spare = min(spare, await engine.spare_of(w, c["party"]))
    out = dict(c) | {"type_name": CASHES[c["type"]].name, "spare": spare,
                     "funds": [dict(r) for r in await w.db.fetch("SELECT f.id, f.name, x.amount FROM cash_fund x JOIN fund f ON f.id = x.fund WHERE x.cash = $1 ORDER BY x.amount", ref)],
                     "allocs": [veiled(w, r) for r in await w.db.fetch("SELECT d.id, d.type, d.no, d.date, d.total, a.amount, d.maker, d.prepared_by, d.salesman FROM alloc a JOIN doc d ON d.id = a.doc WHERE a.cash = $1 ORDER BY d.date, d.id", ref)]}
    out.pop("company"), out.pop("key"), out.pop("hash")
    out.pop("last_manual")
    out["attached"] = c["doc"] is not None
    out["can_change"] = w.can("cash.edit") and (not w.own or c["maker"] == w.account)
    if not c["doc_no"]:
        out["doc"] = None
    return out


@route(router, "GET", "/cash", "cash.view")
async def listing(w: Work, type: str = "", q: str = "", party: int | None = None, item: int | None = None, fund: int | None = None, spare: bool = False, status: str = "done",
                  since: dt.date | None = None, until: dt.date | None = None, page: Page = 1, size: Size = 20):
    a = Args([t for t in type.split(",") if t] or [t for t, k in CASHES.items() if not k.inner and (w.cost or k.party != "supplier")])
    for t in a.values[0]:
        if t not in CASHES:
            raise Stop(422, "没有这种收付款单")
        cash_gate(w, t)
    where = ["c.type = ANY($1)", f"c.status = {a(status)}", *words(a, q, "c.no", "c.note", "coalesce(p.name, '')", "coalesce(p.pinyin, '')", "coalesce(i.name, '')")]
    if not w.cost:
        where.append("p.kind IS DISTINCT FROM 'supplier'")
    for col, v in (("p.id", party), ("c.item", item)):
        if v is not None:
            where.append(f"{col} = {a(v)}")
    if fund is not None:
        where.append(f"EXISTS (SELECT 1 FROM cash_fund x WHERE x.cash = c.id AND x.fund = {a(fund)})")
    if spare:
        where.append("c.party IS NOT NULL AND c.used < c.amount + c.discount")
    if w.own:
        me = a(w.account)
        where.append(f"(c.maker = {me} OR (c.party IS NOT NULL AND (p.salesman={me} OR p.salesman IS NULL)))")
    if since:
        where.append(f"c.date >= {a(since)}")
    if until:
        where.append(f"c.date <= {a(until)}")
    cond = "FROM cash c LEFT JOIN voucher v ON v.id=c.voucher LEFT JOIN party p ON p.id = coalesce(c.party,v.party) LEFT JOIN cash_item i ON i.id = c.item WHERE " + " AND ".join(where)
    by = await w.db.fetch(f"SELECT c.type, count(*) AS count, sum(c.amount) AS amount, sum(c.discount) AS discount {cond} GROUP BY c.type ORDER BY array_position($1, c.type)", *a.values)
    listed = cond.replace(" WHERE ", f" LEFT JOIN {MEMBERS} m ON m.account = c.maker {linked_doc(w, a)} WHERE ", 1)
    rows = await w.db.fetch(f"""SELECT c.id, c.type, c.no, c.date, c.status, c.party, p.name AS party_name, i.name AS item_name, c.amount, c.discount, c.used, d.id AS doc, c.doc IS NOT NULL AS attached, c.note, c.created_at, m.name AS maker_name,
        (SELECT string_agg(f.name, '、' ORDER BY x.amount) FROM cash_fund x JOIN fund f ON f.id = x.fund WHERE x.cash = c.id) AS funds
        {listed} ORDER BY c.date DESC, c.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    return {"rows": [dict(r) | {"type_name": CASHES[r["type"]].name} for r in rows], "page": page, "size": size, "count": sum(r["count"] for r in by), "by": [dict(r) for r in by]}


# ---------- 往来 ----------

def party_gate(w: Work, p):
    if p is None:
        raise Stop(404, "找不到这个往来单位")
    if not party_mine(w, p):
        raise Stop(403, "这个客户不归你管")
    if not w.debts(p["kind"]) and not w.can(p["kind"] + ".edit") and not w.can(("sale" if p["kind"] == "customer" else "buy") + ".view"):
        w.need(p["kind"] + ".edit")


@route(router, "GET", "/parties/{ref}")
async def party(w: Work, ref: int, with_open: bool = True):
    p = await w.db.fetchrow(
        f"SELECT p.*, coalesce(sp.name,m.name) AS salesman_name FROM party p LEFT JOIN {MEMBERS} m ON m.account = p.salesman LEFT JOIN salesperson sp ON sp.id=p.salesman WHERE p.id = $1",
        ref,
    )
    party_gate(w, p)
    out = dict(p)
    out.pop("company")
    if not w.debts(p["kind"]) or (w.own and p["walkin"]):  # 只能看联系方式，看不到账
        out.pop("balance")
        return out
    if p["kind"] == "customer" and not p["walkin"] and (w.can("sale.edit") or w.can("cash.view")):
        out["wallet"], out["points"] = await engine.wallet_of(w, ref)
    if w.partial_ledger:
        out["balance"] = await w.db.fetchval("SELECT coalesce(sum(amount),0) FROM ledger_lines WHERE party=$1", ref)
        out["scoped"] = True
    out["opening"] = await opening_of(w, ref)
    if with_open:
        rows = await w.db.fetch(
            f"""SELECT d.id,d.type,d.no,d.date,d.total,d.paid,d.settled,d.total-d.settled AS open,
            d.maker,d.salesman,d.prepared_by,m.name AS maker_name FROM doc d LEFT JOIN {MEMBERS} m ON m.account=coalesce(d.prepared_by,d.maker)
            WHERE d.party=$1 AND d.status='done' AND d.settled<d.total AND d.type=ANY($2)
            ORDER BY d.date,d.id""",
            ref,
            [k for k, x in DOCS.items() if x.owe],
        )
        out["open"] = []
        for r in rows:
            entry = veiled(w, r) | {"owe": DOCS[r["type"]].owe}
            if entry["no"]:
                entry["employee"] = r["prepared_by"] or r["maker"]
            else:
                entry.pop("maker_name")
                entry.pop("paid")
            out["open"].append(entry)
    out["spare"] = await engine.spare_of(w, ref)
    out["last"] = await w.db.fetchval(
        "SELECT max(date) FROM doc WHERE party = $1 AND status = 'done' AND type IN ('sale', 'purchase')", ref
    )
    return out


@route(router, "GET", "/parties/{ref}/statement")
async def statement(w: Work, ref: int, since: dt.date, until: dt.date, returns: bool = True):
    """对账单：期初欠多少，这段时间买了退了付了多少，期末欠多少。"""
    p = await w.db.fetchrow("SELECT id, kind, name, phone, address, contact, salesman, balance, walkin FROM party WHERE id = $1", ref)
    party_gate(w, p)
    if not w.debts(p["kind"]):
        raise Stop(403, "你没有查看这个往来账的权限")
    if w.own and p["walkin"]:
        raise Stop(403, "散客的账里是所有人开的单，你只能看自己经手的")
    if since > until:
        raise Stop(422, "请核对账期起止日期")
    start = await w.db.fetchval("SELECT coalesce(sum(amount), 0) FROM ledger_lines WHERE party = $1 AND date < $2", ref, since)
    rows = await w.db.fetch(
        """SELECT m.date, m.kind, m.doc, m.cash, sum(m.amount) AS amount, coalesce(max(c.discount),0) AS discount, min(m.id) AS id, d.no AS doc_no, d.type, d.maker, d.prepared_by, d.salesman, c.no AS cash_no, coalesce(d.note, c.note, '') AS note,
        (SELECT string_agg(l.name || '×' || trim_scale(l.qty) || l.unit, '，' ORDER BY l.n) FROM doc_line l WHERE l.doc = m.doc AND l.n <= 5) AS brief
        FROM ledger_lines m LEFT JOIN doc d ON d.id = m.doc LEFT JOIN cash c ON c.id = m.cash WHERE m.party = $1 AND m.date BETWEEN $2 AND $3
        GROUP BY m.date, m.kind, m.doc, m.cash, d.no, d.type, d.maker, d.prepared_by, d.salesman, c.no, d.note, c.note HAVING sum(m.amount) <> 0 ORDER BY m.date, min(m.id)""",
        ref,
        since,
        until,
    )
    out, now, sums, hidden = [], start, {}, ZERO
    actual = discounts = ZERO
    for r in rows:
        now += r["amount"]
        name = DOCS[r["kind"]].name if r["kind"] in DOCS else CASHES[r["kind"]].name if r["kind"] in CASHES else '仅本单核销额' if r['kind'] == 'allocated' else '期初余额'
        x = {
            "date": r["date"],
            "kind": r["kind"],
            "name": name,
            "no": r["doc_no"] or r["cash_no"] or "",
            "doc": r["doc"],
            "cash": r["cash"],
            "discount": r["discount"],
            "amount": r["amount"],
            "after": now,
            "note": r["note"],
            "brief": r["brief"] or "",
        }
        if r["doc"] and not visible(w, r):
            x |= {"no": "", "doc": None, "note": "", "brief": "同事经手的单"}
        if r["kind"] in ("receive", "pay", "refund", "pay_back"):
            actual -= r["amount"] + r["discount"]
            discounts += r["discount"]
        if not returns and r["kind"].endswith("_return"):
            # 只隐藏单据详情。相邻同日退货按发生顺序汇总，下一行才能从上一行余额复算。
            hidden += r["amount"]
            if out and out[-1]["kind"] == "return_summary" and out[-1]["date"] == r["date"]:
                out[-1]["amount"] += r["amount"]
                out[-1]["after"] = now
            else:
                out.append(
                    {
                        "date": r["date"],
                        "kind": "return_summary",
                        "name": "退货汇总",
                        "no": "",
                        "doc": None,
                        "cash": None,
                        "discount": ZERO,
                        "amount": r["amount"],
                        "after": now,
                        "note": "",
                        "brief": "明细已隐藏",
                    }
                )
        else:
            out.append(x)
        sums[name] = sums.get(name, ZERO) + r["amount"]
    return {
        "party": {
            "id": p["id"],
            "kind": p["kind"],
            "name": p["name"],
            "phone": p["phone"],
            "address": p["address"],
            "contact": p["contact"],
        },
        "since": since,
        "until": until,
        "start": start,
        "end": now,
        "paid": actual,
        "discount": discounts,
        "scoped": w.partial_ledger,
        "hidden_returns": hidden,
        "rows": out,
        "sums": sums,
        "title": w.settings.get("print_title") or w.me["tenant_name"],
        "settings": w.settings,
    }


# ---------- 账户 ----------

class FundIn(BaseModel):
    opening_date: dt.date | None = None
    code: str | None = Field(None, max_length=40)
    name: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=200)
    is_default: bool | None = None
    active: bool = True
    opening: Annotated[Decimal, Field(max_digits=14, decimal_places=2)] = ZERO


@route(router, "GET", "/funds")
async def funds(w: Work):
    """开单可见在用账户名称，只有资金岗可见余额与开账资料。"""
    if not w.can("cash.view"):
        return {"rows": await w.db.fetch("SELECT id,name,is_default,active FROM fund WHERE active ORDER BY is_default DESC,id")}
    rows = await w.db.fetch("""SELECT f.id,name,code,balance,is_default,note,active,opening_date,
        NOT EXISTS (SELECT 1 FROM fund_move m WHERE m.fund=f.id AND m.kind<>'opening') AS can_open,
        NOT EXISTS (SELECT 1 FROM fund_move m WHERE m.fund=f.id) AS unused
        FROM fund f ORDER BY active DESC,is_default DESC,id""")
    if limited_accounts(w):
        # 部分业务范围不能从账户余额反推范围以外的收支。
        rows = [dict(r, can_open=False, unused=False) for r in rows]
        for row in rows:
            row.pop("balance")
    return {"rows": rows}


def limited_accounts(w):
    return not w.whole


async def fund_fields(w, body, default, *, was_default=False):
    if not body.name.strip():
        raise Stop(422, "请填写账户名称")
    if default:
        if not body.active:
            raise Stop(409, "默认账户不能停用")
        if not was_default:
            if limited_accounts(w):
                raise Stop(403, "更改默认账户需要完整的业务范围")
            await w.db.execute("UPDATE fund SET is_default = false WHERE is_default")


@route(router, "POST", "/funds", "setting.edit")
async def add_fund(w: Work, body: FundIn):
    if limited_accounts(w):
        raise Stop(403, "新建账户需要完整的业务范围")
    if body.opening and not body.active:
        raise Stop(409, "有期初余额的账户不能停用")
    await fund_fields(w, body, body.is_default)
    day = body.opening_date or w.today
    if day > w.today:
        raise Stop(422, "开账日期不能是将来")
    engine.check_day(w, day)
    ref = await w.db.fetchval(
        """INSERT INTO fund(company,name,note,is_default,opening_date,code,active)
        VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id""",
        w.company,
        body.name.strip(),
        body.note,
        bool(body.is_default),
        day,
        (body.code or "").strip(),
        body.active,
    )
    if body.opening:
        w.need("cash.edit")
        if not w.settings["auto_approve"]:
            w.need("cash.approve")
        await engine.move_fund(w, ref, body.opening, "opening", day, note="期初余额")
    await w.log("新建资金账户", body.name, f"期初 {engine.yuan(body.opening)}" if body.opening else "")
    return {"id": ref}


@route(router, "PUT", "/funds/{ref}", "setting.edit")
async def edit_fund(w: Work, ref: int, body: FundIn):
    old = await w.db.fetchrow("SELECT * FROM fund WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个资金账户")
    default = old["is_default"] if body.is_default is None else body.is_default
    active = body.active if "active" in body.model_fields_set else old["active"]
    if limited_accounts(w) or not w.can("cash.view"):
        if ({"opening", "opening_date"} & body.model_fields_set or active != old["active"]
                or default != old["is_default"]):
            raise Stop(403, "仅可修改授权账户的名称、编号和备注")
    value = body.opening if "opening" in body.model_fields_set else old["balance"]
    if not active and value:
        raise Stop(409, "账户里还有钱，先转走再停用")
    if old["is_default"] and not default:
        raise Stop(409, "请先选择其他默认账户")
    await fund_fields(w, body, default, was_default=old["is_default"])
    await w.db.execute(
        """UPDATE fund SET name=$2,note=$3,is_default=$4,active=$5,code=coalesce(trim($6),code) WHERE id=$1""",
        ref,
        body.name.strip(),
        body.note,
        default,
        active,
        body.code,
    )
    if value != old["balance"] or body.opening_date and body.opening_date != old["opening_date"]:
        await engine.amend_opening(w, ref, old, body.opening_date or old["opening_date"] or w.today, value)
    await w.log("修改资金账户", body.name)
    return {"id": ref}


@route(router, "POST", "/funds/{ref}/remove", "setting.edit")
async def remove_fund(w: Work, ref: int):
    w.need("cash.view")
    if limited_accounts(w):
        raise Stop(403, "删除账户需要完整的业务范围")
    row = await w.db.fetchrow("SELECT name,balance,is_default FROM fund WHERE id=$1 FOR UPDATE", ref)
    if not row:
        raise Stop(404, "找不到这个资金账户")
    if row["balance"] or row["is_default"]:
        raise Stop(409, "请先清空余额并改选其他默认账户")
    if await w.db.fetchval(
        """SELECT EXISTS(SELECT 1 FROM fund_move WHERE fund=$1)
        OR EXISTS(SELECT 1 FROM voucher WHERE fund=$1 OR $1=ANY(accounts))
        OR EXISTS(SELECT 1 FROM doc WHERE paid_fund=$1 OR $1=ANY(accounts))""",
        ref,
    ):
        raise Stop(409, "已有关联业务，请改用停用")
    await w.db.execute("DELETE FROM fund WHERE id=$1", ref)
    await w.log("删除未使用账户", row["name"])
    return {"ok": True}


class AdjustIn(BaseModel):
    balance: Annotated[Decimal, Field(max_digits=14, decimal_places=2)]
    note: str = Field(default="", max_length=200)


@route(router, "POST", "/funds/{ref}/adjust", "setting.edit")
async def adjust_fund(w: Work, ref: int, body: AdjustIn):
    """账户余额和实际对不上时改成实际数，差额留一笔流水。"""
    w.need("cash.edit", "cash.approve")
    if limited_accounts(w):
        raise Stop(403, "调整账户余额需要完整的业务范围")
    old = await w.db.fetchrow("SELECT name, balance FROM fund WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个资金账户")
    if diff := body.balance - old["balance"]:
        engine.check_day(w, w.today)
        await engine.move_fund(w, ref, diff, "adjust", w.today, note=body.note or "余额调整")
        await w.log("调整账户余额", old["name"], f"{engine.yuan(old['balance'])} → {engine.yuan(body.balance)}")
    return {"ok": True}


@route(router, "GET", "/funds/moves", "cash.view")
async def fund_moves(
    w: Work,
    fund: int | None = None,
    item: int | None = None,
    party: int | None = None,
    account: int | None = None,
    kind: str = "",
    direction: Literal["", "in", "out"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 30,
):
    a = Args()
    where = ["true"]
    if kind:
        where.append(f"m.kind={a(kind)}")
    if direction:
        where.append("m.amount>0" if direction == "in" else "m.amount<0")
    if account is not None:
        where.append(person_filter(a, "coalesce(m.maker,c.maker)", account))
    for col, val in (("c.item", item), ("p.id", party), ("m.fund", fund)):
        if val is not None:
            where.append(f"{col}={a(val)}")
    if w.own:
        me = a(w.account)
        where.append(f"(coalesce(m.maker,c.maker)={me} OR (c.party IS NOT NULL AND (p.salesman={me} OR p.salesman IS NULL)))")
    if since:
        where.append(f"m.date>={a(since)}")
    if until:
        where.append(f"m.date<={a(until)}")
    if since and until and since > until:
        raise Stop(422, "请核对起止日期")
    by_detail = any(x is not None for x in (party, item, account))
    if not w.cost and by_detail:
        where.append("p.kind IS DISTINCT FROM 'supplier' AND m.kind NOT IN ('purchase_fee','sale_fee','pay','pay_back')")
    cond = " AND ".join(where)
    links = """LEFT JOIN cash c ON c.id=m.cash
        LEFT JOIN voucher v ON v.id=c.voucher LEFT JOIN doc d ON d.id=c.doc
        LEFT JOIN party p ON p.id=coalesce(c.party,v.party,d.party)"""
    join = links if by_detail or w.own else ""
    # 总表按净收支统计，单账户列真实流入流出，冲销在原日抵回。按方向筛选时只汇总所选行。
    pick = "m.kind<>'opening' AND " if fund else "m.kind NOT IN ('move','opening') AND "
    undo = "false" if direction else "m.undo"
    sums = await w.db.fetchrow(
        f"""SELECT count(*) AS count,
        coalesce(sum(m.amount) FILTER (WHERE {pick}(m.amount>0)<>{undo}),0) AS income,
        coalesce(-sum(m.amount) FILTER (WHERE {pick}(m.amount>0)={undo}),0) AS outgo
        FROM fund_move m {join} WHERE {cond}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT m.id,m.date,m.at,f.name AS fund_name,m.kind,m.amount,m.after,m.undo,m.cash,c.no,
        p.name AS party_name,p.kind AS side,i.name AS item_name,coalesce(nullif(m.note,''),c.note,'') AS note,
        u.name AS maker_name FROM fund_move m JOIN fund f ON f.id=m.fund {links} LEFT JOIN cash_item i ON i.id=c.item
        LEFT JOIN {MEMBERS} u ON u.account=coalesce(m.maker,c.maker)
        WHERE {cond} ORDER BY m.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    period = {}
    if fund and not w.own:
        period = await w.db.fetchrow(
            """SELECT coalesce(sum(amount) FILTER (WHERE kind='opening' OR date<$2),0) AS opening,
          coalesce(sum(amount),0) AS closing FROM fund_move WHERE fund=$1 AND ($3::date IS NULL OR date<=$3)""",
            fund,
            since,
            until,
        )
    names = {k: v.name for k, v in CASHES.items()} | {"opening": "期初余额", "adjust": "余额调整"}
    out = []
    for r in rows:
        row = dict(r)
        row["name"] = ("作废" if r["undo"] else "") + names[r["kind"]]
        if not w.cost and (row["side"] == "supplier" or r["kind"] in ("pay", "pay_back", "sale_fee", "purchase_fee")):
            row.update(party_name=None, no=None, note="", cash=None, at=None, item_name=None, maker_name=None)
        row.pop("side")
        if limited_accounts(w):
            row.pop("after")
        out.append(row)
    return {"rows": out, "page": page, "size": size, "scoped": limited_accounts(w), **sums, **period}


class ItemIn(BaseModel):
    kind: Literal["income", "expense"]
    name: str = Field(min_length=1, max_length=40)
    active: bool = True
    note: str = Field(default="", max_length=200)


@route(router, "GET", "/cash-items")
async def items(w: Work, active: Annotated[bool, Query()] = True):
    return {
        "rows": await w.db.fetch(
            """SELECT id,kind,name,active,note FROM cash_item
            WHERE NOT removed AND (active OR NOT $1) ORDER BY kind,id""",
            active,
        )
    }


@route(router, "POST", "/cash-items", "cash.edit")
async def add_item(w: Work, body: ItemIn):
    if not body.name.strip():
        raise Stop(422, "请输入项目名称")
    ref = await w.db.fetchval(
        """INSERT INTO cash_item(company,kind,name,note,active)
            VALUES ($1,$2,$3,$4,$5) RETURNING id""",
        w.company,
        body.kind,
        body.name.strip(),
        body.note,
        body.active,
    )
    await w.log("新建收支项目", body.name)
    return {"id": ref}


@route(router, "PUT", "/cash-items/{ref}", "cash.edit")
async def edit_item(w: Work, ref: int, body: ItemIn):
    if not body.name.strip():
        raise Stop(422, "请输入项目名称")
    updated = await w.db.fetchval(
        """UPDATE cash_item SET name=$2,active=$3,note=$4
        WHERE id=$1 AND kind=$5 AND NOT removed RETURNING id""",
        ref,
        body.name.strip(),
        body.active,
        body.note,
        body.kind,
    )
    if not updated:
        raise Stop(404, "未找到对应方向的收支项目")
    await w.log("修改收支项目", body.name)
    return {"id": ref}


@route(router, "POST", "/cash-items/{ref}/remove", "cash.edit")
async def remove_item(w: Work, ref: int):
    name = await w.db.fetchval("UPDATE cash_item SET active=false,removed=true WHERE id=$1 AND NOT removed RETURNING name", ref)
    if not name:
        raise Stop(404, "收支项目不存在或已删除")
    await w.log("删除收支项目", name)
    return {"ok": True}


@route(router, "GET", "/balances", "cash.view")
async def balances(
    w: Work,
    kind: Literal["customer", "supplier"],
    since: dt.date,
    until: dt.date,
    q: str = "",
    group: str = "",
    state: Literal["", "owed", "advance"] = "owed",
    page: Page = 1,
    size: Size = 30,
):
    """核对期末余额。实收实付扣除退款，储值和优惠另列。已撤销流水按原业务日冲回。"""
    if kind == "supplier":
        w.need_cost()
    if since > until:
        raise Stop(422, "请核对账期起止日期")
    a = Args(kind, since, until)
    where = ["p.kind=$1", *words(a, q, "p.name", "p.pinyin", "p.phone", "p.contact")]
    if group:
        where.append(f"p.profile->>'group'={a(group)}")
    if w.own:
        where.append("NOT p.walkin")
        if kind == "customer":
            where.append(f"(p.salesman IS NULL OR p.salesman={a(w.account)})")
    pick = {"": "true", "owed": "balance>0", "advance": "balance<0"}[state]
    # 筛选后一次分组，合计与当前页共用，翻到空页仍然有合计。
    totals = ("opening", "initial", "increase", "returned", "paid", "discount", "redeem", "allocated", "balance")
    sums = ",".join(f"coalesce(sum({t}),0) AS {t}" for t in totals)
    results = await w.db.fetch(
        f"""WITH base AS (
        SELECT p.id,p.name,p.profile->>'group' AS category,
        coalesce(sum(m.amount) FILTER (WHERE m.date<$2),0) AS opening,
        coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind IN ('debt','pre_in','pre_out')),0) AS initial,
        coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind IN ('sale','purchase')),0) AS increase,
        -coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind IN ('sale_return','purchase_return')),0) AS returned,
        -coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind IN ('receive','pay','pay_back','refund')),0) AS settlement,
        coalesce(sum(CASE WHEN m.undo THEN -c.discount ELSE c.discount END) FILTER (WHERE m.date>=$2),0) AS discount,
        -coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind='redeem'),0) AS redeem,
        -coalesce(sum(m.amount) FILTER (WHERE m.date>=$2 AND m.kind='allocated'),0) AS allocated,
        sum(m.amount) AS balance
        FROM party p JOIN ledger_lines m ON p.id=m.party AND m.date<=$3 LEFT JOIN cash c ON c.id=m.cash
        WHERE {" AND ".join(where)} GROUP BY p.id,p.name,p.profile->>'group'
    ), selected AS MATERIALIZED (SELECT *,settlement-discount AS paid FROM base WHERE {pick})
    SELECT NULL AS id,NULL AS name,NULL AS category,count(*) AS n,{sums} FROM selected
    UNION ALL (SELECT id,name,category,NULL,{",".join(totals)} FROM selected
        ORDER BY balance DESC,id LIMIT {a(size)} OFFSET {a((page - 1) * size)})
    ORDER BY n DESC NULLS LAST,balance DESC,id""",
        *a.values,
    )
    total = dict(results[0])
    return dict(
        count=total["n"],
        page=page,
        size=size,
        summary={t: total[t] for t in totals},
        scoped=w.partial_ledger,
        rows=[dict(r) for r in results[1:]],
    )
