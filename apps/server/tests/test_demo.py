"""示例企业按最近 45 天生成，星期几不同，单子就不同。每一种开始日期都要能建完，账也要对得上。"""
import datetime as dt
import os
import subprocess
import sys
import unittest
from pathlib import Path

from .support import check, rows

SERVER = Path(__file__).resolve().parents[1]
RUN = """
import asyncio, datetime as dt, sys
from erp import db
from erp.demo import make

async def go():
    await db.connect()
    try:
        await make(dt.date.fromisoformat(sys.argv[1]))
    finally:
        await db.disconnect()

asyncio.run(go())
"""


class Demo(unittest.TestCase):
    def test_every_weekday_builds_complete_company_within_credit(self):
        today = rows("SELECT current_date AS d", db_name="platform")[0]["d"]
        # 2026-12-19 这天的随机单子以前会让客户超过赊账额度，造到一半中断，新装的环境起不来
        for back, day in enumerate([today - dt.timedelta(days=n) for n in range(7)] + [dt.date(2026, 12, 19)]):
            with self.subTest(day=day.isoformat(), weekday=day.isoweekday()):
                r = subprocess.run([sys.executable, "-B", "-c", RUN, day.isoformat()], cwd=SERVER, env=os.environ.copy(), capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr[-1500:])
                made = rows("SELECT c.id, c.note FROM company c JOIN account a ON a.id = c.owner WHERE a.phone = '13800000000'", db_name="platform")
                self.assertEqual([x["note"] for x in made], ["示例企业"])
                company = made[0]["id"]
                over = rows("SELECT name, balance, credit_limit FROM party WHERE company = $1 AND balance > credit_limit", company)
                self.assertEqual(over, [])
                check(self, company)
                # 腾出示例手机号，下一天再建一家
                rows("UPDATE account SET phone = '15' || $1 || substr(phone, 4) WHERE phone LIKE '1380000000_'", str(back), db_name="platform")


if __name__ == "__main__":
    unittest.main()
