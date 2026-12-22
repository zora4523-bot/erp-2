"""进销对比分析：同屏对比销售与进货的数量、退货、均价、净金额、成本与毛利。"""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, Response

from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .docs import DOC_HANDLERS
from .report_scope import DOC_MAKER, LINE_WAREHOUSE, MEMBERS, person_filter
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")

PRICE_UNIT = Decimal("0.0001")
RATE_UNIT = Decimal("0.0001")
PCT_UNIT = Decimal("0.01")
TYPES = ("purchase", "purchase_return", "sale", "sale_return")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 500

BASIS = {
    "unit": "base",
    "amount": "doc_line.net",
    "cost": "doc_line.cost",
    "note": "数量按商品基本单位汇总。退货率为退货量除以原量，均价为退货前的成交额除以原量。净额已分摊整单优惠与费用，销售净额减去结转成本即为毛利。分母不大于零时显示横线。",
}

GROUPS = {"product": "l.product", "day": "d.date", "month": "to_char(d.date, 'YYYY-MM')"}
GROUP_LABELS = {"product": "按商品", "day": "按天", "month": "按月"}

METRIC_HEADS = [
    "销售单数",
    "销售原量",
    "销售退货量",
    "销售净量",
    "销售退货率(%)",
    "销售原单额",
    "销售退货额",
    "销售均价",
    "销售净额",
    "进货单数",
    "进货原量",
    "进货退货量",
    "进货净量",
    "进货退货率(%)",
    "进货原单额",
    "进货退货额",
    "进货均价",
    "进货净额",
    "销售成本",
    "销售毛利",
    "毛利率(%)",
]


def _div(num: Decimal, den: Decimal, unit: Decimal) -> Decimal | None:
    if den <= 0:
        return None
    out = (num / den).quantize(unit, ROUND_HALF_UP)
    return ZERO if out == 0 else out


def _pct(rate: Decimal | None) -> Decimal | None:
    if rate is None:
        return None
    out = (rate * Decimal(100)).quantize(PCT_UNIT, ROUND_HALF_UP)
    return ZERO if out == 0 else out


def _num(val: Decimal) -> Decimal:
    return ZERO if val == 0 else val


def _metrics(r) -> dict:
    buy_qty, buy_return_qty = r["buy_qty"], r["buy_return_qty"]
    buy_gross, buy_return = r["buy_gross_amount"], r["buy_return_amount"]
    buy_net = buy_gross - buy_return

    sale_qty, sale_return_qty = r["sale_qty"], r["sale_return_qty"]
    sale_gross, sale_return = r["sale_gross_amount"], r["sale_return_amount"]
    sale_net = sale_gross - sale_return

    sale_cost = r["sale_cost"]
    gross_profit = sale_net - sale_cost
    return {
        "buy_docs": r["buy_docs"],
        "buy_qty": _num(buy_qty),
        "buy_return_qty": _num(buy_return_qty),
        "buy_net_qty": _num(buy_qty - buy_return_qty),
        "buy_return_rate": _div(buy_return_qty, buy_qty, RATE_UNIT),
        "buy_gross_amount": _num(buy_gross),
        "buy_return_amount": _num(buy_return),
        "buy_avg_price": _div(buy_gross, buy_qty, PRICE_UNIT),
        "buy_net_amount": _num(buy_net),
        "sale_docs": r["sale_docs"],
        "sale_qty": _num(sale_qty),
        "sale_return_qty": _num(sale_return_qty),
        "sale_net_qty": _num(sale_qty - sale_return_qty),
        "sale_return_rate": _div(sale_return_qty, sale_qty, RATE_UNIT),
        "sale_gross_amount": _num(sale_gross),
        "sale_return_amount": _num(sale_return),
        "sale_avg_price": _div(sale_gross, sale_qty, PRICE_UNIT),
        "sale_net_amount": _num(sale_net),
        "sale_cost": _num(sale_cost),
        "gross_profit": _num(gross_profit),
        "gross_margin": _div(gross_profit, sale_net, RATE_UNIT),
    }


def _metric_cells(m: dict) -> list:
    return [
        m["sale_docs"],
        m["sale_qty"],
        m["sale_return_qty"],
        m["sale_net_qty"],
        _pct(m["sale_return_rate"]),
        m["sale_gross_amount"],
        m["sale_return_amount"],
        m["sale_avg_price"],
        m["sale_net_amount"],
        m["buy_docs"],
        m["buy_qty"],
        m["buy_return_qty"],
        m["buy_net_qty"],
        _pct(m["buy_return_rate"]),
        m["buy_gross_amount"],
        m["buy_return_amount"],
        m["buy_avg_price"],
        m["buy_net_amount"],
        m["sale_cost"],
        m["gross_profit"],
        _pct(m["gross_margin"]),
    ]


@route(router, "GET", "/reports/compare", "report.view")
async def compare(
    w: Work,
    since: dt.date,
    until: dt.date,
    warehouse: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    note: str = "",
    q: str = "",
    group: Literal["product", "day", "month"] = "product",
    page: Page = 1,
    size: Size = 50,
):
    """进销对比分析：从统一单据明细源按同维度聚合进货与销售，避免多对多重复。"""
    w.need("report.view", "sale.view", "buy.view")
    w.need_cost()

    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    trade_warehouses = w.warehouses
    stock_warehouses = w.stock_warehouses
    # 无权看的库存不能标成零。未选仓时，各自采用交易与库存授权范围。
    see_stock = group == "product" and w.can_query_stock(warehouse) and (
        trade_warehouses is None or (bool(trade_warehouses) and (warehouse is None or warehouse in trade_warehouses))
    )
    key = GROUPS[group]
    a = Args(list(TYPES), since, until)
    where = ["d.status = 'done'", "d.type = ANY($1::text[])", "d.date BETWEEN $2 AND $3"]
    if warehouse is not None:
        where.append(f"{LINE_WAREHOUSE} = {a(warehouse)}")
    if category is not None:
        where.append(f"p.category = {a(category)}")
    where += words(a, brand, "p.brand")
    if maker is not None:
        where.append(person_filter(a, DOC_MAKER, maker))
    where += words(a, note, "d.note", "l.note")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if trade_warehouses is not None:
        where.append(f"{LINE_WAREHOUSE} = ANY({a(trade_warehouses)}::bigint[])")
    cond = " AND ".join(where)

    aggs = """count(DISTINCT d.id) FILTER (WHERE d.type = 'purchase') AS buy_docs,
        coalesce(sum(l.base) FILTER (WHERE d.type = 'purchase'), 0) AS buy_qty,
        coalesce(sum(l.base) FILTER (WHERE d.type = 'purchase_return'), 0) AS buy_return_qty,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'purchase'), 0) AS buy_gross_amount,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'purchase_return'), 0) AS buy_return_amount,
        count(DISTINCT d.id) FILTER (WHERE d.type = 'sale') AS sale_docs,
        coalesce(sum(l.base) FILTER (WHERE d.type = 'sale'), 0) AS sale_qty,
        coalesce(sum(l.base) FILTER (WHERE d.type = 'sale_return'), 0) AS sale_return_qty,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'sale'), 0) AS sale_gross_amount,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'sale_return'), 0) AS sale_return_amount,
        coalesce(sum(CASE d.type WHEN 'sale' THEN l.cost WHEN 'sale_return' THEN -l.cost ELSE 0 END), 0) AS sale_cost"""
    # 先按授权行归组。商品有外键，仅在按资料筛选时才需在此步联表。
    join = "JOIN product p ON p.id = l.product" if category is not None or brand.strip() or q.strip() else ""
    filter_vals = list(a.values)
    order = (
        "key DESC"
        if group in ("day", "month")
        else "abs(sale_gross_amount - sale_return_amount) + abs(buy_gross_amount - buy_return_amount) DESC, abs(sale_gross_amount) + abs(buy_gross_amount) DESC, key ASC"
    )
    if group == "product":
        fields, info = "p.name, p.code, p.spec, p.brand, p.unit, p.image", "LEFT JOIN product p ON p.id=g.key"
    else:
        label = "to_char(g.key, 'YYYY-MM-DD')" if group == "day" else "g.key"
        fields, info = f"{label} AS name, '' AS code, '' AS spec, '' AS brand, '' AS unit", ""
    # 键都非空，ROLLUP 的空键行是全表合计。同一张单含多种商品时，总笔数须单独去重。
    result = await w.db.fetch(
        f"""WITH grouped AS MATERIALIZED (
                SELECT {key} AS key, {aggs}
                FROM doc d JOIN doc_line l ON l.doc=d.id {join}
                WHERE {cond} GROUP BY ROLLUP({key})
            ), page AS (
                SELECT * FROM grouped WHERE key IS NOT NULL
                ORDER BY {order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}
            )
            SELECT g.*, {fields}, (SELECT count(*)-1 FROM grouped) AS count
            FROM (SELECT * FROM grouped WHERE key IS NULL UNION ALL SELECT * FROM page) g {info}
            ORDER BY g.key IS NOT NULL, {order}""",
        *a.values,
    )
    sums, *rows = result
    if see_stock and warehouse is not None and not sums["count"]:
        see_stock = bool(await w.db.fetchval("SELECT 1 FROM warehouse WHERE id=$1", warehouse))
    stock_by_product: dict[int, Decimal] = {}
    stock_total = ZERO
    if see_stock:
        if sums["count"] > len(rows):
            sa = Args(*filter_vals)
            wh_p = sa(warehouse)
            swh_p = sa(stock_warehouses)
            stock_total = _num(
                await w.db.fetchval(
                    f"""SELECT coalesce(sum(s.qty), 0)
                        FROM stock s
                        WHERE s.product IN (SELECT DISTINCT l.product FROM doc d JOIN doc_line l ON l.doc=d.id {join} WHERE {cond})
                          AND ({wh_p}::bigint IS NULL OR s.warehouse = {wh_p})
                          AND ({swh_p}::bigint[] IS NULL OR s.warehouse = ANY({swh_p}::bigint[]))""",
                    *sa.values,
                )
            )
        pids = [r["key"] for r in rows]
        if pids:
            srows = await w.db.fetch(
                """SELECT s.product, coalesce(sum(s.qty), 0) AS qty
                   FROM stock s
                   WHERE s.product = ANY($1::bigint[])
                     AND ($2::bigint IS NULL OR s.warehouse = $2)
                     AND ($3::bigint[] IS NULL OR s.warehouse = ANY($3::bigint[]))
                   GROUP BY s.product""",
                pids,
                warehouse,
                stock_warehouses,
            )
            stock_by_product = {sr["product"]: _num(sr["qty"]) for sr in srows}
            if sums["count"] == len(rows):
                stock_total = _num(sum(stock_by_product.values(), ZERO))
    if group == "product":
        out = [
            {
                "key": r["key"],
                "name": r["name"],
                "code": r["code"],
                "spec": r["spec"],
                "brand": r["brand"],
                "unit": r["unit"],
                "image": r["image"],
                **_metrics(r),
                **({"stock": stock_by_product.get(r["key"], ZERO)} if see_stock else {}),
            }
            for r in rows
        ]
    else:
        out = [
            {"key": r["key"], "name": r["name"], "code": r["code"], "spec": r["spec"], "brand": r["brand"], "unit": r["unit"], **_metrics(r)}
            for r in rows
        ]
    res = {"rows": out, "totals": _metrics(sums), "basis": BASIS, "page": page, "size": size, "count": sums["count"], "group": group}
    if see_stock:
        res["stock"] = stock_total
    return res


@route(
    router,
    "GET",
    "/export/compare",
    "report.view",
    response_class=Response,
    responses={200: {"description": "进销对比分析 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_compare(
    w: Work,
    since: dt.date,
    until: dt.date,
    warehouse: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    note: str = "",
    q: str = "",
    group: Literal["product", "day", "month"] = "product",
):
    """进销对比分析导出 Excel：沿用报表权限、筛选、分组与口径。"""
    w.need("report.view", "sale.view", "buy.view")
    w.need_cost()
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")

    from . import sheets

    first: dict | None = None

    async def read(page: int):
        nonlocal first
        res = await compare(
            w,
            since=since,
            until=until,
            warehouse=warehouse,
            category=category,
            brand=brand,
            maker=maker,
            note=note,
            q=q,
            group=group,
            page=page,
            size=EXPORT_PAGE_SIZE,
        )
        if first is None:
            first = res
        return res

    rows = await sheets.everything(read, EXPORT_LIMIT)
    assert first is not None
    totals = first["totals"]
    count = first["count"]
    see_stock = "stock" in first

    if group == "product":
        head = ["商品编号", "商品名称", "品牌", "规格", "基本单位", *METRIC_HEADS, *(["当前库存"] if see_stock else [])]
        body = [
            [r["code"], r["name"], r["brand"], r["spec"], r["unit"], *_metric_cells(r), *([r["stock"]] if see_stock else [])]
            for r in rows
        ]
        body.append([f"合计（{count} 项）", "", "", "", "", *_metric_cells(totals), *([first["stock"]] if see_stock else [])])
    else:
        dim = "日期" if group == "day" else "月份"
        head = [dim, *METRIC_HEADS]
        body = [[r["name"], *_metric_cells(r)] for r in rows]
        body.append([f"合计（{count} 项）", *_metric_cells(totals)])

    filters: list[str] = []
    if warehouse is not None and (w.warehouses is None or warehouse in w.warehouses):
        wh_name = await w.db.fetchval("SELECT name FROM warehouse WHERE id = $1", warehouse)
        if wh_name:
            filters.append(f"仓库：{wh_name}")
    if category is not None:
        cat_name = await w.db.fetchval("SELECT name FROM category WHERE id = $1", category)
        if cat_name:
            filters.append(f"分类：{cat_name}")
    if brand.strip():
        filters.append(f"品牌：{brand.strip()}")
    if maker is not None:
        maker_name = await w.db.fetchval(f"SELECT s.name FROM {MEMBERS} s WHERE s.account = $1", maker)
        if maker_name:
            filters.append(f"制单人：{maker_name}")
    if note.strip():
        filters.append(f"备注：{note.strip()}")
    if q.strip():
        filters.append(f"关键词：{q.strip()}")

    title = w.settings.get("print_title") or w.me["tenant_name"]
    summary = f"进销对比分析　{title}　{since} 至 {until}　{GROUP_LABELS[group]}（共 {count} 项）"
    if filters:
        summary += "　" + "，".join(filters)
    stock_note = "当前库存为所选仓与有权库存仓交集的最新基本单位结存，不随统计日期区间回溯。" if see_stock else ""
    note_text = f"{summary}\n口径：数量按商品基本单位汇总；退货率=退货量/原量，均价=原单额/原量，毛利率=毛利/销售净额；比率单位为 %（如 25 表示 25%）；分母不大于零时均价与比率留空，不计作 0。{stock_note}"
    return await sheets.sheet("进销对比分析", head, body, note_text)
