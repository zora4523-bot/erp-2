"""零售小票只读查询与导出：按小票或按商品明细查看和导出零售销售与零售退货。"""
import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from .auth import route
from .db import Args, Work
from .report_scope import DOC_HANDLERS, MEMBERS, person_filter
from .rules import ZERO, Stop

router = APIRouter(prefix="/api/retail")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 500
STATE_LABELS = {"draft": "未审核", "done": "已审核", "void": "已作废"}


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _nz(val: Decimal) -> Decimal:
    return ZERO if val == 0 else val


def _clean_decimals(row: dict) -> dict:
    for k, v in row.items():
        if isinstance(v, Decimal):
            row[k] = _nz(v)
    return row


@route(router, "GET", "/tickets", "sale.view")
async def tickets(
    w: Work,
    kind: Literal["sale", "sale_return"] = "sale",
    detail: bool = False,
    q: str = "",
    warehouse: int | None = None,
    party: int | None = None,
    maker: int | None = None,
    fund: int | None = None,
    category: int | None = None,
    brand: str = "",
    note: str = "",
    doc_note: str = "",
    line_note: str = "",
    product_note: str = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    status: Literal["", "done", "void"] = "",
    page: Page = 1,
    size: Size = 20,
):
    """只读零售小票：仅含本企业 retail_ticket 的销售与退货，不含批发与积分兑换。"""
    w.need("sale.view")
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    a = Args(kind)
    where = ["t.kind = $1", "d.type = $1", f"d.status = {a(status)}" if status else "d.status = 'done'"]
    if warehouse is not None:
        where.append(f"d.warehouse = {a(warehouse)}")
    if party is not None:
        where.append(f"d.party = {a(party)}")
    if maker is not None:
        where.append(person_filter(a, "d.maker", maker))
    if fund is not None:
        where.append(f"d.paid_fund = {a(fund)}")
    if since:
        where.append(f"d.date >= {a(since)}")
    if until:
        where.append(f"d.date <= {a(until)}")
    source = "LEFT JOIN doc src ON src.id = d.src"
    if w.own:
        me = a(w.account)
        where.append(f"{me} IN ({DOC_HANDLERS})")
        source += f" AND {me} IN (src.maker,src.prepared_by,src.salesman)"
    if w.warehouses is not None:
        where.append(f"d.warehouse = ANY({a(w.warehouses)}::bigint[])")
    for tok in doc_note.split()[:5]:
        where.append(f"d.note ILIKE {a(_like(tok))} ESCAPE '\\'")

    line_where: list[str] = []
    if category is not None:
        line_where.append(f"g.category = {a(category)}")
    for tok in brand.split()[:5]:
        line_where.append(f"g.brand ILIKE {a(_like(tok))} ESCAPE '\\'")
    for tok in note.split()[:5]:
        like = a(_like(tok))
        line_where.append(f"(d.note ILIKE {like} ESCAPE '\\' OR l.note ILIKE {like} ESCAPE '\\')")
    for tok in line_note.split()[:5]:
        line_where.append(f"l.note ILIKE {a(_like(tok))} ESCAPE '\\'")
    for tok in product_note.split()[:5]:
        line_where.append(f"g.note ILIKE {a(_like(tok))} ESCAPE '\\'")
    for tok in q.split()[:5]:
        like = a(_like(tok))
        head = (
            f"d.no ILIKE {like} ESCAPE '\\' OR d.note ILIKE {like} ESCAPE '\\' OR coalesce(src.no, '') ILIKE {like} ESCAPE '\\'"
            f" OR p.name ILIKE {like} ESCAPE '\\' OR p.pinyin ILIKE {like} ESCAPE '\\' OR p.phone ILIKE {like} ESCAPE '\\'"
        )
        unit_bar = f"EXISTS (SELECT 1 FROM product_unit u WHERE u.product = l.product AND u.barcode ILIKE {like} ESCAPE '\\')"
        line = (
            f"l.name ILIKE {like} ESCAPE '\\' OR l.spec ILIKE {like} ESCAPE '\\' OR l.note ILIKE {like} ESCAPE '\\'"
            f" OR g.code ILIKE {like} ESCAPE '\\' OR g.barcode ILIKE {like} ESCAPE '\\' OR g.pinyin ILIKE {like} ESCAPE '\\'"
            f" OR g.brand ILIKE {like} ESCAPE '\\' OR {unit_bar}"
        )
        line_where.append(f"({head} OR {line})")

    if line_where:
        if detail:
            where.extend(line_where)
        else:
            where.append(
                "EXISTS (SELECT 1 FROM doc_line l JOIN product g ON g.id = l.product "
                f"WHERE l.doc = d.id AND {' AND '.join(line_where)})"
            )

    cond = " AND ".join(where)
    see_cost = w.cost

    if detail:
        discount_share = "CASE WHEN d.status = 'done' THEN l.amount - l.net ELSE 0::numeric END"
        cost_expr = (
            "CASE WHEN d.status = 'done' THEN "
            "CASE WHEN t.kind = 'sale' THEN l.cost ELSE CASE WHEN l.cost = 0 THEN 0::numeric ELSE -l.cost END END "
            "ELSE 0::numeric END"
        )
        profit_expr = (
            "CASE WHEN d.status = 'done' THEN "
            "CASE WHEN t.kind = 'sale' THEN l.net - l.cost ELSE CASE WHEN l.cost = l.net THEN 0::numeric ELSE l.cost - l.net END END "
            "ELSE 0::numeric END"
        )
        cost_sum_sql = f"coalesce(sum({cost_expr}), 0) AS cost, coalesce(sum({profit_expr}), 0) AS profit," if see_cost else ""
        cost_col_sql = f"{cost_expr} AS cost, {profit_expr} AS profit," if see_cost else ""

        joins = (
            "FROM retail_ticket t JOIN doc d ON d.id = t.doc "
            "JOIN doc_line l ON l.doc = d.id JOIN product g ON g.id = l.product "
            f"LEFT JOIN party p ON p.id = d.party {source}"
        )
        sums = await w.db.fetchrow(
            f"""SELECT count(*) AS count, count(DISTINCT d.id) AS tickets,
                coalesce(sum(l.base), 0) AS qty,
                coalesce(sum(l.amount), 0) AS goods,
                coalesce(sum({discount_share}), 0) AS discount_share,
                coalesce(sum(l.net), 0) AS amount,
                coalesce(sum(l.net), 0) AS total,
                coalesce(sum(l.net), 0) AS paid,
                {cost_sum_sql}
                coalesce(sum(coalesce(t.line_points[l.n], 0)), 0) AS points
                {joins} WHERE {cond}""",
            *a.values,
        )
        rows = await w.db.fetch(
            f"""SELECT d.id AS doc, l.n, d.no, t.kind, d.date, d.status,
                d.party, p.name AS party_name, coalesce(p.walkin, false) AS walkin,
                d.warehouse, wh.name AS warehouse_name, d.maker, m.name AS maker_name,
                d.paid_fund, f.name AS paid_fund_name, src.id AS src, src.no AS src_no, d.note AS doc_note, d.created_at,
                l.product, g.code, g.barcode, l.name, l.spec, g.category, c.name AS category_name, g.brand,
                fi.id AS image, g.note AS product_note,
                l.unit, g.unit AS base_unit, l.factor,
                l.qty, l.base, l.done,
                CASE WHEN t.kind = 'sale' AND d.status = 'done' THEN greatest(l.base - l.done, 0) ELSE 0 END AS left_qty,
                (t.kind = 'sale' AND d.status = 'done' AND l.base > l.done) AS refundable,
                l.price, l.rate, l.amount, {discount_share} AS discount_share, l.net, l.gift,
                {cost_col_sql}
                coalesce(t.line_points[l.n], 0) AS points, l.src_line, l.note
                FROM (SELECT d.id AS doc, l.n {joins} WHERE {cond}
                      ORDER BY d.date DESC, d.id DESC, l.n ASC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
                JOIN doc d ON d.id = pick.doc
                JOIN retail_ticket t ON t.doc = d.id
                JOIN doc_line l ON l.doc = pick.doc AND l.n = pick.n
                JOIN product g ON g.id = l.product
                LEFT JOIN file fi ON fi.id = g.image
                LEFT JOIN category c ON c.id = g.category
                LEFT JOIN party p ON p.id = d.party
                LEFT JOIN warehouse wh ON wh.id = d.warehouse
                LEFT JOIN {MEMBERS} m ON m.account = d.maker
                LEFT JOIN fund f ON f.id = d.paid_fund
                {source}
                ORDER BY d.date DESC, d.id DESC, l.n ASC""",
            *a.values,
        )
        out = [_clean_decimals(dict(r) | {"key": f"{r['doc']}:{r['n']}"}) for r in rows]
        return {"rows": out, "page": page, "size": size, "kind": kind, "detail": True, **_clean_decimals(dict(sums))}

    doc_cost_expr = (
        "CASE WHEN d.status = 'done' THEN "
        "CASE WHEN t.kind = 'sale' THEN d.cost ELSE CASE WHEN d.cost = 0 THEN 0::numeric ELSE -d.cost END END "
        "ELSE 0::numeric END"
    )
    doc_profit_expr = (
        "CASE WHEN d.status = 'done' THEN "
        "CASE WHEN t.kind = 'sale' THEN d.total - d.cost ELSE CASE WHEN d.cost = d.total THEN 0::numeric ELSE d.cost - d.total END END "
        "ELSE 0::numeric END"
    )
    doc_cost_sum_sql = f"coalesce(sum({doc_cost_expr}), 0) AS cost, coalesce(sum({doc_profit_expr}), 0) AS profit," if see_cost else ""
    doc_cost_col_sql = f"{doc_cost_expr} AS cost, {doc_profit_expr} AS profit," if see_cost else ""

    joins = (
        "FROM retail_ticket t JOIN doc d ON d.id = t.doc "
        f"LEFT JOIN party p ON p.id = d.party {source}"
    )
    sums = await w.db.fetchrow(
        f"""SELECT count(*) AS count, count(*) AS tickets,
            coalesce(sum(qx.qty), 0) AS qty,
            coalesce(sum(d.goods), 0) AS goods,
            coalesce(sum(d.discount), 0) AS discount,
            coalesce(sum(d.total), 0) AS amount,
            coalesce(sum(d.total), 0) AS total,
            coalesce(sum(d.paid), 0) AS paid,
            {doc_cost_sum_sql}
            coalesce(sum(t.points), 0) AS points
            {joins}
            LEFT JOIN LATERAL (SELECT sum(l.base) AS qty FROM doc_line l WHERE l.doc = d.id) qx ON true
            WHERE {cond}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT d.id, d.no, t.kind, d.date, d.status, d.party, p.name AS party_name,
            coalesce(p.walkin, false) AS walkin, d.warehouse, wh.name AS warehouse_name,
            d.maker, m.name AS maker_name, d.goods, d.discount, d.total, d.paid,
            {doc_cost_col_sql}
            d.paid_fund, f.name AS paid_fund_name, t.points, src.id AS src, src.no AS src_no,
            d.note, d.created_at, d.printed, x.brief, x.lines, x.qty, x.returned_qty,
            CASE WHEN t.kind = 'sale' AND d.status = 'done' THEN x.left_qty ELSE 0 END AS left_qty,
            (t.kind = 'sale' AND d.status = 'done' AND x.left_qty > 0) AS refundable
            FROM (SELECT d.id {joins} WHERE {cond}
                  ORDER BY d.date DESC, d.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
            JOIN doc d ON d.id = pick.id
            JOIN retail_ticket t ON t.doc = d.id
            LEFT JOIN party p ON p.id = d.party
            LEFT JOIN warehouse wh ON wh.id = d.warehouse
            LEFT JOIN {MEMBERS} m ON m.account = d.maker
            LEFT JOIN fund f ON f.id = d.paid_fund
            {source}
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
    return {
        "rows": [_clean_decimals(dict(r)) for r in rows],
        "page": page,
        "size": size,
        "kind": kind,
        "detail": False,
        **_clean_decimals(dict(sums)),
    }


def _period_text(since: dt.date | None, until: dt.date | None) -> str:
    if since and until:
        return f"{since} 至 {until}"
    if since:
        return f"{since} 起"
    if until:
        return f"截至 {until}"
    return "全部日期"


@route(
    router, "GET", "/export", "sale.view",
    response_class=Response,
    responses={200: {"description": "零售小票或商品明细 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_tickets(
    w: Work,
    kind: Literal["sale", "sale_return"] = "sale",
    detail: bool = False,
    q: str = "",
    warehouse: int | None = None,
    party: int | None = None,
    maker: int | None = None,
    fund: int | None = None,
    category: int | None = None,
    brand: str = "",
    note: str = "",
    doc_note: str = "",
    line_note: str = "",
    product_note: str = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    status: Literal["", "done", "void"] = "",
):
    """导出零售小票或商品明细 Excel，复用列表查询口径、权限与范围隔离。"""
    w.need("sale.view")
    from . import sheets

    first: dict | None = None

    async def read_page(page: int):
        nonlocal first
        res = await tickets(
            w, kind=kind, detail=detail, q=q, warehouse=warehouse, party=party,
            maker=maker, fund=fund, category=category, brand=brand, note=note,
            doc_note=doc_note, line_note=line_note, product_note=product_note,
            since=since, until=until, status=status, page=page, size=EXPORT_PAGE_SIZE,
        )
        if first is None:
            first = res
        return res

    rows = await sheets.everything(read_page, EXPORT_LIMIT)
    meta = first or {"tickets": 0, "count": 0}
    is_sale = kind == "sale"
    see_cost = w.cost
    title = ("零售小票明细" if detail else "零售小票") if is_sale else ("零售退货明细" if detail else "零售退货小票")
    shop = w.settings.get("print_title") or w.me["tenant_name"]
    state_text = "已作废单据" if status == "void" else "有效单据"
    count_text = f"共 {meta['tickets']} 张（{meta['count']} 条明细）" if detail else f"共 {meta['tickets']} 张"
    note_parts = [title, shop, _period_text(since, until), state_text, count_text]
    if not is_sale:
        if see_cost:
            note_parts.append("退货方向：实退为退还客户金额，冲回成本、毛利影响与扣回积分均以负值表示")
        else:
            note_parts.append("退货方向：实退为退还客户金额，扣回积分以负值表示")
    book_note = "　".join(note_parts)

    if detail:
        if is_sale:
            head = (
                ["小票号", "日期", "客户", "仓库", "商品编号", "条码", "商品名称", "规格", "分类", "品牌",
                 "单位", "数量", "基本数量", "可退数量", "单价", "折扣%", "赠品", "原金额", "整单优惠分摊", "实收额"]
                + (["成本", "毛利"] if see_cost else [])
                + ["结算账户", "积分", "制单人", "状态", "单据备注", "商品备注", "商品档案备注"]
            )
            data = [
                [
                    str(x["no"]), x["date"], str(x["party_name"] or "散客"), str(x["warehouse_name"] or ""),
                    str(x["code"] or ""), str(x["barcode"] or ""), str(x["name"] or ""), str(x["spec"] or ""),
                    str(x["category_name"] or ""), str(x["brand"] or ""), str(x["unit"] or ""),
                    x["qty"], x["base"], x["left_qty"], ZERO if x["gift"] else x["price"], x["rate"],
                    "是" if x["gift"] else "", x["amount"], x["discount_share"], x["net"],
                    *([x["cost"], x["profit"]] if see_cost else []),
                    str(x["paid_fund_name"] or ""), x["points"], str(x["maker_name"] or ""),
                    STATE_LABELS.get(x["status"], x["status"]), str(x["doc_note"] or ""), str(x["note"] or ""),
                    str(x["product_note"] or ""),
                ]
                for x in rows
            ]
        else:
            head = (
                ["退货小票号", "原小票号", "日期", "客户", "仓库", "商品编号", "条码", "商品名称", "规格", "分类", "品牌",
                 "单位", "退货数量", "基本数量", "单价", "折扣%", "赠品", "原金额", "整单优惠分摊", "实退额"]
                + (["冲回成本", "毛利影响"] if see_cost else [])
                + ["退款账户", "积分变动", "制单人", "状态", "单据备注", "商品备注", "商品档案备注"]
            )
            data = [
                [
                    str(x["no"]), str(x["src_no"] or ""), x["date"], str(x["party_name"] or "散客"), str(x["warehouse_name"] or ""),
                    str(x["code"] or ""), str(x["barcode"] or ""), str(x["name"] or ""), str(x["spec"] or ""),
                    str(x["category_name"] or ""), str(x["brand"] or ""), str(x["unit"] or ""),
                    x["qty"], x["base"], ZERO if x["gift"] else x["price"], x["rate"],
                    "是" if x["gift"] else "", x["amount"], x["discount_share"], x["net"],
                    *([x["cost"], x["profit"]] if see_cost else []),
                    str(x["paid_fund_name"] or ""), x["points"], str(x["maker_name"] or ""),
                    STATE_LABELS.get(x["status"], x["status"]), str(x["doc_note"] or ""), str(x["note"] or ""),
                    str(x["product_note"] or ""),
                ]
                for x in rows
            ]
    else:
        brief = lambda x: f"{x['brief']} 等 {x['lines']} 种" if x["lines"] > 3 else str(x["brief"] or "")
        if is_sale:
            head = (
                ["小票号", "日期", "客户", "仓库", "商品", "数量", "已退数量", "可退数量", "原金额", "整单优惠", "实收"]
                + (["成本", "毛利"] if see_cost else [])
                + ["结算账户", "积分", "制单人", "状态", "单据备注"]
            )
            data = [
                [
                    str(x["no"]), x["date"], str(x["party_name"] or "散客"), str(x["warehouse_name"] or ""),
                    brief(x), x["qty"], x["returned_qty"], x["left_qty"], x["goods"], x["discount"], x["paid"],
                    *([x["cost"], x["profit"]] if see_cost else []),
                    str(x["paid_fund_name"] or ""), x["points"], str(x["maker_name"] or ""),
                    STATE_LABELS.get(x["status"], x["status"]), str(x["note"] or ""),
                ]
                for x in rows
            ]
        else:
            head = (
                ["退货小票号", "原小票号", "日期", "客户", "仓库", "商品", "退货数量", "原金额", "整单优惠", "实退"]
                + (["冲回成本", "毛利影响"] if see_cost else [])
                + ["退款账户", "积分变动", "制单人", "状态", "单据备注"]
            )
            data = [
                [
                    str(x["no"]), str(x["src_no"] or ""), x["date"], str(x["party_name"] or "散客"), str(x["warehouse_name"] or ""),
                    brief(x), x["qty"], x["goods"], x["discount"], x["paid"],
                    *([x["cost"], x["profit"]] if see_cost else []),
                    str(x["paid_fund_name"] or ""), x["points"], str(x["maker_name"] or ""),
                    STATE_LABELS.get(x["status"], x["status"]), str(x["note"] or ""),
                ]
                for x in rows
            ]

    return await sheets.sheet(title, head, data, book_note)
