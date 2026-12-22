"""Excel 导入导出，以及算钱用的小函数。"""
import asyncio
import io
import unittest
from decimal import ROUND_HALF_UP
from random import Random
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from erp.rules import Pool, Stop, spread

from .support import D, Fail, Shop, check
from erp import catalog
from erp.sheets import SAMPLE, everything  # 要排在 support 后面


def book(head, *rows):
    wb = Workbook()
    for r in (head, *rows):
        wb.active.append(list(r))
        for c in wb.active[wb.active.max_row]:
            if isinstance(c.value, str):
                c.data_type = "s"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def table(raw):
    return [list(r) for r in load_workbook(io.BytesIO(raw)).active.iter_rows(values_only=True)]


class Sheets(unittest.TestCase):
    HEAD = ("商品名称*", "基本单位*", "条码", "进价", "批发价", "分类", "大单位", "换算倍数", "期初数量", "期初成本", "规格")

    def test_statement_title_and_literal_note(self):
        from erp.sheets import build

        s = Shop()
        self.addCleanup(check, self, s.id)
        c = s.party(name="'甲/乙[新店]:?*")
        p = s.product(opening=[dict(warehouse=s.wh, qty=3, price=7)])
        ref = s.doc("sale", [(p, 1, 25)], party=c)
        raw = s.get(f"/export/statement/{c}", since=s.today, until=s.today)
        sheet = load_workbook(io.BytesIO(raw)).active
        self.assertNotRegex(sheet.title, r"[\\/*?:\[\]]")
        self.assertFalse(sheet.title.startswith("'"))
        self.assertIn(s.get(f"/docs/{ref}")["no"], str(table(raw)))
        note = build("清单", ["单价"], [[D("1.00000001")]], note="=抬头")
        cell = load_workbook(io.BytesIO(note)).active["A1"]
        self.assertEqual((cell.data_type, cell.value), ("s", "=抬头"))

    def test_extended_precision(self):
        s = Shop()
        self.addCleanup(check, self, s.id)
        s.put("/settings", dict(qty_decimals=8, price_decimals=8))
        price = "12345678.12345678"
        valid = ("试验", "个", "", "0.00123456", price, "", "", "", "1.00000001", "0.00123456")
        for bad in ("0.123456789", "100000000"):
            with self.assertRaisesRegex(Fail, "第 3 行"):
                s.call("POST", "/products/import", content=book(self.HEAD, valid, ("超限", "个", "", bad)))
            self.assertEqual(s.get("/products")["count"], 0)
        s.call("POST", "/products/import", content=book(self.HEAD, valid))
        p = s.get("/products")["rows"][0]
        self.assertEqual((D(p["stock"]), p["trade_price"]), (D("1.00000001"), price))
        cols, row = table(s.get("/export/products"))
        self.assertEqual(row[cols.index("批发价")], price)

    def test_import_products(self):
        s = Shop()
        raw = book(
            self.HEAD,
            ("可乐", "瓶", 6901234567890, 2.2, 3, "饮料", "箱", 12, 100, 2, "330ml"),
            ("雪碧", "瓶", "", "2.1", 3, "饮料", "", "", "", "", ""),
            (None,) * 11,
            ("=1+1", "个", "", 1, 2, "", "", "", "", "", ""),
        )
        self.assertEqual(s.call("POST", "/products/import", content=raw), {"count": 3})
        got = {p["name"]: p for p in s.get("/products")["rows"]}
        self.assertEqual(
            (got["可乐"]["barcode"], D(got["可乐"]["stock"]), D(got["可乐"]["cost"]), got["可乐"]["units"][0]["name"]),
            ("6901234567890", 100, 2, "箱"),
        )
        self.assertEqual([c["name"] for c in s.get("/categories")["rows"]], ["饮料"])
        self.assertIn("=1+1", [r[1] for r in table(s.get("/export/products"))])
        cell = next(c for r in load_workbook(io.BytesIO(s.get("/export/products"))).active.iter_rows() for c in r if c.value == "=1+1")
        self.assertEqual(cell.data_type, "s")  # 导出时只当文字，不是公式
        check(self, s.id)

    def test_import_reports_every_bad_row(self):
        """有错就整批不进，并说清楚是哪一行。"""
        s = Shop()
        s.product("旧货", barcode="111")
        raw = book(
            self.HEAD,
            ("", "瓶"),
            ("好的", "瓶"),
            ("价格错", "瓶", "", "abc"),
            ("条码重复", "瓶", "111"),
            ("没倍数", "瓶", "", 1, 1, "", "箱"),
            ("负数", "瓶", "", -1),
        )
        with self.assertRaises(Fail) as e:
            s.call("POST", "/products/import", content=raw)
        self.assertEqual([x[:5] for x in e.exception.body["rows"]], ["第 2 行", "第 4 行", "第 5 行", "第 6 行", "第 7 行"])
        self.assertEqual(s.get("/products")["count"], 1)
        for bad, words in ((b"hello", "打不开"), (book(("a", "b"), (1, 2)), "找不到表头"), (book(self.HEAD), "没有数据")):
            with self.assertRaises(Fail) as e:
                s.call("POST", "/products/import", content=bad)
            self.assertIn(words, e.exception.body["error"])

    def test_import_the_same_file_twice(self):
        """没有编号和条码的商品，同一个文件导两次也不会多出一份；名字一样、规格不同的是两种货。"""
        s = Shop()
        raw = book(
            self.HEAD, ("可乐", "瓶", "", 2, 3, "", "", "", "", "", "330ml"), ("可乐", "瓶", "", 3, 4, "", "", "", "", "", "500ml")
        )
        self.assertEqual(s.call("POST", "/products/import", content=raw), {"count": 2})
        with self.assertRaises(Fail) as e:
            s.call("POST", "/products/import", content=raw)
        self.assertIn("“可乐 330ml”已经有了", e.exception.body["error"])
        self.assertEqual(s.get("/products")["count"], 2)

    def test_export_never_cuts_silently(self):
        async def read(page):
            return {"count": 7, "rows": list(range(7))[page * 3 - 3 : page * 3]}

        self.assertEqual(asyncio.run(everything(read, 7)), list(range(7)))
        with self.assertRaises(Exception) as e:
            asyncio.run(everything(read, 6))
        self.assertIn("有 7 条，一次最多导出 6 条", str(e.exception.body if hasattr(e.exception, "body") else e.exception))

    def test_export_rejects_incomplete_or_inconsistent_pages(self):
        for second in ({"count": 2, "rows": []}, {"count": 3, "rows": [2]}, {"count": 2, "rows": [2, 3]}):
            async def read(page):
                return {"count": 2, "rows": [1]} if page == 1 else second

            with self.subTest(second=second):
                with self.assertRaises(Stop) as e:
                    asyncio.run(everything(read))
                self.assertEqual(e.exception.status, 409)

    def test_export_sees_one_version_even_when_another_user_inserts(self):
        """用两个真实 HTTP 请求交错读写，确保翻页导出的商品不重不漏。"""
        s = Shop()
        s.product("山泉水")
        s.product("苹果汁")
        listing = catalog.products

        async def one_per_page(w, **params):
            result = await listing(w, **(params | {"size": 1}))
            if params["page"] == 1:
                await asyncio.to_thread(s.product, "后录入的商品")
            return result

        with patch.object(catalog, "products", one_per_page):
            rows = table(s.get("/export/products"))
        self.assertCountEqual([row[1] for row in rows[1:]], ["山泉水", "苹果汁"])
        self.assertEqual(s.get("/products")["count"], 3)

    def test_template_can_be_imported_back(self):
        s = Shop()
        for path, sample in (("/products/import", "/products/template"), ("/parties/import?kind=customer", "/parties/template")):
            raw = s.get(sample)
            with self.assertRaises(Fail) as e:  # 忘了删示例也不会导进来
                s.call("POST", path, content=raw)
            self.assertIn("没有数据", e.exception.body["error"])
            wb = load_workbook(io.BytesIO(raw))
            note = next(c for r in wb.active.iter_rows() for c in r if c.value == SAMPLE)
            note.value, out = "自己填的", io.BytesIO()
            wb.save(out)
            s.call("POST", path, content=out.getvalue())
        c = s.get("/parties", kind="customer", q="王记")["rows"][0]
        self.assertEqual((D(c["balance"]), D(c["credit_limit"]), c["level"]), (1200, 5000, "trade"))
        self.assertEqual(D(s.get("/stock")["qty"]), 240)
        check(self, s.id)

    def test_readable_attributes_and_statement_balances(self):
        s = Shop()
        customer = s.party()
        p = s.product("果汁", attributes={"口味": "酸甜"})
        s.doc("purchase", [(p, 5, 3)], party=s.party("supplier"))
        s.doc("sale", [(p, 5, 10)], party=customer)
        for _ in range(2):
            s.doc("sale_return", [(p, 1, 10)], party=customer, note="退货私有详情")
        s.cash("receive", 15, party=customer, auto=True)
        day = {"since": s.today, "until": s.today}
        for endpoint in ("/export/sales", "/export/purchases"):
            headers, row = table(s.get(endpoint, group="product", **day))
            self.assertEqual(row[headers.index("属性")], "口味 酸甜")
            self.assertEqual(table(s.get(endpoint, group="attribute", **day))[1][0], "口味 酸甜")
        st = table(s.get(f"/export/statement/{customer}", returns=False, **day))
        self.assertNotIn("退货私有详情", str(st))
        self.assertEqual([r[4:] for r in st if r[1] == "退货汇总"], [[-20, 30]])
        self.assertEqual(st[-1][-1], 15)
        balance = 0
        for row in st[2:]:
            balance += row[4] or 0
            self.assertEqual(balance, row[5])
        check(self, s.id)

    def test_exports_follow_permissions(self):
        s = Shop()
        p = s.product("可乐", buy_price="2.2", opening=[{"warehouse": s.wh, "qty": "10", "price": "2.2"}])
        s.doc("sale", [(p, 1, 3)], party=s.walkin)
        seller = s.staff("sales", perms=["sale.view", "stock.view", "report.view"])
        day = {"since": s.today, "until": s.today}
        for path, params in (("/export/products", {}), ("/export/stock", {}), ("/export/sales", day)):
            self.assertRegex(str(table(s.get(path, **params))[0]), "成本")
            self.assertNotRegex(str(table(seller.get(path, **params))), "成本|进价|毛利|库存金额")
        self.assertEqual(len(table(seller.get("/export/docs", type="sale"))), 1)  # 只有表头：这张单不是他经手的
        with self.assertRaises(Fail):
            seller.get("/export/docs", type="purchase")
        with self.assertRaises(Fail):
            seller.get("/export/purchases", **day)
        self.assertEqual(len(table(s.get("/export/sales", gift="only", **day))), 1)
        self.assertIn("毛利率%", table(s.get("/export/sales", group="doc", **day))[0])
        st = table(s.get(f"/export/statement/{s.walkin}", **day))
        self.assertEqual(st[-1][-1], 3)


class Math(unittest.TestCase):
    def test_spread_adds_up(self):
        r = Random(7)
        for _ in range(2000):
            weights = [D(r.randint(0, 100000)) / 100 for _ in range(r.randint(1, 30))]
            total = D(r.randint(-5000, 5000)) / 100
            parts = spread(total, weights)
            self.assertEqual(sum(parts), total)
            if sum(weights):
                for w, p in zip(weights, parts):
                    self.assertLess(abs(p - total * w / sum(weights)), D("0.011"))

    def test_pool_never_drifts(self):
        """随便进出几百次，单位成本始终落在进价范围里，出清后金额正好是 0。"""
        r = Random(9)
        for _ in range(200):
            pool, low, high = Pool(D(0), D(0), D(0)), None, None
            for _ in range(60):
                if pool.qty == 0 or r.random() < 0.5:
                    price = D(r.randint(100, 900)) / 100
                    qty = D(r.randint(1, 5000)) / 100
                    low, high = min(low or price, price), max(high or price, price)
                    pool.put(qty, (qty * price).quantize(D("0.01"), ROUND_HALF_UP), price=True)
                else:
                    qty = min(pool.qty, D(r.randint(1, 5000)) / 100)
                    pool.take(qty)
                pool.settle(pool.last)
                if pool.qty >= 1:
                    self.assertTrue(low - D("0.5") < pool.unit() < high + D("0.5"), (low, pool.unit(), high))
            pool.take(pool.qty)
            self.assertEqual(pool.value, 0)


if __name__ == "__main__":
    unittest.main()
