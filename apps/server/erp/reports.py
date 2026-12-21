"""库存查询、首页和报表。报表全部从已审核的单据和流水算出来，不另存一份。"""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, Response

from .auth import route
from .inventory_flow import (
    FLOW_FROM, FLOW_SOURCE, KIND_LABELS, inventory_like, inventory_words, matching_products, require_inventory,
)
from .catalog import Page, Size, words
from .db import ZONE, Args, Work
from .docs import DOC_HANDLERS, mine
from .report_scope import DOC_MAKER, SALES_STAFF
from .rules import DOCS, ZERO, Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
UNIT_PRICE = Decimal("0.0001")
MOVES_FROM = f"""{FLOW_FROM}
    JOIN warehouse h ON h.id = m.warehouse
    LEFT JOIN party t ON t.id = coalesce(d.party, rt.party)
    LEFT JOIN {SALES_STAFF} mk ON mk.account = {DOC_MAKER}
    LEFT JOIN category c ON c.id = p.category"""
AFTER_COST_SCOPE_NOTE = "成本按全公司移动平均核算，当前仅授权部分仓库，无法精确重建单仓结存成本，已隐藏"
AFTER_COST_MULTI_NOTE = "成本按全公司移动平均核算，涉及多仓流水的单仓结存成本无法精确重建，已隐藏"


# ---------- 库存 ----------

@route(router, "GET", "/stock", "stock.view")
async def stock(w: Work, q: str = "", warehouse: int | None = None, category: int | None = None, state: Literal["", "low", "zero", "have", "minus"] = "", page: Page = 1, size: Size = 30):
    a = Args(w.warehouses, warehouse)
    where = ["p.active", *words(a, q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")]
    if category is not None:
        where.append(f"p.category = {a(category)}")
    inner = f"""SELECT p.id, p.code, p.name, p.spec, p.unit, p.image, p.low_stock, p.category, coalesce(x.qty, 0) AS qty, x.parts, k.qty AS all_qty, k.value AS all_value,
        (SELECT json_agg(json_build_object('name', u.name, 'factor', u.factor::text) ORDER BY u.factor DESC) FROM product_unit u WHERE u.product = p.id) AS units
        FROM product p LEFT JOIN product_cost k ON k.product = p.id
        LEFT JOIN LATERAL (SELECT sum(s.qty) AS qty, json_agg(json_build_object('warehouse', h.name, 'qty', trim_scale(s.qty)::text) ORDER BY h.is_default DESC, h.id) FILTER (WHERE s.qty <> 0) AS parts
            FROM stock s JOIN warehouse h ON h.id = s.warehouse WHERE s.product = p.id AND ($2::bigint IS NULL OR s.warehouse = $2) AND ($1::bigint[] IS NULL OR s.warehouse = ANY($1))) x ON true
        WHERE {' AND '.join(where)}"""
    pick = {"": "true", "low": "low_stock > 0 AND qty < low_stock", "zero": "qty = 0", "have": "qty > 0", "minus": "qty < 0"}[state]
    value = "CASE WHEN all_qty <> 0 THEN round(all_value * qty / all_qty, 2) ELSE 0 END"
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, coalesce(sum(qty), 0) AS qty, coalesce(sum({value}), 0) AS value FROM ({inner}) t WHERE {pick}", *a.values)
    rows = await w.db.fetch(f"SELECT *, {value} AS value, CASE WHEN all_qty > 0 THEN round(all_value / all_qty, 4) END AS cost FROM ({inner}) t WHERE {pick} ORDER BY {'qty - low_stock, ' if state == 'low' else ''}id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}", *a.values)
    out = []
    for r in rows:
        x = dict(r)
        x.pop("all_qty"), x.pop("all_value")
        if not w.cost:
            x.pop("value"), x.pop("cost")
        out.append(x)
    total = dict(sums)
    if not w.cost:
        total.pop("value")
    return {"rows": out, "page": page, "size": size, **total}


async def _moves_after_cost(w: Work, products: list[int], ids: list[int]) -> dict[int, Decimal | None]:
    """按真实流水顺序重建单仓结存成本：仅当该商品截至本批次一直只在当前单一仓库流转时才可精确还原。"""
    rows = await w.db.fetch(
        """WITH base AS (
            SELECT m.id, m.product, m.warehouse, m.at, m.cost, m.doc, m.undo,
                   CASE WHEN lag(m.doc) OVER (PARTITION BY m.product ORDER BY m.at, m.id) IS DISTINCT FROM m.doc
                          OR lag(m.undo) OVER (PARTITION BY m.product ORDER BY m.at, m.id) IS DISTINCT FROM m.undo
                          OR m.doc IS NULL
                        THEN 1 ELSE 0 END AS is_new
            FROM stock_move m
            WHERE m.product = ANY($1::bigint[])
        ),
        batched AS (
            SELECT id, product, warehouse, at, cost,
                   sum(is_new) OVER (PARTITION BY product ORDER BY at, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS batch_no,
                   sum(cost) OVER (PARTITION BY product ORDER BY at, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS run_cost
            FROM base
        ),
        calc AS (
            SELECT id, warehouse, run_cost,
                   min(warehouse) OVER (PARTITION BY product ORDER BY batch_no RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS min_wh,
                   max(warehouse) OVER (PARTITION BY product ORDER BY batch_no RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS max_wh,
                   sum(CASE WHEN warehouse IS NULL THEN cost ELSE 0 END) OVER (PARTITION BY product, batch_no) AS batch_fix,
                   max(CASE WHEN warehouse IS NOT NULL THEN id END) OVER (PARTITION BY product, batch_no) AS last_wh_id
            FROM batched
        )
        SELECT id,
               CASE WHEN warehouse IS NOT NULL
                     AND min_wh = max_wh
                     AND min_wh = warehouse
                     AND (id = last_wh_id OR batch_fix = 0)
                    THEN run_cost + CASE WHEN id = last_wh_id THEN batch_fix ELSE 0 END
               END AS after_cost
        FROM calc
        WHERE id = ANY($2::bigint[])""",
        products,
        ids,
    )
    return {r["id"]: r["after_cost"] for r in rows}


@route(router, "GET", "/stock/moves", "stock.view")
async def moves(
    w: Work,
    product: int | None = None,
    warehouse: int | None = None,
    kind: str = "",
    source: str = "",
    product_q: str = "",
    product_note: str = "",
    doc_note: str = "",
    brand: str = "",
    match_products: bool = False,
    category: int | None = None,
    party: int | None = None,
    account: int | None = None,
    q: str = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 30,
):
    w.need("stock.view")
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    whs = getattr(w, "stock_warehouses", w.warehouses)
    a = Args(whs)
    where = ["m.warehouse IS NOT NULL", "($1::bigint[] IS NULL OR m.warehouse = ANY($1))"]
    for col, v in (("m.product", product), ("m.warehouse", warehouse), ("p.category", category)):
        if v is not None:
            where.append(f"{col} = {a(v)}")
    if kind:
        where.append(f"m.kind = ANY({a(kind.split(','))}::text[])")
    if source:
        where.append(f"({FLOW_SOURCE}) = {a(source)}")
    if brand.strip():
        where.append(f"p.brand = {a(brand.strip())}")
    where += inventory_words(a, product_q, "p.name", "p.code", "p.spec", "p.barcode", "p.pinyin", "p.brand")
    where += inventory_words(a, product_note, "p.note")
    if match_products and (account is not None or doc_note.strip()):
        # 来自收发存的来源行。制单人和备注用于选商品，来源用于查这些商品的流水。
        require_inventory(w)
        where.append(matching_products(
            w, a, whs=whs, warehouse=warehouse, since=since, until=until,
            maker=account, note_tokens=doc_note.split()[:5],
        ))
        account, doc_note = None, ""
    if since:
        where.append(f"m.date >= {a(since)}")
    if until:
        where.append(f"m.date <= {a(until)}")
    if party is not None or account is not None or q.strip() or doc_note.strip():
        # 单号、备注、制单人与往来单位的筛选严格受限于当前账号对原单的可见权限，防止借隐藏条件反推受限单据
        doc_kinds = [k for k, v in DOCS.items() if w.can(v.module + ".view")]
        vis_parts = ["d.no IS NOT NULL", f"m.kind = ANY({a(doc_kinds)}::text[])"]
        if w.own:
            vis_parts.append(f"coalesce({a(w.account)} IN ({DOC_HANDLERS}), false)")
        doc_vis = "(" + " AND ".join(vis_parts) + ")"
        party_vis = doc_vis if w.can("sale.view") else f"({doc_vis} AND coalesce(rt.kind, '') <> 'exchange')"
        if party is not None:
            where.append(f"({party_vis} AND coalesce(d.party, rt.party) = {a(party)})")
        if account is not None:
            where.append(f"({doc_vis} AND {DOC_MAKER} = {a(account)})")
        for token in doc_note.split()[:5]:
            p = a(inventory_like(token))
            where.append(f"({doc_vis} AND d.note ILIKE {p} ESCAPE '\\')")
        for token in q.split()[:5]:
            p = a(inventory_like(token))
            where.append(
                f"(p.brand ILIKE {p} ESCAPE '\\'"
                f" OR ({doc_vis} AND (d.no ILIKE {p} ESCAPE '\\' OR d.note ILIKE {p} ESCAPE '\\' OR coalesce(mk.name, '') ILIKE {p} ESCAPE '\\'))"
                f" OR ({party_vis} AND (coalesce(t.name, '') ILIKE {p} ESCAPE '\\' OR coalesce(t.pinyin, '') ILIKE {p} ESCAPE '\\')))"
            )
    cond = " AND ".join(where)
    # 反审核的两头都不算进来，合计才是真正进出了多少
    sums = await w.db.fetchrow(
        f"""SELECT count(*) AS count,
            coalesce(sum(m.qty) FILTER (WHERE (m.qty > 0) <> m.undo), 0) AS came,
            coalesce(-sum(m.qty) FILTER (WHERE (m.qty > 0) = m.undo), 0) AS went,
            coalesce(sum(m.cost) FILTER (WHERE (m.qty > 0) <> m.undo), 0) AS came_cost,
            coalesce(-sum(m.cost) FILTER (WHERE (m.qty > 0) = m.undo), 0) AS went_cost
            {MOVES_FROM} WHERE {cond}""",
        *a.values,
    )
    rows = await w.db.fetch(
        f"""SELECT m.id, m.at, m.date, m.kind, {FLOW_SOURCE} AS source, m.undo, m.product, m.warehouse,
            m.qty, m.cost, m.after, m.doc,
            d.no, d.note, {DOC_HANDLERS},
            p.code, p.name AS product_name, p.spec, p.brand, p.barcode, p.unit, p.image, p.note AS product_note,
            c.name AS category_name,
            h.name AS warehouse_name,
            t.name AS party_name,
            mk.name AS maker_name
            {MOVES_FROM}
            WHERE {cond} ORDER BY {'' if product is None else 'm.at DESC, '}m.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    after_costs: dict[int, Decimal | None] = {}
    if w.cost and whs is None and rows:
        after_costs = await _moves_after_cost(w, sorted({r["product"] for r in rows}), [r["id"] for r in rows])
    out = []
    for r in rows:
        x = dict(r) | {"name": ("反审核" if r["undo"] else "") + KIND_LABELS.get(r["source"], r["source"])}
        see_doc = bool(r["no"] and r["kind"] in DOCS and w.can(DOCS[r["kind"]].module + ".view") and mine(w, r))
        if not see_doc:        # 数量能看，是哪张单、卖给谁、谁制单和备注就不给看
            x |= {"doc": None, "no": None, "party_name": None, "maker_name": None, "note": None}
        elif r["source"] == "exchange" and not w.can("sale.view"):
            x["party_name"] = None
        x.pop("maker", None)
        x.pop("prepared_by", None)
        x.pop("salesman", None)
        if x["qty"] == 0:
            x["qty"] = ZERO
        if x["after"] == 0:
            x["after"] = ZERO
        if w.cost:
            cost_val = ZERO if x["cost"] == 0 else x["cost"]
            x["cost"] = cost_val
            if x["qty"] != 0:
                uc = (cost_val / x["qty"]).quantize(UNIT_PRICE, ROUND_HALF_UP)
                x["unit_cost"] = ZERO if uc == 0 else uc
            else:
                x["unit_cost"] = None
            ac = after_costs.get(r["id"]) if whs is None else None
            x["after_cost"] = None if ac is None else (ZERO if ac == 0 else ac)
        else:
            x.pop("cost", None)
        out.append(x)
    total = dict(sums)
    for k in ("came", "went"):
        if total[k] == 0:
            total[k] = ZERO
    if w.cost:
        for k in ("came_cost", "went_cost"):
            if total[k] == 0:
                total[k] = ZERO
        if whs is not None:
            total["after_cost_note"] = AFTER_COST_SCOPE_NOTE
        elif any(x["after_cost"] is None for x in out):
            total["after_cost_note"] = AFTER_COST_MULTI_NOTE
        else:
            total["after_cost_note"] = ""
    else:
        total.pop("came_cost", None)
        total.pop("went_cost", None)
    return {"rows": out, "page": page, "size": size, **total}


def _move_export_note(w: Work, since: dt.date | None, until: dt.date | None, count: int, cost_note: str) -> str:
    title = w.settings.get("print_title") or w.me["tenant_name"]
    if since and until:
        span = f"{since} 至 {until}"
    elif since:
        span = f"{since} 起"
    elif until:
        span = f"截至 {until}"
    else:
        span = "全部日期"
    parts = ["商品收发明细", title, span, f"共 {count} 条", "商品档案备注为当前资料备注，非历史单据行备注"]
    if w.cost and cost_note:
        parts.append(cost_note)
    return "　".join(parts)


@route(
    router,
    "GET",
    "/export/stock-moves",
    "stock.view",
    response_class=Response,
    responses={200: {"description": "商品收发明细 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_stock_moves(
    w: Work,
    product: int | None = None,
    warehouse: int | None = None,
    kind: str = "",
    source: str = "",
    product_q: str = "",
    product_note: str = "",
    doc_note: str = "",
    brand: str = "",
    match_products: bool = False,
    category: int | None = None,
    party: int | None = None,
    account: int | None = None,
    q: str = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
):
    from . import sheets

    w.need("stock.view")
    cost_note = ""

    async def read_page(page: int):
        nonlocal cost_note
        res = await moves(
            w,
            product=product,
            warehouse=warehouse,
            kind=kind,
            source=source,
            product_q=product_q,
            product_note=product_note,
            doc_note=doc_note,
            brand=brand,
            match_products=match_products,
            category=category,
            party=party,
            account=account,
            q=q,
            since=since,
            until=until,
            page=page,
            size=500,
        )
        if res.get("after_cost_note") and not cost_note:
            cost_note = res["after_cost_note"]
        return res

    rows = await sheets.everything(read_page, 20000)
    head = [
        "时间", "单据日期", "业务类型", "业务单号", "仓库",
        "商品编号", "商品名称", "规格", "品牌", "类别", "条码", "单位",
        "往来单位", "制单人", "变动数量", "结存数量",
        *(["单位成本", "金额", "结存成本"] if w.cost else []),
        "单据备注", "商品档案备注",
    ]
    body = [
        [
            x["at"].astimezone(ZONE).strftime("%Y-%m-%d %H:%M:%S") if isinstance(x["at"], dt.datetime) else str(x["at"]),
            x["date"].isoformat() if isinstance(x["date"], dt.date) else str(x["date"]),
            x["name"],
            x["no"] or "",
            x["warehouse_name"],
            x["code"],
            x["product_name"],
            x["spec"],
            x["brand"],
            x["category_name"] or "",
            x["barcode"],
            x["unit"],
            x["party_name"] or "",
            x["maker_name"] or "",
            x["qty"],
            x["after"],
            *([x["unit_cost"], x["cost"], x["after_cost"]] if w.cost else []),
            x["note"] or "",
            x["product_note"] or "",
        ]
        for x in rows
    ]
    note = _move_export_note(w, since, until, len(rows), cost_note)
    if match_products and (account is not None or doc_note.strip()):
        note += "　按制单人或单据备注筛选商品后，再列出这些商品在当前范围内的流水"
    return await sheets.sheet("商品收发明细", head, body, note)


@route(router, "GET", "/reports/flow", "report.view")
async def flow(w: Work, since: dt.date, until: dt.date, q: str = "", warehouse: int | None = None, page: Page = 1, size: Size = 50):
    """收发存：期初 + 进来的 − 出去的 = 期末。"""
    if w.own:
        raise Stop(403, "这张表看的是所有人的单，你只能看自己经手的")
    a = Args(w.warehouses, warehouse, since, until)
    cond = " AND ".join(["true", *words(a, q, "p.name", "p.code", "p.spec", "p.pinyin")])
    inner = f"""SELECT p.id, p.code, p.name, p.spec, p.unit, coalesce(sum(m.qty) FILTER (WHERE m.date < $3), 0) AS start, coalesce(sum(m.qty) FILTER (WHERE m.date >= $3 AND m.kind IN ('purchase', 'purchase_return')), 0) AS bought,
        coalesce(-sum(m.qty) FILTER (WHERE m.date >= $3 AND m.kind IN ('sale', 'sale_return')), 0) AS sold, coalesce(sum(m.qty) FILTER (WHERE m.date >= $3 AND m.kind NOT IN ('purchase', 'purchase_return', 'sale', 'sale_return')), 0) AS other,
        coalesce(sum(m.qty), 0) AS left, coalesce(sum(m.cost), 0) AS value
        FROM product p JOIN stock_move m ON m.product = p.id AND m.date <= $4 AND m.warehouse IS NOT NULL AND ($2::bigint IS NULL OR m.warehouse = $2) AND ($1::bigint[] IS NULL OR m.warehouse = ANY($1))
        WHERE {cond} GROUP BY p.id, p.code, p.name, p.spec, p.unit"""
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, coalesce(sum(start), 0) AS start, coalesce(sum(bought), 0) AS bought, coalesce(sum(sold), 0) AS sold, coalesce(sum(other), 0) AS other, coalesce(sum(left_), 0) AS left FROM (SELECT t.*, t.left AS left_ FROM ({inner}) t) u", *a.values)
    rows = await w.db.fetch(f"SELECT * FROM ({inner}) t ORDER BY abs(sold) DESC, id LIMIT {a(size)} OFFSET {a((page - 1) * size)}", *a.values)
    out = [dict(r) for r in rows]
    for x in out:
        x.pop("value")
    return {"rows": out, "page": page, "size": size, **sums}


# ---------- 销售和进货 ----------

GROUPS = {
    "product": ("l.product", "max(p.name)", "max(p.spec)", "max(p.unit)"),
    "category": ("p.category", "coalesce(max(g.name), '未分类')", "''", "''"),
    "brand": ("p.brand", "coalesce(nullif(p.brand, ''), '未填品牌')", "''", "''"),
    "party": ("d.party", "max(t.name)", "''", "''"),
    "salesman": ("d.salesman", "coalesce(max(m.name), '未指定')", "''", "''"),
    "warehouse": ("d.warehouse", "max(h.name)", "''", "''"),
    "day": ("d.date", "to_char(d.date, 'YYYY-MM-DD')", "''", "''"),
    "month": ("to_char(d.date, 'YYYY-MM')", "to_char(d.date, 'YYYY-MM')", "''", "''"),
}


async def trade(w: Work, side: str, group: str, since, until, q, party, salesman, warehouse, category, product, page, size, sort):
    if group not in GROUPS:
        raise Stop(422, "不支持这种汇总方式")
    key, name, spec, unit = GROUPS[group]
    a = Args([side, side + "_return"], since, until)
    where = ["d.status = 'done'", "d.type = ANY($1)", "d.date BETWEEN $2 AND $3"]
    for col, v in (("d.party", party), ("d.salesman", salesman), ("d.warehouse", warehouse), ("p.category", category), ("l.product", product)):
        if v is not None:
            where.append(f"{col} = {a(v)}")
    where += words(a, q, "p.name", "p.code", "p.pinyin", "t.name", "t.pinyin")
    if w.own:
        where.append(f"{a(w.account)} IN (d.maker, d.salesman)")
    if w.warehouses is not None:
        where.append(f"d.warehouse = ANY({a(w.warehouses)})")
    inner = f"""SELECT {key} AS key, {name} AS name, {spec} AS spec, {unit} AS unit, count(DISTINCT d.id) FILTER (WHERE d.type = '{side}') AS docs,
        sum(CASE WHEN d.type = '{side}' THEN l.base ELSE -l.base END) AS qty, sum(CASE WHEN d.type = '{side}' THEN l.net ELSE -l.net END) AS amount,
        sum(CASE WHEN d.type = '{side}' THEN l.cost ELSE -l.cost END) AS cost, coalesce(sum(l.net) FILTER (WHERE d.type <> '{side}'), 0) AS returned
        FROM doc d JOIN doc_line l ON l.doc = d.id JOIN product p ON p.id = l.product LEFT JOIN category g ON g.id = p.category LEFT JOIN party t ON t.id = d.party LEFT JOIN member m ON m.account = d.salesman LEFT JOIN warehouse h ON h.id = d.warehouse
        WHERE {' AND '.join(where)} GROUP BY {key}"""
    if sort == "profit":
        w.need_cost()
    order = {"amount": "amount DESC", "qty": "qty DESC", "profit": "amount - cost DESC", "name": "key DESC"}.get(sort, "amount DESC")
    if group in ("day", "month"):
        order = "key DESC"
    sums = await w.db.fetchrow(f"SELECT count(*) AS count, coalesce(sum(qty), 0) AS qty, coalesce(sum(amount), 0) AS amount, coalesce(sum(cost), 0) AS cost, coalesce(sum(returned), 0) AS returned FROM ({inner}) t", *a.values)
    rows = await w.db.fetch(f"SELECT * FROM ({inner}) t ORDER BY {order} NULLS LAST, key LIMIT {a(size)} OFFSET {a((page - 1) * size)}", *a.values)
    out = [dict(r) for r in rows]
    total = dict(sums)
    for x in (*out, total):
        if side == "sale" and w.cost:
            x["profit"] = x["amount"] - x["cost"]
        else:
            x.pop("cost")
    return {"rows": out, "page": page, "size": size, "group": group, **total}


@route(router, "GET", "/reports/sales", "report.view")
async def sales(w: Work, since: dt.date, until: dt.date, group: str = "product", q: str = "", party: int | None = None, salesman: int | None = None, warehouse: int | None = None, category: int | None = None,
                product: int | None = None, sort: str = "amount", page: Page = 1, size: Size = 50):
    return await trade(w, "sale", group, since, until, q, party, salesman, warehouse, category, product, page, size, sort)


@route(router, "GET", "/reports/purchases", "report.view")
async def purchases(w: Work, since: dt.date, until: dt.date, group: str = "product", q: str = "", party: int | None = None, warehouse: int | None = None, category: int | None = None, product: int | None = None,
                    sort: str = "amount", page: Page = 1, size: Size = 50):
    w.need_cost()
    return await trade(w, "purchase", group, since, until, q, party, None, warehouse, category, product, page, size, sort)


@route(router, "GET", "/reports/profit", "report.view")
async def profit(w: Work, since: dt.date, until: dt.date):
    """经营情况：赚了多少、花在哪、最后剩多少。按单据日期算，不管钱收没收到。"""
    w.need_cost()
    if w.own or w.warehouses is not None:
        raise Stop(403, "这张表看的是整个企业，你的范围只有一部分")
    docs = {r["type"]: r for r in await w.db.fetch("SELECT type, sum(total) AS total, sum(cost) AS cost, count(*) AS n FROM doc WHERE status = 'done' AND date BETWEEN $1 AND $2 GROUP BY type", since, until)}
    cash = {r["type"]: r for r in await w.db.fetch("SELECT type, sum(amount) AS amount, sum(discount) AS discount FROM cash WHERE status = 'done' AND date BETWEEN $1 AND $2 GROUP BY type", since, until)}
    items = await w.db.fetch("SELECT c.type, i.name, sum(c.amount) AS amount FROM cash c JOIN cash_item i ON i.id = c.item WHERE c.status = 'done' AND c.date BETWEEN $1 AND $2 GROUP BY c.type, i.name ORDER BY 3 DESC", since, until)
    other = await w.db.fetchrow("""SELECT coalesce(sum(m.cost) FILTER (WHERE m.kind = 'count'), 0) AS counted, coalesce(-sum(m.cost) FILTER (WHERE m.kind = 'stock_out'), 0) AS out,
        coalesce(sum(m.cost) FILTER (WHERE m.kind = 'stock_in' AND d.reason <> 'opening'), 0) AS came, coalesce(sum(m.cost) FILTER (WHERE m.kind = 'fix'), 0) AS fix FROM stock_move m LEFT JOIN doc d ON d.id = m.doc WHERE m.date BETWEEN $1 AND $2""", since, until)
    t = lambda k, f: docs[k][f] if k in docs else ZERO
    c = lambda k, f: cash[k][f] if k in cash else ZERO
    revenue, cost = t("sale", "total") - t("sale_return", "total"), t("sale", "cost") - t("sale_return", "cost")
    gross = revenue - cost
    net = gross + c("income", "amount") - c("expense", "amount") - c("receive", "discount") + c("pay", "discount") + other["counted"] - other["out"] + other["came"] + other["fix"]
    return {"sale": t("sale", "total"), "sale_return": t("sale_return", "total"), "revenue": revenue, "cost": cost, "gross": gross, "income": c("income", "amount"), "expense": c("expense", "amount"),
            "receive_discount": c("receive", "discount"), "pay_discount": c("pay", "discount"), "counted": other["counted"], "stock_out": other["out"], "stock_in": other["came"], "fix": other["fix"], "net": net,
            "items": [dict(r) for r in items], "orders": docs["sale"]["n"] if "sale" in docs else 0}


# ---------- 首页 ----------

@route(router, "GET", "/home")
async def home(w: Work):
    """每个人看到的是自己权限和范围内的数。"""
    out, day, month = {"today": w.today}, w.today, w.today.replace(day=1)
    scope = "($1::bigint[] IS NULL OR warehouse = ANY($1)) AND ($2::bigint IS NULL OR $2 IN (maker, salesman))"
    args = (w.warehouses, w.account if w.own else None)
    if w.can("sale.view"):
        rows = await w.db.fetch(f"""SELECT date, sum(CASE type WHEN 'sale' THEN total ELSE -total END) AS amount, sum(CASE type WHEN 'sale' THEN cost ELSE -cost END) AS cost, count(*) FILTER (WHERE type = 'sale') AS docs
            FROM doc WHERE type IN ('sale', 'sale_return') AND status = 'done' AND date >= $3 AND {scope} GROUP BY date""", *args, min(month, day - dt.timedelta(days=29)))
        by = {r["date"]: r for r in rows}
        days = [day - dt.timedelta(days=i) for i in range(29, -1, -1)]
        out["trend"] = [{"date": d, "amount": by[d]["amount"] if d in by else ZERO} | ({"profit": by[d]["amount"] - by[d]["cost"] if d in by else ZERO} if w.cost else {}) for d in days]
        for name, pick in (("day", [r for r in rows if r["date"] == day]), ("yesterday", [r for r in rows if r["date"] == day - dt.timedelta(days=1)]), ("month", [r for r in rows if r["date"] >= month])):
            amount, cost = sum((r["amount"] for r in pick), ZERO), sum((r["cost"] for r in pick), ZERO)
            out[name] = {"amount": amount, "docs": sum(r["docs"] for r in pick)} | ({"profit": amount - cost} if w.cost else {})
        top = await w.db.fetch(f"""SELECT l.product AS id, max(l.name) AS name, (SELECT p.unit FROM product p WHERE p.id = l.product) AS unit, sum(CASE d.type WHEN 'sale' THEN l.base ELSE -l.base END) AS qty, sum(CASE d.type WHEN 'sale' THEN l.net ELSE -l.net END) AS amount
            FROM (SELECT id, type FROM doc WHERE type IN ('sale', 'sale_return') AND status = 'done' AND date >= $3 AND {scope}) d JOIN doc_line l ON l.doc = d.id GROUP BY l.product ORDER BY amount DESC LIMIT 5""", *args, month)
        out["top"] = [dict(r) for r in top]
    if w.can("stock.view") and w.cost and w.warehouses is None:
        out["stock_value"] = await w.db.fetchval("SELECT coalesce(sum(value), 0) FROM product_cost")
    if w.can("cash.view"):
        out["receivable"] = await w.db.fetchval("SELECT coalesce(sum(balance), 0) FROM party WHERE kind = 'customer' AND balance > 0 AND ($1::bigint IS NULL OR salesman IS NULL OR salesman = $1)", args[1])
        if w.cost:
            out["payable"] = await w.db.fetchval("SELECT coalesce(sum(balance), 0) FROM party WHERE kind = 'supplier' AND balance > 0")
        if not w.own:
            out["funds"] = await w.db.fetchval("SELECT coalesce(sum(balance), 0) FROM fund WHERE active")
    out["todo"] = await todos(w)
    out["ready"] = {"products": bool(await w.db.fetchval("SELECT 1 FROM product LIMIT 1")), "docs": bool(await w.db.fetchval("SELECT 1 FROM doc WHERE type = 'sale' LIMIT 1"))}
    return out


async def todos(w: Work) -> list[dict]:
    """首页和手机提醒只查当前岗位能看的待办。"""
    scope = "($1::bigint[] IS NULL OR warehouse = ANY($1)) AND ($2::bigint IS NULL OR $2 IN (maker, salesman))"
    args = (w.warehouses, w.account if w.own else None)
    todo = []
    seen = [t for t, k in DOCS.items() if t != "debt" and w.can(k.module + ".view")]
    for r in await w.db.fetch(f"SELECT type, count(*) AS n FROM doc WHERE status = 'draft' AND type = ANY($3) AND {scope} GROUP BY type ORDER BY type", *args, seen):
        todo.append({"type": r["type"], "name": DOCS[r["type"]].name + "待审核", "count": r["n"], "to": f"/docs/{r['type']}?status=draft"})
    for t, name in (("sale_order", "订单待发货"), ("purchase_order", "订单待到货")):
        if t in seen and (n := await w.db.fetchval(f"SELECT count(*) FROM doc WHERE type = $3 AND status = 'done' AND NOT closed AND EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = doc.id AND l.done < l.base) AND {scope}", *args, t)):
            todo.append({"type": t, "name": name, "count": n, "to": f"/docs/{t}?progress=open"})
    if w.can("stock.view"):
        low = await w.db.fetchval("SELECT count(*) FROM product p WHERE p.active AND p.low_stock > 0 AND coalesce((SELECT sum(qty) FROM stock s WHERE s.product = p.id AND ($1::bigint[] IS NULL OR s.warehouse = ANY($1))), 0) < p.low_stock", w.warehouses)
        if low:
            todo.append({"type": "low", "name": "库存不足的商品", "count": low, "to": "/stock?state=low"})
    return todo


@route(router, "GET", "/home/reminders")
async def reminders(w: Work):
    """后台只需比较分类数量，暂停或换企业沿用正常鉴权。"""
    items = await todos(w)
    return {"scope": f"{w.account}:{w.company}", "counts": {i["to"]: i["count"] for i in items}}
