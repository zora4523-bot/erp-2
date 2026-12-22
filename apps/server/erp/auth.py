"""登录、注册企业、切换企业。员工是否停用在业务库里查，停用后下一次点击就进不去。"""
import asyncio
import datetime as dt
import hashlib
import hmac
import inspect
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from . import config
from .db import ZONE, Reply, Work, books, platform, pools, work
from .rules import PERMS, ROLES, Stop

router = APIRouter(prefix="/api")
COOKIE = "erp_session"
PHONE = r"^1\d{10}$"


@dataclass(frozen=True)
class Who:
    account: int
    company: int | None
    token: bytes
    at: Mapping | None = None      # 这家企业在平台库里的登记


# ---------- 密码 ----------

def _scrypt(password: str, salt: bytes, n: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)


async def make_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${2 ** 14}${salt.hex()}${(await asyncio.to_thread(_scrypt, password, salt, 2 ** 14)).hex()}"


async def check_password(password: str, saved: str) -> bool:
    _, n, salt, want = saved.split("$")
    return hmac.compare_digest(await asyncio.to_thread(_scrypt, password, bytes.fromhex(salt), int(n)), bytes.fromhex(want))


_DUMMY = "scrypt$16384$" + "00" * 16 + "$" + "00" * 32


# ---------- 当前是谁 ----------

async def current(request: Request) -> Who:
    head = request.headers.get("authorization", "")
    reminder = head.startswith("Reminder ")
    if reminder:
        if request.method != "GET" or request.url.path != "/api/home/reminders" or not request.headers.get("x-erp-company"):
            raise Stop(401, "待办凭据仅可读取当前企业的待办数量")
        token = head[9:]
    elif head.startswith("Bearer "):
        token = head[7:]
    else:
        if request.headers.get("x-erp-platform") == "harmony":
            raise Stop(401, "请先登录")
        token = request.cookies.get(COOKIE, "")
        # 网页靠 Cookie 登录，改数据时必须带自定义请求头，别的网站伪造不出来
        if token and request.method not in ("GET", "HEAD") and request.headers.get("x-erp") != "1":
            raise Stop(403, "请求来源不对")
    if not token:
        raise Stop(401, "请先登录")
    digest = hashlib.sha256(token.encode()).digest()
    field = "reminder" if reminder else "token"
    r = await platform().fetchrow(f"SELECT s.account, s.company, s.client, c.db, c.seats, c.expires, c.frozen FROM session s LEFT JOIN company c ON c.id = s.company WHERE s.{field} = $1 AND s.expires_at > now()", digest)
    if r is None:
        raise Stop(401, "登录已过期，请重新登录")
    # 客户端只能核对原会话的企业，绝不据此选库。已在途的旧店请求不能在新店执行。
    expected = request.headers.get("x-erp-company")
    account_path = request.url.path in {"/api/me", "/api/choose", "/api/join", "/api/logout", "/api/password", "/api/devices"} or request.url.path.startswith(("/api/vendor/", "/api/devices/"))
    required = request.headers.get("x-erp-platform") == "harmony"
    if not account_path and (required or expected is not None) and expected != str(r["company"] or 0):
        raise Stop(409, "当前企业已经变化，请重新进入", code="scope")
    request.state.company = r["company"]        # 接口答完以后，按这家企业告诉页面该用哪一版
    if not reminder and (version := request.headers.get("x-erp-version")):
        # 记下这个登录在用哪个平台、哪一版页面、哪一级外壳，厂商后台数在用人数。变了才写
        client = " ".join(x.replace(" ", "")[:20] for x in ("harmony" if required else request.headers.get("x-erp-app") or "web", version, request.headers.get("x-erp-native") or "0"))
        if client != r["client"]:
            await platform().execute("UPDATE session SET client = $2 WHERE token = $1", digest, client)
    return Who(r["account"], r["company"], digest, r if r["company"] else None)


def route(router: APIRouter, method: str, path: str, perm: str | None = None, **opts):
    """登记一个接口。函数收到的 w 已经核对过企业和员工；返回前先提交事务，提交失败就不会告诉用户成功。"""
    def deco(fn):
        sig = inspect.signature(fn)

        async def handler(who, **kw):
            if who.company is None:
                raise Stop(409, "请先选择企业", code="choose")
            export = method == "GET" and (path.startswith("/export/") or path.endswith("/export"))
            async with work(who.company, who.account, who.at, snapshot=export) as w:
                if perm:
                    w.need(perm)
                out = await fn(w, **kw)
            if inspect.isawaitable(out):        # 读附件这类慢活，等数据库连接还回去再做
                out = await out
            return out if isinstance(out, Response) else Reply(out)

        params = [p for p in sig.parameters.values() if p.name != "w"]
        handler.__signature__ = sig.replace(parameters=[p.replace(kind=p.KEYWORD_ONLY) for p in params]
                                            + [inspect.Parameter("who", inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[Who, Depends(current)])], return_annotation=sig.empty)
        handler.__name__, handler.__doc__ = fn.__name__, fn.__doc__
        router.add_api_route(path, handler, methods=[method], response_class=opts.pop("response_class", Reply), **opts)
        return fn
    return deco


# ---------- 登录 ----------

async def open_session(account: int, company: int | None, request: Request, *, connection=None) -> Response:
    token = secrets.token_urlsafe(32)
    await (connection or platform()).execute("INSERT INTO session(token, account, company, agent, expires_at) VALUES ($1, $2, $3, $4, now() + $5)",
                             hashlib.sha256(token.encode()).digest(), account, company, request.headers.get("user-agent", "")[:200], dt.timedelta(days=config.SESSION_DAYS))
    request.state.company = company         # 登录的答复就告诉页面这家该用哪一版
    r = Reply({"ok": True, "token": token if request.headers.get("x-erp-app") else None})      # App 带着自己的平台名，自己保管凭证；网页只用 Cookie
    if request.headers.get("x-erp-platform") != "harmony":
        r.set_cookie(COOKIE, token, max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=config.HTTPS, path="/")
    return r


async def companies_of(account: int) -> tuple[list[dict], list[dict]]:
    """已经加入的企业，和邀请了他、还没填加入码的企业。"""
    rows = [dict(r) for r in await platform().fetch("SELECT c.id, c.name, c.state, c.owner = $1 AS mine, m.code IS NULL AS joined FROM membership m JOIN company c ON c.id = m.company WHERE m.account = $1 ORDER BY c.id", account)]
    return [r for r in rows if r["joined"]], [{"id": r["id"], "name": r["name"]} for r in rows if not r["joined"]]


async def guard(who: list[str], tip: str):
    """连续输错就先锁 10 分钟。同一个地方可能有很多人，按网络地址算时放宽一些。"""
    if await platform().fetchval("SELECT 1 FROM login_guard WHERE who = ANY($1) AND fails >= CASE WHEN who LIKE 'i:%' THEN 50 ELSE 5 END AND until > now()", who):
        raise Stop(429, tip + "错误次数太多，请 10 分钟后再试")


async def missed(who: list[str]):
    await platform().execute("""INSERT INTO login_guard SELECT x, 1, now() + interval '10 minutes' FROM unnest($1::text[]) x ON CONFLICT (who) DO UPDATE SET
        fails = CASE WHEN login_guard.until > now() THEN login_guard.fails + 1 ELSE 1 END, until = now() + interval '10 minutes'""", who)


class LoginIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=1, max_length=100)


@router.post("/login")
async def login(body: LoginIn, request: Request):
    plat = platform()
    who = [f"p:{body.phone}", f"i:{request.client.host if request.client else ''}"]
    await guard(who, "密码")
    a = await plat.fetchrow("SELECT id, password FROM account WHERE phone = $1", body.phone)
    if not await check_password(body.password, a["password"] if a else _DUMMY) or a is None:
        await missed(who)
        raise Stop(401, "手机号或密码不对")
    await plat.execute("DELETE FROM login_guard WHERE who = $1 OR until < now()", who[0])
    await plat.execute("DELETE FROM session WHERE account = $1 AND expires_at < now()", a["id"])
    mine, invites = await companies_of(a["id"])
    for c in mine:
        if c["state"] == "opening":
            await open_books(c["id"])
    return await open_session(a["id"], mine[0]["id"] if len(mine) == 1 and not invites else None, request)


class ReminderIn(BaseModel):
    enabled: bool


@router.post("/reminders")
async def set_reminders(body: ReminderIn, who: Annotated[Who, Depends(current)]):
    """另发只允许查待办数量的随机凭据。登录凭据不交给后台任务。"""
    if who.company is None:
        raise Stop(409, "请先选择企业", code="choose")
    token = secrets.token_urlsafe(32) if body.enabled else None
    digest = hashlib.sha256(token.encode()).digest() if token else None
    if not await platform().fetchval("UPDATE session SET reminder = $1 WHERE token = $2 AND company = $3 AND expires_at > now() RETURNING 1", digest, who.token, who.company):
        raise Stop(409, "当前企业已经变化，请重新进入", code="scope")
    return Reply({"token": token})


@router.delete("/reminders")
async def revoke_reminder(request: Request):
    """进程重启后已没有旧登录，允许待办凭据仅撤销自身。重复执行也安全。"""
    head = request.headers.get("authorization", "")
    if not head.startswith("Reminder ") or not head[9:]:
        raise Stop(401, "需要原待办凭据")
    await platform().execute("UPDATE session SET reminder = NULL WHERE reminder = $1", hashlib.sha256(head[9:].encode()).digest())
    return Reply({"ok": True})


class DeviceIn(BaseModel):
    name: str = Field(default="", max_length=40)


class DeviceLoginIn(BaseModel):
    id: int
    secret: str = Field(min_length=20, max_length=100)


@router.post("/devices")
async def add_device(body: DeviceIn, who: Annotated[Who, Depends(current)]):
    """打开设备快捷登录：给这台设备发一把钥匙。钥匙只在这里给一次，服务器只留摘要。一个人最多留 5 台，多了把最早的作废"""
    secret = secrets.token_urlsafe(32)
    async with platform().acquire() as c, c.transaction():
        await c.execute("SELECT id FROM account WHERE id = $1 FOR UPDATE", who.account)
        if not await c.fetchval("SELECT 1 FROM session WHERE token = $1 AND expires_at > now()", who.token):
            raise Stop(401, "请重新登录")
        ref = await c.fetchval("INSERT INTO device(account, name, secret) VALUES ($1, $2, $3) RETURNING id", who.account, body.name.strip(), hashlib.sha256(secret.encode()).digest())
        await c.execute("""UPDATE device SET revoked_at = now() WHERE account = $1 AND revoked_at IS NULL
            AND id NOT IN (SELECT id FROM device WHERE account = $1 AND revoked_at IS NULL ORDER BY id DESC LIMIT 5)""", who.account)
    return Reply({"id": ref, "secret": secret})


@router.delete("/devices/{ref}")
async def drop_device(ref: int, request: Request, who: Annotated[Who, Depends(current)]):
    """关掉这台设备的设备快捷登录。只能关自己的"""
    if await platform().fetchval("UPDATE device SET revoked_at = now() WHERE id = $1 AND account = $2 AND revoked_at IS NULL RETURNING id", ref, who.account) is None:
        raise Stop(404, "这台设备没有开通快捷登录" if request.headers.get("x-erp-platform") == "harmony" else "这台设备没有开面容 ID 登录")
    return Reply({"ok": True})


@router.post("/login/device")
async def login_device(body: DeviceLoginIn, request: Request):
    """设备快捷登录：App 完成系统认证后从安全存储取出设备钥匙，来换一个新的登录。钥匙不对也算输错，和密码一样连错会锁"""
    plat = platform()
    who = [f"d:{body.id}", f"i:{request.client.host if request.client else ''}"]
    await guard(who, "设备快捷登录")
    d = await plat.fetchrow("SELECT account, secret FROM device WHERE id = $1 AND revoked_at IS NULL", body.id)
    if d is None or not hmac.compare_digest(d["secret"], hashlib.sha256(body.secret.encode()).digest()):
        await missed(who)
        raise Stop(401, "设备快捷登录已经失效，请用密码登录")
    await plat.execute("DELETE FROM login_guard WHERE who = $1 OR until < now()", who[0])
    await plat.execute("DELETE FROM session WHERE account = $1 AND expires_at < now()", d["account"])
    mine, invites = await companies_of(d["account"])
    for c in mine:
        if c["state"] == "opening":
            await open_books(c["id"])
    # 与设备撤销、改密同步。最后一次核验和签发置于同一事务。
    async with plat.acquire() as conn, conn.transaction():
        await conn.execute("SELECT id FROM account WHERE id = $1 FOR UPDATE", d["account"])
        if not await conn.fetchval("UPDATE device SET used_at = now() WHERE id = $1 AND revoked_at IS NULL RETURNING id", body.id):
            raise Stop(401, "设备快捷登录已经失效，请用密码登录")
        return await open_session(d["account"], mine[0]["id"] if len(mine) == 1 and not invites else None, request, connection=conn)


@router.post("/logout")
async def logout(request: Request, who: Annotated[Who, Depends(current)]):
    await platform().execute("DELETE FROM session WHERE token = $1", who.token)
    r = Reply({"ok": True})
    if request.headers.get("x-erp-platform") != "harmony":
        r.delete_cookie(COOKIE, path="/")
    return r


@router.get("/me")
async def me(who: Annotated[Who, Depends(current)]):
    a = await platform().fetchrow("SELECT id, phone, name, vendor, temp FROM account WHERE id = $1", who.account)
    joined, invites = await companies_of(who.account)
    out = {"account": dict(a), "companies": joined, "invites": invites, "company": None}
    if who.company:
        try:
            async with work(who.company, who.account, who.at) as w:
                out["company"] = describe(w) | {"warehouses": w.warehouses}
        except Stop as e:
            if e.status not in (402, 403):
                raise
            out["blocked"] = e.message
    return Reply(out)


def describe(w: Work) -> dict:
    return {"id": w.company, "name": w.me["tenant_name"], "expires": w.me["expires"], "seats": w.me["seats"], "settings": w.settings, "today": w.today, "now": dt.datetime.now(ZONE),
            "member": {"name": w.me["name"], "role": w.me["role"], "role_name": ROLES[w.me["role"]][0], "perms": sorted(w.perms), "see_cost": w.cost, "own_only": w.own}}


class Choose(BaseModel):
    company: int


@router.post("/choose")
async def choose(body: Choose, request: Request, who: Annotated[Who, Depends(current)]):
    if not await platform().fetchval("SELECT 1 FROM membership WHERE account = $1 AND company = $2 AND code IS NULL", who.account, body.company):
        raise Stop(403, "你不在这家企业里")
    await platform().execute("UPDATE session SET company = $2, reminder = NULL WHERE token = $1", who.token, body.company)
    request.state.company = body.company    # 换了企业，答复里按新的这家告诉页面该用哪一版
    return Reply({"ok": True})


class JoinIn(BaseModel):
    company: int
    code: str = Field(max_length=20)
    password: str | None = Field(default=None, min_length=8, max_length=100)


@router.post("/join")
async def join(body: JoinIn, request: Request, who: Annotated[Who, Depends(current)]):
    """另一家企业添加了他：填对那家给他的加入码才算加入。别人拿他的手机号抢先注册过，也冒充不了他。"""
    plat, mark = platform(), [f"j:{who.account}"]
    await guard(mark, "加入码")
    code = await plat.fetchval("SELECT code FROM membership WHERE account = $1 AND company = $2 AND code IS NOT NULL", who.account, body.company)
    if code is None:
        raise Stop(404, "这家企业没有邀请你，或者你已经加入了")
    if not hmac.compare_digest(code, body.code.strip().upper().encode("ascii", "replace").decode()):
        await missed(mark)
        raise Stop(403, "加入码不对，请找那家企业的管理员再确认一次")
    a = await plat.fetchrow("SELECT temp, password FROM account WHERE id = $1", who.account)
    if a["temp"] and (not body.password or await check_password(body.password, a["password"])):
        raise Stop(422, "你现在的密码是别人设的，请换一个只有你自己知道的", code="password")
    hashed = await make_password(body.password) if a["temp"] else None
    async with plat.acquire() as c, c.transaction():
        if hashed:
            await set_password(c, who.account, hashed, temp=False, keep=who.token)
        await c.execute("UPDATE membership SET code = NULL WHERE account = $1 AND company = $2", who.account, body.company)
        await c.execute("UPDATE session SET company = $2, reminder = NULL WHERE token = $1", who.token, body.company)
        await c.execute("DELETE FROM login_guard WHERE who = $1", mark[0])
    request.state.company = body.company
    return Reply({"ok": True})


async def set_password(c, account: int, hashed: str, *, temp: bool, keep: bytes = b""):
    """改密码，其他地方全部退出。temp 表示是别人替他设的。"""
    await c.execute("UPDATE account SET password = $2, temp = $3 WHERE id = $1", account, hashed, temp)
    await c.execute("DELETE FROM session WHERE account = $1 AND token <> $2", account, keep)
    await c.execute("UPDATE session SET reminder = NULL WHERE token = $1", keep)
    await c.execute("UPDATE device SET revoked_at = now() WHERE account = $1 AND revoked_at IS NULL", account)      # 设备快捷登录也一起作废，要用再重新开


class PasswordIn(BaseModel):
    old: str = Field(max_length=100)
    new: str = Field(min_length=8, max_length=100)


@router.post("/password")
async def change_password(body: PasswordIn, who: Annotated[Who, Depends(current)]):
    plat = platform()
    if not await check_password(body.old, await plat.fetchval("SELECT password FROM account WHERE id = $1", who.account)):
        raise Stop(403, "原密码不对")
    hashed = await make_password(body.new)
    async with plat.acquire() as c, c.transaction():
        await set_password(c, who.account, hashed, temp=False, keep=who.token)
    return Reply({"ok": True})


# ---------- 开通企业 ----------

class SignupIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=8, max_length=100)
    name: str = Field(min_length=1, max_length=40)
    company: str = Field(min_length=1, max_length=80)


@router.get("/open")
async def open_info(request: Request):
    info = {"signup": config.OPEN_SIGNUP}
    if request.headers.get("x-erp-platform") == "harmony":
        info["harmony"] = 1
    return Reply(info)


@router.post("/signup")
async def signup(body: SignupIn, request: Request):
    if not config.OPEN_SIGNUP:
        raise Stop(403, "现在不开放自己注册，请联系客服开通")
    if await platform().fetchval("SELECT 1 FROM account WHERE phone = $1", body.phone):
        raise Stop(409, "这个手机号已经注册过，请直接登录")
    expires = await platform().fetchval("SELECT current_date") + dt.timedelta(days=config.TRIAL_DAYS)
    account, company = await create_company(body.phone, body.password, body.name, body.company, config.TRIAL_SEATS, expires, fresh=True)
    return await open_session(account, company, request)


async def create_company(phone: str, password: str, person: str, name: str, seats: int, expires: dt.date, note: str = "", fresh: bool = False) -> tuple[int, int]:
    """平台库先登记，再到业务库开账。第二步要是断了，老板下次登录时会自动补上。
    fresh 是自己注册：手机号必须是第一次用，不然别人能借注册登进已有的账号。厂商代开时，用过的手机号也换成新密码，免得被人抢先注册过。"""
    hashed = await make_password(password)
    biz = min(n for n in pools if n != "platform")
    async with platform().acquire() as c, c.transaction():
        account = await c.fetchval("INSERT INTO account(phone, name, password, temp) VALUES ($1, $2, $3, $4) ON CONFLICT (phone) DO NOTHING RETURNING id", phone, person, hashed, not fresh)
        if account is None and fresh:
            raise Stop(409, "这个手机号已经注册过，请直接登录")
        if account is None:
            old = await c.fetchrow("SELECT id, vendor FROM account WHERE phone = $1", phone)
            account = old["id"]
            if not old["vendor"]:
                await set_password(c, account, hashed, temp=True)
        company = await c.fetchval("INSERT INTO company(name, db, owner, seats, expires, note) VALUES ($1, $2, $3, $4, $5, $6) RETURNING id", name.strip(), biz, account, seats, expires, note)
        await c.execute("INSERT INTO membership VALUES ($1, $2)", account, company)
    await open_books(company)
    return account, company


async def open_books(company: int):
    c = await platform().fetchrow("SELECT c.*, a.name AS person, a.phone FROM company c JOIN account a ON a.id = c.owner WHERE c.id = $1", company)
    async with books(c["db"]).acquire() as conn, conn.transaction():
        await conn.execute("SELECT set_config('app.company', $1, true)", str(company))
        new = await conn.fetchval("INSERT INTO tenant(id, name) VALUES ($1, $2) ON CONFLICT (id) DO NOTHING RETURNING id", company, c["name"])
        if new:
            await conn.execute("INSERT INTO member(company, account, name, phone, role, see_cost) VALUES ($1, $2, $3, $4, 'owner', true)", company, c["owner"], c["person"], c["phone"])
            await conn.execute("INSERT INTO warehouse(company, name, is_default) VALUES ($1, '主仓库', true)", company)
            await conn.executemany("INSERT INTO fund(company, name, is_default) VALUES ($1, $2, $3)", [(company, "现金", True), (company, "微信", False), (company, "支付宝", False), (company, "银行卡", False)])
            await conn.execute("INSERT INTO party(company, kind, name, level, is_default, pinyin) VALUES ($1, 'customer', '散客', 'retail', true, 'SK')", company)
            await conn.executemany("INSERT INTO cash_item(company, kind, name) VALUES ($1, $2, $3)", [(company, k, n) for k, n in
                                   (("expense", "房租"), ("expense", "工资"), ("expense", "水电"), ("expense", "运费"), ("expense", "其他费用"), ("income", "其他收入"))])
    await platform().execute("UPDATE company SET state = 'active' WHERE id = $1", company)


# ---------- 员工 ----------

class MemberIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    name: str = Field(min_length=1, max_length=40)
    password: str | None = Field(default=None, min_length=8, max_length=100)
    role: str
    perms: list[str] | None = None
    see_cost: bool | None = None
    own_only: bool | None = None
    warehouses: list[int] | None = None


class MemberEdit(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    role: str
    perms: list[str] | None = None
    see_cost: bool | None = None
    own_only: bool | None = None
    warehouses: list[int] | None = None
    active: bool = True


def rights(w: Work, role: str, perms, see_cost, own_only, warehouses):
    """岗位给默认权限，老板可以逐项改。自己没有的权限不能给别人，自己只能看一部分的，给别人的也超不出这部分。"""
    if role not in ROLES or role == "owner":
        raise Stop(422, "岗位不对")
    if role == "admin" and w.me["role"] != "owner":
        raise Stop(403, "只有老板能设管理员")
    _, preset, cost, own = ROLES[role]
    got = sorted(set(preset if perms is None else perms) & set(PERMS))
    cost = cost if see_cost is None else see_cost
    if not w.full and (set(got) - w.perms or (cost and not w.cost)):
        raise Stop(403, "不能给别人你自己没有的权限")
    if w.warehouses is not None:
        warehouses = [i for i in (w.warehouses if warehouses is None else warehouses) if i in w.warehouses]
        if not warehouses:
            raise Stop(422, "请选择他能用的仓库")
    return got, cost, w.own or (own if own_only is None else own_only), warehouses


def covers(w: Work, m) -> bool:
    """他能做的我是不是都能做。不是的话，改他的账号就等于借他的手多看多做。"""
    return w.full or (set(m["perms"]) <= w.perms and (w.cost or not m["see_cost"]) and (w.warehouses is None or (m["warehouses"] is not None and set(m["warehouses"]) <= set(w.warehouses))))


@route(router, "GET", "/members")
async def members(w: Work):
    """开单时要选业务员，所以人人能看名单；权限明细只给管员工的人看。"""
    rows = await w.db.fetch("SELECT account, name, phone, role, perms, see_cost, own_only, warehouses, active FROM member ORDER BY active DESC, created_at")
    if not w.can("member.edit"):
        return {"rows": [{"account": r["account"], "name": r["name"], "active": r["active"]} for r in rows]}
    codes = {r["account"]: r["code"] for r in await platform().fetch("SELECT account, code FROM membership WHERE company = $1 AND code IS NOT NULL", w.company)}
    return {"rows": [dict(r) | {"role_name": ROLES[r["role"]][0], "code": codes.get(r["account"])} for r in rows], "seats": w.me["seats"], "used": sum(r["active"] for r in rows),
            "roles": [{"id": k, "name": v[0], "perms": v[1], "see_cost": v[2], "own_only": v[3]} for k, v in ROLES.items() if k != "owner"], "perms": PERMS}


async def seat(w: Work):
    """锁住企业这一行再数人头，几个人同时加也不会超过买的账号数。"""
    seats = w.me["seats"]
    await w.db.execute("SELECT 1 FROM tenant WHERE id = $1 FOR NO KEY UPDATE", w.company)
    if await w.db.fetchval("SELECT count(*) FROM member WHERE active") >= seats:
        raise Stop(402, f"账号数已用完（共 {seats} 个），请联系客服增加，或先停用离职员工", code="seats")


@route(router, "POST", "/members", "member.edit")
async def add_member(w: Work, body: MemberIn):
    """新手机号直接建账号。已经有账号的人要本人填加入码才进得来：不知道那个账号在谁手里，不能一加就让他看到这家的账。"""
    perms, cost, own, warehouses = rights(w, body.role, body.perms, body.see_cost, body.own_only, body.warehouses)
    await seat(w)
    plat = platform()
    known = await plat.fetchval("SELECT id FROM account WHERE phone = $1", body.phone)
    if known is None and not body.password:
        raise Stop(422, "新手机号要设一个初始密码")
    account = known or await plat.fetchval("SELECT nextval('id_seq')")
    if not await w.db.fetchval("INSERT INTO member(company, account, name, phone, role, perms, see_cost, own_only, warehouses) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) ON CONFLICT DO NOTHING RETURNING account",
                               w.company, account, body.name, body.phone, body.role, perms, cost, own, warehouses):
        raise Stop(409, "这个手机号已经是你们的员工")
    await w.log("添加员工", body.name, ROLES[body.role][0])
    code = "".join(secrets.choice("23456789ABCDEFGHJKMNPQRSTUVWXYZ") for _ in range(6)) if known else None
    hashed = None if known else await make_password(body.password)
    async with plat.acquire() as c, c.transaction():
        if hashed and not await c.fetchval("INSERT INTO account(id, phone, name, password, temp) VALUES ($1, $2, $3, $4, true) ON CONFLICT (phone) DO NOTHING RETURNING id", account, body.phone, body.name, hashed):
            raise Stop(409, "这个手机号刚刚被注册，请再点一次保存")
        code = await c.fetchval("INSERT INTO membership VALUES ($1, $2, $3) ON CONFLICT (account, company) DO UPDATE SET code = membership.code RETURNING code", account, w.company, code)
    return {"account": account, "code": code}


@route(router, "PUT", "/members/{account}", "member.edit")
async def edit_member(w: Work, account: int, body: MemberEdit):
    old = await w.db.fetchrow("SELECT role, active, name, perms, see_cost, own_only, warehouses FROM member WHERE account = $1 FOR NO KEY UPDATE", account)
    if old is None:
        raise Stop(404, "找不到这位员工")
    if old["role"] == "owner" or (old["role"] == "admin" and w.me["role"] != "owner"):
        raise Stop(403, "不能修改这个账号")
    if account == w.account:
        raise Stop(403, "不能改自己的权限，请让老板来改")
    if not covers(w, old):
        raise Stop(403, "他的权限比你多，请让老板来改")
    perms, cost, own, warehouses = rights(w, body.role, body.perms, body.see_cost, body.own_only, body.warehouses)
    if body.active and not old["active"]:
        await seat(w)
    await w.db.execute("UPDATE member SET name = $2, role = $3, perms = $4, see_cost = $5, own_only = $6, warehouses = $7, active = $8 WHERE account = $1",
                       account, body.name, body.role, perms, cost, own, warehouses, body.active)
    await w.log("停用员工" if old["active"] and not body.active else "修改员工", body.name, ROLES[body.role][0])
    return {"ok": True}


class ResetIn(BaseModel):
    password: str = Field(min_length=8, max_length=100)


@route(router, "POST", "/members/{account}/password", "member.edit")
async def reset_password(w: Work, account: int, body: ResetIn):
    m = await w.db.fetchrow("SELECT name, role, perms, see_cost, own_only, warehouses FROM member WHERE account = $1", account)
    if m is None or m["role"] == "owner" or (m["role"] == "admin" and w.me["role"] != "owner"):
        raise Stop(403, "不能重设这个账号的密码")
    if w.own or not covers(w, m):          # 重设以后就能登进他的账号
        raise Stop(403, "他能看到的比你多，请让老板来重设")
    plat = platform()
    # 同一个手机号可能还在别家上班，不能让这家改掉他在别家的密码
    if await plat.fetchval("SELECT count(*) FROM membership WHERE account = $1 AND (code IS NULL) = (company <> $2)", account, w.company) or await plat.fetchval("SELECT vendor FROM account WHERE id = $1", account):
        raise Stop(409, "这个手机号别的企业也在用，只能由本人修改密码")
    hashed = await make_password(body.password)
    async with plat.acquire() as c, c.transaction():
        await set_password(c, account, hashed, temp=True)
    await w.log("重设员工密码", m["name"])
    return {"ok": True}
