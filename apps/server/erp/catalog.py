"""资料：商品、分类、客户、供应商、仓库、图片、系统设置、日志。"""
import datetime as dt
import secrets
from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from . import attachments, directory, engine, storage
from .auth import route
from .customer_prices import tier_prices_for_products
from .db import Args, Work, platform
from .docs import DOC_HANDLERS, Money, Price, Qty, last_prices, price_history_allowed
from .report_scope import MEMBERS
from .rules import CASHES, DOCS, VOUCHER_PREFIXES, ZERO, Stop, cents, initials

router = APIRouter(prefix="/api")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=500)]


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
    batched: bool = False
    serialized: bool = False
    shelf_days: int | None = Field(None, ge=1, le=36500)
    secondary_unit: str = Field("", max_length=10)
    location: str = Field("", max_length=80)
    attributes: dict[Annotated[str, Field(min_length=1, max_length=30)], Annotated[str, Field(min_length=1, max_length=60)]] = Field({}, max_length=10)
    family: str = Field("", max_length=64)
    sale_unit: str = Field("", max_length=10)
    buy_unit: str = Field("", max_length=10)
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


def check_tracking(w, row, old):
    for key, setting, title in (
        ("batched", "batch_enabled", "批次"),
        ("serialized", "serial_enabled", "串码"),
        ("secondary_unit", "secondary_enabled", "副数量"),
    ):
        if row.get(key) and row[key] != old.get(key) and not w.settings.get(setting, True):
            raise Stop(422, f"请先在经营参数开启{title}管理")
    if row.get("shelf_days") and not row.get("batched", old.get("batched")):
        raise Stop(422, "请先开启批次管理，再填写保质期")


def check_prices(w: Work, item, old=None):
    # 降低录入精度后，允许保留原价修改其他资料，不静默舍入。
    for key, label in (("buy_price", "进价"), ("trade_price", "批发价"), ("retail_price", "零售价"), ("min_price", "最低售价")):
        value = getattr(item, key, None)
        if value is not None and value != round(value, w.price_digits) and (old is None or old[key] != value):
            raise Stop(422, f"{label}最多 {w.price_digits} 位小数")


async def save_product(w: Work, b: ProductIn, ref: int | None = None) -> int:
    if b.image and not await w.db.fetchval("SELECT 1 FROM file WHERE id=$1 AND purpose=''", b.image):
        raise Stop(422, "请重新上传商品图片")
    if len(b.units) > 3 and (
        ref is None or len(b.units) > await w.db.fetchval("SELECT count(*) FROM product_unit WHERE product=$1", ref)
    ):
        raise Stop(422, "一个基本单位最多新增三个换算单位")
    names = [u.name.strip() for u in b.units]
    if not b.name.strip() or not b.unit.strip() or any(not name for name in names):
        raise Stop(422, "请填写商品名称和计量单位")
    attrs = {k.strip(): v.strip() for k, v in b.attributes.items()}
    if len(attrs) != len(b.attributes):
        raise Stop(422, "属性名不能重复")
    if any(not k or not v for k, v in attrs.items()):
        raise Stop(422, "属性名和选项不能为空")
    if len(set(names)) != len(names) or b.unit.strip() in names:
        raise Stop(422, "几个单位的名字不能一样")
    codes = [x for x in [b.barcode.strip(), *(u.barcode.strip() for u in b.units)] if x]
    if len(set(codes)) != len(codes):
        raise Stop(422, "几个单位的条码不能一样")
    # 批量建单品和单个编辑共用同一把企业锁，防止并发把主、副单位写成同一码。
    distinct_codes = codes and not w.settings.get("duplicate_barcode")
    distinct_goods = not w.settings.get("duplicate_goods", True)
    if distinct_codes or distinct_goods:
        await w.db.execute("SELECT pg_advisory_xact_lock(~$1::bigint)", w.company)
    old = None
    if ref is not None:
        await engine.lock_pools(w, {ref})
        old = await w.db.fetchrow(
            """SELECT unit, code, active, buy_price, trade_price, retail_price, min_price, version, batched, serialized,
            secondary_unit, sale_unit, buy_unit, require_expiry, name, spec, attributes, barcode,
            ARRAY(SELECT barcode FROM product_unit WHERE product=p.id AND barcode<>'') AS unit_codes
            FROM product p WHERE id=$1 FOR NO KEY UPDATE""",
            ref,
        )
        if old is None:
            raise Stop(404, "找不到这个商品")
        unchanged("商品", b.version, old["version"])
        # 政策收紧后，保留旧身份的档案仍能改价、补资料或停用。新引入的重名、重码照常拒绝。
        if "attributes" not in b.model_fields_set:
            attrs = old["attributes"]
        if (old["name"], old["spec"], old["attributes"]) == (b.name.strip(), b.spec.strip(), attrs):
            distinct_goods = False
        if distinct_codes:
            codes = [code for code in codes if code not in (old["barcode"], *old["unit_codes"])]
            distinct_codes = bool(codes)
    check_prices(w, b, old)
    if distinct_goods and await w.db.fetchval(
        """SELECT 1 FROM product
        WHERE name=$1 AND spec=$2 AND attributes=$3 AND id IS DISTINCT FROM $4 LIMIT 1""",
        b.name.strip(),
        b.spec.strip(),
        attrs,
        ref,
    ):
        raise Stop(409, "已有同名、同规格和同属性的商品")
    if distinct_codes:
        clash = await w.db.fetchrow(
            """SELECT p.name FROM product p WHERE p.barcode<>'' AND p.barcode=ANY($1)
            AND p.id IS DISTINCT FROM $2 UNION ALL
            SELECT p.name FROM product_unit u JOIN product p ON p.id=u.product
            WHERE u.barcode<>'' AND u.barcode=ANY($1) AND u.product IS DISTINCT FROM $2 LIMIT 1""",
            codes,
            ref,
        )
        if clash:
            raise Stop(409, f"条码已经用在“{clash['name']}”上")
    row = {
        "code": b.code.strip(),
        "name": b.name.strip(),
        "spec": b.spec.strip(),
        "category": b.category,
        "brand": b.brand.strip(),
        "unit": b.unit.strip(),
        "barcode": b.barcode.strip(),
        "trade_price": b.trade_price,
        "retail_price": b.retail_price,
        "min_price": b.min_price,
        "low_stock": b.low_stock,
        "image": b.image,
        "note": b.note,
        "active": b.active,
        "pinyin": initials(b.name),
    }
    if b.opening and not b.active:
        raise Stop(422, "停用商品不能填期初库存")
    if b.opening and (b.batched or b.serialized or b.secondary_unit):
        raise Stop(422, "请在期初库存单中填写批次、串码或副数量")
    optional = ("batched", "shelf_days", "serialized", "secondary_unit", "attributes", "location", "family", "sale_unit", "buy_unit")
    row.update({f: getattr(b, f) for f in optional if ref is None or f in b.model_fields_set})
    if "attributes" in row:
        row["attributes"] = attrs
    for key in ("sale_unit", "buy_unit", "secondary_unit"):
        if key in row:
            if row[key] and not row[key].strip():
                raise Stop(422, "单位名称不能为空")
            row[key] = row[key].strip()
    units = [row["unit"], *names]
    current = dict(old or {}) | row
    if any(v and v not in units for v in (current["sale_unit"], current["buy_unit"])):
        raise Stop(422, "默认购销单位必须是商品的一个单位")
    if current["secondary_unit"] in units:
        raise Stop(422, "独立副数量单位不能和换算单位重复")
    if ref is None:
        row["require_expiry"] = w.settings.get("require_expiry", True) or bool(b.shelf_days)
        check_tracking(w, row, {})
    if w.cost and b.buy_price is not None:
        row["buy_price"] = b.buy_price
    if ref is None:
        row["code"] = row["code"] or await next_code(w)
        ref = await w.db.fetchval(
            f"INSERT INTO product(company, {', '.join(row)}) VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(row)))}) RETURNING id",
            w.company,
            *row.values(),
        )
        await w.db.execute(
            "INSERT INTO product_cost(company, product, last) VALUES ($1, $2, $3)", w.company, ref, row.get("buy_price", ZERO)
        )
    else:
        check_tracking(w, row, old)
        if row.get("batched") and not old["batched"]:
            row["require_expiry"] = w.settings.get("require_expiry", True) or bool(b.shelf_days)
        if old["active"] and not b.active and await w.db.fetchval("SELECT 1 FROM stock WHERE product = $1 AND qty <> 0 LIMIT 1", ref):
            raise Stop(409, "这个商品还有库存，先卖完或者盘成 0 再停用")
        if old["unit"] != row["unit"] and await w.db.fetchval("SELECT 1 FROM doc_line WHERE product = $1 LIMIT 1", ref):
            raise Stop(409, "已经开过单，基本单位不能再改")
        tracking_changed = any(row.get(f, old[f]) != old[f] for f in ("batched", "serialized", "secondary_unit"))
        if tracking_changed and await w.db.fetchval("SELECT 1 FROM doc_line WHERE product=$1 LIMIT 1", ref):
            raise Stop(409, "已开过单，不能改追溯方式或副数量单位，请另建商品")
        # 编号没改就不写。它在唯一索引里，写了要占更重的锁，会和正在用这个商品的单据、套餐互相等
        if row["code"] in ("", old["code"]):
            del row["code"]
        await w.db.execute(
            f"UPDATE product SET {', '.join(f'{c} = ${i + 2}' for i, c in enumerate(row))}, version = version + 1 WHERE id = $1",
            ref,
            *row.values(),
        )
        if "buy_price" in row:  # 还没进过货时，成本按资料里的进价估，进价后来补上就跟着改
            await w.db.execute(
                "UPDATE product_cost SET last = $2 WHERE product = $1 AND last = $3", ref, row["buy_price"], old["buy_price"]
            )
    keep = {
        r["name"]: r
        for r in await w.db.fetch(
            "DELETE FROM product_unit WHERE product = $1 RETURNING name, buy_price, trade_price, retail_price", ref
        )
    }
    for u in b.units:
        prior = keep.get(u.name.strip())
        check_prices(w, u, prior)
        await w.db.execute(
            "INSERT INTO product_unit VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            w.company,
            ref,
            u.name.strip(),
            u.factor,
            u.barcode.strip(),
            u.buy_price if w.cost else prior["buy_price"] if prior else ZERO,
            u.trade_price,
            u.retail_price,
        )
    return ref


class Variants(BaseModel):
    products: list[ProductIn] = Field(min_length=1, max_length=100)


@route(router, "POST", "/variants", "product.edit")
async def variants(w: Work, body: Variants):
    combinations = {tuple(sorted((k.strip(), v.strip()) for k, v in p.attributes.items())) for p in body.products}
    if () in combinations or len(combinations) != len(body.products):
        raise Stop(422, "每个单品要有不同的属性组合")
    family = secrets.token_hex(12)
    ids = [(await add_product(w, p.model_copy(update={"family": family})))["id"] for p in body.products]
    return {"family": family, "ids": ids}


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
    if not w.settings["auto_approve"]:
        w.need("stock.approve")
    w.in_warehouse(warehouse)
    for *_, qty, price in goods:
        if qty != round(qty, w.qty_digits):
            raise Stop(422, f"期初数量最多 {w.qty_digits} 位小数")
        if price != round(price, w.price_digits):
            raise Stop(422, f"期初成本最多 {w.price_digits} 位小数")
    no = await engine.next_no(w, "stock_in", "QR", w.today)
    amounts = [cents(q * p) for *_, q, p in goods]
    ref = await w.db.fetchval("INSERT INTO doc(company, type, no, key, date, warehouse, goods, total, reason, maker, note, store) VALUES ($1, 'stock_in', $2, $3, $4, $5, $6, $6, 'opening', $7, '期初库存', (SELECT store FROM warehouse WHERE id=$5)) RETURNING id",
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
async def products(
    w: Work,
    q: str = "",
    category: int | None = None,
    active: bool = True,
    code: str = "",
    ids: str = "",
    locations: str = "",
    warehouse: int | None = None,
    party: int | None = None,
    kind: Literal["", "sale", "purchase"] = "",
    stock: Literal["", "low", "zero", "have", "minus"] = "",
    hot: bool = False,
    brand: str = "",
    location: str = "",
    attribute: str = "",
    page: Page = 1,
    size: Size = 30,
):
    """商品列表，也给开单选商品用：带上仓库就返回这个仓的库存，带上往来单位就返回上次成交价。hot 是常卖的排前面。"""
    if (
        party
        and kind == "sale"
        and w.own
        and not party_mine(
            w, await w.db.fetchrow("SELECT kind, salesman FROM party WHERE id = $1", party) or {"kind": "customer", "salesman": 0}
        )
    ):
        party = None  # 别人的客户买过什么、成交过什么价，不给看
    visible = w.can_query_stock(warehouse)
    if stock:
        w.need("stock.view")
        if not visible:
            return {"rows": [], "count": 0, "page": page, "size": size}
    a = Args(w.stock_warehouses if visible else [])
    where = [
        f"p.id = ANY({a([int(x) for x in ids.split(',') if x.isascii() and x.isdigit() and len(x) <= 18])})" if ids else f"p.active = {a(active)}"
    ]  # 单上已经有的商品，停用了也要查得到
    if code:
        c = a(code.strip())
        # 让三种精确查找各用自己的索引。外层按商品 ID 去重，保留跨商品重码候选。
        where.append(f"""p.id IN (
            SELECT id FROM product WHERE barcode<>'' AND barcode={c}
            UNION ALL SELECT id FROM product WHERE code={c}
            UNION ALL SELECT product FROM product_unit WHERE barcode<>'' AND barcode={c}
        )""")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    if category is not None:
        where.append(f"p.category = {a(category)}")
    for col, val in (("p.brand", brand), ("p.location", location), ("p.attributes::text", attribute)):
        if val.strip():
            where.append(f"{col} ILIKE {a('%' + val.strip() + '%')}")
    wh = a(warehouse)
    qty = f"coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product = p.id AND ({wh}::bigint IS NULL OR s.warehouse = {wh}) AND ($1::bigint[] IS NULL OR s.warehouse = ANY($1))), 0)"
    if stock:
        where.append(
            {"low": f"p.low_stock > 0 AND {qty} < p.low_stock", "zero": f"{qty} = 0", "have": f"{qty} > 0", "minus": f"{qty} < 0"}[stock]
        )
    cond = " AND ".join(where)
    count = await w.db.fetchrow(
        f"SELECT count(*) AS count FROM product p WHERE {cond} AND ({wh}::bigint IS NULL OR $1::bigint[] IS NULL OR true)", *a.values
    )  # 最后一段只是告诉数据库参数类型
    exact = f"({a(q.strip())} IN (p.code, p.barcode)) DESC, " if q.strip() else ""  # 编号或条码正好等于输入内容的排最前面
    heat, order = "", "p.id DESC"
    if hot and price_history_allowed(w, kind):  # 只数最近几百张单，单据再多也一样快。这个客户常买的最前，其次是大家常卖的
        t = a("purchase" if kind == "purchase" else "sale")
        recent = lambda more, n: (
            f"(SELECT l.product, count(*) AS n FROM (SELECT id FROM doc d WHERE type = {t} AND status = 'done'{more} ORDER BY date DESC{'' if more else ', id DESC'} LIMIT {n}) d CROSS JOIN LATERAL (SELECT product FROM doc_line WHERE doc = d.id OFFSET 0) l GROUP BY l.product)"
        )  # 按索引的顺序取单，再一张一张查明细
        heat, order = f" LEFT JOIN {recent('', 300)} h ON h.product = p.id", "h.n DESC NULLS LAST, p.id DESC"
        if party and kind:
            # 店内常卖只影响通用顺序，客户常购不能按他人经手的单据排序。
            own = f" AND {a(w.account)} IN ({DOC_HANDLERS})" if w.own else ""
            heat += f" LEFT JOIN {recent(f' AND party = {a(party)}{own}', 50)} m ON m.product = p.id"
            order = "m.n DESC NULLS LAST, " + order
    rows = await w.db.fetch(
        f"""SELECT p.id, p.code, p.name, p.spec, p.category, c.name AS category_name, p.brand, p.unit, p.barcode, p.buy_price, p.trade_price, p.retail_price, p.min_price, p.low_stock, p.image, p.note, p.active, p.batched, p.serialized, p.require_expiry, p.shelf_days, p.secondary_unit, p.attributes, p.location, p.sale_unit, p.buy_unit, p.family,
        {qty} AS stock, CASE WHEN k.qty > 0 THEN round(k.value / k.qty, {a(max(4, w.price_digits))}) ELSE k.last END AS cost,
        (SELECT coalesce(json_agg(json_build_object('name', u.name, 'factor', u.factor::text, 'barcode', u.barcode, 'buy_price', u.buy_price::text, 'trade_price', u.trade_price::text, 'retail_price', u.retail_price::text) ORDER BY u.factor), '[]') FROM product_unit u WHERE u.product = p.id) AS units
        FROM product p LEFT JOIN category c ON c.id = p.category LEFT JOIN product_cost k ON k.product = p.id{heat} WHERE {cond} ORDER BY {exact}{order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    out = [veil(w, dict(r)) for r in rows]
    if not visible:
        for x in out:
            x.pop("stock", None)
    if ids and locations and out and w.can_query_stock():
        # 同一单商品可分仓，按当前页一次取回选中的仓库，避免每行单独请求。
        selected = {int(v) for v in locations.split(",") if v.isascii() and v.isdigit() and len(v) <= 18}
        if w.stock_warehouses is not None:
            selected.intersection_update(w.stock_warehouses)
        if len(selected) > 500:
            raise Stop(422, "一次最多查 500 个仓库")
        stocks = defaultdict(dict)
        for r in await w.db.fetch(
            """SELECT product,warehouse,qty FROM stock
                WHERE product=ANY($1) AND warehouse=ANY($2) AND qty<>0""",
            [x["id"] for x in out],
            sorted(selected),
        ):
            stocks[r["product"]][str(r["warehouse"])] = r["qty"]
        for x in out:
            x["by_warehouse"] = stocks[x["id"]]
    if party and kind and out and price_history_allowed(w, kind) and (kind == "sale" or w.cost):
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
    r = await w.db.fetchrow(
        "SELECT p.*, c.name AS category_name, k.qty AS total, k.value, CASE WHEN k.qty > 0 THEN round(k.value / k.qty, $2) ELSE k.last END AS cost FROM product p LEFT JOIN category c ON c.id = p.category LEFT JOIN product_cost k ON k.product = p.id WHERE p.id = $1",
        ref, max(4, w.price_digits),
    )
    if r is None:
        raise Stop(404, "找不到这个商品")
    visible = w.can_query_stock()
    out = dict(r) | {
        "units": [
            dict(u)
            for u in await w.db.fetch(
                "SELECT name, factor, barcode, buy_price, trade_price, retail_price FROM product_unit WHERE product = $1 ORDER BY factor",
                ref,
            )
        ],
        "stocks": [
            dict(s)
            for s in await w.db.fetch(
                "SELECT h.id AS warehouse, h.name, coalesce(s.qty, 0) AS qty FROM warehouse h LEFT JOIN stock s ON s.warehouse = h.id AND s.product = $1 WHERE (h.active OR s.qty <> 0) AND ($2::bigint[] IS NULL OR h.id = ANY($2)) ORDER BY h.is_default DESC, h.id",
                ref,
                w.stock_warehouses,
            )
        ] if visible else [],
    }
    out.pop("company")
    if not visible:
        out.pop("total", None)
        out.pop("value", None)
    elif w.stock_warehouses is not None:
        out["total"] = sum((s["qty"] for s in out["stocks"]), ZERO)
        out.pop("value", None)
    out["batches"] = (
        [
            dict(x)
            for x in await w.db.fetch(
                """SELECT s.warehouse, s.batch, l.made, l.expires, s.qty
        FROM trace_stock s JOIN lot l USING(company, product, batch)
        WHERE s.product=$1 AND s.qty>0 AND ($2::bigint[] IS NULL OR s.warehouse=ANY($2))
        ORDER BY l.expires, s.batch, s.warehouse""",
                ref,
                w.stock_warehouses,
            )
        ]
        if visible and r["batched"]
        else []
    )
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
    if not body.name.strip():
        raise Stop(422, "请填写分类名称")
    return {"id": await w.db.fetchval("INSERT INTO category(company, name, sort) VALUES ($1, $2, $3) RETURNING id", w.company, body.name.strip(), body.sort)}


@route(router, "PUT", "/categories/{ref}", "product.edit")
async def edit_category(w: Work, ref: int, body: CategoryIn):
    if not body.name.strip():
        raise Stop(422, "请填写分类名称")
    if not await w.db.fetchval("UPDATE category SET name = $2, sort = $3 WHERE id = $1 RETURNING id", ref, body.name.strip(), body.sort):
        raise Stop(404, "找不到这个分类")
    return {"id": ref}


@route(router, "DELETE", "/categories/{ref}", "product.edit")
async def drop_category(w: Work, ref: int):
    if await w.db.fetchval("SELECT 1 FROM product WHERE category = $1 LIMIT 1", ref):
        raise Stop(409, "这个分类下还有商品，先把商品改到别的分类")
    await w.db.execute("DELETE FROM category WHERE id = $1", ref)
    return {"ok": True}


# ---------- 客户和供应商 ----------

class PartyIn(BaseModel):
    profile: directory.Profile | None = None
    is_default: bool = False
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
    if "employees" in w.scopes:
        raise Stop(403, "职员范围受限时不能修改期初，请由能查看全部职员的财务操作")
    if not w.settings["auto_approve"]:
        w.need("cash.approve")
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


async def party_info(w, body, ref):
    if body.profile:
        if sum(a.default for a in body.profile.addresses) > 1:
            raise Stop(422, "只能指定一个默认地址")
        await w.db.execute("UPDATE party SET profile=$2 WHERE id=$1", ref, body.profile.model_dump())
    if body.is_default:
        if not body.active or w.own or body.kind + "s" in w.scopes:
            raise Stop(403, "停用或数据范围受限时不能设企业默认值")
        await w.db.execute("UPDATE party SET is_default=false WHERE kind=$1 AND is_default AND id<>$2", body.kind, ref)
        await w.db.execute("UPDATE party SET is_default=true WHERE id=$1", ref)


async def check_customer_name(w, body):
    name = body.name.strip()
    if not name:
        raise Stop(422, "请填写往来单位名称")
    if body.kind != "customer" or w.settings.get("duplicate_customer"):
        return
    if "customers" in w.scopes:
        raise Stop(403, "客户范围受限，新增或改名请联系有完整客户范围的职员")
    await w.db.execute("SELECT pg_advisory_xact_lock(~$1::bigint)", w.company)
    if await w.db.fetchval("SELECT 1 FROM party WHERE kind='customer' AND name=$1 LIMIT 1", name):
        raise Stop(409, "已经有同名的往来单位")


def party_gate(w: Work, kind: str):
    w.need(kind + ".edit")
    if kind + "s" in w.scopes:
        raise Stop(403, "往来单位范围受限，新增请联系有完整范围的职员")


@route(router, "POST", "/parties")
async def add_party(w: Work, body: PartyIn):
    party_gate(w, body.kind)
    await directory.check_person(w, body.salesman)
    if w.own and body.salesman not in (None, w.account):
        raise Stop(403, "不能指定其他人的客户")
    await check_customer_name(w,body)
    change = credit_gate(w, None, body.credit_limit)
    ref = await w.db.fetchval("""INSERT INTO party(company, kind, name, contact, phone, address, level, salesman, credit_limit, note, pinyin) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING id""",
                              w.company, body.kind, body.name.strip(), body.contact, body.phone, body.address, body.level, body.salesman or (w.account if w.own else None), body.credit_limit, body.note, initials(body.name))
    await party_info(w, body, ref)
    if body.opening:
        await set_opening(w, ref, body.kind, body.opening)
    await w.log("新建客户" if body.kind == "customer" else "新建供应商", body.name, change)
    return {"id": ref}


def party_mine(w: Work, p) -> bool:
    return not w.own or p["kind"] != "customer" or p["salesman"] in (None, w.account)


@route(router, "PUT", "/parties/{ref}")
async def edit_party(w: Work, ref: int, body: PartyIn):
    old = await w.db.fetchrow("SELECT kind, name, is_default, active, salesman, credit_limit, version FROM party WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None or old["kind"] != body.kind:
        raise Stop(404, "找不到这个往来单位")
    w.need(body.kind + ".edit")
    if not party_mine(w, old):
        raise Stop(403, "这个客户不归你管")
    unchanged("客户" if body.kind == "customer" else "供应商", body.version, old["version"])
    if body.name.strip()!=old["name"]:
        await check_customer_name(w,body)
    change = credit_gate(w, old["credit_limit"], body.credit_limit)
    if body.opening is not None:
        opening_gate(w, body.kind)
        was = await opening_of(w, ref)
        if body.opening != was:
            if was:  # 重做以前已经生效的期初，要能冲销原单。
                w.need("cash.approve")
            await set_opening(w, ref, body.kind, body.opening)
            change = "，".join(x for x in (f"期初欠款 {engine.yuan(was)} → {engine.yuan(body.opening)}", change) if x)
    if not body.active and old["is_default"]:
        raise Stop(409, "默认客户不能停用" if body.kind == "customer" else "默认供应商不能停用")
    if not body.active and (await engine.wallet_of(w,ref))[0]:
        raise Stop(409, "还有储值余额，不能停用")
    if not body.active and old["active"] and await w.db.fetchval("SELECT balance FROM party WHERE id = $1", ref):
        raise Stop(409, "账还没结清，不能停用")
    await w.db.execute("UPDATE party SET name = $2, contact = $3, phone = $4, address = $5, level = $6, salesman = $7, credit_limit = $8, note = $9, active = $10, pinyin = $11, version = version + 1 WHERE id = $1",
                       ref, body.name.strip(), body.contact, body.phone, body.address, body.level, old["salesman"] if w.own else body.salesman, body.credit_limit, body.note, body.active, initials(body.name))
    if not w.own and body.salesman != old["salesman"]:
        await directory.check_person(w,body.salesman)
    await party_info(w, body, ref)
    await w.log("修改客户" if body.kind == "customer" else "修改供应商", body.name, change, body.kind == "supplier")
    return {"id": ref}


def heat(w: Work, a: Args, kind: str) -> str:
    """最近 500 张单里和谁来往得多。"""
    t = a("sale" if kind == "customer" else "purchase")
    mine_only = f" AND {a(w.account)} IN ({DOC_HANDLERS})" if w.own else ""
    return f" LEFT JOIN (SELECT party, count(*) AS n FROM (SELECT party FROM doc d WHERE type = {t} AND status = 'done'{mine_only} ORDER BY date DESC, id DESC LIMIT 500) x GROUP BY party) h ON h.party = p.id"


@route(router, "GET", "/parties")
async def parties(
    w: Work,
    kind: Literal["customer", "supplier"],
    q: str = "",
    active: bool = True,
    owe: bool = False,
    group: str = "",
    hot: bool = False,
    page: Page = 1,
    size: Size = 30,
):
    """hot 是开单选人用：最近常来往的排前面。"""
    if not (w.can(kind + ".edit") or w.can("cash.view") or w.can(("sale" if kind == "customer" else "buy") + ".view")):
        w.need(kind + ".edit")
    hot = hot and price_history_allowed(w, "sale" if kind == "customer" else "purchase")
    a, debts = Args(kind, active), w.debts(kind)
    where = ["p.kind = $1", "p.active = $2", *words(a, q, "p.name", "p.pinyin", "p.phone", "p.contact")]
    if group:
        where.append(f"p.profile->>'group'={a(group)}")
    # 全量岗位沿用往来余额。受限岗位只能汇总经 RLS 筛出的流水，避免导出或筛选暴露其他门店的账。
    source, balance = "party p", "p.balance"
    if debts and w.partial_ledger:
        source += " LEFT JOIN (SELECT party, sum(amount) AS total FROM ledger_lines GROUP BY party) visible ON visible.party=p.id"
        balance = "coalesce(visible.total,0)"
    if w.own and kind == "customer":
        balance = f"CASE WHEN p.walkin THEN NULL ELSE {balance} END"
    if owe and debts:
        where.append(f"{balance} <> 0")
    if w.own and kind == "customer":
        where.append(f"(p.salesman IS NULL OR p.salesman = {a(w.account)})")
    cond = " AND ".join(where)
    sums = await w.db.fetchrow(
        f"SELECT count(*) AS count, coalesce(sum({balance}) FILTER (WHERE {balance} > 0), 0) AS owed, coalesce(-sum({balance}) FILTER (WHERE {balance} < 0), 0) AS advance FROM {source} WHERE {cond}",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT p.id, p.kind, p.name, p.contact, p.phone, p.address, p.level, p.salesman, p.walkin, p.profile, coalesce(sp.name,m.name) AS salesman_name, p.credit_limit, {balance} AS balance, p.is_default, p.note, p.active
        FROM {source} LEFT JOIN {MEMBERS} m ON m.account = p.salesman LEFT JOIN salesperson sp ON sp.id=p.salesman{heat(w, a, kind) if hot else ""} WHERE {cond} ORDER BY {"abs(" + balance + ") DESC, " if owe and debts else ""}p.is_default DESC, {"h.n DESC NULLS LAST, " if hot else ""}p.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    out = [dict(r) for r in rows]
    if not debts:
        for x in out:
            x.pop("balance")
        return {"rows": out, "page": page, "size": size, "count": sums["count"]}
    return {"rows": out, "page": page, "size": size, "scoped": w.partial_ledger, **sums}


# ---------- 仓库 ----------

class WarehouseIn(BaseModel):
    code: str | None = Field(None, max_length=40)
    contact: str | None = Field(None, max_length=60)
    store: int | None = None
    name: str = Field(min_length=1, max_length=40)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=200)
    is_default: bool = False
    active: bool = True


@route(router, "GET", "/warehouses")
async def warehouses(w: Work, all: bool = False, purpose: Literal["", "transfer", "stock"] = ""):
    """all 给调拨选对方仓库用，只返回名字。"""
    if purpose == "stock" and not w.can_query_stock():
        return {"rows": []}
    allowed = w.stock_warehouses if purpose == "stock" else None if all else w.warehouses
    if (all or purpose == "transfer") and "transfer" in w.scopes:
        allowed = [i for i in w.scopes["transfer"] if allowed is None or i in allowed]
    rows = await w.db.fetch(
        "SELECT id,name,code,contact,phone,address,store,is_default,active FROM warehouse WHERE $1::bigint[] IS NULL OR id=ANY($1) ORDER BY active DESC,is_default DESC,id",
        allowed,
    )
    return {"rows": [{k: r[k] for k in ("id", "name", "active", "store")} if all else dict(r) for r in rows]}


async def save_warehouse(w: Work, b: WarehouseIn, ref: int | None):
    if not b.name.strip():
        raise Stop(422, "请填写仓库名称")
    limited = w.warehouses is not None
    if ref is None and limited and w.me["warehouses"] is not None:
        raise Stop(403, "仓库范围受限，不能新增仓库")
    if ref is None or "store" in b.model_fields_set:
        await directory.check_store(w, b.store)
    if b.is_default and not limited:
        await w.db.execute("SELECT 1 FROM tenant WHERE id=$1 FOR NO KEY UPDATE", w.company)
    old = None
    if ref is not None:
        w.in_warehouse(ref)
        old = await w.db.fetchrow("SELECT is_default, active, phone, address FROM warehouse WHERE id=$1 FOR NO KEY UPDATE", ref)
        if old is None:
            raise Stop(404, "找不到这个仓库")
        for key in ("is_default", "active", "phone", "address"):
            if key not in b.model_fields_set:
                setattr(b, key, old[key])
        if old["is_default"] and not b.is_default:
            raise Stop(409, "请先选择其他默认仓库")
    if b.is_default:
        if not b.active:
            raise Stop(409, "默认仓库不能停用")
        if not old or not old["is_default"]:
            if limited:
                raise Stop(403, "范围受限时不能修改默认仓库")
            await w.db.execute("UPDATE warehouse SET is_default=false WHERE is_default")
    if ref is None:
        return await w.db.fetchval(
            "INSERT INTO warehouse(company, name, phone, address, is_default, store, active, code, contact) VALUES ($1, $2, $3, $4, $5, $6, $7,$8,$9) RETURNING id",
            w.company,
            b.name.strip(),
            b.phone,
            b.address,
            b.is_default,
            b.store,
            b.active,
            (b.code or "").strip(),
            (b.contact or "").strip(),
        )
    if not b.active and old["active"] and await w.db.fetchval("SELECT 1 FROM stock WHERE warehouse = $1 AND qty <> 0 LIMIT 1", ref):
        raise Stop(409, "仓库里还有货，先调走或盘掉再停用")
    await w.db.execute(
        "UPDATE warehouse SET name = $2, phone = $3, address = $4, is_default = $5, active = $6, store=CASE WHEN $7 THEN $8 ELSE store END,code=coalesce(trim($9),code),contact=coalesce(trim($10),contact) WHERE id = $1",
        ref,
        b.name.strip(),
        b.phone,
        b.address,
        b.is_default,
        b.active,
        "store" in b.model_fields_set,
        b.store,
        b.code,
        b.contact,
    )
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
async def upload(w: Work, request: Request, purpose: Literal["", "sale", "buy", "cash", "stock"] = ""):
    """前端先压缩再传，单张不超过 2 MB。只认图片，靠文件头判断，不信扩展名。"""
    if purpose:
        w.need(purpose + ".edit")
    elif not (w.can("product.edit") or w.can("setting.edit")):
        w.need("product.edit")
    body = await take(request, 2 * 1024 * 1024, "图片太大，请换一张小一点的")
    kind = next((v for k, v in KINDS.items() if body.startswith(k)), None)
    if kind is None or (kind == "image/webp" and body[8:12] != b"WEBP"):
        raise Stop(415, "只能上传 JPG、PNG 或 WebP 图片")
    name = await storage.save(w.company, body, kind)
    return {
        "id": await w.db.fetchval(
            "INSERT INTO file(company, kind, size, maker, name, purpose, book) VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
            w.company,
            kind,
            len(body),
            w.account,
            name,
            purpose,
            w.me["edition"] if purpose else None,
        )
    }


@route(router, "GET", "/files/{ref}")
async def download(w: Work, ref: int):
    r = await w.db.fetchrow("SELECT kind, name, maker, purpose, book, parent FROM file WHERE id = $1", ref)
    if r is None:
        raise Stop(404, "图片不存在")
    await attachments.check_read(w, ref, r)
    return picture(w.company, r["name"], r["kind"])


async def picture(company: int, name: str, kind: str) -> Response:
    body = await storage.load(company, name)
    if body is None:
        raise Stop(404, "图片不存在")
    return Response(body, media_type=kind, headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


# ---------- 设置和日志 ----------

class NumberRule(BaseModel):
    prefix: str = Field(min_length=1, max_length=16, pattern=r"^[a-zA-Z0-9一-鿿_-]+$")
    stamp: Literal["day", "short", "month", "year", "none"] = "day"
    digits: int = Field(3, ge=1, le=10)
    reset: bool = True
    by_customer: bool = False


class FieldRule(BaseModel):
    label: str = Field("", max_length=20)
    hidden: bool = False


REQUIRED_FIELDS = {"product","qty","warehouse","party","date"}
OPTIONAL_FIELDS = {"spec","unit","price","rate","gift","tax","note","delivery","address","invoice","attachments","salesman","barcode","brand","location","secondary"}
NUMBER_GROUPS = (
    {k: d.prefix for k, d in DOCS.items()},
    {k: c.prefix for k, c in CASHES.items()},
    {"voucher_" + k: v for k, v in VOUCHER_PREFIXES.items()},
)
RETAIL_RULES = {"sale_retail", "sale_return_retail"}
NUMBER_NAMES = set().union(*NUMBER_GROUPS, RETAIL_RULES)


def check_prefixes(numbers):
    for group in NUMBER_GROUPS:
        seen = {}
        for key, default in group.items():
            prefix = numbers[key].prefix if key in numbers else default
            if seen.setdefault(prefix, key) != key:
                raise Stop(422, f"单号前缀“{prefix}”已用于其他业务，请更换")
            retail = numbers.get(key + "_retail")
            if retail and seen.setdefault(retail.prefix, key) != key:
                raise Stop(422, f"零售单号前缀“{retail.prefix}”已用于其他业务，请更换")


def valid_number(rule):
    if rule.reset and rule.stamp == "none":
        raise Stop(422, "定期重排的编号必须包含日期")


@route(router, "POST", "/settings/preview", "setting.edit")
async def preview_number(w: Work, body: NumberRule):
    valid_number(body)
    return {"sample": engine.format_no(body.model_dump(), w.today, 1, 1001)}


class PrintHeading(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    address: str = Field("", max_length=200)
    note: str = Field("", max_length=300)


class SettingsIn(BaseModel):
    batch_enabled: bool | None = None
    serial_enabled: bool | None = None
    secondary_enabled: bool | None = None
    require_expiry: bool | None = None
    auto_lots: bool | None = None
    duplicate_barcode: bool | None = None
    duplicate_goods: bool | None = None
    duplicate_customer: bool | None = None
    create_in_doc: bool | None = None
    sale_review: Literal["default", "auto", "manual"] | None = None
    purchase_review: Literal["default", "auto", "manual"] | None = None
    headings: list[PrintHeading] | None = Field(None, max_length=25)
    numbers: dict[str, NumberRule] | None = None
    fields: dict[str, FieldRule] | None = None
    choose_preparer: bool | None = None
    smart_entry: bool | None = None
    salespeople: bool | None = None
    sale_large: bool | None = None
    purchase_large: bool | None = None
    low_stock: Qty | None = None
    hide_zero_lots: bool | None = None
    fast_count: bool | None = None
    chart_days: int | None = Field(None, ge=1, le=90)
    auto_prepaid: bool | None = None
    company_phone: str | None = Field(None, max_length=80)
    company_address: str | None = Field(None, max_length=200)
    business: str | None = Field(None, max_length=100)
    wallet_enabled: bool | None = None
    sale_tax: Literal["off", "net", "gross"] | None = None
    purchase_tax: Literal["off", "net", "gross"] | None = None
    sale_rate: Decimal | None = Field(None, ge=0, le=100, decimal_places=4)
    purchase_rate: Decimal | None = Field(None, ge=0, le=100, decimal_places=4)
    price_decimals: int | None = Field(None, ge=0, le=8)
    qty_decimals: int | None = Field(None, ge=0, le=8)
    sale_fill: bool | None = None
    purchase_fill: bool | None = None
    above_buy: bool | None = None
    gifts: bool | None = None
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
    if body.headings:
        titles = [h.title.strip() for h in body.headings]
        if not all(titles) or len(set(titles)) != len(titles):
            raise Stop(422, "请填入不重复的抬头名称")
        for heading, title in zip(body.headings, titles):
            heading.title = title
    for name, rule in (body.numbers or {}).items():
        valid_number(rule)
        if (
            name not in NUMBER_NAMES
            or rule.by_customer
            and name not in {"sale", "sale_order", "sale_return", "sale_retail", "sale_return_retail"}
        ):
            raise Stop(422, "不支持这种单号规则")
    if body.numbers:
        check_prefixes(body.numbers)
    for path, rule in (body.fields or {}).items():
        page, _, name = path.rpartition(".")
        if page and page not in (set(DOCS) - {"debt"}) | {"goods"} or path.startswith("."):
            raise Stop(422, "字段所属业务不存在")
        if (
            name not in REQUIRED_FIELDS | OPTIONAL_FIELDS
            or rule.hidden
            and (name in REQUIRED_FIELDS or name == "secondary" or (page == "goods" and name == "unit"))
        ):
            raise Stop(422, "不能隐藏必填字段或配置不存在的字段")
    new = body.model_dump(exclude_none=True, mode="json")
    if name := new.pop("name", None):
        if not name.strip():
            raise Stop(422, "请填写企业名称")
        await w.db.execute("UPDATE tenant SET name = $2 WHERE id = $1", w.company, name.strip())
        await platform().execute("UPDATE company SET name = $2 WHERE id = $1", w.company, name.strip())      # 切换企业和运营后台看的是这一份
    if new:
        await w.db.execute("UPDATE tenant SET settings = settings || $2 WHERE id = $1", w.company, new)
    labels = {
        "batch_enabled": "新商品启用批次",
        "serial_enabled": "新商品启用串码",
        "secondary_enabled": "新商品启用副数量",
        "require_expiry": "新批次商品管理保质期",
        "auto_lots": "自动分配批次",
        "duplicate_barcode": "允许跨商品重码",
        "duplicate_goods": "允许同名同规格商品",
        "duplicate_customer": "允许客户重名",
        "create_in_doc": "开单时建新品",
        "sale_review": "销售审核",
        "purchase_review": "进货审核",
        "auto_approve": "保存就生效",
        "allow_negative": "允许负库存",
        "price_memory": "记住上次成交价",
        "lock_date": "结账日期",
        "headings": "常用抬头",
        "print_title": "打印抬头",
        "print_phone": "打印电话",
        "print_address": "打印地址",
        "print_foot": "页脚",
        "numbers": "单号规则",
        "fields": "字段显示",
        "smart_entry": "文字开单",
        "choose_preparer": "制单人可选",
        "salespeople": "选择业务员",
        "sale_large": "销售默认大单位",
        "purchase_large": "进货默认大单位",
        "low_stock": "库存预警",
        "hide_zero_lots": "隐藏零库存批次",
        "fast_count": "盘点快扫",
        "chart_days": "首页统计天数",
        "auto_prepaid": "自动抵扣预收预付",
        "company_phone": "公司电话",
        "company_address": "公司地址",
        "business": "主营业务",
        "wallet_enabled": "储值",
        "points_rate": "积分比例",
        "sale_tax": "销售计税",
        "purchase_tax": "进货计税",
        "sale_rate": "销售税率",
        "purchase_rate": "进货税率",
        "price_decimals": "单价小数位",
        "qty_decimals": "数量小数位",
        "sale_fill": "补齐实收",
        "purchase_fill": "补齐实付",
        "above_buy": "售价不得低于进价",
        "gifts": "允许赠品",
    }
    changes = []
    for key, value in new.items():
        if value == w.settings.get(key):
            continue
        if isinstance(value, bool):
            value = "开" if value else "关"
        elif isinstance(value, (dict, list)):
            value = f"{len(value)} 项"
        elif key in ("sale_review", "purchase_review"):
            value = {"default": "跟随全局", "auto": "自动", "manual": "手动"}[value]
        elif key in ("sale_tax", "purchase_tax"):
            value = {"off": "不计税", "gross": "含税", "net": "未税"}[value]
        changes.append(f"{labels[key]}={value if value != '' else '清空'}")
    await w.log("修改设置", name or "", "，".join(changes))
    return {"ok": True}


@route(router, "GET", "/logs", "log.view")
async def logs(w: Work, q: str = "", account: int | None = None, since: dt.date | None = None, until: dt.date | None = None, page: Page = 1, size: Size = 50):
    a = Args(w.cost)
    where = ["true", *words(a, q, "action", "target", "detail", "name")]
    if since and until and since > until:
        raise Stop(422, "请核对起止日期")
    if w.own:
        where.append(f"account = {a(w.account)}")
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
