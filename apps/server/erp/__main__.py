"""命令行：python -m erp migrate | vendor 手机号 姓名 | demo"""
import asyncio
import getpass
import os
import sys

import asyncpg

from . import config, db


async def migrate():
    """建表和升级。用有改表权限的 erp_owner 连接，平时跑程序的 erp_app 没有这个权限。"""
    for name, url in config.DB_OWNER_URLS.items():
        conn = await asyncpg.connect(url)
        try:
            ran = await db.migrate(conn, "platform" if name == "platform" else "biz")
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


match sys.argv[1:]:
    case ["migrate"]:
        asyncio.run(migrate())
    case ["vendor", phone, name]:
        asyncio.run(vendor(phone, name))
    case ["demo"]:
        asyncio.run(demo())
    case _:
        sys.exit(__doc__)
