"""资金调拨记录：查询、详情与 Excel 导出。只读 cash(type='move') 与 cash_fund，不改动记账逻辑。"""
import datetime as dt
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response

from . import money
from .auth import route
from .catalog import Page, Size, words
from .db import Args, Work
from .report_scope import MEMBERS, person_filter
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_MAX = 20000
STATUS_NAMES = {"done": "有效", "void": "已作废"}
DIRECTION_NAMES = {"out": "仅调出", "in": "仅调入"}
EXPORT_HEAD = ["单号", "日期", "调出账户", "调入账户", "金额", "冲回后有效金额", "状态", "制单人", "备注"]

BASE_FROM = f"""FROM cash c
JOIN cash_fund cf_out ON cf_out.cash = c.id AND cf_out.amount < 0
JOIN fund f_out ON f_out.id = cf_out.fund
JOIN cash_fund cf_in ON cf_in.cash = c.id AND cf_in.amount > 0
JOIN fund f_in ON f_in.id = cf_in.fund
LEFT JOIN {MEMBERS} m ON m.account = c.maker"""


def _scoped_funds(w: Work) -> set[int] | None:
    """兼容 Work 上可能存在的资金账户范围（w.funds 或 w.scopes['funds'/'fund']）。None 表示未额外限定。"""
    found: list[set[int]] = []
    raw = getattr(w, "funds", None)
    if raw is not None:
        found.append({int(x) for x in raw})
    scopes = getattr(w, "scopes", None)
    if isinstance(scopes, dict):
        for key in ("funds", "fund"):
            val = scopes.get(key)
            if val is not None:
                found.append({int(x) for x in val})
    if not found:
        return None
    out = found[0]
    for s in found[1:]:
        out &= s
    return out


async def _visible_fund_map(w: Work) -> dict[int, str]:
    """获取当前用户可见资金账户映射（编号 -> 名称），同时遵守 money.funds 与 Work 账户范围。"""
    rows = (await money.funds(w))["rows"]
    scoped = _scoped_funds(w)
    return {
        int(r["id"]): r["name"]
        for r in rows
        if scoped is None or int(r["id"]) in scoped
    }


def _build_where(
    w: Work,
    visible_ids: list[int],
    *,
    q: str = "",
    from_fund: int | None = None,
    to_fund: int | None = None,
    fund: int | None = None,
    direction: Literal["", "out", "in"] = "",
    maker: int | None = None,
    status: Literal["", "done", "void"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> tuple[Args, str]:
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    a = Args(visible_ids)
    where = [
        "c.type = 'move'",
        "cf_out.fund = ANY($1::bigint[])",
        "cf_in.fund = ANY($1::bigint[])",
        "NOT EXISTS (SELECT 1 FROM cash_fund x WHERE x.cash = c.id AND NOT (x.fund = ANY($1::bigint[])))",
    ]
    if w.own:
        where.append(f"c.maker = {a(w.account)}")
    if status:
        where.append(f"c.status = {a(status)}")
    if since is not None:
        where.append(f"c.date >= {a(since)}")
    if until is not None:
        where.append(f"c.date <= {a(until)}")
    if from_fund is not None:
        where.append(f"cf_out.fund = {a(from_fund)}")
    if to_fund is not None:
        where.append(f"cf_in.fund = {a(to_fund)}")
    if fund is not None:
        p = a(fund)
        if direction == "out":
            where.append(f"cf_out.fund = {p}")
        elif direction == "in":
            where.append(f"cf_in.fund = {p}")
        else:
            where.append(f"(cf_out.fund = {p} OR cf_in.fund = {p})")
    if maker is not None:
        where.append(person_filter(a, "c.maker", maker))
    where += words(a, q, "c.no", "c.note", "f_out.name", "f_in.name", "coalesce(m.name, '')")
    return a, " AND ".join(where)


@route(router, "GET", "/transfers", "cash.view")
async def listing(
    w: Work,
    q: str = "",
    from_fund: int | None = None,
    to_fund: int | None = None,
    fund: int | None = None,
    direction: Literal["", "out", "in"] = "",
    maker: int | None = None,
    status: Literal["", "done", "void"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
    page: Page = 1,
    size: Size = 20,
):
    """查询资金调拨记录，按真实 cash_fund 正负区分调出与调入，支持组合筛选、分页与汇总。"""
    w.need("cash.view")
    visible = await _visible_fund_map(w)
    a, cond = _build_where(
        w,
        sorted(visible),
        q=q,
        from_fund=from_fund,
        to_fund=to_fund,
        fund=fund,
        direction=direction,
        maker=maker,
        status=status,
        since=since,
        until=until,
    )

    sum_vals = list(a.values)
    fund_cols = ""
    if fund is not None:
        fp = f"${len(sum_vals) + 1}"
        sum_vals.append(fund)
        fund_cols = (
            f", coalesce(sum(c.amount) FILTER (WHERE c.status = 'done' AND cf_out.fund = {fp}), 0) AS fund_out_amount"
            f", coalesce(sum(c.amount) FILTER (WHERE c.status = 'done' AND cf_in.fund = {fp}), 0) AS fund_in_amount"
        )
    sums = await w.db.fetchrow(
        f"""SELECT
            count(*) AS count,
            count(*) FILTER (WHERE c.status = 'done') AS done_count,
            count(*) FILTER (WHERE c.status = 'void') AS void_count,
            coalesce(sum(c.amount), 0) AS total_amount,
            coalesce(sum(c.amount) FILTER (WHERE c.status = 'done'), 0) AS effective_amount,
            coalesce(sum(c.amount) FILTER (WHERE c.status = 'void'), 0) AS void_amount{fund_cols}
        {BASE_FROM}
        WHERE {cond}""",
        *sum_vals,
    )

    row_vals = list(a.values)
    lim = f"${len(row_vals) + 1}"
    off = f"${len(row_vals) + 2}"
    row_vals.extend([size, (page - 1) * size])
    rows = await w.db.fetch(
        f"""SELECT
            c.id, c.no, c.date, c.status, c.amount, c.note, c.maker, c.created_at,
            cf_out.fund AS from_fund, f_out.name AS from_fund_name,
            cf_in.fund AS to_fund, f_in.name AS to_fund_name,
            m.name AS maker_name
        {BASE_FROM}
        WHERE {cond}
        ORDER BY c.date DESC, c.id DESC
        LIMIT {lim} OFFSET {off}""",
        *row_vals,
    )

    can_edit = w.can("cash.edit") and w.can("cash.approve")
    out_rows = [
        {
            "id": r["id"],
            "no": r["no"],
            "date": r["date"],
            "status": r["status"],
            "status_name": STATUS_NAMES[r["status"]],
            "from_fund": r["from_fund"],
            "from_fund_name": r["from_fund_name"],
            "to_fund": r["to_fund"],
            "to_fund_name": r["to_fund_name"],
            "amount": r["amount"],
            "effective_amount": r["amount"] if r["status"] == "done" else ZERO,
            "maker": r["maker"],
            "maker_name": r["maker_name"] or "",
            "note": r["note"],
            "created_at": r["created_at"],
            "can_void": r["status"] == "done" and can_edit and (not w.own or r["maker"] == w.account),
        }
        for r in rows
    ]
    out = {
        "rows": out_rows,
        "page": page,
        "size": size,
        "count": sums["count"],
        "done_count": sums["done_count"],
        "void_count": sums["void_count"],
        "total_amount": sums["total_amount"],
        "effective_amount": sums["effective_amount"],
        "void_amount": sums["void_amount"],
    }
    if fund is not None:
        out["fund_out_amount"] = sums["fund_out_amount"]
        out["fund_in_amount"] = sums["fund_in_amount"]
        out["fund_net_amount"] = sums["fund_in_amount"] - sums["fund_out_amount"]
    return out


@route(router, "GET", "/transfers/{ref}", "cash.view")
async def detail(w: Work, ref: int):
    """查询单条资金调拨详情与对应资金流水（含作废冲回流水）。"""
    w.need("cash.view")
    r = await w.db.fetchrow(
        f"""SELECT
            c.id, c.no, c.date, c.status, c.amount, c.note, c.maker, c.created_at,
            cf_out.fund AS from_fund, f_out.name AS from_fund_name, f_out.active AS from_fund_active,
            cf_in.fund AS to_fund, f_in.name AS to_fund_name, f_in.active AS to_fund_active,
            m.name AS maker_name
        {BASE_FROM}
        WHERE c.id = $1 AND c.type = 'move'""",
        ref,
    )
    if r is None:
        raise Stop(404, "找不到这条资金调拨记录")
    if w.own and r["maker"] != w.account:
        raise Stop(403, "这条资金调拨记录不是你经手的")
    visible = await _visible_fund_map(w)
    fund_rows = await w.db.fetch("SELECT fund FROM cash_fund WHERE cash = $1", ref)
    if r["from_fund"] not in visible or r["to_fund"] not in visible or any(x["fund"] not in visible for x in fund_rows):
        raise Stop(403, "这条资金调拨涉及你无权查看的资金账户")
    moves = await w.db.fetch(
        """SELECT fm.id, fm.at, fm.date, fm.fund, f.name AS fund_name, fm.amount, fm.after, fm.undo, fm.note
           FROM fund_move fm
           JOIN fund f ON f.id = fm.fund
           WHERE fm.cash = $1 AND fm.fund = ANY($2::bigint[])
           ORDER BY fm.id""",
        ref,
        sorted(visible),
    )
    void_at = max((m["at"] for m in moves if m["undo"]), default=None)
    safe_moves = [dict(m) for m in moves]
    if w.own or w.warehouses is not None or w.scopes:
        for move in safe_moves:
            move.pop("after", None)
    return {
        "id": r["id"],
        "no": r["no"],
        "date": r["date"],
        "status": r["status"],
        "status_name": STATUS_NAMES[r["status"]],
        "from_fund": r["from_fund"],
        "from_fund_name": r["from_fund_name"],
        "from_fund_active": r["from_fund_active"],
        "to_fund": r["to_fund"],
        "to_fund_name": r["to_fund_name"],
        "to_fund_active": r["to_fund_active"],
        "amount": r["amount"],
        "effective_amount": r["amount"] if r["status"] == "done" else ZERO,
        "maker": r["maker"],
        "maker_name": r["maker_name"] or "",
        "note": r["note"],
        "created_at": r["created_at"],
        "void_at": void_at,
        "can_void": r["status"] == "done" and w.can("cash.edit") and w.can("cash.approve") and (not w.own or r["maker"] == w.account),
        "moves": safe_moves,
    }


@route(
    router,
    "GET",
    "/export/transfers",
    "cash.view",
    response_class=Response,
    responses={
        200: {
            "description": "资金调拨记录 Excel 工作簿",
            "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def export_transfers(
    w: Work,
    q: str = "",
    from_fund: int | None = None,
    to_fund: int | None = None,
    fund: int | None = None,
    direction: Literal["", "out", "in"] = "",
    maker: int | None = None,
    status: Literal["", "done", "void"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
):
    """导出资金调拨记录 Excel，沿用查询接口的筛选、排序与权限，最多导出 20000 条。"""
    w.need("cash.view")
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    from . import sheets

    visible = await _visible_fund_map(w)
    rows = await sheets.everything(
        lambda page: listing(
            w,
            q=q,
            from_fund=from_fund,
            to_fund=to_fund,
            fund=fund,
            direction=direction,
            maker=maker,
            status=status,
            since=since,
            until=until,
            page=page,
            size=500,
        ),
        most=EXPORT_MAX,
    )
    total_amount = sum((r["amount"] for r in rows), ZERO)
    effective_amount = sum((r["effective_amount"] for r in rows), ZERO)
    done_count = sum(1 for r in rows if r["status"] == "done")
    void_count = sum(1 for r in rows if r["status"] == "void")

    export_rows = [
        [
            r["no"],
            r["date"].isoformat(),
            r["from_fund_name"],
            r["to_fund_name"],
            r["amount"],
            r["effective_amount"],
            r["status_name"],
            r["maker_name"],
            r["note"],
        ]
        for r in rows
    ]
    export_rows.append([
        "合计",
        "",
        "",
        "",
        total_amount,
        effective_amount,
        f"有效 {done_count} / 已作废 {void_count}",
        "",
        "",
    ])

    title = w.settings.get("print_title") or w.me["tenant_name"]
    parts = ["资金调拨记录", title]
    if since or until:
        parts.append(f"{since or '不限'} 至 {until or '不限'}")
    if status:
        parts.append(f"状态：{STATUS_NAMES[status]}")
    if from_fund is not None and from_fund in visible:
        parts.append(f"调出：{visible[from_fund]}")
    if to_fund is not None and to_fund in visible:
        parts.append(f"调入：{visible[to_fund]}")
    if fund is not None and fund in visible:
        dir_label = f"（{DIRECTION_NAMES[direction]}）" if direction in DIRECTION_NAMES else ""
        parts.append(f"账户：{visible[fund]}{dir_label}")
    parts.append(f"共 {len(rows)} 笔（有效 {done_count} 笔，已作废 {void_count} 笔）")
    return await sheets.sheet("资金调拨记录", EXPORT_HEAD, export_rows, "　".join(parts))
