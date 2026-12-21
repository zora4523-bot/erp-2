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
from .rules import CASHES, DOCS, ZERO, Stop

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
    auto: bool = False                # 自动从最早的单开始核销
    note: str = Field(default="", max_length=500)


def cash_gate(w: Work, type: str):
    """付给供应商的钱能推出进价，没有成本权限的人不能碰。"""
    if CASHES[type].party == "supplier":
        w.need_cost()


@route(router, "POST", "/cash", "cash.edit")
async def create(w: Work, body: CashIn):
    k, mark = CASHES.get(body.type), digest(body)
    if k is None or k.inner or body.type.startswith("pre_"):         # 期初预收预付在客户、供应商资料里填
        raise Stop(422, "没有这种收付款单")
    cash_gate(w, body.type)
    seen = await w.db.fetchrow("UPDATE cash SET key = key WHERE key = $1 RETURNING id, no, status, hash", body.key)
    if seen:
        return again(seen, mark)
    day = body.date or w.today
    if day > w.today + dt.timedelta(days=1):
        raise Stop(422, "日期不能是将来")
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
        if await w.db.fetchval("SELECT kind FROM cash_item WHERE id = $1", body.item) != body.type:
            raise Stop(422, "请选择收支项目")
    if len({x.doc for x in body.allocs}) != len(body.allocs):
        raise Stop(422, "同一张单只能核销一行")
    try:
        async with w.db.transaction():
            ref = await engine.post_cash(w, type=body.type, key=body.key, day=day, party=body.party if k.party else None, item=body.item if body.type in ("income", "expense") else None, funds=funds or [(0, ZERO)],
                                         discount=body.discount, allocs=[(x.doc, x.amount) for x in body.allocs if x.amount > 0], auto=body.auto, note=body.note, hash=mark)
    except Exception as e:
        if getattr(e, "constraint_name", "") != "cash_company_key_key":
            raise
        return again(await w.db.fetchrow("UPDATE cash SET key = key WHERE key = $1 RETURNING id, no, status, hash", body.key), mark)
    return {"id": ref, "no": await w.db.fetchval("SELECT no FROM cash WHERE id = $1", ref)}


@route(router, "POST", "/cash/{ref}/void", "cash.edit")
async def void(w: Work, ref: int):
    await mine(w, ref)
    await engine.void_cash(w, ref)
    return {"ok": True}


async def mine(w: Work, ref: int):
    """取一张收付款单，顺便核对这个人能不能碰它。"""
    c = await w.db.fetchrow("SELECT c.*, p.salesman, p.kind FROM cash c LEFT JOIN party p ON p.id = c.party WHERE c.id = $1", ref)
    if c is None:
        raise Stop(404, "找不到这张收付款单")
    cash_gate(w, c["type"])
    if w.own and c["maker"] != w.account and not (c["party"] and party_mine(w, c)):
        raise Stop(403, "这张单不是你经手的")
    return c


class SettleIn(BaseModel):
    allocs: list[AllocPart] = Field(default=[], max_length=500)
    auto: bool = False


@route(router, "POST", "/cash/{ref}/settle", "cash.edit")
async def settle(w: Work, ref: int, body: SettleIn):
    """把还没用完的预收或预付核销到单据上。"""
    c = await mine(w, ref)
    if c["status"] != "done" or not CASHES[c["type"]].party:
        raise Stop(409, "这张单不能核销")
    await engine.lock_party(w, c["party"])
    value = c["amount"] + c["discount"]
    if c["type"] in engine.SPARE:           # 已经退给他的钱，不能再拿来核销
        value = min(value, await w.db.fetchval("SELECT used FROM cash WHERE id = $1", ref) + await engine.spare_of(w, c["party"]))
    await engine.settle(w, ref, c["party"], value, CASHES[c["type"]], [(x.doc, x.amount) for x in body.allocs if x.amount > 0], body.auto)
    await w.log("核销", c["no"])
    return {"ok": True}


@route(router, "POST", "/cash/{ref}/release", "cash.edit")
async def release(w: Work, ref: int):
    c = await mine(w, ref)
    if c["doc"]:
        raise Stop(409, "这笔钱是开单时一起收付的，请对那张单反审核")
    await engine.lock_party(w, c["party"])
    n = await engine.release(w, ref)
    await w.log("取消核销", c["no"], f"{n} 张单")
    return {"ok": True}


def visible(w: Work, d) -> bool:
    """往来账里的这张单能不能细看。只看自己单据的人遇到同事给公共客户开的单：金额照列，账才对得上；单号和买了什么不给看。"""
    return d["type"] == "debt" or mine_doc(w, d)


def veiled(w: Work, d) -> dict:
    out = dict(d) | {"type_name": DOCS[d["type"]].name, "no": d["no"] if visible(w, d) else None}
    out.pop("maker"), out.pop("salesman")
    return out


@route(router, "GET", "/cash/{ref}", "cash.view")
async def read(w: Work, ref: int):
    await mine(w, ref)
    c = await w.db.fetchrow("""SELECT c.*, p.name AS party_name, i.name AS item_name, m.name AS maker_name, d.no AS doc_no FROM cash c LEFT JOIN party p ON p.id = c.party LEFT JOIN cash_item i ON i.id = c.item
        LEFT JOIN member m ON m.account = c.maker LEFT JOIN doc d ON d.id = c.doc WHERE c.id = $1""", ref)
    spare = c["amount"] + c["discount"] - c["used"] if CASHES[c["type"]].party else ZERO
    if c["type"] in engine.SPARE and c["status"] == "done":
        spare = min(spare, await engine.spare_of(w, c["party"]))
    out = dict(c) | {"type_name": CASHES[c["type"]].name, "spare": spare,
                     "funds": [dict(r) for r in await w.db.fetch("SELECT f.id, f.name, x.amount FROM cash_fund x JOIN fund f ON f.id = x.fund WHERE x.cash = $1 ORDER BY x.amount", ref)],
                     "allocs": [veiled(w, r) for r in await w.db.fetch("SELECT d.id, d.type, d.no, d.date, d.total, a.amount, d.maker, d.salesman FROM alloc a JOIN doc d ON d.id = a.doc WHERE a.cash = $1 ORDER BY d.date, d.id", ref)]}
    out.pop("company"), out.pop("key"), out.pop("hash")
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
    for col, v in (("c.party", party), ("c.item", item)):
        if v is not None:
            where.append(f"{col} = {a(v)}")
    if fund is not None:
        where.append(f"EXISTS (SELECT 1 FROM cash_fund x WHERE x.cash = c.id AND x.fund = {a(fund)})")
    if spare:
        where.append("c.party IS NOT NULL AND c.used < c.amount + c.discount")
    if w.own:
        me = a(w.account)
        where.append(f"(c.maker = {me} OR p.salesman = {me} OR (c.party IS NOT NULL AND p.salesman IS NULL))")
    if since:
        where.append(f"c.date >= {a(since)}")
    if until:
        where.append(f"c.date <= {a(until)}")
    cond = "FROM cash c LEFT JOIN party p ON p.id = c.party LEFT JOIN cash_item i ON i.id = c.item WHERE " + " AND ".join(where)
    by = await w.db.fetch(f"SELECT c.type, count(*) AS count, sum(c.amount) AS amount, sum(c.discount) AS discount {cond} GROUP BY c.type ORDER BY array_position($1, c.type)", *a.values)
    rows = await w.db.fetch(f"""SELECT c.id, c.type, c.no, c.date, c.status, c.party, p.name AS party_name, i.name AS item_name, c.amount, c.discount, c.used, c.doc, c.note, c.created_at, m.name AS maker_name,
        (SELECT string_agg(f.name, '、' ORDER BY x.amount) FROM cash_fund x JOIN fund f ON f.id = x.fund WHERE x.cash = c.id) AS funds
        {cond.replace(' WHERE ', ' LEFT JOIN member m ON m.account = c.maker WHERE ', 1)} ORDER BY c.date DESC, c.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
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
async def party(w: Work, ref: int):
    p = await w.db.fetchrow("SELECT p.*, m.name AS salesman_name FROM party p LEFT JOIN member m ON m.account = p.salesman WHERE p.id = $1", ref)
    party_gate(w, p)
    out = dict(p)
    out.pop("company")
    if not w.debts(p["kind"]):          # 只能看联系方式，看不到账
        out.pop("balance")
        return out
    out["opening"] = await opening_of(w, ref)
    rows = await w.db.fetch("SELECT id, type, no, date, total, settled, total - settled AS open, maker, salesman FROM doc WHERE party = $1 AND status = 'done' AND settled < total ORDER BY date, id", ref)
    out["open"] = [veiled(w, r) | {"owe": DOCS[r["type"]].owe} for r in rows if DOCS[r["type"]].owe]
    out["spare"] = await engine.spare_of(w, ref)
    out["last"] = await w.db.fetchval("SELECT max(date) FROM doc WHERE party = $1 AND status = 'done' AND type IN ('sale', 'purchase')", ref)
    return out


@route(router, "GET", "/parties/{ref}/statement")
async def statement(w: Work, ref: int, since: dt.date, until: dt.date):
    """对账单：期初欠多少，这段时间买了退了付了多少，期末欠多少。"""
    p = await w.db.fetchrow("SELECT id, kind, name, phone, address, contact, salesman, balance, is_default FROM party WHERE id = $1", ref)
    party_gate(w, p)
    if not w.debts(p["kind"]):
        raise Stop(403, "你没有查看这个往来账的权限")
    if w.own and p["is_default"]:
        raise Stop(403, "散客的账里是所有人开的单，你只能看自己经手的")
    start = await w.db.fetchval("SELECT coalesce(sum(amount), 0) FROM party_move WHERE party = $1 AND date < $2", ref, since)
    rows = await w.db.fetch("""SELECT m.date, m.kind, m.doc, m.cash, sum(m.amount) AS amount, min(m.id) AS id, d.no AS doc_no, d.type, d.maker, d.salesman, c.no AS cash_no, coalesce(d.note, c.note, '') AS note,
        (SELECT string_agg(l.name || '×' || trim_scale(l.qty) || l.unit, '，' ORDER BY l.n) FROM doc_line l WHERE l.doc = m.doc AND l.n <= 5) AS brief
        FROM party_move m LEFT JOIN doc d ON d.id = m.doc LEFT JOIN cash c ON c.id = m.cash WHERE m.party = $1 AND m.date BETWEEN $2 AND $3
        GROUP BY m.date, m.kind, m.doc, m.cash, d.no, d.type, d.maker, d.salesman, c.no, d.note, c.note HAVING sum(m.amount) <> 0 ORDER BY m.date, min(m.id)""", ref, since, until)
    out, now, sums = [], start, {}
    for r in rows:
        now += r["amount"]
        name = DOCS[r["kind"]].name if r["kind"] in DOCS else CASHES[r["kind"]].name if r["kind"] in CASHES else "期初余额"
        x = {"date": r["date"], "kind": r["kind"], "name": name, "no": r["doc_no"] or r["cash_no"] or "", "doc": r["doc"], "cash": r["cash"], "amount": r["amount"], "after": now, "note": r["note"], "brief": r["brief"] or ""}
        if r["doc"] and not visible(w, r):
            x |= {"no": "", "doc": None, "note": "", "brief": "同事经手的单"}
        out.append(x)
        sums[name] = sums.get(name, ZERO) + r["amount"]
    return {"party": {"id": p["id"], "kind": p["kind"], "name": p["name"], "phone": p["phone"], "address": p["address"], "contact": p["contact"]}, "since": since, "until": until,
            "start": start, "end": now, "rows": out, "sums": sums, "title": w.settings.get("print_title") or w.me["tenant_name"], "settings": w.settings}


# ---------- 账户 ----------

class FundIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=200)
    is_default: bool = False
    active: bool = True
    opening: Annotated[Decimal, Field(max_digits=14, decimal_places=2)] = ZERO


@route(router, "GET", "/funds")
async def funds(w: Work):
    """开单收款要选账户，所以人人能看名字；余额只给有资金权限的人看。"""
    rows = [dict(r) for r in await w.db.fetch("SELECT id, name, balance, is_default, note, active FROM fund ORDER BY active DESC, is_default DESC, id")]
    if not w.can("cash.view"):
        rows = [{k: r[k] for k in ("id", "name", "is_default", "active")} for r in rows if r["active"]]
    elif w.own:
        for row in rows:
            row.pop("balance", None)
    return {"rows": rows}


@route(router, "POST", "/funds", "setting.edit")
async def add_fund(w: Work, body: FundIn):
    if body.is_default:
        await w.db.execute("UPDATE fund SET is_default = false WHERE is_default")
    ref = await w.db.fetchval("INSERT INTO fund(company, name, note, is_default) VALUES ($1, $2, $3, $4) RETURNING id", w.company, body.name.strip(), body.note, body.is_default)
    if body.opening:
        await engine.move_fund(w, ref, body.opening, "opening", w.today, note="期初余额")
    await w.log("新建资金账户", body.name, f"期初 {engine.yuan(body.opening)}" if body.opening else "")
    return {"id": ref}


@route(router, "PUT", "/funds/{ref}", "setting.edit")
async def edit_fund(w: Work, ref: int, body: FundIn):
    old = await w.db.fetchrow("SELECT balance, active FROM fund WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个资金账户")
    if not body.active and old["active"] and old["balance"]:
        raise Stop(409, "账户里还有钱，先转走再停用")
    if body.is_default:
        await w.db.execute("UPDATE fund SET is_default = false WHERE is_default")
    await w.db.execute("UPDATE fund SET name = $2, note = $3, is_default = $4, active = $5 WHERE id = $1", ref, body.name.strip(), body.note, body.is_default, body.active)
    await w.log("修改资金账户", body.name)
    return {"id": ref}


class AdjustIn(BaseModel):
    balance: Annotated[Decimal, Field(max_digits=14, decimal_places=2)]
    note: str = Field(default="", max_length=200)


@route(router, "POST", "/funds/{ref}/adjust", "setting.edit")
async def adjust_fund(w: Work, ref: int, body: AdjustIn):
    """账户余额和实际对不上时改成实际数，差额留一笔流水。"""
    w.need("cash.edit")
    if w.own:
        raise Stop(403, "调整账户余额需要全企业资金范围")
    old = await w.db.fetchrow("SELECT name, balance FROM fund WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个资金账户")
    if diff := body.balance - old["balance"]:
        engine.check_day(w, w.today)
        await engine.move_fund(w, ref, diff, "adjust", w.today, note=body.note or "余额调整")
        await w.log("调整账户余额", old["name"], f"{engine.yuan(old['balance'])} → {engine.yuan(body.balance)}")
    return {"ok": True}


@route(router, "GET", "/funds/moves", "cash.view")
async def fund_moves(w: Work, fund: int | None = None, since: dt.date | None = None, until: dt.date | None = None, page: Page = 1, size: Size = 30):
    a = Args()
    where = ["true"]
    if w.own:             # 和收付款列表一样，只看自己经手的和自己客户的
        me = a(w.account)
        where.append(f"EXISTS (SELECT 1 FROM cash o LEFT JOIN party q ON q.id = o.party WHERE o.id = m.cash AND (o.maker = {me} OR q.salesman = {me} OR (q.id IS NOT NULL AND q.salesman IS NULL)))")
    if fund:
        where.append(f"m.fund = {a(fund)}")
    if since:
        where.append(f"m.date >= {a(since)}")
    if until:
        where.append(f"m.date <= {a(until)}")
    cond = " AND ".join(where)
    # 作废的两头都不算；看全部账户时，自己账户之间互转和期初余额也不算收支
    pick = "" if fund else "m.kind NOT IN ('move', 'opening') AND "
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, coalesce(sum(amount) FILTER (WHERE {pick}(amount > 0) <> undo), 0) AS income, coalesce(-sum(amount) FILTER (WHERE {pick}(amount > 0) = undo), 0) AS outgo FROM fund_move m WHERE {cond}", *a.values)
    rows = await w.db.fetch(f"""SELECT m.id, m.date, m.at, f.name AS fund_name, m.kind, m.amount, m.after, m.undo, m.cash, c.no, p.name AS party_name, i.name AS item_name, coalesce(nullif(m.note, ''), c.note, '') AS note
        FROM fund_move m JOIN fund f ON f.id = m.fund LEFT JOIN cash c ON c.id = m.cash LEFT JOIN party p ON p.id = c.party LEFT JOIN cash_item i ON i.id = c.item
        WHERE {cond} ORDER BY m.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    names = {k: v.name for k, v in CASHES.items()} | {"opening": "期初余额", "adjust": "余额调整"}
    veil = {} if w.cost else {"party_name": None, "no": None, "note": "", "cash": None, "at": None}         # 没有成本权限：看得到账户出了多少钱，看不到付给了谁、对着哪张进货单
    movements = []
    for r in rows:
        entry = dict(r)
        entry["name"] = ("作废" if r["undo"] else "") + names[r["kind"]]
        if r["kind"] in CASHES and CASHES[r["kind"]].party == "supplier":
            entry.update(veil)
        # 即便可查看自己经手的收支，前后两笔余额之差也会暴露别人的流水。
        if w.own:
            entry.pop("after", None)
        movements.append(entry)
    return {"rows": movements, "page": page, "size": size, **sums}


class ItemIn(BaseModel):
    kind: Literal["income", "expense"]
    name: str = Field(min_length=1, max_length=40)
    active: bool = True


@route(router, "GET", "/cash-items")
async def items(w: Work, active: Annotated[bool, Query()] = True):
    return {"rows": [dict(r) for r in await w.db.fetch("SELECT id, kind, name, active FROM cash_item WHERE active OR NOT $1 ORDER BY kind, id", active)]}


@route(router, "POST", "/cash-items", "cash.edit")
async def add_item(w: Work, body: ItemIn):
    return {"id": await w.db.fetchval("INSERT INTO cash_item(company, kind, name) VALUES ($1, $2, $3) RETURNING id", w.company, body.kind, body.name.strip())}


@route(router, "PUT", "/cash-items/{ref}", "cash.edit")
async def edit_item(w: Work, ref: int, body: ItemIn):
    await w.db.execute("UPDATE cash_item SET name = $2, active = $3 WHERE id = $1", ref, body.name.strip(), body.active)
    return {"id": ref}
