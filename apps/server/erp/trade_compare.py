"""进销对比分析：同屏对比销售与进货的数量、退货、均价、净金额、成本与毛利。"""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter

from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .docs import DOC_HANDLERS
from .report_scope import LINE_WAREHOUSE
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")

PRICE_UNIT = Decimal("0.0001")
RATE_UNIT = Decimal("0.0001")
TYPES = ("purchase", "purchase_return", "sale", "sale_return")

BASIS = {
    "unit": "base",
    "amount": "doc_line.net",
    "cost": "doc_line.cost",
    "note": "数量按商品基本单位汇总。退货率为退货量除以原量，均价为退货前的成交额除以原量。净额已分摊整单优惠与费用，销售净额减去结转成本即为毛利。分母不大于零时显示横线。",
}

GROUPS = {
    "product": ("l.product", "max(p.name)", "max(p.code)", "max(p.spec)", "max(p.unit)"),
    "day": ("d.date", "to_char(d.date, 'YYYY-MM-DD')", "''", "''", "''"),
    "month": ("to_char(d.date, 'YYYY-MM')", "to_char(d.date, 'YYYY-MM')", "''", "''", "''"),
}


def _div(num: Decimal, den: Decimal, unit: Decimal) -> Decimal | None:
    if den <= 0:
        return None
    out = (num / den).quantize(unit, ROUND_HALF_UP)
    return ZERO if out == 0 else out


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
        "buy_qty": buy_qty,
        "buy_return_qty": buy_return_qty,
        "buy_net_qty": buy_qty - buy_return_qty,
        "buy_return_rate": _div(buy_return_qty, buy_qty, RATE_UNIT),
        "buy_gross_amount": buy_gross,
        "buy_return_amount": buy_return,
        "buy_avg_price": _div(buy_gross, buy_qty, PRICE_UNIT),
        "buy_net_amount": buy_net,
        "sale_docs": r["sale_docs"],
        "sale_qty": sale_qty,
        "sale_return_qty": sale_return_qty,
        "sale_net_qty": sale_qty - sale_return_qty,
        "sale_return_rate": _div(sale_return_qty, sale_qty, RATE_UNIT),
        "sale_gross_amount": sale_gross,
        "sale_return_amount": sale_return,
        "sale_avg_price": _div(sale_gross, sale_qty, PRICE_UNIT),
        "sale_net_amount": sale_net,
        "sale_cost": sale_cost,
        "gross_profit": gross_profit,
        "gross_margin": _div(gross_profit, sale_net, RATE_UNIT),
    }


@route(router, "GET", "/reports/compare", "report.view")
async def compare(
    w: Work,
    since: dt.date,
    until: dt.date,
    warehouse: int | None = None,
    category: int | None = None,
    q: str = "",
    group: Literal["product", "day", "month"] = "product",
    page: Page = 1,
    size: Size = 50,
):
    """进销对比分析：从统一单据明细源按同维度聚合进货与销售，避免多对多重复。"""
    w.need("sale.view", "buy.view")
    w.need_cost()

    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    key, name, code, spec, unit = GROUPS[group]
    a = Args(list(TYPES), since, until)
    where = ["d.status = 'done'", "d.type = ANY($1::text[])", "d.date BETWEEN $2 AND $3"]
    if warehouse is not None:
        where.append(f"{LINE_WAREHOUSE} = {a(warehouse)}")
    if category is not None:
        where.append(f"p.category = {a(category)}")
    where += words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if w.warehouses is not None:
        where.append(f"{LINE_WAREHOUSE} = ANY({a(w.warehouses)}::bigint[])")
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
    join = "FROM doc d JOIN doc_line l ON l.doc = d.id JOIN product p ON p.id = l.product"

    sums = await w.db.fetchrow(f"SELECT count(DISTINCT {key}) AS count, {aggs} {join} WHERE {cond}", *a.values)
    inner = f"SELECT {key} AS key, {name} AS name, {code} AS code, {spec} AS spec, {unit} AS unit, {aggs} {join} WHERE {cond} GROUP BY {key}"
    order = (
        "key DESC"
        if group in ("day", "month")
        else "abs(sale_gross_amount - sale_return_amount) + abs(buy_gross_amount - buy_return_amount) DESC, abs(sale_gross_amount) + abs(buy_gross_amount) DESC, key ASC"
    )
    rows = await w.db.fetch(
        f"SELECT * FROM ({inner}) t ORDER BY {order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}",
        *a.values,
    )
    out = [{"key": r["key"], "name": r["name"], "code": r["code"], "spec": r["spec"], "unit": r["unit"], **_metrics(r)} for r in rows]
    return {"rows": out, "totals": _metrics(sums), "basis": BASIS, "page": page, "size": size, "count": sums["count"], "group": group}
