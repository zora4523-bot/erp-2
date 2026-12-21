"""收发存汇总（含金额）与按业务来源汇总报表。只读流水，不修改账务。"""
import datetime as dt
from typing import Literal

from fastapi import APIRouter

from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .rules import DOCS, Stop

router = APIRouter(prefix="/api")

# stock_move 带符号；反审核 undo 冲回原方向，同一调拨一出一入两行。
IS_IN = "(m.kind IN ('purchase', 'sale_return', 'stock_in') OR (m.kind IN ('transfer', 'assemble', 'disassemble') AND (m.qty > 0) <> m.undo))"
IS_OUT = "(m.kind IN ('sale', 'purchase_return', 'stock_out') OR (m.kind IN ('transfer', 'assemble', 'disassemble') AND (m.qty > 0) = m.undo))"
IS_ADJ = "(m.kind IN ('count', 'fix'))"

FLOW_FROM = """FROM stock_move m JOIN product p ON p.id=m.product
    LEFT JOIN doc d ON d.id=m.doc LEFT JOIN retail_ticket rt ON rt.doc=m.doc"""
FLOW_SOURCE = """CASE WHEN rt.kind='sale' THEN 'retail' WHEN rt.kind='sale_return' THEN 'retail_return'
    WHEN rt.kind='exchange' THEN 'exchange' WHEN m.kind='stock_in' AND d.reason='opening' THEN 'opening' ELSE m.kind END"""
KIND_ORDER = ("opening", "purchase", "sale_return", "retail_return", "stock_in", "sale", "retail", "exchange",
              "purchase_return", "stock_out", "transfer", "assemble", "disassemble", "count", "fix")
KIND_LABELS = {k: DOCS[k].name for k in KIND_ORDER if k in DOCS} | {
    "fix": "成本尾差", "opening": "期初入库", "retail": "零售收银", "retail_return": "零售退货", "exchange": "积分兑换",
}

AMOUNT_COLS = ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")
KIND_AMOUNT_COLS = ("in_amount", "out_amount", "adjust_amount", "net_amount")


def _strip(row: dict, cols: tuple[str, ...]) -> dict:
    for col in cols:
        row.pop(col, None)
    return row


@route(router, "GET", "/reports/inventory", "report.view")
async def inventory(
    w: Work,
    since: dt.date,
    until: dt.date,
    q: str = "",
    warehouse: int | None = None,
    product: int | None = None,
    group: Literal["product", "kind"] = "product",
    page: Page = 1,
    size: Size = 50,
):
    """按可见仓库和商品统计期初、本期入库、出库、调整、期末数量与金额，或按来源展开真实业务类型。"""
    w.need("stock.view")
    if w.own:
        raise Stop(403, "这张表看的是所有人的单，你只能看自己经手的")
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")

    whs = getattr(w, "stock_warehouses", w.warehouses)
    # 企业级成本尾差 fix 无仓库归属：仅在全仓且具备成本权限时计入，限仓或单仓筛选均不含全局尾差。
    include_fix = w.cost and whs is None and warehouse is None

    a = Args(since, until)
    where = ["m.date <= $2"]
    if include_fix:
        where.append("(m.warehouse IS NOT NULL OR m.kind = 'fix')")
    else:
        where.append("m.warehouse IS NOT NULL")
        if whs is not None:
            where.append(f"m.warehouse = ANY({a(whs)}::bigint[])")
        if warehouse is not None:
            where.append(f"m.warehouse = {a(warehouse)}")
    if product is not None:
        where.append(f"p.id = {a(product)}")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    cond = " AND ".join(where)

    sums = await w.db.fetchrow(
        f"""SELECT coalesce(sum(m.qty) FILTER (WHERE m.date < $1), 0) AS open_qty,
            coalesce(sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_IN}), 0) AS in_qty,
            coalesce(-sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_OUT}), 0) AS out_qty,
            coalesce(sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_ADJ}), 0) AS adjust_qty,
            coalesce(sum(m.qty), 0) AS close_qty,
            coalesce(sum(m.cost) FILTER (WHERE m.date < $1), 0) AS open_amount,
            coalesce(sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_IN}), 0) AS in_amount,
            coalesce(-sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_OUT}), 0) AS out_amount,
            coalesce(sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_ADJ}), 0) AS adjust_amount,
            coalesce(sum(m.cost), 0) AS close_amount
        FROM stock_move m JOIN product p ON p.id = m.product
        WHERE {cond}""",
        *a.values,
    )

    if group == "product":
        inner = f"""SELECT p.id, p.code, p.name, p.spec, p.unit,
                coalesce(sum(m.qty) FILTER (WHERE m.date < $1), 0) AS open_qty,
                coalesce(sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_IN}), 0) AS in_qty,
                coalesce(-sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_OUT}), 0) AS out_qty,
                coalesce(sum(m.qty) FILTER (WHERE m.date >= $1 AND {IS_ADJ}), 0) AS adjust_qty,
                coalesce(sum(m.qty), 0) AS close_qty,
                coalesce(sum(m.cost) FILTER (WHERE m.date < $1), 0) AS open_amount,
                coalesce(sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_IN}), 0) AS in_amount,
                coalesce(-sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_OUT}), 0) AS out_amount,
                coalesce(sum(m.cost) FILTER (WHERE m.date >= $1 AND {IS_ADJ}), 0) AS adjust_amount,
                coalesce(sum(m.cost), 0) AS close_amount
            FROM stock_move m JOIN product p ON p.id = m.product
            WHERE {cond}
            GROUP BY p.id, p.code, p.name, p.spec, p.unit"""
        nonzero = "open_qty <> 0 OR in_qty <> 0 OR out_qty <> 0 OR adjust_qty <> 0 OR close_qty <> 0"
        if w.cost:
            nonzero += " OR open_amount <> 0 OR in_amount <> 0 OR out_amount <> 0 OR adjust_amount <> 0 OR close_amount <> 0"
        count = await w.db.fetchval(f"SELECT count(*) FROM ({inner}) t WHERE {nonzero}", *a.values)
        rows = await w.db.fetch(
            f"SELECT * FROM ({inner}) t WHERE {nonzero} ORDER BY (abs(in_qty) + abs(out_qty) + abs(adjust_qty)) DESC, abs(close_qty) DESC, id LIMIT {a(size)} OFFSET {a((page - 1) * size)}",
            *a.values,
        )
        out = [dict(r) if w.cost else _strip(dict(r), AMOUNT_COLS) for r in rows]
    else:
        inner = f"""SELECT {FLOW_SOURCE} AS kind,
                count(DISTINCT m.doc) FILTER (WHERE NOT m.undo AND d.status = 'done' AND d.date = m.date) AS docs,
                coalesce(sum(m.qty) FILTER (WHERE {IS_IN}), 0) AS in_qty,
                coalesce(-sum(m.qty) FILTER (WHERE {IS_OUT}), 0) AS out_qty,
                coalesce(sum(m.qty) FILTER (WHERE {IS_ADJ}), 0) AS adjust_qty,
                coalesce(sum(m.qty), 0) AS net_qty,
                coalesce(sum(m.cost) FILTER (WHERE {IS_IN}), 0) AS in_amount,
                coalesce(-sum(m.cost) FILTER (WHERE {IS_OUT}), 0) AS out_amount,
                coalesce(sum(m.cost) FILTER (WHERE {IS_ADJ}), 0) AS adjust_amount,
                coalesce(sum(m.cost), 0) AS net_amount
            {FLOW_FROM}
            WHERE m.date >= $1 AND {cond}
            GROUP BY 1"""
        nonzero = "in_qty <> 0 OR out_qty <> 0 OR adjust_qty <> 0"
        if w.cost:
            nonzero += " OR in_amount <> 0 OR out_amount <> 0 OR adjust_amount <> 0"
        count = await w.db.fetchval(f"SELECT count(*) FROM ({inner}) t WHERE {nonzero}", *a.values)
        rows = await w.db.fetch(
            f"SELECT * FROM ({inner}) t WHERE {nonzero} ORDER BY array_position({a(list(KIND_ORDER))}::text[], kind) NULLS LAST, kind LIMIT {a(size)} OFFSET {a((page - 1) * size)}",
            *a.values,
        )
        out = []
        for r in rows:
            x = dict(r) | {"name": KIND_LABELS.get(r["kind"], r["kind"])}
            out.append(x if w.cost else _strip(x, KIND_AMOUNT_COLS))

    total = dict(sums)
    if w.cost:
        total["includes_fix"] = include_fix
    else:
        _strip(total, AMOUNT_COLS)
    return {"group": group, "rows": out, "page": page, "size": size, "count": count, **total}
