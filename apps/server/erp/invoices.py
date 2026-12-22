"""销售与采购发票登记台账（仅企业内部业务登记，不接税务服务，不动库存/资金/往来账）。

加锁顺序与 engine.py 保持严格一致：往来单位（party, ORDER BY id）→ 单据（doc, ORDER BY id）→ 发票（invoice, ORDER BY id）。
所有修改均使用 FOR NO KEY UPDATE，避免与开单/审核/核销互相阻塞或死锁。
"""
import datetime as dt
import hashlib
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import engine
from .auth import route
from .catalog import Page, Size, initials, party_mine, words
from .db import Args, Work
from .docs import DOC_HANDLERS, Key, Money, mine as mine_doc
from .report_scope import DOC_MAKER, LINE_WAREHOUSE, MEMBERS, SALES_STAFF, person_filter
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")

Side = Literal["sales", "purchases"]
SIDES: dict[str, tuple[str, str, str, str, str, str]] = {
    "sales": ("sale", "sale_return", "customer", "sale.view", "销售单", "销售发票"),
    "purchases": ("purchase", "purchase_return", "supplier", "buy.view", "进货单", "进货发票"),
}
PAY_CASH: dict[str, tuple[str, str, str]] = {
    "sales": ("receive", "pre_in", "refund"),
    "purchases": ("pay", "pre_out", "pay_back"),
}


def _check_dates(since: dt.date | None, until: dt.date | None) -> None:
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")


def _visible_funds(w: Work) -> list[int] | None:
    return w.scopes.get("funds", w.scopes.get("fund"))


def _company_title(w: Work) -> str:
    return (w.settings.get("print_title") or "").strip() or w.me["tenant_name"]


def _company_matches(w: Work, q: str) -> bool:
    raw = [x for x in (_company_title(w), w.me.get("tenant_name") or "") if x]
    terms = [x.lower() for x in raw] + [initials(x).lower() for x in raw]
    return all(any(tok.lower() in t for t in terms) for tok in q.split()[:5])


def gate(w: Work, side: str, *, write: bool = False):
    if side not in SIDES:
        raise Stop(422, "发票方向不对")
    info = SIDES[side]
    w.need("cash.view", info[3])
    if side == "purchases":
        w.need_cost()
    if write:
        w.need("cash.edit")
    return info


# ---------- 原单保护 ----------

async def active_invoices_for_doc(w: Work, doc_id: int) -> list[dict]:
    """查询某张原单下当前有效的发票登记（不含已撤销记录）。"""
    rows = await w.db.fetch(
        """SELECT inv.id, inv.side, inv.no, inv.date, x.amount
           FROM invoice_doc x
           JOIN invoice inv ON inv.id = x.invoice
           WHERE x.doc = $1 AND inv.status = 'done'
           ORDER BY inv.date, inv.id""",
        doc_id,
    )
    return [dict(r) for r in rows]


async def ensure_doc_not_invoiced(w: Work, doc_id: int, *, action: str = "反审核或作废") -> None:
    """反审核和作废共用此检查，调用前已按往来单位、原单的顺序加锁。"""
    rows = await active_invoices_for_doc(w, doc_id)
    if not rows:
        return
    if not w.full:
        raise Stop(409, f"这张单已有有效发票登记，请先撤销发票后再{action}", code="invoiced")
    nos = "、".join(r["no"] for r in rows[:3]) + (f" 等 {len(rows)} 张" if len(rows) > 3 else "")
    raise Stop(409, f"这张单已有有效发票登记（{nos}），请先撤销发票后再{action}", code="invoiced", invoices=[r["no"] for r in rows[:5]])


# ---------- 范围条件与公共查询 ----------

def _whole_doc(whs: str, alias: str = "d") -> str:
    """发票登记以整张货单为单位，分行选仓时不能只检查表头。"""
    line_wh = LINE_WAREHOUSE.replace("d.", f"{alias}.")
    return (f"{alias}.warehouse = ANY({whs}::bigint[]) AND NOT EXISTS "
            f"(SELECT 1 FROM doc_line l WHERE l.doc={alias}.id AND NOT ({line_wh} = ANY({whs}::bigint[])))")


def _doc_scope(w: Work, a: Args, side: str, alias: str = "d") -> list[str]:
    conds = []
    if w.warehouses is not None:
        conds.append(_whole_doc(a(w.warehouses), alias))
    if w.own:
        me = a(w.account)
        handlers = DOC_HANDLERS.replace("d.", f"{alias}.")
        conds.append(f"{me} IN ({handlers})")
        if side == "sales":
            conds.append(f"(p.salesman IS NULL OR p.salesman = {me})")
    return conds


def _invoice_scope(w: Work, a: Args, side: str) -> list[str]:
    allowed = " AND ".join(_doc_scope(w, a, side)) or "true"
    return ["EXISTS (SELECT 1 FROM invoice_doc x WHERE x.invoice = inv.id)",
            "NOT EXISTS (SELECT 1 FROM invoice_doc x LEFT JOIN doc d ON d.id = x.doc "
            f"WHERE x.invoice = inv.id AND (d.id IS NULL OR ({allowed}) IS NOT TRUE))"]


async def _visible(w: Work, ref: int, side: str) -> bool:
    a = Args(ref)
    where = " AND ".join(_invoice_scope(w, a, side))
    return bool(await w.db.fetchval(f"SELECT 1 FROM invoice inv JOIN party p ON p.id=inv.party WHERE inv.id=$1 AND {where}", *a.values))


def _doc_state(row) -> str:
    if row["over_invoiced"] > 0:
        return "over"
    if row["invoiceable"] == 0 and row["invoiced"] == 0:
        return "zero"
    if row["pending"] == 0:
        return "done"
    if row["invoiced"] > 0:
        return "part"
    return "open"


def _token_product_cond(like: str) -> str:
    return (
        f"(l.name ILIKE {like} OR g.name ILIKE {like} OR l.spec ILIKE {like} OR g.spec ILIKE {like}"
        f" OR g.code ILIKE {like} OR g.barcode ILIKE {like} OR g.pinyin ILIKE {like}"
        f" OR EXISTS (SELECT 1 FROM product_unit u WHERE u.product = l.product AND u.barcode ILIKE {like}))"
    )


def _line_product_cond(a: Args, q: str, alias: str = "d") -> str:
    checks = [_token_product_cond(a(f"%{tok}%")) for tok in q.split()[:5]]
    return (
        f"EXISTS (SELECT 1 FROM doc_line l JOIN product g ON g.id = l.product "
        f"WHERE l.doc = {alias}.id AND {' AND '.join(checks)})"
    )


def _fund_filter_cond(w: Work, a: Args, fund: int, cash_type: str, alias: str = "d") -> str:
    vis = _visible_funds(w)
    if vis is not None and fund not in vis:
        return "false"
    return (
        f"EXISTS (SELECT 1 FROM alloc al JOIN cash c ON c.id = al.cash "
        f"JOIN cash_fund cf ON cf.cash = c.id "
        f"WHERE al.doc = {alias}.id AND c.status = 'done' AND c.type = {a(cash_type)} "
        f"AND cf.fund = {a(fund)})"
    )


def _doc_funds_sql(w: Work, a: Args, cash_type: str, alias: str = "d") -> str:
    vis = _visible_funds(w)
    vis_cond = f" AND f.id = ANY({a(vis)}::bigint[])" if vis is not None else ""
    return (
        f"(SELECT coalesce(json_agg(json_build_object('id', f.id, 'name', f.name) "
        f"ORDER BY f.is_default DESC, f.id), '[]') "
        f"FROM fund f "
        f"WHERE EXISTS ("
        f"SELECT 1 FROM alloc al JOIN cash c ON c.id = al.cash "
        f"JOIN cash_fund cf ON cf.cash = c.id "
        f"WHERE al.doc = {alias}.id AND c.status = 'done' AND c.type = {a(cash_type)} AND cf.fund = f.id"
        f"){vis_cond})"
    )


def _doc_paid_amount_sql(a: Args, pay_type: str, pre_type: str, alias: str = "d") -> str:
    # 先按同一收付款单的全部正向核销行分摊，再用相邻累计值之差取本单的份额。
    # 这样按原单筛选不会改变尾差归属，三张单合收 299.99 也不会被逐行舍入成 300。
    pt, prt = a(pay_type), a(pre_type)
    return f"""coalesce((
        SELECT sum(CASE
            WHEN c.type = {pt} AND c.amount > 0 THEN
                round((ct.prior + al.amount) * c.amount / greatest(c.amount + c.discount, ct.pos_total), 2)
              - round(ct.prior * c.amount / greatest(c.amount + c.discount, ct.pos_total), 2)
            WHEN c.type = {prt} AND c.amount > 0 THEN al.amount
            ELSE 0 END)
        FROM alloc al
        JOIN cash c ON c.id = al.cash
        LEFT JOIN LATERAL (
            SELECT sum(a2.amount) AS pos_total,
                   coalesce(sum(a2.amount) FILTER (WHERE a2.doc < al.doc), 0) AS prior
            FROM alloc a2 JOIN doc d2 ON d2.id = a2.doc
            WHERE a2.cash = al.cash AND d2.type NOT IN ('sale_return', 'purchase_return')
        ) ct ON c.type = {pt}
        WHERE al.doc = {alias}.id AND c.status = 'done'
    ), 0)"""


def _doc_filter_conds(
    w: Work,
    a: Args,
    side: str,
    cash_type: str,
    *,
    alias: str = "d",
    q: str = "",
    product_q: str = "",
    product: int | None = None,
    doc_no: str = "",
    note: str = "",
    maker: int | None = None,
    fund: int | None = None,
    party: int | None = None,
    warehouse: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> list[str]:
    conds = list(_doc_scope(w, a, side, alias))
    if party is not None:
        conds.append(f"{alias}.party = {a(party)}")
    if warehouse is not None:
        conds.append(f"{alias}.warehouse = {a(warehouse)}")
    if since:
        conds.append(f"{alias}.date >= {a(since)}")
    if until:
        conds.append(f"{alias}.date <= {a(until)}")
    if maker is not None:
        doc_maker = DOC_MAKER.replace("d.", f"{alias}.")
        conds.append(person_filter(a, doc_maker, maker))
    if doc_no.strip():
        conds += words(a, doc_no, f"{alias}.no")
    if note.strip():
        conds += words(a, note, f"{alias}.note")
    if product is not None:
        conds.append(f"EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = {alias}.id AND l.product = {a(product)})")
    if product_q.strip():
        conds.append(_line_product_cond(a, product_q, alias))
    if fund is not None:
        conds.append(_fund_filter_cond(w, a, fund, cash_type, alias))
    if q.strip():
        for tok in q.split()[:5]:
            like = a(f"%{tok}%")
            conds.append(
                f"({alias}.no ILIKE {like} OR {alias}.note ILIKE {like}"
                f" OR p.name ILIKE {like} OR p.pinyin ILIKE {like} OR p.contact ILIKE {like} OR p.phone ILIKE {like}"
                f" OR EXISTS (SELECT 1 FROM doc_line l JOIN product g ON g.id = l.product"
                f" WHERE l.doc = {alias}.id AND {_token_product_cond(like)}))"
            )
    return conds


def _doc_cte(
    w: Work,
    a: Args,
    side: str,
    *,
    q: str = "",
    product_q: str = "",
    product: int | None = None,
    doc_no: str = "",
    note: str = "",
    maker: int | None = None,
    fund: int | None = None,
    party: int | None = None,
    warehouse: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> str:
    pay_type, pre_type, _ = PAY_CASH[side]
    where = [
        "d.type = $1",
        "d.status = 'done'",
        *_doc_filter_conds(
            w, a, side, pay_type,
            alias="d", q=q, product_q=product_q, product=product,
            doc_no=doc_no, note=note, maker=maker, fund=fund,
            party=party, warehouse=warehouse, since=since, until=until,
        ),
    ]
    return f"""
        base_docs AS (
            SELECT d.id, d.type, d.no, d.date, d.party, p.name AS party_name,
                   d.warehouse, wh.name AS warehouse_name,
                   {DOC_MAKER} AS maker, m.name AS maker_name, s.name AS salesman_name,
                   d.total, d.paid, d.settled,
                   {_doc_paid_amount_sql(a, pay_type, pre_type, "d")} AS paid_amount,
                   d.note,
                   coalesce((SELECT sum(r.total) FROM doc r WHERE r.src = d.id AND r.type = $2 AND r.status = 'done'), 0) AS returned,
                   coalesce((SELECT sum(x.amount) FROM invoice_doc x JOIN invoice inv ON inv.id = x.invoice WHERE x.doc = d.id AND inv.status = 'done'), 0) AS invoiced,
                   (SELECT count(*) FROM invoice_doc x JOIN invoice inv ON inv.id = x.invoice WHERE x.doc = d.id AND inv.status = 'done') AS invoice_count
            FROM doc d
            JOIN party p ON p.id = d.party
            LEFT JOIN warehouse wh ON wh.id = d.warehouse
            LEFT JOIN {MEMBERS} m ON m.account = {DOC_MAKER}
            LEFT JOIN {SALES_STAFF} s ON s.account = d.salesman
            WHERE {' AND '.join(where)}
        ),
        calc AS (
            SELECT *,
                   greatest(total - returned, 0) AS invoiceable,
                   greatest(greatest(total - returned, 0) - invoiced, 0) AS pending,
                   greatest(invoiced - greatest(total - returned, 0), 0) AS over_invoiced
            FROM base_docs
        )
    """


# ---------- 汇总与单据查询 ----------

@route(router, "GET", "/invoices/summary")
async def summary(
    w: Work,
    side: Side = "sales",
    q: str = "",
    product_q: str = "",
    product: int | None = None,
    doc_no: str = "",
    note: str = "",
    maker: int | None = None,
    fund: int | None = None,
    party: int | None = None,
    warehouse: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    state: Literal["", "pending", "done", "over"] = "",
    page: Page = 1,
    size: Size = 50,
):
    primary, ret_type, _, _, _, _ = gate(w, side)
    _check_dates(since, until)
    _, _, ret_cash_type = PAY_CASH[side]
    a = Args(primary, ret_type)
    cte = _doc_cte(
        w, a, side,
        q=q, product_q=product_q, product=product, doc_no=doc_no, note=note,
        maker=maker, fund=fund, party=party, warehouse=warehouse, since=since, until=until,
    )

    u_where = [
        "r.type = $2",
        "r.status = 'done'",
        "r.src IS NULL",
        *_doc_filter_conds(
            w, a, side, ret_cash_type,
            alias="r", q=q, product_q=product_q, product=product,
            doc_no=doc_no, note=note, maker=maker, fund=fund,
            party=party, warehouse=warehouse, since=since, until=until,
        ),
    ]

    pick = {
        "": "true",
        "pending": "pending > 0",
        "done": "pending = 0 AND over_invoiced = 0 AND unlinked_returned = 0",
        "over": "over_invoiced > 0 OR unlinked_returned > 0",
    }[state]

    full_cte = f"""WITH {cte},
        doc_agg AS (
            SELECT party,
                   count(*) AS docs,
                   count(*) FILTER (WHERE pending > 0) AS pending_docs,
                   count(*) FILTER (WHERE over_invoiced > 0) AS over_docs,
                   coalesce(sum(total), 0) AS doc_total,
                   coalesce(sum(settled), 0) AS settled,
                   coalesce(sum(paid_amount), 0) AS paid_amount,
                   coalesce(sum(returned), 0) AS returned,
                   coalesce(sum(invoiceable), 0) AS invoiceable,
                   coalesce(sum(invoiced), 0) AS invoiced,
                   coalesce(sum(pending), 0) AS pending,
                   coalesce(sum(over_invoiced), 0) AS over_invoiced
            FROM calc
            GROUP BY party
        ),
        unlinked AS (
            SELECT r.party, coalesce(sum(r.total), 0) AS unlinked_returned
            FROM doc r
            JOIN party p ON p.id = r.party
            WHERE {' AND '.join(u_where)}
            GROUP BY r.party
        ),
        merged AS (
            SELECT coalesce(da.party, u.party) AS party,
                   p.name AS party_name,
                   p.contact,
                   p.phone,
                   coalesce(da.docs, 0) AS docs,
                   coalesce(da.pending_docs, 0) AS pending_docs,
                   coalesce(da.over_docs, 0) AS over_docs,
                   coalesce(da.doc_total, 0) AS doc_total,
                   coalesce(da.settled, 0) AS settled,
                   coalesce(da.paid_amount, 0) AS paid_amount,
                   coalesce(da.returned, 0) AS returned,
                   coalesce(u.unlinked_returned, 0) AS unlinked_returned,
                   coalesce(da.invoiceable, 0) AS invoiceable,
                   coalesce(da.invoiced, 0) AS invoiced,
                   coalesce(da.pending, 0) AS pending,
                   coalesce(da.over_invoiced, 0) AS over_invoiced,
                   (coalesce(da.over_invoiced, 0) > 0 OR coalesce(u.unlinked_returned, 0) > 0) AS needs_offset
            FROM doc_agg da
            FULL OUTER JOIN unlinked u ON u.party = da.party
            JOIN party p ON p.id = coalesce(da.party, u.party)
        )
    """
    sums = await w.db.fetchrow(
        f"""{full_cte}
            SELECT count(*) AS count,
                   coalesce(sum(doc_total), 0) AS doc_total,
                   coalesce(sum(settled), 0) AS settled,
                   coalesce(sum(paid_amount), 0) AS paid_amount,
                   coalesce(sum(returned), 0) AS returned,
                   coalesce(sum(unlinked_returned), 0) AS unlinked_returned,
                   coalesce(sum(invoiceable), 0) AS invoiceable,
                   coalesce(sum(invoiced), 0) AS invoiced,
                   coalesce(sum(pending), 0) AS pending,
                   coalesce(sum(over_invoiced), 0) AS over_invoiced
            FROM merged WHERE {pick}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""{full_cte}
            SELECT * FROM merged WHERE {pick}
            ORDER BY needs_offset DESC, pending DESC, invoiced DESC, party DESC
            LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    return {"side": side, "rows": [dict(r) for r in rows], "page": page, "size": size, **dict(sums)}


@route(router, "GET", "/invoices/docs")
async def invoice_docs(
    w: Work,
    side: Side = "sales",
    q: str = "",
    product_q: str = "",
    product: int | None = None,
    doc_no: str = "",
    note: str = "",
    maker: int | None = None,
    fund: int | None = None,
    party: int | None = None,
    warehouse: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    state: Literal["", "pending", "part", "done", "over"] = "",
    page: Page = 1,
    size: Size = 50,
):
    primary, ret_type, _, _, _, _ = gate(w, side)
    _check_dates(since, until)
    pay_type, _, _ = PAY_CASH[side]
    a = Args(primary, ret_type)
    cte = _doc_cte(
        w, a, side,
        q=q, product_q=product_q, product=product, doc_no=doc_no, note=note,
        maker=maker, fund=fund, party=party, warehouse=warehouse, since=since, until=until,
    )
    pick = {
        "": "true",
        "pending": "pending > 0",
        "part": "invoiced > 0 AND pending > 0",
        "done": "pending = 0 AND over_invoiced = 0",
        "over": "over_invoiced > 0",
    }[state]
    sums = await w.db.fetchrow(
        f"""WITH {cte}
            SELECT count(*) AS count,
                   coalesce(sum(total), 0) AS total,
                   coalesce(sum(settled), 0) AS settled,
                   coalesce(sum(paid_amount), 0) AS paid_amount,
                   coalesce(sum(returned), 0) AS returned,
                   coalesce(sum(invoiceable), 0) AS invoiceable,
                   coalesce(sum(invoiced), 0) AS invoiced,
                   coalesce(sum(pending), 0) AS pending,
                   coalesce(sum(over_invoiced), 0) AS over_invoiced
            FROM calc WHERE {pick}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""WITH {cte},
            picked AS (
                SELECT * FROM calc WHERE {pick}
                ORDER BY date DESC, id DESC
                LIMIT {a(size)} OFFSET {a((page - 1) * size)}
            )
            SELECT picked.*,
                   {_doc_funds_sql(w, a, pay_type, "picked")} AS funds,
                   (SELECT string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) FROM doc_line l WHERE l.doc = picked.id) AS brief,
                   (SELECT count(*) FROM doc_line l WHERE l.doc = picked.id) AS line_count
            FROM picked
            ORDER BY date DESC, id DESC""",
        *a.values,
    )
    out = []
    for r in rows:
        item = dict(r)
        funds = item.get("funds") or []
        item["funds"] = funds
        item["fund_names"] = "、".join(f["name"] for f in funds)
        item["brief"] = item.get("brief") or ""
        item["invoice_state"] = _doc_state(r)
        out.append(item)
    return {"side": side, "rows": out, "page": page, "size": size, **dict(sums)}


# ---------- 历史记录与详情 ----------

@route(router, "GET", "/invoices")
async def listing(
    w: Work,
    side: Side = "sales",
    q: str = "",
    invoice_no: str = "",
    title: str = "",
    seller: str = "",
    doc_no: str = "",
    note: str = "",
    maker: int | None = None,
    party: int | None = None,
    warehouse: int | None = None,
    status: Literal["", "done", "void"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 20,
):
    _, ret_type, _, _, _, _ = gate(w, side)
    _check_dates(since, until)
    company_title = _company_title(w)
    a = Args(side, ret_type)
    where = ["inv.side = $1", *_invoice_scope(w, a, side)]
    if status:
        where.append(f"inv.status = {a(status)}")
    if party is not None:
        where.append(f"inv.party = {a(party)}")
    if warehouse is not None:
        where.append(f"EXISTS (SELECT 1 FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = inv.id AND d.warehouse = {a(warehouse)})")
    if maker is not None:
        where.append(person_filter(a, "inv.maker", maker))
    if since:
        where.append(f"inv.date >= {a(since)}")
    if until:
        where.append(f"inv.date <= {a(until)}")
    if invoice_no.strip():
        where += words(a, invoice_no, "inv.no")
    if note.strip():
        where += words(a, note, "inv.note", "inv.void_reason")
    if doc_no.strip():
        for tok in doc_no.split()[:5]:
            like = a(f"%{tok}%")
            where.append(
                f"EXISTS (SELECT 1 FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = inv.id AND d.no ILIKE {like})"
            )
    if title.strip():
        if side == "sales":
            where += words(a, title, "p.name", "p.pinyin")
        elif not _company_matches(w, title):
            where.append("false")
    if seller.strip():
        if side == "purchases":
            where += words(a, seller, "p.name", "p.pinyin")
        elif not _company_matches(w, seller):
            where.append("false")
    if q.strip():
        for word in q.split()[:5]:
            like = a(f"%{word}%")
            where.append(
                f"(inv.no ILIKE {like} OR inv.note ILIKE {like} OR inv.void_reason ILIKE {like}"
                f" OR p.name ILIKE {like} OR p.pinyin ILIKE {like} OR coalesce(m.name, '') ILIKE {like}"
                f" OR EXISTS (SELECT 1 FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = inv.id AND d.no ILIKE {like}))"
            )
    base = f"FROM invoice inv JOIN party p ON p.id = inv.party LEFT JOIN {MEMBERS} m ON m.account = inv.maker WHERE {' AND '.join(where)}"
    sums = await w.db.fetchrow(
        f"""SELECT count(*) AS count,
                   count(*) FILTER (WHERE inv.status = 'done') AS active_count,
                   coalesce(sum(inv.amount) FILTER (WHERE inv.status = 'done'), 0) AS active_amount,
                   count(*) FILTER (WHERE inv.status = 'void') AS void_count,
                   coalesce(sum(inv.amount) FILTER (WHERE inv.status = 'void'), 0) AS void_amount
            {base} AND ($2::text IS NOT NULL)""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT inv.id, inv.side, inv.no, inv.date, inv.party, p.name AS party_name,
                   inv.amount, inv.status, inv.note,
                   inv.maker, m.name AS maker_name, inv.created_at,
                   inv.void_by, vm.name AS void_by_name, inv.void_at, inv.void_reason,
                   (SELECT count(*) FROM invoice_doc x WHERE x.invoice = inv.id) AS doc_count,
                   (SELECT string_agg(d.no, '、' ORDER BY d.date, d.id) FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = inv.id) AS doc_nos,
                   (SELECT coalesce(json_agg(json_build_object(
                       'id', d.id, 'no', d.no, 'date', d.date, 'amount', x.amount::text
                   ) ORDER BY d.date, d.id), '[]')
                    FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = inv.id) AS docs,
                   (inv.status = 'done' AND EXISTS (
                       SELECT 1 FROM invoice_doc x JOIN doc d ON d.id = x.doc
                       WHERE x.invoice = inv.id
                         AND coalesce((SELECT sum(y.amount) FROM invoice_doc y JOIN invoice iy ON iy.id = y.invoice WHERE y.doc = d.id AND iy.status = 'done'), 0)
                             > greatest(d.total - coalesce((SELECT sum(r.total) FROM doc r WHERE r.src = d.id AND r.type = $2 AND r.status = 'done'), 0), 0)
                   )) AS over_invoiced
            FROM (SELECT inv.id {base} ORDER BY inv.date DESC, inv.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
            JOIN invoice inv ON inv.id = pick.id
            JOIN party p ON p.id = inv.party
            LEFT JOIN {MEMBERS} m ON m.account = inv.maker
            LEFT JOIN {MEMBERS} vm ON vm.account = inv.void_by
            ORDER BY inv.date DESC, inv.id DESC""",
        *a.values,
    )
    can_edit = w.can("cash.edit")
    out = []
    for r in rows:
        item = dict(r)
        item["docs"] = [
            {"id": d["id"], "no": d["no"], "date": d["date"], "amount": Decimal(d["amount"])}
            for d in (item.get("docs") or [])
        ]
        item["title"] = r["party_name"] if side == "sales" else company_title
        item["seller"] = company_title if side == "sales" else r["party_name"]
        item["can_void"] = r["status"] == "done" and can_edit and (not w.own or r["maker"] == w.account)
        out.append(item)
    return {"side": side, "rows": out, "page": page, "size": size, **dict(sums)}


# ---------- 登记与批量撤销 ----------

class InvoiceItemIn(BaseModel):
    doc: int
    amount: Money


class InvoiceIn(BaseModel):
    key: Key
    side: Side
    party: int
    no: str = Field(default="", max_length=64)
    date: dt.date | None = None
    amount: Money | None = None
    note: str = Field(default="", max_length=500)
    items: list[InvoiceItemIn] = Field(default=[], max_length=200)


def _digest(body: InvoiceIn) -> str:
    return hashlib.blake2b(body.model_dump_json(exclude={"key": True}).encode(), digest_size=8).hexdigest()


async def _again(w: Work, seen, mark: str) -> dict:
    gate(w, seen["side"], write=True)
    if (seen["maker"] != w.account and (w.own or w.warehouses is not None)) or not await _visible(w, seen["id"], seen["side"]):
        raise Stop(409, "请求编号已被使用，请重试", code="repeated")
    if seen["hash"] != mark:
        raise Stop(409, f"刚才那次已经登记成发票 {seen['no']}，这次改的内容没有存进去，如需调整请先撤销再重新登记", code="repeated", id=seen["id"], no=seen["no"])
    return {
        "id": seen["id"], "side": seen["side"], "no": seen["no"], "date": seen["date"],
        "party": seen["party"], "amount": seen["amount"], "status": seen["status"], "repeated": True,
    }


@route(router, "POST", "/invoices")
async def register(w: Work, body: InvoiceIn):
    primary, ret_type, party_kind, _, doc_label, inv_label = gate(w, body.side, write=True)
    no = body.no.strip()
    if not no:
        raise Stop(422, "请填写发票号")
    if not body.items:
        raise Stop(422, "请至少勾选一张单据")
    day = body.date or w.today
    if day > w.today + dt.timedelta(days=1):
        raise Stop(422, "开票日期不能是将来")
    engine.check_day(w, day)
    if any(x.amount <= 0 for x in body.items):
        raise Stop(422, "开票金额要大于 0")
    doc_ids = [x.doc for x in body.items]
    if len(set(doc_ids)) != len(doc_ids):
        raise Stop(422, "同一张单据不能重复勾选")
    total = sum((x.amount for x in body.items), ZERO)
    if body.amount is not None and body.amount != total:
        raise Stop(422, "发票总金额与各单据分配金额之和不一致")

    mark = _digest(body)
    # 锁序 1：往来单位
    party = await w.db.fetchrow("SELECT id, kind, name, salesman FROM party WHERE id = $1 FOR NO KEY UPDATE", body.party)
    if party is None:
        raise Stop(404, "找不到这个往来单位")
    if party["kind"] != party_kind:
        raise Stop(422, "往来单位类型不对")
    if body.side == "sales" and not party_mine(w, party):
        raise Stop(403, "这个客户不归你管")

    # 同一往来单位下，等前一次提交结束后再查幂等键，避免全额重试时误报超开。
    seen = await w.db.fetchrow("SELECT id, side, no, date, party, amount, status, hash, maker FROM invoice WHERE key = $1", body.key)
    if seen:
        return await _again(w, seen, mark)

    # 锁序 2：按 id 升序锁住全部涉及单据
    locked_docs = await w.db.fetch(
        f"SELECT id, type, no, status, party, warehouse, total, {DOC_HANDLERS} FROM doc d WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE",
        sorted(doc_ids),
    )
    by_id = {r["id"]: r for r in locked_docs}
    if len(by_id) != len(doc_ids):
        if w.warehouses is not None:
            raise Stop(403, "单据不存在或仓库不在你的范围内")
        raise Stop(404, "选择的单据不存在")

    for doc_id in sorted(doc_ids):
        d = by_id[doc_id]
        w.in_warehouse(d["warehouse"])
        if not mine_doc(w, d):
            raise Stop(403, "这张单不是你经手的")

    if w.warehouses is not None and await w.db.fetchval(
        f"SELECT 1 FROM doc d WHERE d.id=ANY($1) AND ({_whole_doc('$2')}) IS NOT TRUE LIMIT 1", sorted(doc_ids), w.warehouses
    ):
        raise Stop(403, "货单含有你不能查看的仓库")
    for doc_id in sorted(doc_ids):
        d = by_id[doc_id]
        if d["type"] != primary:
            raise Stop(409, f"{d['no']} 不是{doc_label}，不能登记发票")
        if d["status"] == "draft":
            raise Stop(409, f"{d['no']} 还没审核，不能登记发票")
        if d["status"] == "void":
            raise Stop(409, f"{d['no']} 已作废，不能登记发票")
        if d["party"] != body.party:
            raise Stop(409, f"{d['no']} 不属于当前往来单位，不能合并登记")

    # 退往其他仓或由其他岗位开出的退货可能被 RLS 隐藏。原单行的已退数
    # 必须与能核实的全部退货行一致，不能按局部金额增开发票。
    if w.partial_ledger and await w.db.fetchval("""
        SELECT EXISTS (
            SELECT 1 FROM doc_line l
            LEFT JOIN (
                SELECT r.src, x.src_line, sum(x.base) AS used
                FROM doc r JOIN doc_line x ON x.doc=r.id
                WHERE r.src=ANY($1) AND r.type=$2 AND r.status='done'
                GROUP BY r.src, x.src_line
            ) h ON h.src=l.doc AND h.src_line=l.n
            WHERE l.doc=ANY($1) AND l.done<>coalesce(h.used,0)
        )""", sorted(doc_ids), ret_type):
        raise Stop(403, "部分退货不在你的范围内，请由有完整权限的人员登记")

    # 持锁期间计算已退货与已开票，杜绝并发超额
    returned = {
        r["src"]: r["amount"]
        for r in await w.db.fetch(
            "SELECT src, coalesce(sum(total), 0) AS amount FROM doc WHERE src = ANY($1) AND type = $2 AND status = 'done' GROUP BY src",
            sorted(doc_ids), ret_type,
        )
    }
    invoiced = {
        r["doc"]: r["amount"]
        for r in await w.db.fetch(
            "SELECT x.doc, coalesce(sum(x.amount), 0) AS amount FROM invoice_doc x JOIN invoice inv ON inv.id = x.invoice WHERE x.doc = ANY($1) AND inv.status = 'done' GROUP BY x.doc",
            sorted(doc_ids),
        )
    }
    for x in body.items:
        d = by_id[x.doc]
        invoiceable = max(ZERO, d["total"] - returned.get(x.doc, ZERO))
        left = max(ZERO, invoiceable - invoiced.get(x.doc, ZERO))
        if x.amount > left:
            raise Stop(409, f"{d['no']} 待开票金额只有 {engine.yuan(left)}，本次填了 {engine.yuan(x.amount)}", code="over", doc=x.doc)

    # 锁序 3：写入发票与分摊明细（同 key 并发竞争走 ON CONFLICT）
    ref = await w.db.fetchval(
        """INSERT INTO invoice(company, side, no, key, date, party, amount, note, hash, maker)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
           ON CONFLICT (company, edition, key) DO NOTHING RETURNING id""",
        w.company, body.side, no, body.key, day, body.party, total, body.note.strip(), mark, w.account,
    )
    if ref is None:
        seen = await w.db.fetchrow("SELECT id, side, no, date, party, amount, status, hash, maker FROM invoice WHERE key = $1", body.key)
        return await _again(w, seen, mark)

    await w.db.execute(
        "INSERT INTO invoice_doc(company, invoice, doc, amount) SELECT $1, $2, * FROM unnest($3::bigint[], $4::numeric[])",
        w.company, ref, [x.doc for x in body.items], [x.amount for x in body.items],
    )
    await w.log("登记" + inv_label, no, f"{party['name']}，{len(body.items)} 张单，合计 {engine.yuan(total)}", body.side == "purchases")
    return {"id": ref, "side": body.side, "no": no, "date": day, "party": body.party, "amount": total, "status": "done", "doc_count": len(body.items)}


class InvoiceVoidIn(BaseModel):
    ids: list[int] = Field(default=[], max_length=200)
    side: Side | None = None
    reason: str = Field(default="", max_length=200)
    do: Literal["void"] = "void"


@route(router, "POST", "/invoices/void")
async def void_batch(w: Work, body: InvoiceVoidIn):
    w.need("cash.view", "cash.edit")
    if body.side is not None:
        gate(w, body.side, write=True)
    if not body.ids:
        raise Stop(422, "请至少选择一条发票记录")
    ids = sorted(set(body.ids))

    # 先发现涉及的往来单位，再严格按 party(升序) → invoice(升序) 加锁
    pre = await w.db.fetch("SELECT id, party FROM invoice WHERE id = ANY($1)", ids)
    if len(pre) != len(ids):
        raise Stop(404, "要撤销的发票记录不存在")
    party_ids = sorted({r["party"] for r in pre})
    parties = {
        r["id"]: r
        for r in await w.db.fetch("SELECT id, kind, name, salesman FROM party WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE", party_ids)
    }
    invs = await w.db.fetch("SELECT * FROM invoice WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE", ids)
    if len(invs) != len(ids):
        raise Stop(404, "要撤销的发票记录不存在")

    linked: dict[int, list] = defaultdict(list)
    for r in await w.db.fetch(
        f"SELECT x.invoice, d.id, d.warehouse, {DOC_HANDLERS} FROM invoice_doc x JOIN doc d ON d.id = x.doc WHERE x.invoice = ANY($1) ORDER BY x.invoice, d.id",
        ids,
    ):
        linked[r["invoice"]].append(r)

    # 先完整核验所有记录权限与范围，任何一条不通过则整批原子回滚
    for inv in invs:
        if body.side is not None and inv["side"] != body.side:
            raise Stop(409, "所选发票方向与当前页面不一致")
        gate(w, inv["side"], write=True)
        if inv["party"] not in parties:
            raise Stop(403, "不在你的往来单位范围内")
        p = parties[inv["party"]]
        if inv["side"] == "sales" and not party_mine(w, p):
            raise Stop(403, "这个客户不归你管")
        for d in linked[inv["id"]]:
            w.in_warehouse(d["warehouse"])
            if not mine_doc(w, d):
                raise Stop(403, "这张单不是你经手的")
        if not await _visible(w, inv["id"], inv["side"]):
            raise Stop(403, "关联单据或仓库不在你的范围内")
        if w.own and inv["maker"] != w.account:
            raise Stop(403, "这张发票不是你经手的")
        if inv["status"] == "done":
            engine.check_day(w, inv["date"])

    reason = body.reason.strip()
    voided, already_void = [], []
    for inv in invs:
        if inv["status"] == "void":
            already_void.append(inv["id"])
            continue
        await w.db.execute(
            "UPDATE invoice SET status = 'void', void_by = $2, void_at = now(), void_reason = $3 WHERE id = $1 AND status = 'done'",
            inv["id"], w.account, reason,
        )
        inv_label = SIDES[inv["side"]][5]
        p_name = parties[inv["party"]]["name"]
        detail = f"{p_name}，{len(linked[inv['id']])} 张单，合计 {engine.yuan(inv['amount'])}" + (f"，原因：{reason}" if reason else "")
        await w.log("撤销" + inv_label, inv["no"], detail, inv["side"] == "purchases")
        voided.append(inv["id"])

    return {"ok": True, "voided": voided, "already_void": already_void, "count": len(voided)}


@route(router, "GET", "/invoices/{ref}")
async def detail(w: Work, ref: int):
    inv = await w.db.fetchrow(
        f"""SELECT inv.*, p.name AS party_name, p.kind AS party_kind, p.salesman AS party_salesman,
                  m.name AS maker_name, vm.name AS void_by_name
           FROM invoice inv
           JOIN party p ON p.id = inv.party
           LEFT JOIN {MEMBERS} m ON m.account = inv.maker
           LEFT JOIN {MEMBERS} vm ON vm.account = inv.void_by
           WHERE inv.id = $1""",
        ref,
    )
    if inv is None:
        raise Stop(404, "找不到这张发票记录")
    _, ret_type, _, _, _, _ = gate(w, inv["side"])
    if inv["side"] == "sales" and not party_mine(w, {"kind": inv["party_kind"], "salesman": inv["party_salesman"]}):
        raise Stop(403, "这个客户不归你管")

    pay_type, pre_type, _ = PAY_CASH[inv["side"]]
    company_title = _company_title(w)
    ia = Args(ref, ret_type)
    items = await w.db.fetch(
        f"""SELECT x.doc, x.amount, d.no AS doc_no, d.date AS doc_date, d.status AS doc_status,
                  d.warehouse, wh.name AS warehouse_name, {DOC_HANDLERS}, d.total AS doc_total,
                  d.settled AS doc_settled, d.note AS doc_note,
                  {DOC_MAKER} AS doc_maker, mk.name AS maker_name,
                  {_doc_paid_amount_sql(ia, pay_type, pre_type, "d")} AS doc_paid_amount,
                  {_doc_funds_sql(w, ia, pay_type, "d")} AS doc_funds,
                  (SELECT string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) FROM doc_line l WHERE l.doc = d.id) AS doc_brief,
                  coalesce((SELECT sum(r.total) FROM doc r WHERE r.src = d.id AND r.type = $2 AND r.status = 'done'), 0) AS returned,
                  coalesce((SELECT sum(y.amount) FROM invoice_doc y JOIN invoice iy ON iy.id = y.invoice WHERE y.doc = d.id AND iy.status = 'done'), 0) AS doc_invoiced
           FROM invoice_doc x
           JOIN doc d ON d.id = x.doc
           LEFT JOIN warehouse wh ON wh.id = d.warehouse
           LEFT JOIN {MEMBERS} mk ON mk.account = {DOC_MAKER}
           WHERE x.invoice = $1
           ORDER BY d.date, d.id""",
        *ia.values,
    )
    out_items = []
    for r in items:
        w.in_warehouse(r["warehouse"])
        if not mine_doc(w, r):
            raise Stop(403, "这张单不是你经手的")
        invoiceable = max(ZERO, r["doc_total"] - r["returned"])
        doc_funds = r["doc_funds"] or []
        out_items.append({
            "doc": r["doc"],
            "doc_no": r["doc_no"],
            "doc_date": r["doc_date"],
            "doc_status": r["doc_status"],
            "warehouse": r["warehouse"],
            "warehouse_name": r["warehouse_name"],
            "maker": r["doc_maker"],
            "maker_name": r["maker_name"],
            "doc_note": r["doc_note"],
            "doc_brief": r["doc_brief"] or "",
            "doc_total": r["doc_total"],
            "doc_settled": r["doc_settled"],
            "doc_paid_amount": r["doc_paid_amount"],
            "doc_funds": doc_funds,
            "doc_fund_names": "、".join(f["name"] for f in doc_funds),
            "returned": r["returned"],
            "invoiceable": invoiceable,
            "doc_invoiced": r["doc_invoiced"],
            "doc_pending": max(ZERO, invoiceable - r["doc_invoiced"]),
            "doc_over_invoiced": max(ZERO, r["doc_invoiced"] - invoiceable),
            "amount": r["amount"],
        })

    if not await _visible(w, ref, inv["side"]):
        raise Stop(403, "关联单据或仓库不在你的范围内")
    out = {
        "id": inv["id"],
        "side": inv["side"],
        "no": inv["no"],
        "date": inv["date"],
        "party": inv["party"],
        "party_name": inv["party_name"],
        "title": inv["party_name"] if inv["side"] == "sales" else company_title,
        "seller": company_title if inv["side"] == "sales" else inv["party_name"],
        "amount": inv["amount"],
        "status": inv["status"],
        "note": inv["note"],
        "maker": inv["maker"],
        "maker_name": inv["maker_name"],
        "created_at": inv["created_at"],
        "void_by": inv["void_by"],
        "void_by_name": inv["void_by_name"],
        "void_at": inv["void_at"],
        "void_reason": inv["void_reason"],
        "can_void": inv["status"] == "done" and w.can("cash.edit") and (not w.own or inv["maker"] == w.account),
        "items": out_items,
    }
    return out
