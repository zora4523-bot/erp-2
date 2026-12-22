"""商品套餐：维护、条码查找与销售开单按标价比例精确展开。"""
import hashlib
from collections import defaultdict
from decimal import ROUND_HALF_DOWN, ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .auth import route
from .catalog import initials, unchanged
from .db import Args, Work, plain
from .rules import ZERO, Stop, cents, spread

router = APIRouter(prefix="/api")

Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]
Qty = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=6)]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4)]
Key = Annotated[str, Field(min_length=8, max_length=64)]

FULL = Decimal(100)
PRICE_STEP = Decimal("0.0001")
MAX_SETS = Decimal(1_000_000)
MAX_QTY = Decimal("999999999.999999")
MAX_PRICE = Decimal("99999999.9999")
MAX_MONEY = Decimal("999999999999.99")

UNIQUE_ERRORS = {
    "product_kit_company_edition_code_key": "套餐编号已经有了",
    "product_kit_company_barcode_idx": "条码已经用在别的套餐上",
    "product_company_barcode_idx": "条码已经用在别的商品上",
    "product_unit_company_barcode_idx": "条码已经用在别的商品上",
    "product_kit_item_company_edition_kit_product_key": "套餐组成里不能重复添加同一个商品",
}


class KitItemIn(BaseModel):
    product: int
    qty: Qty


class KitIn(BaseModel):
    key: Key | None = None
    code: str = Field(default="", max_length=40)
    name: str = Field(min_length=1, max_length=100)
    barcode: str = Field(default="", max_length=40)
    category: int | None = None
    image: int | None = None
    trade_price: Price = ZERO
    retail_price: Price = ZERO
    note: str = Field(default="", max_length=500)
    active: bool = True
    items: list[KitItemIn] = Field(min_length=1, max_length=100)
    version: int | None = None


class KitStatusIn(BaseModel):
    active: bool
    version: int | None = None
    key: Key | None = None


class KitRemoveIn(BaseModel):
    version: int | None = None
    confirm: bool = False
    key: Key | None = None


class KitExpandIn(BaseModel):
    price_type: Literal["trade", "retail"] = "trade"
    sets: Qty = Decimal(1)
    warehouse: int | None = None


# ---------- 权限与数据范围 ----------

def can_manage(w: Work) -> bool:
    """维护套餐必须同时具备商品和改价权限，且不限仓、不限本人。"""
    return w.can("product.edit") and w.can("price.edit") and w.whole


def need_manage(w: Work):
    w.need("product.edit", "price.edit")
    if w.warehouses is not None:
        raise Stop(403, "受限于指定仓库的员工不能维护商品套餐")
    if w.scopes:
        raise Stop(403, "维护商品套餐需要完整数据范围")
    if w.own:
        raise Stop(403, "仅看本人单据的员工不能维护商品套餐")


def can_remove(w: Work) -> bool:
    """只有店主（老板）在具备完整维护范围时可以移除未使用的已停用套餐。"""
    return w.me.get("role") == "owner" and can_manage(w)


def need_remove(w: Work):
    if w.me.get("role") != "owner":
        raise Stop(403, "只有老板才能移除商品套餐")
    need_manage(w)


def has_warehouse_access(w: Work) -> bool:
    """w.warehouses 为 None 表示全部仓库，为空列表表示没有任何仓库授权。"""
    return w.warehouses is None or len(w.warehouses) > 0


def can_sale_read(w: Work) -> bool:
    return w.can("sale.view") and w.can("sale.edit") and has_warehouse_access(w)


def need_read(w: Work) -> bool:
    """返回当前操作人是否具备套餐维护权；否则只允许具备销售查看+开单且有仓授权的人读取适用套餐。"""
    if can_manage(w):
        return True
    if not (w.can("sale.view") and w.can("sale.edit")):
        w.need("sale.view", "sale.edit")
    if not has_warehouse_access(w):
        raise Stop(403, "没有可用的仓库权限，不能查看商品套餐")
    return False


def need_expand(w: Work, warehouse: int | None = None):
    w.need("sale.view", "sale.edit")
    if not has_warehouse_access(w):
        raise Stop(403, "没有可用的仓库权限，不能展开商品套餐")
    if warehouse is not None:
        w.in_warehouse(warehouse)


# ---------- 精确分摊展开（可供销售开单、收银直接复用） ----------

def _parse_sets(sets: Decimal | int) -> Decimal:
    value = Decimal(sets) if isinstance(sets, int) else sets
    if value <= ZERO:
        raise Stop(422, "套数要大于 0")
    if value != value.to_integral_value():
        raise Stop(422, "套数必须是正整数")
    if value > MAX_SETS:
        raise Stop(422, "套数太大了")
    return value.to_integral_value()


def allocate_kit_lines(
    kit: dict,
    items: list[dict],
    *,
    price_type: Literal["trade", "retail"] = "trade",
    sets: Decimal | int = Decimal(1),
    allow_low: bool = False,
):
    """按子商品标价比例把指定套数展开为真实 LineIn 列表及分摊明细。

    口径：
    - 套餐总价 = 套餐单价(批发/零售) × 套数，必须精确到分（不能产生价差）；
    - 按各子商品对应价格档位的标价小计（单套数量 × 子商品标价）比例使用 spread 分摊到分；
    - 每行按 分摊金额 / 展开数量 计算四位单价，并校验 cents(展开数量 × 四位单价) == 分摊金额，
      无法精确还原时直接拒绝（422, code='precision'），绝不产生价差或随手补差；
    - 所有展开行 gift=False、rate=100，禁止绕过最低售价（无 price.low 时任一子件单价 < min_price 拒绝 409, code='low'）。
    """
    from .docs import LineIn

    if price_type not in ("trade", "retail"):
        raise Stop(422, "价格类型只能选批发价或零售价")
    sets_dec = _parse_sets(sets)
    if not kit["active"]:
        raise Stop(409, f"套餐“{kit['name']}”已停用")
    if not items:
        raise Stop(422, f"套餐“{kit['name']}”没有组成商品")

    price_field = "trade_price" if price_type == "trade" else "retail_price"
    tier_label = "批发价" if price_type == "trade" else "零售价"
    kit_price: Decimal = kit[price_field]
    if kit_price <= ZERO:
        raise Stop(422, f"套餐“{kit['name']}”还没有设置{tier_label}")

    raw_total = kit_price * sets_dec
    target_total = cents(raw_total)
    if raw_total != target_total:
        raise Stop(422, f"套餐总金额 {plain(raw_total)} 不能精确到分，不能产生价差，请调整套餐{tier_label}或套数", code="precision")
    if target_total > MAX_MONEY:
        raise Stop(422, "套餐总金额超出范围")

    weights: list[Decimal] = []
    line_qtys: list[Decimal] = []
    list_prices: list[Decimal] = []
    for item in items:
        if not item["active"]:
            raise Stop(409, f"套餐里的商品“{item['name']}”已停用，不能展开开单")
        list_price: Decimal = item[price_field]
        if list_price <= ZERO:
            raise Stop(422, f"子商品“{item['name']}”没有设置{tier_label}，无法按标价比例分摊")
        line_qty = item["qty"] * sets_dec
        if line_qty <= ZERO or line_qty > MAX_QTY:
            raise Stop(422, f"子商品“{item['name']}”展开数量超出范围")
        weights.append(item["qty"] * list_price)
        line_qtys.append(line_qty)
        list_prices.append(list_price)

    amounts = spread(target_total, weights)
    note = f"套餐：{kit['name']}（{plain(sets_dec)}套）"
    line_models: list[LineIn] = []
    details: list[dict] = []

    for idx, (item, line_qty, list_price, amount) in enumerate(zip(items, line_qtys, list_prices, amounts), 1):
        if amount <= ZERO:
            raise Stop(422, f"子商品“{item['name']}”分摊金额为 0，无法精确分摊，请调整套餐{tier_label}或套数", code="precision")
        exact = amount / line_qty
        unit_price = exact.quantize(PRICE_STEP, ROUND_HALF_UP)
        if cents(line_qty * unit_price) != amount:
            alt = exact.quantize(PRICE_STEP, ROUND_HALF_DOWN)
            if alt != unit_price and cents(line_qty * alt) == amount:
                unit_price = alt
            else:
                raise Stop(
                    422,
                    f"子商品“{item['name']}”分摊金额 {amount:.2f} 按数量 {plain(line_qty)} 折算四位单价无法精确还原，不能产生价差，请调整套餐{tier_label}或套数",
                    code="precision",
                )
        if unit_price <= ZERO or unit_price > MAX_PRICE:
            raise Stop(422, f"子商品“{item['name']}”分摊单价超出范围", code="precision")
        if item["min_price"] > ZERO and not allow_low and unit_price < item["min_price"]:
            raise Stop(409, f"套餐展开后，{item['name']} 低于最低售价", code="low")

        model = LineIn(product=item["product"], unit=item["unit"], qty=line_qty, price=unit_price, rate=FULL, gift=False, note=note)
        line_models.append(model)
        details.append({
            "n": idx,
            "product": item["product"],
            "code": item["code"],
            "name": item["name"],
            "spec": item["spec"],
            "unit": item["unit"],
            "per_kit_qty": item["qty"],
            "qty": line_qty,
            "list_price": list_price,
            "list_amount": cents(line_qty * list_price),
            "price": unit_price,
            "rate": FULL,
            "amount": amount,
            "gift": False,
            "note": note,
            **({"stock": item["stock"]} if "stock" in item else {}),
        })

    if sum((cents(m.qty * m.price * m.rate / FULL) for m in line_models), ZERO) != raw_total:
        raise Stop(422, "套餐分摊金额合计与套餐总价不一致，不能产生价差", code="precision")

    list_total = sum((w * sets_dec for w in weights), ZERO)
    return line_models, details, target_total, list_total


# ---------- 数据库读写与复用展开 ----------

def _digest(body: KitIn, *, image: int | None = None) -> str:
    exclude = {"key", "version"}
    if image is None:
        exclude.add("image")
    sample = body if body.image == image else body.model_copy(update={"image": image})
    return hashlib.blake2b(sample.model_dump_json(exclude=exclude).encode(), digest_size=8).hexdigest()


def _again(seen, mark: str) -> dict:
    if seen["hash"] != mark:
        if seen["removed"]:
            raise Stop(409, f"刚才那次已经保存成套餐 {seen['code']} 且已移除，这次改的内容没有存进去，请重新新建", code="repeated", id=seen["id"])
        raise Stop(409, f"刚才那次已经保存成套餐 {seen['code']}，这次改的内容没有存进去，请打开原套餐修改", code="repeated", id=seen["id"])
    out = {"id": seen["id"], "code": seen["code"], "active": seen["active"], "image": seen["image"], "version": seen["version"], "repeated": True}
    if seen["removed"]:
        out["removed"] = True
    return out


def _same_kit_state(old, old_items, body: KitIn, image: int | None) -> bool:
    code = body.code.strip()
    return (
        (not code or old["code"] == code)
        and old["name"] == body.name.strip()
        and old["category"] == body.category
        and old["barcode"] == body.barcode.strip()
        and old["image"] == image
        and old["trade_price"] == body.trade_price
        and old["retail_price"] == body.retail_price
        and old["note"] == body.note
        and old["active"] == body.active
        and [(r["product"], r["qty"]) for r in old_items] == [(x.product, x.qty) for x in body.items]
    )


async def _next_code(w: Work) -> str:
    while True:
        n = await w.db.fetchval(
            "INSERT INTO counter VALUES ($1, 'product_kit', '2000-01-01', 1) ON CONFLICT (company, name, day) DO UPDATE SET n = counter.n + 1 RETURNING n",
            w.company,
        )
        code = f"TC{n:05d}"
        if not await w.db.fetchval("SELECT 1 FROM product_kit WHERE code = $1", code):
            return code


def _brief(items: list[dict]) -> str:
    head = "、".join(f"{x['name']}×{plain(x['qty'])}{x['unit']}" for x in items[:3])
    return f"{head} 等 {len(items)} 项" if len(items) > 3 else head


def _pack_kit(row, items: list[dict]) -> dict:
    disabled = sum(1 for x in items if not x["active"])
    trade_sum = cents(sum((x["qty"] * x["trade_price"] for x in items), ZERO))
    retail_sum = cents(sum((x["qty"] * x["retail_price"] for x in items), ZERO))
    out = dict(row)
    out.pop("company", None)
    out.pop("edition", None)
    out.pop("key", None)
    out.pop("hash", None)
    out.pop("pinyin", None)
    out.pop("removed", None)
    return out | {
        "item_count": len(items),
        "disabled_items": disabled,
        "usable": bool(out["active"] and items and disabled == 0),
        "trade_list_total": trade_sum,
        "retail_list_total": retail_sum,
        "brief": _brief(items),
        "items": items,
    }


async def _fetch_items(w: Work, kit_ids: list[int], warehouse: int | None = None) -> dict[int, list[dict]]:
    if not kit_ids:
        return {}
    rows = await w.db.fetch(
        """SELECT i.kit, i.n, i.product, i.qty, p.code, p.name, p.spec, p.barcode, p.unit, p.trade_price, p.retail_price, p.min_price, p.active,
            coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product = p.id AND ($2::bigint IS NULL OR s.warehouse = $2) AND ($3::bigint[] IS NULL OR s.warehouse = ANY($3))), 0) AS stock
        FROM product_kit_item i JOIN product_kit k ON k.id = i.kit JOIN product p ON p.id = i.product
        WHERE i.kit = ANY($1) AND NOT k.removed ORDER BY i.kit, i.n""",
        kit_ids, warehouse, w.stock_warehouses if w.can_query_stock(warehouse) else [],
    )
    grouped: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        item = dict(r)
        if not w.can_query_stock(warehouse):
            item.pop("stock", None)
        kid = item.pop("kit")
        grouped[kid].append(item)
    return grouped


async def _load_kit(w: Work, ref: int, *, warehouse: int | None = None) -> dict:
    r = await w.db.fetchrow(
        "SELECT k.*, c.name AS category_name, EXISTS (SELECT 1 FROM doc_kit dk WHERE dk.kit = k.id) AS used "
        "FROM product_kit k LEFT JOIN category c ON c.id = k.category WHERE k.id = $1 AND NOT k.removed "
        "AND NOT EXISTS (SELECT 1 FROM product_kit_item i LEFT JOIN product p ON p.id=i.product WHERE i.kit=k.id AND p.id IS NULL)",
        ref,
    )
    if r is None:
        raise Stop(404, "找不到这个套餐")
    items = (await _fetch_items(w, [ref], warehouse)).get(ref, [])
    return _pack_kit(r, items)


def _check_readable(kit: dict, manager: bool):
    if not manager:
        if not kit["active"]:
            raise Stop(409, f"套餐“{kit['name']}”已停用")
        if not kit["usable"]:
            raise Stop(409, f"套餐“{kit['name']}”包含已停用的商品，暂时不能使用")


async def expand_kit_lines(
    w: Work,
    ref: int,
    *,
    price_type: Literal["trade", "retail"] = "trade",
    sets: Decimal | int = Decimal(1),
    warehouse: int | None = None,
    check_perm: bool = True,
):
    """可复用的服务端展开函数：返回 (汇总元数据, list[LineIn], 行分摊明细)。"""
    if check_perm:
        need_expand(w, warehouse)
    elif warehouse is not None:
        w.in_warehouse(warehouse)
    if warehouse is not None and not await w.db.fetchval("SELECT active FROM warehouse WHERE id = $1", warehouse):
        raise Stop(422, "仓库不存在或已停用")

    kit = await _load_kit(w, ref, warehouse=warehouse)
    sets_dec = _parse_sets(sets)
    line_models, details, total, list_total = allocate_kit_lines(
        kit, kit["items"], price_type=price_type, sets=sets_dec, allow_low=w.can("price.low"),
    )
    meta = {
        "kit": {"id": kit["id"], "version": kit["version"], "code": kit["code"], "name": kit["name"], "barcode": kit["barcode"], "image": kit["image"]},
        "price_type": price_type,
        "sets": sets_dec,
        "unit_price": kit["trade_price"] if price_type == "trade" else kit["retail_price"],
        "total": total,
        "list_total": cents(list_total),
    }
    return meta, line_models, details


async def expand_kit(
    w: Work,
    ref: int,
    *,
    price_type: Literal["trade", "retail"] = "trade",
    sets: Decimal | int = Decimal(1),
    warehouse: int | None = None,
    check_perm: bool = True,
) -> dict:
    """可复用的服务端展开函数：返回可直接序列化给开单/收银的完整字典（lines 可直接作为 /api/docs 的 lines）。"""
    meta, line_models, details = await expand_kit_lines(
        w, ref, price_type=price_type, sets=sets, warehouse=warehouse, check_perm=check_perm,
    )
    return meta | {
        "lines": [m.model_dump(exclude={"src_line", "ago"}) for m in line_models],
        "items": details,
    }


async def _put_items(w: Work, kit_id: int, items: list[KitItemIn]):
    await w.db.execute("DELETE FROM product_kit_item WHERE kit = $1", kit_id)
    await w.db.execute(
        "INSERT INTO product_kit_item(company, kit, n, product, qty) SELECT $1, $2, * FROM unnest($3::int[], $4::bigint[], $5::numeric[])",
        w.company, kit_id, list(range(1, len(items) + 1)), [x.product for x in items], [x.qty for x in items],
    )


async def _validate_kit(w: Work, b: KitIn, ref: int | None, old_products: set[int], image: int | None) -> tuple[str, str, str]:
    name = b.name.strip()
    if not name:
        raise Stop(422, "套餐名称没有填")
    seen_products: set[int] = set()
    for n, item in enumerate(b.items, 1):
        if item.qty <= ZERO:
            raise Stop(422, f"第 {n} 行商品数量要大于 0")
        if item.product in seen_products:
            raise Stop(422, "套餐组成里不能重复添加同一个商品")
        seen_products.add(item.product)
    if b.category is not None and not await w.db.fetchval("SELECT 1 FROM category WHERE id = $1", b.category):
        raise Stop(422, "选择的分类不存在")
    if image is not None and (image <= 0 or not await w.db.fetchval("SELECT 1 FROM file WHERE id = $1", image)):
        raise Stop(422, "选择的套餐图片不存在")

    ids = sorted(seen_products)
    # 先锁商品再写套餐：写套餐时要核对条码，改商品也是先锁商品再核对，先后反过来会互相等死
    goods = {r["id"]: r for r in await w.db.fetch("SELECT id, name, active FROM product WHERE id = ANY($1) ORDER BY id FOR KEY SHARE", ids)}
    if len(goods) != len(ids):
        raise Stop(422, "套餐组成里有不存在的商品")
    for item in b.items:
        p = goods[item.product]
        if not p["active"]:
            if ref is None or b.active or item.product not in old_products:
                raise Stop(409, f"商品“{p['name']}”已停用，不能{'启用该套餐' if ref is not None and b.active else '加入套餐'}")

    code, barcode = b.code.strip(), b.barcode.strip()
    if barcode:
        clash = await w.db.fetchrow(
            "SELECT p.name FROM product p LEFT JOIN product_unit u ON u.product = p.id WHERE p.barcode = $1 OR u.barcode = $1 LIMIT 1",
            barcode,
        )
        if clash:
            raise Stop(409, f"条码已经用在商品“{clash['name']}”上")
        kclash = await w.db.fetchrow("SELECT name FROM product_kit WHERE barcode = $1 AND NOT removed AND id IS DISTINCT FROM $2 LIMIT 1", barcode, ref)
        if kclash:
            raise Stop(409, f"条码已经用在套餐“{kclash['name']}”上")
    if code and await w.db.fetchval("SELECT 1 FROM product_kit WHERE code = $1 AND NOT removed AND id IS DISTINCT FROM $2 LIMIT 1", code, ref):
        raise Stop(409, "套餐编号已经有了")
    return code, name, barcode


# ---------- 接口路由 ----------

@route(router, "GET", "/product-kits")
async def list_kits(
    w: Work,
    q: str = "",
    code: str = "",
    category: int | None = None,
    active: bool = True,
    usable: bool = False,
    warehouse: int | None = None,
    page: Page = 1,
    size: Size = 30,
):
    """商品套餐列表与搜索。维护人可看在用/停用全部套餐；销售仅可查看启用且子商品均在用的适用套餐。"""
    manager = need_read(w)
    if warehouse is not None:
        w.in_warehouse(warehouse)
    if not manager and not active:
        raise Stop(403, "你没有维护商品套餐的权限，只能查看启用中的适用套餐")

    a = Args()
    where = ["NOT k.removed", f"k.active = {a(active)}"]
    if not manager or usable:
        where.append("k.active AND EXISTS (SELECT 1 FROM product_kit_item i WHERE i.kit = k.id) AND NOT EXISTS (SELECT 1 FROM product_kit_item i LEFT JOIN product p ON p.id = i.product WHERE i.kit = k.id AND p.active IS NOT TRUE)")
    if c := code.strip():
        p = a(c)
        where.append(f"(k.barcode = {p} OR k.code = {p})")
    if category is not None:
        where.append(f"k.category = {a(category)}")
    for term in q.split()[:5]:
        like = a(f"%{term}%")
        where.append(
            f"(k.name ILIKE {like} OR k.code ILIKE {like} OR k.barcode ILIKE {like} OR k.pinyin ILIKE {like} "
            f"OR EXISTS (SELECT 1 FROM product_kit_item i JOIN product p ON p.id = i.product WHERE i.kit = k.id AND (p.name ILIKE {like} OR p.code ILIKE {like} OR p.barcode ILIKE {like})))"
        )
    cond = " AND ".join(where)
    count = await w.db.fetchval(f"SELECT count(*) FROM product_kit k WHERE {cond}", *a.values)
    exact = f"({a(q.strip())} IN (k.code, k.barcode)) DESC, " if q.strip() else ""
    rows = await w.db.fetch(
        f"""SELECT k.*, c.name AS category_name, EXISTS (SELECT 1 FROM doc_kit dk WHERE dk.kit = k.id) AS used
        FROM product_kit k LEFT JOIN category c ON c.id = k.category
        WHERE {cond} ORDER BY {exact}k.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    items_map = await _fetch_items(w, [r["id"] for r in rows], warehouse)
    return {"rows": [_pack_kit(r, items_map.get(r["id"], [])) for r in rows], "page": page, "size": size, "count": count, "can_manage": manager, "can_remove": can_remove(w)}


@route(router, "GET", "/product-kits/barcode")
async def find_by_barcode(w: Work, barcode: str = Query(min_length=1, max_length=40), warehouse: int | None = None):
    """按条码精确查找套餐。"""
    manager = need_read(w)
    if warehouse is not None:
        w.in_warehouse(warehouse)
    clean = barcode.strip()
    if not clean:
        raise Stop(422, "请填写条码")
    ref = await w.db.fetchval("SELECT id FROM product_kit WHERE barcode = $1 AND NOT removed", clean)
    if ref is None:
        raise Stop(404, "找不到对应条码的套餐")
    kit = await _load_kit(w, ref, warehouse=warehouse)
    _check_readable(kit, manager)
    return kit


@route(router, "GET", "/product-kits/{ref}")
async def get_kit(w: Work, ref: int, warehouse: int | None = None):
    """查看单个套餐详情及组成明细。"""
    manager = need_read(w)
    if warehouse is not None:
        w.in_warehouse(warehouse)
    kit = await _load_kit(w, ref, warehouse=warehouse)
    _check_readable(kit, manager)
    return kit


@route(router, "POST", "/product-kits")
async def add_kit(w: Work, body: KitIn):
    """新建商品套餐。"""
    need_manage(w)
    mark = _digest(body, image=body.image)
    if body.key:
        # 同一请求先排队再查条码，避免重试在第一次提交后误报条码重复。
        await w.db.execute("SELECT pg_advisory_xact_lock(hashtext($1), hashtext($2))", f"kit_request:{w.company}", body.key)
        seen = await w.db.fetchrow("SELECT id, code, active, image, version, hash, removed FROM product_kit WHERE key = $1", body.key)
        if seen:
            return _again(seen, mark)

    code, name, barcode = await _validate_kit(w, body, None, set(), body.image)
    code = code or await _next_code(w)
    try:
        if body.key:
            ref = await w.db.fetchval(
                """INSERT INTO product_kit(company, code, name, category, barcode, image, trade_price, retail_price, note, pinyin, active, key, hash)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                ON CONFLICT (company, edition, key) WHERE key IS NOT NULL DO NOTHING RETURNING id""",
                w.company, code, name, body.category, barcode, body.image, body.trade_price, body.retail_price, body.note, initials(name), body.active, body.key, mark,
            )
            if ref is None:
                return _again(await w.db.fetchrow("SELECT id, code, active, image, version, hash, removed FROM product_kit WHERE key = $1", body.key), mark)
        else:
            ref = await w.db.fetchval(
                """INSERT INTO product_kit(company, code, name, category, barcode, image, trade_price, retail_price, note, pinyin, active, hash)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) RETURNING id""",
                w.company, code, name, body.category, barcode, body.image, body.trade_price, body.retail_price, body.note, initials(name), body.active, mark,
            )
        await _put_items(w, ref, body.items)
    except asyncpg.UniqueViolationError as e:
        raise Stop(409, UNIQUE_ERRORS.get(e.constraint_name, "已经有一样的套餐记录了"))
    await w.log("新建商品套餐", f"{code} {name}")
    return {"id": ref, "code": code, "active": body.active, "image": body.image, "version": 1}


@route(router, "PUT", "/product-kits/{ref}")
async def edit_kit(w: Work, ref: int, body: KitIn):
    """修改商品套餐资料、图像、价格、状态及组成明细。旧客户端未传 image 时保留原图。"""
    need_manage(w)
    old = await w.db.fetchrow(
        "SELECT id, code, name, category, barcode, image, trade_price, retail_price, note, active, version, hash, removed "
        "FROM product_kit WHERE id = $1 FOR NO KEY UPDATE",
        ref,
    )
    if old is None or old["removed"]:
        raise Stop(404, "找不到这个套餐")
    image = body.image if "image" in body.model_fields_set else old["image"]
    old_item_rows = await w.db.fetch("SELECT product, qty FROM product_kit_item WHERE kit = $1 ORDER BY n", ref)
    mark = _digest(body, image=image)
    if (
        body.version is not None
        and body.version == old["version"] - 1
        and old["hash"] == mark
        and _same_kit_state(old, old_item_rows, body, image)
    ):
        return {"id": ref, "code": old["code"], "active": old["active"], "image": old["image"], "version": old["version"], "repeated": True}
    unchanged("商品套餐", body.version, old["version"])
    old_products = {r["product"] for r in old_item_rows}
    code, name, barcode = await _validate_kit(w, body, ref, old_products, image)
    code = code or old["code"]
    try:
        await w.db.execute(
            """UPDATE product_kit SET code = $2, name = $3, category = $4, barcode = $5, image = $6, trade_price = $7, retail_price = $8,
                note = $9, pinyin = $10, active = $11, hash = $12, version = version + 1, updated_at = now() WHERE id = $1""",
            ref, code, name, body.category, barcode, image, body.trade_price, body.retail_price, body.note, initials(name), body.active, mark,
        )
        await _put_items(w, ref, body.items)
    except asyncpg.UniqueViolationError as e:
        raise Stop(409, UNIQUE_ERRORS.get(e.constraint_name, "已经有一样的套餐记录了"))
    await w.log("修改商品套餐", f"{code} {name}")
    return {"id": ref, "code": code, "active": body.active, "image": image, "version": old["version"] + 1}


@route(router, "POST", "/product-kits/{ref}/status")
async def set_kit_status(w: Work, ref: int, body: KitStatusIn):
    """启用或停用商品套餐（重复同状态与重试幂等）。"""
    need_manage(w)
    old = await w.db.fetchrow("SELECT id, code, name, active, version, removed FROM product_kit WHERE id = $1 FOR NO KEY UPDATE", ref)
    if old is None or old["removed"]:
        raise Stop(404, "找不到这个套餐")
    if old["active"] == body.active:
        if body.version is None or body.version == old["version"]:
            return {"id": ref, "active": old["active"], "version": old["version"]}
        if body.version == old["version"] - 1:
            return {"id": ref, "active": old["active"], "version": old["version"], "repeated": True}
    unchanged("商品套餐", body.version, old["version"])
    if body.active:
        items = await w.db.fetch("SELECT p.name, p.active FROM product_kit_item i JOIN product p ON p.id = i.product WHERE i.kit = $1 ORDER BY i.n", ref)
        if not items:
            raise Stop(422, "套餐没有组成商品，不能启用")
        if bad := next((x for x in items if not x["active"]), None):
            raise Stop(409, f"子商品“{bad['name']}”已停用，无法启用这个套餐")
    await w.db.execute("UPDATE product_kit SET active = $2, version = version + 1, updated_at = now() WHERE id = $1", ref, body.active)
    await w.log("启用商品套餐" if body.active else "停用商品套餐", f"{old['code']} {old['name']}")
    return {"id": ref, "active": body.active, "version": old["version"] + 1}


@route(router, "POST", "/product-kits/{ref}/remove")
async def remove_kit(w: Work, ref: int, body: KitRemoveIn):
    """店主明确确认后软移除未使用的已停用商品套餐，保留 key 防御重试并保护历史引用。"""
    need_remove(w)
    if not body.confirm:
        raise Stop(422, "请先确认移除这个商品套餐")
    if body.version is None or body.version < 1:
        raise Stop(422, "请刷新后携带当前版本再移除套餐")
    old = await w.db.fetchrow(
        "SELECT id, code, name, active, version, removed FROM product_kit WHERE id = $1 FOR UPDATE",
        ref,
    )
    if old is None:
        raise Stop(404, "找不到这个套餐")
    if old["removed"]:
        if body.version in (old["version"] - 1, old["version"]):
            return {"id": ref, "code": old["code"], "active": False, "removed": True, "version": old["version"], "repeated": True}
        unchanged("商品套餐", body.version, old["version"])
    unchanged("商品套餐", body.version, old["version"])
    if old["active"]:
        raise Stop(409, "在用套餐不能直接移除，请先停用")
    if await w.db.fetchval("SELECT 1 FROM doc_kit WHERE kit = $1 LIMIT 1", ref):
        raise Stop(409, "这个套餐已有单据引用，不能移除，只能停用保留历史")
    await w.db.execute("DELETE FROM product_kit_item WHERE kit = $1", ref)
    await w.db.execute(
        """UPDATE product_kit
        SET removed = true, active = false, barcode = '', category = NULL, image = NULL,
            version = version + 1, updated_at = now()
        WHERE id = $1""",
        ref,
    )
    await w.log("移除商品套餐", f"{old['code']} {old['name']}")
    return {"id": ref, "code": old["code"], "active": False, "removed": True, "version": old["version"] + 1}


@route(router, "POST", "/product-kits/{ref}/expand")
async def expand_kit_route(w: Work, ref: int, body: KitExpandIn):
    """把指定套餐按批发价或零售价与套数展开为可供销售开单使用的多条真实 LineIn 及分摊明细。"""
    return await expand_kit(w, ref, price_type=body.price_type, sets=body.sets, warehouse=body.warehouse)
