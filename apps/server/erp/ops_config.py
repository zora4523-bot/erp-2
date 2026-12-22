"""运行时软件配置与轻量平台运营概览：仅访问平台库，不遍历业务库。"""
import datetime as dt
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .db import ZONE, Reply, platform
from .ops_auth import StaffWho, require_staff
from .rules import Stop

public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api")

CONFIG_KEYS = ("app_name", "support_phone", "support_note", "notice", "help_url")
MAX_LENGTHS = {
    "app_name": 60,
    "support_phone": 40,
    "support_note": 200,
    "notice": 500,
    "help_url": 500,
}


def _validate_value(key: str, raw: str) -> str:
    if key == "help_url":
        if not raw:
            return ""
        if any(ord(c) < 0x20 or ord(c) == 0x7F or c.isspace() or c == "\\" for c in raw):
            raise Stop(422, "帮助链接不能包含控制字符、空白或反斜杠")
        if len(raw) > MAX_LENGTHS[key]:
            raise Stop(422, f"帮助链接不能超过 {MAX_LENGTHS[key]} 个字符")
        parts = urlsplit(raw)
        if parts.scheme != "https" or not raw.startswith("https://") or not parts.hostname:
            raise Stop(422, "帮助链接必须是有效的 https:// 网址")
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
    soon = today + dt.timedelta(days=7)
    row = await platform().fetchrow(
        """SELECT
               (SELECT count(*) FROM account) AS total_accounts,
               (SELECT count(*) FROM account WHERE vendor) AS vendor_accounts,
               (SELECT count(*) FROM account WHERE disabled) AS disabled_accounts,
               (SELECT count(*) FROM company) AS total_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer') AS customer_companies,
               (SELECT count(*) FROM company WHERE purpose = 'test') AS test_companies,
               (SELECT count(*) FROM company WHERE purpose = 'demo') AS demo_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND state = 'active' AND NOT frozen AND expires >= $1) AS active_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND (trial OR sub_kind = 'trial') AND NOT frozen AND expires >= $1) AS trial_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND NOT frozen AND expires >= $1 AND expires <= $2) AS expiring_7d,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND NOT frozen AND expires < $1) AS expired_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND frozen) AS frozen_companies,
               (SELECT count(*) FROM company WHERE purpose = 'customer' AND state = 'opening' AND created_at < now() - interval '10 minutes') AS opening_stuck,
               (SELECT count(*) FROM session WHERE expires_at > now()) AS active_sessions""",
        today,
        soon,
    )
    return Reply({"today": today, **dict(row)})
