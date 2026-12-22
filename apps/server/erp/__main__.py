"""命令行：python -m erp migrate | vendor 手机号 姓名 角色 | vendor-disable 手机号 [原因] | vendor-reset-totp 手机号 [原因] | demo | move 企业编号 业务库 | restore 企业编号 | export 企业编号 文件.zip 原因 | purge 企业编号 原因 | forget 手机号 原因"""
import asyncio
import getpass
import os
import re
import secrets
import select
import sys

import asyncpg

from . import config, db
from .rules import Stop


def _platform_owner_url() -> str:
    url = config.DB_OWNER_URLS.get("platform")
    if not url:
        sys.exit("先在 DB_OWNER_URLS 中配置 platform 数据库连接")
    return url


async def _platform_owner():
    """运维命令直连平台库。审计的 jsonb 要和常驻服务用同一套转换，否则写审计时整条命令会回滚。"""
    conn = await asyncpg.connect(_platform_owner_url())
    try:
        await db._prepare(conn)
    except BaseException:
        await conn.close()
        raise
    return conn


async def migrate():
    """建表和升级。用有改表权限的 erp_owner 连接，平时跑程序的 erp_app 没有这个权限。"""
    for name, url in config.DB_OWNER_URLS.items():
        conn = await asyncpg.connect(url)
        try:
            ran = await db.migrate(conn, name)
            print(f"{name}：" + ("升级完成 " + "、".join(ran) if ran else "已经是最新"))
        finally:
            await conn.close()
    await align_names()


async def align_names():
    """企业名在平台库和业务库各有一份，以客户自己改的业务库那份为准。以前改名没同步过来的，升级时一起补齐。"""
    if "platform" not in config.DB_OWNER_URLS:
        return
    plat = await _platform_owner()
    try:
        for name, url in config.DB_OWNER_URLS.items():
            if name == "platform":
                continue
            conn = await asyncpg.connect(url)
            try:
                rows = await conn.fetch("SELECT id, name FROM tenant")
            finally:
                await conn.close()
            fixed = await plat.fetch("UPDATE company c SET name = t.name FROM unnest($1::bigint[], $2::text[]) t(id, name) WHERE c.id = t.id AND c.db = $3 AND c.name <> t.name RETURNING c.id",
                                     [r["id"] for r in rows], [r["name"] for r in rows], name)
            if fixed:
                print(f"{name}：对齐了 {len(fixed)} 家企业的名称")
    finally:
        await plat.close()


async def vendor(phone: str, name: str, role: str):
    """建或更新一个运营后台员工账号（使用 DB_OWNER_URLS），首次创建时打印一次 otpauth:// URI。"""
    from .auth import PHONE, make_password, set_password
    from .ops_auth import STAFF_ROLES, otpauth_uri, totp_secret
    from .ops_governance import log_audit

    if not re.fullmatch(PHONE, phone):
        sys.exit("手机号要填 11 位数字，中间不要有空格")
    if not (name := name.strip()):
        sys.exit("请填写姓名")
    if role not in STAFF_ROLES:
        sys.exit(f"角色必须是：{'、'.join(STAFF_ROLES)}")
    ops_key = config.ops_key_bytes()
    password = os.environ.get("ERP_NEW_PASSWORD") or getpass.getpass("设一个密码（至少 8 位）：")
    if len(password) < 8:
        sys.exit("密码至少 8 位")
    hashed = await make_password(password)
    conn = await _platform_owner()
    created_totp = False
    try:
        async with conn.transaction():
            was = await conn.fetchval("SELECT disabled FROM account WHERE phone = $1", phone)
            account_id = await conn.fetchval(
                """INSERT INTO account(phone, name, password, vendor)
                   VALUES ($1, $2, $3, true)
                   ON CONFLICT (phone) DO UPDATE SET name = excluded.name, vendor = true, disabled = false, disabled_reason = '', disabled_at = NULL
                   RETURNING id""",
                phone,
                name,
                hashed,
            )
            await set_password(conn, account_id, hashed, temp=False)      # 账号原来就有的话，两边的旧登录都要退出
            existing = await conn.fetchrow("SELECT role, active, totp_nonce FROM staff WHERE account = $1", account_id)
            if existing is None:
                nonce = secrets.token_urlsafe(24)
                await conn.execute(
                    "INSERT INTO staff(account, role, active, totp_nonce, totp_step) VALUES ($1, $2, true, $3, 0)",
                    account_id,
                    role,
                    nonce,
                )
                created_totp = True
            else:
                nonce = existing["totp_nonce"]
                await conn.execute("UPDATE staff SET role = $2, active = true WHERE account = $1", account_id, role)
            await log_audit(
                conn,
                None,
                "staff.upsert",
                target_account=account_id,
                before_data=None if was is None else {"disabled": was} | ({"role": existing["role"], "active": existing["active"]} if existing else {}),
                after_data={"disabled": False, "role": role, "active": True, "created": created_totp},
                reason="cli vendor",
            )
    finally:
        await conn.close()
    print(f"运营账号 {phone}（角色：{role}）已就绪")
    if created_totp:
        uri = otpauth_uri(totp_secret(ops_key, account_id, nonce), phone)
        print(f"首次动态码绑定地址（只显示这一次）：\n{uri}")


async def vendor_disable(phone: str, reason: str = ""):
    """停用运营后台员工账号并清理其全部运营会话。"""
    from .ops_governance import log_audit

    conn = await _platform_owner()
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                """SELECT a.id, s.role, s.active
                   FROM account a
                   JOIN staff s ON s.account = a.id
                   WHERE a.phone = $1
                   FOR UPDATE OF s""",
                phone,
            )
            if row is None:
                sys.exit(f"找不到运营账号 {phone}")
            await conn.execute("UPDATE staff SET active = false WHERE account = $1", row["id"])
            await conn.execute("DELETE FROM staff_session WHERE account = $1", row["id"])
            await log_audit(
                conn,
                None,
                "staff.disable",
                target_account=row["id"],
                before_data={"role": row["role"], "active": row["active"]},
                after_data={"role": row["role"], "active": False},
                reason=reason or "cli vendor-disable",
            )
    finally:
        await conn.close()
    print(f"运营账号 {phone} 已停用并踢出所有运营会话。客户主站仍能登录；员工离职请由管理员在后台“用户管理”里停用整个账号")


async def vendor_reset_totp(phone: str, reason: str = ""):
    """重置运营后台员工的 TOTP 绑定并清理其全部运营会话。"""
    from .ops_auth import otpauth_uri, totp_secret
    from .ops_governance import log_audit

    ops_key = config.ops_key_bytes()
    new_nonce = secrets.token_urlsafe(24)
    conn = await _platform_owner()
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                """SELECT a.id, s.role, s.active
                   FROM account a
                   JOIN staff s ON s.account = a.id
                   WHERE a.phone = $1
                   FOR UPDATE OF s""",
                phone,
            )
            if row is None:
                sys.exit(f"找不到运营账号 {phone}")
            await conn.execute(
                "UPDATE staff SET totp_nonce = $2, totp_step = 0 WHERE account = $1",
                row["id"],
                new_nonce,
            )
            await conn.execute("DELETE FROM staff_session WHERE account = $1", row["id"])
            await log_audit(
                conn,
                None,
                "staff.reset_totp",
                target_account=row["id"],
                after_data={"role": row["role"], "totp_reset": True},
                reason=reason or "cli vendor-reset-totp",
            )
    finally:
        await conn.close()
    uri = otpauth_uri(totp_secret(ops_key, row["id"], new_nonce), phone)
    print(f"运营账号 {phone} 的动态码已重置，所有运营会话已失效")
    print(f"新动态码绑定地址（只显示这一次）：\n{uri}")


async def demo():
    if config.HTTPS:
        sys.exit("正式环境不造示例数据")
    from .demo import make
    await db.connect()
    await make()
    await db.disconnect()


async def move(company: int, to: str):
    from .move import move as go
    print(f"企业 {company} 搬到 {to}，共 {await go(company, to)} 行。旧库那份已停用，留着备查")


async def restore(company: int):
    """来源库的地址放环境变量，不写在命令里，免得密码留在命令记录中。"""
    from .move import restore as go
    source = os.environ.get("ERP_RESTORE_URL") or sys.exit("先用 ERP_RESTORE_URL 指明从哪个库拷，例如临时机器上的 biz0")

    def agree(counts):
        print("表                现在        要拷的")
        for t, old, new in counts:
            print(f"{t:14}{old:>8}{new:>12}{'' if old == new else '   *'}")
        print(f"企业 {company} 已锁定。恢复将覆盖业务数据，保留现行员工授权和已发编号。请核对之后的单据和收付款。")
        print("60 秒内输入企业编号确认，其他输入取消：", end="", flush=True)
        return bool(select.select([sys.stdin], [], [], 60)[0]) and sys.stdin.readline().strip() == str(company)
    n = await go(company, source, agree)
    print("没有动任何数据" if n is None else f"企业 {company} 已恢复，复制来源 {n} 行。请核对员工、附件、单据和账目后再开放")


async def export(company: int, path: str, reason: str):
    """替客户导出全部数据：企业已经到期或暂停、登录不了，或者数据多到网页导不完时用。每次都记审计。"""
    from pathlib import Path

    from .archive import save
    if not (reason := reason.strip()):
        sys.exit("请写明原因，例如客户哪天提出的申请")
    plat = await _platform_owner()
    try:
        rows, count = await save(plat, company, Path(path), reason)
    except (RuntimeError, OSError, asyncpg.PostgresError, Stop) as e:
        sys.exit(f"没有导出：{e}")
    finally:
        await plat.close()
    print(f"企业 {company} 已导出到 {path}，共 {rows} 行，图片 {count} 张。里面有客户和员工的资料，交付后请删除")


def _typed(want: str, ask: str) -> bool:
    print(f"60 秒内输入{ask}确认，其他输入取消：", end="", flush=True)
    return bool(select.select([sys.stdin], [], [], 60)[0]) and sys.stdin.readline().strip() == want


async def purge(company: int, reason: str):
    """注销企业：业务数据、图片和员工登录账号全部清掉，不能恢复。要先在运营后台暂停。"""
    from .purge import purge as go

    if not (reason := reason.strip()):
        sys.exit("请写明原因，例如客户哪天提出的申请")

    def agree(it) -> bool:
        print(f"企业 {company}“{it['name']}”，老板 {it['owner']}，到期日 {it['expires']}")
        for name, tables in it["books"].items():
            print(f"{name}：共 {sum(tables.values())} 行，其中单据 {tables.get('doc', 0)}、商品 {tables.get('product', 0)}、往来单位 {tables.get('party', 0)}")
        print(f"图片和附件 {it['files']} 个")
        print(f"登录账号注销 {it['accounts']} 个，另有 {it['kept']} 个还有别的用处，保留")
        print(f"最近一次导出全部数据：{it['exported'].astimezone(db.ZONE):%Y-%m-%d %H:%M}" if it["exported"] else "从来没有导出过全部数据，请先问客户要不要")
        print("清掉以后不能恢复。", end="")
        return _typed(it["name"], "企业名称全文")

    plat = await _platform_owner()
    try:
        done = await go(plat, company, reason, agree)
    except (RuntimeError, OSError, asyncpg.PostgresError, Stop) as e:
        sys.exit(f"没有做完：{e}")
    finally:
        await plat.close()
    if done is None:
        print("没有动任何数据")
    elif not done:
        print(f"企业 {company} 已经注销过，没有剩下的数据")
    else:
        print(f"企业 {company} 已注销：清掉 {done['rows']} 行、{done['files']} 个图片和附件，注销 {done['accounts']} 个登录账号")


async def forget(phone: str, reason: str):
    """员工要求注销个人账号。老板要注销的是企业，用 purge。"""
    from .purge import forget as go

    if not (reason := reason.strip()):
        sys.exit("请写明原因，例如本人哪天提出的申请")

    def agree(name, companies) -> bool:
        print(f"{name}，在 {len(companies)} 家企业上班：{'、'.join(companies) or '无'}")
        print("注销后他在这些企业里都会停用，不能恢复。", end="")
        return _typed(phone, "他的手机号")

    plat = await _platform_owner()
    try:
        n = await go(plat, phone, reason, agree)
    except (RuntimeError, OSError, asyncpg.PostgresError) as e:
        sys.exit(f"没有注销：{e}")
    finally:
        await plat.close()
    print("没有动任何数据" if n is None else f"账号 {phone} 已注销，在 {n} 家企业里停用")


match sys.argv[1:]:
    case ["migrate"]:
        asyncio.run(migrate())
    case ["vendor", phone, name, role]:
        asyncio.run(vendor(phone, name, role))
    case ["vendor-disable", phone]:
        asyncio.run(vendor_disable(phone))
    case ["vendor-disable", phone, reason]:
        asyncio.run(vendor_disable(phone, reason))
    case ["vendor-reset-totp", phone]:
        asyncio.run(vendor_reset_totp(phone))
    case ["vendor-reset-totp", phone, reason]:
        asyncio.run(vendor_reset_totp(phone, reason))
    case ["demo"]:
        asyncio.run(demo())
    case ["move", company, to]:
        asyncio.run(move(int(company), to))
    case ["restore", company]:
        asyncio.run(restore(int(company)))
    case ["export", company, path, reason]:
        asyncio.run(export(int(company), path, reason))
    case ["purge", company, reason]:
        asyncio.run(purge(int(company), reason))
    case ["forget", phone, reason]:
        asyncio.run(forget(phone, reason))
    case _:
        sys.exit(__doc__)
