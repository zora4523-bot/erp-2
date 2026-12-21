"""把一家企业整个拷到另一个业务库（搬家），或从备份恢复出来的库里拷回来（找回）。

用 erp_owner 直连主库，不经过连接池。外键照常检查，拷漏了会直接失败，不会留下半套数据。
"""
import tempfile

import asyncpg

from . import config
from .db import BLOCK


async def _tables(conn) -> list[str]:
    """这家企业的数据在哪些表里，被引用的排前面。tenant 用 id 认企业，其他表用 company。"""
    names = {r["t"] for r in await conn.fetch("""SELECT c.relname::text AS t FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND a.attname = 'company' AND NOT a.attisdropped""")} | {"tenant"}
    needs = {t: set() for t in names}
    for r in await conn.fetch("SELECT c.relname::text AS t, p.relname::text AS parent FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_class p ON p.oid = k.confrelid WHERE k.contype = 'f'"):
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


async def count(conn, company: int) -> dict[str, int]:
    return {t: await conn.fetchval(f"SELECT count(*) FROM {_mine(t)}$1", company) for t in await _tables(conn)}


async def _same_version(src, dst):
    a, b = [{r["name"] for r in await c.fetch("SELECT name FROM schema_version")} for c in (src, dst)]
    if a != b:
        raise RuntimeError(f"两个库的表结构版本不同，先把旧的那个升级到一样：{sorted(a ^ b)}")


async def copy(src, dst, company: int) -> int:
    """整家替换，要么全部生效，要么都不动。dst 上正在做的请求先做完，新来的等拷完再继续。"""
    await _same_version(src, dst)
    total = 0
    async with src.transaction(isolation="repeatable_read", readonly=True), dst.transaction():
        await dst.execute("SELECT pg_advisory_xact_lock($1)", company)
        tables = await _tables(dst)
        if not await src.fetchval("SELECT 1 FROM tenant WHERE id = $1", company):
            raise RuntimeError(f"来源库里没有企业 {company}")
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
        await dst.execute("UPDATE tenant SET frozen = false WHERE id = $1", company)
    return total


async def move(company: int, to: str) -> int:
    """搬家。以平台库登记的那个库为准：它还没改之前，新库里那份没人用，断了重来一次就行。旧库那份留着，但不能再用。"""
    if to == "platform" or to not in config.DB_OWNER_URLS:
        raise RuntimeError(f"没有配置业务库 {to}")
    plat = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
    src = dst = None
    try:
        at = await plat.fetchrow("SELECT db, state FROM company WHERE id = $1", company)
        if at is None or at["state"] != "active":
            raise RuntimeError(f"企业 {company} 不存在，或者还没开通完")
        if at["db"] == to:
            raise RuntimeError(f"企业 {company} 已经在 {to}")
        src, dst = await asyncpg.connect(config.DB_OWNER_URLS[at["db"]]), await asyncpg.connect(config.DB_OWNER_URLS[to])
        a, b = [await c.fetchval("SELECT last_value FROM id_seq") // BLOCK for c in (src, dst)]
        if a == b:
            raise RuntimeError(f"{at['db']} 和 {to} 的编号在同一段，搬过去会撞号。新库要从更大的编号开始")
        await _fence(src, company, True)
        try:
            total = await copy(src, dst, company)
        except BaseException:
            await _fence(src, company, False)       # 没搬成，继续用旧库
            raise
        await plat.execute("UPDATE company SET db = $2 WHERE id = $1", company, to)
        return total
    finally:
        for c in (plat, src, dst):
            if c:
                await c.close()


async def _fence(conn, company: int, on: bool):
    """等这家手上的请求都做完，再停用这个库里的这一份。"""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", company)
        await conn.execute("UPDATE tenant SET frozen = $2 WHERE id = $1", company, on)


async def restore(company: int, source: str, agree) -> int | None:
    """从 source 指的库里把这家拷回来。agree 收到（表名, 现在几行, 要拷几行），点头才动手。"""
    plat = await asyncpg.connect(config.DB_OWNER_URLS["platform"])
    try:
        name = await plat.fetchval("SELECT db FROM company WHERE id = $1", company)
    finally:
        await plat.close()
    if name is None:
        raise RuntimeError(f"没有企业 {company}")
    src, dst = await asyncpg.connect(source), await asyncpg.connect(config.DB_OWNER_URLS[name])
    try:
        await _same_version(src, dst)
        old, new = await count(dst, company), await count(src, company)
        if not agree([(t, old[t], new[t]) for t in old]):
            return None
        return await copy(src, dst, company)
    finally:
        await src.close()
        await dst.close()
