"""多级客户商品定价：命名等级、客户归属、等级×商品价格表与当前适用价查询。"""
import hashlib
import json
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .auth import route
from .db import Args, Work, plain
from .rules import ZERO, Stop

router = APIRouter(prefix="/api/customer-prices")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]
PositivePrice = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
Percent = Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)]
BulkKey = Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
BasePriceKind = Literal["retail", "trade"]
FillMode = Literal["price", "discounted"]
Q4 = Decimal("0.0001")
FULL = Decimal(100)
MODES = ("price", "discounted")
BULK_LOG_ACTION = "批量更新等级折扣"


def _dec(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x or 0))


def _words(a: Args, q: str, *cols: str) -> list[str]:
    return ["(" + " OR ".join(f"{c} ILIKE {p}" for c in cols) + ")" for p in (a(f"%{x}%") for x in q.split()[:5])]


def _party_mine(w: Work, p) -> bool:
    return not w.own or p["kind"] != "customer" or p["salesman"] in (None, w.account)


def manage_gate(w: Work):
    """全企业等级定价只允许具备 customer.edit 与 price.edit 且不限仓、不限本人的岗位维护。"""
    w.need("customer.edit", "price.edit")
    if w.own or w.warehouses is not None or getattr(w, "scopes", {}):
        raise Stop(403, "客户等级定价是全企业价格表，你的范围只有一部分")


def lookup_gate(w: Work):
    """查询单个可见客户的当前适用价：销售/客户相关岗位可用，空仓库列表无授权。"""
    if not (w.can("sale.edit") or w.can("sale.view") or w.can("customer.edit")):
        w.need("sale.view")
    if w.warehouses is not None and not w.warehouses:
        raise Stop(403, "你还没有能用的仓库，不能查询客户适用价")


def unit_price_of(p, u, field: str) -> Decimal:
    """大单位没单独定价时，按基本单位价格乘换算倍数。"""
    base = _dec(p[field])
    if u is None:
        return base
    own = _dec(u[field])
    return own if own > 0 else (base * _dec(u["factor"])).quantize(Q4, ROUND_HALF_UP)


def default_sale_price(p, u, level: str) -> Decimal:
    first, second = ("retail_price", "trade_price") if level == "retail" else ("trade_price", "retail_price")
    v = unit_price_of(p, u, first)
    return v if v > 0 else unit_price_of(p, u, second)


def compute_tier_entry(base_price: Decimal, mode: str, p, u, factor: Decimal, level: str, tier_id: int, tier_name: str) -> dict:
    """将基本单位的等级指定价换算到目标单位，并按单价或折后单价生成 (price, rate)，避免重复打折。"""
    target = (base_price * factor).quantize(Q4, ROUND_HALF_UP)
    ref = default_sale_price(p, u, level)
    min_base = _dec(p["min_price"])
    min_unit = (min_base * factor).quantize(Q4, ROUND_HALF_UP) if min_base > 0 else ZERO
    price, rate, net = target, FULL, target
    if mode == "discounted" and ref > target:
        calc = (target * FULL / ref).quantize(Q4, ROUND_HALF_UP)
        if ZERO < calc < FULL:
            if min_unit > 0 and target >= min_unit and (ref * calc / FULL) < min_unit:
                calc = min(FULL, (target * FULL / ref).quantize(Q4, ROUND_CEILING))
            if calc < FULL:
                price, rate = ref, calc
                net = (ref * calc / FULL).quantize(Q4, ROUND_HALF_UP)
    below_min = bool(min_unit > 0 and (price * rate / FULL) < min_unit)
    return {"price": price, "rate": rate, "net": net, "target": target, "mode": mode, "tier": tier_id, "tier_name": tier_name,
            "default_price": ref, "min_price": min_unit, "below_min": below_min, "factor": factor}


async def _active_tier_row(w: Work, party_id: int):
    return await w.db.fetchrow("""SELECT t.id, t.name FROM customer_price_party a
        JOIN customer_price_tier t ON t.id = a.tier
        WHERE a.party = $1 AND t.active""", party_id)


async def tier_prices_for_products(w: Work, party_id: int, products: list[dict]) -> dict[int, dict[str, dict]]:
    """给 /api/products 返回指定可见客户的等级适用价（按单位映射）。停用/跨企业/供应商/无权限均不适用。"""
    if not (w.can("sale.edit") or w.can("sale.view") or w.can("customer.edit")):
        return {}
    if not products or (w.warehouses is not None and not w.warehouses):
        return {}
    party = await w.db.fetchrow("SELECT id, kind, level, salesman, active FROM party WHERE id = $1", party_id)
    if party is None or party["kind"] != "customer" or not party["active"] or not _party_mine(w, party):
        return {}
    tier = await _active_tier_row(w, party_id)
    if tier is None:
        return {}
    pids = [int(p["id"]) for p in products]
    rules = {r["product"]: r for r in await w.db.fetch("SELECT product, price, mode FROM customer_price_item WHERE tier = $1 AND product = ANY($2)", tier["id"], pids)}
    if not rules:
        return {}
    out: dict[int, dict[str, dict]] = {}
    for p in products:
        rule = rules.get(p["id"])
        if rule is None:
            continue
        by_unit: dict[str, dict] = {}
        base_entry = compute_tier_entry(rule["price"], rule["mode"], p, None, Decimal(1), party["level"], tier["id"], tier["name"])
        by_unit[p["unit"]] = {k: base_entry[k] for k in ("price", "rate", "net", "mode", "tier", "tier_name")}
        for u in p.get("units") or []:
            entry = compute_tier_entry(rule["price"], rule["mode"], p, u, _dec(u["factor"]), party["level"], tier["id"], tier["name"])
            by_unit[u["name"]] = {k: entry[k] for k in ("price", "rate", "net", "mode", "tier", "tier_name")}
        out[p["id"]] = by_unit
    return out


async def tier_prices_for_doc(w: Work, party, goods: dict, units: dict) -> dict[tuple[int, str], dict]:
    """给销售单/销售订单核价：返回 {(product_id, unit_name): entry}。"""
    if party is None or party["kind"] != "customer" or not party["active"] or not goods:
        return {}
    tier = await _active_tier_row(w, party["id"])
    if tier is None:
        return {}
    rules = {r["product"]: r for r in await w.db.fetch("SELECT product, price, mode FROM customer_price_item WHERE tier = $1 AND product = ANY($2)", tier["id"], list(goods))}
    if not rules:
        return {}
    out: dict[tuple[int, str], dict] = {}
    for pid, rule in rules.items():
        p = goods[pid]
        out[(pid, p["unit"])] = compute_tier_entry(rule["price"], rule["mode"], p, None, Decimal(1), party["level"], tier["id"], tier["name"])
        for (upid, uname), u in units.items():
            if upid == pid:
                out[(pid, uname)] = compute_tier_entry(rule["price"], rule["mode"], p, u, _dec(u["factor"]), party["level"], tier["id"], tier["name"])
    return out


async def resolve_applicable_prices(w: Work, party_id: int, product_ids: list[int], *, unit: str = "", include_memory: bool = True, strict_single: bool = False) -> dict:
    """读取单个可见客户的当前适用价（可供开单与后续零售收银直接复用）。优先级：启用等级价 > 历史记忆 > 默认价。"""
    lookup_gate(w)
    party = await w.db.fetchrow("SELECT id, kind, name, level, salesman, active FROM party WHERE id = $1", party_id)
    if party is None:
        raise Stop(404, "找不到这个客户")
    if party["kind"] != "customer":
        raise Stop(422, "只能查询客户的适用价")
    if not _party_mine(w, party):
        raise Stop(403, "这个客户不归你管")
    if not party["active"]:
        raise Stop(409, f"{party['name']} 已停用")

    tier = await _active_tier_row(w, party_id)
    prods = {r["id"]: dict(r) for r in await w.db.fetch("SELECT id, code, name, spec, unit, trade_price, retail_price, min_price, active FROM product WHERE id = ANY($1)", product_ids)}
    if strict_single:
        p = prods.get(product_ids[0])
        if p is None:
            raise Stop(404, "找不到这个商品")
        if not p["active"]:
            raise Stop(409, f"{p['name']} 已停用")
        ordered = [p]
    else:
        ordered = [prods[pid] for pid in product_ids if pid in prods and prods[pid]["active"]]

    active_ids = [p["id"] for p in ordered]
    unit_rows = await w.db.fetch("SELECT product, name, factor, trade_price, retail_price FROM product_unit WHERE product = ANY($1) ORDER BY factor", active_ids) if active_ids else []
    units_by_prod: dict[int, list[dict]] = {}
    for u in unit_rows:
        units_by_prod.setdefault(u["product"], []).append(dict(u))

    rules = ({r["product"]: r for r in await w.db.fetch("SELECT product, price, mode FROM customer_price_item WHERE tier = $1 AND product = ANY($2)", tier["id"], active_ids)}
             if tier and active_ids else {})
    last_map: dict[tuple[int, str], Decimal] = {}
    if include_memory and active_ids:
        from .docs import last_prices
        for r in await last_prices(w, "sale", party_id, active_ids):
            last_map[(r["product"], r["unit"])] = r["price"]

    rows = []
    for p in ordered:
        pid, rule = p["id"], rules.get(p["id"])
        unit_defs = [(p["unit"], None, Decimal(1)), *((u["name"], u, _dec(u["factor"])) for u in units_by_prod.get(pid, []))]
        by_unit: dict[str, dict] = {}
        for uname, u, factor in unit_defs:
            ref = default_sale_price(p, u, party["level"])
            min_unit = (_dec(p["min_price"]) * factor).quantize(Q4, ROUND_HALF_UP) if _dec(p["min_price"]) > 0 else ZERO
            if rule is not None:
                e = compute_tier_entry(rule["price"], rule["mode"], p, u, factor, party["level"], tier["id"], tier["name"])
                by_unit[uname] = {"unit": uname, "factor": factor, "source": "tier", "mode": e["mode"], "price": e["price"], "rate": e["rate"], "net": e["net"],
                                  "default_price": e["default_price"], "min_price": e["min_price"], "below_min": e["below_min"]}
            elif (lp := last_map.get((pid, uname))) is not None:
                by_unit[uname] = {"unit": uname, "factor": factor, "source": "last", "mode": None, "price": lp, "rate": FULL, "net": lp,
                                  "default_price": ref, "min_price": min_unit, "below_min": bool(min_unit > 0 and lp < min_unit)}
            elif ref > 0:
                by_unit[uname] = {"unit": uname, "factor": factor, "source": "default", "mode": None, "price": ref, "rate": FULL, "net": ref,
                                  "default_price": ref, "min_price": min_unit, "below_min": bool(min_unit > 0 and ref < min_unit)}
            else:
                by_unit[uname] = {"unit": uname, "factor": factor, "source": "none", "mode": None, "price": ZERO, "rate": FULL, "net": ZERO,
                                  "default_price": ZERO, "min_price": min_unit, "below_min": False}
        pick = unit.strip() or p["unit"]
        if pick not in by_unit:
            raise Stop(422, f"{p['name']} 没有“{pick}”这个单位")
        cur = by_unit[pick]
        rows.append({"product": pid, "code": p["code"], "name": p["name"], "spec": p["spec"], **cur, "units": by_unit})
    return {"party": {"id": party["id"], "name": party["name"], "level": party["level"]},
            "tier": {"id": tier["id"], "name": tier["name"]} if tier else None, "rows": rows}


# ---------- 命名等级 ----------

class TierIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    sort: int = Field(default=0, ge=-999999, le=999999)
    note: str = Field(default="", max_length=200)
    active: bool = True
    version: int | None = None


@route(router, "GET", "/tiers")
async def list_tiers(w: Work, q: str = "", active: bool | None = None):
    manage_gate(w)
    a = Args()
    where = ["true", *_words(a, q, "t.name", "t.note")]
    if active is not None:
        where.append(f"t.active = {a(active)}")
    rows = await w.db.fetch(f"""SELECT t.id, t.name, t.sort, t.note, t.active, t.version,
        (SELECT count(*) FROM customer_price_party a JOIN party p ON p.id = a.party WHERE a.tier = t.id AND p.kind = 'customer' AND p.active) AS customers,
        (SELECT count(*) FROM customer_price_item i JOIN product p ON p.id = i.product WHERE i.tier = t.id AND p.active) AS items
        FROM customer_price_tier t WHERE {' AND '.join(where)} ORDER BY t.active DESC, t.sort, t.id""", *a.values)
    return {"rows": [dict(r) for r in rows]}


@route(router, "POST", "/tiers")
async def create_tier(w: Work, body: TierIn):
    manage_gate(w)
    name = body.name.strip()
    if not name:
        raise Stop(422, "等级名称没有填")
    try:
        ref = await w.db.fetchval("INSERT INTO customer_price_tier(company, name, sort, note, active) VALUES ($1, $2, $3, $4, $5) RETURNING id",
                                  w.company, name, body.sort, body.note.strip(), body.active)
    except asyncpg.UniqueViolationError:
        raise Stop(409, "已经有同名的客户等级")
    await w.log("新建客户等级", name)
    return {"id": ref, "version": 1}


@route(router, "PUT", "/tiers/{ref}")
async def edit_tier(w: Work, ref: int, body: TierIn):
    manage_gate(w)
    name = body.name.strip()
    if not name:
        raise Stop(422, "等级名称没有填")
    old = await w.db.fetchrow("SELECT id, name, active, version FROM customer_price_tier WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None:
        raise Stop(404, "找不到这个客户等级")
    if body.version is not None and body.version != old["version"]:
        raise Stop(409, "这个客户等级刚刚改过，请刷新后再试", code="changed")
    try:
        ver = await w.db.fetchval("UPDATE customer_price_tier SET name = $2, sort = $3, note = $4, active = $5, version = version + 1, updated_at = now() WHERE id = $1 RETURNING version",
                                  ref, name, body.sort, body.note.strip(), body.active)
    except asyncpg.UniqueViolationError:
        raise Stop(409, "已经有同名的客户等级")
    action = "停用客户等级" if old["active"] and not body.active else "启用客户等级" if not old["active"] and body.active else "修改客户等级"
    await w.log(action, name)
    return {"id": ref, "version": ver}


# ---------- 客户分配 ----------

class CustomerTierIn(BaseModel):
    tier: int | None = None


class CustomerTierBatchIn(BaseModel):
    tier: int | None = None
    parties: list[int] = Field(min_length=1, max_length=200)


@route(router, "GET", "/customers")
async def list_customers(w: Work, tier: int | None = None, assigned: Literal["", "yes", "no"] = "", q: str = "", active: bool = True, page: Page = 1, size: Size = 30):
    manage_gate(w)
    a = Args(active)
    where = ["p.kind = 'customer'", "p.active = $1", *_words(a, q, "p.name", "p.pinyin", "p.phone", "p.contact")]
    if tier is not None:
        where.append(f"a.tier = {a(tier)}")
    elif assigned == "yes":
        where.append("a.tier IS NOT NULL")
    elif assigned == "no":
        where.append("a.tier IS NULL")
    cond = " AND ".join(where)
    count = await w.db.fetchval(f"SELECT count(*) FROM party p LEFT JOIN customer_price_party a ON a.party = p.id WHERE {cond}", *a.values)
    rows = await w.db.fetch(f"""SELECT p.id AS party, p.name, p.contact, p.phone, p.level, p.salesman, m.name AS salesman_name, p.is_default, p.active,
        a.tier, t.name AS tier_name, t.active AS tier_active
        FROM party p LEFT JOIN customer_price_party a ON a.party = p.id LEFT JOIN customer_price_tier t ON t.id = a.tier LEFT JOIN member m ON m.account = p.salesman
        WHERE {cond} ORDER BY p.is_default DESC, p.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    return {"rows": [dict(r) for r in rows], "page": page, "size": size, "count": count}


async def _assign_parties(w: Work, party_ids: list[int], tier_id: int | None):
    tier = None
    if tier_id is not None:
        tier = await w.db.fetchrow("SELECT id, name, active FROM customer_price_tier WHERE id = $1 FOR SHARE", tier_id)
        if tier is None:
            raise Stop(404, "找不到这个客户等级")
        if not tier["active"]:
            raise Stop(409, f"客户等级“{tier['name']}”已停用，不能分配客户")
    ordered = sorted(set(party_ids))
    found = {r["id"]: r for r in await w.db.fetch("SELECT id, kind, name, active FROM party WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE", ordered)}
    for pid in ordered:
        p = found.get(pid)
        if p is None:
            raise Stop(404, "找不到这个客户")
        if p["kind"] != "customer":
            raise Stop(422, "只能给客户分配定价等级，不能分配给供应商")
        if tier is not None and not p["active"]:
            raise Stop(409, f"{p['name']} 已停用，不能分配定价等级")
    if tier is None:
        await w.db.execute("DELETE FROM customer_price_party WHERE party = ANY($1)", ordered)
    else:
        await w.db.execute("""INSERT INTO customer_price_party(company, party, tier, updated_at)
            SELECT $1, x, $2, now() FROM unnest($3::bigint[]) x
            ON CONFLICT (company, edition, party) DO UPDATE SET tier = excluded.tier, updated_at = now()""", w.company, tier["id"], ordered)
    return tier, [found[pid] for pid in ordered]


@route(router, "POST", "/customers/batch")
async def batch_assign_customers(w: Work, body: CustomerTierBatchIn):
    manage_gate(w)
    tier, parties = await _assign_parties(w, body.parties, body.tier)
    await w.log("批量分配客户等级" if tier else "批量取消客户等级", tier["name"] if tier else "", f"共 {len(parties)} 个客户")
    return {"count": len(parties), "tier": tier["id"] if tier else None}


@route(router, "PUT", "/customers/{party}")
async def assign_customer(w: Work, party: int, body: CustomerTierIn):
    manage_gate(w)
    tier, parties = await _assign_parties(w, [party], body.tier)
    await w.log("分配客户等级" if tier else "取消客户等级", parties[0]["name"], tier["name"] if tier else "")
    return {"party": party, "tier": tier["id"] if tier else None, "tier_name": tier["name"] if tier else None}


# ---------- 等级×商品价格表 ----------

class TierItemIn(BaseModel):
    product: int
    price: PositivePrice | None = None
    mode: Literal["price", "discounted"] = "price"


class TierItemsIn(BaseModel):
    items: list[TierItemIn] = Field(min_length=1, max_length=200)


@route(router, "GET", "/items")
async def list_items(w: Work, tier: int, q: str = "", category: int | None = None, configured: bool = False, active: bool = True, page: Page = 1, size: Size = 30):
    manage_gate(w)
    t = await w.db.fetchrow("SELECT id, name, sort, note, active, version FROM customer_price_tier WHERE id = $1", tier)
    if t is None:
        raise Stop(404, "找不到这个客户等级")
    a = Args(tier, active)
    where = ["p.active = $2", *_words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")]
    if category is not None:
        where.append(f"p.category = {a(category)}")
    if configured:
        where.append("i.price IS NOT NULL")
    cond = " AND ".join(where)
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, count(i.price) AS configured_count FROM product p LEFT JOIN customer_price_item i ON i.tier = $1 AND i.product = p.id WHERE {cond}", *a.values)
    rows = await w.db.fetch(f"""SELECT p.id AS product, p.code, p.name, p.spec, p.category, c.name AS category_name, p.unit, p.trade_price, p.retail_price, p.min_price, p.active,
        i.price, i.mode, i.version,
        (SELECT coalesce(json_agg(json_build_object('name', u.name, 'factor', u.factor::text, 'trade_price', u.trade_price::text, 'retail_price', u.retail_price::text) ORDER BY u.factor), '[]') FROM product_unit u WHERE u.product = p.id) AS units
        FROM product p LEFT JOIN category c ON c.id = p.category LEFT JOIN customer_price_item i ON i.tier = $1 AND i.product = p.id
        WHERE {cond} ORDER BY (i.price IS NOT NULL) DESC, p.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    out = []
    for r in rows:
        x = dict(r)
        bp = x["price"]
        x["below_min"] = bool(bp is not None and x["min_price"] > 0 and bp < x["min_price"])
        units_out = []
        for u in x["units"] or []:
            f = _dec(u["factor"])
            units_out.append(u | {"tier_price": (bp * f).quantize(Q4, ROUND_HALF_UP) if bp is not None else None})
        x["units"] = units_out
        out.append(x)
    return {"tier": dict(t), "rows": out, "page": page, "size": size, "count": sums["count"], "configured_count": sums["configured_count"]}


@route(router, "PUT", "/tiers/{tier}/items")
async def save_items(w: Work, tier: int, body: TierItemsIn):
    manage_gate(w)
    if len({x.product for x in body.items}) != len(body.items):
        raise Stop(422, "同一个商品只能设置一行价格")
    t = await w.db.fetchrow("SELECT id, name FROM customer_price_tier WHERE id = $1 FOR SHARE", tier)
    if t is None:
        raise Stop(404, "找不到这个客户等级")
    by_pid = {x.product: x for x in body.items}
    ordered = sorted(by_pid)
    prods = {r["id"]: r for r in await w.db.fetch("SELECT id, name, active FROM product WHERE id = ANY($1) ORDER BY id FOR SHARE", ordered)}
    saved, cleared = 0, 0
    for pid in ordered:
        item = by_pid[pid]
        p = prods.get(pid)
        if p is None:
            raise Stop(404, "找不到这个商品")
        if item.price is None:
            res = await w.db.execute("DELETE FROM customer_price_item WHERE tier = $1 AND product = $2", tier, pid)
            if res.endswith("1"):
                cleared += 1
        else:
            if not p["active"]:
                raise Stop(409, f"{p['name']} 已停用")
            await w.db.execute("""INSERT INTO customer_price_item(company, tier, product, price, mode, updated_at)
                VALUES ($1, $2, $3, $4, $5, now())
                ON CONFLICT (company, edition, tier, product) DO UPDATE SET price = excluded.price, mode = excluded.mode, version = customer_price_item.version + 1, updated_at = now()""",
                               w.company, tier, pid, item.price, item.mode)
            saved += 1
    parts = [f"保存 {saved} 项" if saved else "", f"清除 {cleared} 项" if cleared else ""]
    await w.log("更新等级价格表", t["name"], "，".join(x for x in parts if x))
    return {"tier": tier, "saved": saved, "cleared": cleared}


@route(router, "DELETE", "/tiers/{tier}/items/{product}")
async def delete_item(w: Work, tier: int, product: int):
    manage_gate(w)
    t = await w.db.fetchrow("SELECT id, name FROM customer_price_tier WHERE id = $1 FOR SHARE", tier)
    if t is None:
        raise Stop(404, "找不到这个客户等级")
    await w.db.execute("DELETE FROM customer_price_item WHERE tier = $1 AND product = $2", tier, product)
    await w.log("清除等级商品定价", t["name"])
    return {"ok": True}


# ---------- 按比例批量更新折扣 ----------

class TierBulkPreviewIn(BaseModel):
    products: list[int] = Field(min_length=1, max_length=200)
    base: BasePriceKind
    rate: Percent
    mode: FillMode


class TierBulkItemExpect(BaseModel):
    product: int
    product_version: int = Field(ge=1)
    item_version: int | None = Field(default=None, ge=1)
    old_price: PositivePrice | None = None
    old_mode: FillMode | None = None
    expected_price: PositivePrice


class TierBulkApplyIn(BaseModel):
    key: BulkKey
    tier_version: int = Field(ge=1)
    base: BasePriceKind
    rate: Percent
    mode: FillMode
    allow_below_min: bool = False
    items: list[TierBulkItemExpect] = Field(min_length=1, max_length=200)


def _bulk_digest(edition: int, tier: int, body: TierBulkApplyIn) -> str:
    payload = {
        "edition": edition,
        "tier": tier,
        "tier_version": body.tier_version,
        "base": body.base,
        "rate": plain(body.rate),
        "mode": body.mode,
        "allow_below_min": body.allow_below_min,
        "items": [
            {
                "product": x.product,
                "product_version": x.product_version,
                "item_version": x.item_version,
                "old_price": plain(x.old_price) if x.old_price is not None else None,
                "old_mode": x.old_mode,
                "expected_price": plain(x.expected_price),
            }
            for x in sorted(body.items, key=lambda r: r.product)
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.blake2b(raw, digest_size=32).hexdigest()


async def _find_bulk_replay(w: Work, edition: int, key: str, mark: str, tier: int, body: TierBulkApplyIn) -> dict | None:
    row = await w.db.fetchrow(
        """SELECT maker, request, created, updated, skipped
           FROM tier_batch_receipt WHERE key = $1 AND edition = $2""",
        key, edition,
    )
    if row is None:
        return None
    if row["maker"] != w.account or row["request"] != mark:
        raise Stop(409, "这次请求编号已经用于另一批等级折扣更新，请重新预览后再确认", code="repeated")
    c, u, s = row["created"], row["updated"], row["skipped"]
    return {
        "tier": tier,
        "tier_version": body.tier_version,
        "base": body.base,
        "rate": body.rate,
        "mode": body.mode,
        "total": c + u + s,
        "created": c,
        "updated": u,
        "unchanged": s,
        "repeated": True,
    }


@route(router, "POST", "/tiers/{tier}/discount/preview")
async def preview_discount(w: Work, tier: int, body: TierBulkPreviewIn):
    manage_gate(w)
    if len(set(body.products)) != len(body.products):
        raise Stop(422, "同一个商品不能重复选择")
    t = await w.db.fetchrow("SELECT id, name, active, version FROM customer_price_tier WHERE id = $1", tier)
    if t is None:
        raise Stop(404, "找不到这个客户等级")
    if not t["active"]:
        raise Stop(409, f"客户等级“{t['name']}”已停用，不能按比例更新折扣", code="inactive")

    prods = {
        r["id"]: dict(r)
        for r in await w.db.fetch(
            "SELECT id, code, name, spec, unit, trade_price, retail_price, min_price, active, version FROM product WHERE id = ANY($1)",
            body.products,
        )
    }
    if len(prods) != len(body.products):
        raise Stop(404, "找不到选中的商品，请刷新后再试")

    unit_rows = await w.db.fetch(
        "SELECT product, name, factor, trade_price, retail_price FROM product_unit WHERE product = ANY($1) ORDER BY factor",
        body.products,
    )
    units_by_prod: dict[int, list[dict]] = {}
    for u in unit_rows:
        units_by_prod.setdefault(u["product"], []).append(dict(u))

    existing = {
        r["product"]: r
        for r in await w.db.fetch(
            "SELECT product, price, mode, version FROM customer_price_item WHERE tier = $1 AND product = ANY($2)",
            tier,
            body.products,
        )
    }

    base_col = "retail_price" if body.base == "retail" else "trade_price"
    base_label = "零售价" if body.base == "retail" else "批发价"
    can_below_min = w.can("price.low")
    out_rows = []
    for pid in body.products:
        p = prods[pid]
        cur = existing.get(pid)
        configured = cur is not None
        old_price = cur["price"] if cur else None
        old_mode = cur["mode"] if cur else None
        item_version = cur["version"] if cur else None
        base_price = _dec(p[base_col])
        min_price = _dec(p["min_price"])

        issues: list[str] = []
        issue_texts: list[str] = []
        if not p["active"]:
            issues.append("inactive")
            issue_texts.append("商品已停用")

        if base_price <= 0:
            new_price = None
            issues.append("zero_base")
            issue_texts.append(f"基本单位{base_label}为 0")
        else:
            calc = (base_price * body.rate / FULL).quantize(Q4, ROUND_HALF_UP)
            if calc <= 0:
                new_price = ZERO
                issues.append("zero_new")
                issue_texts.append("折后新价为 0")
            else:
                new_price = calc

        below_min = bool(new_price is not None and new_price > 0 and min_price > 0 and new_price < min_price)
        if below_min:
            issues.append("below_min")
            issue_texts.append("低于最低售价" if can_below_min else "低于最低售价（无权写入）")

        blocked = any(x in ("inactive", "zero_base", "zero_new") for x in issues) or (below_min and not can_below_min)
        valid_new = new_price is not None and new_price > 0
        changed = bool(valid_new and (not configured or old_price != new_price or old_mode != body.mode))

        fill_price, fill_rate = None, None
        if valid_new:
            entry = compute_tier_entry(new_price, body.mode, p, None, Decimal(1), body.base, t["id"], t["name"])
            fill_price, fill_rate = entry["price"], entry["rate"]

        units_out = []
        for u in units_by_prod.get(pid, []):
            f = _dec(u["factor"])
            units_out.append({
                "name": u["name"],
                "factor": f,
                "old_price": (old_price * f).quantize(Q4, ROUND_HALF_UP) if old_price is not None else None,
                "new_price": (new_price * f).quantize(Q4, ROUND_HALF_UP) if valid_new else None,
            })

        out_rows.append({
            "product": pid,
            "code": p["code"],
            "name": p["name"],
            "spec": p["spec"],
            "unit": p["unit"],
            "active": p["active"],
            "product_version": p["version"],
            "trade_price": p["trade_price"],
            "retail_price": p["retail_price"],
            "min_price": min_price,
            "base_price": base_price,
            "configured": configured,
            "old_price": old_price,
            "old_mode": old_mode,
            "item_version": item_version,
            "new_price": new_price,
            "new_mode": body.mode,
            "below_min": below_min,
            "changed": changed,
            "blocked": blocked,
            "issues": issues,
            "issue_text": "；".join(issue_texts),
            "fill_price": fill_price,
            "fill_rate": fill_rate,
            "units": units_out,
        })

    summary = {
        "total": len(out_rows),
        "configured": sum(1 for r in out_rows if r["configured"]),
        "unconfigured": sum(1 for r in out_rows if not r["configured"]),
        "create_count": sum(1 for r in out_rows if not r["configured"] and not r["blocked"]),
        "update_count": sum(1 for r in out_rows if r["configured"] and r["changed"] and not r["blocked"]),
        "unchanged_count": sum(1 for r in out_rows if r["configured"] and not r["changed"] and not r["blocked"]),
        "below_min_count": sum(1 for r in out_rows if r["below_min"]),
        "blocked_count": sum(1 for r in out_rows if r["blocked"]),
    }
    return {
        "tier": {"id": t["id"], "name": t["name"], "active": t["active"], "version": t["version"]},
        "base": body.base,
        "rate": body.rate,
        "mode": body.mode,
        "can_below_min": can_below_min,
        "summary": summary,
        "rows": out_rows,
    }


@route(router, "POST", "/tiers/{tier}/discount/apply")
async def apply_discount(w: Work, tier: int, body: TierBulkApplyIn):
    manage_gate(w)
    if body.allow_below_min:
        w.need("price.low")
    if len({x.product for x in body.items}) != len(body.items):
        raise Stop(422, "同一个商品只能提交一行")
    for x in body.items:
        if x.item_version is None:
            if x.old_price is not None or x.old_mode is not None:
                raise Stop(422, "未配置商品的原配置参数不对")
        elif x.old_price is None or x.old_mode is None:
            raise Stop(422, "已配置商品缺少原配置信息，请重新预览")

    edition = await w.db.fetchval("SELECT business_edition()")
    mark = _bulk_digest(edition, tier, body)
    # 先串行化本企业的同一请求，避免不同等级各自持锁、同时通过重试检查。
    await w.db.execute(
        "SELECT pg_advisory_xact_lock(hashtext($1), hashtext($2))", f"tier_batch:{w.company}", body.key,
    )

    # 固定加锁顺序：等级(FOR NO KEY UPDATE) → 商品(ORDER BY id FOR SHARE) → 等级明细(ORDER BY product FOR NO KEY UPDATE)
    t = await w.db.fetchrow(
        "SELECT id, name, active, version FROM customer_price_tier WHERE id = $1 FOR NO KEY UPDATE",
        tier,
    )
    if t is None:
        raise Stop(404, "找不到这个客户等级")

    replay = await _find_bulk_replay(w, edition, body.key, mark, tier, body)
    if replay is not None:
        return replay

    if not t["active"]:
        raise Stop(409, f"客户等级“{t['name']}”已停用，不能按比例更新折扣", code="inactive")
    if t["version"] != body.tier_version:
        raise Stop(409, f"客户等级“{t['name']}”刚刚改过，请重新预览后再确认", code="changed")

    by_pid = {x.product: x for x in body.items}
    ordered = sorted(by_pid)
    prods = {
        r["id"]: r
        for r in await w.db.fetch(
            "SELECT id, name, trade_price, retail_price, min_price, active, version FROM product WHERE id = ANY($1) ORDER BY id FOR SHARE",
            ordered,
        )
    }
    existing = {
        r["product"]: r
        for r in await w.db.fetch(
            "SELECT product, price, mode, version FROM customer_price_item WHERE tier = $1 AND product = ANY($2) ORDER BY product FOR NO KEY UPDATE",
            tier,
            ordered,
        )
    }

    base_col = "retail_price" if body.base == "retail" else "trade_price"
    base_label = "零售价" if body.base == "retail" else "批发价"
    plan = []
    below_min_names: list[str] = []
    for pid in ordered:
        exp = by_pid[pid]
        p = prods.get(pid)
        if p is None:
            raise Stop(404, "找不到选中的商品，整批未写入")
        if not p["active"]:
            raise Stop(409, f"{p['name']} 已停用，整批未写入", code="inactive")
        if p["version"] != exp.product_version:
            raise Stop(409, f"{p['name']} 的商品资料刚刚改过，请重新预览后再确认", code="changed")

        cur = existing.get(pid)
        if exp.item_version is None:
            if cur is not None:
                raise Stop(409, f"{p['name']} 已被同事设置了等级价，请重新预览后再确认", code="changed")
        elif (
            cur is None
            or cur["version"] != exp.item_version
            or cur["price"] != exp.old_price
            or cur["mode"] != exp.old_mode
        ):
            raise Stop(409, f"{p['name']} 的等级价刚刚改过，请重新预览后再确认", code="changed")

        base_price = _dec(p[base_col])
        if base_price <= 0:
            raise Stop(422, f"{p['name']} 的基本单位{base_label}为 0，不能按比例定价，整批未写入", code="zero_price")
        new_price = (base_price * body.rate / FULL).quantize(Q4, ROUND_HALF_UP)
        if new_price <= 0:
            raise Stop(422, f"{p['name']} 折后新价为 0，不能写入，整批未写入", code="zero_price")
        if new_price != exp.expected_price:
            raise Stop(409, f"{p['name']} 的计算结果与预览不一致，请重新预览后再确认", code="changed")

        min_price = _dec(p["min_price"])
        if min_price > 0 and new_price < min_price:
            below_min_names.append(p["name"])

        plan.append((pid, cur, new_price))

    if below_min_names and not body.allow_below_min:
        names = "、".join(below_min_names[:3]) + (f" 等 {len(below_min_names)} 个商品" if len(below_min_names) > 3 else "")
        raise Stop(409, f"{names} 折后价低于最低售价，不能静默覆盖", code="low")

    created, updated, unchanged = 0, 0, 0
    for pid, cur, new_price in plan:
        if cur is None:
            await w.db.execute(
                """INSERT INTO customer_price_item(company, tier, product, price, mode, updated_at)
                   VALUES ($1, $2, $3, $4, $5, now())""",
                w.company,
                tier,
                pid,
                new_price,
                body.mode,
            )
            created += 1
        elif cur["price"] != new_price or cur["mode"] != body.mode:
            await w.db.execute(
                """UPDATE customer_price_item
                   SET price = $3, mode = $4, version = version + 1, updated_at = now()
                   WHERE tier = $1 AND product = $2""",
                tier,
                pid,
                new_price,
                body.mode,
            )
            updated += 1
        else:
            unchanged += 1

    mode_label = "单价" if body.mode == "price" else "折后单价"
    total = len(plan)
    await w.db.execute(
        """INSERT INTO tier_batch_receipt(company, key, maker, request, created, updated, skipped)
           VALUES ($1, $2, $3, $4, $5, $6, $7)""",
        w.company, body.key, w.account, mark, created, updated, unchanged,
    )
    detail = f"基本单位{base_label} × {plain(body.rate)}%（{mode_label}），共 {total} 项（新增 {created}，更新 {updated}，不变 {unchanged}）"
    await w.log(BULK_LOG_ACTION, t["name"], detail)

    return {
        "tier": tier,
        "tier_version": t["version"],
        "base": body.base,
        "rate": body.rate,
        "mode": body.mode,
        "total": total,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "repeated": False,
    }


# ---------- 查询可见客户当前适用价 ----------

@route(router, "GET", "/applicable")
async def applicable(w: Work, party: int, product: int | None = None, products: str = "", unit: str = "", include_memory: bool = True):
    """查询可见客户当前适用价。支持单商品或批量商品，供开单与后续零售收银复用。"""
    if product is not None:
        return await resolve_applicable_prices(w, party, [product], unit=unit, include_memory=include_memory, strict_single=True)
    raw = [x.strip() for x in products.split(",") if x.strip()]
    if not raw or any(not x.isdigit() for x in raw):
        raise Stop(422, "请选择商品")
    ids = list(dict.fromkeys(int(x) for x in raw))
    if len(ids) > 200:
        raise Stop(422, "一次最多查 200 个商品")
    return await resolve_applicable_prices(w, party, ids, unit=unit, include_memory=include_memory, strict_single=False)
