"""资料：商品、分类、客户、供应商、仓库、图片、系统设置、日志。"""
import datetime as dt
import secrets
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from pypinyin import Style, lazy_pinyin

from . import engine, storage
from .auth import route
from .customer_prices import tier_prices_for_products
from .db import Args, Work
from .docs import Money, Price, Qty, last_prices
from .rules import ZERO, Stop, cents

router = APIRouter(prefix="/api")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=500)]


def initials(text: str) -> str:
    """农夫山泉 → NFSQ，方便用拼音首字母快速查。"""
    return "".join(lazy_pinyin(text, style=Style.FIRST_LETTER, errors=lambda x: [c for c in x if c.isalnum()])).upper()[:60]


def words(a: Args, q: str, *cols: str) -> list[str]:
    """空格隔开的几个词要都能对上。"""
    return ["(" + " OR ".join(f"{c} ILIKE {p}" for c in cols) + ")" for p in (a(f"%{x}%") for x in q.split()[:5])]


# ---------- 商品 ----------

class UnitIn(BaseModel):
    name: str = Field(min_length=1, max_length=10)
    factor: Annotated[Decimal, Field(ge=Decimal("0.0001"), le=1_000_000, decimal_places=6)]
    barcode: str = Field(default="", max_length=40)
    buy_price: Price = ZERO
    trade_price: Price = ZERO
    retail_price: Price = ZERO


class OpeningIn(BaseModel):
    warehouse: int
    qty: Qty
    price: Price = ZERO


class ProductIn(BaseModel):
    code: str = Field(default="", max_length=40)
    name: str = Field(min_length=1, max_length=100)
    spec: str = Field(default="", max_length=100)
    category: int | None = None
    brand: str = Field(default="", max_length=40)
    unit: str = Field(default="个", min_length=1, max_length=10)
    barcode: str = Field(default="", max_length=40)
    buy_price: Price | None = None
    trade_price: Price = ZERO
    retail_price: Price = ZERO
    min_price: Price = ZERO
    low_stock: Qty = ZERO
    image: int | None = None
    note: str = Field(default="", max_length=500)
    active: bool = True
    units: list[UnitIn] = Field(default=[], max_length=5)
    opening: list[OpeningIn] = Field(default=[], max_length=50)
    version: int | None = None          # 打开时看到的版本，改的时候带上


def unchanged(what: str, seen: int | None, now: int):
    """两个人同时打开同一份资料，后保存的不能把先保存的悄悄改回去。"""
    if seen is not None and seen != now:
        raise Stop(409, f"这个{what}刚刚改过，可能是同事改的，也可能你上一次已经存好了。请关掉重新打开再看", code="changed")


async def next_code(w: Work) -> str:
    while True:
        n = await w.db.fetchval("INSERT INTO counter VALUES ($1, 'product', '2000-01-01', 1) ON CONFLICT (company, name, day) DO UPDATE SET n = counter.n + 1 RETURNING n", w.company)
        code = f"{n:05d}"
        if not await w.db.fetchval("SELECT 1 FROM product WHERE code = $1", code):
            return code


async def save_product(w: Work, b: ProductIn, ref: int | None = None) -> int:
    names = [u.name.strip() for u in b.units]
    if len(set(names)) != len(names) or b.unit in names:
        raise Stop(422, "几个单位的名字不能一样")
    codes = [x for x in [b.barcode.strip(), *(u.barcode.strip() for u in b.units)] if x]
    if len(set(codes)) != len(codes):
        raise Stop(422, "几个单位的条码不能一样")
    if codes:
        clash = await w.db.fetchrow("SELECT p.name FROM product p LEFT JOIN product_unit u ON u.product = p.id WHERE (p.barcode = ANY($1) OR u.barcode = ANY($1)) AND p.id IS DISTINCT FROM $2 LIMIT 1", codes, ref)
        if clash:
            raise Stop(409, f"条码已经用在“{clash['name']}”上")
    row = {"code": b.code.strip(), "name": b.name.strip(), "spec": b.spec.strip(), "category": b.category, "brand": b.brand.strip(), "unit": b.unit.strip(), "barcode": b.barcode.strip(),
           "trade_price": b.trade_price, "retail_price": b.retail_price, "min_price": b.min_price, "low_stock": b.low_stock, "image": b.image, "note": b.note, "active": b.active, "pinyin": initials(b.name)}
    if w.cost and b.buy_price is not None:
        row["buy_price"] = b.buy_price
    if ref is None:
        row["code"] = row["code"] or await next_code(w)
        ref = await w.db.fetchval(f"INSERT INTO product(company, {', '.join(row)}) VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(row)))}) RETURNING id", w.company, *row.values())
        await w.db.execute("INSERT INTO product_cost(company, product, last) VALUES ($1, $2, $3)", w.company, ref, row.get("buy_price", ZERO))
    else:
        await engine.lock_pools(w, {ref})
        old = await w.db.fetchrow("SELECT unit, code, active, buy_price, version FROM product WHERE id = $1 FOR NO KEY UPDATE", ref)
        if old is None:
            raise Stop(404, "找不到这个商品")
        unchanged("商品", b.version, old["version"])
        if old["active"] and not b.active and await w.db.fetchval("SELECT 1 FROM stock WHERE product = $1 AND qty <> 0 LIMIT 1", ref):
            raise Stop(409, "这个商品还有库存，先卖完或者盘成 0 再停用")
        if old["unit"] != row["unit"] and await w.db.fetchval("SELECT 1 FROM doc_line WHERE product = $1 LIMIT 1", ref):
            raise Stop(409, "已经开过单，基本单位不能再改")
        row["code"] = row["code"] or old["code"]
        await w.db.execute(f"UPDATE product SET {', '.join(f'{c} = ${i + 2}' for i, c in enumerate(row))}, version = version + 1 WHERE id = $1", ref, *row.values())
        if "buy_price" in row:         # 还没进过货时，成本按资料里的进价估，进价后来补上就跟着改
            await w.db.execute("UPDATE product_cost SET last = $2 WHERE product = $1 AND last = $3", ref, row["buy_price"], old["buy_price"])
    keep = {r["name"]: r["buy_price"] for r in await w.db.fetch("DELETE FROM product_unit WHERE product = $1 RETURNING name, buy_price", ref)}
    for u in b.units:
        await w.db.execute("INSERT INTO product_unit VALUES ($1, $2, $3, $4, $5, $6, $7, $8)", w.company, ref, u.name.strip(), u.factor, u.barcode.strip(), u.buy_price if w.cost else keep.get(u.name.strip(), ZERO), u.trade_price, u.retail_price)
    return ref


@route(router, "POST", "/products", "product.edit")
async def add_product(w: Work, body: ProductIn):
    ref = await save_product(w, body)
    await w.log("新建商品", body.name)
    for o in body.opening:
        if o.qty > 0:
            await open_stock(w, o.warehouse, [(ref, body.name, body.spec, body.unit, o.qty, o.price if w.cost else ZERO)])
    return {"id": ref}


async def open_stock(w: Work, warehouse: int, goods: list[tuple]):
    """期初库存就是一张“其他入库单”，以后查流水能看到从哪来的。"""
    w.need("stock.edit")
    w.in_warehouse(warehouse)
    no = await engine.next_no(w, "stock_in", "QR", w.today)
    amounts = [cents(q * p) for *_, q, p in goods]
    ref = await w.db.fetchval("INSERT INTO doc(company, type, no, key, date, warehouse, goods, total, reason, maker, note) VALUES ($1, 'stock_in', $2, $3, $4, $5, $6, $6, 'opening', $7, '期初库存') RETURNING id",
                              w.company, no, "opening-" + secrets.token_hex(12), w.today, warehouse, sum(amounts, ZERO), w.account)
    for n, ((pid, name, spec, unit, qty, price), amount) in enumerate(zip(goods, amounts), 1):
        await w.db.execute("INSERT INTO doc_line(company, doc, n, product, name, spec, unit, qty, base, price, amount) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $8, $9, $10)", w.company, ref, n, pid, name, spec, unit, qty, price, amount)
    await engine.approve(w, ref)


@route(router, "PUT", "/products/{ref}", "product.edit")
async def edit_product(w: Work, ref: int, body: ProductIn):
    await save_product(w, body, ref)
    await w.log("修改商品", body.name)
    return {"id": ref}


def veil(w: Work, x: dict) -> dict:
    if not w.cost:
        for f in ("buy_price", "cost", "value", "last"):
            x.pop(f, None)
        for u in x.get("units") or []:
            u.pop("buy_price", None)
    return x


@route(router, "GET", "/products")
async def products(w: Work, q: str = "", category: int | None = None, active: bool = True, code: str = "", ids: str = "", warehouse: int | None = None, party: int | None = None,
                   kind: Literal["", "sale", "purchase"] = "", stock: Literal["", "low", "zero", "have", "minus"] = "", hot: bool = False, page: Page = 1, size: Size = 30):
    """商品列表，也给开单选商品用：带上仓库就返回这个仓的库存，带上往来单位就返回上次成交价。hot 是常卖的排前面。"""
    if party and kind == "sale" and w.own and not party_mine(w, await w.db.fetchrow("SELECT kind, salesman FROM party WHERE id = $1", party) or {"kind": "customer", "salesman": 0}):
        party = None          # 别人的客户买过什么、成交过什么价，不给看
    a = Args(w.warehouses)
    where = [f"p.id = ANY({a([int(x) for x in ids.split(',') if x.isdigit()])})" if ids else f"p.active = {a(active)}"]      # 单上已经有的商品，停用了也要查得到
    if code:
        c = a(code.strip())
        where.append(f"(p.barcode = {c} OR p.code = {c} OR EXISTS (SELECT 1 FROM product_unit u WHERE u.product = p.id AND u.barcode = {c}))")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    if category is not None:
        where.append(f"p.category = {a(category)}")
    wh = a(warehouse)
    qty = f"coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product = p.id AND ({wh}::bigint IS NULL OR s.warehouse = {wh}) AND ($1::bigint[] IS NULL OR s.warehouse = ANY($1))), 0)"
    if stock:
        where.append({"low": f"p.low_stock > 0 AND {qty} < p.low_stock", "zero": f"{qty} = 0", "have": f"{qty} > 0", "minus": f"{qty} < 0"}[stock])
    cond = " AND ".join(where)
    count = await w.db.fetchrow(f"SELECT count(*) AS count FROM product p WHERE {cond} AND ({wh}::bigint IS NULL OR $1::bigint[] IS NULL OR true)", *a.values)      # 最后一段只是告诉数据库参数类型
    exact = f"({a(q.strip())} IN (p.code, p.barcode)) DESC, " if q.strip() else ""      # 编号或条码正好等于输入内容的排最前面
    heat, order = "", "p.id DESC"
    if hot:          # 只数最近几百张单，单据再多也一样快。这个客户常买的最前，其次是大家常卖的
        t = a("purchase" if kind == "purchase" else "sale")
        recent = lambda more, n: f"(SELECT l.product, count(*) AS n FROM (SELECT id FROM doc WHERE type = {t} AND status = 'done'{more} ORDER BY date DESC{'' if more else ', id DESC'} LIMIT {n}) d CROSS JOIN LATERAL (SELECT product FROM doc_line WHERE doc = d.id OFFSET 0) l GROUP BY l.product)"      # 按索引的顺序取单，再一张一张查明细
        heat, order = f" LEFT JOIN {recent('', 300)} h ON h.product = p.id", "h.n DESC NULLS LAST, p.id DESC"
        if party and kind:
            heat += f" LEFT JOIN {recent(f' AND party = {a(party)}', 50)} m ON m.product = p.id"
            order = "m.n DESC NULLS LAST, " + order
    rows = await w.db.fetch(f"""SELECT p.id, p.code, p.name, p.spec, p.category, c.name AS category_name, p.brand, p.unit, p.barcode, p.buy_price, p.trade_price, p.retail_price, p.min_price, p.low_stock, p.image, p.note, p.active,
        {qty} AS stock, CASE WHEN k.qty > 0 THEN round(k.value / k.qty, 4) ELSE k.last END AS cost,
        (SELECT coalesce(json_agg(json_build_object('name', u.name, 'factor', u.factor::text, 'barcode', u.barcode, 'buy_price', u.buy_price::text, 'trade_price', u.trade_price::text, 'retail_price', u.retail_price::text) ORDER BY u.factor), '[]') FROM product_unit u WHERE u.product = p.id) AS units
        FROM product p LEFT JOIN category c ON c.id = p.category LEFT JOIN product_cost k ON k.product = p.id{heat} WHERE {cond} ORDER BY {exact}{order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    out = [veil(w, dict(r)) for r in rows]
    if party and kind and out and (kind == "sale" or w.cost):
        last = {}
        for r in await last_prices(w, kind, party, [x["id"] for x in out]):
            last.setdefault(r["product"], {})[r["unit"]] = r["price"]
        for x in out:
            x["last_price"] = last.get(x["id"], {})
    if party and kind == "sale" and out and (w.can("sale.edit") or w.can("sale.view") or w.can("customer.edit")):
        tiered = await tier_prices_for_products(w, party, out)
        for x in out:
            x["tier_price"] = tiered.get(x["id"], {})
    return {"rows": out, "page": page, "size": size, **count}


@route(router, "GET", "/products/{ref}")
async def product(w: Work, ref: int):
    r = await w.db.fetchrow("SELECT p.*, c.name AS category_name, k.qty AS total, k.value, CASE WHEN k.qty > 0 THEN round(k.value / k.qty, 4) ELSE k.last END AS cost FROM product p LEFT JOIN category c ON c.id = p.category LEFT JOIN product_cost k ON k.product = p.id WHERE p.id = $1", ref)
    if r is None:
        raise Stop(404, "找不到这个商品")
    out = dict(r) | {"units": [dict(u) for u in await w.db.fetch("SELECT name, factor, barcode, buy_price, trade_price, retail_price FROM product_unit WHERE product = $1 ORDER BY factor", ref)],
                     "stocks": [dict(s) for s in await w.db.fetch("SELECT h.id AS warehouse, h.name, coalesce(s.qty, 0) AS qty FROM warehouse h LEFT JOIN stock s ON s.warehouse = h.id AND s.product = $1 WHERE (h.active OR s.qty <> 0) AND ($2::bigint[] IS NULL OR h.id = ANY($2)) ORDER BY h.is_default DESC, h.id", ref, w.warehouses)]}
    out.pop("company")
    if w.warehouses is not None:
        out["total"] = sum((s["qty"] for s in out["stocks"]), ZERO)
        out.pop("value", None)
    out["used"] = bool(await w.db.fetchval("SELECT 1 FROM doc_line WHERE product = $1 LIMIT 1", ref))
    return veil(w, out)


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    sort: int = 0


@route(router, "GET", "/categories")
async def categories(w: Work):
    return {"rows": [dict(r) for r in await w.db.fetch("SELECT c.id, c.name, c.sort, (SELECT count(*) FROM product p WHERE p.category = c.id AND p.active) AS products FROM category c ORDER BY c.sort, c.id")]}


@route(router, "POST", "/categories", "product.edit")
async def add_category(w: Work, body: CategoryIn):
    return {"id": await w.db.fetchval("INSERT INTO category(company, name, sort) VALUES ($1, $2, $3) RETURNING id", w.company, body.name.strip(), body.sort)}


@route(router, "PUT", "/categories/{ref}", "product.edit")
async def edit_category(w: Work, ref: int, body: CategoryIn):
    await w.db.execute("UPDATE category SET name = $2, sort = $3 WHERE id = $1", ref, body.name.strip(), body.sort)
    return {"id": ref}


@route(router, "DELETE", "/categories/{ref}", "product.edit")
async def drop_category(w: Work, ref: int):
    if await w.db.fetchval("SELECT 1 FROM product WHERE category = $1 LIMIT 1", ref):
        raise Stop(409, "这个分类下还有商品，先把商品改到别的分类")
    await w.db.execute("DELETE FROM category WHERE id = $1", ref)
    return {"ok": True}


# ---------- 客户和供应商 ----------

class PartyIn(BaseModel):
    kind: Literal["customer", "supplier"]
    name: str = Field(min_length=1, max_length=80)
    contact: str = Field(default="", max_length=40)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=200)
    level: Literal["trade", "retail"] = "trade"
    salesman: int | None = None
    credit_limit: Money | None = None
    note: str = Field(default="", max_length=500)
    active: bool = True
    opening: Annotated[Decimal, Field(max_digits=14, decimal_places=2)] | None = None       # 期初欠款，负数表示预收或预付；修改资料时不传就不动
    version: int | None = None


async def opening_of(w: Work, party: int) -> Decimal:
    return await w.db.fetchval("SELECT (SELECT coalesce(sum(total), 0) FROM doc WHERE party = $1 AND type = 'debt' AND status = 'done') - (SELECT coalesce(sum(amount), 0) FROM cash WHERE party = $1 AND type IN ('pre_in', 'pre_out') AND status = 'done')", party)


def opening_gate(w: Work, kind: str):
    w.need("cash.edit")
    if kind == "supplier":
        w.need_cost()


async def set_opening(w: Work, party: int, kind: str, amount: Decimal):
    """启用系统前的账。还欠着的做成一张“期初欠款”，以后收付款时核销它；多付的做成一笔预收或预付，以后开单自动抵。填错了再改，旧的作废重做。"""
    opening_gate(w, kind)
    await engine.lock_party(w, party)
    day = await w.db.fetchval("SELECT min(date) FROM party_move WHERE party = $1 AND kind IN ('debt', 'pre_in', 'pre_out')", party) or w.today      # 改数不改日期，以前的对账单才对得上
    for d in await w.db.fetch("SELECT id FROM doc WHERE party = $1 AND type = 'debt' AND status = 'done'", party):
        await engine.void_doc(w, d["id"])
    for c in await w.db.fetch("SELECT id FROM cash WHERE party = $1 AND type IN ('pre_in', 'pre_out') AND status = 'done'", party):
        await engine.void_cash(w, c["id"])
    key = "opening-" + secrets.token_hex(12)
    if amount > 0:
        no = await engine.next_no(w, "debt", "QK", day)
        await engine.approve(w, await w.db.fetchval("INSERT INTO doc(company, type, no, key, date, party, goods, total, maker, note) VALUES ($1, 'debt', $2, $3, $4, $5, $6, $6, $7, '启用前的欠款') RETURNING id", w.company, no, key, day, party, amount, w.account))
    elif amount < 0:
        await engine.post_cash(w, type="pre_in" if kind == "customer" else "pre_out", key=key, day=day, funds=[], amount=-amount, party=party, auto=True, note="启用前多付的")


def credit_gate(w: Work, old: Decimal | None, new: Decimal | None) -> str:
    """欠款额度是用来管销售员的，改它要有超额度开单的权限。返回写进日志的说明。"""
    if old == new:
        return ""
    if not w.can("credit.over"):
        raise Stop(403, "你没有改欠款额度的权限")
    return f"欠款额度 {'不限' if old is None else engine.yuan(old)} → {'不限' if new is None else engine.yuan(new)}"


@route(router, "POST", "/parties")
async def add_party(w: Work, body: PartyIn):
    w.need(body.kind + ".edit")
    change = credit_gate(w, None, body.credit_limit)
    ref = await w.db.fetchval("""INSERT INTO party(company, kind, name, contact, phone, address, level, salesman, credit_limit, note, pinyin) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING id""",
                              w.company, body.kind, body.name.strip(), body.contact, body.phone, body.address, body.level, body.salesman or (w.account if w.own else None), body.credit_limit, body.note, initials(body.name))
    if body.opening:
        await set_opening(w, ref, body.kind, body.opening)
    await w.log("新建客户" if body.kind == "customer" else "新建供应商", body.name, change)
    return {"id": ref}


def party_mine(w: Work, p) -> bool:
    return not w.own or p["kind"] != "customer" or p["salesman"] in (None, w.account)


@route(router, "PUT", "/parties/{ref}")
async def edit_party(w: Work, ref: int, body: PartyIn):
    old = await w.db.fetchrow("SELECT kind, is_default, active, salesman, credit_limit, version FROM party WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None or old["kind"] != body.kind:
        raise Stop(404, "找不到这个往来单位")
    w.need(body.kind + ".edit")
    if not party_mine(w, old):
        raise Stop(403, "这个客户不归你管")
    unchanged("客户" if body.kind == "customer" else "供应商", body.version, old["version"])
    was, change = await opening_of(w, ref), credit_gate(w, old["credit_limit"], body.credit_limit)
    if body.opening is not None:
        opening_gate(w, body.kind)          # 填得和原来一样也要先查权限，不然能一个个试出来
    if body.opening is not None and body.opening != was:
        await set_opening(w, ref, body.kind, body.opening)
        change = "，".join(x for x in (f"期初欠款 {engine.yuan(was)} → {engine.yuan(body.opening)}", change) if x)
    if not body.active and old["is_default"]:
        raise Stop(409, "默认客户不能停用")
    if not body.active and old["active"] and await w.db.fetchval("SELECT balance FROM party WHERE id = $1", ref):
        raise Stop(409, "账还没结清，不能停用")
    await w.db.execute("UPDATE party SET name = $2, contact = $3, phone = $4, address = $5, level = $6, salesman = $7, credit_limit = $8, note = $9, active = $10, pinyin = $11, version = version + 1 WHERE id = $1",
                       ref, body.name.strip(), body.contact, body.phone, body.address, body.level, old["salesman"] if w.own else body.salesman, body.credit_limit, body.note, body.active, initials(body.name))
    await w.log("修改客户" if body.kind == "customer" else "修改供应商", body.name, change, body.kind == "supplier")
    return {"id": ref}


def heat(a: Args, kind: str) -> str:
    """最近 500 张单里和谁来往得多。"""
    t = a("sale" if kind == "customer" else "purchase")
    return f" LEFT JOIN (SELECT party, count(*) AS n FROM (SELECT party FROM doc WHERE type = {t} AND status = 'done' ORDER BY date DESC, id DESC LIMIT 500) x GROUP BY party) h ON h.party = p.id"


@route(router, "GET", "/parties")
async def parties(w: Work, kind: Literal["customer", "supplier"], q: str = "", active: bool = True, owe: bool = False, hot: bool = False, page: Page = 1, size: Size = 30):
    """hot 是开单选人用：最近常来往的排前面。"""
    if not (w.can(kind + ".edit") or w.can("cash.view") or w.can(("sale" if kind == "customer" else "buy") + ".view")):
        w.need(kind + ".edit")
    a, debts = Args(kind, active), w.debts(kind)
    where = ["p.kind = $1", "p.active = $2", *words(a, q, "p.name", "p.pinyin", "p.phone", "p.contact")]
    if owe and debts:
        where.append("p.balance <> 0")
    if w.own and kind == "customer":
        where.append(f"(p.salesman IS NULL OR p.salesman = {a(w.account)})")
    cond = " AND ".join(where)
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, coalesce(sum(p.balance) FILTER (WHERE p.balance > 0), 0) AS owed, coalesce(-sum(p.balance) FILTER (WHERE p.balance < 0), 0) AS advance FROM party p WHERE {cond}", *a.values)
    rows = await w.db.fetch(f"""SELECT p.id, p.kind, p.name, p.contact, p.phone, p.address, p.level, p.salesman, m.name AS salesman_name, p.credit_limit, p.balance, p.is_default, p.note, p.active
        FROM party p LEFT JOIN member m ON m.account = p.salesman{heat(a, kind) if hot else ''} WHERE {cond} ORDER BY {'abs(p.balance) DESC, ' if owe and debts else ''}p.is_default DESC, {'h.n DESC NULLS LAST, ' if hot else ''}p.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    out = [dict(r) for r in rows]
    if not debts:
        for x in out:
            x.pop("balance")
        return {"rows": out, "page": page, "size": size, "count": sums["count"]}
    return {"rows": out, "page": page, "size": size, **sums}


# ---------- 仓库 ----------

class WarehouseIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=200)
    is_default: bool = False
    active: bool = True


@route(router, "GET", "/warehouses")
async def warehouses(w: Work, all: bool = False):
    """all 给调拨选对方仓库用，只返回名字。"""
    rows = await w.db.fetch("SELECT id, name, phone, address, is_default, active FROM warehouse WHERE $1 OR $2::bigint[] IS NULL OR id = ANY($2) ORDER BY active DESC, is_default DESC, id", all, w.warehouses)
    return {"rows": [dict(r) for r in rows]}


async def save_warehouse(w: Work, b: WarehouseIn, ref: int | None):
    if b.is_default:
        if not b.active:
            raise Stop(409, "默认仓库不能停用")
        await w.db.execute("UPDATE warehouse SET is_default = false WHERE is_default")
    if ref is None:
        return await w.db.fetchval("INSERT INTO warehouse(company, name, phone, address, is_default) VALUES ($1, $2, $3, $4, $5) RETURNING id", w.company, b.name.strip(), b.phone, b.address, b.is_default)
    old = await w.db.fetchrow("SELECT is_default, active FROM warehouse WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个仓库")
    if not b.active and old["active"] and await w.db.fetchval("SELECT 1 FROM stock WHERE warehouse = $1 AND qty <> 0 LIMIT 1", ref):
        raise Stop(409, "仓库里还有货，先调走或盘掉再停用")
    await w.db.execute("UPDATE warehouse SET name = $2, phone = $3, address = $4, is_default = $5, active = $6 WHERE id = $1", ref, b.name.strip(), b.phone, b.address, b.is_default, b.active)
    if not await w.db.fetchval("SELECT 1 FROM warehouse WHERE is_default AND active"):
        raise Stop(409, "至少要留一个默认仓库")
    return ref


@route(router, "POST", "/warehouses", "setting.edit")
async def add_warehouse(w: Work, body: WarehouseIn):
    ref = await save_warehouse(w, body, None)
    await w.log("新建仓库", body.name)
    return {"id": ref}


@route(router, "PUT", "/warehouses/{ref}", "setting.edit")
async def edit_warehouse(w: Work, ref: int, body: WarehouseIn):
    await save_warehouse(w, body, ref)
    await w.log("修改仓库", body.name)
    return {"id": ref}


# ---------- 图片 ----------

async def take(request: Request, most: int, words: str) -> bytes:
    """收上传的内容。太大的也先收完再拒绝：浏览器还在发就回话，连接可能断掉，用户看到的会是“网络不通”，而不是真正的原因。"""
    body, size = bytearray(), 0
    async for part in request.stream():
        size += len(part)
        if size <= most:
            body += part
        elif size > most * 20:
            break
    if size > most:
        raise Stop(413, words)
    return bytes(body)


KINDS = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png", b"RIFF": "image/webp"}


@route(router, "POST", "/files")
async def upload(w: Work, request: Request):
    """前端先压缩再传，单张不超过 2 MB。只认图片，靠文件头判断，不信扩展名。"""
    if not (w.can("product.edit") or w.can("setting.edit")):
        w.need("product.edit")
    body = await take(request, 2 * 1024 * 1024, "图片太大，请换一张小一点的")
    kind = next((v for k, v in KINDS.items() if body.startswith(k)), None)
    if kind is None or (kind == "image/webp" and body[8:12] != b"WEBP"):
        raise Stop(415, "只能上传 JPG、PNG 或 WebP 图片")
    name = await storage.save(w.company, body, kind)
    return {"id": await w.db.fetchval("INSERT INTO file(company, kind, size, maker, name) VALUES ($1, $2, $3, $4, $5) RETURNING id", w.company, kind, len(body), w.account, name)}


@route(router, "GET", "/files/{ref}")
async def download(w: Work, ref: int):
    r = await w.db.fetchrow("SELECT kind, name FROM file WHERE id = $1", ref)
    if r is None:
        raise Stop(404, "图片不存在")
    return picture(w.company, r["name"], r["kind"])


async def picture(company: int, name: str, kind: str) -> Response:
    body = await storage.load(company, name)
    if body is None:
        raise Stop(404, "图片不存在")
    return Response(body, media_type=kind, headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


# ---------- 设置和日志 ----------

class SettingsIn(BaseModel):
    auto_approve: bool | None = None
    allow_negative: bool | None = None
    price_memory: bool | None = None
    points_rate: Decimal | None = Field(None, ge=0, le=10000, decimal_places=4)
    lock_date: dt.date | Literal[""] | None = None
    print_title: str | None = Field(default=None, max_length=80)
    print_phone: str | None = Field(default=None, max_length=80)
    print_address: str | None = Field(default=None, max_length=200)
    print_foot: str | None = Field(default=None, max_length=300)
    name: str | None = Field(default=None, min_length=1, max_length=80)


@route(router, "PUT", "/settings", "setting.edit")
async def save_settings(w: Work, body: SettingsIn):
    new = body.model_dump(exclude_none=True, mode="json")
    if name := new.pop("name", None):
        await w.db.execute("UPDATE tenant SET name = $2 WHERE id = $1", w.company, name.strip())
    if new:
        await w.db.execute("UPDATE tenant SET settings = settings || $2 WHERE id = $1", w.company, new)
    labels = {"auto_approve": "保存就生效", "allow_negative": "允许负库存", "price_memory": "记住上次成交价", "lock_date": "结账日期", "points_rate": "积分比例"}
    await w.log("修改设置", "", "，".join(f"{labels.get(k, k)}={v}" for k, v in new.items()))
    return {"ok": True}


@route(router, "GET", "/logs", "log.view")
async def logs(w: Work, q: str = "", account: int | None = None, since: dt.date | None = None, until: dt.date | None = None, page: Page = 1, size: Size = 50):
    a = Args(w.cost)
    where = ["true", *words(a, q, "action", "target", "detail", "name")]
    if account:
        where.append(f"account = {a(account)}")
    if since:
        where.append(f"at >= {a(since)}::date")
    if until:
        where.append(f"at < {a(until)}::date + 1")
    cond = " AND ".join(where)
    source = "(SELECT id, at, account, name, action, target, CASE WHEN secret AND NOT $1 THEN '' ELSE detail END AS detail FROM log) l"
    count = await w.db.fetchval(f"SELECT count(*) FROM {source} WHERE {cond} AND ($1::boolean OR true)", *a.values)
    rows = await w.db.fetch(f"SELECT id, at, name, action, target, detail FROM {source} WHERE {cond} ORDER BY id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}", *a.values)
    return {"rows": [dict(r) for r in rows], "page": page, "size": size, "count": count}
