"""两笔真实 HTTP 请求交错执行，验证一份报表内的合计与明细不会跨过第二笔的提交。"""
import asyncio
import unittest
import uuid
from contextlib import asynccontextmanager
from unittest.mock import patch

from .support import D, Shop, check
from erp import auth


class ReportSnapshot(unittest.TestCase):
    def interleaved(self, shop, path, read_method, aggregate, write, **query):
        original = auth.work
        committed = []

        @asynccontextmanager
        async def during_report(company, account, *args, **kw):
            async with original(company, account, *args, **kw) as w:
                if company == shop.id and account == shop.account:
                    # 只在读方取回汇总后插入一次过账。查询与事务仍由业务连接执行。
                    conn = w.db

                    async def read(sql, *args, **kwargs):
                        result = await getattr(conn, read_method)(sql, *args, **kwargs)
                        if aggregate in sql and not committed:
                            committed.append(await asyncio.to_thread(write))
                        return result

                    class Reader:
                        def __getattr__(self, name):
                            return read if name == read_method else getattr(conn, name)

                    w.db = Reader()
                yield w

        with patch.object(auth, "work", during_report):
            first = shop.get(path, **query)
        self.assertEqual(len(committed), 1)
        return first, shop.get(path, **query)

    def test_expense_between_total_and_items(self):
        shop = Shop("并发报表核对")
        finance = shop.staff("finance")
        item = next(i["id"] for i in shop.get("/cash-items")["rows"] if i["name"] == "房租")
        shop.cash("expense", 5, item=item)
        first, latest = self.interleaved(
            shop, "/reports/profit", "fetch", "sum(discount)",
            lambda: shop.cash("expense", 10, item=item, who=finance),
            since=shop.today, until=shop.today,
        )
        for report, expected in ((first, 5), (latest, 15)):
            self.assertEqual(D(report["expense"]), expected)
            self.assertEqual(D(report["net"]), -expected)
            self.assertEqual([(i["name"], D(i["amount"])) for i in report["items"]], [("房租", expected)])
        check(self, shop.id)

    def test_checkout_between_receipt_count_and_page(self):
        shop = Shop("收银并发核对")
        cashier = shop.staff("admin")
        product = shop.product("苹果", retail_price="6", opening=[dict(warehouse=shop.wh, qty=10, price=2)])

        def sell():
            return cashier.post("/retail/checkout", dict(
                key=uuid.uuid4().hex, type="sale", party=shop.walkin, warehouse=shop.wh,
                lines=[dict(product=product, qty="1", price="6")], paid="6", paid_fund=shop.funds["现金"],
            ))

        sell()
        first, latest = self.interleaved(shop, "/retail/tickets", "fetchrow", "AS tickets", sell)
        for report, expected in ((first, 1), (latest, 2)):
            self.assertEqual(report["count"], expected)
            self.assertEqual(len(report["rows"]), expected)
            self.assertEqual(D(report["paid"]), 6 * expected)
            self.assertEqual(sum(D(r["paid"]) for r in report["rows"]), 6 * expected)
        self.assertEqual(shop.fund(), 12)
        self.assertEqual(shop.stock(product)[0], 8)
        check(self, shop.id)
