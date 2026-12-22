"""示例数据随日期变化，换个日子也要造得出来。"""
import asyncio
import datetime as dt
import unittest
from unittest.mock import patch

from .support import rows

from erp import db, demo


class DemoTest(unittest.TestCase):
    def test_demo_data_can_be_made_on_days_that_reach_credit_limit(self):
        """这一天的随机单子会让客户超过赊账额度，以前造到一半就中断，新装的环境起不来。"""
        day = dt.date(2026, 12, 19)
        real = db.platform

        class Platform:
            def __getattr__(self, name):
                return getattr(real(), name)

            async def fetchval(self, sql, *args):
                return day if sql == "SELECT current_date" else await real().fetchval(sql, *args)

        async def go():
            await db.connect()
            try:
                await demo.make()
            finally:
                await db.disconnect()

        with patch.object(demo, "platform", Platform):
            asyncio.run(go())
        self.assertEqual(rows("SELECT c.note FROM company c JOIN account a ON a.id = c.owner WHERE a.phone = '13800000000'", db_name="platform")[0]["note"], "示例企业")
        self.assertEqual(rows("SELECT count(*) AS n FROM party WHERE balance > credit_limit")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
