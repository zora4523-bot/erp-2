"""数据库连接、每个请求的事务，以及建表升级。"""
import datetime as dt
import json
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import asyncpg
from fastapi.responses import JSONResponse

from . import config
from .rules import ALL_PERMS, PERMS, Stop

ZONE = ZoneInfo(config.TIMEZONE)
pools: dict[str, asyncpg.Pool] = {}


async def _prepare(conn):
    for t in ("json", "jsonb"):
        await conn.set_type_codec(t, schema="pg_catalog", encoder=lambda x: json.dumps(x, ensure_ascii=False), decoder=json.loads)


async def connect():
    for name, url in config.DB_URLS.items():
        # 换主库或数据库很忙时快点失败，让前端带着同一个编号重试
        pools[name] = await asyncpg.create_pool(url, min_size=1, max_size=config.POOL_MAX, timeout=3, command_timeout=10, init=_prepare, server_settings={"timezone": config.TIMEZONE})


async def disconnect():
    for pool in pools.values():
        await pool.close()
    pools.clear()


def platform() -> asyncpg.Pool:
    return pools["platform"]


def plain(x):
    """金额和数量按字符串传给前端，避免小数误差。"""
    if isinstance(x, Decimal):
        s = format(x, "f")
        return (s.rstrip("0").rstrip(".") or "0") if "." in s else s
    if isinstance(x, dt.datetime):          # 换成当地时间再发出去，浏览器照着显示，和单据日期才对得上
        return x.astimezone(ZONE).isoformat(timespec="seconds")
    if isinstance(x, dt.date):
        return x.isoformat()
    if isinstance(x, asyncpg.Record):
        return dict(x)
    raise TypeError(type(x).__name__)


class Reply(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=False, separators=(",", ":"), default=plain).encode()


class Work:
    """一次请求：谁、在哪家企业、能做什么。里面的数据库操作要么全成，要么全不算。"""

    def __init__(self, db, company: int, account: int, me):
        self.db, self.company, self.account, self.me = db, company, account, me
        self.settings = {"auto_approve": True, "allow_negative": False, "price_memory": True} | (me["settings"] or {})
        self.today: dt.date = me["today"]
        self.full = me["role"] in ("owner", "admin")
        self.perms = ALL_PERMS if self.full else set(me["perms"])
        self.cost = self.full or me["see_cost"]
        self.own = not self.full and me["own_only"]
        self.warehouses: list[int] | None = None if self.full else me["warehouses"]

    def can(self, perm: str) -> bool:
        return perm in self.perms

    def need(self, *perms: str):
        for p in perms:
            if p not in self.perms:
                raise Stop(403, f"你没有“{PERMS.get(p, p)}”的权限，请找管理员开通")

    def need_cost(self):
        if not self.cost:
            raise Stop(403, "你没有查看成本和利润的权限")

    def debts(self, kind: str) -> bool:
        """能不能看往来单位欠多少。从供应商的账能推出进价，所以还要有看成本的权限。"""
        if kind == "customer":
            return self.can("cash.view") or self.can("sale.view")
        return self.cost and (self.can("cash.view") or self.can("buy.view"))

    def in_warehouse(self, *ids):
        for i in ids:
            if i is not None and self.warehouses is not None and i not in self.warehouses:
                raise Stop(403, "这个仓库不在你的范围内")

    def sees_warehouse(self, *ids):
        """调拨单牵涉两个仓库，管着其中一个就能看。"""
        ids = {i for i in ids if i is not None}
        if ids and self.warehouses is not None and not ids & set(self.warehouses):
            raise Stop(403, "这个仓库不在你的范围内")

    async def log(self, action: str, target: str = "", detail: str = "", secret: bool = False):
        await self.db.execute("INSERT INTO log(company, account, name, action, target, detail, secret) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                              self.company, self.account, self.me["name"], action, target, detail[:500], secret)


@asynccontextmanager
async def work(company: int, account: int):
    db_name = await home(company)
    async with pools[db_name].acquire() as db, db.transaction():
        me = await db.fetchrow("SELECT * FROM enter($1, $2)", company, account)
        if me is None or not me["active"]:
            raise Stop(403, "你的账号在这家企业已停用", code="disabled")
        if me["frozen"]:
            raise Stop(403, "这家企业已暂停使用，请联系客服", code="frozen")
        if me["expires"] < me["today"]:
            raise Stop(402, f"使用期到 {me['expires']} 已结束，请续费", code="expired")
        yield Work(db, company, account, me)


_route: dict[int, str] = {}


async def home(company: int) -> str:
    """企业的数据在哪个业务库。只有一个业务库时不用查。"""
    biz = [n for n in pools if n != "platform"]
    if len(biz) == 1:
        return biz[0]
    if company not in _route:
        _route[company] = await platform().fetchval("SELECT db FROM company WHERE id = $1", company)
    return _route[company]


class Args:
    """拼查询条件时自动编号，值永远走参数，不拼进语句里。"""

    def __init__(self, *first):
        self.values = list(first)

    def __call__(self, value) -> str:
        self.values.append(value)
        return f"${len(self.values)}"


async def migrate(conn, folder: str) -> list[str]:
    """按编号依次执行还没跑过的升级脚本，一个脚本一个事务。"""
    await conn.execute("CREATE TABLE IF NOT EXISTS schema_version(name text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())")
    done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_version")}
    ran = []
    for path in sorted((Path(__file__).parent / "migrations" / folder).glob("*.sql")):
        if path.name not in done:
            async with conn.transaction():
                await conn.execute(path.read_text())
                await conn.execute("INSERT INTO schema_version(name) VALUES ($1)", path.name)
            ran.append(path.name)
    return ran
