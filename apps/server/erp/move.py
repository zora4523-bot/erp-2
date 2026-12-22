"""把一家企业整个拷到另一个业务库（搬家），或从备份恢复出来的库里拷回来（找回）。

用 erp_owner 直连主库，不经过连接池。外键照常检查，拷漏了会直接失败，不会留下半套数据。
"""
import asyncio
import tempfile
from contextlib import asynccontextmanager

import asyncpg

from . import config
from .db import BLOCK


async def _tables(conn) -> list[str]:
    """这家企业的数据在哪些表里，被引用的排前面。tenant 用 id 认企业，其他表用 company。"""
    names = set()
    for row in await conn.fetch("""SELECT c.relname::text AS t, bool_or(a.attname = CASE
            WHEN c.relname = 'tenant' THEN 'id' ELSE 'company' END) AS scoped
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND NOT c.relispartition
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
          AND NOT a.attisdropped AND c.relname <> 'schema_version' GROUP BY c.relname"""):
        if not row["scoped"]:
            raise RuntimeError(f"未定义企业范围的表：{row['t']}")
        names.add(row["t"])
    needs = {t: set() for t in names}
    for r in await conn.fetch("""SELECT c.relname::text AS t, p.relname::text AS parent
        FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_class p ON p.oid = k.confrelid
        WHERE k.contype = 'f' AND c.relnamespace = 'public'::regnamespace AND p.relnamespace = c.relnamespace"""):
        if r["t"] in names and r["parent"] in names and r["t"] != r["parent"]:
            needs[r["t"]].add(r["parent"])
    out = []
    while needs:
        ready = sorted(t for t, p in needs.items() if p <= set(out))
        if not ready:
            raise RuntimeError(f"这些表互相引用，排不出先后：{sorted(needs)}")
        out += ready
        for t in ready:
            del needs[t]
    return out


def _mine(table: str) -> str:
    return f'"{table}" WHERE {"id" if table == "tenant" else "company"} = '


async def count(conn, company: int, tables) -> dict[str, int]:
    return {t: await conn.fetchval(f"SELECT count(*) FROM {_mine(t)}$1", company) for t in tables}


async def _same_version(src, dst):
    a, b = [{r["name"] for r in await c.fetch("SELECT name FROM schema_version")} for c in (src, dst)]
    if a != b:
        raise RuntimeError(f"两个库的表结构版本不同，先把旧的那个升级到一样：{sorted(a ^ b)}")


async def copy(src, dst, company: int, *, agree=None, owner=None) -> int | None:
    """搬库和单户恢复共用复制逻辑。恢复时，预览与替换使用同一份来源快照和同一把目标锁。"""
    total = 0
    async with src.transaction(isolation="repeatable_read", readonly=True), dst.transaction():
        await dst.execute("SELECT pg_advisory_xact_lock($1)", company)
        if not await src.fetchval("SELECT pg_try_advisory_xact_lock_shared($1)", company):
            raise RuntimeError("来源和目标是同一个库，或来源正在维护")
        await _same_version(src, dst)
        tables = await _tables(dst)
        if tables != await _tables(src):
            raise RuntimeError("两边的业务表或外键依赖不同")
        frozen = await src.fetchval("SELECT frozen FROM tenant WHERE id = $1", company)
        if frozen is None:
            raise RuntimeError(f"来源库里没有企业 {company}")
        # 读取来源企业的发号上界。目标段较小时沿用更高的逻辑段，
        # 同库恢复还要保留现库已经用过的段，历史编号不回收。
        last = await src.fetchval("SELECT last_value+id_shift FROM id_seq, tenant WHERE id=$1", company)
        base = await dst.fetchval("SELECT last_value FROM id_seq") // BLOCK
        old = await dst.fetchval("SELECT id_shift FROM tenant WHERE id=$1", company) or 0
        shift = max(old, (last // BLOCK + 1 - base) * BLOCK)
        if (base + 1) * BLOCK + shift > 2**53:
            raise RuntimeError("目标编号超出客户端可精确表示的范围")
        if agree is not None:
            if frozen:
                raise RuntimeError("来源是已停用的迁移副本，请核对恢复时间和集群")
            owners = await src.fetch("SELECT account FROM member WHERE company = $1 AND role = 'owner' AND active", company)
            if len(owners) != 1 or owners[0]["account"] != owner:
                raise RuntimeError("来源企业的老板与平台不符")
            old, new = await count(dst, company, tables), await count(src, company, tables)
            if not await asyncio.to_thread(agree, [(t, old[t], new[t]) for t in tables]):
                return None
            # 保留现行授权及已经发出去的单号。临时表只存在于本次恢复事务。
            await dst.execute("CREATE TEMP TABLE live_member ON COMMIT DROP AS SELECT * FROM member WHERE company = $1", company)
            await dst.execute("CREATE TEMP TABLE issued ON COMMIT DROP AS SELECT * FROM counter WHERE company = $1", company)
            await dst.execute("CREATE TEMP TABLE live_box ON COMMIT DROP AS SELECT * FROM printer_box WHERE company = $1", company)
        for t in reversed(tables):
            await dst.execute(f"DELETE FROM {_mine(t)}{int(company)}")
        for t in tables:
            cols = [r["n"] for r in await dst.fetch("SELECT attname::text AS n FROM pg_attribute WHERE attrelid = $1::text::regclass AND attnum > 0 AND NOT attisdropped AND attgenerated = '' ORDER BY attnum", t)]
            with tempfile.TemporaryFile() as f:
                await src.copy_from_query(f"SELECT {', '.join(f'\"{c}\"' for c in cols)} FROM {_mine(t)}{int(company)}", output=f)
                f.seek(0)
                await dst.copy_to_table(t, source=f, columns=cols)
            a, b = [await c.fetchval(f"SELECT count(*) FROM {_mine(t)}$1", company) for c in (src, dst)]
            if a != b:
                raise RuntimeError(f"{t} 应有 {a} 行，只拷到 {b} 行")
            total += b
        await dst.execute("UPDATE tenant SET frozen=false, id_shift=$2 WHERE id=$1", company, shift)
        if agree is not None:
            await _keep_current(dst, company, owner)
    return total


async def _keep_current(dst, company, owner):
    # 一次运维恢复也是一次账套切换。废弃旧预览和在途的打印任务，防止恢复后重复出纸。
    await dst.execute("UPDATE tenant SET pending=NULL, generation=id_shift+nextval('id_seq') WHERE id=$1", company)
    await dst.execute(
        """UPDATE print_job SET payload=NULL,
        state=CASE WHEN state='queued' THEN 'expired' ELSE 'unknown' END
        WHERE company=$1 AND state IN ('queued','claimed')""",
        company,
    )
    # 设备是否仍然授权以现库为准。备份独有的设备只保留历史引用，重新上线需重新绑定。
    await dst.execute("UPDATE printer_box SET active=false,seen=NULL WHERE company=$1", company)
    await dst.execute("""INSERT INTO printer_box(company,id,name,proof,active)
        SELECT company,id,name,proof,active FROM live_box
        ON CONFLICT (company,proof) DO UPDATE SET name=excluded.name,active=excluded.active""")
    # 备份有而现库没有的普通员工，保留历史归属，待老板复核后再启用。
    await dst.execute(
        """UPDATE member SET active = false WHERE company = $1 AND account <> $2
        AND NOT EXISTS (SELECT 1 FROM live_member l WHERE l.account = member.account)""",
        company,
        owner,
    )
    await dst.execute("""INSERT INTO member SELECT * FROM live_member
        ON CONFLICT (company, account) DO UPDATE SET role = excluded.role, perms = excluded.perms,
        see_cost = excluded.see_cost, own_only = excluded.own_only, warehouses = excluded.warehouses, store = excluded.store, scopes = excluded.scopes,
        active = excluded.active, phone = excluded.phone""")
    # 保留范围键及原授权，避免缺失门店资料时意外扩大可见范围。
    await dst.execute("""UPDATE member m SET store=NULL WHERE company=$1 AND store IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM store s WHERE s.company=m.company AND s.id=m.store)""", company)
    await dst.execute("""INSERT INTO counter SELECT * FROM issued
        ON CONFLICT (company, name, day) DO UPDATE SET n = greatest(counter.n, excluded.n)""")


@asynccontextmanager
async def _connect(url):
    conn = await asyncpg.connect(url)
    try:
        yield conn
    finally:
        await conn.close()


@asynccontextmanager
async def _route(company):
    """同一企业的 move 和 restore 串行，持锁期间不能改变平台路由。"""
    async with _connect(config.DB_OWNER_URLS["platform"]) as plat, plat.transaction():
        at = await plat.fetchrow("SELECT db, state, owner FROM company WHERE id = $1 FOR NO KEY UPDATE NOWAIT", company)
        if at is None or at["state"] != "active":
            raise RuntimeError(f"企业 {company} 不存在，或者还没开通完")
        name = at["db"]
        if name == "platform" or name not in config.DB_OWNER_URLS:
            raise RuntimeError(f"没有配置业务库 {name}")
        async with _connect(config.DB_OWNER_URLS[name]) as current:
            yield plat, at, current


async def move(company: int, to: str) -> int:
    """搬家。以平台库登记的那个库为准：它还没改之前，新库里那份没人用，断了重来一次就行。旧库那份留着，但不能再用。"""
    if to == "platform" or to not in config.DB_OWNER_URLS:
        raise RuntimeError(f"没有配置业务库 {to}")
    async with _route(company) as (plat, at, src), _connect(config.DB_OWNER_URLS[to]) as dst:
        if at["db"] == to:
            raise RuntimeError(f"企业 {company} 已经在 {to}")
        a, b = [await c.fetchval("SELECT last_value FROM id_seq") // BLOCK for c in (src, dst)]
        if a == b:
            raise RuntimeError(f"{at['db']} 和 {to} 使用同一原始号段，请核对业务库配置")
        await _fence(src, company, True)
        try:
            total = await copy(src, dst, company)
            await plat.execute("UPDATE company SET db = $2 WHERE id = $1", company, to)
        except BaseException:
            await _fence(src, company, False)       # 没搬成，继续用旧库
            raise
        # 离开 _route 时平台事务才提交。结果不明时不可擅自解冻，否则可能同时存在两个可写副本。
        return total


async def _fence(conn, company: int, on: bool):
    """等这家手上的请求都做完，再停用这个库里的这一份。"""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", company)
        await conn.execute("UPDATE tenant SET frozen = $2 WHERE id = $1", company, on)


async def restore(company: int, source: str, agree) -> int | None:
    """从 source 指的库里把这家拷回来。agree 收到（表名, 现在几行, 要拷几行），点头才动手。"""
    if not callable(agree):
        raise ValueError("单企业恢复必须确认")
    async with _route(company) as (plat, at, dst), _connect(source) as src:
        total = await copy(src, dst, company, agree=agree, owner=at["owner"])
        if total is not None:       # 新的账套代次已经挡住所有旧页面。Windows 客户端另外退出登录，回来先核对恢复前没有结果的单
            await plat.execute("DELETE FROM session WHERE company = $1 AND channel = 'windows'", company)
        return total
