"""运营后台的变更台账：跨企业查看、汇总登记金额、导出 Excel。金额由运营人员手工登记，不代表已经到账。"""
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from .db import ZONE, Args, Reply, platform
from .ops_auth import StaffWho, require_staff
from .ops_governance import Day, contains, day_range, log_audit
from .rules import ZERO, Stop
from .sheets import XLSX, sheet

router = APIRouter(prefix="/api/vendor")

MAX_ROWS = 20000
KINDS = {"create": "开通", "renew": "续期", "seats": "改席位", "plan": "改套餐", "sub_kind": "改订阅", "purpose": "改用途", "freeze": "暂停使用", "unfreeze": "恢复使用", "adjust": "更正金额"}
PURPOSES = {"customer": "正式客户", "test": "测试企业", "demo": "演示企业"}
SUB_KINDS = {"paid": "付费订阅", "trial": "试用", "gift": "赠送"}
HEAD = ["时间", "企业编号", "企业", "类型", "席位变动", "原到期日", "新到期日", "登记金额", "参考单号", "备注", "操作人"]


def readable_note(kind: str, note: str) -> str:
    """改用途、改订阅记的是“paid -> trial (原因)”，给人看时换成中文。"""
    names = {"purpose": PURPOSES, "sub_kind": SUB_KINDS}.get(kind)
    if names and (m := re.match(r"(\w+) -> (\w+)", note)):
        return f"{names.get(m[1], m[1])} → {names.get(m[2], m[2])}{note[m.end():]}"
    return note


@dataclass
class LedgerFilter:
    q: Annotated[str, Query(max_length=100)] = ""
    kind: Literal["create", "renew", "seats", "plan", "sub_kind", "purpose", "freeze", "unfreeze", "adjust"] | None = None
    purpose: Literal["customer", "test", "demo"] | None = None
    since: Day = None
    until: Day = None
    paid: bool = False      # 只看登记了金额的


def _where(f: LedgerFilter) -> tuple[str, Args]:
    a = Args()
    conds = ["true", *day_range(a, "l.at", f.since, f.until)]
    if q := f.q.strip():
        like = a(contains(q))
        hit = [f"c.name ILIKE {like}", f"l.ref_no ILIKE {like}", f"l.note ILIKE {like}", f"c.id::text = {a(q)}"]
        # 备注里的用途和订阅类型存的是代码，页面上看到的是中文，搜中文也要能找到
        for kind, names in (("purpose", PURPOSES), ("sub_kind", SUB_KINDS)):
            if codes := [k for k, v in names.items() if q in v]:
                hit.append(f"(l.kind = '{kind}' AND (split_part(l.note, ' ', 1) = ANY({a(codes)}) OR split_part(l.note, ' ', 3) = ANY({a(codes)})))")
        conds.append(f"({' OR '.join(hit)})")
    if f.kind is not None:
        conds.append(f"l.kind = {a(f.kind)}")
    if f.purpose is not None:
        conds.append(f"c.purpose = {a(f.purpose)}")
    if f.paid:
        conds.append("l.amount <> 0")
    return " AND ".join(conds), a


async def _rows(where: str, a: Args, limit: int, offset: int = 0):
    rows = await platform().fetch(
        f"""SELECT l.id, l.company, c.name AS company_name, l.actor, act.name AS actor_name, l.kind, l.delta_seats,
                   l.old_expires, l.new_expires, l.amount, l.ref_no, l.note, l.at
            FROM company_ledger l
            JOIN company c ON c.id = l.company
            LEFT JOIN account act ON act.id = l.actor
            WHERE {where}
            ORDER BY l.id DESC
            LIMIT {a(limit)} OFFSET {a(offset)}""",
        *a.values,
    )
    return [dict(r) | {"note": readable_note(r["kind"], r["note"])} for r in rows]


@router.get("/ledger")
async def ledger(
    who: Annotated[StaffWho, require_staff("company.billing")],
    f: Annotated[LedgerFilter, Depends()],
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    """所有企业的变更台账。summary 是当前筛选下的合计，不只是这一页。"""
    where, a = _where(f)
    kinds = await platform().fetch(
        f"""SELECT l.kind, count(*) AS count, count(*) FILTER (WHERE l.amount <> 0) AS paid_count, coalesce(sum(l.amount), 0) AS amount
            FROM company_ledger l JOIN company c ON c.id = l.company
            WHERE {where} GROUP BY l.kind ORDER BY 4 DESC, 2 DESC, 1""",
        *a.values,
    )
    count = sum(k["count"] for k in kinds)
    rows = await _rows(where, a, size, (page - 1) * size)
    summary = {
        "amount": sum((k["amount"] for k in kinds), ZERO),
        "paid_count": sum(k["paid_count"] for k in kinds),
        "kinds": [dict(k) for k in kinds],
    }
    return Reply({"rows": rows, "count": count, "page": page, "size": size, "summary": summary})


@router.get(
    "/ledger/export",
    response_class=Response,
    responses={200: {"description": "变更台账 Excel", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def ledger_export(who: Annotated[StaffWho, require_staff("company.billing")], f: Annotated[LedgerFilter, Depends()]):
    """按当前筛选导出全部行。导出会带走客户和金额，所以记审计。"""
    where, a = _where(f)
    rows = await _rows(where, a, MAX_ROWS + 1)
    if len(rows) > MAX_ROWS:
        raise Stop(422, f"符合条件的超过 {MAX_ROWS} 条，请缩小日期范围后再导出")
    total: Decimal = sum((r["amount"] for r in rows if r["amount"] is not None), ZERO)
    period = f"{f.since or '最早'} 至 {f.until or '现在'}"
    file = await sheet(
        f"变更台账 {period}",
        HEAD,
        [[r["at"].astimezone(ZONE), r["company"], r["company_name"], KINDS.get(r["kind"], r["kind"]), r["delta_seats"] or None, r["old_expires"], r["new_expires"],
          r["amount"], r["ref_no"], r["note"], r["actor_name"]] for r in rows],
        f"时间 {period}；共 {len(rows)} 条，登记金额合计 {total:.2f} 元。金额由运营人员手工登记，不代表已经到账。",
    )
    await log_audit(
        platform(),
        who.account,
        "ledger.export",
        after_data={"rows": len(rows)} | {k: v for k, v in vars(f).items() if v not in (None, "", False)},
    )
    return file
