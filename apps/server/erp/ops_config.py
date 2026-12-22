"""运行时软件配置与轻量平台运营概览：仅访问平台库，不遍历业务库。"""
import datetime as dt
import ipaddress
import re
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .db import ZONE, Reply, platform
from .ops_auth import StaffWho, require_staff
from .rules import Stop

public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api")

# 企业状态的判定条件：概览的数字和企业列表的筛选共用这一份，点进去的家数才对得上。c 是 company，{today} 换成日期参数。
# 几项可以同时成立：正常使用里包含 7 天内到期的，卡住的也可能快到期。
OPEN = "c.state <> 'closed'"      # 已注销的只在专门查它时才列出来，概览里都不算
GONE = "已注销"                    # 登录账号注销以后，手机号改成“已注销-编号”，只留着给台账和审计引用
LIVING = f"phone NOT LIKE '{GONE}-%'"       # 概览不算、列表不列注销掉的账号
COMPANY_STATUS = {
    "active": "c.state = 'active' AND NOT c.frozen AND c.expires >= {today}",
    "expiring": "NOT c.frozen AND c.expires BETWEEN {today} AND {today}::date + 7",
    "expired": "NOT c.frozen AND c.expires < {today}",
    "frozen": f"c.frozen AND {OPEN}",
    "stuck": "c.state = 'opening' AND c.created_at < now() - interval '10 minutes'",
    "closed": "c.state = 'closed'",
}

CONFIG_KEYS = ("app_name", "support_phone", "support_note", "notice", "help_url", "terms_url", "privacy_url")
LINKS = {"help_url": "帮助链接", "terms_url": "用户协议链接", "privacy_url": "隐私政策链接"}
MAX_LENGTHS = {
    "app_name": 60,
    "support_phone": 40,
    "support_note": 200,
    "notice": 500,
    "help_url": 500,
    "terms_url": 500,
    "privacy_url": 500,
}


def _host(name: str | None) -> bool:
    """浏览器认不认这个主机名，写法不对抛 ValueError。末段是数字的，浏览器只当 IP 看。"""
    if name and ":" in name:
        return bool(ipaddress.IPv6Address(name))
    ascii_name = (name or "").encode("idna")      # 中文域名先换成 xn-- 开头的写法
    if re.fullmatch(rb"\d+|0x[\da-f]*", ascii_name.removesuffix(b".").rsplit(b".", 1)[-1]):
        return bool(ipaddress.IPv4Address(ascii_name.decode()))
    return bool(ascii_name.decode("idna"))


def _validate_value(key: str, raw: str) -> str:
    if label := LINKS.get(key):
        if not raw:
            return ""
        if any(ord(c) < 0x20 or ord(c) == 0x7F or c.isspace() or c == "\\" for c in raw):
            raise Stop(422, f"{label}不能包含控制字符、空白或反斜杠")
        if len(raw) > MAX_LENGTHS[key]:
            raise Stop(422, f"{label}不能超过 {MAX_LENGTHS[key]} 个字符")
        # 客户站（info.ts 的 safeLink）认不出的网址不收，不然保存成功了客户却看不到
        try:
            parts = urlsplit(raw)
            ok = parts.scheme == "https" and raw.startswith("https://") and re.fullmatch(r"[\w.-]+|\[[0-9A-Fa-f:.]+\]", parts.netloc.removesuffix(f":{parts.port}")) and _host(parts.hostname)
        except ValueError:
            ok = False
        if not ok:
            raise Stop(422, f"{label}必须是有效的 https:// 网址，不能带账号密码")
        return raw

    value = raw.strip()
    if len(value) > MAX_LENGTHS[key]:
        raise Stop(422, f"内容不能超过 {MAX_LENGTHS[key]} 个字符")
    return value


@public_router.get("/public/info")
async def public_info():
    rows = await platform().fetch(
        "SELECT key, value FROM ops_config WHERE key = ANY($1::text[])",
        list(CONFIG_KEYS),
    )
    found = {r["key"]: r["value"] for r in rows}
    data = {k: found.get(k, "") for k in CONFIG_KEYS}
    return Reply(data, headers={"Cache-Control": "no-store"})


@router.get("/vendor/config")
async def list_config(who: Annotated[StaffWho, require_staff("config.manage")]):
    rows = await platform().fetch(
        """SELECT c.key, c.value, c.version, c.updated_at, COALESCE(a.name, '') AS updated_by_name
           FROM ops_config c
           LEFT JOIN account a ON a.id = c.updated_by
           ORDER BY array_position($1::text[], c.key)""",
        list(CONFIG_KEYS),
    )
    return Reply({"rows": [dict(r) for r in rows]})


class ConfigEdit(BaseModel):
    value: str
    version: int = Field(ge=1)
    reason: str = Field(default="", max_length=200)


@router.put("/vendor/config/{key}")
async def update_config(who: Annotated[StaffWho, require_staff("config.manage")], key: str, body: ConfigEdit):
    if key not in MAX_LENGTHS:
        raise Stop(404, "不支持这个配置项")
    value = _validate_value(key, body.value)
    reason = body.reason.strip()

    async with platform().acquire() as conn, conn.transaction():
        current = await conn.fetchrow(
            "SELECT value, version FROM ops_config WHERE key = $1 FOR UPDATE",
            key,
        )
        if current is None:
            raise Stop(404, "配置项不存在")
        if current["version"] != body.version:
            raise Stop(409, "配置已被其他人修改，请刷新后重试")
        updated = await conn.fetchrow(
            """UPDATE ops_config
               SET value = $2, version = version + 1, updated_by = $3, updated_at = now()
               WHERE key = $1 AND version = $4
               RETURNING key, value, version, updated_at""",
            key,
            value,
            who.account,
            body.version,
        )
        if updated is None:
            raise Stop(409, "配置已被其他人修改，请刷新后重试")
        await conn.execute(
            """INSERT INTO ops_config_history(key, old_value, new_value, version, actor, reason)
               VALUES ($1, $2, $3, $4, $5, $6)""",
            key,
            current["value"],
            value,
            updated["version"],
            who.account,
            reason,
        )
        from .ops_governance import log_audit
        await log_audit(
            conn,
            who.account,
            "config.update",
            before_data={"key": key, "value": current["value"], "version": current["version"]},
            after_data={"key": key, "value": value, "version": updated["version"]},
            reason=reason,
        )
    return Reply(dict(updated))


@router.get("/vendor/config/{key}/history")
async def config_history(
    who: Annotated[StaffWho, require_staff("config.manage")],
    key: str,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 20,
):
    if key not in MAX_LENGTHS:
        raise Stop(404, "不支持这个配置项")
    count = await platform().fetchval(
        "SELECT count(*) FROM ops_config_history WHERE key = $1",
        key,
    )
    rows = await platform().fetch(
        """SELECT h.id, h.key, h.old_value, h.new_value, h.version, h.actor,
                  COALESCE(a.name, '') AS actor_name, h.reason, h.at
           FROM ops_config_history h
           LEFT JOIN account a ON a.id = h.actor
           WHERE h.key = $1
           ORDER BY h.id DESC
           LIMIT $2 OFFSET $3""",
        key,
        size,
        (page - 1) * size,
    )
    return Reply({"rows": [dict(r) for r in rows], "count": count, "page": page, "size": size})


@router.get("/vendor/overview")
async def overview(who: Annotated[StaffWho, require_staff("company.read")]):
    """只查平台库，严禁遍历各业务库。"""
    today = dt.datetime.now(ZONE).date()
    is_ = {k: v.replace("{today}", "$1") for k, v in COMPANY_STATUS.items()}
    row = await platform().fetchrow(
        f"""SELECT
               (SELECT count(*) FROM account WHERE {LIVING}) AS total_accounts,
               (SELECT count(*) FROM account WHERE vendor) AS vendor_accounts,
               (SELECT count(*) FROM account WHERE disabled AND {LIVING}) AS disabled_accounts,
               (SELECT count(*) FROM company c WHERE {OPEN}) AS total_companies,
               (SELECT count(*) FROM company c WHERE {OPEN} AND purpose = 'customer') AS customer_companies,
               (SELECT count(*) FROM company c WHERE {OPEN} AND purpose = 'test') AS test_companies,
               (SELECT count(*) FROM company c WHERE {OPEN} AND purpose = 'demo') AS demo_companies,
               (SELECT count(*) FROM company c WHERE purpose = 'customer' AND {is_['active']}) AS active_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND (trial OR sub_kind = 'trial') AND NOT frozen AND expires >= $1) AS trial_companies,
               (SELECT count(*) FROM company c WHERE purpose = 'customer' AND {is_['expiring']}) AS expiring_7d,
               (SELECT count(*) FROM company c WHERE purpose = 'customer' AND {is_['expired']}) AS expired_companies,
               (SELECT count(*) FROM company c WHERE purpose = 'customer' AND {is_['frozen']}) AS frozen_companies,
               (SELECT count(*) FROM company c WHERE purpose = 'customer' AND {is_['stuck']}) AS opening_stuck,
               (SELECT count(*) FROM session WHERE expires_at > now()) AS active_sessions""",
        today,
    )
    return Reply({"today": today, **dict(row)})
