"""运营后台 P0 平台治理：审计日志、账号治理、企业乐观锁操作与变动台账。"""
import datetime as dt
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .db import ZONE, Args, Reply, platform
from .ops_auth import StaffWho, check_perm, is_staff_or_vendor, require_staff
from .rules import Stop

router = APIRouter(prefix="/api/vendor")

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
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    a = Args()
    conds = ["true"]
    if q := q.strip():
        like = a(f"%{q}%")
        conds.append(f"(v.action ILIKE {like} OR v.reason ILIKE {like} OR v.ref_no ILIKE {like} OR coalesce(act.name, '') ILIKE {like})")
    if action := action.strip():
        conds.append(f"v.action = {a(action)}")
    if company is not None:
        conds.append(f"v.target_company = {a(company)}")
    if account is not None:
        conds.append(f"v.target_account = {a(account)}")
    where = " AND ".join(conds)
    plat = platform()
    count = await plat.fetchval(
        f"SELECT count(*) FROM vendor_audit v LEFT JOIN account act ON act.id = v.actor WHERE {where}",
        *a.values,
    )
    rows = await plat.fetch(
        f"""SELECT v.id, v.actor, act.name AS actor_name, v.action, v.target_company, v.target_account,
                   v.before_data, v.after_data, v.reason, v.ref_no, v.at
            FROM vendor_audit v
            LEFT JOIN account act ON act.id = v.actor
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
    conds = ["true"]
    if q := q.strip():
        like = a(f"%{q}%")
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
    reason = body.reason.strip()
    if not reason:
        raise Stop(422, "请填写操作原因")
    async with platform().acquire() as c, c.transaction():
        acc = await c.fetchrow(
            "SELECT id, vendor, disabled, disabled_reason, disabled_at FROM account WHERE id = $1 FOR UPDATE",
            ref,
        )
        if acc is None:
            raise Stop(404, "找不到这个账号")
        if acc["vendor"] or await is_staff_or_vendor(c, ref):
            raise Stop(403, "我们自己人的账号不能在这里操作")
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
        dev_ids = await c.fetch("SELECT id FROM device WHERE account = $1", ref)
        keys = [f"p:{acc['phone']}", f"j:{ref}", f"change:{ref}"] + [f"d:{d['id']}" for d in dev_ids]
        cleared = await c.fetchval(
            "WITH d AS (DELETE FROM login_guard WHERE who = ANY($1) RETURNING 1) SELECT count(*)::int FROM d",
            keys,
        )
        await log_audit(
            c,
            who.account,
            "account.unlock",
            target_account=ref,
            after_data={"cleared": cleared},
            reason=body.reason,
        )
    return Reply({"ok": True, "cleared": cleared})


# ---------- 企业治理动作与变动台账 ----------

class CompanyActionIn(BaseModel):
    action: Literal["renew", "seats", "freeze", "unfreeze", "note", "purpose", "sub_kind", "plan"]
    version: int = Field(ge=1)
    expires: dt.date | None = None
    seats: int | None = Field(default=None, ge=1, le=10000)
    note: str | None = Field(default=None, max_length=500)
    purpose: Literal["customer", "test", "demo"] | None = None
    sub_kind: Literal["trial", "paid", "gift"] | None = None
    plan: str | None = Field(default=None, max_length=64)
    amount: Decimal | None = Field(default=None, ge=0)
    ref_no: str = Field(default="", max_length=100)
    reason: str = Field(default="", max_length=500)


ACTION_PERMS: dict[str, str] = {
    "note": "company.note",
    "renew": "company.billing",
    "seats": "company.billing",
    "plan": "company.billing",
    "sub_kind": "company.billing",
    "purpose": "company.billing",
    "freeze": "company.freeze",
    "unfreeze": "company.freeze",
}


@router.post("/companies/{ref}/action")
async def company_action(who: Annotated[StaffWho, require_staff()], ref: int, body: CompanyActionIn):
    check_perm(who, ACTION_PERMS[body.action])
    reason = body.reason.strip()
    if body.action in ("renew", "freeze", "unfreeze") and not reason:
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
                """INSERT INTO company_ledger(company, actor, kind, delta_seats, old_expires, new_expires, amount, ref_no, note)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)""",
                ref,
                who.account,
                body.action,
                delta_seats,
                old_expires,
                new_expires,
                body.amount,
                ref_no,
                ledger_note,
            )

        await log_audit(
            c,
            who.account,
            f"company.{body.action}",
            target_company=ref,
            before_data=dict(old),
            after_data=dict(new),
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
    return Reply({"rows": [dict(r) for r in rows], "count": count, "page": page, "size": size})
