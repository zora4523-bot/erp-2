"""客户储值只在本企业内使用。现金、积分、抵扣的账务处理见 engine。"""

import datetime as dt
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import engine, vouchers
from .auth import route
from .catalog import Page, Size, party_mine
from .db import Args, Work
from .docs import Key, Money
from .report_scope import MEMBERS, person_filter
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")


class Recharge(BaseModel):
    key: Key
    party: int
    date: dt.date | None = None
    amount: Money
    bonus: Money = ZERO
    fund: int
    note: str = Field("", max_length=300)


async def customer(w, ref):
    p = await w.db.fetchrow("SELECT kind,salesman,walkin,active FROM party WHERE id=$1", ref)
    if not p or p["kind"] != "customer" or not party_mine(w, p):
        raise Stop(404, "找不到该客户")
    if p["walkin"]:
        raise Stop(409, "请先为客户单独建档")
    return p


@route(router, "POST", "/wallet", "cash.edit")
async def deposit(w: Work, body: Recharge):
    if body.amount <= 0:
        raise Stop(422, "实收金额要大于零")
    if not (await customer(w, body.party))["active"]:
        raise Stop(409, "客户已停用")
    if body.date and body.date > w.today:
        raise Stop(422, "充值日期不能是将来")
    result = await vouchers.create(w, vouchers.Voucher(**body.model_dump(), type="recharge", approve=True))
    row = await vouchers.get(w, result["id"])
    if not row["cash"]:
        raise Stop(409, "这笔储值已撤销，请核对储值单")
    return {"id": row["cash"], "voucher": row["id"]}


@route(router, "POST", "/wallet/{ref}/void", "cash.edit")
async def void(w: Work, ref: int):
    entry = await w.db.fetchrow(
        """SELECT m.party,m.maker,c.status,c.voucher FROM wallet_move m JOIN cash c ON c.id=m.cash
            WHERE m.cash=$1 AND m.doc IS NULL AND NOT m.undo AND c.type='recharge'""",
        ref,
    )
    if not entry or w.own and entry["maker"] != w.account:
        raise Stop(404, "找不到这笔充值")
    await customer(w, entry["party"])
    if entry["status"] == "done":
        if entry["voucher"] is None:
            w.need("cash.approve")
            await engine.void_old_recharge(w, ref, entry["party"])
            return {"ok": True}
        voucher = await vouchers.get(w, entry["voucher"], True)
        if voucher["cash"] == ref:
            await vouchers.apply(w, voucher["id"], "void")
    return {"ok": True}


@route(router, "GET", "/wallet/{ref}")
async def history(
    w: Work,
    ref: int,
    kind: Literal["", "points", "balance"] = "",
    q: str = "",
    employee: int | None = None,
    direction: Literal["", "in", "out"] = "",
    type: Literal["", "sale", "sale_return", "recharge", "stock_out"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 30,
):
    if not w.can("sale.edit"):
        w.need("cash.view")
    await customer(w, ref)
    if since and until and since > until:
        raise Stop(422, "请核对起止日期")
    a = Args(ref)
    where = ["m.party=$1"]
    if kind:
        where.append("m.points<>0" if kind == "points" else "m.delta<>0")
    if q:
        like = a("%" + q + "%")
        where.append(f"(d.no ILIKE {like} OR c.no ILIKE {like} OR v.no ILIKE {like})")
    if direction:
        field = "m.points" if kind == "points" else "m.delta" if kind else "coalesce(nullif(m.delta,0),m.points)"
        where.append(field + (">0" if direction == "in" else "<0"))
    if employee is not None:
        where.append(person_filter(a, "m.maker", employee))
    for expr, key, op in (
        ("coalesce(d.type,c.type)", type, "="),
        ("m.date", since, ">="),
        ("m.date", until, "<="),
    ):
        if key:
            where.append(f"{expr}{op}{a(key)}")
    if w.own:
        where.append(f"m.maker={a(w.account)}")
    if w.partial_ledger or w.scopes:
        where.append("(m.doc IS NULL OR d.id IS NOT NULL) AND (m.cash IS NULL OR c.id IS NOT NULL)")
    base = (
        "FROM wallet_move m LEFT JOIN doc d ON d.id=m.doc LEFT JOIN cash c ON c.id=m.cash LEFT JOIN voucher v ON v.id=c.voucher WHERE "
        + " AND ".join(where)
    )
    count = await w.db.fetchval(f"SELECT count(*) {base}", *a.values)
    # 受限岗位可用客户当前余额结算，但不能从相邻行的过程余额反推不可见交易。
    running = "" if w.partial_ledger or w.own or w.scopes else "m.balance,m.score,"
    rows = await w.db.fetch(
        f"""SELECT m.id,m.date,m.at,m.delta,m.bonus,m.points,{running}m.undo,m.note,
        d.id AS doc,d.no AS doc_no,c.id AS cash,c.no AS cash_no,c.status,c.amount,v.id AS voucher,v.no AS voucher_no,
        (SELECT name FROM {MEMBERS} WHERE account=m.maker) AS maker_name
        {base} ORDER BY m.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    balance, points = await engine.wallet_of(w, ref)
    return {"rows": rows, "count": count, "page": page, "size": size, "balance": balance, "points": points}
