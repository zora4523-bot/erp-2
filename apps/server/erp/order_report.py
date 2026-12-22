"""销售和进货订单履约统计报表与导出（X10/X11/W049/W050）。"""
import datetime as dt
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Response

from .auth import route
from .catalog import Page, Size
from .db import Args, Work, plain
from .docs import DOC_HANDLERS
from .report_scope import DOC_MAKER, LINE_WAREHOUSE, MEMBERS, SALES_STAFF
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 500


def _gate(w: Work, side: Literal["sales", "purchases"]) -> str:
    w.need("report.view")
    if side == "sales":
        w.need("sale.view")
        return "sale_order"
    w.need("buy.view")
    w.need_cost()
    return "purchase_order"


def _like(token: str) -> str:
    return "%" + token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _words(a: Args, text: str, *cols: str, extra=None) -> list[str]:
    out = []
    for token in text.split()[:5]:
        p = a(_like(token))
        parts = [f"{c} ILIKE {p} ESCAPE '\\'" for c in cols]
        if extra is not None:
            parts.append(extra(p))
        out.append("(" + " OR ".join(parts) + ")")
    return out


def _num(x: Decimal) -> Decimal:
    return ZERO if x == 0 else x


def _status_text(row: dict, open_label: str) -> str:
    if row["closed"]:
        return "已终止"
    if row["open_qty"] == 0:
        return "已完成"
    if row["done_qty"] > 0:
        return "部分完成"
    return open_label


def _build_export(
    side: Literal["sales", "purchases"],
    group: Literal["product", "party", "detail"],
    open_only: bool,
    see_stock: bool,
    rows: list[dict],
    summary: dict,
) -> tuple[str, list[str], list[list]]:
    sale = side == "sales"
    side_label = "销售待交" if sale else "进货待收"
    done_label = "已交" if sale else "已收"
    open_label = "待交" if sale else "待收"
    party_label = "客户" if sale else "供应商"
    group_label = {"product": "按商品", "party": f"按{party_label}", "detail": "单行明细"}[group]
    title = f"{side_label}-{group_label}"

    metric_head = [
        "原订数量", "原订金额",
        f"{done_label}数量", f"{done_label}金额",
        f"{open_label}数量", f"{open_label}金额",
        *(["终止数量", "终止金额"] if not open_only else []),
        *(["当前库存"] if see_stock else []),
    ]

    def metrics(x: dict) -> list:
        return [
            _num(x["order_qty"]), _num(x["order_amount"]),
            _num(x["done_qty"]), _num(x["done_amount"]),
            _num(x["open_qty"]), _num(x["open_amount"]),
            *([_num(x["closed_qty"]), _num(x["closed_amount"])] if not open_only else []),
            *([_num(x["stock"])] if see_stock else []),
        ]

    if group == "product":
        head = ["商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位", "单数", f"{party_label}数", *metric_head, "商品备注"]
        body = [
            [
                str(x["code"] or ""),
                str(x["name"] or ""),
                str(x["spec"] or ""),
                str(x["category_name"] or ""),
                str(x["brand"] or ""),
                str(x["barcode"] or ""),
                str(x["unit"] or ""),
                x["docs"],
                x["parties"],
                *metrics(x),
                str(x["product_note"] or ""),
            ]
            for x in rows
        ]
        if rows:
            body.append(["合计", f"共 {summary['count']} 种商品", "", "", "", "", "", summary["docs"], "", *metrics(summary), ""])
        return title, head, body

    if group == "party":
        head = [party_label, "单数", "商品种数", *metric_head]
        body = [[str(x["name"] or ""), x["docs"], x["products"], *metrics(x)] for x in rows]
        if rows:
            body.append(["合计", summary["docs"], "", *metrics(summary)])
        return title, head, body

    head = [
        "订单号", "订单日期", "行号", "状态", party_label, "仓库", "制单人",
        *(["销售业务员"] if sale else []),
        "商品编号", "商品名称", "规格", "类别", "品牌", "条码", "基本单位",
        *metric_head,
        "商品备注",
    ]
    body = [
        [
            str(x["no"] or ""),
            x["date"].isoformat() if isinstance(x["date"], dt.date) else str(x["date"] or ""),
            x["n"],
            _status_text(x, open_label),
            str(x["party_name"] or ""),
            str(x["warehouse_name"] or ""),
            str(x["maker_name"] or ""),
            *([str(x["salesman_name"] or "")] if sale else []),
            str(x["code"] or ""),
            str(x["name"] or ""),
            str(x["spec"] or ""),
            str(x["category_name"] or ""),
            str(x["brand"] or ""),
            str(x["barcode"] or ""),
            str(x["unit"] or ""),
            *metrics(x),
            str(x["product_note"] or ""),
        ]
        for x in rows
    ]
    if rows:
        body.append([
            "合计", f"共 {summary['count']} 行 / {summary['docs']} 张单", "", "", "", "", "",
            *([""] if sale else []),
            "", "", "", "", "", "", "",
            *metrics(summary),
            "",
        ])
    return title, head, body


@route(router, "GET", "/reports/orders", "report.view")
async def orders(
    w: Work,
    side: Literal["sales", "purchases"] = "sales",
    group: Literal["product", "party", "detail"] = "product",
    since: dt.date | None = None,
    until: dt.date | None = None,
    warehouse: int | None = None,
    party: int | None = None,
    product: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    salesman: int | None = None,
    maker_q: str = "",
    salesman_q: str = "",
    product_q: str = "",
    product_note: str = "",
    q: str = "",
    open_only: bool = False,
    page: Page = 1,
    size: Size = 50,
):
    """按订单日期统计销售待交或进货待收。stock_unavailable 为真时，授权仓交集为空，stock 的零值不代表实物缺货。"""
    doc_type = _gate(w, side)

    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    see_stock = w.can_query_stock(warehouse)
    order_warehouses = list(w.warehouses) if w.warehouses is not None else None
    raw_stock_wh = w.stock_warehouses
    stock_warehouses = list(raw_stock_wh) if raw_stock_wh is not None else None

    a = Args(doc_type)
    where = ["d.status = 'done'", "d.type = $1"]
    if since is not None:
        where.append(f"d.date >= {a(since)}")
    if until is not None:
        where.append(f"d.date <= {a(until)}")
    for col, val in (
        (LINE_WAREHOUSE, warehouse),
        ("d.party", party),
        ("l.product", product),
        ("p.category", category),
        ("mk.account", maker),
        ("sm.account", salesman),
    ):
        if val is not None:
            where.append(f"{col} = {a(val)}")
    if open_only:
        where.append("NOT d.closed AND l.done < l.base")

    unit_barcode = lambda p: f"EXISTS (SELECT 1 FROM product_unit u WHERE u.product = p.id AND u.barcode ILIKE {p} ESCAPE '\\')"
    where += _words(a, brand, "p.brand")
    where += _words(a, maker_q, "coalesce(mk.name, '')")
    where += _words(a, salesman_q, "coalesce(sm.name, '')")
    where += _words(a, product_q, "p.code", "p.spec", "l.spec", "p.barcode", extra=unit_barcode)
    where += _words(a, product_note, "p.note")
    where += _words(
        a, q,
        "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand",
        "l.name", "l.spec", "t.name", "t.pinyin", "d.no", "d.note",
        extra=unit_barcode,
    )
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if order_warehouses is not None:
        where.append(f"{LINE_WAREHOUSE} = ANY({a(order_warehouses)}::bigint[])")

    inv_cte = ""
    if see_stock:
        wh_p = a(warehouse)
        swh_p = a(stock_warehouses)
        # 大量订单行可共用一份库存。按往来单位汇总时尤其要避免为每行重扫相同的商品集合。
        inv_cte = f""", inv AS MATERIALIZED (
            SELECT s.product, sum(s.qty) AS qty
            FROM stock s
            WHERE s.product IN (SELECT DISTINCT product FROM calc)
              AND ({wh_p}::bigint IS NULL OR s.warehouse = {wh_p})
              AND ({swh_p}::bigint[] IS NULL OR s.warehouse = ANY({swh_p}::bigint[]))
            GROUP BY s.product
        )"""

    cte = f"""WITH lines AS (
        SELECT
            d.id AS doc, d.no, d.date, d.closed,
            d.party, t.name AS party_name,
            {LINE_WAREHOUSE} AS warehouse, h.name AS warehouse_name,
            mk.account AS maker, mk.name AS maker_name,
            sm.account AS salesman, sm.name AS salesman_name,
            l.n, l.product, p.code, p.barcode, p.brand,
            coalesce(cat.name, '') AS category_name,
            p.name AS product_name, p.spec AS product_spec,
            coalesce(p.note, '') AS product_note,
            f.id AS image,
            l.name AS line_name, l.spec AS line_spec, p.unit,
            l.base AS order_qty,
            l.done AS done_qty,
            CASE WHEN d.closed THEN 0::numeric(40,6) ELSE greatest(l.base - l.done, 0) END AS open_qty,
            CASE WHEN d.closed THEN greatest(l.base - l.done, 0) ELSE 0::numeric(40,6) END AS closed_qty,
            l.net AS order_amount,
            CASE
                WHEN l.base <= 0 OR l.done <= 0 THEN 0::numeric(40,2)
                WHEN l.done >= l.base THEN l.net
                ELSE round(l.net * l.done / l.base, 2)
            END AS done_amount
        FROM doc d
        JOIN doc_line l ON l.doc = d.id
        JOIN product p ON p.id = l.product
        LEFT JOIN file f ON f.id = p.image
        LEFT JOIN category cat ON cat.id = p.category
        JOIN party t ON t.id = d.party
        JOIN warehouse h ON h.id = {LINE_WAREHOUSE}
        LEFT JOIN {MEMBERS} mk ON mk.account = {DOC_MAKER}
        LEFT JOIN {SALES_STAFF} sm ON sm.account = d.salesman
        WHERE {' AND '.join(where)}
    ), calc AS (
        SELECT
            *,
            CASE WHEN closed THEN 0::numeric(40,2) ELSE order_amount - done_amount END AS open_amount,
            CASE WHEN closed THEN order_amount - done_amount ELSE 0::numeric(40,2) END AS closed_amount
        FROM lines
    ){inv_cte}"""

    count_expr = {"product": "count(DISTINCT product)", "party": "count(DISTINCT party)", "detail": "count(*)"}[group]
    stock_total = ", coalesce((SELECT sum(qty) FROM inv), 0) AS stock" if see_stock else ""
    sums = await w.db.fetchrow(
        f"""{cte}
        SELECT
            {count_expr} AS count,
            count(DISTINCT doc) AS docs,
            coalesce(sum(order_qty), 0) AS order_qty,
            coalesce(sum(done_qty), 0) AS done_qty,
            coalesce(sum(open_qty), 0) AS open_qty,
            coalesce(sum(closed_qty), 0) AS closed_qty,
            coalesce(sum(order_amount), 0) AS order_amount,
            coalesce(sum(done_amount), 0) AS done_amount,
            coalesce(sum(open_amount), 0) AS open_amount,
            coalesce(sum(closed_amount), 0) AS closed_amount{stock_total}
        FROM calc""",
        *a.values,
    )

    limit_p, offset_p = a(size), a((page - 1) * size)
    if group == "product":
        sql = f"""{cte}
        SELECT
            c.product AS key, c.product,
            max(c.code) AS code, max(c.barcode) AS barcode,
            max(c.category_name) AS category_name, max(c.brand) AS brand,
            max(c.product_name) AS name, max(c.product_spec) AS spec, max(c.unit) AS unit,
            max(c.product_note) AS product_note, max(c.image) AS image,
            count(DISTINCT c.doc) AS docs, count(DISTINCT c.party) AS parties,
            sum(c.order_qty) AS order_qty, sum(c.done_qty) AS done_qty, sum(c.open_qty) AS open_qty, sum(c.closed_qty) AS closed_qty,
            sum(c.order_amount) AS order_amount, sum(c.done_amount) AS done_amount, sum(c.open_amount) AS open_amount, sum(c.closed_amount) AS closed_amount
            {', coalesce(i.qty, 0) AS stock' if see_stock else ''}
        FROM calc c
        {'LEFT JOIN inv i ON i.product = c.product' if see_stock else ''}
        GROUP BY c.product{', i.qty' if see_stock else ''}
        ORDER BY open_qty DESC, open_amount DESC, order_amount DESC, c.product ASC
        LIMIT {limit_p} OFFSET {offset_p}"""
    elif group == "party":
        party_stock = """LEFT JOIN (
            SELECT dp.party, coalesce(sum(i.qty), 0) AS stock
            FROM (SELECT DISTINCT party, product FROM calc) dp
            LEFT JOIN inv i ON i.product = dp.product
            GROUP BY dp.party
        ) ps ON ps.party = c.party""" if see_stock else ""
        sql = f"""{cte}
        SELECT
            c.party AS key, c.party, max(c.party_name) AS name,
            count(DISTINCT c.doc) AS docs, count(DISTINCT c.product) AS products,
            sum(c.order_qty) AS order_qty, sum(c.done_qty) AS done_qty, sum(c.open_qty) AS open_qty, sum(c.closed_qty) AS closed_qty,
            sum(c.order_amount) AS order_amount, sum(c.done_amount) AS done_amount, sum(c.open_amount) AS open_amount, sum(c.closed_amount) AS closed_amount
            {', coalesce(ps.stock, 0) AS stock' if see_stock else ''}
        FROM calc c
        {party_stock}
        GROUP BY c.party{', ps.stock' if see_stock else ''}
        ORDER BY open_amount DESC, open_qty DESC, order_amount DESC, c.party ASC
        LIMIT {limit_p} OFFSET {offset_p}"""
    else:
        sql = f"""{cte}
        SELECT
            c.doc || '-' || c.n AS key, c.doc, c.no, c.date, c.closed, c.n,
            c.party, c.party_name, c.warehouse, c.warehouse_name,
            c.maker, c.maker_name, c.salesman, c.salesman_name,
            c.product, c.code, c.barcode, c.category_name, c.brand,
            c.line_name AS name, c.line_spec AS spec, c.unit,
            c.product_note, c.image,
            c.order_qty, c.done_qty, c.open_qty, c.closed_qty,
            c.order_amount, c.done_amount, c.open_amount, c.closed_amount
            {', coalesce(i.qty, 0) AS stock' if see_stock else ''}
        FROM calc c
        {'LEFT JOIN inv i ON i.product = c.product' if see_stock else ''}
        ORDER BY c.date DESC, c.doc DESC, c.n ASC
        LIMIT {limit_p} OFFSET {offset_p}"""

    rows = [dict(r) for r in await w.db.fetch(sql, *a.values)]
    out = {"rows": rows, "page": page, "size": size, "side": side, "group": group, **dict(sums)}
    if not see_stock and w.can("stock.view"):
        # 老客户端约定空授权集的合计为零。跳过库存查询，并让新客户端区分空集和真实零库存。
        out.update(stock=ZERO, stock_unavailable=True)
        for row in rows:
            row["stock"] = ZERO
    return out


@route(
    router,
    "GET",
    "/export/orders",
    "report.view",
    response_class=Response,
    responses={
        200: {
            "description": "订单履约统计 Excel 工作簿",
            "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def export_orders(
    w: Work,
    side: Literal["sales", "purchases"] = "sales",
    group: Literal["product", "party", "detail"] = "product",
    since: dt.date | None = None,
    until: dt.date | None = None,
    warehouse: int | None = None,
    party: int | None = None,
    product: int | None = None,
    category: int | None = None,
    brand: str = "",
    maker: int | None = None,
    salesman: int | None = None,
    maker_q: str = "",
    salesman_q: str = "",
    product_q: str = "",
    product_note: str = "",
    q: str = "",
    open_only: bool = False,
):
    """按当前筛选、分组和权限导出销售待交或进货待收统计 Excel 工作簿。"""
    _gate(w, side)
    from . import sheets

    first: dict | None = None

    async def read(page: int) -> dict:
        nonlocal first
        r = await orders(
            w,
            side=side,
            group=group,
            since=since,
            until=until,
            warehouse=warehouse,
            party=party,
            product=product,
            category=category,
            brand=brand,
            maker=maker,
            salesman=salesman,
            maker_q=maker_q,
            salesman_q=salesman_q,
            product_q=product_q,
            product_note=product_note,
            q=q,
            open_only=open_only,
            page=page,
            size=EXPORT_PAGE_SIZE,
        )
        if first is None:
            first = r
        return r

    rows = await sheets.everything(read, EXPORT_LIMIT)
    assert first is not None
    see_stock = w.can_query_stock(warehouse)
    title, head, body = _build_export(side, group, open_only, see_stock, rows, first)
    company_title = w.settings.get("print_title") or w.me["tenant_name"]
    if since and until:
        period = f"{since} 至 {until}"
    elif since:
        period = f"{since} 起"
    elif until:
        period = f"截至 {until}"
    else:
        period = "全部日期"
    scope_label = ("仅待交" if side == "sales" else "仅待收") if open_only else "全部订单"
    parts = [title, company_title, period, scope_label, f"共 {first['count']} 条 / {first['docs']} 张单"]
    if see_stock:
        parts.append(f"当前授权库存（按商品去重）{plain(first['stock'])}")
    return await sheets.sheet(title, head, body, "　".join(parts))
