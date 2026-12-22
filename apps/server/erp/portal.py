"""电脑登录配对、企业内容和服务详情。二维码仅供手机定位请求，浏览器单独持有兑换凭据。"""

import hashlib
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, HttpUrl

from . import config
from .auth import Who, current, open_session, route
from .catalog import Page, Size
from .db import Reply, Work, platform, work
from .rules import Stop

router = APIRouter(prefix="/api")
User = Annotated[Who, Depends(current)]
PAIR_COOKIE = "erp_qr_pending"


class Ticket(BaseModel):
    ticket: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class Decision(Ticket):
    code: str = Field(pattern=r"^[0-9]{6}$")
    approve: bool


def fingerprint(value):
    return hashlib.sha256(value.encode()).digest()


def browser(request):
    if request.headers.get("x-erp") != "1" or request.headers.get("x-erp-app"):
        raise Stop(403, "请在电脑端发起扫码登录")


@router.post("/qr/start")
async def start(request: Request):
    browser(request)
    ticket, proof, code = secrets.token_urlsafe(24), secrets.token_urlsafe(32), f"{secrets.randbelow(1000000):06d}"
    origin = fingerprint(request.client.host if request.client else "unknown")
    async with platform().acquire() as c, c.transaction():
        await c.execute("DELETE FROM qr_login WHERE expires_at<=now()")
        if await c.fetchval("SELECT count(*) FROM qr_login WHERE origin=$1", origin) >= 100:
            raise Stop(429, "请求频繁，请稍后重试")
        await c.execute(
            "INSERT INTO qr_login(ticket,proof,code,agent,origin) VALUES($1,$2,$3,$4,$5)",
            fingerprint(ticket),
            fingerprint(proof),
            code,
            request.headers.get("user-agent", "")[:180],
            origin,
        )
    reply = Reply({"ticket": ticket, "code": code, "seconds": 90}, headers={"Cache-Control": "no-store"})
    reply.set_cookie(PAIR_COOKIE, proof, path="/api/qr", max_age=120, httponly=True, secure=config.HTTPS, samesite="strict")
    return reply


@router.post("/qr/info")
async def info(body: Ticket, who: User):
    row = await platform().fetchrow(
        """SELECT agent,code,expires_at FROM qr_login
        WHERE ticket=$1 AND expires_at>now() AND state='waiting'""",
        fingerprint(body.ticket),
    )
    if row is None:
        raise Stop(410, "登录码已过期或被处理")
    return Reply(dict(row), headers={"Cache-Control": "no-store"})


@router.post("/qr/decide")
async def decide(body: Decision, who: User):
    if not who.company:
        raise Stop(409, "请先选择企业")
    async with work(who.company, who.account, who.at) as w:
        if body.approve:
            acc = await platform().fetchrow("SELECT vendor, temp, disabled FROM account WHERE id=$1", who.account)
            if acc is None or acc["disabled"]:
                raise Stop(403, "这个账号已被停用，请联系管理员")
            if acc["vendor"] or acc["temp"]:
                raise Stop(403, "厂商账号或临时密码不能授权电脑登录")
        ok = await platform().fetchval(
            """UPDATE qr_login SET source=$1,company=$2,state=$3
            WHERE ticket=$4 AND code=$5 AND expires_at>now() AND state='waiting' RETURNING true""",
            who.token,
            who.company,
            "approved" if body.approve else "denied",
            fingerprint(body.ticket),
            body.code,
        )
        if not ok:
            raise Stop(409, "登录码已失效或确认数字不符")
        await w.log("确认电脑登录" if body.approve else "取消电脑登录")
    return Reply({"ok": True})


@router.post("/qr/poll")
async def poll(body: Ticket, request: Request):
    browser(request)
    proof = request.cookies.get(PAIR_COOKIE)
    if not proof:
        raise Stop(403, "请在发起扫码的电脑上继续")
    async with platform().acquire() as c, c.transaction():
        row = await c.fetchrow(
            """SELECT source,state,expires_at>now() AS valid,company FROM qr_login
            WHERE ticket=$1 AND proof=$2 FOR UPDATE""",
            fingerprint(body.ticket),
            fingerprint(proof),
        )
        if row and row["valid"] and row["state"] == "waiting":
            return Reply({"state": "waiting"})
        if row:
            await c.execute("DELETE FROM qr_login WHERE ticket=$1", fingerprint(body.ticket))
        reply = Reply({"state": "denied" if row and row["state"] == "denied" else "expired"})
        if row and row["valid"] and row["state"] == "approved":
            account = await c.fetchval(
                """SELECT s.account FROM session s JOIN account a ON a.id=s.account
                WHERE s.token=$1 AND s.company=$2 AND s.expires_at>now() AND NOT a.vendor AND NOT a.temp AND NOT a.disabled
                FOR SHARE OF s, a""",
                row["source"],
                row["company"],
            )
            if account:
                reply = await open_session(account, row["company"], request, connection=c)
        reply.delete_cookie(PAIR_COOKIE, path="/api/qr")
        reply.headers["Cache-Control"] = "no-store"
        return reply


@route(router, "GET", "/service")
async def service(w: Work):
    if w.me["role"] != "owner":
        raise Stop(403, "仅老板可查看套餐详情")
    return await platform().fetchrow(
        """SELECT name,trial,plan,expires,seats,expires-current_date AS remaining
        FROM company WHERE id=$1 AND owner=$2""",
        w.company,
        w.account,
    )


Kind = Literal["notice", "article", "guide", "web", "video"]


class ContentIn(BaseModel):
    kind: Kind
    title: str = Field(min_length=1, max_length=100)
    body: str = Field("", max_length=12000)
    url: str = Field("", max_length=1000)


@route(router, "POST", "/content", "setting.edit")
async def publish(w: Work, body: ContentIn):
    title = body.title.strip()
    if not title:
        raise Stop(422, "请填写标题")
    address = body.url.strip()
    if address or body.kind in ("web", "video"):
        if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in address) or "\\" in address:
            raise Stop(422, "请填写有效的 HTTPS 网址")
        try:
            parsed = HttpUrl(address)
        except ValueError:
            raise Stop(422, "请填写有效的 HTTPS 网址") from None
        if not address.lower().startswith("https://") or parsed.username is not None or parsed.password is not None:
            raise Stop(422, "请填写有效的 HTTPS 网址")
        address = str(parsed)
    elif not body.body.strip():
        raise Stop(422, "请填写内容")
    # 使并发发布的顺序与未读游标一致。
    await w.db.execute("SELECT 1 FROM tenant WHERE id=$1 FOR NO KEY UPDATE", w.company)
    ref = await w.db.fetchval(
        """INSERT INTO content(company,kind,title,body,url,maker) VALUES($1,$2,$3,$4,$5,$6)
        RETURNING id""",
        w.company,
        body.kind,
        title,
        body.body,
        address,
        w.account,
    )
    await w.log("发布企业内容", title)
    return {"id": ref}


@route(router, "POST", "/content/{ref}/withdraw", "setting.edit")
async def withdraw(w: Work, ref: int):
    name = await w.db.fetchval("UPDATE content SET active=false WHERE id=$1 RETURNING title", ref)
    if not name:
        raise Stop(404, "找不到这条内容")
    await w.log("撤下企业内容", name)
    return {"ok": True}


@route(router, "POST", "/content/read")
async def mark_read(w: Work):
    await w.db.execute(
        """UPDATE member SET read_through=greatest(read_through,coalesce(
        (SELECT max(id) FROM content WHERE kind='notice' AND active),0)) WHERE account=$1""",
        w.account,
    )
    return {"ok": True}


@route(router, "GET", "/content")
async def listing(w: Work, kind: Kind = "notice", page: Page = 1, size: Size = 20):
    last = await w.db.fetchval("SELECT read_through FROM member WHERE account=$1", w.account)
    total = await w.db.fetchrow(
        """SELECT count(*) FILTER (WHERE kind=$1) AS count,
        count(*) FILTER (WHERE kind='notice' AND id>$2) AS unread FROM content WHERE active""",
        kind,
        last,
    )
    rows = await w.db.fetch(
        """SELECT id,kind,title,body,url,at,(kind='notice' AND id>$2) AS unread FROM content
        WHERE kind=$1 AND active ORDER BY id DESC LIMIT $3 OFFSET $4""",
        kind,
        last,
        size,
        (page - 1) * size,
    )
    return {**total, "page": page, "size": size, "rows": rows}
