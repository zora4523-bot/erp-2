"""运营后台 P0 平台治理：审计日志、账号治理、企业乐观锁操作与变动台账。"""
import datetime as dt
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from . import config
from .auth import PHONE, clear_guard
from .db import ZONE, Args, Reply, books, platform
from .ops_auth import StaffWho, check_perm, is_staff_or_vendor, require_staff
from .ops_config import LIVING
from .rules import Stop

router = APIRouter(prefix="/api/vendor")

# 筛选用的日期，按本地时区算一整天
Day = Annotated[dt.date | None, Query(ge=dt.date(2000, 1, 1), le=dt.date(2999, 12, 31))]
# 人工登记的金额，和台账的 numeric(14,2) 一致，多出的小数位直接拒绝，不悄悄四舍五入
Amount = Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)]
# 提交编号：页面每打开一次表单生成一个，断网重试时用同一个，服务端认出来就不再登记第二遍
RequestKey = Annotated[str | None, Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]


def request_mark(body: BaseModel) -> str:
    """提交内容的指纹。版本号不算，页面刷新过也是同一次；内容里可能有初始密码，所以带密钥算，光看台账猜不回去。"""
    return hmac.new(config.ops_key_bytes(), body.model_dump_json(exclude={"request", "version"}).encode(), hashlib.sha256).hexdigest()


def contains(q: str) -> str:
    """ILIKE 的“包含”。单号里常有下划线，_ 和 % 要当普通字符找。"""
    return "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"


def day_range(a: Args, column: str, since: dt.date | None, until: dt.date | None) -> list[str]:
    """起止两天都包含在内。"""
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    out = []
    if since:
        out.append(f"{column} >= {a(dt.datetime.combine(since, dt.time.min, ZONE))}")
    if until:
        out.append(f"{column} < {a(dt.datetime.combine(until + dt.timedelta(days=1), dt.time.min, ZONE))}")
    return out

_SENSITIVE_KEYS = (
    "password",
    "token",
    "secret",
    "proof",
    "credential",
    "cookie",
    "authorization",
    "api_key",
    "apikey",
)


def mask_phone(phone: str | None) -> str:
    """手机号脱敏：13812340000 -> 138****0000。"""
    if not phone:
        return ""
    s = str(phone)
    if len(s) >= 7:
        return f"{s[:3]}****{s[-4:]}"
    if len(s) > 2:
        return s[0] + "*" * (len(s) - 2) + s[-1]
    return "*" * len(s)


def _is_sensitive_key(key: str) -> bool:
    low = key.lower()
    return any(part in low for part in _SENSITIVE_KEYS)


def _json_default(x: Any):
    if isinstance(x, (dt.date, dt.datetime)):
        return x.isoformat()
    if isinstance(x, Decimal):
        return format(x, "f")
    return str(x)


def scrub(value: Any) -> Any:
    """递归剔除密码、令牌、密钥、凭证等敏感键，并转为可安全存入 JSONB 的结构。"""
    if isinstance(value, Mapping):
        return {str(k): scrub(v) for k, v in value.items() if not _is_sensitive_key(str(k))}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, (dt.date, dt.datetime, Decimal)):
        return _json_default(value)
    return value


def _to_jsonb(data: Mapping | None) -> dict | None:
    if data is None:
        return None
    cleaned = scrub(data)
    return json.loads(json.dumps(cleaned, ensure_ascii=False, default=_json_default))


async def log_audit(
    conn,
    actor: int | None,
    action: str,
    *,
    target_company: int | None = None,
    target_account: int | None = None,
    before_data: Mapping | None = None,
    after_data: Mapping | None = None,
    reason: str = "",
    ref_no: str = "",
) -> int:
    """写入只追加审计日志，自动剔除敏感字段。"""
    return await conn.fetchval(
        """INSERT INTO vendor_audit(actor, action, target_company, target_account, before_data, after_data, reason, ref_no)
           VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8)
           RETURNING id""",
        actor,
        action,
        target_company,
        target_account,
        _to_jsonb(before_data),
        _to_jsonb(after_data),
        reason.strip(),
        ref_no.strip(),
    )


# ---------- 审计日志 ----------

@router.get("/audit")
async def audit_list(
    who: Annotated[StaffWho, require_staff("audit.read")],
    q: str = "",
    action: str = "",
    company: int | None = None,
    account: int | None = None,
    since: Day = None,
    until: Day = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    a = Args()
    conds = ["true", *day_range(a, "v.at", since, until)]
    if q := q.strip():
        like = a(contains(q))
        conds.append(f"(v.action ILIKE {like} OR v.reason ILIKE {like} OR v.ref_no ILIKE {like} OR act.name ILIKE {like} OR co.name ILIKE {like} OR tar.name ILIKE {like})")
    if action := action.strip():
        conds.append(f"v.action = {a(action)}")
    if company is not None:
        conds.append(f"v.target_company = {a(company)}")
    if account is not None:
        conds.append(f"v.target_account = {a(account)}")
    where = " AND ".join(conds)
    joins = "LEFT JOIN account act ON act.id = v.actor LEFT JOIN company co ON co.id = v.target_company LEFT JOIN account tar ON tar.id = v.target_account"
    plat = platform()
    count = await plat.fetchval(
        f"SELECT count(*) FROM vendor_audit v {joins} WHERE {where}",
        *a.values,
    )
    rows = await plat.fetch(
        f"""SELECT v.id, v.actor, act.name AS actor_name, v.action, v.target_company, co.name AS company_name, v.target_account, tar.name AS account_name,
                   v.before_data, v.after_data, v.reason, v.ref_no, v.at
            FROM vendor_audit v {joins}
            WHERE {where}
            ORDER BY v.id DESC
            LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    return Reply({"rows": [dict(r) for r in rows], "count": count, "page": page, "size": size})


# ---------- 平台账号治理 ----------

@router.get("/accounts")
async def account_list(
    who: Annotated[StaffWho, require_staff("account.manage")],
    q: str = "",
    disabled: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    a = Args()
    conds = [LIVING]
    if q := q.strip():
        like = a(contains(q))
        conds.append(f"(acc.name ILIKE {like} OR acc.phone LIKE {like} OR acc.disabled_reason ILIKE {like})")
    if disabled is not None:
        conds.append(f"acc.disabled = {a(disabled)}")
    where = " AND ".join(conds)
    plat = platform()
    count = await plat.fetchval(f"SELECT count(*) FROM account acc WHERE {where}", *a.values)
    rows = await plat.fetch(
        f"""SELECT acc.id, acc.phone, acc.name, acc.vendor, acc.temp,
                   acc.disabled, acc.disabled_reason, acc.disabled_at, acc.created_at,
                   (SELECT count(*)::int FROM membership m WHERE m.account = acc.id) AS company_count,
                   (SELECT count(*)::int FROM session s WHERE s.account = acc.id AND s.expires_at > now()) AS session_count,
                   (SELECT max(lg.until) FROM login_guard lg
                    WHERE lg.who IN ('p:' || acc.phone, 'j:' || acc.id::text, 'change:' || acc.id::text)
                      AND lg.fails >= 5 AND lg.until > now()) AS locked_until
            FROM account acc
            WHERE {where}
            ORDER BY acc.id DESC
            LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    out = []
    for r in rows:
        item = dict(r)
        item["phone"] = mask_phone(item["phone"])
        out.append(item)
    return Reply({"rows": out, "count": count, "page": page, "size": size})


@router.get("/accounts/{ref}")
async def account_detail(who: Annotated[StaffWho, require_staff("account.manage")], ref: int):
    plat = platform()
    acc = await plat.fetchrow(
        """SELECT id, phone, name, vendor, temp, disabled, disabled_reason, disabled_at, created_at
           FROM account WHERE id = $1""",
        ref,
    )
    if acc is None:
        raise Stop(404, "找不到这个账号")
    companies = await plat.fetch(
        """SELECT c.id, c.name, c.state, c.frozen, c.expires, c.seats, c.purpose, c.sub_kind,
                  (m.code IS NULL) AS joined, (c.owner = $1) AS is_owner
           FROM membership m
           JOIN company c ON c.id = m.company
           WHERE m.account = $1
           ORDER BY c.id DESC""",
        ref,
    )
    session_count = await plat.fetchval(
        "SELECT count(*)::int FROM session WHERE account = $1 AND expires_at > now()",
        ref,
    )
    devices = await plat.fetch(
        """SELECT id, name, created_at, used_at, revoked_at
           FROM device WHERE account = $1
           ORDER BY id DESC""",
        ref,
    )
    guard_keys = [f"p:{acc['phone']}", f"j:{ref}", f"change:{ref}"] + [f"d:{d['id']}" for d in devices]
    locked_until = await plat.fetchval(
        "SELECT max(until) FROM login_guard WHERE who = ANY($1) AND fails >= 5 AND until > now()",
        guard_keys,
    )
    info = dict(acc)
    info["phone"] = mask_phone(info["phone"])
    return Reply({
        "account": info,
        "companies": [dict(c) for c in companies],
        "session_count": session_count,
        "devices": [dict(d) for d in devices],
        "locked_until": locked_until,
        "today": dt.datetime.now(ZONE).date(),
    })


class AccountNameIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    reason: str = Field(default="", max_length=500)


@router.post("/accounts/{ref}/name")
async def account_rename(who: Annotated[StaffWho, require_staff("account.manage")], ref: int, body: AccountNameIn):
    name = body.name.strip()
    if not name:
        raise Stop(422, "请填写姓名")
    async with platform().acquire() as c, c.transaction():
        old = await c.fetchrow("SELECT id, name, vendor FROM account WHERE id = $1 FOR UPDATE", ref)
        if old is None:
            raise Stop(404, "找不到这个账号")
        if old["vendor"] or await is_staff_or_vendor(c, ref):
            raise Stop(403, "我们自己人的账号不能在这里改")
        await c.execute("UPDATE account SET name = $2 WHERE id = $1", ref, name)
        await log_audit(
            c,
            who.account,
            "account.name",
            target_account=ref,
            before_data={"name": old["name"]},
            after_data={"name": name},
            reason=body.reason,
        )
    return Reply({"ok": True, "name": name})


class AccountDisableIn(BaseModel):
    disabled: bool
    reason: str = Field(default="", max_length=500)


@router.post("/accounts/{ref}/disable")
async def account_disable(who: Annotated[StaffWho, require_staff("account.disable")], ref: int, body: AccountDisableIn):
    """封禁后客户主站和运营后台都不能登录。员工离职也走这里；员工账号不能在这里解封，要用 vendor 命令重新开通，免得顺手把后台权限也放出来。"""
    reason = body.reason.strip()
    if not reason:
        raise Stop(422, "请填写操作原因")
    if ref == who.account:
        raise Stop(403, "不能停用自己的账号，请让另一位管理员操作")
    async with platform().acquire() as c, c.transaction():
        acc = await c.fetchrow(
            "SELECT id, vendor, disabled, disabled_reason FROM account WHERE id = $1 FOR UPDATE",
            ref,
        )
        if acc is None:
            raise Stop(404, "找不到这个账号")
        if not body.disabled and (acc["vendor"] or await is_staff_or_vendor(c, ref)):
            raise Stop(403, "员工账号不能在这里解封，请由运维用 vendor 命令重新开通")
        if body.disabled:
            await c.execute(
                "UPDATE account SET disabled = true, disabled_reason = $2, disabled_at = now() WHERE id = $1",
                ref,
                reason,
            )
            sessions_deleted = await c.fetchval(
                "WITH d AS (DELETE FROM session WHERE account = $1 RETURNING 1) SELECT count(*)::int FROM d",
                ref,
            )
            await c.execute("DELETE FROM staff_session WHERE account = $1", ref)
            devices_revoked = await c.fetchval(
                "WITH d AS (UPDATE device SET revoked_at = now() WHERE account = $1 AND revoked_at IS NULL RETURNING 1) SELECT count(*)::int FROM d",
                ref,
            )
            action = "account.disable"
        else:
            await c.execute(
                "UPDATE account SET disabled = false, disabled_reason = '', disabled_at = NULL WHERE id = $1",
                ref,
            )
            sessions_deleted = 0
            devices_revoked = 0
            action = "account.enable"
        await log_audit(
            c,
            who.account,
            action,
            target_account=ref,
            before_data={"disabled": acc["disabled"], "disabled_reason": acc["disabled_reason"]},
            after_data={
                "disabled": body.disabled,
                "disabled_reason": reason if body.disabled else "",
                "sessions_deleted": sessions_deleted,
                "devices_revoked": devices_revoked,
            },
            reason=reason,
        )
    return Reply({
        "ok": True,
        "disabled": body.disabled,
        "sessions_deleted": sessions_deleted,
        "devices_revoked": devices_revoked,
    })


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/accounts/{ref}/revoke")
async def account_revoke(who: Annotated[StaffWho, require_staff("account.manage")], ref: int, body: ReasonIn):
    reason = body.reason.strip()
    if not reason:
        raise Stop(422, "请填写操作原因")
    async with platform().acquire() as c, c.transaction():
        acc = await c.fetchrow("SELECT id, vendor FROM account WHERE id = $1", ref)
        if acc is None:
            raise Stop(404, "找不到这个账号")
        if acc["vendor"] or await is_staff_or_vendor(c, ref):
            raise Stop(403, "我们自己人的账号不能在这里操作")
        sessions_deleted = await c.fetchval(
            "WITH d AS (DELETE FROM session WHERE account = $1 RETURNING 1) SELECT count(*)::int FROM d",
            ref,
        )
        devices_revoked = await c.fetchval(
            "WITH d AS (UPDATE device SET revoked_at = now() WHERE account = $1 AND revoked_at IS NULL RETURNING 1) SELECT count(*)::int FROM d",
            ref,
        )
        await log_audit(
            c,
            who.account,
            "account.revoke",
            target_account=ref,
            after_data={"sessions_deleted": sessions_deleted, "devices_revoked": devices_revoked},
            reason=reason,
        )
    return Reply({"ok": True, "sessions_deleted": sessions_deleted, "devices_revoked": devices_revoked})


@router.post("/accounts/{ref}/unlock")
async def account_unlock(who: Annotated[StaffWho, require_staff("account.manage")], ref: int, body: ReasonIn):
    async with platform().acquire() as c, c.transaction():
        acc = await c.fetchrow("SELECT id, phone, vendor FROM account WHERE id = $1", ref)
        if acc is None:
            raise Stop(404, "找不到这个账号")
        if acc["vendor"] or await is_staff_or_vendor(c, ref):
            raise Stop(403, "我们自己人的账号不能在这里操作")
        cleared = await clear_guard(c, ref, acc["phone"])
        await log_audit(
            c,
            who.account,
            "account.unlock",
            target_account=ref,
            after_data={"cleared": cleared},
            reason=body.reason,
        )
    return Reply({"ok": True, "cleared": cleared})


class AccountPhoneIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    reason: str = Field(min_length=1, max_length=500)


@router.post("/accounts/{ref}/phone")
async def account_phone(who: Annotated[StaffWho, require_staff("account.disable")], ref: int, body: AccountPhoneIn):
    """开通时填错手机号，或者客户换了号码。手机号就是登录名，改了等于把账号交给另一个号码，所以只给管理员；旧登录和设备全部退出，密码不变。"""
    reason = body.reason.strip()
    if not reason:
        raise Stop(422, "请填写操作原因")
    async with platform().acquire() as c, c.transaction():
        acc = await c.fetchrow("SELECT id, phone FROM account WHERE id = $1 FOR UPDATE", ref)
        if acc is None:
            raise Stop(404, "找不到这个账号")
        if await is_staff_or_vendor(c, ref):
            raise Stop(403, "我们自己人的账号不能在这里改")
        if acc["phone"] == body.phone:
            raise Stop(422, "新手机号和原来一样")
        if await c.fetchval("SELECT 1 FROM account WHERE phone = $1", body.phone):
            raise Stop(409, "这个手机号已经有账号，不能改成它")
        await clear_guard(c, ref, acc["phone"])
        await clear_guard(c, ref, body.phone)       # 老板多半已经拿真号码试过几次，不清掉还要再等 10 分钟
        await c.execute("UPDATE account SET phone = $2 WHERE id = $1", ref, body.phone)
        await c.execute("DELETE FROM session WHERE account = $1", ref)
        await c.execute("UPDATE device SET revoked_at = now() WHERE account = $1 AND revoked_at IS NULL", ref)
        await log_audit(
            c,
            who.account,
            "account.phone",
            target_account=ref,
            before_data={"phone": mask_phone(acc["phone"])},
            after_data={"phone": mask_phone(body.phone)},
            reason=reason,
        )
        # 各企业员工表里也存了一份给人看的手机号。放在提交之前：哪家改不了就整体不改，重试时会全部重来
        for m in await c.fetch("SELECT c.id, c.db FROM membership m JOIN company c ON c.id = m.company WHERE m.account = $1", ref):
            async with books(m["db"]).acquire() as db, db.transaction():
                await db.execute("SELECT set_config('app.company', $1, true), set_config('lock_timeout', '2s', true)", str(m["id"]))
                try:
                    await db.execute("UPDATE member SET phone = $2 WHERE account = $1", ref, body.phone)
                except asyncpg.LockNotAvailableError:       # 企业里正好在改这名员工，它又在等我们手上的账号锁，两个库互相看不见
                    raise Stop(409, "这名员工的资料正在被修改，请稍后再试")
    return Reply({"ok": True, "phone": mask_phone(body.phone)})


# ---------- 企业治理动作与变动台账 ----------

class CompanyActionIn(BaseModel):
    action: Literal["renew", "seats", "freeze", "unfreeze", "note", "purpose", "sub_kind", "plan", "adjust"]
    version: int = Field(ge=1)
    expires: dt.date | None = None
    seats: int | None = Field(default=None, ge=1, le=10000)
    note: str | None = Field(default=None, max_length=500)
    purpose: Literal["customer", "test", "demo"] | None = None
    sub_kind: Literal["trial", "paid", "gift"] | None = None
    plan: str | None = Field(default=None, max_length=64)
    amount: Annotated[Decimal | None, Field(max_digits=14, decimal_places=2)] = None      # 只有 adjust 可以是负数
    ref_no: str = Field(default="", max_length=100)
    reason: str = Field(default="", max_length=500)
    request: RequestKey = None


ACTION_PERMS: dict[str, str] = {
    "note": "company.note",
    "renew": "company.billing",
    "seats": "company.billing",
    "plan": "company.billing",
    "sub_kind": "company.billing",
    "purpose": "company.billing",
    "adjust": "company.billing",
    "freeze": "company.freeze",
    "unfreeze": "company.freeze",
}


@router.post("/companies/{ref}/action")
async def company_action(who: Annotated[StaffWho, require_staff()], ref: int, body: CompanyActionIn):
    check_perm(who, ACTION_PERMS[body.action])
    reason = body.reason.strip()
    if body.action in ("renew", "freeze", "unfreeze", "adjust") and not reason:
        raise Stop(422, "请填写操作原因")
    if body.action == "renew" and body.expires is None:
        raise Stop(422, "续期必须填写新的到期日期")
    if body.action == "renew" and body.expires < dt.datetime.now(ZONE).date():
        raise Stop(422, "新的到期日期不能早于今天，要立刻停用请用“暂停”")
    if body.action == "seats" and body.seats is None:
        raise Stop(422, "调整席位必须填写席位数")
    if body.action == "note" and body.note is None:
        raise Stop(422, "请填写备注内容")
    if body.action == "purpose" and body.purpose is None:
        raise Stop(422, "请选择企业用途")
    if body.action == "sub_kind" and body.sub_kind is None:
        raise Stop(422, "请选择订阅类型")
    if body.action == "adjust":
        if not body.amount:
            raise Stop(422, "请填写金额：补登填正数，退款或冲掉多记的填负数")
    elif body.amount is not None and body.amount < 0:
        raise Stop(422, "金额不能是负数，退款或更正请用“更正金额”")
    plan_val = None
    if body.action == "plan":
        plan_val = (body.plan or "").strip()
        if not plan_val:
            raise Stop(422, "请填写套餐")

    async with platform().acquire() as c, c.transaction():
        old = await c.fetchrow(
            "SELECT id, seats, expires, frozen, note, purpose, sub_kind, trial, plan, version FROM company WHERE id = $1 FOR UPDATE",
            ref,
        )
        if old is None:
            raise Stop(404, "找不到这家企业")
        # 钱的更正照样能记：注销以后才退款、补登也很常见
        if body.action != "adjust" and await c.fetchval("SELECT state = 'closed' FROM company WHERE id = $1", ref):
            raise Stop(409, "这家企业已经注销，数据已经清掉，不能再改")
        if body.request and (done := await c.fetchrow("SELECT company, actor, kind, request_mark FROM company_ledger WHERE request = $1", body.request)):
            if (done["company"], done["actor"], done["kind"]) != (ref, who.account, body.action):
                raise Stop(409, "提交编号重复，请关掉表单重新填写", code="request_used")
            if done["request_mark"] != request_mark(body):
                raise Stop(409, "上一次提交已经按原来的内容保存，这次改的没有保存。请关掉表单，核对现在的内容再改", code="request_changed")
            return Reply({"ok": True, "version": old["version"], "company": dict(old), "repeated": True})
        if body.action == "note" and old["note"] == body.note:       # 备注不进台账，没有编号可认；已经是这个内容就算保存好了
            return Reply({"ok": True, "version": old["version"], "company": dict(old), "repeated": True})
        if old["version"] != body.version:
            raise Stop(409, "企业信息已被其他人修改，请刷新后重试", code="version_conflict")
        # 没改内容就不记，免得以为续上了，其实只多了一笔金额
        same = {"renew": ("expires", body.expires, "新到期日和原来一样，没有保存"), "seats": ("seats", body.seats, "席位数和原来一样，没有保存"),
                "plan": ("plan", plan_val, "套餐和原来一样，没有保存"), "sub_kind": ("sub_kind", body.sub_kind, "订阅类型和原来一样，没有保存"),
                "purpose": ("purpose", body.purpose, "用途和原来一样，没有保存"),
                "freeze": ("frozen", True, "这家企业已经是暂停状态"), "unfreeze": ("frozen", False, "这家企业没有暂停")}.get(body.action)
        if same and old[same[0]] == same[1]:
            raise Stop(422, same[2])

        # 仅更新当前动作对应字段，防止改备注等操作覆盖并发续期/席位变更。
        if body.action == "renew":
            sql = "UPDATE company SET expires = $3, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, body.expires)
        elif body.action == "seats":
            sql = "UPDATE company SET seats = $3, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, body.seats)
        elif body.action == "freeze":
            sql = "UPDATE company SET frozen = true, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version)
        elif body.action == "unfreeze":
            sql = "UPDATE company SET frozen = false, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version)
        elif body.action == "note":
            sql = "UPDATE company SET note = $3, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, body.note)
        elif body.action == "purpose":
            sql = "UPDATE company SET purpose = $3, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, body.purpose)
        elif body.action == "plan":
            sql = "UPDATE company SET plan = $3, version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, plan_val)
        elif body.action == "adjust":
            sql = "UPDATE company SET version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version)
        else:  # sub_kind
            sql = "UPDATE company SET sub_kind = $3, trial = ($3 = 'trial'), version = version + 1 WHERE id = $1 AND version = $2"
            args = (ref, body.version, body.sub_kind)

        new = await c.fetchrow(
            sql + " RETURNING id, seats, expires, frozen, note, purpose, sub_kind, trial, plan, version",
            *args,
        )
        if new is None:
            raise Stop(409, "企业信息已被其他人修改，请刷新后重试", code="version_conflict")

        ref_no = body.ref_no.strip()
        if body.action != "note":
            delta_seats = 0
            old_expires = None
            new_expires = None
            ledger_note = reason
            if body.action == "renew":
                old_expires, new_expires = old["expires"], new["expires"]
            elif body.action == "seats":
                delta_seats = new["seats"] - old["seats"]
            elif body.action == "purpose":
                ledger_note = f"{old['purpose']} -> {new['purpose']}" + (f" ({reason})" if reason else "")
            elif body.action == "sub_kind":
                ledger_note = f"{old['sub_kind']} -> {new['sub_kind']}" + (f" ({reason})" if reason else "")
            elif body.action == "plan":
                ledger_note = f"{old['plan']} -> {new['plan']}" + (f" ({reason})" if reason else "")
            await c.execute(
                """INSERT INTO company_ledger(company, actor, kind, delta_seats, old_expires, new_expires, amount, ref_no, note, request, request_mark)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)""",
                ref,
                who.account,
                body.action,
                delta_seats,
                old_expires,
                new_expires,
                body.amount,
                ref_no,
                ledger_note,
                body.request,
                request_mark(body) if body.request else None,
            )

        await log_audit(
            c,
            who.account,
            f"company.{body.action}",
            target_company=ref,
            before_data=dict(old),
            after_data=dict(new) | ({} if body.amount is None else {"amount": body.amount}),
            reason=reason,
            ref_no=ref_no,
        )

    return Reply({"ok": True, "version": new["version"], "company": dict(new)})


@router.get("/companies/{ref}/ledger")
async def company_ledger(
    who: Annotated[StaffWho, require_staff("company.read")],
    ref: int,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    from .ops_ledger import readable_note

    plat = platform()
    if await plat.fetchval("SELECT 1 FROM company WHERE id = $1", ref) is None:
        raise Stop(404, "找不到这家企业")
    count = await plat.fetchval("SELECT count(*) FROM company_ledger WHERE company = $1", ref)
    rows = await plat.fetch(
        """SELECT l.id, l.company, l.actor, act.name AS actor_name, l.kind, l.delta_seats,
                  l.old_expires, l.new_expires, l.amount, l.ref_no, l.note, l.at
           FROM company_ledger l
           LEFT JOIN account act ON act.id = l.actor
           WHERE l.company = $1
           ORDER BY l.id DESC
           LIMIT $2 OFFSET $3""",
        ref,
        size,
        (page - 1) * size,
    )
    return Reply({"rows": [dict(r) | {"note": readable_note(r["kind"], r["note"])} for r in rows], "count": count, "page": page, "size": size})
