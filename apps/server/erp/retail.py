"""零售小票只读查询：按小票或按商品明细查看零售销售与零售退货。"""
import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from .auth import route
from .db import Args, Work
from .rules import Stop

router = APIRouter(prefix="/api/retail")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]


@route(router, "GET", "/tickets", "sale.view")
async def tickets(
    w: Work,
    kind: Literal["sale", "sale_return"] = "sale",
    detail: bool = False,
    q: str = "",
    warehouse: int | None = None,
    party: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    status: Literal["", "done", "void"] = "",
    page: Page = 1,
    size: Size = 20,
):
    """只读零售小票：仅含本企业 retail_ticket 的销售与退货，不含批发与积分兑换。"""
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    a = Args(kind)
    where = ["t.kind = $1", "d.type = $1", f"d.status = {a(status)}" if status else "d.status = 'done'"]
    if warehouse is not None:
        where.append(f"d.warehouse = {a(warehouse)}")
    if party is not None:
        where.append(f"d.party = {a(party)}")
    if since:
        where.append(f"d.date >= {a(since)}")
    if until:
        where.append(f"d.date <= {a(until)}")
    if w.own:
        where.append(f"{a(w.account)} IN (d.maker, d.salesman)")
    if w.warehouses is not None:
        where.append(f"d.warehouse = ANY({a(w.warehouses)}::bigint[])")

    for tok in q.split()[:5]:
        like = a(f"%{tok}%")
        head = (
            f"d.no ILIKE {like} OR d.note ILIKE {like} OR coalesce(src.no, '') ILIKE {like}"
            f" OR p.name ILIKE {like} OR p.pinyin ILIKE {like} OR p.phone ILIKE {like}"
        )
        unit_bar = f"EXISTS (SELECT 1 FROM product_unit u WHERE u.product = l.product AND u.barcode ILIKE {like})"
        line = f"l.name ILIKE {like} OR l.spec ILIKE {like} OR g.code ILIKE {like} OR g.barcode ILIKE {like} OR g.pinyin ILIKE {like} OR {unit_bar}"
        if detail:
            where.append(f"({head} OR {line})")
        else:
            where.append(f"({head} OR EXISTS (SELECT 1 FROM doc_line l JOIN product g ON g.id = l.product WHERE l.doc = d.id AND ({line})))")

    cond = " AND ".join(where)
    if detail:
        joins = (
            "FROM retail_ticket t JOIN doc d ON d.id = t.doc "
            "JOIN doc_line l ON l.doc = d.id JOIN product g ON g.id = l.product "
            "LEFT JOIN party p ON p.id = d.party LEFT JOIN doc src ON src.id = d.src"
        )
        sums = await w.db.fetchrow(
            f"""SELECT count(*) AS count, count(DISTINCT d.id) AS tickets,
                coalesce(sum(l.base), 0) AS qty, coalesce(sum(l.net), 0) AS amount,
                coalesce(sum(l.net), 0) AS total, coalesce(sum(l.net), 0) AS paid,
                coalesce(sum(coalesce(t.line_points[l.n], 0)), 0) AS points
                {joins} WHERE {cond}""",
            *a.values,
        )
        rows = await w.db.fetch(
            f"""SELECT d.id AS doc, l.n, d.no, t.kind, d.date, d.status,
                d.party, p.name AS party_name, coalesce(p.is_default, false) AS walkin,
                d.warehouse, wh.name AS warehouse_name, d.maker, m.name AS maker_name,
                d.paid_fund, f.name AS paid_fund_name, d.src, src.no AS src_no, d.created_at,
                l.product, g.code, g.barcode, l.name, l.spec, l.unit, g.unit AS base_unit, l.factor,
                l.qty, l.base, l.done,
                CASE WHEN t.kind = 'sale' AND d.status = 'done' THEN greatest(l.base - l.done, 0) ELSE 0 END AS left_qty,
                (t.kind = 'sale' AND d.status = 'done' AND l.base > l.done) AS refundable,
                l.price, l.rate, l.amount, l.net, l.gift,
                coalesce(t.line_points[l.n], 0) AS points, l.src_line, l.note
                FROM (SELECT d.id AS doc, l.n {joins} WHERE {cond}
                      ORDER BY d.date DESC, d.id DESC, l.n ASC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
                JOIN doc d ON d.id = pick.doc
                JOIN retail_ticket t ON t.doc = d.id
                JOIN doc_line l ON l.doc = pick.doc AND l.n = pick.n
                JOIN product g ON g.id = l.product
                LEFT JOIN party p ON p.id = d.party
                LEFT JOIN warehouse wh ON wh.id = d.warehouse
                LEFT JOIN member m ON m.account = d.maker
                LEFT JOIN fund f ON f.id = d.paid_fund
                LEFT JOIN doc src ON src.id = d.src
                ORDER BY d.date DESC, d.id DESC, l.n ASC""",
            *a.values,
        )
        out = [dict(r) | {"key": f"{r['doc']}:{r['n']}"} for r in rows]
        return {"rows": out, "page": page, "size": size, "kind": kind, "detail": True, **dict(sums)}

    joins = (
        "FROM retail_ticket t JOIN doc d ON d.id = t.doc "
        "LEFT JOIN party p ON p.id = d.party LEFT JOIN doc src ON src.id = d.src"
    )
    sums = await w.db.fetchrow(
        f"""SELECT count(*) AS count, count(*) AS tickets,
            coalesce(sum(qx.qty), 0) AS qty, coalesce(sum(d.total), 0) AS amount,
            coalesce(sum(d.total), 0) AS total, coalesce(sum(d.paid), 0) AS paid,
            coalesce(sum(t.points), 0) AS points
            {joins}
            LEFT JOIN LATERAL (SELECT sum(l.base) AS qty FROM doc_line l WHERE l.doc = d.id) qx ON true
            WHERE {cond}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT d.id, d.no, t.kind, d.date, d.status, d.party, p.name AS party_name,
            coalesce(p.is_default, false) AS walkin, d.warehouse, wh.name AS warehouse_name,
            d.maker, m.name AS maker_name, d.goods, d.discount, d.total, d.paid,
            d.paid_fund, f.name AS paid_fund_name, t.points, d.src, src.no AS src_no,
            d.note, d.created_at, d.printed, x.brief, x.lines, x.qty, x.returned_qty,
            CASE WHEN t.kind = 'sale' AND d.status = 'done' THEN x.left_qty ELSE 0 END AS left_qty,
            (t.kind = 'sale' AND d.status = 'done' AND x.left_qty > 0) AS refundable
            FROM (SELECT d.id {joins} WHERE {cond}
                  ORDER BY d.date DESC, d.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
            JOIN doc d ON d.id = pick.id
            JOIN retail_ticket t ON t.doc = d.id
            LEFT JOIN party p ON p.id = d.party
            LEFT JOIN warehouse wh ON wh.id = d.warehouse
            LEFT JOIN member m ON m.account = d.maker
            LEFT JOIN fund f ON f.id = d.paid_fund
            LEFT JOIN doc src ON src.id = d.src
            LEFT JOIN LATERAL (
                SELECT string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) AS brief,
                       count(*) AS lines, coalesce(sum(l.base), 0) AS qty,
                       coalesce(sum(l.done), 0) AS returned_qty,
                       coalesce(sum(greatest(l.base - l.done, 0)), 0) AS left_qty
                FROM doc_line l WHERE l.doc = d.id
            ) x ON true
            ORDER BY d.date DESC, d.id DESC""",
        *a.values,
    )
    return {"rows": [dict(r) for r in rows], "page": page, "size": size, "kind": kind, "detail": False, **dict(sums)}
