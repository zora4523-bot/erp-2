"""经营利润来源明细下钻：按利润项目回查可核对的原单或库存流水，严格沿用 reports.profit 口径与跨模块权限。"""
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from typing import Annotated

from fastapi import APIRouter, Query

from .auth import route
from .catalog import Page, Size
from .db import Args, Work
from .report_scope import DOC_MAKER, SALES_STAFF
from .rules import CASHES, DOCS, STOCK_IN_REASONS, STOCK_OUT_REASONS, ZERO, Stop

router = APIRouter(prefix="/api")


@dataclass(frozen=True)
class PartSpec:
    title: str
    source_kind: str              # "doc" | "cash" | "stock_move"
    sign: int                     # 1 加项, -1 减项, 0 双向
    direction: str                # "加项" | "减项" | "双向"
    perms: tuple[str, ...]        # 除 report.view + 成本 + 全范围 外还需的来源业务权限
    has_qty: bool
    note: str


PARTS: dict[str, PartSpec] = {
    "sale": PartSpec("销售额", "doc", 1, "加项", ("sale.view",), True, "已审核销售单合计，增加利润"),
    "sale_return": PartSpec("销售退货", "doc", -1, "减项", ("sale.view",), True, "已审核销售退货单合计，冲减销售收入与利润"),
    "revenue": PartSpec("销售净额", "doc", 0, "双向", ("sale.view",), True, "已审核销售单减去销售退货单净额"),
    "cost": PartSpec("卖出商品的成本", "doc", -1, "减项", ("sale.view",), True, "销售结转成本减利，销售退货冲回成本增利"),
    "income": PartSpec("其他收入", "cash", 1, "加项", ("cash.view",), False, "已生效其他收入单合计，增加利润"),
    "expense": PartSpec("费用支出", "cash", -1, "减项", ("cash.view",), False, "已生效费用支出单合计，减少利润"),
    "receive_discount": PartSpec("收款时少收的优惠", "cash", -1, "减项", ("cash.view",), False, "收款单优惠抹零合计，减少利润"),
    "pay_discount": PartSpec("付款时供应商给的优惠", "cash", 1, "加项", ("cash.view",), False, "付款单供应商优惠合计，增加利润"),
    "purchase_difference": PartSpec("进货退货差额", "doc", -1, "双向", ("buy.view",), True, "进货退货成本与退款之差，损失减利、溢价增利"),
    "counted": PartSpec("盘点盈亏", "stock_move", 0, "双向", ("stock.view",), True, "盘点流水净额，盘盈增利、盘亏减利"),
    "stock_out": PartSpec("报损、赠送、自用等出库", "stock_move", -1, "减项", ("stock.view",), True, "其他出库流水成本合计，减少利润"),
    "stock_in": PartSpec("其他入库", "stock_move", 1, "加项", ("stock.view",), True, "非期初其他入库流水成本合计，增加利润"),
    "fix": PartSpec("成本尾差", "stock_move", 0, "双向", ("stock.view", "sale.view", "buy.view"), False, "成本尾差调整流水，调增增利、调减减利"),
}

TICKET_NAMES = {"sale": "零售小票", "sale_return": "零售退货", "exchange": "积分兑换"}
STATUS_TAGS = {"draft": "草稿", "void": "已作废"}


def _num(x: Decimal | None) -> Decimal | None:
    if x is None:
        return None
    return ZERO if x == 0 else x


def _zero_safe(x: Decimal) -> Decimal:
    return ZERO if x == 0 else x


def _neg(x: Decimal) -> Decimal:
    return ZERO if x == 0 else -x


def _sign(x: Decimal) -> int:
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def _gate(w: Work, part: str) -> PartSpec:
    """入口显式核对报表、成本、全企业范围及对应来源业务权限；跨模块项目缺任一权即拒绝。"""
    w.need("report.view")
    w.need_cost()
    if (
        w.own
        or w.warehouses is not None
        or getattr(w, "stock_warehouses", None) is not None
        or getattr(w, "funds", None) is not None
        or bool(getattr(w, "scopes", {}))
    ):
        raise Stop(403, "这张表看的是整个企业，你的范围只有一部分")
    spec = PARTS.get(part)
    if spec is None:
        raise Stop(422, "不支持查看这个利润项目的明细")
    w.need(*spec.perms)
    return spec


def _doc_brief(brief: str, lines: int) -> str:
    if not brief:
        return ""
    return f"{brief} 等 {lines} 种" if lines > 3 else brief


def _pack(
    part: str,
    spec: PartSpec,
    since: dt.date,
    until: dt.date,
    page: int,
    size: int,
    *,
    count: int,
    amount: Decimal,
    impact: Decimal,
    qty: Decimal | None,
    rows: list[dict],
    item: str | None = None,
    item_id: int | None = None,
    item_matched: bool = True,
    items: list[dict] | None = None,
) -> dict:
    page_amount = _zero_safe(sum((r["amount"] for r in rows), ZERO))
    page_impact = _zero_safe(sum((r["impact"] for r in rows), ZERO))
    page_qty = _zero_safe(sum((r["qty"] for r in rows if r["qty"] is not None), ZERO)) if spec.has_qty else None
    out = {
        "part": part,
        "title": spec.title,
        "since": since,
        "until": until,
        "item": item,
        "item_id": item_id,
        "item_matched": item_matched,
        "source_kind": spec.source_kind,
        "sign": spec.sign,
        "direction": spec.direction,
        "note": spec.note,
        "page": page,
        "size": size,
        "count": count,
        "qty": _num(qty) if spec.has_qty else None,
        "amount": _zero_safe(amount),
        "impact": _zero_safe(impact),
        "page_qty": page_qty,
        "page_amount": page_amount,
        "page_impact": page_impact,
        "rows": rows,
    }
    if items is not None:
        out["items"] = items
    return out


async def _query_docs(w: Work, part: str, spec: PartSpec, since: dt.date, until: dt.date, page: int, size: int) -> dict:
    a = Args(since, until)
    where = ["d.status = 'done'", "d.date BETWEEN $1 AND $2"]
    if part == "sale":
        where.append("d.type = 'sale'")
        qty_expr, amt_expr, imp_expr = "coalesce(x.qty, 0)", "d.total", "d.total"
    elif part == "sale_return":
        where.append("d.type = 'sale_return'")
        qty_expr, amt_expr, imp_expr = "coalesce(x.qty, 0)", "d.total", "-d.total"
    elif part == "revenue":
        where.append("d.type IN ('sale', 'sale_return')")
        qty_expr = "CASE d.type WHEN 'sale' THEN coalesce(x.qty, 0) ELSE -coalesce(x.qty, 0) END"
        amt_expr = "CASE d.type WHEN 'sale' THEN d.total ELSE -d.total END"
        imp_expr = amt_expr
    elif part == "cost":
        where.append("d.type IN ('sale', 'sale_return')")
        qty_expr = "CASE d.type WHEN 'sale' THEN coalesce(x.qty, 0) ELSE -coalesce(x.qty, 0) END"
        amt_expr = "CASE d.type WHEN 'sale' THEN d.cost ELSE -d.cost END"
        imp_expr = "CASE d.type WHEN 'sale' THEN -d.cost ELSE d.cost END"
    else:  # purchase_difference
        where.append("d.type = 'purchase_return'")
        where.append("d.cost <> d.total")
        qty_expr, amt_expr, imp_expr = "coalesce(x.qty, 0)", "d.cost - d.total", "d.total - d.cost"

    cond = " AND ".join(where)
    sums = await w.db.fetchrow(
        f"""SELECT
                count(*) AS count,
                coalesce(sum({qty_expr}), 0) AS qty,
                coalesce(sum({amt_expr}), 0) AS amount,
                coalesce(sum({imp_expr}), 0) AS impact
            FROM doc d
            LEFT JOIN LATERAL (
                SELECT coalesce(sum(l.base), 0) AS qty
                FROM doc_line l
                WHERE l.doc = d.id
            ) x ON true
            WHERE {cond}""",
        *a.values,
    )

    lim, off = a(size), a((page - 1) * size)
    raw = await w.db.fetch(
        f"""SELECT
                d.id, d.type, d.no, d.date, d.status, d.party, d.warehouse, d.reason, d.note,
                d.total, d.cost,
                rt.kind AS ticket_kind,
                p.name AS party_name,
                wh.name AS warehouse_name,
                mk.name AS maker_name,
                coalesce(x.qty, 0) AS line_qty,
                coalesce(x.lines, 0) AS lines,
                coalesce(x.brief, '') AS brief,
                coalesce(x.unit, '') AS unit
            FROM (
                SELECT d.id
                FROM doc d
                WHERE {cond}
                ORDER BY d.date DESC, d.id DESC
                LIMIT {lim} OFFSET {off}
            ) pick
            JOIN doc d ON d.id = pick.id
            LEFT JOIN retail_ticket rt ON rt.doc = d.id
            LEFT JOIN party p ON p.id = d.party
            LEFT JOIN warehouse wh ON wh.id = d.warehouse
            LEFT JOIN {SALES_STAFF} mk ON mk.account = {DOC_MAKER}
            LEFT JOIN LATERAL (
                SELECT
                    coalesce(sum(l.base), 0) AS qty,
                    count(*) AS lines,
                    string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) AS brief,
                    CASE WHEN count(DISTINCT pr.unit) = 1 THEN min(pr.unit) ELSE '' END AS unit
                FROM doc_line l
                JOIN product pr ON pr.id = l.product
                WHERE l.doc = d.id
            ) x ON true
            ORDER BY d.date DESC, d.id DESC""",
        *a.values,
    )

    out_rows: list[dict] = []
    for r in raw:
        dtype = r["type"]
        type_name = TICKET_NAMES.get(r["ticket_kind"], DOCS[dtype].name)
        lqty = r["line_qty"]
        base_amt: Decimal | None = None
        extra_amt: Decimal | None = None

        if part == "sale":
            qty_val, amt_val, imp_val, direction = _zero_safe(lqty), _zero_safe(r["total"]), _zero_safe(r["total"]), "加项"
        elif part == "sale_return":
            qty_val, amt_val, imp_val, direction = _zero_safe(lqty), _zero_safe(r["total"]), _neg(r["total"]), "减项"
        elif part == "revenue":
            if dtype == "sale":
                qty_val, amt_val, imp_val, direction = _zero_safe(lqty), _zero_safe(r["total"]), _zero_safe(r["total"]), "加项"
            else:
                qty_val, amt_val, imp_val, direction = _neg(lqty), _neg(r["total"]), _neg(r["total"]), "减项"
        elif part == "cost":
            if dtype == "sale":
                qty_val, amt_val, imp_val, direction = _zero_safe(lqty), _zero_safe(r["cost"]), _neg(r["cost"]), "减项"
                base_amt = _zero_safe(r["total"])
            else:
                qty_val, amt_val, imp_val, direction = _neg(lqty), _neg(r["cost"]), _zero_safe(r["cost"]), "冲回"
                base_amt = _neg(r["total"])
        else:  # purchase_difference
            qty_val = _zero_safe(lqty)
            amt_val = _zero_safe(r["cost"] - r["total"])
            imp_val = _zero_safe(r["total"] - r["cost"])
            direction = "加项" if imp_val > 0 else "减项" if imp_val < 0 else "持平"
            base_amt = _zero_safe(r["total"])
            extra_amt = _zero_safe(r["cost"])

        out_rows.append({
            "id": r["id"],
            "date": r["date"],
            "source": "doc",
            "doc": r["id"],
            "cash": None,
            "move_id": None,
            "no": r["no"],
            "type": r["ticket_kind"] or dtype,
            "type_name": type_name,
            "status": r["status"],
            "party": r["party"],
            "party_name": r["party_name"],
            "item_id": None,
            "item_name": None,
            "warehouse": r["warehouse"],
            "warehouse_name": r["warehouse_name"],
            "product": None,
            "product_name": None,
            "product_code": None,
            "spec": None,
            "unit": r["unit"],
            "brief": _doc_brief(r["brief"], r["lines"]),
            "funds": None,
            "maker_name": r["maker_name"],
            "note": r["note"],
            "qty": qty_val,
            "base_amount": base_amt,
            "extra_amount": extra_amt,
            "amount": amt_val,
            "impact": imp_val,
            "sign": _sign(imp_val),
            "direction": direction,
        })

    return _pack(
        part,
        spec,
        since,
        until,
        page,
        size,
        count=sums["count"],
        amount=sums["amount"],
        impact=sums["impact"],
        qty=sums["qty"],
        rows=out_rows,
    )


async def _query_cash(
    w: Work,
    part: str,
    spec: PartSpec,
    since: dt.date,
    until: dt.date,
    item: str | None,
    page: int,
    size: int,
) -> dict:
    is_ie = part in ("income", "expense")
    cash_type = part if is_ie else ("receive" if part == "receive_discount" else "pay")

    item_list: list[dict] | None = None
    matched_id: int | None = None
    matched_name: str | None = None
    item_matched = True

    if is_ie:
        item_rows = await w.db.fetch(
            """SELECT i.id, i.name, count(*) AS count, coalesce(sum(c.amount), 0) AS amount
               FROM cash c
               JOIN cash_item i ON i.id = c.item
               WHERE c.status = 'done' AND c.type = $1 AND c.date BETWEEN $2 AND $3
               GROUP BY i.id, i.name
               ORDER BY amount DESC, i.id ASC""",
            cash_type,
            since,
            until,
        )
        item_list = [
            {
                "id": r["id"],
                "name": r["name"],
                "count": r["count"],
                "amount": _zero_safe(r["amount"]),
                "impact": _zero_safe(r["amount"]) if part == "income" else _neg(r["amount"]),
            }
            for r in item_rows
        ]
        if item is not None and item != "":
            found = await w.db.fetchrow(
                "SELECT id, name FROM cash_item WHERE kind = $1 AND name = $2",
                cash_type,
                item,
            )
            if found is None and item.isascii() and item.isdigit():
                num = int(item)
                if 0 < num < 2**63:
                    found = await w.db.fetchrow(
                        "SELECT id, name FROM cash_item WHERE kind = $1 AND id = $2",
                        cash_type,
                        num,
                    )
            if found is None:
                return _pack(
                    part,
                    spec,
                    since,
                    until,
                    page,
                    size,
                    count=0,
                    amount=ZERO,
                    impact=ZERO,
                    qty=None,
                    rows=[],
                    item=None,
                    item_id=None,
                    item_matched=False,
                    items=item_list,
                )
            matched_id, matched_name = found["id"], found["name"]

    a = Args(cash_type, since, until)
    where = ["c.status = 'done'", "c.type = $1", "c.date BETWEEN $2 AND $3"]
    if matched_id is not None:
        where.append(f"c.item = {a(matched_id)}")
    if not is_ie:
        where.append("c.discount <> 0")
    cond = " AND ".join(where)

    val_col = "c.amount" if is_ie else "c.discount"
    sums = await w.db.fetchrow(
        f"SELECT count(*) AS count, coalesce(sum({val_col}), 0) AS amount FROM cash c WHERE {cond}",
        *a.values,
    )
    total_amt = _zero_safe(sums["amount"])
    total_imp = total_amt if spec.sign > 0 else _neg(total_amt)

    lim, off = a(size), a((page - 1) * size)
    raw = await w.db.fetch(
        f"""SELECT
                c.id, c.type, c.no, c.date, c.status, c.party, c.item, c.amount, c.discount, c.note,
                p.name AS party_name,
                i.name AS item_name,
                mk.name AS maker_name,
                coalesce((
                    SELECT string_agg(f.name, '、' ORDER BY x.amount)
                    FROM cash_fund x
                    JOIN fund f ON f.id = x.fund
                    WHERE x.cash = c.id
                ), '') AS funds
            FROM cash c
            LEFT JOIN party p ON p.id = c.party
            LEFT JOIN cash_item i ON i.id = c.item
            LEFT JOIN member mk ON mk.account = c.maker
            WHERE {cond}
            ORDER BY c.date DESC, c.id DESC
            LIMIT {lim} OFFSET {off}""",
        *a.values,
    )

    out_rows: list[dict] = []
    for r in raw:
        amt_val = _zero_safe(r["amount"] if is_ie else r["discount"])
        imp_val = amt_val if spec.sign > 0 else _neg(amt_val)
        out_rows.append({
            "id": r["id"],
            "date": r["date"],
            "source": "cash",
            "doc": None,
            "cash": r["id"],
            "move_id": None,
            "no": r["no"],
            "type": r["type"],
            "type_name": CASHES[r["type"]].name,
            "status": r["status"],
            "party": r["party"],
            "party_name": r["party_name"],
            "item_id": r["item"],
            "item_name": r["item_name"],
            "warehouse": None,
            "warehouse_name": None,
            "product": None,
            "product_name": None,
            "product_code": None,
            "spec": None,
            "unit": "",
            "brief": r["item_name"] or r["party_name"] or r["funds"],
            "funds": r["funds"],
            "maker_name": r["maker_name"],
            "note": r["note"],
            "qty": None,
            "base_amount": None if is_ie else _zero_safe(r["amount"]),
            "extra_amount": None,
            "amount": amt_val,
            "impact": imp_val,
            "sign": _sign(imp_val),
            "direction": spec.direction,
        })

    return _pack(
        part,
        spec,
        since,
        until,
        page,
        size,
        count=sums["count"],
        amount=total_amt,
        impact=total_imp,
        qty=None,
        rows=out_rows,
        item=matched_name,
        item_id=matched_id,
        item_matched=item_matched,
        items=item_list,
    )


async def _query_moves(w: Work, part: str, spec: PartSpec, since: dt.date, until: dt.date, page: int, size: int) -> dict:
    a = Args(since, until)
    if part == "counted":
        cte = """WITH grp AS (
            SELECT
                m.date, m.doc, m.product, m.warehouse,
                max(m.id) AS move_id,
                sum(m.qty) AS qty,
                sum(m.cost) AS amount,
                sum(m.cost) AS impact,
                bool_or(m.undo) AS has_undo
            FROM stock_move m
            WHERE m.kind = 'count' AND m.date BETWEEN $1 AND $2
            GROUP BY m.date, m.doc, m.product, m.warehouse
            HAVING sum(m.cost) <> 0 OR sum(m.qty) <> 0
        )"""
    elif part == "stock_out":
        cte = """WITH grp AS (
            SELECT
                m.date, m.doc, m.product, m.warehouse,
                max(m.id) AS move_id,
                -sum(m.qty) AS qty,
                -sum(m.cost) AS amount,
                sum(m.cost) AS impact,
                bool_or(m.undo) AS has_undo
            FROM stock_move m
            WHERE m.kind = 'stock_out' AND m.date BETWEEN $1 AND $2
            GROUP BY m.date, m.doc, m.product, m.warehouse
            HAVING sum(m.cost) <> 0 OR sum(m.qty) <> 0
        )"""
    elif part == "stock_in":
        cte = """WITH grp AS (
            SELECT
                m.date, m.doc, m.product, m.warehouse,
                max(m.id) AS move_id,
                sum(m.qty) AS qty,
                sum(m.cost) AS amount,
                sum(m.cost) AS impact,
                bool_or(m.undo) AS has_undo
            FROM stock_move m
            LEFT JOIN doc d ON d.id = m.doc
            WHERE m.kind = 'stock_in' AND d.reason <> 'opening' AND m.date BETWEEN $1 AND $2
            GROUP BY m.date, m.doc, m.product, m.warehouse
            HAVING sum(m.cost) <> 0 OR sum(m.qty) <> 0
        )"""
    else:  # fix
        cte = """WITH grp AS (
            SELECT
                m.date, m.doc, m.product, NULL::bigint AS warehouse,
                max(m.id) AS move_id,
                0::numeric(40,6) AS qty,
                sum(m.cost) AS amount,
                sum(m.cost) AS impact,
                bool_or(m.undo) AS has_undo
            FROM stock_move m
            WHERE m.kind = 'fix' AND m.date BETWEEN $1 AND $2
            GROUP BY m.date, m.doc, m.product
            HAVING sum(m.cost) <> 0
        )"""

    sums = await w.db.fetchrow(
        f"""{cte}
        SELECT
            count(*) AS count,
            coalesce(sum(qty), 0) AS qty,
            coalesce(sum(amount), 0) AS amount,
            coalesce(sum(impact), 0) AS impact
        FROM grp""",
        *a.values,
    )

    lim, off = a(size), a((page - 1) * size)
    raw = await w.db.fetch(
        f"""{cte}
        SELECT
            g.move_id, g.date, g.doc, g.product, g.warehouse, g.qty, g.amount, g.impact, g.has_undo,
            d.no, d.type AS doc_type, d.status AS doc_status, d.party AS doc_party,
            d.warehouse AS doc_warehouse, d.reason, d.note,
            rt.kind AS ticket_kind, rt.party AS ticket_party,
            dp.name AS doc_party_name,
            tp.name AS ticket_party_name,
            pr.code AS product_code, pr.name AS product_name, pr.spec, pr.unit,
            wh.name AS warehouse_name,
            dwh.name AS doc_warehouse_name,
            mk.name AS maker_name
        FROM grp g
        LEFT JOIN doc d ON d.id = g.doc
        LEFT JOIN retail_ticket rt ON rt.doc = g.doc
        LEFT JOIN party dp ON dp.id = d.party
        LEFT JOIN party tp ON tp.id = rt.party
        JOIN product pr ON pr.id = g.product
        LEFT JOIN warehouse wh ON wh.id = g.warehouse
        LEFT JOIN warehouse dwh ON dwh.id = d.warehouse
        LEFT JOIN {SALES_STAFF} mk ON mk.account = {DOC_MAKER}
        ORDER BY g.date DESC, g.move_id DESC
        LIMIT {lim} OFFSET {off}""",
        *a.values,
    )

    can_sale = w.can("sale.view")
    out_rows: list[dict] = []
    for r in raw:
        amt_val = _zero_safe(r["amount"])
        imp_val = _zero_safe(r["impact"])
        qty_val = _zero_safe(r["qty"]) if spec.has_qty else None
        party_id = r["doc_party"]
        party_name = r["doc_party_name"]
        wh_id = r["warehouse"] if r["warehouse"] is not None else r["doc_warehouse"]
        wh_name = r["warehouse_name"] or r["doc_warehouse_name"]
        doc_status = r["doc_status"] or "done"

        if part == "counted":
            type_code = "count"
            type_name = DOCS["count"].name
            if imp_val > 0 or (imp_val == 0 and (qty_val or ZERO) > 0):
                direction = "盘盈"
            elif imp_val < 0 or (imp_val == 0 and (qty_val or ZERO) < 0):
                direction = "盘亏"
            else:
                direction = "持平"
            brief = r["product_name"]
        elif part == "stock_out":
            if r["ticket_kind"] == "exchange" and can_sale:
                type_code, type_name = "exchange", TICKET_NAMES["exchange"]
                party_id, party_name = r["ticket_party"], r["ticket_party_name"]
            else:
                type_code = "stock_out"
                type_name = STOCK_OUT_REASONS.get(r["reason"] or "", DOCS["stock_out"].name)
                party_id, party_name = None, None
            direction = "减项"
            brief = r["product_name"]
        elif part == "stock_in":
            type_code = "stock_in"
            type_name = STOCK_IN_REASONS.get(r["reason"] or "", DOCS["stock_in"].name)
            direction = "加项"
            brief = r["product_name"]
        else:  # fix
            dtype = r["doc_type"]
            if r["ticket_kind"] in TICKET_NAMES:
                base_label = TICKET_NAMES[r["ticket_kind"]]
            elif dtype in DOCS:
                base_label = DOCS[dtype].name
            else:
                base_label = "成本尾差"
            if r["ticket_kind"] == "exchange":
                party_id, party_name = r["ticket_party"], r["ticket_party_name"]
            tag = STATUS_TAGS.get(doc_status)
            type_code = dtype or "fix"
            type_name = f"{base_label}（{tag}）" if tag else base_label
            direction = "调增" if imp_val > 0 else "调减" if imp_val < 0 else "持平"
            brief = f"{r['product_name']} · 冲回尾差" if r["has_undo"] else r["product_name"]

        out_rows.append({
            "id": r["move_id"],
            "date": r["date"],
            "source": "stock_move",
            "doc": r["doc"],
            "cash": None,
            "move_id": r["move_id"],
            "no": r["no"] or "",
            "type": type_code,
            "type_name": type_name,
            "status": doc_status,
            "party": party_id,
            "party_name": party_name,
            "item_id": None,
            "item_name": None,
            "warehouse": wh_id,
            "warehouse_name": wh_name,
            "product": r["product"],
            "product_name": r["product_name"],
            "product_code": r["product_code"],
            "spec": r["spec"],
            "unit": r["unit"],
            "brief": brief,
            "funds": None,
            "maker_name": r["maker_name"],
            "note": r["note"] or "",
            "qty": qty_val,
            "base_amount": None,
            "extra_amount": None,
            "amount": amt_val,
            "impact": imp_val,
            "sign": _sign(imp_val),
            "direction": direction,
        })

    return _pack(
        part,
        spec,
        since,
        until,
        page,
        size,
        count=sums["count"],
        amount=sums["amount"],
        impact=sums["impact"],
        qty=sums["qty"] if spec.has_qty else None,
        rows=out_rows,
    )


@route(router, "GET", "/reports/profit/sources", "report.view")
async def profit_sources(
    w: Work,
    since: dt.date,
    until: dt.date,
    part: str,
    item: Annotated[str | None, Query(max_length=40)] = None,
    page: Page = 1,
    size: Size = 50,
):
    """按经营利润项目下钻可核对的原单或库存流水，只读不改账。"""
    spec = _gate(w, part)
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    if item and part not in ("income", "expense"):
        raise Stop(422, "只有其他收入和费用支出支持按收支项目查询")
    if spec.source_kind == "doc":
        return await _query_docs(w, part, spec, since, until, page, size)
    if spec.source_kind == "cash":
        return await _query_cash(w, part, spec, since, until, item, page, size)
    return await _query_moves(w, part, spec, since, until, page, size)
