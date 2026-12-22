"""新开及恢复账套。归档只切换活动版本，不删除旧单、不改流水。"""

import hashlib
import secrets
import time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import engine
from .auth import route
from .db import Work
from .rules import Stop

router = APIRouter(prefix="/api")


def owner(w):
    if w.me["role"] != "owner":
        raise Stop(403, "只有老板能管理账套")


class Plan(BaseModel):
    mode: Literal["keep", "all", "restore"]
    target: int | None = None


class Confirm(BaseModel):
    challenge: str = Field(min_length=20, max_length=64)
    name: str = Field(min_length=1, max_length=80)


async def totals(w):
    return dict(
        await w.db.fetchrow("""SELECT (SELECT count(*) FROM product) AS products,
        (SELECT count(*) FROM party) AS parties,(SELECT count(*) FROM doc) AS documents,
        (SELECT count(*) FROM cash) AS payments,(SELECT count(*) FROM voucher) AS vouchers,
        (SELECT coalesce(max(id),0) FROM log) AS latest""")
    )


@route(router, "GET", "/books")
async def history(w: Work):
    owner(w)
    here = w.me["edition"]
    rows = await w.db.fetch(
        """SELECT id,mode,created_at,archived_at,totals FROM ledger_book
            WHERE id<>$1 ORDER BY archived_at DESC""",
        here,
    )
    return {"current": here, "rows": [{"id": here, "mode": "current", "totals": await totals(w)}, *rows]}


async def exclusive(w: Work):
    # 预览和确认都避开在途操作，防止较早取号的事务在预览之后才提交。
    if not await w.db.fetchval("SELECT pg_try_advisory_xact_lock($1)", w.company):
        raise Stop(409, "还有其他操作进行中，请稍后重试")


@route(router, "POST", "/books/preview")
async def preview(w: Work, body: Plan):
    owner(w)
    await exclusive(w)
    if body.mode == "restore":
        if body.target is None or not await w.db.fetchval(
            "SELECT 1 FROM ledger_book WHERE id=$1 AND archived_at IS NOT NULL", body.target
        ):
            raise Stop(404, "找不到已归档账套")
    elif body.target is not None:
        raise Stop(422, "新开账套不需要选择历史版本")
    challenge = secrets.token_urlsafe(24)
    stats = await totals(w)
    plan = {
        "hash": hashlib.sha256(challenge.encode()).hexdigest(),
        "owner": w.account,
        "expires": int(time.time()) + 180,
        "generation": w.me["generation"],
        "mode": body.mode,
        "target": body.target,
        "totals": stats,
    }
    await w.db.execute("UPDATE tenant SET pending=$2 WHERE id=$1", w.company, plan)
    return {
        "name": w.me["tenant_name"],
        "challenge": challenge,
        "mode": body.mode,
        "target": body.target,
        "totals": stats,
        "seconds": 180,
    }


@route(router, "POST", "/books/apply")
async def apply(w: Work, body: Confirm):
    owner(w)
    await exclusive(w)
    plan = await w.db.fetchval("SELECT pending FROM tenant WHERE id=$1 FOR NO KEY UPDATE", w.company)
    if (
        not plan
        or plan["owner"] != w.account
        or plan["generation"] != w.me["generation"]
        or plan["expires"] < time.time()
        or not secrets.compare_digest(plan["hash"], hashlib.sha256(body.challenge.encode()).hexdigest())
    ):
        raise Stop(409, "确认已失效，请重新预览")
    if body.name != w.me["tenant_name"]:
        raise Stop(422, "请完整输入企业名称")
    if plan["totals"] != await totals(w):
        raise Stop(409, "预览后还有业务变更，请重新确认")
    return await engine.switch_book(w, plan)
