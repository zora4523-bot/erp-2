"""进销对比分析 W053：按商品展示当前库存（基本单位、仓库交集与权限隔离）及当前商品档案图片。"""
import asyncio
import datetime as dt
import io
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

import asyncpg
from openpyxl import load_workbook

from .support import DB, Client, D, Fail, Shop, check

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64

BASE_PRODUCT_HEAD = [
    "商品编号",
    "商品名称",
    "品牌",
    "规格",
    "基本单位",
    "销售单数",
    "销售原量",
    "销售退货量",
    "销售净量",
    "销售退货率(%)",
    "销售原单额",
    "销售退货额",
    "销售均价",
    "销售净额",
    "进货单数",
    "进货原量",
    "进货退货量",
    "进货净量",
    "进货退货率(%)",
    "进货原单额",
    "进货退货额",
    "进货均价",
    "进货净额",
    "销售成本",
    "销售毛利",
    "毛利率(%)",
]

METRIC_HEAD = BASE_PRODUCT_HEAD[5:]


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


def by_key(res: dict) -> dict:
    return {r["key"]: r for r in res["rows"]}


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def num_cell(val) -> D:
    assert val is not None, "预期数值单元格，实际为空"
    assert isinstance(val, (int, float)), f"预期数值类型，实际为 {type(val).__name__}: {val!r}"
    if isinstance(val, float):
        assert not (val == 0.0 and math.copysign(1.0, val) < 0), f"发现 -0.0: {val!r}"
    return D(str(val))


def parse_sheet(raw: bytes, group: str, expect_stock: bool):
    wb, ws, rows = read_book(raw)
    assert len(rows) >= 3, f"导出行数不足: {len(rows)}"
    note = rows[0][0]
    head = rows[1]
    if group == "product":
        want_head = [*BASE_PRODUCT_HEAD, "当前库存"] if expect_stock else BASE_PRODUCT_HEAD
    elif group == "day":
        want_head = ["日期", *METRIC_HEAD]
    else:
        want_head = ["月份", *METRIC_HEAD]
    assert head == want_head, f"表头不符：{head} != {want_head}"
    body = [dict(zip(head, r)) for r in rows[2:-1]]
    total = dict(zip(head, rows[-1]))
    return wb, ws, note, head, body, total


class CompareStockAndImage(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def upload(self, client: Client, raw: bytes = PNG) -> int:
        return client.call("POST", "/files", content=raw)["id"]

    def export_raw(self, client: Client, **params):
        clean = {k: v for k, v in params.items() if v is not None}
        r = client.http.get("/export/compare", params=clean)
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_current_stock_base_unit_multi_warehouse_returns_and_repeated_product(self):
        """多仓、同单重复商品、大单位换算、退货、期外库存变动及负库存均按当前基本单位库存准确展示，绝不放大成交额。"""
        s = Shop("进销对比库存主测")
        s.put("/settings", {"allow_negative": True})
        wh1, wh2, wh3 = s.wh, s.warehouse("分仓A"), s.warehouse("分仓B")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day3 = s.today

        p_multi = s.product(
            "矿泉水",
            code="00018",
            spec="550ml",
            brand="山泉",
            unit="瓶",
            units=[{"name": "箱", "factor": "12"}],
        )
        p_neg = s.product("=SUM(1,2)苏打水", code="00029", spec="330ml", brand="=1+1", unit="瓶")
        p_zero = s.product("无库存品", code="00037", spec="100g", brand="零食", unit="袋")
        cust, sup = s.party("customer", "连锁超市"), s.party("supplier", "总代理")

        # day1（查询期外前置库存）：p_multi 在三仓均有库存（wh1: 10, wh2: 20, wh3: 5），验证多仓库存行不放大 day2 交易额
        s.doc("stock_in", [(p_multi, 10, 2)], reason="opening", warehouse=wh1, date=day1)
        s.doc("stock_in", [(p_multi, 20, 2)], reason="opening", warehouse=wh2, date=day1)
        s.doc("stock_in", [(p_multi, 5, 2)], reason="opening", warehouse=wh3, date=day1)
        s.doc("stock_in", [(p_zero, 6, 3)], reason="opening", warehouse=wh1, date=day1)

        # day2（目标筛选期）：
        # p_multi 同单重复两行 + 大单位换算：wh1 进货 1 箱(12 瓶)@24 + 3 瓶@2 = 15 瓶、30 元；再在 wh2 进 5 瓶@2 = 10 元
        s.doc(
            "purchase",
            [
                {"product": p_multi, "unit": "箱", "qty": "1", "price": "24"},
                {"product": p_multi, "qty": "3", "price": "2"},
            ],
            party=sup,
            warehouse=wh1,
            date=day2,
        )
        s.doc("purchase", [(p_multi, 5, 2)], party=sup, warehouse=wh2, date=day2)
        # p_multi 进货退货 2 瓶（wh1），销售 10 瓶@5（wh1，同单两行 6+4），再销售退货 3 瓶（wh1）
        s.doc("purchase_return", [(p_multi, 2, 2)], party=sup, warehouse=wh1, date=day2)
        sale_multi = s.doc("sale", [(p_multi, 6, 5), (p_multi, 4, 5)], party=cust, warehouse=wh1, date=day2)
        s.doc(
            "sale_return",
            [{"product": p_multi, "qty": "3", "price": "5", "src_line": 1}],
            party=cust,
            warehouse=wh1,
            src=sale_multi,
            date=day2,
        )

        # p_neg：day2 仅在 wh1 销售 4 瓶@8（负库存 -4），不进货
        s.doc("sale", [(p_neg, 4, 8)], party=cust, warehouse=wh1, date=day2)
        # p_zero：day2 在 wh1 卖完期初 6 袋@6（库存归零 0），另在 wh2 进 4 袋后退 4 袋（仍为 0）
        s.doc("sale", [(p_zero, 6, 6)], party=cust, warehouse=wh1, date=day2)
        s.doc("purchase", [(p_zero, 4, 3)], party=sup, warehouse=wh2, date=day2)
        s.doc("purchase_return", [(p_zero, 4, 3)], party=sup, warehouse=wh2, date=day2)

        # day3（查询期之后发生的库存变动）：调拨、报损、盘点，验证报表显示“当前库存”而非 day2 期末库存或购销差
        # p_multi: day2 末各仓为 wh1=10+15-2-10+3=16, wh2=20+5=25, wh3=5 (合计 46)
        # day3: wh1 调拨 4 瓶到 wh2 -> wh1=12, wh2=29；wh3 报损 2 瓶 -> wh3=3；wh1 盘点成 15 (+3) -> 合计 15+29+3=47
        s.doc("transfer", [(p_multi, 4)], warehouse=wh1, to_warehouse=wh2, date=day3)
        s.doc("stock_out", [(p_multi, 2)], reason="loss", warehouse=wh3, date=day3)
        s.doc("count", [(p_multi, 15)], warehouse=wh1, date=day3)
        # p_neg: day3 在 wh2 进货 1 瓶，使 wh1=-4, wh2=1, 合计=-3
        s.doc("purchase", [(p_neg, 1, 2)], party=sup, warehouse=wh2, date=day3)

        # 校验账面真实当前库存
        self.assertEqual(s.stock(p_multi)[0], D("47"))
        self.assertEqual(s.stock(p_multi)[2], {wh1: D("15"), wh2: D("29"), wh3: D("3")})
        self.assertEqual(s.stock(p_neg)[0], D("-3"))
        self.assertEqual(s.stock(p_neg)[2], {wh1: D("-4"), wh2: D("1"), wh3: D("0")})
        self.assertEqual(s.stock(p_zero)[0], D("0"))

        # --- 查 day2 单日（按商品）：交易仅含 day2 且绝不被三仓库存行放大，库存为 day3 后的最新当前库存 ---
        res = s.get("/reports/compare", since=day2, until=day2, group="product")
        self.assertEqual(res["count"], 3)
        self.assertEqual(D(res["stock"]), D("44"))  # 47 + (-3) + 0
        rows = by_key(res)

        # p_multi 交易：进 20 退 2 净 18（净额 40-4=36），销 10 退 3 净 7（净额 50-15=35，成本 14，毛利 21）
        rm = rows[p_multi]
        self.assertEqual((rm["buy_docs"], rm["sale_docs"]), (2, 1))
        self.assertEqual((D(rm["buy_qty"]), D(rm["buy_return_qty"]), D(rm["buy_net_qty"])), (D("20"), D("2"), D("18")))
        self.assertEqual((D(rm["buy_gross_amount"]), D(rm["buy_return_amount"]), D(rm["buy_net_amount"])), (D("40"), D("4"), D("36")))
        self.assertEqual((D(rm["sale_qty"]), D(rm["sale_return_qty"]), D(rm["sale_net_qty"])), (D("10"), D("3"), D("7")))
        self.assertEqual((D(rm["sale_gross_amount"]), D(rm["sale_return_amount"]), D(rm["sale_net_amount"])), (D("50"), D("15"), D("35")))
        self.assertEqual((D(rm["sale_cost"]), D(rm["gross_profit"])), (D("14"), D("21")))
        self.assertEqual(D(rm["stock"]), D("47"))

        self.assertEqual(D(rows[p_neg]["stock"]), D("-3"))
        self.assertEqual(D(rows[p_zero]["stock"]), D("0"))

        # 按天、按月：保留旧行为，不虚构当前库存与图片，且 totals 与按商品完全一致
        res_day = s.get("/reports/compare", since=day2, until=day2, group="day")
        res_month = s.get("/reports/compare", since=day2, until=day2, group="month")
        self.assertEqual(res["totals"], res_day["totals"])
        self.assertEqual(res["totals"], res_month["totals"])
        for other_grp, other_res in (("day", res_day), ("month", res_month)):
            self.assertNotIn("stock", keys(other_res))
            self.assertNotIn("image", keys(other_res))
            resp_other = self.export_raw(s, since=day2, until=day2, group=other_grp)
            _, _, _, head_other, _, _ = parse_sheet(resp_other.content, other_grp, expect_stock=False)
            self.assertNotIn("当前库存", head_other)

        # 按单仓筛选：交易与当前库存同步过滤到所选仓
        r_wh1 = s.get("/reports/compare", since=day2, until=day2, warehouse=wh1, group="product")
        self.assertEqual(set(by_key(r_wh1)), {p_multi, p_neg, p_zero})
        self.assertEqual(D(by_key(r_wh1)[p_multi]["buy_qty"]), D("15"))
        self.assertEqual(D(by_key(r_wh1)[p_multi]["stock"]), D("15"))
        self.assertEqual(D(by_key(r_wh1)[p_neg]["stock"]), D("-4"))
        self.assertEqual(D(by_key(r_wh1)[p_zero]["stock"]), D("0"))
        self.assertEqual(D(r_wh1["stock"]), D("11"))  # 15 + (-4) + 0

        r_wh2 = s.get("/reports/compare", since=day2, until=day2, warehouse=wh2, group="product")
        self.assertEqual(set(by_key(r_wh2)), {p_multi, p_zero})
        self.assertEqual(D(by_key(r_wh2)[p_multi]["buy_qty"]), D("5"))
        self.assertEqual(D(by_key(r_wh2)[p_multi]["stock"]), D("29"))
        self.assertEqual(D(by_key(r_wh2)[p_zero]["stock"]), D("0"))
        self.assertEqual(D(r_wh2["stock"]), D("29"))

        # Excel 导出（按商品）：末尾加“当前库存”列，旧字段顺序和指标不变，前导零与防公式注入生效
        resp = self.export_raw(s, since=day2, until=day2, group="product")
        self.assertEqual(resp.headers["content-type"], XLSX_MIME)
        self.assertIn(f"filename*=UTF-8''{quote('进销对比分析')}.xlsx", resp.headers["content-disposition"])
        _, ws, note, head, body, total = parse_sheet(resp.content, "product", expect_stock=True)
        self.assertEqual(head[-1], "当前库存")
        self.assertIn("当前库存", note)
        self.assertEqual(len(body), 3)
        by_code = {r["商品编号"]: r for r in body}
        self.assertEqual(num_cell(by_code["00018"]["当前库存"]), D("47"))
        self.assertEqual(num_cell(by_code["00029"]["当前库存"]), D("-3"))
        self.assertEqual(num_cell(by_code["00037"]["当前库存"]), D("0"))
        self.assertEqual(num_cell(by_code["00018"]["销售净额"]), D("35"))
        self.assertEqual(num_cell(by_code["00018"]["销售成本"]), D("14"))
        self.assertEqual(num_cell(by_code["00018"]["销售毛利"]), D("21"))
        self.assertEqual(total["商品编号"], "合计（3 项）")
        self.assertEqual(num_cell(total["当前库存"]), D("44"))
        self.assertEqual(sum((num_cell(r["当前库存"]) for r in body), D(0)), num_cell(total["当前库存"]))

        # 前导零与等号开头文字类型校验
        code_cell = next(c for row in ws.iter_rows() for c in row if c.value == "00018")
        self.assertEqual(code_cell.data_type, "s")
        for formula_text in ("=SUM(1,2)苏打水", "=1+1"):
            fcell = next(c for row in ws.iter_rows() for c in row if c.value == formula_text)
            self.assertEqual(fcell.data_type, "s")

        # 单仓导出也与接口完全一致
        _, _, _, _, body_w1, tot_w1 = parse_sheet(
            self.export_raw(s, since=day2, until=day2, warehouse=wh1, group="product").content,
            "product",
            expect_stock=True,
        )
        self.assertEqual(num_cell(tot_w1["当前库存"]), D("11"))
        self.assertEqual({r["商品编号"]: num_cell(r["当前库存"]) for r in body_w1}, {"00018": D("15"), "00029": D("-4"), "00037": D("0")})
        check(self, s.id)

    def test_product_image_current_archive_and_no_image_in_export(self):
        """按商品带当前档案图片 p.image（随换图/删图更新），无图返回 None；Excel 不放图片或网址。"""
        s = Shop("进销对比图片测试")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)

        p_with = s.product("带图绿茶", code="IMG01", unit="瓶", image=img1)
        p_none = s.product("无图红茶", code="IMG02", unit="瓶")
        cust, sup = s.party("customer", "客户"), s.party("supplier", "供商")
        s.doc("purchase", [(p_with, 10, 3), (p_none, 8, 4)], party=sup, date=day1)
        s.doc("sale", [(p_with, 4, 6), (p_none, 2, 8)], party=cust, date=day1)

        # 初次查询：带图品返回 img1，无图品返回 None，图片可由 /files/{id} 读取
        r1 = s.get("/reports/compare", since=day1, until=day1, group="product")
        rows1 = by_key(r1)
        self.assertEqual(rows1[p_with]["image"], img1)
        self.assertIsNone(rows1[p_none]["image"])
        self.assertEqual(s.get(f"/files/{img1}"), PNG)

        # 换图后查历史日期仍返回最新档案图片 p.image
        s.put(f"/products/{p_with}", {"name": "带图绿茶", "code": "IMG01", "unit": "瓶", "image": img2})
        r2 = s.get("/reports/compare", since=day1, until=day1, group="product")
        self.assertEqual(by_key(r2)[p_with]["image"], img2)
        self.assertEqual(s.get(f"/files/{img2}"), JPG)

        # 删除商品图片后返回 None
        s.put(f"/products/{p_with}", {"name": "带图绿茶", "code": "IMG01", "unit": "瓶", "image": None})
        r3 = s.get("/reports/compare", since=day1, until=day1, group="product")
        self.assertIsNone(by_key(r3)[p_with]["image"])

        # 恢复 img1 并验证导出工作簿不包含任何图片对象、文件编号或文件网址
        s.put(f"/products/{p_with}", {"name": "带图绿茶", "code": "IMG01", "unit": "瓶", "image": img1})
        resp = self.export_raw(s, since=day1, until=day1, group="product")
        _, ws, _, head, body, _ = parse_sheet(resp.content, "product", expect_stock=True)
        self.assertEqual(getattr(ws, "_images", []), [])
        self.assertFalse(any("图片" in h or "网址" in h or "image" in h.lower() for h in head))
        all_text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
        self.assertNotIn("/files/", all_text)
        self.assertNotIn("http://", all_text)
        self.assertNotIn("https://", all_text)
        self.assertNotIn(str(img1), str(body))
        check(self, s.id)

    def test_no_stock_view_permission_omits_stock_completely(self):
        """有报表/销/进/成本权限但无 stock.view 时，允许查询与导出，但绝不返回库存字段、不假冒 0、不出库存列、不透汇总。"""
        s = Shop("无库存权限测试")
        wh1, wh2 = s.wh, s.warehouse("二仓")
        img = self.upload(s, PNG)
        p1 = s.product("测试可乐", code="NS01", unit="瓶", image=img)
        p2 = s.product("测试雪碧", code="NS02", unit="瓶")
        cust, sup = s.party("customer"), s.party("supplier")
        s.doc("purchase", [(p1, 25, 3)], party=sup, warehouse=wh1)
        s.doc("sale", [(p1, 5, 8)], party=cust, warehouse=wh1)
        s.doc("purchase", [(p2, 40, 4)], party=sup, warehouse=wh2)
        s.doc("sale", [(p2, 10, 9)], party=cust, warehouse=wh2)
        day = {"since": s.today, "until": s.today}

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        boss_res = s.get("/reports/compare", group="product", **day)
        self.assertEqual(D(boss_res["stock"]), D("50"))  # 20 + 30

        # 1. 全仓但无 stock.view 的账号：能看进销对比和商品图片，绝无任何 stock 字段或“当前库存”列
        no_stock = s.staff("finance", perms=["report.view", "sale.view", "buy.view"], see_cost=True, own_only=False)
        for grp in ("product", "day", "month"):
            r = no_stock.get("/reports/compare", group=grp, **day)
            self.assertEqual(r["totals"], boss_res["totals"])
            self.assertNotIn("stock", keys(r))
            if grp == "product":
                self.assertEqual(by_key(r)[p1]["image"], img)
                self.assertIsNone(by_key(r)[p2]["image"])
            resp = self.export_raw(no_stock, group=grp, **day)
            _, _, note, head, body, total = parse_sheet(resp.content, grp, expect_stock=False)
            self.assertNotIn("当前库存", head)
            self.assertNotIn("当前库存", note)
            self.assertEqual(len(body), len(r["rows"]))
            self.assertEqual(num_cell(total["销售净额"]), D(boss_res["totals"]["sale_net_amount"]))
        disable(no_stock, "finance")

        # 2. 限仓且无 stock.view：只看到主仓进销，仍绝无任何 stock 字段或列
        wh1_no_stock = s.staff(
            "finance",
            perms=["report.view", "sale.view", "buy.view"],
            see_cost=True,
            own_only=False,
            warehouses=[wh1],
        )
        r_w1 = wh1_no_stock.get("/reports/compare", group="product", **day)
        self.assertEqual(list(by_key(r_w1)), [p1])
        self.assertNotIn("stock", keys(r_w1))
        _, _, note_w1, head_w1, body_w1, _ = parse_sheet(
            self.export_raw(wh1_no_stock, group="product", **day).content,
            "product",
            expect_stock=False,
        )
        self.assertNotIn("当前库存", head_w1)
        self.assertNotIn("当前库存", note_w1)
        self.assertEqual([r["商品编号"] for r in body_w1], ["NS01"])
        # 选定越权仓库 wh2 返回空，绝不泄露 wh2 金额或仓名
        r_forbid = wh1_no_stock.get("/reports/compare", group="product", warehouse=wh2, **day)
        self.assertEqual((r_forbid["count"], r_forbid["rows"], D(r_forbid["totals"]["sale_net_amount"])), (0, [], D("0")))
        self.assertNotIn("stock", keys(r_forbid))
        disable(wh1_no_stock, "finance")

        # 3. 有 stock.view 但缺成本/报表/销/进权限仍被 403 拒绝（含直接调用 export_compare）
        for role, kw, words in (
            ("manager", {}, "成本和利润"),
            ("sales", {"perms": ["report.view", "sale.view", "buy.view", "stock.view"], "see_cost": False, "own_only": False}, "成本和利润"),
            ("sales", {"perms": ["sale.view", "buy.view", "stock.view"], "see_cost": True, "own_only": False}, "查看报表"),
            ("sales", {"perms": ["report.view", "buy.view", "stock.view"], "see_cost": True, "own_only": False}, "查看销售单"),
            ("sales", {"perms": ["report.view", "sale.view", "stock.view"], "see_cost": True, "own_only": False}, "查看进货单"),
        ):
            who = s.staff(role, **kw)
            self.refused(403, words, who.get, "/reports/compare", **day)
            self.refused(403, words, self.export_raw, who, **day)
            disable(who, role)

        from erp.db import Work
        from erp.rules import Stop
        from erp.trade_compare import export_compare

        today_d = dt.date.fromisoformat(s.today)
        fake_w = Work(
            SimpleNamespace(),
            s.id,
            999,
            {"role": "sales", "perms": ["report.view", "sale.view", "buy.view", "stock.view"], "see_cost": False, "own_only": False, "warehouses": None, "today": today_d, "settings": {}},
        )
        with self.assertRaises(Stop) as ctx:
            asyncio.run(export_compare(fake_w, since=today_d, until=today_d))
        self.assertEqual(ctx.exception.status, 403)
        self.assertIn("成本和利润", ctx.exception.message)
        check(self, s.id)

    def test_warehouse_scope_and_split_stock_warehouses(self):
        """限仓与空仓库列表、order_report 风格异仓 stock_warehouses 交集控制，选范围外仓库不透露金额或库存。"""
        from erp import db, trade_compare

        s = Shop("限仓与异仓库存")
        wh1, wh2 = s.wh, s.warehouse("分仓")
        p1, p2 = s.product("共用商品", code="SH01"), s.product("分仓商品", code="SH02")
        cust, sup = s.party("customer"), s.party("supplier")

        # p1 在主仓进 15 卖 3（当前库存 12），在分仓进 40 卖 5（当前库存 35）；p2 仅在分仓进 20 卖 4（当前库存 16）
        s.doc("purchase", [(p1, 15, 3)], party=sup, warehouse=wh1)
        s.doc("sale", [(p1, 3, 10)], party=cust, warehouse=wh1)
        s.doc("purchase", [(p1, 40, 3), (p2, 20, 4)], party=sup, warehouse=wh2)
        s.doc("sale", [(p1, 5, 10), (p2, 4, 12)], party=cust, warehouse=wh2)
        day = {"since": s.today, "until": s.today}
        today_d = dt.date.fromisoformat(s.today)

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1. HTTP 限主仓（含 stock.view）：只看主仓交易与主仓库存（12），不混入分仓库存（35）
        wh1_user = s.staff("finance", warehouses=[wh1])
        r1 = wh1_user.get("/reports/compare", group="product", **day)
        self.assertEqual(list(by_key(r1)), [p1])
        self.assertEqual((D(r1["totals"]["sale_net_amount"]), D(by_key(r1)[p1]["stock"]), D(r1["stock"])), (D("30"), D("12"), D("12")))
        _, _, _, _, b1, t1 = parse_sheet(self.export_raw(wh1_user, group="product", **day).content, "product", expect_stock=True)
        self.assertEqual(([r["商品编号"] for r in b1], num_cell(b1[0]["当前库存"]), num_cell(t1["当前库存"])), (["SH01"], D("12"), D("12")))

        # 选定范围外仓库 wh2：返回空且隐藏库存列，导出不泄露分仓名称、金额和库存
        r_out = wh1_user.get("/reports/compare", group="product", warehouse=wh2, **day)
        self.assertEqual((r_out["count"], r_out["rows"], D(r_out["totals"]["sale_net_amount"])), (0, [], D("0")))
        self.assertNotIn("stock", keys(r_out))
        _, _, note_out, _, b_out, t_out = parse_sheet(
            self.export_raw(wh1_user, group="product", warehouse=wh2, **day).content,
            "product",
            expect_stock=False,
        )
        self.assertEqual((b_out, num_cell(t_out["销售净额"])), ([], D("0")))
        self.assertNotIn("当前库存", t_out)
        self.assertNotIn("分仓", note_out)
        disable(wh1_user, "finance")

        # 2. HTTP 空仓库列表 []：与 None 严格区分，返回 0 行 0 金额且隐藏库存列
        empty_wh = s.staff("finance", warehouses=[])
        r_empty = empty_wh.get("/reports/compare", group="product", **day)
        self.assertEqual((r_empty["count"], r_empty["rows"], D(r_empty["totals"]["sale_net_amount"])), (0, [], D("0")))
        self.assertNotIn("stock", keys(r_empty))
        disable(empty_wh, "finance")

        # 3. 异仓 stock_warehouses（与 order_report.py 一致）
        async def run_split():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            await db._prepare(conn)
            try:
                async with conn.transaction():
                    me = dict(await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account))
                    w = db.Work(conn, s.id, s.account, me)

                    # 交易限主仓 [wh1]，库存限分仓 [wh2]：不选仓时按分仓显示库存 35；选主仓时交集为空时不展示未授权库存
                    w.warehouses = [wh1]
                    w.stock_warehouses = [wh2]
                    res_a = await trade_compare.compare(w, since=today_d, until=today_d, group="product")
                    self.assertEqual((res_a["count"], res_a["totals"]["sale_net_amount"], res_a["rows"][0]["stock"], res_a["stock"]), (1, D("30"), D("35"), D("35")))
                    exp_a = await trade_compare.export_compare(w, since=today_d, until=today_d, group="product")
                    _, _, _, _, ba, ta = parse_sheet(exp_a.body, "product", expect_stock=True)
                    self.assertEqual((len(ba), num_cell(ba[0]["当前库存"]), num_cell(ta["当前库存"])), (1, D("35"), D("35")))

                    res_a_wh1 = await trade_compare.compare(w, since=today_d, until=today_d, warehouse=wh1, group="product")
                    self.assertEqual((res_a_wh1["count"], res_a_wh1["totals"]["sale_net_amount"]), (1, D("30")))
                    self.assertNotIn("stock", keys(res_a_wh1))
                    exp_only_trade = await trade_compare.export_compare(w, since=today_d, until=today_d, warehouse=wh1)
                    parse_sheet(exp_only_trade.body, "product", expect_stock=False)

                    # 交易限主仓 [wh1]，库存限空列表 [] -> 库存列须隐藏，绝不能退回全部仓库（47）
                    w.stock_warehouses = []
                    res_b = await trade_compare.compare(w, since=today_d, until=today_d, group="product")
                    self.assertEqual(res_b["count"], 1)
                    self.assertNotIn("stock", keys(res_b))
                    exp_b = await trade_compare.export_compare(w, since=today_d, until=today_d, group="product")
                    parse_sheet(exp_b.body, "product", expect_stock=False)

                    # 交易限主仓 [wh1]，库存不限 None -> 交易只算主仓 30，库存为两仓之和 12+35=47
                    w.stock_warehouses = None
                    res_c = await trade_compare.compare(w, since=today_d, until=today_d, group="product")
                    self.assertEqual((res_c["count"], res_c["totals"]["sale_net_amount"], res_c["rows"][0]["stock"], res_c["stock"]), (1, D("30"), D("47"), D("47")))

                    # 交易限空列表 []，库存不限 None -> 0 项 0 金额，不展示库存
                    w.warehouses = []
                    w.stock_warehouses = None
                    res_d = await trade_compare.compare(w, since=today_d, until=today_d, group="product")
                    self.assertEqual((res_d["count"], res_d["rows"]), (0, []))
                    self.assertNotIn("stock", keys(res_d))

                    # 无 stock.view 时直接调用 compare / export_compare 绝不返回库存字段和列
                    w.full = False
                    w.perms = {"report.view", "sale.view", "buy.view"}
                    w.warehouses = [wh1]
                    w.stock_warehouses = [wh1]
                    res_ns = await trade_compare.compare(w, since=today_d, until=today_d, group="product")
                    self.assertNotIn("stock", keys(res_ns))
                    exp_ns = await trade_compare.export_compare(w, since=today_d, until=today_d, group="product")
                    _, _, note_ns, head_ns, _, _ = parse_sheet(exp_ns.body, "product", expect_stock=False)
                    self.assertNotIn("当前库存", head_ns)
                    self.assertNotIn("当前库存", note_ns)
            finally:
                await conn.close()

        asyncio.run(run_split())
        check(self, s.id)

    def test_pagination_full_export_and_trial_balance_consistency(self):
        """分页试算一致、全页导出取齐（非仅当前页）、小数库存、空期间与超限拒绝。"""
        import erp.trade_compare as tc

        s = Shop("分页试算与全页导出")
        s.put("/settings", {"allow_negative": True})
        wh1, wh2 = s.wh, s.warehouse("二仓")
        cust, sup = s.party("customer"), s.party("supplier")
        prods = [s.product(f"测试品{i}", code=f"000{i}", unit="斤") for i in range(1, 6)]

        # 造 5 种商品：含多仓、小数数量、负库存、零库存、退货
        s.doc("purchase", [(prods[0], "12.5", 4), (prods[1], 10, 5), (prods[2], 8, 6)], party=sup, warehouse=wh1)
        s.doc("purchase", [(prods[0], "3.25", 4), (prods[3], 6, 7)], party=sup, warehouse=wh2)
        s.doc("sale", [(prods[0], "2.5", 10), (prods[1], 10, 9), (prods[2], 3, 12), (prods[3], 1, 14), (prods[4], 2, 8)], party=cust, warehouse=wh1)
        s.doc("sale_return", [(prods[2], 1, 12)], party=cust, warehouse=wh1)

        # 预期当前库存：p0=12.5+3.25-2.5=13.25，p1=0，p2=8-3+1=6，p3=6-1=5，p4=-2；总计=22.25
        expected_stocks = {p: s.stock(p)[0] for p in prods}
        self.assertEqual(expected_stocks, {prods[0]: D("13.25"), prods[1]: D("0"), prods[2]: D("6"), prods[3]: D("5"), prods[4]: D("-2")})
        expected_total_stock = sum(expected_stocks.values(), D(0))

        all_res = s.get("/reports/compare", since=s.today, until=s.today, group="product", page=1, size=50)
        p1 = s.get("/reports/compare", since=s.today, until=s.today, group="product", page=1, size=2)
        p2 = s.get("/reports/compare", since=s.today, until=s.today, group="product", page=2, size=2)
        p3 = s.get("/reports/compare", since=s.today, until=s.today, group="product", page=3, size=2)
        p4 = s.get("/reports/compare", since=s.today, until=s.today, group="product", page=4, size=2)

        self.assertEqual((len(p1["rows"]), len(p2["rows"]), len(p3["rows"]), len(p4["rows"])), (2, 2, 1, 0))
        merged = [*p1["rows"], *p2["rows"], *p3["rows"]]
        self.assertEqual([r["key"] for r in merged], [r["key"] for r in all_res["rows"]])
        for pg in (p1, p2, p3, p4):
            self.assertEqual(pg["count"], 5)
            self.assertEqual(pg["totals"], all_res["totals"])
            self.assertEqual(D(pg["stock"]), expected_total_stock)

        # 逐行试算与汇总一致
        for r in merged:
            self.assertEqual(D(r["stock"]), expected_stocks[r["key"]])
        self.assertEqual(sum((D(r["stock"]) for r in merged), D(0)), D(all_res["stock"]))

        # 全页导出（分页大小强设 2）：5 条全部按接口顺序导出，不遗漏不重复
        with patch.object(tc, "EXPORT_PAGE_SIZE", 2):
            resp = self.export_raw(s, since=s.today, until=s.today, group="product")
            _, _, _, _, body, total = parse_sheet(resp.content, "product", expect_stock=True)
            self.assertEqual([r["商品编号"] for r in body], [r["code"] for r in all_res["rows"]])
            for srow, arow in zip(body, all_res["rows"]):
                self.assertEqual(num_cell(srow["当前库存"]), D(arow["stock"]))
            self.assertEqual(num_cell(total["当前库存"]), expected_total_stock)

        # 超限拒绝 413（不可静默删行）
        with patch.object(tc, "EXPORT_LIMIT", 3):
            self.refused(413, "最多导出 3 条", self.export_raw, s, since=s.today, until=s.today, group="product")

        # 空期间：0 数据行 + 合计（0 项），库存为 0
        empty_res = s.get("/reports/compare", since="2020-01-01", until="2020-01-31", group="product")
        self.assertEqual((empty_res["count"], empty_res["rows"], D(empty_res["stock"])), (0, [], D("0")))
        _, _, _, _, empty_body, empty_total = parse_sheet(
            self.export_raw(s, since="2020-01-01", until="2020-01-31", group="product").content,
            "product",
            expect_stock=True,
        )
        self.assertEqual((empty_body, empty_total["商品编号"], num_cell(empty_total["当前库存"])), ([], "合计（0 项）", D("0")))
        check(self, s.id)

    def test_cross_company_isolation_stock_and_images(self):
        """跨企业隔离：并发查询与导出互不串库存与图片；传别家仓库 ID 返回空；兼职切换企业严格隔离。"""
        a, b = Shop("甲库存企业"), Shop("乙库存企业")
        img_a = self.upload(a, PNG)
        img_b = self.upload(b, JPG)
        pa = a.product("同名商品", code="CC001", image=img_a)
        pb = b.product("同名商品", code="CC001", image=img_b)

        a.doc("purchase", [(pa, 15, 3)], party=a.party("supplier"))
        a.doc("sale", [(pa, 3, 9)], party=a.party("customer"))  # 甲库存 12
        b.doc("purchase", [(pb, 100, 4)], party=b.party("supplier"))
        b.doc("sale", [(pb, 12, 10)], party=b.party("customer"))  # 乙库存 88

        # 跨企业图片接口隔离
        self.refused(404, "图片不存在", a.get, f"/files/{img_b}")
        self.refused(404, "图片不存在", b.get, f"/files/{img_a}")

        # 并发查询与导出互不串数
        with ThreadPoolExecutor(4) as pool:
            q_futs = [pool.submit(who.get, "/reports/compare", since=who.today, until=who.today, group="product") for who in (a, b, a, b)]
            e_futs = [pool.submit(self.export_raw, who, since=who.today, until=who.today, group="product") for who in (a, b, a, b)]
            q_got = [f.result() for f in q_futs]
            e_got = [f.result().content for f in e_futs]

        for res, want_id, want_img, want_stock in (
            (q_got[0], pa, img_a, D("12")),
            (q_got[1], pb, img_b, D("88")),
            (q_got[2], pa, img_a, D("12")),
            (q_got[3], pb, img_b, D("88")),
        ):
            self.assertEqual([r["key"] for r in res["rows"]], [want_id])
            self.assertEqual(res["rows"][0]["image"], want_img)
            self.assertEqual((D(res["rows"][0]["stock"]), D(res["stock"])), (want_stock, want_stock))

        for raw, want_stock in ((e_got[0], D("12")), (e_got[1], D("88")), (e_got[2], D("12")), (e_got[3], D("88"))):
            _, _, _, _, body, total = parse_sheet(raw, "product", expect_stock=True)
            self.assertEqual((len(body), num_cell(body[0]["当前库存"]), num_cell(total["当前库存"])), (1, want_stock, want_stock))

        # 甲公司传入乙公司仓库 ID：查不到数据，不泄露乙公司金额、库存或仓名
        leak = a.get("/reports/compare", since=a.today, until=a.today, warehouse=b.wh, group="product")
        self.assertEqual((leak["count"], leak["rows"], D(leak["totals"]["sale_net_amount"])), (0, [], D("0")))
        self.assertNotIn("stock", keys(leak))
        _, _, leak_note, _, leak_body, leak_tot = parse_sheet(
            self.export_raw(a, since=a.today, until=a.today, warehouse=b.wh, group="product").content,
            "product",
            expect_stock=False,
        )
        self.assertEqual(leak_body, [])
        self.assertNotIn("当前库存", leak_tot)
        self.assertNotIn("乙库存企业", leak_note)

        # 兼职财务在两家企业之间切换，库存与图片严格隔离
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        fa = fin.get("/reports/compare", since=a.today, until=a.today, group="product")
        self.assertEqual((fa["rows"][0]["image"], D(fa["rows"][0]["stock"]), D(fa["stock"])), (img_a, D("12"), D("12")))
        _, _, _, _, b_fa, t_fa = parse_sheet(self.export_raw(fin, since=a.today, until=a.today, group="product").content, "product", expect_stock=True)
        self.assertEqual((num_cell(b_fa[0]["当前库存"]), num_cell(t_fa["当前库存"])), (D("12"), D("12")))

        fin.post("/choose", {"company": b.id})
        fb = fin.get("/reports/compare", since=b.today, until=b.today, group="product")
        self.assertEqual((fb["rows"][0]["image"], D(fb["rows"][0]["stock"]), D(fb["stock"])), (img_b, D("88"), D("88")))
        _, _, _, _, b_fb, t_fb = parse_sheet(self.export_raw(fin, since=b.today, until=b.today, group="product").content, "product", expect_stock=True)
        self.assertEqual((num_cell(b_fb[0]["当前库存"]), num_cell(t_fb["当前库存"])), (D("88"), D("88")))

        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
