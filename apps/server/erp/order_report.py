"""销售和进货订单履约统计报表（X10/X11）。"""
import datetime as dt
from typing import Literal

from fastapi import APIRouter

from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .docs import DOC_HANDLERS
from .report_scope import LINE_WAREHOUSE
from .rules import Stop

router = APIRouter(prefix="/api")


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
    q: str = "",
    open_only: bool = False,
    page: Page = 1,
    size: Size = 50,
):
    """按订单日期统计销售待交或进货待收，支持按商品、往来单位和单行明细查看。"""
    if side == "sales":
        w.need("sale.view")
        doc_type = "sale_order"
    else:
        w.need("buy.view")
        w.need_cost()
        doc_type = "purchase_order"

    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    see_stock = w.can("stock.view")
    order_warehouses = list(w.warehouses) if w.warehouses is not None else None
    raw_stock_wh = getattr(w, "stock_warehouses", w.warehouses)
    stock_warehouses = list(raw_stock_wh) if raw_stock_wh is not None else None

    a = Args(doc_type)
    where = ["d.status = 'done'", "d.type = $1"]
    if since is not None:
        where.append(f"d.date >= {a(since)}")
    if until is not None:
        where.append(f"d.date <= {a(until)}")
    for col, val in ((LINE_WAREHOUSE, warehouse), ("d.party", party), ("l.product", product)):
        if val is not None:
            where.append(f"{col} = {a(val)}")
    if open_only:
        where.append("NOT d.closed AND l.done < l.base")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "l.name", "t.name", "t.pinyin", "d.no", "d.note")
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if order_warehouses is not None:
        where.append(f"{LINE_WAREHOUSE} = ANY({a(order_warehouses)}::bigint[])")

    inv_cte = ""
    if see_stock:
        wh_p = a(warehouse)
        swh_p = a(stock_warehouses)
        inv_cte = f""", inv AS (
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
            l.n, l.product, p.code,
            p.name AS product_name, p.spec AS product_spec,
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
        JOIN party t ON t.id = d.party
        JOIN warehouse h ON h.id = {LINE_WAREHOUSE}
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
            max(c.code) AS code, max(c.product_name) AS name, max(c.product_spec) AS spec, max(c.unit) AS unit,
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
            c.product, c.code, c.line_name AS name, c.line_spec AS spec, c.unit,
            c.order_qty, c.done_qty, c.open_qty, c.closed_qty,
            c.order_amount, c.done_amount, c.open_amount, c.closed_amount
            {', coalesce(i.qty, 0) AS stock' if see_stock else ''}
        FROM calc c
        {'LEFT JOIN inv i ON i.product = c.product' if see_stock else ''}
        ORDER BY c.date DESC, c.doc DESC, c.n ASC
        LIMIT {limit_p} OFFSET {offset_p}"""

    rows = [dict(r) for r in await w.db.fetch(sql, *a.values)]
    return {"rows": rows, "page": page, "size": size, "side": side, "group": group, **dict(sums)}
