"""运营后台独立认证、TOTP（RFC 6238，纯标准库）、角色权限与会话管理。"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import config
from .auth import PHONE, _DUMMY, check_password
from .db import Reply, platform
from .rules import Stop

router = APIRouter(prefix="/api/ops")

SESSION_SECONDS = 8 * 3600  # 8 小时，不自动续期
GENERIC_LOGIN_ERROR = "账号、密码或动态码不正确"

ROLE_NAMES: dict[str, str] = {
    "admin": "超级管理员",
    "support": "客服",
    "finance": "财务",
    "release": "发布",
}
STAFF_ROLES = tuple(ROLE_NAMES.keys())

# 权限矩阵（唯一来源）
PERMISSIONS: dict[str, tuple[str, ...]] = {
    "company.read": ("admin", "support", "finance", "release"),
    "company.create": ("admin", "support"),
    "company.note": ("admin", "support", "finance"),
    "company.billing": ("admin", "finance"),
    "company.freeze": ("admin", "finance"),
    "account.manage": ("admin", "support"),
    "account.disable": ("admin",),
    "bundle.manage": ("admin", "release"),
    "config.manage": ("admin",),
    "audit.read": ("admin",),
}


def permissions_for(role: str) -> list[str]:
    return sorted(perm for perm, roles in PERMISSIONS.items() if role in roles)


def has_permission(role: str, permission: str) -> bool:
    return role in PERMISSIONS.get(permission, ())


def cookie_name() -> str:
    return "__Host-erp_ops" if config.HTTPS else "erp_ops"


# ---------- TOTP (RFC 6238 / HMAC-SHA1) ----------

def totp_secret(ops_key: bytes, account_id: int, totp_nonce: str) -> bytes:
    """用运维主密钥和账号随机盐派生 TOTP 密钥，数据库泄露也无法伪造动态码。"""
    return hmac.new(ops_key, f"{account_id}:{totp_nonce}".encode("utf-8"), hashlib.sha256).digest()


def _hotp(secret: bytes, counter: int, digits: int = 6) -> str:
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code_int).zfill(digits)


def totp_code(secret: bytes, timestamp: int | None = None, step: int = 30, digits: int = 6) -> str:
    ts = int(time.time()) if timestamp is None else int(timestamp)
    return _hotp(secret, ts // step, digits=digits)


def verify_totp_step(
    secret: bytes,
    code: str,
    timestamp: int | None = None,
    window: int = 1,
    step: int = 30,
    digits: int = 6,
) -> int | None:
    """校验动态码，匹配则返回对应时间步整数，否则返回 None。"""
    cleaned = code.strip()
    if len(cleaned) != digits or not cleaned.isascii() or not cleaned.isdigit():
        return None
    ts = int(time.time()) if timestamp is None else int(timestamp)
    base = ts // step
    for offset in range(-window, window + 1):
        candidate = base + offset
        if candidate < 0:
            continue
        if hmac.compare_digest(_hotp(secret, candidate, digits=digits), cleaned):
            return candidate
    return None


def otpauth_uri(secret: bytes, account_label: str, issuer: str = "ERP运营后台") -> str:
    b32 = base64.b32encode(secret).decode("ascii").rstrip("=")
    label = quote(f"{issuer}:{account_label}", safe=":")
    return f"otpauth://totp/{label}?secret={b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


# ---------- 登录防爆破（独立 ops: 前缀） ----------

async def ops_guard(keys: list[str]):
    if await platform().fetchval(
        """SELECT 1 FROM login_guard
           WHERE who = ANY($1)
             AND fails >= CASE WHEN who LIKE 'ops:i:%' THEN 50 ELSE 5 END
             AND until > now()""",
        keys,
    ):
        raise Stop(429, "登录失败次数过多，请 10 分钟后再试")


async def ops_missed(keys: list[str]):
    await platform().execute(
        """INSERT INTO login_guard SELECT x, 1, now() + interval '10 minutes' FROM unnest($1::text[]) x
           ON CONFLICT (who) DO UPDATE SET
             fails = CASE WHEN login_guard.until > now() THEN login_guard.fails + 1 ELSE 1 END,
             until = now() + interval '10 minutes'""",
        keys,
    )


# ---------- 凭证与当前操作员 ----------

@dataclass(frozen=True)
class StaffWho:
    account: int
    role: str
    phone: str
    name: str
    token_hash: bytes


def ops_credential(request: Request) -> bytes | None:
    """仅接受 Cookie 凭证；禁止 Authorization: Bearer。写操作必须带 X-ERP: 1。"""
    token = request.cookies.get(cookie_name(), "")
    if token and request.method not in ("GET", "HEAD") and request.headers.get("x-erp") != "1":
        raise Stop(403, "请求来源不对")
    return hashlib.sha256(token.encode()).digest() if token else None


async def current_staff(request: Request) -> StaffWho:
    digest = ops_credential(request)
    if not digest:
        raise Stop(401, "请先登录运营后台")
    row = await platform().fetchrow(
        """SELECT s.account, st.role, a.phone, a.name, st.active, a.disabled
           FROM staff_session s
           JOIN staff st ON st.account = s.account
           JOIN account a ON a.id = s.account
           WHERE s.token_hash = $1 AND s.expires_at > now()""",
        digest,
    )
    if row is None or not row["active"] or row["disabled"]:
        raise Stop(401, "运营登录已过期或账号已停用，请重新登录")
    return StaffWho(
        account=row["account"],
        role=row["role"],
        phone=row["phone"],
        name=row["name"],
        token_hash=digest,
    )


def require_staff(permission: str | None = None):
    """生成带权限声明的 FastAPI 依赖，方便路由检查与统一鉴权。"""
    if permission is not None and permission not in PERMISSIONS:
        raise ValueError(f"未知的运营权限：{permission}")

    async def _dep(who: Annotated[StaffWho, Depends(current_staff)]) -> StaffWho:
        if permission is not None and not has_permission(who.role, permission):
            raise Stop(403, "没有权限执行这个操作")
        return who

    _dep._ops_perm = permission  # type: ignore[attr-defined]
    return Depends(_dep)


def check_perm(who: StaffWho, permission: str):
    if not has_permission(who.role, permission):
        raise Stop(403, "没有权限执行这个操作")


async def is_staff_or_vendor(conn, account_id: int) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM account WHERE id = $1 AND vendor) OR EXISTS(SELECT 1 FROM staff WHERE account = $1)",
            account_id,
        )
    )


# ---------- 登录 / 退出 / 当前信息 ----------

class OpsLoginIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=16)


async def _login_failed(keys: list[str], account: int | None, phone: str, ip: str, why: str):
    """记失败次数和审计，对外只回复同一句话。真实原因只进审计；锁定期间的请求到不了这里，记录数有上限。"""
    from .ops_governance import log_audit, mask_phone

    await ops_missed(keys)
    await log_audit(platform(), None, "staff.login_failed", target_account=account, after_data={"phone": mask_phone(phone), "ip": ip}, reason=why)
    raise Stop(401, GENERIC_LOGIN_ERROR)


@router.post("/login")
async def ops_login(body: OpsLoginIn, request: Request):
    from .ops_governance import log_audit

    plat = platform()
    ip = request.client.host if request.client else ""
    keys = [f"ops:{body.phone}", f"ops:i:{ip}"]
    await ops_guard(keys)

    row = await plat.fetchrow(
        """SELECT a.id, a.phone, a.name, a.password, a.disabled,
                  st.role, st.active, st.totp_nonce, st.totp_step
           FROM account a
           LEFT JOIN staff st ON st.account = a.id
           WHERE a.phone = $1""",
        body.phone,
    )
    pw_ok = await check_password(body.password, row["password"] if row else _DUMMY)
    if not pw_ok or row is None:
        await _login_failed(keys, row["id"] if row else None, body.phone, ip, "手机号或密码不对")
    if row["role"] is None or not row["active"] or row["disabled"]:
        await _login_failed(keys, row["id"], body.phone, ip, "不是运营账号或已停用")

    secret = totp_secret(config.ops_key_bytes(), row["id"], row["totp_nonce"])
    step = verify_totp_step(secret, body.code)
    if step is None:
        await _login_failed(keys, row["id"], body.phone, ip, "动态码不对")

    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).digest()

    accepted = None
    async with plat.acquire() as c, c.transaction():
        still_ok = await c.fetchval(
            "SELECT 1 FROM account WHERE id = $1 AND password = $2 AND NOT disabled FOR SHARE",
            row["id"],
            row["password"],
        )
        if still_ok:
            accepted = await c.fetchval(
                """UPDATE staff SET totp_step = $1
                   WHERE account = $2 AND active AND totp_step < $1
                   RETURNING account""",
                step,
                row["id"],
            )
        if accepted is not None:
            await c.execute(
                """INSERT INTO staff_session(token_hash, account, expires_at)
                   VALUES ($1, $2, now() + make_interval(secs => $3))""",
                token_hash,
                row["id"],
                SESSION_SECONDS,
            )
            await c.execute("DELETE FROM login_guard WHERE who = $1 OR until < now()", keys[0])
            await c.execute("DELETE FROM staff_session WHERE expires_at < now()")
            await log_audit(c, row["id"], "staff.login", target_account=row["id"], after_data={"role": row["role"], "ip": ip})
    # 记失败次数要另取一个连接，必须等上面的连接还回去再做，否则并发重放会把连接池占满、互相等死。
    if accepted is None:
        await _login_failed(keys, row["id"], body.phone, ip, "动态码已用过，或账号刚被修改")

    r = Reply({
        "ok": True,
        "account": {"id": row["id"], "phone": row["phone"], "name": row["name"]},
        "role": row["role"],
        "permissions": permissions_for(row["role"]),
    })
    r.set_cookie(
        cookie_name(),
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=config.HTTPS,
        path="/",
    )
    return r


@router.post("/logout")
async def ops_logout(request: Request):
    digest = ops_credential(request)
    if digest:
        await platform().execute("DELETE FROM staff_session WHERE token_hash = $1", digest)
    r = Reply({"ok": True})
    r.delete_cookie(
        cookie_name(),
        path="/",
        httponly=True,
        samesite="strict",
        secure=config.HTTPS,
    )
    return r


@router.get("/me")
async def ops_me(who: Annotated[StaffWho, require_staff()]):
    return Reply({
        "account": {"id": who.account, "phone": who.phone, "name": who.name},
        "role": who.role,
        "permissions": permissions_for(who.role),
    })
