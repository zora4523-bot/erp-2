"""注销企业和个人账号。客户提出以后由运维在命令行执行，网页上没有入口：清掉就找不回来，要有人核对。

注销企业分三步，每一步都能重做，断在中间用同样的命令再跑一次：
1. 平台库改成“已注销”，退出全部登录，抹掉只属于这家的登录账号。提交以后谁也进不来，也不能再恢复使用；
2. 每个业务库各一个事务，等手上的请求做完，再按外键从下往上删。搬家留在旧库的那份也一起删；
3. 删图片和附件。
企业名称、台账和审计留在平台库。备份里的数据到保留期自然过期，见部署文档。
"""
import asyncio

import asyncpg

from . import config, storage
from .auth import _DUMMY, clear_guard
from .move import _connect, clear, count, tables_of
from .ops_config import GONE
from .ops_governance import log_audit


async def _forget(plat, accounts: list[int], reason: str):
    """手机号、姓名和密码都抹掉，编号留给台账和审计引用。原来的手机号以后可以重新注册。"""
    for a in await plat.fetch("SELECT id, phone FROM account WHERE id = ANY($1) ORDER BY id FOR UPDATE", accounts):
        await clear_guard(plat, a["id"], a["phone"])
    await plat.execute("DELETE FROM session WHERE account = ANY($1)", accounts)
    await plat.execute("DELETE FROM device WHERE account = ANY($1)", accounts)
    await plat.execute("""UPDATE account SET phone = $2 || '-' || id, name = $2, password = $3, temp = false,
        disabled = true, disabled_reason = $4, disabled_at = now() WHERE id = ANY($1)""", accounts, GONE, _DUMMY, reason)


async def _staff(plat, company: int) -> tuple[list[int], int]:
    """要跟着注销的登录账号，和留着的有几个。还在别家上班的、我们自己的人、名下还有别的企业的都留着。"""
    people = await plat.fetch("""SELECT a.id, a.vendor OR EXISTS (SELECT 1 FROM staff s WHERE s.account = a.id)
            OR EXISTS (SELECT 1 FROM membership o WHERE o.account = a.id AND o.company <> $1)
            OR EXISTS (SELECT 1 FROM company c WHERE c.owner = a.id AND c.id <> $1 AND c.state <> 'closed') AS keep
        FROM membership m JOIN account a ON a.id = m.account WHERE m.company = $1 ORDER BY a.id""", company)
    only = [p["id"] for p in people if not p["keep"]]
    return only, len(people) - len(only)


async def _look(company: int, books: dict) -> tuple[dict, object]:
    """各业务库里还有多少行，网页上最近一次导出全部数据是什么时候。"""
    found, exported = {}, None
    for name, url in books.items():
        async with _connect(url) as conn:
            n = {t: k for t, k in (await count(conn, company, await tables_of(conn))).items() if k}
            if n:
                found[name] = n
            at = await conn.fetchval("SELECT max(at) FROM log WHERE company = $1 AND action = '导出全部数据'", company)
            exported = max(filter(None, (exported, at)), default=None)
    return found, exported


async def purge(plat, company: int, reason: str, agree) -> dict | None:
    """agree 收到要清掉什么，点头才动手，没点头返回 None。返回清掉了多少，已经清干净的返回空字典。"""
    books = {name: url for name, url in config.DB_OWNER_URLS.items() if name != "platform"}
    async with plat.transaction():
        try:
            at = await plat.fetchrow("""SELECT c.name, c.db, c.state, c.frozen, c.expires, a.name AS owner FROM company c JOIN account a ON a.id = c.owner
                WHERE c.id = $1 FOR NO KEY UPDATE OF c NOWAIT""", company)
        except asyncpg.LockNotAvailableError:
            raise RuntimeError("另一个人正在处理这家企业，请稍后再试") from None
        if at is None:
            raise RuntimeError(f"没有编号是 {company} 的企业")
        if not at["frozen"]:
            raise RuntimeError("先在运营后台暂停这家企业，和客户核对过再注销")
        if at["db"] not in books:
            raise RuntimeError(f"没有配置业务库 {at['db']}，清不干净")
        found, exported = await _look(company, books)
        files = await storage.tally(company)
        last = await plat.fetchval("SELECT max(at) FROM vendor_audit WHERE target_company = $1 AND action = 'company.export'", company)
        done = await plat.fetchval("SELECT 1 FROM vendor_audit WHERE target_company = $1 AND action = 'company.purge'", company)
        if at["state"] == "closed" and done and not found and not files:
            return {}
        only, kept = await _staff(plat, company)
        if not await asyncio.to_thread(agree, dict(at) | {"books": found, "files": files, "accounts": len(only), "kept": kept,
                                                          "exported": max(filter(None, (exported, last)), default=None)}):
            return None
        only, _ = await _staff(plat, company)       # 核对的工夫里可能有人被别家加进去了，重新认一遍
        await plat.execute("DELETE FROM qr_login WHERE company = $1", company)
        await plat.execute("DELETE FROM session WHERE company = $1", company)
        await plat.execute("DELETE FROM membership WHERE company = $1", company)
        await _forget(plat, only, "企业注销")
        if at["state"] != "closed":
            await plat.execute("UPDATE company SET state = 'closed', note = '', version = version + 1 WHERE id = $1", company)
            await log_audit(plat, None, "company.close", target_company=company, before_data={"state": at["state"]},
                            after_data={"state": "closed", "accounts": len(only)}, reason=reason)
    gone = 0
    for url in books.values():
        async with _connect(url) as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", company)
            gone += await clear(conn, company, await tables_of(conn))
    files = await storage.wipe(company)
    result = {"rows": gone, "files": files}
    await log_audit(plat, None, "company.purge", target_company=company, after_data=result, reason=reason)
    return result | {"accounts": len(only)}


async def forget(plat, phone: str, reason: str, agree) -> int | None:
    """员工注销个人账号：登录信息全部抹掉，在各企业里停用。做过的单据仍写着他的姓名，那是企业的账。"""
    async with plat.transaction():
        a = await plat.fetchrow("""SELECT id, name, vendor OR EXISTS (SELECT 1 FROM staff s WHERE s.account = account.id) AS ours
            FROM account WHERE phone = $1 FOR UPDATE""", phone)
        if a is None:
            raise RuntimeError("没有这个手机号的账号")
        if a["ours"]:
            raise RuntimeError("这是我们自己人的账号，离职请由管理员在后台停用")
        if own := await plat.fetchrow("SELECT id, name FROM company WHERE owner = $1 AND state <> 'closed' ORDER BY id LIMIT 1", a["id"]):
            raise RuntimeError(f"他是企业 {own['id']}“{own['name']}”的老板，要先注销企业")
        find = "SELECT c.id, c.db, c.name FROM membership m JOIN company c ON c.id = m.company WHERE m.account = $1 ORDER BY c.id"
        if not await asyncio.to_thread(agree, a["name"], [j["name"] for j in await plat.fetch(find, a["id"])]):
            return None
        try:                # 核对的工夫里企业可能搬了家。正在搬的先不动，不然手机号会留在新库那份里
            jobs = await plat.fetch(find + " FOR SHARE OF c NOWAIT", a["id"])
        except asyncpg.LockNotAvailableError:
            raise RuntimeError("有人正在处理他所在的企业，请稍后再试") from None
        for j in jobs:
            async with _connect(config.DB_OWNER_URLS[j["db"]]) as conn, conn.transaction():
                if name := await conn.fetchval("UPDATE member SET active = false, phone = '' WHERE company = $1 AND account = $2 RETURNING name", j["id"], a["id"]):
                    await conn.execute("INSERT INTO log(company, account, name, action, target, detail) VALUES ($1, $2, '客服', '员工注销账号', $3, '按本人要求停用并清除手机号')",
                                       j["id"], a["id"], name)
        await plat.execute("DELETE FROM membership WHERE account = $1", a["id"])
        await _forget(plat, [a["id"]], "本人注销")
        await log_audit(plat, None, "account.forget", target_account=a["id"], after_data={"stopped": len(jobs)}, reason=reason)
    return len(jobs)
