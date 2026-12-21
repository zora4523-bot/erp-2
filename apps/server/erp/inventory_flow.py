"""收发存汇总（含金额）、按业务来源汇总、按商品分来源汇总及 Excel 导出。只读流水，不修改账务。"""
import datetime as dt
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Response

from .auth import route
from .catalog import Page, Size
from .db import Args, Work
from .docs import DOC_HANDLERS
from .report_scope import DOC_MAKER, SALES_STAFF
from .rules import DOCS, ZERO, Stop

router = APIRouter(prefix="/api")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 500

# stock_move 带符号；反审核 undo 冲回原方向，同一调拨一出一入两行。
IS_IN = "(m.kind IN ('purchase', 'sale_return', 'stock_in') OR (m.kind IN ('transfer', 'assemble', 'disassemble') AND (m.qty > 0) <> m.undo))"
IS_OUT = "(m.kind IN ('sale', 'purchase_return', 'stock_out') OR (m.kind IN ('transfer', 'assemble', 'disassemble') AND (m.qty > 0) = m.undo))"
IS_ADJ = "(m.kind IN ('count', 'fix'))"

FLOW_FROM = """FROM stock_move m JOIN product p ON p.id=m.product
    LEFT JOIN doc d ON d.id=m.doc LEFT JOIN retail_ticket rt ON rt.doc=m.doc"""
FLOW_SOURCE = """CASE WHEN m.kind='fix' THEN 'fix' WHEN rt.kind='sale' THEN 'retail' WHEN rt.kind='sale_return' THEN 'retail_return'
    WHEN rt.kind='exchange' THEN 'exchange' WHEN m.kind='stock_in' AND d.reason='opening' THEN 'opening' ELSE m.kind END"""
KIND_ORDER = ("opening", "purchase", "sale_return", "retail_return", "stock_in", "sale", "retail", "exchange",
              "purchase_return", "stock_out", "transfer", "assemble", "disassemble", "count", "fix")
KIND_LABELS = (
    {"assemble": "组装单", "disassemble": "拆卸单"}
    | {k: DOCS[k].name for k in KIND_ORDER if k in DOCS}
    | {"fix": "成本尾差", "opening": "期初入库", "retail": "零售收银", "retail_return": "零售退货", "exchange": "积分兑换"}
)

KIND_IN = {"opening", "purchase", "sale_return", "retail_return", "stock_in"}
KIND_OUT = {"sale", "retail", "exchange", "purchase_return", "stock_out"}
KIND_BIDIR = {"transfer", "assemble", "disassemble"}
KIND_ADJ = {"count", "fix"}

AMOUNT_COLS = ("open_amount", "in_amount", "out_amount", "adjust_amount", "close_amount")
KIND_AMOUNT_COLS = ("in_amount", "out_amount", "adjust_amount", "net_amount")


def _strip(row: dict, cols: tuple[str, ...]) -> dict:
    for col in cols:
        row.pop(col, None)
    return row


def _num(x: Decimal) -> Decimal:
    return ZERO if x == 0 else x


def inventory_like(token: str) -> str:
    return "%" + token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def inventory_words(a: Args, text: str, *cols: str) -> list[str]:
    """收发汇总与流水联查时用相同的字面词匹配规则。"""
    out = []
    for token in text.split()[:5]:
        p = a(inventory_like(token))
        out.append("(" + " OR ".join(f"{c} ILIKE {p} ESCAPE '\\'" for c in cols) + ")")
    return out


def _doc_vis(w: Work, a: Args, *, move_alias: str = "m2", doc_alias: str = "d2") -> str:
    """复用 reports.moves 的原单可见口径，防止按制单人或单据备注反推无权查看的单据。"""
    doc_kinds = [k for k, v in DOCS.items() if w.can(v.module + ".view")]
    vis_parts = [f"{doc_alias}.no IS NOT NULL", f"{move_alias}.kind = ANY({a(doc_kinds)}::text[])"]
    if w.own:
        handlers = DOC_HANDLERS.replace("d.", f"{doc_alias}.")
        vis_parts.append(f"coalesce({a(w.account)} IN ({handlers}), false)")
    return "(" + " AND ".join(vis_parts) + ")"


def matching_products(
    w: Work,
    a: Args,
    *,
    whs: list[int] | None,
    warehouse: int | None,
    since: dt.date | None,
    until: dt.date | None,
    maker: int | None,
    note_tokens: list[str],
) -> str:
    """按同仓可见、本期内同一张有效可见单据的制单人与备注组合筛选命中商品。"""
    if whs is not None and (not whs or (warehouse is not None and warehouse not in whs)):
        return "false"
    doc_where = [
        "m2.warehouse IS NOT NULL",
        "d2.status = 'done'",
        "d2.date = m2.date",
        _doc_vis(w, a, move_alias="m2", doc_alias="d2"),
    ]
    if since is not None:
        doc_where.append(f"m2.date >= {a(since)}")
    if until is not None:
        doc_where.append(f"m2.date <= {a(until)}")
    if whs is not None:
        doc_where.append(f"m2.warehouse = ANY({a(whs)}::bigint[])")
    if w.warehouses is not None and w.warehouses != whs:
        doc_where.append(f"m2.warehouse = ANY({a(w.warehouses)}::bigint[])")
    if warehouse is not None:
        doc_where.append(f"m2.warehouse = {a(warehouse)}")
    if maker is not None:
        doc_maker = DOC_MAKER.replace("d.", "d2.")
        doc_where.append(f"{doc_maker} = {a(maker)}")
    for tok in note_tokens:
        doc_where.append(f"d2.note ILIKE {a(inventory_like(tok))} ESCAPE '\\'")
    # 先按商品和单据汇出有效发生，避免在外层的每条历史流水上重算一遍整段期间。
    return (
        "p.id IN ("
        "SELECT m2.product FROM stock_move m2 JOIN doc d2 ON d2.id = m2.doc "
        f"WHERE {' AND '.join(doc_where)} "
        "GROUP BY m2.product, m2.doc "
        "HAVING sum(CASE WHEN m2.undo THEN -1 ELSE 1 END) > 0"
        ")"
    )


def require_inventory(w: Work):
    w.need("report.view", "stock.view")
    if w.own:
        raise Stop(403, "这张表看的是所有人的单，你只能看自己经手的")


def _gate(w: Work, since: dt.date, until: dt.date):
    require_inventory(w)
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")


async def _warehouse_scope(w: Work, warehouse: int | None):
    whs = getattr(w, "stock_warehouses", w.warehouses)
    # 企业级成本尾差 fix 无仓库归属：仅在全仓且具备成本权限时计入，限仓或单仓筛选均不含全局尾差。
    include_fix = w.cost and whs is None and warehouse is None
    empty_scope = False
    if whs is not None and (not whs or (warehouse is not None and warehouse not in whs)):
        empty_scope = True
    elif warehouse is not None and not await w.db.fetchval("SELECT 1 FROM warehouse WHERE id = $1", warehouse):
        empty_scope = True
    return whs, include_fix, empty_scope


def _source_dirs(s: dict) -> list[str]:
    kind = s["kind"]
    dirs: list[str] = []
    if kind in KIND_IN or kind in KIND_BIDIR or s.get("has_in"):
        dirs.append("in")
    if kind in KIND_OUT or kind in KIND_BIDIR or s.get("has_out"):
        dirs.append("out")
    if kind in KIND_ADJ or s.get("has_adjust"):
        dirs.append("adjust")
    return dirs or ["adjust"]


@route(router, "GET", "/reports/inventory", "report.view")
async def inventory(
    w: Work,
    since: dt.date,
    until: dt.date,
    q: str = "",
    warehouse: int | None = None,
    product: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    note: str = "",
    group: Literal["product", "kind", "matrix"] = "product",
    show_all: bool = False,
    page: Page = 1,
    size: Size = 50,
):
    """按可见仓库和商品统计期初、本期入库、出库、调整、期末数量与金额，支持按商品、按来源、按商品分来源三种视图。"""
    _gate(w, since, until)
    whs, include_fix, empty_scope = await _warehouse_scope(w, warehouse)

    brand_clean = brand.strip()
    note_tokens = note.split()[:5]
    a = Args(since, until)
    prod_where = []
    if product is not None:
        prod_where.append(f"p.id = {a(product)}")
    if category is not None:
        prod_where.append(f"p.category = {a(category)}")
    if brand_clean:
        prod_where.append(f"p.brand = {a(brand_clean)}")
    prod_where += inventory_words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    if maker is not None or note_tokens:
        prod_where.append(
            matching_products(
                w,
                a,
                whs=whs,
                warehouse=warehouse,
                since=since,
                until=until,
                maker=maker,
                note_tokens=note_tokens,
            )
        )
    prod_cond = " AND ".join(prod_where) if prod_where else "true"

    move_where = ["m.date <= $2"]
    if empty_scope:
        move_where.append("false")
    elif include_fix:
        move_where.append("(m.warehouse IS NOT NULL OR m.kind = 'fix')")
    else:
        move_where.append("m.warehouse IS NOT NULL")
        if whs is not None:
            move_where.append(f"m.warehouse = ANY({a(whs)}::bigint[])")
        if warehouse is not None:
            move_where.append(f"m.warehouse = {a(warehouse)}")
    move_cond = " AND ".join(move_where)
    base_vals = list(a.values)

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
        WHERE {move_cond} AND {prod_cond}""",
        *base_vals,
    )

    brands = sorted(r["brand"] for r in await w.db.fetch("SELECT DISTINCT brand FROM product WHERE brand <> ''"))
    extra: dict = {"brands": brands}

    if group in ("product", "matrix"):
        join_kind = "LEFT JOIN" if show_all else "JOIN"
        inner = f"""SELECT p.id, p.code, p.barcode, p.name, p.spec, p.unit, p.brand, p.image,
                coalesce(c.name, '') AS category_name, p.active,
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
            FROM product p
            LEFT JOIN category c ON c.id = p.category
            {join_kind} stock_move m ON m.product = p.id AND {move_cond}
            WHERE {prod_cond}
            GROUP BY p.id, p.code, p.barcode, p.name, p.spec, p.unit, p.brand, p.image, c.name, p.active"""
        nonzero = "open_qty <> 0 OR in_qty <> 0 OR out_qty <> 0 OR adjust_qty <> 0 OR close_qty <> 0"
        if w.cost:
            nonzero += " OR open_amount <> 0 OR in_amount <> 0 OR out_amount <> 0 OR adjust_amount <> 0 OR close_amount <> 0"
        row_filter = "false" if empty_scope else (f"({nonzero}) OR active" if show_all else nonzero)

        count = await w.db.fetchval(f"SELECT count(*) FROM ({inner}) t WHERE {row_filter}", *base_vals)
        pa = Args(*base_vals)
        rows = await w.db.fetch(
            f"""SELECT * FROM ({inner}) t WHERE {row_filter}
                ORDER BY (abs(in_qty) + abs(out_qty) + abs(adjust_qty)) DESC, abs(close_qty) DESC, id
                LIMIT {pa(size)} OFFSET {pa((page - 1) * size)}""",
            *pa.values,
        )
        out = []
        for r in rows:
            x = dict(r)
            x.pop("active", None)
            out.append(x if w.cost else _strip(x, AMOUNT_COLS))

        if group == "matrix":
            kind_nonzero = "in_qty <> 0 OR out_qty <> 0 OR adjust_qty <> 0"
            if w.cost:
                kind_nonzero += " OR in_amount <> 0 OR out_amount <> 0 OR adjust_amount <> 0"

            per_prod: dict[int, list[dict]] = {}
            pids = [x["id"] for x in out]
            if pids and not empty_scope:
                sa = Args(*base_vals)
                src_inner = f"""SELECT m.product, {FLOW_SOURCE} AS kind,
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
                    WHERE m.date >= $1 AND {move_cond} AND {prod_cond} AND m.product = ANY({sa(pids)}::bigint[])
                    GROUP BY m.product, 2"""
                src_rows = await w.db.fetch(
                    f"""SELECT * FROM ({src_inner}) t WHERE {kind_nonzero}
                        ORDER BY product, array_position({sa(list(KIND_ORDER))}::text[], kind) NULLS LAST, kind""",
                    *sa.values,
                )
                for r in src_rows:
                    item = dict(r) | {"name": KIND_LABELS.get(r["kind"], r["kind"])}
                    pid = item.pop("product")
                    per_prod.setdefault(pid, []).append(item if w.cost else _strip(item, KIND_AMOUNT_COLS))
            for x in out:
                x["sources"] = per_prod.get(x["id"], [])

            if empty_scope:
                global_sources = []
            else:
                ga = Args(*base_vals)
                per_pk = f"""SELECT m.product, {FLOW_SOURCE} AS kind,
                        coalesce(sum(m.qty) FILTER (WHERE {IS_IN}), 0) AS in_qty,
                        coalesce(-sum(m.qty) FILTER (WHERE {IS_OUT}), 0) AS out_qty,
                        coalesce(sum(m.qty) FILTER (WHERE {IS_ADJ}), 0) AS adjust_qty,
                        coalesce(sum(m.qty), 0) AS net_qty,
                        coalesce(sum(m.cost) FILTER (WHERE {IS_IN}), 0) AS in_amount,
                        coalesce(-sum(m.cost) FILTER (WHERE {IS_OUT}), 0) AS out_amount,
                        coalesce(sum(m.cost) FILTER (WHERE {IS_ADJ}), 0) AS adjust_amount,
                        coalesce(sum(m.cost), 0) AS net_amount
                    {FLOW_FROM}
                    WHERE m.date >= $1 AND {move_cond} AND {prod_cond}
                    GROUP BY m.product, 2"""
                has_in = "bool_or(in_qty <> 0 OR in_amount <> 0)" if w.cost else "bool_or(in_qty <> 0)"
                has_out = "bool_or(out_qty <> 0 OR out_amount <> 0)" if w.cost else "bool_or(out_qty <> 0)"
                has_adj = "bool_or(adjust_qty <> 0 OR adjust_amount <> 0)" if w.cost else "bool_or(adjust_qty <> 0)"
                g_rows = await w.db.fetch(
                    f"""SELECT kind,
                            coalesce(sum(in_qty), 0) AS in_qty,
                            coalesce(sum(out_qty), 0) AS out_qty,
                            coalesce(sum(adjust_qty), 0) AS adjust_qty,
                            coalesce(sum(net_qty), 0) AS net_qty,
                            coalesce(sum(in_amount), 0) AS in_amount,
                            coalesce(sum(out_amount), 0) AS out_amount,
                            coalesce(sum(adjust_amount), 0) AS adjust_amount,
                            coalesce(sum(net_amount), 0) AS net_amount,
                            {has_in} AS has_in,
                            {has_out} AS has_out,
                            {has_adj} AS has_adjust
                        FROM ({per_pk}) pk
                        WHERE {kind_nonzero}
                        GROUP BY kind
                        ORDER BY array_position({ga(list(KIND_ORDER))}::text[], kind) NULLS LAST, kind""",
                    *ga.values,
                )
                global_sources = []
                for r in g_rows:
                    item = dict(r) | {"name": KIND_LABELS.get(r["kind"], r["kind"])}
                    global_sources.append(item if w.cost else _strip(item, KIND_AMOUNT_COLS))
            extra["sources"] = global_sources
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
            WHERE m.date >= $1 AND {move_cond} AND {prod_cond}
            GROUP BY 1"""
        nonzero = "in_qty <> 0 OR out_qty <> 0 OR adjust_qty <> 0"
        if w.cost:
            nonzero += " OR in_amount <> 0 OR out_amount <> 0 OR adjust_amount <> 0"
        count = await w.db.fetchval(f"SELECT count(*) FROM ({inner}) t WHERE {nonzero}", *base_vals)
        ka = Args(*base_vals)
        rows = await w.db.fetch(
            f"""SELECT * FROM ({inner}) t WHERE {nonzero}
                ORDER BY array_position({ka(list(KIND_ORDER))}::text[], kind) NULLS LAST, kind
                LIMIT {ka(size)} OFFSET {ka((page - 1) * size)}""",
            *ka.values,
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
    return {"group": group, "rows": out, "page": page, "size": size, "count": count, **extra, **total}


@route(
    router,
    "GET",
    "/export/inventory",
    "report.view",
    response_class=Response,
    responses={200: {"description": "商品收发分析 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_inventory(
    w: Work,
    since: dt.date,
    until: dt.date,
    q: str = "",
    warehouse: int | None = None,
    product: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    note: str = "",
    group: Literal["product", "kind", "matrix"] = "product",
    show_all: bool = False,
):
    """导出商品收发分析（按商品、按来源、按商品分来源）Excel 工作簿，沿用当前权限、限仓与筛选口径。"""
    _gate(w, since, until)
    from . import sheets

    meta: dict = {}

    async def read_page(page: int):
        res = await inventory(
            w,
            since=since,
            until=until,
            q=q,
            warehouse=warehouse,
            product=product,
            category=category,
            brand=brand,
            maker=maker,
            note=note,
            group=group,
            show_all=show_all,
            page=page,
            size=EXPORT_PAGE_SIZE,
        )
        if page == 1:
            meta.update(res)
        return res

    rows = await sheets.everything(read_page, EXPORT_LIMIT)

    whs, _, empty_scope = await _warehouse_scope(w, warehouse)
    note_tokens = note.split()[:5]
    note_clean = " ".join(note_tokens)
    has_doc_filter = maker is not None or bool(note_tokens)
    title_map = {"product": "商品收发汇总", "kind": "商品收发来源汇总", "matrix": "商品分来源收发汇总"}
    sheet_title = title_map[group]
    company_title = w.settings.get("print_title") or w.me["tenant_name"]

    parts = [sheet_title, company_title, f"{since} 至 {until}"]
    if warehouse is not None and not empty_scope:
        wh_name = await w.db.fetchval("SELECT name FROM warehouse WHERE id = $1", warehouse)
        if wh_name:
            parts.append(f"仓库：{wh_name}")
    elif whs is not None:
        parts.append("仓库：授权范围")
    else:
        parts.append("仓库：全部")
    if category is not None:
        cat_name = await w.db.fetchval("SELECT name FROM category WHERE id = $1", category)
        if cat_name:
            parts.append(f"分类：{cat_name}")
    if brand.strip():
        parts.append(f"品牌：{brand.strip()}")
    if product is not None:
        prod_name = await w.db.fetchval("SELECT name FROM product WHERE id = $1", product)
        if prod_name:
            parts.append(f"商品：{prod_name}")
    if q.strip():
        parts.append(f"关键词：{q.strip()}")
    if maker is not None:
        maker_name = await w.db.fetchval(f"SELECT s.name FROM {SALES_STAFF} s WHERE s.account = $1", maker) if rows else None
        parts.append(f"制单人：{maker_name}" if maker_name else "制单人：已筛选")
    if note_clean:
        parts.append(f"单据备注：{note_clean}")
    if has_doc_filter:
        parts.append("按本期可见单据筛选商品，展示所选仓库的完整结存")
    if show_all and group != "kind":
        parts.append("全量显示（仅限命中商品）" if has_doc_filter else "全量显示（含零库存无发生在用商品）")
    if w.cost:
        parts.append("全部仓库金额含企业成本尾差" if meta.get("includes_fix") else "按仓口径：不含企业级成本尾差")
    book_note = "　".join(parts)

    cost = w.cost
    if group == "product":
        head = ["商品编号", "商品名称", "规格", "分类", "品牌", "单位", "条码"] + (
            ["期初数量", "期初金额", "入库数量", "入库金额", "出库数量", "出库金额", "调整数量", "调整金额", "期末数量", "期末金额"]
            if cost
            else ["期初数量", "入库数量", "出库数量", "调整数量", "期末数量"]
        )
        data = [
            [
                r["code"], r["name"], r["spec"], r["category_name"], r["brand"], r["unit"], r["barcode"],
                *(
                    [
                        _num(r["open_qty"]), _num(r["open_amount"]),
                        _num(r["in_qty"]), _num(r["in_amount"]),
                        _num(r["out_qty"]), _num(r["out_amount"]),
                        _num(r["adjust_qty"]), _num(r["adjust_amount"]),
                        _num(r["close_qty"]), _num(r["close_amount"]),
                    ]
                    if cost
                    else [_num(r["open_qty"]), _num(r["in_qty"]), _num(r["out_qty"]), _num(r["adjust_qty"]), _num(r["close_qty"])]
                ),
            ]
            for r in rows
        ]
        if rows:
            data.append([
                "全期合计", "", "", "", "", "", "",
                *(
                    [
                        _num(meta["open_qty"]), _num(meta["open_amount"]),
                        _num(meta["in_qty"]), _num(meta["in_amount"]),
                        _num(meta["out_qty"]), _num(meta["out_amount"]),
                        _num(meta["adjust_qty"]), _num(meta["adjust_amount"]),
                        _num(meta["close_qty"]), _num(meta["close_amount"]),
                    ]
                    if cost
                    else [_num(meta["open_qty"]), _num(meta["in_qty"]), _num(meta["out_qty"]), _num(meta["adjust_qty"]), _num(meta["close_qty"])]
                ),
            ])
    elif group == "kind":
        head = ["业务来源", "单数"] + (
            ["入库数量", "入库金额", "出库数量", "出库金额", "调整数量", "调整金额", "净变动数", "净变动额"]
            if cost
            else ["入库数量", "出库数量", "调整数量", "净变动数"]
        )
        data = [
            [
                r["name"], r["docs"],
                *(
                    [
                        _num(r["in_qty"]), _num(r["in_amount"]),
                        _num(r["out_qty"]), _num(r["out_amount"]),
                        _num(r["adjust_qty"]), _num(r["adjust_amount"]),
                        _num(r["net_qty"]), _num(r["net_amount"]),
                    ]
                    if cost
                    else [_num(r["in_qty"]), _num(r["out_qty"]), _num(r["adjust_qty"]), _num(r["net_qty"])]
                ),
            ]
            for r in rows
        ]
        if rows:
            net_qty = meta["close_qty"] - meta["open_qty"]
            data.append([
                "全期合计", "",
                *(
                    [
                        _num(meta["in_qty"]), _num(meta["in_amount"]),
                        _num(meta["out_qty"]), _num(meta["out_amount"]),
                        _num(meta["adjust_qty"]), _num(meta["adjust_amount"]),
                        _num(net_qty), _num(meta["close_amount"] - meta["open_amount"]),
                    ]
                    if cost
                    else [_num(meta["in_qty"]), _num(meta["out_qty"]), _num(meta["adjust_qty"]), _num(net_qty)]
                ),
            ])
    else:
        active_sources = meta.get("sources") or []
        src_cols: list[tuple[str, str, str]] = []
        dir_names = {"in": "入库", "out": "出库", "adjust": "调整"}
        for s in active_sources:
            kind, label = s["kind"], s["name"]
            for d in _source_dirs(s):
                dn = dir_names[d]
                src_cols.append((kind, f"{d}_qty", f"{label}-{dn}数量"))
                if cost:
                    src_cols.append((kind, f"{d}_amount", f"{label}-{dn}金额"))

        head = (
            ["商品编号", "商品名称", "规格", "分类", "品牌", "单位", "条码"]
            + (["期初数量", "期初金额"] if cost else ["期初数量"])
            + [col_title for _, _, col_title in src_cols]
            + (
                ["入库合计数量", "入库合计金额", "出库合计数量", "出库合计金额", "调整合计数量", "调整合计金额", "期末数量", "期末金额"]
                if cost
                else ["入库合计数量", "出库合计数量", "调整合计数量", "期末数量"]
            )
        )
        data = []
        for r in rows:
            by_kind = {s["kind"]: s for s in r["sources"]}
            src_vals = [_num(by_kind[k][fld]) if k in by_kind else ZERO for k, fld, _ in src_cols]
            data.append([
                r["code"], r["name"], r["spec"], r["category_name"], r["brand"], r["unit"], r["barcode"],
                *([_num(r["open_qty"]), _num(r["open_amount"])] if cost else [_num(r["open_qty"])]),
                *src_vals,
                *(
                    [
                        _num(r["in_qty"]), _num(r["in_amount"]),
                        _num(r["out_qty"]), _num(r["out_amount"]),
                        _num(r["adjust_qty"]), _num(r["adjust_amount"]),
                        _num(r["close_qty"]), _num(r["close_amount"]),
                    ]
                    if cost
                    else [_num(r["in_qty"]), _num(r["out_qty"]), _num(r["adjust_qty"]), _num(r["close_qty"])]
                ),
            ])
        if rows:
            global_by_kind = {s["kind"]: s for s in active_sources}
            foot_src_vals = [_num(global_by_kind[k][fld]) if k in global_by_kind else ZERO for k, fld, _ in src_cols]
            data.append([
                "全期合计", "", "", "", "", "", "",
                *([_num(meta["open_qty"]), _num(meta["open_amount"])] if cost else [_num(meta["open_qty"])]),
                *foot_src_vals,
                *(
                    [
                        _num(meta["in_qty"]), _num(meta["in_amount"]),
                        _num(meta["out_qty"]), _num(meta["out_amount"]),
                        _num(meta["adjust_qty"]), _num(meta["adjust_amount"]),
                        _num(meta["close_qty"]), _num(meta["close_amount"]),
                    ]
                    if cost
                    else [_num(meta["in_qty"]), _num(meta["out_qty"]), _num(meta["adjust_qty"]), _num(meta["close_qty"])]
                ),
            ])

    return await sheets.sheet(sheet_title, head, data, book_note)
