"""员工与业务员提成：版本化方案设置、按净销售额或毛利计提与明细报表（只读计算，不生成工资或资金流水）。"""
import datetime as dt
import hashlib
import json
import secrets
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from . import engine
from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work, plain
from .docs import DOC_HANDLERS
from .report_scope import DOC_MAKER, LINE_WAREHOUSE, MEMBERS, SALES_STAFF
from .rules import DOCS, ZERO, Stop

router = APIRouter(prefix="/api")
ROUNDING = "per_doc_half_up"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 500
Sort = Literal["", "commission", "net_sales", "net_qty", "profit", "docs", "date"]


def _num(x: Decimal) -> Decimal:
    return ZERO if x == 0 else x


def _iso(d: dt.date | None) -> str:
    return d.isoformat() if d is not None else ""


def _plan_text(r: dict) -> str:
    if not r.get("plan_id"):
        return "未设方案"
    scope = "个人" if r["plan_scope"] == "member" else "默认"
    basis = "净销售额" if r["plan_basis"] == "sales" else "毛利"
    return f"{scope} v{r['plan_version']} · 按{basis} {plain(r['plan_rate'])}%"


def _commission_cell(r: dict):
    return "需成本权限" if r.get("commission_masked") else _num(r["commission"])


def can_edit_plans(w: Work) -> bool:
    """提成方案影响全企业核算，需完整授权的 setting.edit（全范围、全仓库、可看成本）。"""
    return w.can("setting.edit") and w.whole and w.cost


def need_plan_edit(w: Work):
    w.need("setting.edit")
    if not w.whole:
        raise Stop(403, "提成方案作用于整个企业，你的范围只有一部分")
    w.need_cost()


def _sanitize_agg(w: Work, row: dict) -> dict:
    masked = (not w.cost) and (row.pop("profit_plan_docs", 0) > 0)
    if not w.cost:
        row.pop("cost", None)
        row.pop("profit", None)
        if masked:
            row.pop("commission", None)
    row["commission_masked"] = masked
    return row


def _sanitize_doc(w: Work, row: dict) -> dict:
    masked = (not w.cost) and (row.get("plan_basis") == "profit")
    if not w.cost:
        row.pop("cost", None)
        row.pop("profit", None)
        if masked:
            row.pop("commission", None)
    row["commission_masked"] = masked
    return row


# ---------- 提成方案 ----------

class PlanIn(BaseModel):
    key: str | None = Field(default=None, min_length=8, max_length=64)
    account: int | None = None
    basis: Literal["sales", "profit"]
    rate: Annotated[Decimal, Field(ge=0, le=100, decimal_places=4)]
    effective_from: dt.date
    effective_to: dt.date | None = None
    note: str = Field(default="", max_length=200)


class PlanDisableIn(BaseModel):
    effective_to: dt.date | None = None
    rev: int | None = None


def _plan_digest(b: PlanIn) -> str:
    payload = json.dumps(
        {
            "account": b.account,
            "basis": b.basis,
            "rate": plain(b.rate),
            "effective_from": b.effective_from.isoformat(),
            "effective_to": b.effective_to.isoformat() if b.effective_to else None,
            "note": b.note.strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.blake2b(payload.encode(), digest_size=8).hexdigest()


@route(router, "GET", "/commission/plans")
async def list_plans(
    w: Work,
    account: int | None = None,
    scope: Literal["", "default", "member"] = "",
    status: Literal["", "active", "inactive"] = "",
    page: Page = 1,
    size: Size = 50,
):
    editable = can_edit_plans(w)
    if not editable:
        w.need("report.view", "sale.view")
        if w.warehouses is not None and len(w.warehouses) == 0:
            return {"rows": [], "count": 0, "page": page, "size": size, "can_edit": False}
    a = Args()
    where = ["true"]
    if not editable and w.own:
        where.append(f"(p.account IS NULL OR p.account = {a(w.account)})")
    elif "employees" in w.scopes or "stores" in w.scopes:
        where.append(f"(p.account IS NULL OR p.account IN (SELECT account FROM {SALES_STAFF} staff))")
    if account is not None:
        where.append(f"p.account = {a(account)}")
    if scope == "default":
        where.append("p.account IS NULL")
    elif scope == "member":
        where.append("p.account IS NOT NULL")
    if status == "active":
        where.append("p.active")
    elif status == "inactive":
        where.append("NOT p.active")
    cond = " AND ".join(where)
    count = await w.db.fetchval(f"SELECT count(*) FROM commission_plan p WHERE {cond}", *a.values)
    rows = await w.db.fetch(
        f"""SELECT p.id, p.version, p.rev, p.account, m.name AS account_name, m.active AS account_active,
               p.basis, p.rate, p.effective_from, p.effective_to, p.active, p.note,
               mk.account AS maker, mk.name AS maker_name, p.created_at, p.disabled_at, db.account AS disabled_by, db.name AS disabled_by_name
            FROM commission_plan p
            LEFT JOIN {SALES_STAFF} m ON m.account = p.account
            LEFT JOIN {MEMBERS} mk ON mk.account = p.maker
            LEFT JOIN {MEMBERS} db ON db.account = p.disabled_by
            WHERE {cond}
            ORDER BY p.active DESC, (p.account IS NOT NULL) ASC, p.account ASC NULLS FIRST, p.effective_from DESC, p.version DESC, p.id DESC
            LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    return {"rows": [dict(r) for r in rows], "count": count, "page": page, "size": size, "can_edit": editable}


@route(router, "POST", "/commission/plans")
async def create_plan(w: Work, body: PlanIn):
    need_plan_edit(w)
    note = body.note.strip()
    if body.effective_to is not None and body.effective_to < body.effective_from:
        raise Stop(422, "停用日期不能早于生效日期")
    engine.check_day(w, body.effective_from, "生效日期")
    key = body.key or ("plan-" + secrets.token_hex(12))
    mark = _plan_digest(body)

    # 锁住本企业这一行，确保同时提交和版本递增完全串行、无并发竞争
    await w.db.execute("SELECT 1 FROM tenant WHERE id = $1 FOR NO KEY UPDATE", w.company)
    seen = await w.db.fetchrow(
        "SELECT id, version, rev, account, basis, rate, effective_from, effective_to, active, note, hash FROM commission_plan WHERE key = $1",
        key,
    )
    if seen:
        if seen["hash"] != mark:
            raise Stop(409, "这个提交编号已经保存过另一份方案，请刷新后重试", code="repeated", id=seen["id"])
        out = dict(seen)
        out.pop("hash")
        return out | {"repeated": True}

    target_name = "默认方案"
    if body.account is not None:
        m = await w.db.fetchrow(f"SELECT account, name, active FROM {SALES_STAFF} s WHERE account = $1", body.account)
        if m is None:
            raise Stop(422, "员工不存在" if body.account >= 0 else "业务员不存在")
        if not m["active"]:
            raise Stop(409, f"{'员工' if body.account > 0 else '业务员'}“{m['name']}”已停用")
        target_name = m["name"]

    latest = await w.db.fetchrow(
        "SELECT id, version, effective_from FROM commission_plan WHERE active AND account IS NOT DISTINCT FROM $1 ORDER BY effective_from DESC, id DESC LIMIT 1",
        body.account,
    )
    if latest and body.effective_from <= latest["effective_from"]:
        raise Stop(
            409,
            f"生效日期必须晚于当前最新版本（{latest['effective_from']}），避免改动历史期间；如需调整请使用更晚的生效日期，或先停用错误版本",
            code="effective_conflict",
        )

    ver = await w.db.fetchval(
        "SELECT coalesce(max(version), 0) + 1 FROM commission_plan WHERE account IS NOT DISTINCT FROM $1",
        body.account,
    )
    row = await w.db.fetchrow(
        """INSERT INTO commission_plan(company, version, account, basis, rate, effective_from, effective_to, key, hash, note, maker)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
           RETURNING id, version, rev, account, basis, rate, effective_from, effective_to, active, note""",
        w.company, ver, body.account, body.basis, body.rate, body.effective_from, body.effective_to, key, mark, note, w.account,
    )
    basis_name = "净销售额" if body.basis == "sales" else "毛利"
    await w.log("新增提成方案", target_name, f"v{ver} 按{basis_name} {plain(body.rate)}% 生效 {body.effective_from}")
    return dict(row)


@route(router, "POST", "/commission/plans/{ref}/disable")
async def disable_plan(w: Work, ref: int, body: PlanDisableIn):
    need_plan_edit(w)
    await w.db.execute("SELECT 1 FROM tenant WHERE id = $1 FOR NO KEY UPDATE", w.company)
    p = await w.db.fetchrow(
        f"""SELECT p.id, p.version, p.rev, p.account, p.effective_from, p.effective_to, p.active, m.name AS account_name
           FROM commission_plan p LEFT JOIN {SALES_STAFF} m ON m.account = p.account
           WHERE p.id = $1 FOR NO KEY UPDATE OF p""",
        ref,
    )
    if p is None:
        raise Stop(404, "找不到这份提成方案")

    target_name = p["account_name"] or "默认方案"
    if body.effective_to is None:
        if not p["active"]:
            return {"id": p["id"], "version": p["version"], "rev": p["rev"], "active": False, "effective_to": p["effective_to"], "repeated": True}
        if body.rev is not None and body.rev != p["rev"]:
            raise Stop(409, "这份方案刚刚被别人改过，请刷新后再试", code="changed")
        engine.check_day(w, p["effective_from"], "原方案生效日期")
        rev = await w.db.fetchval(
            "UPDATE commission_plan SET active = false, disabled_at = now(), disabled_by = $2, rev = rev + 1 WHERE id = $1 RETURNING rev",
            ref, w.account,
        )
        await w.log("停用提成方案", target_name, f"v{p['version']} 生效 {p['effective_from']}")
        return {"id": p["id"], "version": p["version"], "rev": rev, "active": False, "effective_to": p["effective_to"]}

    if not p["active"]:
        raise Stop(409, "这份方案已停用")
    if p["effective_to"] == body.effective_to:
        return {"id": p["id"], "version": p["version"], "rev": p["rev"], "active": True, "effective_to": p["effective_to"], "repeated": True}
    if body.rev is not None and body.rev != p["rev"]:
        raise Stop(409, "这份方案刚刚被别人改过，请刷新后再试", code="changed")
    if body.effective_to < p["effective_from"]:
        raise Stop(422, "停用日期不能早于生效日期")
    engine.check_day(w, body.effective_to, "停用日期")
    nxt = await w.db.fetchval(
        "SELECT min(effective_from) FROM commission_plan WHERE active AND account IS NOT DISTINCT FROM $1 AND effective_from > $2",
        p["account"], p["effective_from"],
    )
    if nxt is not None and body.effective_to >= nxt:
        raise Stop(409, f"止期必须早于下一版本生效日期（{nxt}）")
    rev = await w.db.fetchval(
        "UPDATE commission_plan SET effective_to = $2, disabled_at = now(), disabled_by = $3, rev = rev + 1 WHERE id = $1 RETURNING rev",
        ref, body.effective_to, w.account,
    )
    await w.log("设置提成止期", target_name, f"v{p['version']} 止期 {body.effective_to}")
    return {"id": p["id"], "version": p["version"], "rev": rev, "active": True, "effective_to": body.effective_to}


# ---------- 提成报表（汇总与单据明细） ----------

@route(router, "GET", "/reports/commission")
async def commission_report(
    w: Work,
    since: dt.date,
    until: dt.date,
    by: Literal["salesman", "maker"] = "salesman",
    view: Literal["summary", "detail"] = "summary",
    account: int | None = None,
    warehouse: int | None = None,
    q: str = "",
    sort: Sort = "",
    page: Page = 1,
    size: Size = 50,
):
    w.need("report.view", "sale.view")
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    if sort == "profit":
        w.need_cost()

    owner = DOC_MAKER if by == "maker" else "d.salesman"
    original_owner = owner.replace("d.", "o.")
    a = Args(since, until)
    doc_where = ["d.status = 'done'", "d.type IN ('sale', 'sale_return')", "d.date BETWEEN $1 AND $2"]
    # 对分行选仓的货单，仅按当前可见的行算净额、成本和毛利，每张单仍只计提一次。
    line_where = ["l.doc = d.id"]
    if warehouse is not None:
        line_where.append(f"{LINE_WAREHOUSE} = {a(warehouse)}")
    if w.warehouses is not None:
        line_where.append(f"{LINE_WAREHOUSE} = ANY({a(w.warehouses)})")

    # 原销售单若超出范围，不把关联退货误算成未指定人员的提成。
    doc_where.append("(d.type <> 'sale_return' OR d.src IS NULL OR o.id IS NOT NULL)")
    post_where = ["(b.owner_account IS NULL OR ow.account IS NOT NULL)"]
    if w.own:
        me = a(w.account)
        post_where.append(f"b.owner_account = {me}")
        # 退货按原单归属冲回。经手范围也跟随原单，避免跨人查到不属于自己的提成。
        original_handlers = DOC_HANDLERS.replace("d.", "o.")
        doc_where.append(f"""CASE WHEN d.type='sale_return' AND d.src IS NOT NULL
                               THEN {me} IN ({original_handlers}) ELSE {me} IN ({DOC_HANDLERS}) END""")
    if account is not None:
        post_where.append(f"b.owner_account = {a(account)}")
    if q.strip():
        if view == "summary":
            post_where += words(a, q, "coalesce(ow.name, '未指定')")
        else:
            post_where += words(a, q, "b.no", "coalesce(b.src_no, '')", "coalesce(b.party_name, '')", "coalesce(b.party_pinyin, '')", "coalesce(ow.name, '未指定')")

    cte = f"""WITH base AS (
        SELECT
            d.id, d.no, d.type, d.date,
            scope.warehouse, coalesce(wh.name, '多个仓库') AS warehouse_name,
            d.party, pt.name AS party_name, pt.pinyin AS party_pinyin,
            mk.account AS maker, mk.name AS maker_name,
            sm.account AS salesman, sm.name AS salesman_name,
            d.src, o.no AS src_no, o.date AS src_date,
            CASE WHEN d.type = 'sale_return' AND d.src IS NOT NULL THEN {original_owner} ELSE {owner} END AS owner_account,
            CASE WHEN d.type = 'sale_return' AND d.src IS NOT NULL THEN o.date ELSE d.date END AS plan_date,
            CASE WHEN d.type = 'sale' THEN scope.qty ELSE 0::numeric(40,6) END AS sale_qty,
            CASE WHEN d.type = 'sale_return' THEN scope.qty ELSE 0::numeric(40,6) END AS return_qty,
            CASE WHEN d.type = 'sale' THEN scope.qty ELSE -scope.qty END AS net_qty,
            CASE WHEN d.type = 'sale' THEN scope.total ELSE -scope.total END AS net_sales,
            CASE WHEN d.type = 'sale' THEN scope.cost ELSE -scope.cost END AS cost,
            CASE WHEN d.type = 'sale' THEN scope.total - scope.cost ELSE -(scope.total - scope.cost) END AS profit,
            CASE WHEN d.type = 'sale' THEN scope.total ELSE 0::numeric(40,2) END AS sale_amount,
            CASE WHEN d.type = 'sale_return' THEN scope.total ELSE 0::numeric(40,2) END AS return_amount
        FROM doc d
        CROSS JOIN LATERAL (
            SELECT sum(l.base) AS qty, sum(l.net) AS total, sum(l.cost) AS cost,
                   CASE WHEN min(x.wh) = max(x.wh) THEN min(x.wh) END AS warehouse
            FROM doc_line l CROSS JOIN LATERAL (SELECT {LINE_WAREHOUSE} AS wh) x
            WHERE {' AND '.join(line_where)}
            HAVING count(*) > 0
        ) scope
        LEFT JOIN doc o ON o.id = d.src
        LEFT JOIN warehouse wh ON wh.id = scope.warehouse
        LEFT JOIN party pt ON pt.id = d.party
        LEFT JOIN {MEMBERS} mk ON mk.account = {DOC_MAKER}
        LEFT JOIN {SALES_STAFF} sm ON sm.account = d.salesman
        WHERE {' AND '.join(doc_where)}
    ),
    matched AS (
        SELECT
            b.*,
            coalesce(ow.name, '未指定') AS owner_name,
            ow.active AS owner_active,
            pick.id AS plan_id,
            pick.version AS plan_version,
            pick.scope AS plan_scope,
            pick.basis AS plan_basis,
            pick.rate AS plan_rate,
            pick.effective_from AS plan_effective_from,
            CASE
                WHEN pick.id IS NULL THEN 0::numeric(40,2)
                WHEN pick.basis = 'sales' THEN round(b.net_sales * pick.rate / 100, 2)
                ELSE round(b.profit * pick.rate / 100, 2)
            END AS commission
        FROM base b
        LEFT JOIN {SALES_STAFF} ow ON ow.account = b.owner_account
        LEFT JOIN LATERAL (
            SELECT p.id, p.version, 'member'::text AS scope, p.basis, p.rate, p.effective_from, p.effective_to
            FROM commission_plan p
            WHERE p.active AND p.account = b.owner_account AND p.effective_from <= b.plan_date
            ORDER BY p.effective_from DESC, p.id DESC
            LIMIT 1
        ) mp ON b.owner_account IS NOT NULL
        LEFT JOIN LATERAL (
            SELECT p.id, p.version, 'default'::text AS scope, p.basis, p.rate, p.effective_from, p.effective_to
            FROM commission_plan p
            WHERE p.active AND p.account IS NULL AND p.effective_from <= b.plan_date
            ORDER BY p.effective_from DESC, p.id DESC
            LIMIT 1
        ) dp ON b.owner_account IS NOT NULL
        LEFT JOIN LATERAL (
            SELECT * FROM (
                SELECT mp.id, mp.version, mp.scope, mp.basis, mp.rate, mp.effective_from
                WHERE mp.id IS NOT NULL AND (mp.effective_to IS NULL OR mp.effective_to >= b.plan_date)
                UNION ALL
                SELECT dp.id, dp.version, dp.scope, dp.basis, dp.rate, dp.effective_from
                WHERE (mp.id IS NULL OR (mp.effective_to IS NOT NULL AND mp.effective_to < b.plan_date))
                  AND dp.id IS NOT NULL AND (dp.effective_to IS NULL OR dp.effective_to >= b.plan_date)
            ) chosen
            LIMIT 1
        ) pick ON true
        WHERE {' AND '.join(post_where)}
    )"""

    totals_sql = f"""{cte}
        SELECT
            count(*) AS docs,
            count(*) FILTER (WHERE type = 'sale') AS sale_docs,
            count(*) FILTER (WHERE type = 'sale_return') AS return_docs,
            coalesce(sum(sale_qty), 0) AS sale_qty,
            coalesce(sum(return_qty), 0) AS return_qty,
            coalesce(sum(net_qty), 0) AS net_qty,
            coalesce(sum(sale_amount), 0) AS sale_amount,
            coalesce(sum(return_amount), 0) AS return_amount,
            coalesce(sum(net_sales), 0) AS net_sales,
            coalesce(sum(cost), 0) AS cost,
            coalesce(sum(profit), 0) AS profit,
            coalesce(sum(commission), 0) AS commission,
            count(*) FILTER (WHERE plan_id IS NULL) AS unconfigured_docs,
            count(*) FILTER (WHERE plan_basis = 'profit') AS profit_plan_docs
        FROM matched"""
    totals = _sanitize_agg(w, dict(await w.db.fetchrow(totals_sql, *a.values)))

    if view == "summary":
        grouped_cte = f"""{cte},
        grouped AS (
            SELECT
                owner_account AS account,
                owner_name AS name,
                owner_active AS active,
                count(*) AS docs,
                count(*) FILTER (WHERE type = 'sale') AS sale_docs,
                count(*) FILTER (WHERE type = 'sale_return') AS return_docs,
                coalesce(sum(sale_qty), 0) AS sale_qty,
                coalesce(sum(return_qty), 0) AS return_qty,
                coalesce(sum(net_qty), 0) AS net_qty,
                coalesce(sum(sale_amount), 0) AS sale_amount,
                coalesce(sum(return_amount), 0) AS return_amount,
                coalesce(sum(net_sales), 0) AS net_sales,
                coalesce(sum(cost), 0) AS cost,
                coalesce(sum(profit), 0) AS profit,
                coalesce(sum(commission), 0) AS commission,
                count(*) FILTER (WHERE plan_id IS NULL) AS unconfigured_docs,
                count(*) FILTER (WHERE plan_basis = 'profit') AS profit_plan_docs
            FROM matched
            GROUP BY owner_account, owner_name, owner_active
        )"""
        count = await w.db.fetchval(f"{grouped_cte} SELECT count(*) FROM grouped", *a.values)
        pick_sort = sort or "commission"
        comm_order = (
            "commission DESC, net_sales DESC, account ASC NULLS LAST"
            if w.cost
            else "CASE WHEN profit_plan_docs = 0 THEN commission ELSE NULL END DESC NULLS LAST, net_sales DESC, account ASC NULLS LAST"
        )
        order = {
            "commission": comm_order,
            "net_sales": "net_sales DESC, account ASC NULLS LAST",
            "net_qty": "net_qty DESC, net_sales DESC, account ASC NULLS LAST",
            "profit": "profit DESC, net_sales DESC, account ASC NULLS LAST",
            "docs": "docs DESC, net_sales DESC, account ASC NULLS LAST",
            "date": "net_sales DESC, account ASC NULLS LAST",
        }[pick_sort]
        rows = await w.db.fetch(
            f"{grouped_cte} SELECT * FROM grouped ORDER BY {order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}",
            *a.values,
        )
        out = [_sanitize_agg(w, dict(r)) for r in rows]
        return {"rows": out, "count": count, "page": page, "size": size, "by": by, "view": view, "rounding": ROUNDING, **totals}

    pick_sort = sort or "date"
    comm_order = (
        "commission DESC, date DESC, id DESC"
        if w.cost
        else "CASE WHEN plan_basis = 'profit' THEN NULL ELSE commission END DESC NULLS LAST, date DESC, id DESC"
    )
    order = {
        "date": "date DESC, id DESC",
        "docs": "date DESC, id DESC",
        "net_sales": "net_sales DESC, date DESC, id DESC",
        "net_qty": "net_qty DESC, date DESC, id DESC",
        "profit": "profit DESC, date DESC, id DESC",
        "commission": comm_order,
    }[pick_sort]
    rows = await w.db.fetch(
        f"""{cte}
        SELECT
            id, no, type, date, warehouse, warehouse_name, party, party_name,
            owner_account AS account, owner_name AS account_name,
            maker, maker_name, salesman, salesman_name,
            src, src_no, src_date, plan_date,
            plan_id, plan_version, plan_scope, plan_basis, plan_rate, plan_effective_from,
            sale_qty, return_qty, net_qty,
            net_sales, cost, profit, commission
        FROM matched
        ORDER BY {order}
        LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    out = [_sanitize_doc(w, dict(r) | {"type_name": DOCS[r["type"]].name}) for r in rows]
    return {"rows": out, "count": totals["docs"], "page": page, "size": size, "by": by, "view": view, "rounding": ROUNDING, **totals}


@route(
    router,
    "GET",
    "/export/commission",
    "report.view",
    response_class=Response,
    responses={200: {"description": "员工提成 Excel 工作簿", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_commission(
    w: Work,
    since: dt.date,
    until: dt.date,
    by: Literal["salesman", "maker"] = "salesman",
    view: Literal["summary", "detail"] = "summary",
    account: int | None = None,
    warehouse: int | None = None,
    q: str = "",
    sort: Sort = "",
):
    w.need("report.view", "sale.view")
    if since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    if sort == "profit":
        w.need_cost()

    from . import sheets

    first: dict | None = None

    async def read(page: int) -> dict:
        nonlocal first
        r = await commission_report(
            w,
            since=since,
            until=until,
            by=by,
            view=view,
            account=account,
            warehouse=warehouse,
            q=q,
            sort=sort,
            page=page,
            size=EXPORT_PAGE_SIZE,
        )
        if first is None:
            first = r
        return r

    rows = await sheets.everything(read, EXPORT_LIMIT)
    assert first is not None
    by_label = "按制单人" if by == "maker" else "按销售业务员"
    view_label = "明细" if view == "detail" else "汇总"
    title = f"员工提成{view_label}"
    company_title = w.settings.get("print_title") or w.me["tenant_name"]

    notes = [title, company_title, f"{since} 至 {until}", by_label]
    if warehouse is not None and (w.warehouses is None or warehouse in w.warehouses):
        wh_name = await w.db.fetchval("SELECT name FROM warehouse WHERE id = $1", warehouse)
        if wh_name:
            notes.append(f"仓库：{wh_name}")
    if account is not None and (not w.own or account == w.account):
        staff_name = await w.db.fetchval(f"SELECT name FROM {SALES_STAFF} WHERE account = $1", account)
        if staff_name:
            notes.append(f"员工：{staff_name}")
    if q.strip():
        notes.append(f"搜索：{q.strip()}")
    notes.append("数量按基本单位统计，退货按原单归属与原方案冲回")
    note = "　".join(notes)

    if view == "summary":
        person_col = "制单人" if by == "maker" else "销售业务员"
        head = (
            [person_col, "单据数", "销售单", "退货单", "销售量", "退货量", "净销量", "销售额", "退货额", "净销售额"]
            + (["销售成本", "毛利"] if w.cost else [])
            + ["应计提成", "未设方案单数"]
        )
        body = [
            [
                x["name"],
                x["docs"],
                x["sale_docs"],
                x["return_docs"],
                _num(x["sale_qty"]),
                _num(x["return_qty"]),
                _num(x["net_qty"]),
                _num(x["sale_amount"]),
                _num(x["return_amount"]),
                _num(x["net_sales"]),
                *([_num(x["cost"]), _num(x["profit"])] if w.cost else []),
                _commission_cell(x),
                x["unconfigured_docs"],
            ]
            for x in rows
        ]
        body.append([
            "合计",
            first["docs"],
            first["sale_docs"],
            first["return_docs"],
            _num(first["sale_qty"]),
            _num(first["return_qty"]),
            _num(first["net_qty"]),
            _num(first["sale_amount"]),
            _num(first["return_amount"]),
            _num(first["net_sales"]),
            *([_num(first["cost"]), _num(first["profit"])] if w.cost else []),
            _commission_cell(first),
            first["unconfigured_docs"],
        ])
        return await sheets.sheet(title, head, body, note)

    owner_col = "原制单人" if by == "maker" else "业绩业务员"
    head = (
        ["单号", "类型", "日期", "原单号", "原单日期", "客户", "仓库", owner_col, "适用方案", "方案日期", "销售量", "退货量", "净销量", "净销售额"]
        + (["销售成本", "毛利"] if w.cost else [])
        + ["应计提成"]
    )
    body = [
        [
            x["no"],
            x["type_name"],
            _iso(x["date"]),
            x["src_no"] or "",
            _iso(x["src_date"]),
            x["party_name"] or "",
            x["warehouse_name"] or "",
            x["account_name"],
            _plan_text(x),
            _iso(x["plan_date"]),
            _num(x["sale_qty"]),
            _num(x["return_qty"]),
            _num(x["net_qty"]),
            _num(x["net_sales"]),
            *([_num(x["cost"]), _num(x["profit"])] if w.cost else []),
            _commission_cell(x),
        ]
        for x in rows
    ]
    body.append([
        "合计",
        f"共 {first['docs']} 单（销 {first['sale_docs']} / 退 {first['return_docs']}）",
        "",
        "",
        "",
        "",
        "",
        "",
        f"未设方案 {first['unconfigured_docs']} 单" if first["unconfigured_docs"] else "",
        "",
        _num(first["sale_qty"]),
        _num(first["return_qty"]),
        _num(first["net_qty"]),
        _num(first["net_sales"]),
        *([_num(first["cost"]), _num(first["profit"])] if w.cost else []),
        _commission_cell(first),
    ])
    return await sheets.sheet(title, head, body, note)
