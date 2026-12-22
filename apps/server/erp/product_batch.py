"""商品批量操作（W009）：独立筛选多选、预览旧值新值与整批原子执行。

支持动作：
- category：批量移动分类（可移至指定分类或清空为未分类）
- enable：批量启用已停用商品
- disable：符合条件的逐仓零库存停用（保护在用套餐与未完成单据，不删商品/历史/库存）
- price：批量调整基本单位的批发价或零售价（直接填价或按原价比例，单独验改价权，保护最低售价，绝不动采购成本与大单位定价）

加锁顺序与 engine.py / catalog.py 保持一致：
  (advisory key lock) → product_cost (ORDER BY product) → stock (ORDER BY warehouse, product) → product (ORDER BY id) → category / product_kit
全程使用 FOR NO KEY UPDATE / FOR SHARE，绝不反序锁单据或往来单位。
"""
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from . import engine, product_kits
from .auth import route
from .catalog import words
from .db import Args, Work, plain
from .rules import DOCS, ZERO, Stop

router = APIRouter(prefix="/api/products/batch")

Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]
Key = Annotated[str, Field(min_length=8, max_length=64)]
PositiveDecimal = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]

MAX_BATCH = 200
MAX_PRICE = Decimal("99999999.9999")
MAX_PERCENT = Decimal("1000")
PRICE_STEP_2 = Decimal("0.01")
PRICE_STEP_4 = Decimal("0.0001")
HUNDRED = Decimal(100)

class BatchItemRef(BaseModel):
    id: int = Field(gt=0)
    version: int = Field(ge=1)


class BatchPreviewIn(BaseModel):
    action: Literal["category", "enable", "disable", "price"]
    items: list[BatchItemRef] = Field(min_length=1, max_length=MAX_BATCH)
    category: int | None = None
    price_field: Literal["trade_price", "retail_price"] | None = None
    price_mode: Literal["fixed", "percent"] | None = None
    price_value: PositiveDecimal | None = None
    price_scale: Literal[2, 4] = 2


class BatchApplyIn(BatchPreviewIn):
    key: Key


# ---------- 权限与校验 ----------

def need_batch_manage(w: Work, *, price: bool = False):
    """商品批量操作仅限具备商品管理权限且不限仓、不限本人的全范围管理员；改价单独验 price.edit。"""
    w.need("product.edit")
    if w.warehouses is not None:
        raise Stop(403, "受限于指定仓库的员工不能执行商品批量操作")
    if w.scopes:
        raise Stop(403, "商品批量操作需要完整数据范围")
    if w.own:
        raise Stop(403, "仅看本人单据的员工不能执行商品批量操作")
    if price:
        w.need("price.edit")


def _fmt_price(x: Decimal) -> str:
    s = format(x.quantize(PRICE_STEP_4, ROUND_HALF_UP), "f")
    head, tail = s.split(".")
    if tail.endswith("00"):
        tail = tail[:2]
    elif tail.endswith("0"):
        tail = tail[:3]
    return f"{head}.{tail}"


def _price_label(field: str | None) -> str:
    return "批发价" if field == "trade_price" else "零售价"


def _action_label(body: BatchPreviewIn) -> str:
    if body.action == "category":
        return "批量移动分类"
    if body.action == "enable":
        return "批量启用商品"
    if body.action == "disable":
        return "批量零库存停用"
    return f"批量调整基本单位{_price_label(body.price_field)}"


def _validate_request(body: BatchPreviewIn) -> list[int]:
    ids = [x.id for x in body.items]
    if len(set(ids)) != len(ids):
        raise Stop(422, "同一个商品不能重复选择")
    if body.action == "category":
        if body.category is not None and body.category <= 0:
            raise Stop(422, "目标分类不对")
    elif body.action == "price":
        if body.price_field not in ("trade_price", "retail_price"):
            raise Stop(422, "请选择要调整批发价还是零售价")
        if body.price_mode not in ("fixed", "percent"):
            raise Stop(422, "请选择直接填价或按原价比例")
        if body.price_value is None or body.price_value <= ZERO:
            raise Stop(422, "请填写大于 0 的调价数值")
        if body.price_mode == "fixed" and body.price_value > MAX_PRICE:
            raise Stop(422, "单价超出允许范围")
        if body.price_mode == "percent" and body.price_value > MAX_PERCENT:
            raise Stop(422, "调价比例须在 0 到 1000% 之间")
    return sorted(ids)


def _clean_key(raw: str) -> str:
    key = raw.strip()
    if len(key) < 8 or len(key) > 64:
        raise Stop(422, "操作编号长度不对")
    return key


def _request_text(body: BatchApplyIn) -> str:
    payload = {
        "action": body.action,
        "category": body.category if body.action == "category" else None,
        "price_field": body.price_field if body.action == "price" else None,
        "price_mode": body.price_mode if body.action == "price" else None,
        "price_value": plain(body.price_value) if body.action == "price" and body.price_value is not None else None,
        "price_scale": body.price_scale if body.action == "price" and body.price_mode == "percent" else None,
        "items": [[x.id, x.version] for x in sorted(body.items, key=lambda i: i.id)],
    }
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


# ---------- 停用保护依赖查询 ----------

async def _fetch_nonzero_warehouses(w: Work, pids: list[int], *, lock: bool = False) -> dict[int, list[dict]]:
    if not pids:
        return {}
    if lock:
        rows = await w.db.fetch(
            """SELECT s.product, s.warehouse, h.name AS warehouse_name, s.qty
               FROM stock s
               JOIN warehouse h ON h.id = s.warehouse
               WHERE s.product = ANY($1)
               ORDER BY s.warehouse, s.product
               FOR NO KEY UPDATE OF s""",
            pids,
        )
    else:
        rows = await w.db.fetch(
            """SELECT s.product, s.warehouse, h.name AS warehouse_name, s.qty
               FROM stock s
               JOIN warehouse h ON h.id = s.warehouse
               WHERE s.product = ANY($1) AND s.qty <> 0
               ORDER BY s.warehouse, s.product""",
            pids,
        )
    out: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        if r["qty"] != ZERO:
            out[r["product"]].append({"warehouse": r["warehouse"], "name": r["warehouse_name"], "qty": r["qty"]})
    return out


async def _fetch_active_kits(w: Work, pids: list[int], *, lock: bool = False) -> dict[int, list[dict]]:
    if not pids:
        return {}
    sql = """SELECT i.product, k.id, k.code, k.name
             FROM product_kit_item i
             JOIN product_kit k ON k.id = i.kit
             WHERE i.product = ANY($1) AND k.active
             ORDER BY k.id, i.product"""
    if lock:
        sql += " FOR SHARE OF k"
    rows = await w.db.fetch(sql, pids)
    out: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["product"]].append({"id": r["id"], "code": r["code"], "name": r["name"]})
    return out


async def _fetch_open_docs(w: Work, pids: list[int]) -> dict[int, list[dict]]:
    if not pids:
        return {}
    rows = await w.db.fetch(
        """SELECT DISTINCT l.product, d.id, d.type, d.no, d.status
           FROM doc_line l
           JOIN doc d ON d.id = l.doc
           WHERE l.product = ANY($1)
             AND (
               d.status = 'draft'
               OR (d.status = 'done' AND d.type IN ('sale_order', 'purchase_order') AND NOT d.closed AND l.done < l.base)
             )
           ORDER BY d.id, l.product""",
        pids,
    )
    out: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        kind = DOCS.get(r["type"])
        type_name = kind.name if kind else r["type"]
        stage = "草稿" if r["status"] == "draft" else "未履约"
        out[r["product"]].append({
            "id": r["id"],
            "type": r["type"],
            "type_name": type_name,
            "no": r["no"],
            "status": r["status"],
            "label": f"{type_name} {r['no']}（{stage}）",
        })
    return out


def _disable_blockers(w: Work, nonzero: list[dict], cost_nonzero: bool, kits: list[dict], open_docs: list[dict]):
    """所有关联业务都阻止停用。只把本岗可查看的资料带到列表、预览和失败提示。"""
    stock = w.can_query_stock()
    allowed_kits = kits if product_kits.can_manage(w) or product_kits.can_sale_read(w) else []
    docs = [r for r in open_docs if r["type"] in DOCS and w.can(DOCS[r["type"]].module + ".view")]
    details = {
        "nonzero_warehouses": nonzero if stock else [],
        "active_kits": allowed_kits,
        "open_docs": docs[:5],
        "open_doc_count": len(docs),
    }
    reasons, codes = [], []
    if nonzero and stock:
        detail = "、".join(f"{x['name']} {engine.show(x['qty'])}" for x in nonzero[:4])
        if len(nonzero) > 4:
            detail += f" 等 {len(nonzero)} 仓"
        reasons.append(f"存在非零仓库库存（{detail}），须逐仓清零后再停用")
        codes.append("stock")
    elif nonzero or cost_nonzero:
        reasons.append("商品库存账尚未清零，不能停用")
        codes.append("stock")
    if kits:
        detail = "、".join(f"{x['name']}（{x['code']}）" for x in allowed_kits[:3])
        if len(allowed_kits) > 3:
            detail += f" 等 {len(allowed_kits)} 个"
        reasons.append("正在被启用套餐使用" + (f"（{detail}）" if detail else "") + "，请先停用或调整套餐")
        codes.append("kit")
    if open_docs:
        detail = "、".join(x["label"] for x in docs[:3])
        if len(docs) > 3:
            detail += f" 等 {len(docs)} 张"
        reasons.append("存在未完成单据" + (f"（{detail}）" if detail else "") + "，请先处理完毕")
        codes.append("doc")
    return details, reasons, codes


# ---------- 预览与执行共用评估 ----------

def _evaluate_items(
    w: Work,
    body: BatchPreviewIn,
    *,
    prods: dict[int, dict],
    target_cat: dict | None,
    stock_totals: dict[int, Decimal],
    nonzero_map: dict[int, list[dict]],
    cost_nonzero_map: dict[int, bool],
    kits_map: dict[int, list[dict]],
    docs_map: dict[int, list[dict]],
) -> list[dict]:
    out: list[dict] = []
    for ref in body.items:
        p = prods.get(ref.id)
        if p is None:
            out.append({
                "id": ref.id,
                "code": "",
                "name": f"商品 #{ref.id}",
                "spec": "",
                "unit": "",
                "active": None,
                "version": None,
                "requested_version": ref.version,
                "status": "blocked",
                "changed": False,
                "old_value": None,
                "new_value": None,
                "old_label": "—",
                "new_label": "—",
                "reasons": ["找不到这个商品，可能不存在或不属于当前企业"],
                "codes": ["missing"],
            })
            continue

        reasons: list[str] = []
        codes: list[str] = []
        if ref.version != p["version"]:
            reasons.append(f"商品资料刚刚被改过（当前版本 v{p['version']}，预览版本 v{ref.version}），请重新预览")
            codes.append("changed")

        pid = p["id"]
        old_val = None
        new_val = None
        old_label = ""
        new_label = ""
        changed = False
        extra: dict = {"stock": stock_totals.get(pid, ZERO)} if w.can_query_stock() else {}

        if body.action == "category":
            old_val = p["category"]
            new_val = target_cat["id"] if target_cat else None
            old_label = p["category_name"] or "未分类"
            new_label = target_cat["name"] if target_cat else "未分类"
            changed = old_val != new_val

        elif body.action == "enable":
            old_val = p["active"]
            new_val = True
            old_label = "在用" if p["active"] else "已停用"
            new_label = "在用"
            changed = not p["active"]

        elif body.action == "disable":
            old_val = p["active"]
            new_val = False
            old_label = "在用" if p["active"] else "已停用"
            new_label = "已停用"
            details, b_reasons, b_codes = _disable_blockers(
                w, nonzero_map.get(pid, []), cost_nonzero_map.get(pid, False), kits_map.get(pid, []), docs_map.get(pid, []),
            )
            extra.update(details)
            if p["active"]:
                reasons.extend(b_reasons)
                codes.extend(b_codes)
                changed = True
            else:
                changed = False

        elif body.action == "price":
            field = body.price_field
            label = _price_label(field)
            old_price: Decimal = p[field]
            min_price: Decimal = p["min_price"]
            old_val = old_price
            old_label = _fmt_price(old_price)
            extra["min_price"] = min_price
            if body.price_mode == "fixed":
                calc_price = body.price_value
            else:
                if old_price <= ZERO:
                    calc_price = None
                    reasons.append(f"原{label}为 0，不能按原价比例调整")
                    codes.append("zero_base")
                else:
                    step = PRICE_STEP_2 if body.price_scale == 2 else PRICE_STEP_4
                    calc_price = (old_price * body.price_value / HUNDRED).quantize(step, ROUND_HALF_UP)

            if calc_price is not None:
                new_val = calc_price
                new_label = _fmt_price(calc_price)
                if calc_price <= ZERO or calc_price > MAX_PRICE:
                    reasons.append(f"调整后{label}（{_fmt_price(calc_price)}）须大于 0 且不能超过上限")
                    codes.append("range")
                elif min_price > ZERO and calc_price < min_price:
                    reasons.append(f"调整后{label}（{_fmt_price(calc_price)}）低于最低售价（{_fmt_price(min_price)}）")
                    codes.append("low")
                changed = calc_price != old_price
            else:
                new_val = None
                new_label = "—"
                changed = False

        status = "blocked" if reasons else ("ready" if changed else "unchanged")
        out.append({
            "id": pid,
            "code": p["code"],
            "name": p["name"],
            "spec": p["spec"],
            "unit": p["unit"],
            "active": p["active"],
            "version": p["version"],
            "requested_version": ref.version,
            "status": status,
            "changed": changed and status == "ready",
            "old_value": old_val,
            "new_value": new_val,
            "old_label": old_label,
            "new_label": new_label,
            "reasons": reasons,
            "codes": codes,
            **extra,
        })
    return out


# ---------- 接口路由 ----------

@route(router, "GET", "/items")
async def list_items(
    w: Work,
    q: str = "",
    category: int | None = None,
    uncategorized: bool = False,
    status: Literal["", "active", "inactive"] = "",
    stock: Literal["", "zero", "nonzero", "have", "minus", "low"] = "",
    eligible_disable: bool = False,
    page: Page = 1,
    size: Size = 30,
):
    """商品批量操作独立选品列表：返回版本号与逐仓停用条件，绝不返回进价或库存成本。"""
    need_batch_manage(w)
    if stock or eligible_disable:
        w.need("stock.view")
    a = Args()
    where = ["true", *words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")]
    if uncategorized:
        where.append("p.category IS NULL")
    elif category is not None:
        where.append(f"p.category = {a(category)}")
    if status == "active":
        where.append("p.active")
    elif status == "inactive":
        where.append("NOT p.active")

    total_qty = "coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product = p.id), 0)"
    all_zero_expr = "(NOT EXISTS (SELECT 1 FROM stock s WHERE s.product = p.id AND s.qty <> 0) AND coalesce(k.qty, 0) = 0 AND coalesce(k.value, 0) = 0)"
    if stock == "zero":
        where.append(all_zero_expr)
    elif stock == "nonzero":
        where.append(f"NOT {all_zero_expr}")
    elif stock == "have":
        where.append(f"{total_qty} > 0")
    elif stock == "minus":
        where.append("EXISTS (SELECT 1 FROM stock s WHERE s.product = p.id AND s.qty < 0)")
    elif stock == "low":
        where.append(f"p.low_stock > 0 AND {total_qty} < p.low_stock")

    if eligible_disable:
        where.append("p.active")
        where.append(all_zero_expr)
        where.append("NOT EXISTS (SELECT 1 FROM product_kit_item i JOIN product_kit kt ON kt.id = i.kit WHERE i.product = p.id AND kt.active)")
        where.append(
            "NOT EXISTS (SELECT 1 FROM doc_line l JOIN doc d ON d.id = l.doc WHERE l.product = p.id "
            "AND (d.status = 'draft' OR (d.status = 'done' AND d.type IN ('sale_order', 'purchase_order') AND NOT d.closed AND l.done < l.base)))"
        )

    cond = " AND ".join(where)
    count = await w.db.fetchval(f"SELECT count(*) FROM product p LEFT JOIN product_cost k ON k.product = p.id WHERE {cond}", *a.values)
    exact = f"({a(q.strip())} IN (p.code, p.barcode)) DESC, " if q.strip() else ""
    rows = await w.db.fetch(
        f"""SELECT p.id, p.code, p.name, p.spec, p.category, c.name AS category_name, p.brand, p.unit, p.barcode,
            p.trade_price, p.retail_price, p.min_price, p.low_stock, p.image, p.active, p.version,
            {total_qty} AS stock,
            (coalesce(k.qty, 0) <> 0 OR coalesce(k.value, 0) <> 0) AS cost_nonzero
        FROM product p
        LEFT JOIN category c ON c.id = p.category
        LEFT JOIN product_cost k ON k.product = p.id
        WHERE {cond}
        ORDER BY {exact}p.id DESC
        LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    pids = [r["id"] for r in rows]
    nonzero_map = await _fetch_nonzero_warehouses(w, pids)
    kits_map = await _fetch_active_kits(w, pids)
    docs_map = await _fetch_open_docs(w, pids)

    out = []
    for r in rows:
        item = dict(r)
        cost_nonzero = bool(item.pop("cost_nonzero"))
        pid = item["id"]
        nonzero = nonzero_map.get(pid, [])
        details, reasons, _ = _disable_blockers(w, nonzero, cost_nonzero, kits_map.get(pid, []), docs_map.get(pid, []))
        if w.can_query_stock():
            item["all_warehouses_zero"] = not nonzero and not cost_nonzero
        else:
            item.pop("stock", None)
        out.append(item | details | {
            "can_disable": bool(item["active"] and not reasons),
            "disable_reasons": reasons if item["active"] else [],
        })
    return {
        "rows": out,
        "page": page,
        "size": size,
        "count": count,
        "can_price": w.can("price.edit"),
        "max_batch": MAX_BATCH,
    }


@route(router, "POST", "/preview")
async def preview_batch(w: Work, body: BatchPreviewIn):
    """动作前预览旧值与新值，服务端逐项核对版本、权限、最低价、逐仓库存、在用套餐与未完成单据。"""
    need_batch_manage(w, price=body.action == "price")
    ordered_ids = _validate_request(body)

    target_cat = None
    if body.action == "category" and body.category is not None:
        r = await w.db.fetchrow("SELECT id, name FROM category WHERE id = $1", body.category)
        if r is None:
            raise Stop(404, "找不到目标分类")
        target_cat = dict(r)

    prod_rows = await w.db.fetch(
        """SELECT p.id, p.code, p.name, p.spec, p.category, c.name AS category_name, p.brand, p.unit, p.barcode,
                  p.trade_price, p.retail_price, p.min_price, p.active, p.version,
                  coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product = p.id), 0) AS stock,
                  (coalesce(k.qty, 0) <> 0 OR coalesce(k.value, 0) <> 0) AS cost_nonzero
           FROM product p
           LEFT JOIN category c ON c.id = p.category
           LEFT JOIN product_cost k ON k.product = p.id
           WHERE p.id = ANY($1)
           ORDER BY p.id""",
        ordered_ids,
    )
    prods = {r["id"]: dict(r) for r in prod_rows}
    stock_totals = {r["id"]: r["stock"] for r in prod_rows}
    cost_nonzero_map = {r["id"]: bool(r["cost_nonzero"]) for r in prod_rows}
    present_ids = sorted(prods)

    nonzero_map = await _fetch_nonzero_warehouses(w, present_ids) if body.action == "disable" else {}
    kits_map = await _fetch_active_kits(w, present_ids) if body.action == "disable" else {}
    docs_map = await _fetch_open_docs(w, present_ids) if body.action == "disable" else {}

    evaluated = _evaluate_items(
        w, body,
        prods=prods,
        target_cat=target_cat,
        stock_totals=stock_totals,
        nonzero_map=nonzero_map,
        cost_nonzero_map=cost_nonzero_map,
        kits_map=kits_map,
        docs_map=docs_map,
    )
    summary = {
        "total": len(evaluated),
        "ready": sum(1 for x in evaluated if x["status"] == "ready"),
        "unchanged": sum(1 for x in evaluated if x["status"] == "unchanged"),
        "blocked": sum(1 for x in evaluated if x["status"] == "blocked"),
    }
    return {
        "action": body.action,
        "action_label": _action_label(body),
        "can_apply": summary["blocked"] == 0 and summary["ready"] > 0,
        "summary": summary,
        "target": {
            "category": target_cat,
            "price_field": body.price_field if body.action == "price" else None,
            "price_mode": body.price_mode if body.action == "price" else None,
            "price_value": body.price_value if body.action == "price" else None,
            "price_scale": body.price_scale if body.action == "price" and body.price_mode == "percent" else None,
        },
        "items": evaluated,
    }


def _primary_error(blocked: list[dict]) -> tuple[int, str]:
    all_codes = [c for x in blocked for c in x["codes"]]
    for code, status in (
        ("missing", 404),
        ("changed", 409),
        ("low", 409),
        ("stock", 409),
        ("kit", 409),
        ("doc", 409),
        ("zero_base", 422),
        ("range", 422),
    ):
        if code in all_codes:
            return status, code
    return 409, "conflict"


async def _snapshot_items(w: Work, body: BatchApplyIn, ordered_ids: list[int]) -> list[dict]:
    rows = await w.db.fetch(
        """SELECT p.id, p.code, p.name, p.category, c.name AS category_name, p.active, p.trade_price, p.retail_price, p.version
           FROM product p LEFT JOIN category c ON c.id = p.category
           WHERE p.id = ANY($1) ORDER BY p.id""",
        ordered_ids,
    )
    by_id = {r["id"]: r for r in rows}
    out = []
    for ref in body.items:
        r = by_id.get(ref.id)
        if r is None:
            continue
        if body.action == "category":
            now_label = r["category_name"] or "未分类"
        elif body.action in ("enable", "disable"):
            now_label = "在用" if r["active"] else "已停用"
        else:
            now_label = _fmt_price(r[body.price_field])
        out.append({"id": r["id"], "code": r["code"], "name": r["name"], "version": r["version"], "new_label": now_label})
    return out


@route(router, "POST", "/apply")
async def apply_batch(w: Work, body: BatchApplyIn):
    """整批原子执行商品批量操作：按统一锁序加锁、服务端复核全部规则、幂等防重复调整并写审计日志。"""
    need_batch_manage(w, price=body.action == "price")
    ordered_ids = _validate_request(body)
    key = _clean_key(body.key)
    request = _request_text(body)

    # 1. 同一操作编号串行化，防止并发重试重复调整（先于任何表行锁，避免死锁）
    await w.db.execute("SELECT pg_advisory_xact_lock(hashtext($1), hashtext($2))", f"product_batch:{w.company}", key)
    seen = await w.db.fetchrow(
        "SELECT maker, request, updated, skipped FROM product_batch_receipt WHERE key = $1", key,
    )
    if seen:
        if seen["maker"] != w.account or seen["request"] != request:
            raise Stop(409, "这批操作编号已经用过，但内容不同，请重新预览后再提交", code="repeated")
        updated, skipped = seen["updated"], seen["skipped"]
        return {
            "ok": True,
            "repeated": True,
            "action": body.action,
            "action_label": _action_label(body),
            "updated": updated,
            "skipped": skipped,
            "count": updated + skipped,
            "items": await _snapshot_items(w, body, ordered_ids),
        }

    # 2. 按统一行锁顺序加锁：product_cost (ORDER BY product) → stock (ORDER BY warehouse, product) → product (ORDER BY id) → category / product_kit
    pools = await engine.lock_pools(w, set(ordered_ids))
    nonzero_map = await _fetch_nonzero_warehouses(w, ordered_ids, lock=True) if body.action == "disable" else {}

    prod_rows = await w.db.fetch(
        """SELECT p.id, p.code, p.name, p.spec, p.category, c.name AS category_name, p.brand, p.unit, p.barcode,
                  p.trade_price, p.retail_price, p.min_price, p.active, p.version
           FROM product p
           LEFT JOIN category c ON c.id = p.category
           WHERE p.id = ANY($1)
           ORDER BY p.id
           FOR NO KEY UPDATE OF p""",
        ordered_ids,
    )
    prods = {r["id"]: dict(r) for r in prod_rows}
    present_ids = sorted(prods)

    target_cat = None
    if body.action == "category" and body.category is not None:
        r = await w.db.fetchrow("SELECT id, name FROM category WHERE id = $1 FOR SHARE", body.category)
        if r is None:
            raise Stop(404, "找不到目标分类")
        target_cat = dict(r)

    kits_map = await _fetch_active_kits(w, present_ids, lock=True) if body.action == "disable" else {}
    docs_map = await _fetch_open_docs(w, present_ids) if body.action == "disable" else {}
    stock_totals = {pid: (pools[pid].qty if pid in pools else ZERO) for pid in present_ids}
    cost_nonzero_map = {pid: (pid in pools and (pools[pid].qty != ZERO or pools[pid].value != ZERO)) for pid in present_ids}

    # 3. 服务端逐项复核：任一项不安全或冲突则整批拒绝并回滚
    evaluated = _evaluate_items(
        w, body,
        prods=prods,
        target_cat=target_cat,
        stock_totals=stock_totals,
        nonzero_map=nonzero_map,
        cost_nonzero_map=cost_nonzero_map,
        kits_map=kits_map,
        docs_map=docs_map,
    )
    blocked = [x for x in evaluated if x["status"] == "blocked"]
    if blocked:
        status, code = _primary_error(blocked)
        tips = [f"{x['name']}：{x['reasons'][0]}" for x in blocked[:3]]
        more = f" 等 {len(blocked)} 项不可执行" if len(blocked) > 3 else ""
        raise Stop(
            status,
            f"整批未执行，{'；'.join(tips)}{more}",
            code=code,
            blocked=[{"id": x["id"], "name": x["name"], "codes": x["codes"], "reasons": x["reasons"]} for x in blocked],
        )

    ready = [x for x in evaluated if x["status"] == "ready"]
    unchanged = [x for x in evaluated if x["status"] == "unchanged"]
    if not ready:
        raise Stop(422, "所选商品均无需变更，没有执行更新", code="noop")

    # 4. 按升序批量写入（仅改允许字段，绝不碰 buy_price、product_cost、stock、product_unit 或历史单据）
    ready_sorted = sorted(ready, key=lambda x: x["id"])
    ready_ids = [x["id"] for x in ready_sorted]

    if body.action == "category":
        cat_id = target_cat["id"] if target_cat else None
        await w.db.execute(
            "UPDATE product SET category = $2, version = version + 1 WHERE id = ANY($1)",
            ready_ids,
            cat_id,
        )
        log_action = "批量移动分类"
        log_target = f"{target_cat['name'] if target_cat else '未分类'}（{len(ready_sorted)} 项）"
    elif body.action == "enable":
        await w.db.execute("UPDATE product SET active = true, version = version + 1 WHERE id = ANY($1)", ready_ids)
        log_action = "批量启用商品"
        log_target = f"共 {len(ready_sorted)} 个商品"
    elif body.action == "disable":
        await w.db.execute("UPDATE product SET active = false, version = version + 1 WHERE id = ANY($1)", ready_ids)
        log_action = "批量停用商品"
        log_target = f"共 {len(ready_sorted)} 个商品"
    else:
        col = "trade_price" if body.price_field == "trade_price" else "retail_price"
        await w.db.execute(
            f"UPDATE product p SET {col} = k.v, version = p.version + 1 FROM unnest($1::bigint[], $2::numeric[]) k(id, v) WHERE p.id = k.id",
            ready_ids,
            [x["new_value"] for x in ready_sorted],
        )
        log_action = f"批量调整{_price_label(body.price_field)}"
        log_target = f"共 {len(ready_sorted)} 个商品"

    detail_parts = [f"{x['name']} {x['old_label']}→{x['new_label']}" for x in ready_sorted[:8]]
    if len(ready_sorted) > 8:
        detail_parts.append(f"等 {len(ready_sorted)} 项")
    await w.log(log_action, log_target, "；".join(detail_parts), secret=False)

    # 5. 同事务写入幂等记录，提交后重复请求直接识别并不再调整
    await w.db.execute(
        """INSERT INTO product_batch_receipt(company, key, maker, request, updated, skipped)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        w.company, key, w.account, request, len(ready_sorted), len(unchanged),
    )

    out_items = [
        {
            "id": x["id"],
            "code": x["code"],
            "name": x["name"],
            "changed": x["changed"],
            "version": x["version"] + (1 if x["changed"] else 0),
            "old_label": x["old_label"],
            "new_label": x["new_label"],
        }
        for x in evaluated
    ]
    return {
        "ok": True,
        "repeated": False,
        "action": body.action,
        "action_label": _action_label(body),
        "updated": len(ready_sorted),
        "skipped": len(unchanged),
        "count": len(evaluated),
        "items": out_items,
    }
