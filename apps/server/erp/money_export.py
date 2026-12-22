"""收付款/收支、资金流水、资金账户导出 Excel。复用 money 查询与权限，不另改记账。"""
import datetime as dt
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Response

from . import money
from .auth import route
from .db import ZONE, Work
from .engine import yuan
from .rules import CASHES, ZERO, Stop

router = APIRouter(prefix="/api")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PAGE_SIZE = 500
MAX_ROWS = 20000

CASH_HEAD = ["单号", "日期", "业务", "收付方向", "往来单位", "收支项目", "账户", "金额", "优惠", "余款", "状态", "来源", "备注", "经手"]

CASH_DIRECTIONS = {
    "receive": "收款",
    "refund": "付款",
    "pay": "付款",
    "pay_back": "收款",
    "income": "收入",
    "expense": "支出",
    "move": "资金调拨",
    "pre_in": "期初（不动账户）",
    "pre_out": "期初（不动账户）",
    "offset_in": "抵扣（不动账户）",
    "offset_out": "抵扣（不动账户）",
}


def _xlsx_responses(description: str) -> dict:
    return {200: {"description": description, "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}}


def _neg(x: Decimal) -> Decimal:
    return ZERO if x == 0 else -x


def _check_dates(since: dt.date | None, until: dt.date | None):
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")


def _title(w: Work) -> str:
    return w.settings.get("print_title") or w.me["tenant_name"]


def _full_fund_scope(w: Work) -> bool:
    """仅全数据范围允许列示账户余额；仅本人等部分范围不输出余额，防止倒推他人流水或全局余额。"""
    return not money.limited_accounts(w)


def _period_label(since: dt.date | None, until: dt.date | None) -> str:
    if since and until:
        return f"{since} 至 {until}"
    if since:
        return f"{since} 起"
    if until:
        return f"截至 {until}"
    return "全部日期"


def _signed_cash_amount(kind: str, amount: Decimal) -> Decimal:
    return _neg(amount) if CASHES[kind].flow < 0 else amount


def _cash_status_label(status: str) -> str:
    return {"done": "有效", "void": "已作废（冲回）"}.get(status, status)


def _move_direction(kind: str, amount: Decimal, undo: bool) -> str:
    if kind == "move":
        if undo:
            return "调拨转出冲回" if amount > 0 else "调拨转入冲回"
        return "调拨转入" if amount > 0 else "调拨转出"
    if kind == "opening":
        return "期初余额冲回" if undo else "期初余额"
    if kind == "adjust":
        if undo:
            return "余额调整冲回"
        return "余额调增" if amount > 0 else "余额调减"
    if kind in ("receive", "pay_back"):
        return "收款冲回" if undo else "收款"
    if kind in ("pay", "refund"):
        return "付款冲回" if undo else "付款"
    if kind == "income":
        return "收入冲回" if undo else "收入"
    if kind == "expense":
        return "支出冲回" if undo else "支出"
    if undo:
        return "冲回"
    return "收入" if amount > 0 else "支出"


async def _fund_label(w: Work, fund: int | None) -> str:
    if fund is None:
        return "全部账户"
    rows = (await money.funds(w))["rows"]
    found = next((r["name"] for r in rows if r["id"] == fund), None)
    return found or "指定账户"


@route(router, "GET", "/export/cash", "cash.view", response_class=Response, responses=_xlsx_responses("收付款和收支 Excel 工作簿"))
async def export_cash(
    w: Work,
    type: str = "",
    q: str = "",
    party: int | None = None,
    item: int | None = None,
    fund: int | None = None,
    spare: bool = False,
    status: str = "done",
    since: dt.date | None = None,
    until: dt.date | None = None,
):
    from . import sheets

    w.need("cash.view")

    _check_dates(since, until)
    real_status = status or "done"
    first: dict | None = None

    async def read(page: int):
        nonlocal first
        res = await money.listing(
            w, type=type, q=q, party=party, item=item, fund=fund,
            spare=spare, status=real_status, since=since, until=until,
            page=page, size=PAGE_SIZE,
        )
        if first is None:
            first = res
        return res

    rows = await sheets.everything(read, MAX_ROWS)
    assert first is not None
    by = first["by"]
    count = first["count"]

    out_rows: list[list] = []
    total_spare = ZERO
    for r in rows:
        spare_val = r["amount"] + r["discount"] - r["used"]
        has_spare = bool(r["party"]) and r["status"] == "done" and spare_val > 0
        if has_spare:
            total_spare += spare_val
        out_rows.append([
            r["no"],
            r["date"].isoformat(),
            r["type_name"],
            CASH_DIRECTIONS.get(r["type"], ""),
            r["party_name"] or "",
            r["item_name"] or "",
            r["funds"] or "",
            _signed_cash_amount(r["type"], r["amount"]),
            r["discount"] if r["discount"] > 0 else None,
            spare_val if has_spare else None,
            _cash_status_label(r["status"]),
            "随单" if r["doc"] else "手工登记",
            r["note"] or "",
            r["maker_name"] or "",
        ])

    if count > 0:
        status_label = _cash_status_label(real_status)
        for b in by:
            t = b["type"]
            out_rows.append([
                "分类汇总", "", CASHES[t].name, CASH_DIRECTIONS.get(t, ""), f"{b['count']} 笔", "", "",
                _signed_cash_amount(t, b["amount"]),
                b["discount"] if b["discount"] > 0 else None,
                None, status_label, "", "", "",
            ])
        inflow = sum((b["amount"] for b in by if CASHES[b["type"]].flow > 0), ZERO)
        outflow = sum((b["amount"] for b in by if CASHES[b["type"]].flow < 0), ZERO)
        transfer = sum((b["amount"] for b in by if b["type"] == "move"), ZERO)
        total_discount = sum((b["discount"] for b in by), ZERO)
        picked = {t for t in type.split(",") if t}
        show_transfer = transfer > 0 or picked == {"move"}

        if real_status == "void":
            out_rows.append(["汇总", "", "已作废收款/收入合计", "收款/收入", "", "", "", inflow, None, None, status_label, "", "已冲回，不计入有效收支", ""])
            out_rows.append(["汇总", "", "已作废付款/支出合计", "付款/支出", "", "", "", _neg(outflow), None, None, status_label, "", "已冲回，不计入有效收支", ""])
            if show_transfer:
                out_rows.append(["汇总", "", "已作废资金调拨合计", "资金调拨", "", "", "", transfer, None, None, status_label, "", "已冲回，不计入收入与支出", ""])
        else:
            out_rows.append(["汇总", "", "收款/收入合计", "收款/收入", "", "", "", inflow, None, None, status_label, "", "不含资金调拨与期初", ""])
            out_rows.append(["汇总", "", "付款/支出合计", "付款/支出", "", "", "", _neg(outflow), None, None, status_label, "", "不含资金调拨与期初", ""])
            out_rows.append([
                "汇总", "", "收支净额", "净收支", f"共 {count} 笔", "", "",
                inflow - outflow,
                total_discount if total_discount > 0 else None,
                total_spare if total_spare > 0 else None,
                status_label, "", "收款/收入减付款/支出，不含资金调拨", "",
            ])
            if show_transfer:
                out_rows.append(["汇总", "", "资金调拨合计", "资金调拨", "", "", "", transfer, None, None, status_label, "", "账户互转不计入收入与支出", ""])

    parts = ["收付款和收支", _title(w), _period_label(since, until), _cash_status_label(real_status)]
    if type:
        parts.append("类型：" + "、".join(dict.fromkeys(CASHES[t].name for t in type.split(",") if t)))
    if fund is not None:
        parts.append(f"账户：{await _fund_label(w, fund)}")
    if spare:
        parts.append("仅看有余款")
    if q:
        parts.append(f"搜索：{q}")
    parts.append(f"共 {count} 笔")
    if w.own:
        parts.append("仅本人及有权客户范围")
    return await sheets.sheet("收付款和收支", CASH_HEAD, out_rows, "　".join(parts))


@route(router, "GET", "/export/fund-moves", "cash.view", response_class=Response, responses=_xlsx_responses("资金流水 Excel 工作簿"))
async def export_fund_moves(
    w: Work,
    fund: int | None = None,
    item: int | None = None,
    party: int | None = None,
    account: int | None = None,
    kind: str = "",
    direction: Literal["", "in", "out"] = "",
    since: dt.date | None = None,
    until: dt.date | None = None,
):
    from . import sheets

    w.need("cash.view")

    _check_dates(since, until)
    show_balance = _full_fund_scope(w)
    first: dict | None = None

    async def read(page: int):
        nonlocal first
        res = await money.fund_moves(
            w, fund=fund, item=item, party=party, account=account, kind=kind, direction=direction,
            since=since, until=until, page=page, size=PAGE_SIZE,
        )
        if first is None:
            first = res
        return res

    rows = await sheets.everything(read, MAX_ROWS)
    assert first is not None
    count = first["count"]
    income = first["income"]
    outgo = first["outgo"]
    fund_name = await _fund_label(w, fund)

    head = ["日期", "记账时间", "账户", "业务", "收付方向", "冲回", "单号", "对方或项目", "备注", "金额"]
    if show_balance:
        head.append("余额")

    out_rows: list[list] = []
    for r in rows:
        at_text = r["at"].astimezone(ZONE).strftime("%Y-%m-%d %H:%M:%S") if r["at"] else ""
        line = [
            r["date"].isoformat(),
            at_text,
            r["fund_name"],
            r["name"],
            _move_direction(r["kind"], r["amount"], r["undo"]),
            "冲回" if r["undo"] else "正常",
            r["no"] or "",
            r["party_name"] or r["item_name"] or "",
            r["note"] or "",
            r["amount"],
        ]
        if show_balance:
            line.append(r["after"])
        out_rows.append(line)

    if count > 0:
        summary_note = "不含账户互转与期初余额" if fund is None else "单账户口径，与资金账户页一致"
        tail = [None] if show_balance else []
        out_rows.append(["汇总", "", fund_name, "收入合计", "收入", "", "", f"共 {count} 条", summary_note, income, *tail])
        out_rows.append(["汇总", "", fund_name, "支出合计", "支出", "", "", "", summary_note, _neg(outgo), *tail])
        out_rows.append(["汇总", "", fund_name, "净收支", "净收支", "", "", "", "收入合计加支出合计", income - outgo, *tail])

    parts = ["资金流水", _title(w), fund_name, _period_label(since, until), f"共 {count} 条", f"收入 {yuan(income)}", f"支出 {yuan(outgo)}"]
    if fund is None:
        parts.append("全部账户汇总不含账户互转与期初余额")
    if not show_balance:
        parts.append("仅本人范围，不列示账户余额" if w.own else "仅授权范围，不列示账户余额")
    return await sheets.sheet("资金流水", head, out_rows, "　".join(parts))


@route(router, "GET", "/export/funds", "cash.view", response_class=Response, responses=_xlsx_responses("资金账户 Excel 工作簿"))
async def export_funds(w: Work):
    from . import sheets

    w.need("cash.view")

    rows = (await money.funds(w))["rows"]
    if len(rows) > MAX_ROWS:
        raise Stop(413, f"有 {len(rows)} 条，一次最多导出 {MAX_ROWS} 条，请缩小范围分几次导")

    show_balance = _full_fund_scope(w)
    active_count = sum(1 for r in rows if r["active"])
    if show_balance:
        head = ["账户名称", "默认账户", "状态", "当前余额", "备注"]
        out_rows = [[r["name"], "是" if r["is_default"] else "", "在用" if r["active"] else "已停用", r["balance"], r["note"] or ""] for r in rows]
        total = sum((r["balance"] for r in rows), ZERO)
        if rows:
            out_rows.append(["合计", f"共 {len(rows)} 个（在用 {active_count} 个）", "", total, ""])
        note = f"资金账户　{_title(w)}　共 {len(rows)} 个账户（在用 {active_count} 个）　余额合计 {yuan(total)}"
    else:
        head = ["账户名称", "默认账户", "状态", "备注"]
        out_rows = [[r["name"], "是" if r["is_default"] else "", "在用" if r["active"] else "已停用", r["note"] or ""] for r in rows]
        if rows:
            out_rows.append(["合计", f"共 {len(rows)} 个（在用 {active_count} 个）", "", ""])
        scope = "仅本人范围" if w.own else "仅授权范围"
        note = f"资金账户　{_title(w)}　共 {len(rows)} 个账户（在用 {active_count} 个）　{scope}，不列示账户余额"
    return await sheets.sheet("资金账户", head, out_rows, note)
