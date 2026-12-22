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

        self.scopes = {} if self.full else me.get("scopes", {})
        self.stock_warehouses = self.warehouses

    async def apply_limits(self):
        if not self.scopes and self.warehouses is None:
            return
        limits = dict(self.scopes, active=[1])
        if "employees" in limits:
            limits["employees"] = sorted(set(limits["employees"]) | {self.account})
            # 日志文本没有门店等维度可过滤。只有单独的职员授权能扩展到下属。
            if not self.own and self.warehouses is None and self.scopes.keys() == {"employees"}:
                limits["log_staff"] = limits["employees"]
        await self.db.execute(
            """SELECT set_config('app.limits.'||k, v, true)
             FROM unnest($1::text[], $2::text[]) a(k,v)""",
            list(limits),
            ["{" + ",".join(map(str, ids)) + "}" for ids in limits.values()],
        )
        if "stores" in limits:
            self.warehouses = [
                r[0] for r in await self.db.fetch("SELECT id FROM warehouse WHERE $1::bigint[] IS NULL OR id=ANY($1)", self.warehouses)
            ]
        if self.warehouses is not None:
            await self.db.execute("SELECT set_config('app.limits.warehouses',$1,true)",
                                  "{" + ",".join(map(str, self.warehouses)) + "}")
        self.stock_warehouses = self.warehouses
        if "stock" in limits:
            self.stock_warehouses = [i for i in limits["stock"] if self.warehouses is None or i in self.warehouses]

    def allowed(self, dimension: str, *refs):
        if dimension in self.scopes and any(i is not None and i not in self.scopes[dimension] for i in refs):
            raise Stop(403, "超出你被授权的数据范围")

    def can(self, perm: str) -> bool:
        return perm in self.perms

    def need(self, *perms: str):
        for p in perms:
            if p not in self.perms:
                raise Stop(403, f"你没有“{PERMS.get(p, p)}”的权限，请找管理员开通")

    def need_cost(self):
        if not self.cost:
            raise Stop(403, "你没有查看成本和利润的权限")

    @property
    def qty_digits(self) -> int:
        return self.settings.get("qty_decimals", 6)

    @property
    def price_digits(self) -> int:
        return self.settings.get("price_decimals", 4)

    @property
    def whole(self) -> bool:
        """无本人、仓库或其他维度限制。具体操作仍需校验权限与成本。"""
        return not self.own and self.warehouses is None and not self.scopes

    @property
    def partial_ledger(self) -> bool:
        """这些授权会使同一往来单位的部分单据或收付款不可见。"""
        return self.warehouses is not None or bool(self.scopes.keys() & {"employees", "stores", "funds"})

    def debts(self, kind: str) -> bool:
        """能不能看往来单位欠多少。从供应商的账能推出进价，所以还要有看成本的权限。"""
        if kind == "customer":
            return self.can("cash.view") or self.can("sale.view")
        return self.cost and (self.can("cash.view") or self.can("buy.view"))

    def can_query_stock(self, warehouse: int | None = None) -> bool:
        """开单仓库和查库存的授权相互独立。省略仓库时只能合计授权范围内的存量。"""
        allowed = self.stock_warehouses
        return self.can("stock.view") and (allowed is None or (bool(allowed) and (warehouse is None or warehouse in allowed)))

    def check_count(self, kind: str, warehouse: int | None):
        if kind == "count" and not self.can_query_stock(warehouse):
            raise Stop(403, "盘点需要该仓库的库存查看权限")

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
        await self.db.execute(
            "INSERT INTO log(company, account, name, action, target, detail, secret) VALUES ($1, $2, $3, $4, $5, $6, $7)",
            self.company,
            self.account,
            self.me["name"],
            action,
            target,
            detail[:500],
            secret,
        )


@asynccontextmanager
async def work(company: int, account: int, at=None, *, snapshot=False):
    """at 是平台库里这家企业的登记，核对登录时已经一起查出来了，没有就现查。"""
    at = at or await home(company)
    # 一次查询的合计与明细、一次导出的所有页都取自同一时刻。写操作继续使用默认隔离级别。
    level = "repeatable_read" if snapshot else None
    async with books(at["db"]).acquire() as db, db.transaction(isolation=level):
        me = await db.fetchrow("SELECT * FROM enter($1, $2)", company, account)
        if me is None or not me["active"]:
            raise Stop(403, "你的账号在这家企业已停用", code="disabled")
        if me["moved"]:         # 刚好在搬家：再点一次就会去新库
            raise Stop(503, "这家企业的数据正在搬迁，请稍后重试", code="retry")
        if at["frozen"]:
            raise Stop(403, "这家企业已暂停使用，请联系客服", code="frozen")
        if at["expires"] < me["today"]:
            raise Stop(402, f"使用期到 {at['expires']} 已结束，请续费", code="expired")
        w = Work(db, company, account, dict(me) | {"seats": at["seats"], "expires": at["expires"]})
        await w.apply_limits()
        yield w


async def home(company: int):
    """企业在哪个业务库、买了几个账号、用到哪天。只有平台库里这一份，每次现查，搬家、续费和暂停马上生效。"""
    at = await platform().fetchrow("SELECT db, seats, expires, frozen FROM company WHERE id = $1", company)
    if at is None:
        raise Stop(404, "找不到这家企业")
    return at


def books(name: str) -> asyncpg.Pool:
    if name == "platform" or name not in pools:
        raise Stop(503, "这家企业的数据库还没接上，请联系客服")
    return pools[name]


class Args:
    """拼查询条件时自动编号，值永远走参数，不拼进语句里。"""

    def __init__(self, *first):
        self.values = list(first)

    def __call__(self, value) -> str:
        self.values.append(value)
        return f"${len(self.values)}"


BLOCK = 10 ** 12        # 每个业务库各用一段编号，搬家才不撞号


async def upgrade_keys(conn, sql: str):
    """单账套库先装扩展、后切换账套主键时，在同一事务内重建扩展的全部外键。"""
    links = await conn.fetch("""SELECT c.conrelid::regclass::text AS child, a.attname AS field,
            c.confrelid::regclass::text AS parent,
            format('ALTER TABLE %s DROP CONSTRAINT %I', c.conrelid::regclass, c.conname) AS drop_sql
        FROM pg_constraint c JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[2]
        WHERE c.contype='f' AND c.connamespace='public'::regnamespace AND cardinality(c.conkey)=2
          AND c.conname='business_link_' || a.attname ORDER BY c.conrelid, c.conname""")
    for link in links:
        await conn.execute(link["drop_sql"])
    exchange = await conn.fetchval("SELECT to_regprocedure('link_exchange_lines()') IS NOT NULL")
    if exchange:
        await conn.execute("ALTER TABLE exchange_line DROP CONSTRAINT exchange_doc_line")
    await conn.execute(sql)
    if exchange:
        await conn.execute("SELECT link_exchange_lines()")
    for link in links:
        await conn.execute("SELECT link_business_row($1::text::regclass,$2::name,$3::text::regclass)",
                           link["child"], link["field"], link["parent"])


async def migrate(conn, name: str) -> list[str]:
    """按编号依次执行还没跑过的升级脚本，一个脚本一个事务。biz1、biz2 这些库第一次建表时，编号从各自那一段开始。"""
    folder = "platform" if name == "platform" else "biz"
    await conn.execute("CREATE TABLE IF NOT EXISTS schema_version(name text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())")
    done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_version")}
    ran = []
    for path in sorted((Path(__file__).parent / "migrations" / folder).glob("*.sql")):
        if path.name not in done:
            async with conn.transaction():
                if folder == "biz" and path.name == "0008_books.sql" and "0029_book_links.sql" in done:
                    await upgrade_keys(conn, path.read_text())
                else:
                    await conn.execute(path.read_text())
                if folder == "biz" and path.name.startswith("0001") and (n := int(name.removeprefix("biz"))):
                    await conn.execute(f"ALTER SEQUENCE id_seq RESTART WITH {n * BLOCK + 1001}")
                await conn.execute("INSERT INTO schema_version(name) VALUES ($1)", path.name)
            ran.append(path.name)
    return ran
