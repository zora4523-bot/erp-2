"""命令行：python -m erp migrate | vendor 手机号 姓名 | demo | move 企业编号 业务库 | restore 企业编号"""
import asyncio
import getpass
import os
import select
import sys

import asyncpg

from . import config, db


async def migrate():
    """建表和升级。用有改表权限的 erp_owner 连接，平时跑程序的 erp_app 没有这个权限。"""
    for name, url in config.DB_OWNER_URLS.items():
        conn = await asyncpg.connect(url)
        try:
            ran = await db.migrate(conn, name)
            print(f"{name}：" + ("升级完成 " + "、".join(ran) if ran else "已经是最新"))
        finally:
            await conn.close()


async def vendor(phone: str, name: str):
    """建一个厂商账号，登录后能进厂商后台给买家开通企业。"""
    from .auth import make_password
    password = os.environ.get("ERP_NEW_PASSWORD") or getpass.getpass("设一个密码（至少 8 位）：")
    if len(password) < 8:
        sys.exit("密码至少 8 位")
    await db.connect()
    await db.platform().execute("INSERT INTO account(phone, name, password, vendor) VALUES ($1, $2, $3, true) ON CONFLICT (phone) DO UPDATE SET vendor = true, password = excluded.password", phone, name, await make_password(password))
    await db.disconnect()
    print(f"厂商账号 {phone} 已经可以登录")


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


match sys.argv[1:]:
    case ["migrate"]:
        asyncio.run(migrate())
    case ["vendor", phone, name]:
        asyncio.run(vendor(phone, name))
    case ["demo"]:
        asyncio.run(demo())
    case ["move", company, to]:
        asyncio.run(move(int(company), to))
    case ["restore", company]:
        asyncio.run(restore(int(company)))
    case _:
        sys.exit(__doc__)
