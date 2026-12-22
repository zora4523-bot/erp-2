"""Excel 导入导出，以及算钱用的小函数。"""
import asyncio
import io
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import ROUND_HALF_UP
from random import Random
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from erp.rules import Pool, Stop, spread

from .support import Client, D, Fail, Shop, check, rows
from erp import catalog
from erp.sheets import PARTY_COLS, PRODUCT_COLS, SAMPLE, everything  # 要排在 support 后面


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

    def test_two_people_import_the_same_file_at_once(self):
        """两个人同时导同一个文件，或者网断了又点一次：只进一份，期初库存和期初欠款不会翻倍。"""
        s = Shop()
        s.put("/settings", {"duplicate_customer": True})        # 允许客户重名时，库里没有别的东西拦着
        other = Client().login(s.phone)
        goods = book(("商品名称*", "基本单位*", "期初数量", "期初成本"), *((f"新货 {i}", "个", 10, 2) for i in range(60)))
        people = book(("名称*", "电话", "期初欠款"), *((f"客户 {i}", "", 100) for i in range(60)))
        for path, raw, want in (("/products/import", goods, 60), ("/parties/import?kind=customer", people, 60)):
            def go(who):
                try:
                    return who.call("POST", path, content=raw)["count"]
                except Fail as e:
                    return e.status, "已经有了" in e.body["error"]
            with self.subTest(path), ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(go, (s, other)), [want, (422, True)])
        self.assertEqual(s.get("/products")["count"], 60)
        self.assertEqual(D(s.get("/stock")["qty"]), 600)
        self.assertEqual(sum(D(r["balance"]) for r in s.get("/parties", kind="customer", q="客户", size=200)["rows"]), 6000)
        check(self, s.id)

    def fails(self, s, path, raw):
        with self.assertRaises(Fail) as e:
            s.call("POST", path, content=raw)
        self.assertEqual(e.exception.status, 422)
        return e.exception.body["rows"]

    def test_import_products_with_every_column(self):
        """货位、属性、批次、保质期、串码、副单位和两种换算单位都能一次导进来，和在页面上建的一样。"""
        s = Shop()
        head = ("商品名称*", "基本单位*", "货位", "属性", "批次管理", "保质期天数", "串码管理", "副单位", "大单位", "换算倍数", "大单位批发价", "大单位零售价",
                "中单位", "中单位倍数", "中单位条码", "中单位批发价", "中单位零售价")
        raw = book(
            head,
            ("纯牛奶", "盒", "冷库 A-01", "口味 原味；包装：利乐 砖", "是", 180, "否", "", "箱", 24, 68, 79.9, "提", 6, "6901234567890", 18, 21),
            ("蓝牙耳机", "个", "", "", "", "", "是"),
            ("散装瓜子", "袋", "", "", "", "", "", "公斤"),
            ("短袖", "件", "", "颜色 红;尺码=L"),
            ("短袖", "件", "", "颜色 红;尺码=M"),
        )
        self.assertEqual(s.call("POST", "/products/import", content=raw), {"count": 5})
        got = {(p["name"], p["attributes"].get("尺码", "")): p for p in s.get("/products")["rows"]}
        milk = got["纯牛奶", ""]
        self.assertEqual((milk["location"], milk["attributes"], milk["batched"], milk["shelf_days"], milk["serialized"]),
                         ("冷库 A-01", {"口味": "原味", "包装": "利乐 砖"}, True, 180, False))
        self.assertEqual([(u["name"], D(u["factor"]), u["barcode"], D(u["trade_price"]), D(u["retail_price"])) for u in milk["units"]],
                         [("提", 6, "6901234567890", 18, 21), ("箱", 24, "", 68, D("79.9"))])
        self.assertEqual((got["蓝牙耳机", ""]["serialized"], got["散装瓜子", ""]["secondary_unit"]), (True, "公斤"))
        self.assertEqual(got["短袖", "M"]["attributes"], {"颜色": "红", "尺码": "M"})
        again = self.fails(s, "/products/import", raw)      # 同一个文件再导一次，一件也不多
        self.assertEqual([sum("已经有了" in b and b.startswith(f"第 {n} 行") for b in again) for n in range(2, 7)], [1] * 5)
        self.assertEqual(s.get("/products")["count"], 5)

    def test_import_products_lists_every_mistake(self):
        """新列的错误和页面保存时的规则一样，一次列全，整批不进。"""
        s = Shop()
        head = ("商品名称*", "基本单位*", "批次管理", "保质期天数", "串码管理", "副单位", "属性", "大单位", "换算倍数", "中单位", "中单位倍数", "中单位条码", "期初数量", "货位")
        rows = [
            (("没开批次", "盒", "", 180), "请先开启批次管理"),
            (("批次带期初", "盒", "是", "", "", "", "", "", "", "", "", "", 5), "期初库存单"),
            (("串码带期初", "个", "", "", "是", "", "", "", "", "", "", "", 5), "期初库存单"),
            (("乱填开关", "盒", "要"), "批次管理只能填是或否"),
            (("保质期太长", "盒", "是", 99999), "保质期天数"),
            (("保质期小数", "盒", "是", 1.5), "保质期天数"),
            (("属性没有值", "盒", "", "", "", "", "红色"), "属性"),
            (("属性重复", "盒", "", "", "", "", "颜色 红；颜色 蓝"), "颜色"),
            (("属性太多", "盒", "", "", "", "", "；".join(f"第{i}项 值" for i in range(11))), "属性最多"),
            (("单位重名", "盒", "", "", "", "", "", "箱", 24, "箱", 6), "单位的名字不能一样"),
            (("副单位重名", "盒", "", "", "", "箱", "", "箱", 24), "副数量单位"),
            (("只有条码", "盒", "", "", "", "", "", "", "", "", "", "69123"), "中单位"),
            (("没倍数", "盒", "", "", "", "", "", "", "", "提"), "中单位要填换算倍数"),
            (("货位太长", "盒", "", "", "", "", "", "", "", "", "", "", "", "长" * 81), "货位太长"),
        ]
        bad = self.fails(s, "/products/import", book(head, ("好的", "盒"), *(r for r, _ in rows)))
        for n, (row, words) in enumerate(rows, 3):
            mine = [b for b in bad if b.startswith(f"第 {n} 行 ")]
            self.assertEqual(len(mine), 1, (row, bad))
            self.assertIn(words, mine[0])
        s.put("/settings", dict(batch_enabled=False))
        self.assertIn("第 2 行 请先在经营参数开启批次管理", self.fails(s, "/products/import", book(head, ("牛奶", "盒", "是"))))
        self.assertEqual(s.get("/products")["count"], 0)

    def test_import_text_limits_never_crash(self):
        """每个文字列填得太长都要指出是哪一行，不能变成服务器出错。"""
        s = Shop()
        for path, must, cols in (("/products/import", {"商品名称*": "货"}, PRODUCT_COLS), ("/parties/import?kind=customer", {"名称*": "客户"}, PARTY_COLS)):
            for col in cols:
                head = [*must, col] if col not in must else [col, "备注"]
                many = [[f"{n}", "字" * n] if col not in must else ["字" * n, ""] for n in (11, 31, 41, 61, 81, 101, 201, 501)]
                with self.subTest(col=col):
                    self.assertRegex(self.fails(s, path, book(head, *many))[-1], "^第 9 行 ")

    def test_import_refuses_numbers_already_cut_by_excel(self):
        """Excel 的数字只有 15 位，超出的会变成 0。银行账号、编号这类要拦下来，存成文字的照常收。"""
        s = Shop()
        head = ("名称*", "电话", "银行账号")
        with self.assertRaisesRegex(Fail, "第 2 行“银行账号”超过 15 位.*文本"):
            s.call("POST", "/parties/import?kind=supplier", content=book(head, ("甲厂", 13800000000, 6222020200112233445)))
        s.call("POST", "/parties/import?kind=supplier", content=book(head, ("甲厂", 13800000000, "6222020200112233445")))
        got = s.get("/parties", kind="supplier", q="甲厂")["rows"][0]
        self.assertEqual((got["phone"], got["profile"]["bank_account"]), ("13800000000", "6222020200112233445"))
        for path, cols in (("/products/template", ("商品编号", "条码", "中单位条码")), ("/parties/template", ("电话", "银行账号", "税号"))):
            ws = load_workbook(io.BytesIO(s.get(path))).active
            for cell in ws[2]:
                if cell.value in cols:
                    self.assertEqual({ws.column_dimensions[cell.column_letter].number_format, ws.cell(3, cell.column).number_format}, {"@"}, cell.value)

    def test_import_parties_with_every_column(self):
        s = Shop()
        s.post("/salespeople", dict(name="小周"))
        head = ("名称*", "联系人", "电话", "分类", "等级", "业务员", "送货地址", "税号", "发票抬头", "开票地址", "开票电话", "开户行", "账户名称", "银行账号", "电子邮箱")
        raw = book(head, ("城东食堂", "刘师傅", "13900000000", "学校", "A 级", "小周", "城东路 8 号后门", "91330000MA0000000X", "城东食堂", "城东路 8 号", "0571-1", "农行城东支行", "城东食堂", "6222", "a@example.com"),
                   ("散户张三",))
        self.assertEqual(s.call("POST", "/parties/import?kind=customer", content=raw), {"count": 2})
        got = {r["name"]: r for r in s.get("/parties", kind="customer")["rows"]}
        one = got["城东食堂"]
        self.assertEqual(one["salesman_name"], "小周")
        self.assertEqual(one["profile"], {
            "group": "学校", "grade": "A 级", "addresses": [{"contact": "刘师傅", "phone": "13900000000", "address": "城东路 8 号后门", "default": True}],
            "tax_id": "91330000MA0000000X", "invoice_title": "城东食堂", "invoice_address": "城东路 8 号", "invoice_phone": "0571-1",
            "bank": "农行城东支行", "account_name": "城东食堂", "bank_account": "6222", "email": "a@example.com"})
        options = {(r["kind"], r["name"]) for r in s.get("/directory")["rows"]}
        self.assertLessEqual({("customer", "学校"), ("grade", "A 级")}, options)      # 列表上能按新分类筛选
        self.assertEqual([r["name"] for r in s.get("/parties", kind="customer", group="学校")["rows"]], ["城东食堂"])
        order = s.doc("sale_order", [(s.product("米"), 1, 5)], party=one["id"])
        self.assertEqual(s.get(f"/docs/{order}")["address"], "城东路 8 号后门")

    def test_import_parties_lists_every_mistake(self):
        s = Shop()
        s.post("/salespeople", dict(name="小周"))
        twin = s.staff("sales")
        rows("UPDATE member SET name='小周' WHERE account=$1", twin.account)
        head = ("名称*", "业务员", "等级", "欠款额度")
        bad = self.fails(s, "/parties/import?kind=customer", book(head, ("甲", "没有这人"), ("乙", "小周"), ("丙",)))
        self.assertEqual([b[:5] for b in bad], ["第 2 行", "第 3 行"])
        self.assertIn("没有叫“没有这人”的业务员", bad[0])
        self.assertIn("不止一个", bad[1])
        bad = self.fails(s, "/parties/import?kind=supplier", book(head, ("丁", "", "A 级")))
        self.assertEqual(bad, ["第 2 行 供应商不用填等级，请清空这一列"])
        clerk = s.staff("sales", perms=["customer.edit", "sale.view"])      # 没有改额度的权限，逐行指出，一个也不建
        bad = self.fails(clerk, "/parties/import?kind=customer", book(head, ("戊", "", "", 100), ("己",), ("庚", "", "", 200)))
        self.assertEqual(bad, ["第 2 行 你没有改欠款额度的权限", "第 4 行 你没有改欠款额度的权限"])
        self.assertEqual(s.get("/parties", kind="customer", q="己")["count"], 0)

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
            mark = next(c for r in wb.active.iter_rows() for c in r if SAMPLE in str(c.value))
            mark.value, out = mark.value.split("（")[0], io.BytesIO()        # 在示例上直接改成自己的，名称一改就算数
            wb.save(out)
            s.call("POST", path, content=out.getvalue())
        c = s.get("/parties", kind="customer", q="王记")["rows"][0]
        self.assertEqual((D(c["balance"]), D(c["credit_limit"]), c["level"]), (1200, 5000, "trade"))
        self.assertEqual(D(s.get("/stock")["qty"]), 240)
        check(self, s.id)

    def test_only_sample_rows_are_skipped(self):
        """备注里引用示例那句话的是正常数据，不能悄悄少导一行；以前的模板把整句写在备注里，照样跳过。"""
        s = Shop()
        quote = f"请删除“{SAMPLE}”提示"
        head = ("商品名称*", "基本单位*", "备注", "货位")
        raw = book(head, ("茶叶", "盒", quote, ""), ("牛奶", "盒", "", quote), ("农夫山泉", "瓶", SAMPLE, ""), (f"纯牛奶（{SAMPLE}）", "盒", "", ""))
        self.assertEqual(s.call("POST", "/products/import", content=raw), {"count": 2})
        self.assertCountEqual([p["name"] for p in s.get("/products")["rows"]], ["茶叶", "牛奶"])
        raw = book(("名称*", "备注", "地址"), ("王记", quote, ""), ("李记", "", quote), ("王记超市", SAMPLE, ""))
        self.assertEqual(s.call("POST", "/parties/import?kind=supplier", content=raw), {"count": 2})

    def test_template_without_optional_columns(self):
        """说明里让人把用不上的列整列删掉：删到只剩必填的，示例行仍然跳过，填上自己的照样能导。"""
        s = Shop()
        for path, sample in (("/products/import", "/products/template"), ("/parties/import?kind=customer", "/parties/template")):
            wb = load_workbook(io.BytesIO(s.get(sample)))
            ws = wb.active
            for i in range(ws.max_column, 0, -1):
                if not ws.cell(2, i).value.endswith("*"):
                    ws.delete_cols(i)
            for name, want in ((None, "没有数据"), ("自己的", None)):
                with self.subTest(path=path, name=name):
                    if name:
                        ws.cell(3, 1).value = name
                    out = io.BytesIO()
                    wb.save(out)
                    if want is None:
                        self.assertEqual(s.call("POST", path, content=out.getvalue())["count"], 1)
                        continue
                    with self.assertRaises(Fail) as e:
                        s.call("POST", path, content=out.getvalue())
                    self.assertIn(want, e.exception.body["error"])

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
