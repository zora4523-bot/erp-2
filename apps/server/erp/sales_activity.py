"""销售分析按天补充：开单与退货笔数、销售开单金额、实际优惠及全公司期间经营概览。"""
import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Response

from . import reports
from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .docs import DOC_HANDLERS
from .report_scope import LINE_WAREHOUSE
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_EXPORT = 20000

# 库存引擎只分摊「费用 - 优惠」的净差。两者并存时先按行金额分摊较小的一项，
# 再用已过账的净差还原另一项。累计到分后再相减，与 rules.spread 的尾差规则一致。
# 必须先在完整原单内分摊，之后再筛选商品、分类或仓库。
_LINES = """JOIN LATERAL (
    SELECT x.*, sum(x.amount) OVER (ORDER BY x.n) AS running,
           row_number() OVER (ORDER BY x.n) AS seq, count(*) OVER () AS num_lines
    FROM doc_line x WHERE x.doc = d.id
) l ON true
CROSS JOIN LATERAL (
    SELECT CASE WHEN d.discount = 0 OR d.fee = 0 THEN 0::numeric
        WHEN d.goods > 0 THEN
            round(least(d.discount,d.fee) * l.running / d.goods, 2)
            - round(least(d.discount,d.fee) * (l.running - l.amount) / d.goods, 2)
        ELSE round(least(d.discount,d.fee) * l.seq / l.num_lines, 2)
            - round(least(d.discount,d.fee) * (l.seq - 1) / l.num_lines, 2)
    END AS common
) alloc"""
_LINE_DISCOUNT = "greatest(round(l.qty * l.price, 2) - l.amount, 0) + alloc.common + greatest(l.amount - l.net, 0)"
_LINE_FEE = "alloc.common + greatest(l.net - l.amount, 0)"


def _zero(x: Decimal) -> Decimal:
    return ZERO if x == 0 else x


def _pack(row, show_cost: bool) -> dict:
    sale_discount = _zero(row["sale_discount"])
    return_discount = _zero(row["return_discount"])
    out = {
        "sale_docs": row["sale_docs"],
        "return_docs": row["return_docs"],
        "qty": _zero(row["qty"]),
        "sale_amount": _zero(row["sale_amount"]),
        "return_amount": _zero(row["return_amount"]),
        "net_amount": _zero(row["net_amount"]),
        "sale_discount": sale_discount,
        "return_discount": return_discount,
        "discount": _zero(sale_discount - return_discount),
        "sale_fee": _zero(row["sale_fee"]),
        "return_fee": _zero(row["return_fee"]),
        "fee": _zero(row["sale_fee"] - row["return_fee"]),
    }
    if show_cost:
        cost = _zero(row["cost"])
        out["cost"] = cost
        out["profit"] = _zero(out["net_amount"] - cost)
    return out


def _can_overview(w: Work, q: str, party, salesman, warehouse, category, product) -> bool:
    unfiltered = not q.strip() and all(v is None for v in (party, salesman, warehouse, category, product))
    full_scope = not w.own and w.warehouses is None and not getattr(w, "scopes", {})
    return unfiltered and full_scope and w.cost and w.can("report.view") and w.can("cash.view")


async def _overview(w: Work, since: dt.date, until: dt.date, q: str, party, salesman, warehouse, category, product):
    if not _can_overview(w, q, party, salesman, warehouse, category, product):
        return None
    p = await reports.profit(w, since=since, until=until)
    keys = ("income", "expense", "net", "gross", "receive_discount", "pay_discount", "counted", "stock_out", "stock_in", "fix", "orders")
    out = {k: _zero(p[k]) if isinstance(p[k], Decimal) else p[k] for k in keys}
    if "purchase_difference" in p:
        out["purchase_difference"] = _zero(p["purchase_difference"])
    return out


async def _query(w: Work, since: dt.date, until: dt.date, q: str, party, salesman, warehouse, category, product, page: int, size: int) -> dict:
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    a = Args(since, until)
    where = ["d.status = 'done'", "d.type IN ('sale', 'sale_return')", "d.date BETWEEN $1 AND $2"]
    for col, val in (("d.party", party), ("d.salesman", salesman), (LINE_WAREHOUSE, warehouse), ("p.category", category), ("l.product", product)):
        if val is not None:
            where.append(f"{col} = {a(val)}")
    where += words(a, q, "p.name", "p.code", "p.pinyin", "t.name", "t.pinyin")
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if w.warehouses is not None:
        where.append(f"{LINE_WAREHOUSE} = ANY({a(w.warehouses)}::bigint[])")
    cond = " AND ".join(where)
    joins = f"FROM doc d {_LINES} JOIN product p ON p.id = l.product LEFT JOIN party t ON t.id = d.party"
    aggs = f"""count(DISTINCT d.id) FILTER (WHERE d.type = 'sale') AS sale_docs,
        count(DISTINCT d.id) FILTER (WHERE d.type = 'sale_return') AS return_docs,
        coalesce(sum(CASE WHEN d.type = 'sale' THEN l.base ELSE -l.base END), 0) AS qty,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'sale'), 0) AS sale_amount,
        coalesce(sum(l.net) FILTER (WHERE d.type = 'sale_return'), 0) AS return_amount,
        coalesce(sum(CASE WHEN d.type = 'sale' THEN l.net ELSE -l.net END), 0) AS net_amount,
        round(coalesce(sum({_LINE_DISCOUNT}) FILTER (WHERE d.type = 'sale'), 0), 2) AS sale_discount,
        round(coalesce(sum({_LINE_DISCOUNT}) FILTER (WHERE d.type = 'sale_return'), 0), 2) AS return_discount,
        coalesce(sum({_LINE_FEE}) FILTER (WHERE d.type = 'sale'), 0) AS sale_fee,
        coalesce(sum({_LINE_FEE}) FILTER (WHERE d.type = 'sale_return'), 0) AS return_fee,
        coalesce(sum(CASE WHEN d.type = 'sale' THEN l.cost ELSE -l.cost END), 0) AS cost"""
    sums = await w.db.fetchrow(f"SELECT count(DISTINCT d.date) AS count, {aggs} {joins} WHERE {cond}", *a.values)
    rows = await w.db.fetch(
        f"SELECT d.date, to_char(d.date, 'YYYY-MM-DD') AS key, {aggs} {joins} WHERE {cond} GROUP BY d.date ORDER BY d.date DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}",
        *a.values,
    )
    out = [{"key": r["key"], "date": r["date"], **_pack(r, w.cost)} for r in rows]
    return {"rows": out, "page": page, "size": size, "count": sums["count"], **_pack(sums, w.cost)}


@route(router, "GET", "/reports/sales-activity", "report.view")
async def sales_activity(
    w: Work, since: dt.date, until: dt.date, q: str = "", party: int | None = None, salesman: int | None = None,
    warehouse: int | None = None, category: int | None = None, product: int | None = None, page: Page = 1, size: Size = 50,
):
    w.need("report.view")
    data = await _query(w, since, until, q, party, salesman, warehouse, category, product, page, size)
    data["overview"] = await _overview(w, since, until, q, party, salesman, warehouse, category, product)
    return data


def _export_head(show_cost: bool) -> list[str]:
    head = ["日期", "销售笔数", "退货笔数", "数量", "销售开单金额", "退货金额", "净销售额", "实际优惠"]
    return head + (["成本", "毛利"] if show_cost else []) + ["销售其他费用", "退货其他费用", "净其他费用"]


def _export_row(label: str, row: dict, show_cost: bool) -> list:
    base = [
        label,
        row["sale_docs"],
        row["return_docs"],
        row["qty"],
        row["sale_amount"],
        row["return_amount"],
        row["net_amount"],
        row["discount"],
    ]
    return base + ([row["cost"], row["profit"]] if show_cost else []) + [row["sale_fee"], row["return_fee"], row["fee"]]


@route(
    router,
    "GET",
    "/export/sales-activity",
    "report.view",
    response_class=Response,
    responses={200: {"description": "销售经营按天明细 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_sales_activity(
    w: Work, since: dt.date, until: dt.date, q: str = "", party: int | None = None, salesman: int | None = None,
    warehouse: int | None = None, category: int | None = None, product: int | None = None,
):
    w.need("report.view")
    from . import sheets

    totals: dict | None = None

    async def read(page: int):
        nonlocal totals
        res = await _query(w, since, until, q, party, salesman, warehouse, category, product, page, 500)
        if totals is None:
            totals = res
        return res

    rows = await sheets.everything(read, MAX_EXPORT)
    overview = await _overview(w, since, until, q, party, salesman, warehouse, category, product)
    show_cost = w.cost
    body = [_export_row(r["key"], r, show_cost) for r in rows]
    if rows and totals is not None:
        body.append(_export_row("合计", totals, show_cost))
    title = w.settings.get("print_title") or w.me["tenant_name"]
    note = f"销售经营按天明细　{title}　{since} 至 {until}"
    if overview is not None:
        note += f"　期间经营概览：其他收入 {overview['income']:.2f}，费用支出 {overview['expense']:.2f}，利润 {overview['net']:.2f}"
    return await sheets.sheet("销售经营按天明细", _export_head(show_cost), body, note)
