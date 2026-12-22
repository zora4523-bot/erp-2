"""收支和核销凭证。只有审核、反审核时才触发记账。"""

import datetime as dt
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import attachments, engine
from .auth import route
from .catalog import Page, Size, party_mine
from .db import Args, Work
from .docs import Key, Money, again, digest
from .money import AllocPart, FundPart, cash_gate, validate, veiled
from .report_scope import MEMBERS, person_filter
from .rules import VOUCHER_PREFIXES, ZERO, Stop

router = APIRouter(prefix="/api")
TITLES = {
    "recharge": "储值单",
    "match": "核销单",
    "income": "其他收入单",
    "expense": "其他支出单",
    "receive": "收款单",
    "pay": "付款单",
}
PAYMENTS = ("receive", "pay")


class Credit(BaseModel):
    cash: int
    amount: Money


class Bill(BaseModel):
    doc: int
    amount: Money


class Voucher(BaseModel):
    key: Key
    type: Literal["match", "income", "expense", "receive", "pay", "recharge"]
    bonus: Money = ZERO
    funds: list[FundPart] = Field([], max_length=10)
    discount: Money = ZERO
    allocs: list[AllocPart] = Field([], max_length=500)
    quick: bool = False
    auto: bool = False
    newest: bool = False
    date: dt.date | None = None
    party: int | None = None
    credits: list[Credit] = Field([], max_length=200)
    bills: list[Bill] = Field([], max_length=200)
    adjust: bool = False
    item: int | None = None
    fund: int | None = None
    amount: Money = ZERO
    object: str = Field("", max_length=100)
    note: str = Field("", max_length=500)
    attachments: list[int] = Field([], max_length=9)
    approve: bool = False
    version: int | None = None


def trim(parts, kind, target):
    remaining = target
    rows = []
    for part in parts:
        if not remaining:
            break
        used = min(part.amount, remaining)
        rows.append({kind: getattr(part, kind), "amount": str(used)})
        remaining -= used
    return rows


async def check_scope(w, party, entries):
    if not party:
        return
    p = await w.db.fetchrow("SELECT kind,salesman FROM party WHERE id=$1", party)
    if not p or not party_mine(w, p):
        raise Stop(404, "找不到往来单位")
    if p["kind"] == "supplier":
        w.need_cost()
    for name, field, table in (("bills", "doc", "doc"), ("credits", "cash", "cash")):
        ids = [r[field] for r in entries[name]]
        if len(ids) != await w.db.fetchval(f"SELECT count(*) FROM {table} WHERE party=$1 AND id=ANY($2)", party, ids):
            raise Stop(409, "所选单据不属于同一往来单位或超出权限")


async def build(w, b):
    day = b.date or w.today
    engine.check_day(w, day)
    if day > w.today:
        raise Stop(422, "凭证日期不能是将来")
    if b.attachments and len(b.attachments) != await w.db.fetchval("SELECT count(*) FROM file WHERE id=ANY($1)", b.attachments):
        raise Stop(422, "请选择已上传的附件")
    row = dict(
        date=day,
        party=b.party,
        fund=b.fund,
        item=b.item,
        amount=b.amount,
        object=b.object,
        entries={},
        attachments=b.attachments,
        note=b.note,
        accounts=[],
    )
    if b.type not in PAYMENTS and (b.discount or b.allocs or b.funds or b.quick or b.auto or b.newest):
        raise Stop(422, "只有收付款单能填写分配明细")
    if b.type != "recharge" and b.bonus:
        raise Stop(422, "只有储值单能填写赠送金额")
    if b.type == "recharge":
        if not b.party or b.amount <= 0 or b.credits or b.bills or b.item:
            raise Stop(422, "请选择客户并填写储值实收金额")
        p = await w.db.fetchrow("SELECT kind,walkin,salesman FROM party WHERE id=$1 AND active", b.party)
        if not p or p["kind"] != "customer" or p["walkin"] or not party_mine(w, p):
            raise Stop(422, "请选择已建档且在用的客户")
        if not await w.db.fetchval("SELECT active FROM fund WHERE id=$1", b.fund):
            raise Stop(422, "请选择有效账户")
        row.update(entries={"bonus": str(b.bonus)})
    elif b.type in PAYMENTS:
        cash_gate(w, b.type)
        if b.fund or b.item or b.amount or b.bills or b.credits:
            raise Stop(422, "请用收付款账户和分配明细登记收付")
        _, funds = await validate(w, b)
        amount = sum((x[1] for x in funds), ZERO) + b.discount
        if not amount:
            raise Stop(422, "收付款合计需大于零")
        row.update(
            accounts=[x[0] for x in funds],
            amount=amount,
            entries=b.model_dump(mode="json", include={"funds", "discount", "allocs", "quick", "auto", "newest"}),
        )
        await check_scope(w, b.party, {"bills": row["entries"]["allocs"], "credits": []})
    elif b.type == "match":
        if not b.party or not b.bills or not b.credits or b.item or b.fund:
            raise Stop(422, "请选择往来单位和两侧待核销单据")
        if any(x.amount <= 0 for x in [*b.bills, *b.credits]):
            raise Stop(422, "核销额都要大于零")
        if len({x.cash for x in b.credits}) != len(b.credits) or len({x.doc for x in b.bills}) != len(b.bills):
            raise Stop(422, "不能重复选择同一单据")
        # 先核对原始选择，协调差额截掉的尾行也不能是其他客户的单据。
        await check_scope(w, b.party, b.model_dump(include={"bills", "credits"}))
        a, c = (sum((x.amount for x in parts), ZERO) for parts in (b.bills, b.credits))
        if a != c and not b.adjust:
            raise Stop(409, "两边金额不等，请确认是否按顺序调减到较小金额", code="adjust", target=str(min(a, c)))
        target = min(a, c)
        row.update(entries={"credits": trim(b.credits, "cash", target), "bills": trim(b.bills, "doc", target)}, amount=target)
    else:
        if b.amount <= 0 or b.credits or b.bills:
            raise Stop(422, "请输入正数收支金额")
        if not await w.db.fetchval("SELECT active FROM fund WHERE id=$1", b.fund):
            raise Stop(422, "请选择可用账户")
        if not await w.db.fetchval("SELECT active FROM cash_item WHERE id=$1 AND kind=$2", b.item, b.type):
            raise Stop(422, "请选择相应的收支项目")
        if b.party:
            p = await w.db.fetchrow("SELECT kind,salesman FROM party WHERE id=$1 AND active", b.party)
            if not p or not party_mine(w, p):
                raise Stop(422, "请选择有效的收支对象")
            if p["kind"] == "supplier":
                w.need_cost()
    return row


def entry_scope(w):
    """行级策略检查凭证本身，收付款、核销所引用的单据也都要可见。自动分配以实际过账结果为准。"""
    if not w.partial_ledger:
        return ""
    return """ AND (v.status<>'done' OR v.type='match'
                OR EXISTS (SELECT FROM cash c WHERE c.voucher=v.id AND c.status='done'))
        AND NOT EXISTS (
            SELECT FROM jsonb_array_elements(coalesce(v.entries->'allocs',v.entries->'bills','[]')) r
            WHERE NOT EXISTS (SELECT FROM doc d WHERE d.id=(r->>'doc')::bigint))
        AND NOT EXISTS (
            SELECT FROM jsonb_array_elements(v.entries->'credits') r
            WHERE NOT EXISTS (SELECT FROM cash c WHERE c.id=(r->>'cash')::bigint))"""


def list_scope(w, a):
    scope = "true" if w.cost else "p.kind IS DISTINCT FROM 'supplier'"
    if w.own:
        me = a(w.account)
        scope += f" AND v.maker={me} AND (v.party IS NULL OR p.salesman IS NULL OR p.salesman={me})"
    return scope + entry_scope(w)


async def get(w, ref, lock=False):
    row = await w.db.fetchrow(
        """SELECT v.*,p.kind,p.name AS party_name,i.name AS item_name,f.name AS fund_name,
        (SELECT c.id FROM cash c WHERE c.voucher=v.id AND status='done' LIMIT 1) AS cash
        FROM voucher v LEFT JOIN party p ON p.id=v.party LEFT JOIN fund f ON f.id=v.fund
        LEFT JOIN cash_item i ON i.id=v.item WHERE v.id=$1"""
        + entry_scope(w)
        + (" FOR NO KEY UPDATE OF v" if lock else ""),
        ref,
    )
    if not row or w.own and row["maker"] != w.account:
        raise Stop(404, "找不到这张凭证")
    if row["party"] and w.own:
        p = await w.db.fetchrow("SELECT kind,salesman FROM party WHERE id=$1", row["party"])
        if not p or not party_mine(w, p):
            raise Stop(403, "往来单位不在你的范围内")
    if row["kind"] == "supplier":
        w.need_cost()
    if row["type"] in PAYMENTS:
        await check_scope(w, row["party"], {"bills": row["entries"]["allocs"], "credits": []})
    if row["type"] == "match":
        await check_scope(w, row["party"], row["entries"])
    return dict(row)


def summary(v):
    return {k: v[k] for k in ("id", "no", "version", "status", "amount")}


@route(router, "POST", "/vouchers", "cash.edit")
async def create(w: Work, body: Voucher):
    mark = digest(body)
    old = await w.db.fetchrow("SELECT * FROM voucher WHERE key=$1", body.key)
    if old:
        await get(w, old["id"])
        return again(old, mark)
    row = await build(w, body)
    prefix = VOUCHER_PREFIXES[body.type]
    no = await engine.next_no(w, "voucher_" + body.type, prefix, row["date"])
    values = ", ".join(f"${i + 7}" for i in range(len(row)))
    ref = await w.db.fetchval(
        f"""INSERT INTO voucher(company,maker,type,key,hash,no,{",".join(row)})
        VALUES ($1,$2,$3,$4,$5,$6,{values}) ON CONFLICT (company,edition,key) DO NOTHING RETURNING id""",
        w.company,
        w.account,
        body.type,
        body.key,
        mark,
        no,
        *row.values(),
    )
    if ref is None:
        old = await w.db.fetchrow("SELECT * FROM voucher WHERE key=$1", body.key)
        if old:
            await get(w, old["id"])
        return again(old, mark)
    await attachments.link(w, body.attachments, "cash", ref)
    await w.log("新建" + TITLES[body.type], no)
    if body.approve:
        await apply(w, ref, "approve")
    return summary(await get(w, ref))


@route(router, "PUT", "/vouchers/{ref}", "cash.edit")
async def update(w: Work, ref: int, body: Voucher):
    old = await get(w, ref, True)
    if old["status"] != "draft" or old["type"] != body.type or body.version != old["version"]:
        raise Stop(409, "只能修改最新草稿，请重新打开")
    row = await build(w, body)
    sets = ", ".join(f"{k}=${i + 3}" for i, k in enumerate(row))
    await w.db.execute(f"UPDATE voucher SET hash=$2,version=version+1,{sets} WHERE id=$1", ref, digest(body), *row.values())
    await attachments.link(w, body.attachments, "cash", ref)
    await w.log("修改" + TITLES[body.type], old["no"])
    if body.approve:
        await apply(w, ref, "approve")
    return summary(await get(w, ref))


class Action(BaseModel):
    do: Literal["approve", "unapprove", "void"]


async def apply(w, ref, action):
    v = await get(w, ref, True)
    old = v["status"]
    target = {"approve": "done", "unapprove": "draft", "void": "void"}[action]
    if target == old:
        return
    if old == "void":
        raise Stop(409, "凭证已作废")
    engine.check_day(w, v["date"])
    if old == "done" or target == "done":
        if not w.can("cash.approve") and not (target == "done" and w.settings["auto_approve"] and w.can("cash.edit")):
            w.need("cash.approve")
        await engine.voucher(w, v, undo=old == "done")
    else:
        w.need("cash.edit")
    await w.db.execute(
        "UPDATE voucher SET status=$2,version=version+1,approver=$3 WHERE id=$1",
        ref,
        target,
        w.account if target == "done" else None,
    )
    await w.log({"approve": "审核", "unapprove": "反审核", "void": "作废"}[action] + TITLES[v["type"]], v["no"])


@route(router, "POST", "/vouchers/{ref}/act", "cash.view")
async def action(w: Work, ref: int, body: Action):
    await apply(w, ref, body.do)
    return summary(await get(w, ref))


@route(router, "GET", "/vouchers/{ref}", "cash.view")
async def detail(w: Work, ref: int):
    row = await get(w, ref)
    for k in ("key", "hash", "company"):
        row.pop(k)
    if row["type"] in PAYMENTS:
        e = row["entries"]
        funds = {r["id"]: r["name"] for r in await w.db.fetch("SELECT id,name FROM fund WHERE id=ANY($1)", row["accounts"])}
        for part in e["funds"]:
            part["name"] = funds.get(part["fund"])
        bills = {
            r["id"]: veiled(w, r)
            for r in await w.db.fetch(
                "SELECT id,type,maker,prepared_by,salesman,date,no FROM doc WHERE id=ANY($1)", [p["doc"] for p in e["allocs"]]
            )
        }
        for part in e["allocs"]:
            part.update(bills[part["doc"]])
    if row["type"] == "match":
        entries = row["entries"]
        bills = await w.db.fetch(
            "SELECT id,type,maker,prepared_by,salesman,date,no FROM doc WHERE id=ANY($1)", [r["doc"] for r in entries["bills"]]
        )
        credits = await w.db.fetch("SELECT id,date,no FROM cash WHERE id=ANY($1)", [r["cash"] for r in entries["credits"]])
        docs = {d["id"]: veiled(w, d) for d in bills}
        receipts = {c["id"]: dict(c) for c in credits}
        for b in entries["bills"]:
            b.update(docs[b["doc"]])
        for c in entries["credits"]:
            c.update(receipts[c["cash"]])
    return row


@route(router, "GET", "/vouchers", "cash.view")
async def listing(
    w: Work,
    type: str = "",
    party: int | None = None,
    employee: int | None = None,
    item: int | None = None,
    fund: int | None = None,
    status: str = "",
    q: str = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 30,
):
    if since and until and since > until:
        raise Stop(422, "请核对起止日期")
    a = Args()
    where = [list_scope(w, a)]
    if fund is not None:
        fv = a(fund)
        where.append(f"(v.fund={fv} OR {fv}=ANY(v.accounts))")
    if employee is not None:
        where.append(person_filter(a, "v.maker", employee))
    for col, val, op in (
        ("type", type, "="),
        ("item", item, "="),
        ("party", party, "="),
        ("status", status, "="),
        ("date", since, ">="),
        ("date", until, "<="),
    ):
        if val:
            where.append(f"v.{col}{op}{a(val)}")
    if q:
        like = a("%" + q + "%")
        where.append(f"(v.no ILIKE {like} OR v.object ILIKE {like} OR p.name ILIKE {like} OR v.note ILIKE {like})")
    base = "FROM voucher v LEFT JOIN party p ON p.id=v.party WHERE " + " AND ".join(where)
    by = await w.db.fetch(
        f"""SELECT v.type,count(*) AS count,
        coalesce(sum(v.amount) FILTER (WHERE v.status='done'),0) AS amount
        {base} GROUP BY v.type ORDER BY v.type""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT v.id,v.type,v.date,v.status,v.no,v.amount,v.party,p.name AS party_name,v.object,v.note,v.maker,
        (SELECT i.name FROM cash_item i WHERE i.id=v.item) AS item_name,
        (SELECT string_agg(f.name,'、' ORDER BY f.id) FROM fund f WHERE f.id=v.fund OR f.id=ANY(v.accounts)) AS fund_name,
        (SELECT m.name FROM {MEMBERS} m WHERE m.account=v.maker) AS maker_name
        {base} ORDER BY v.date DESC,v.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    return {"rows": rows, "count": sum(r["count"] for r in by), "by": by, "page": page, "size": size}
