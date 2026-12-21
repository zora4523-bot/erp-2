"""X08 销售分析按天补充（开单/退货笔数、开单金额、实际优惠、期间经营概览）与 Excel 导出测试。"""
import datetime as dt
import io
import math
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check, rows

from erp import sales_activity  # noqa: E402
from erp.main import app  # noqa: E402

SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def all_keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in all_keys(v)}
    return {k for v in x for k in all_keys(v)} if isinstance(x, list) else set()


def shift(day_iso: str, delta: int) -> str:
    return (dt.date.fromisoformat(day_iso) + dt.timedelta(days=delta)).isoformat()


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    return wb, ws, [list(r) for r in ws.iter_rows(values_only=True)]


def num_cell(val) -> D:
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


class SalesActivityTest(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        r = client.http.get("/export/sales-activity", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_sales_retail_returns_void_discounts_and_dedup(self):
        """日常销售、零售收银与分次退货、行折扣与整单优惠分摊、运费不误扣、撤销作废剔除及去重计单。"""
        s = Shop("销售趋势主测")
        day1, day2 = shift(s.today, -1), s.today
        cat_a = s.post("/categories", {"name": "饮料"})["id"]
        cat_b = s.post("/categories", {"name": "零食"})["id"]
        p1 = s.product("可乐", code="KL01", category=cat_a, buy_price="3", trade_price="10", retail_price="3.33")
        p2 = s.product("薯片", code="SP02", category=cat_b, buy_price="2", trade_price="4")
        cust, sup = s.party("customer", "王记超市"), s.party("supplier", "总代理")
        s.doc("purchase", [(p1, 100, 3), (p2, 100, 2)], party=sup, date=day1)

        # day1 单1（多行跨分类 + 行折 + 整单优惠 + 运费）：
        # p1: 10@10 rate=80 -> amount=80, net=72, 行折=20, 整单优惠分摊=4+8=12 -> 优惠32
        # p2: 5@4 rate=100 -> amount=20, net=18, 行折=0, 整单优惠分摊=1+2=3 -> 优惠3
        sale1 = s.doc(
            "sale",
            [{"product": p1, "qty": "10", "price": "10", "rate": "80"}, {"product": p2, "qty": "5", "price": "4"}],
            party=cust, discount="15", fee="5", date=day1,
        )
        # day1 单2（仅运费无优惠，不能算出负优惠；含两行同商品验证去重计1单）
        s.doc("sale", [(p2, 2, 4), (p2, 3, 4)], party=cust, fee="8", date=day1)
        # day1 退货1（按原单退 p1 2瓶：line折4 + 整单优惠2.4 = 6.4，net=13.6）
        s.doc(
            "sale_return",
            [{"product": p1, "qty": "2", "price": "10", "rate": "80", "src_line": 1}],
            party=cust, src=sale1, discount="2.4", date=day1,
        )
        # day2：零售收银 3@3.33 discount=0.01 paid=9.98 + 三次分退清零；其中一次退货先作废再补退
        rt = s.post("/retail/checkout", {
            "key": uuid.uuid4().hex, "type": "sale", "party": cust, "warehouse": s.wh, "date": day2,
            "lines": [{"product": p1, "qty": "3", "price": "3.33"}], "discount": "0.01", "paid": "9.98",
            "paid_fund": s.funds["现金"],
        })
        last_ret = None
        for _ in range(3):
            ret_body = {"key": uuid.uuid4().hex, "src": rt["id"], "lines": [{"src_line": 1, "qty": "1"}], "paid_fund": s.funds["现金"]}
            last_ret = s.post("/retail/return", ret_body)
        # 作废第3笔零售退货后再重退，作废单不得计入笔数和金额
        s.act(last_ret["id"], "void")
        s.post("/retail/return", {"key": uuid.uuid4().hex, "src": rt["id"], "lines": [{"src_line": 1, "qty": "1"}], "paid_fund": s.funds["现金"]})

        # 草稿、反审核、作废、销售订单均不计入
        s.doc("sale", [(p1, 5, 10)], party=cust, discount="5", date=day2, approve=False)
        unapp = s.doc("sale", [(p1, 4, 10)], party=cust, discount="4", date=day2)
        s.act(unapp, "unapprove")
        voided = s.doc("sale", [(p1, 3, 10)], party=cust, discount="3", date=day2)
        s.act(voided, "void")
        s.doc("sale_order", [(p1, 6, 10)], party=cust, discount="2", date=day2)

        res = s.get("/reports/sales-activity", since=day1, until=day2, group="product", sort="profit")
        self.assertEqual(res["count"], 2)
        self.assertEqual([r["date"] for r in res["rows"]], [day2, day1])
        by_day = {r["date"]: r for r in res["rows"]}

        # day1: sale_docs=2(去重), return_docs=1, sale_amount=90+28=118, return_amount=13.6, net=104.4, discount=35-6.4=28.6
        d1 = by_day[day1]
        self.assertEqual((d1["sale_docs"], d1["return_docs"]), (2, 1))
        self.assertEqual((D(d1["sale_amount"]), D(d1["return_amount"]), D(d1["net_amount"])), (D("118"), D("13.6"), D("104.4")))
        self.assertEqual((D(d1["sale_discount"]), D(d1["return_discount"]), D(d1["discount"])), (D("35"), D("6.4"), D("28.6")))
        # day2: 零售 1 笔卖 9.98 + 3 笔分次退共 9.98 -> 净额 0、实际优惠 0
        d2 = by_day[day2]
        self.assertEqual((d2["sale_docs"], d2["return_docs"]), (1, 3))
        self.assertEqual((D(d2["sale_amount"]), D(d2["return_amount"]), D(d2["net_amount"])), (D("9.98"), D("9.98"), D("0")))
        self.assertEqual((D(d2["sale_discount"]), D(d2["return_discount"]), D(d2["discount"])), (D("0.01"), D("0.01"), D("0")))
        # 总计核对并与 /reports/sales?group=day 对齐
        self.assertEqual((res["sale_docs"], res["return_docs"]), (3, 4))
        self.assertEqual((D(res["sale_amount"]), D(res["return_amount"]), D(res["net_amount"]), D(res["discount"])), (D("127.98"), D("23.58"), D("104.4"), D("28.6")))
        ref = s.get("/reports/sales", since=day1, until=day2, group="day")
        self.assertEqual((D(res["net_amount"]), D(res["return_amount"]), D(res["qty"]), D(res["cost"]), D(res["profit"])),
                         (D(ref["amount"]), D(ref["returned"]), D(ref["qty"]), D(ref["cost"]), D(ref["profit"])))
        # 按分类过滤验证行分摊与去重：cat_a 只含 sale1 的 p1(72, 优惠32) + ret1(13.6, 优惠6.4) + 零售全退
        only_a = s.get("/reports/sales-activity", since=day1, until=day2, category=cat_a)
        self.assertEqual((only_a["sale_docs"], only_a["return_docs"]), (2, 4))
        self.assertEqual((D(only_a["sale_amount"]), D(only_a["net_amount"]), D(only_a["discount"])), (D("81.98"), D("58.4"), D("25.6")))
        self.assertEqual(D(only_a["fee"]), D("4"))
        self.assertEqual(D(res["sale_fee"]), D("13"))
        self.assertIsNone(only_a["overview"])
        # 按 cat_b 只含 sale1 的 p2(18, 优惠3) + sale2(28, 优惠0)
        only_b = s.get("/reports/sales-activity", since=day1, until=day2, category=cat_b)
        self.assertEqual((only_b["sale_docs"], only_b["return_docs"]), (2, 0))
        self.assertEqual((D(only_b["sale_amount"]), D(only_b["discount"])), (D("46"), D("3")))
        check(self, s.id)

    def test_fee_discount_cents_match_whole_document_even_after_filter(self):
        s = Shop("逐分核算")
        products = [s.product("茶" + str(i), trade_price="10") for i in range(3)]
        s.doc("purchase", [(p, 10, 1) for p in products], party=s.party("supplier"))
        c = s.party()
        for discount, fee in (("0.01", "0.02"), ("0.02", "0.01"), ("0.01", "0.01")):
            s.doc("sale", [(p, 1, 10) for p in products], party=c, discount=discount, fee=fee)
        day = dict(since=s.today, until=s.today)
        all_rows = s.get("/reports/sales-activity", **day)
        parts = [s.get("/reports/sales-activity", product=p, **day) for p in products]
        for field in ("sale_fee", "sale_discount", "fee", "discount"):
            self.assertEqual(sum(D(p[field]) for p in parts), D("0.04"))
            self.assertEqual(D(all_rows[field]), D("0.04"))
        for part in parts:
            self.assertEqual(D(part["net_amount"]), D(30) - D(part["discount"]) + D(part["fee"]))
        _, _, book = read_book(self.export_raw(s, **day).content)
        self.assertEqual([num_cell(n) for n in book[-1][-3:]], [D("0.04"), D(0), D("0.04")])
        check(self, s.id)

    def test_pagination_filters_export_workbook_and_limit(self):
        """分页与全期合计一致、筛选导出全量工作簿、公式注入防护、OpenAPI 声明、超限拒绝与空期校验。"""
        s = Shop("导出与分页测试")
        s.put("/settings", {"print_title": "=1+1商贸"})
        wh2 = s.warehouse("分仓")
        cat = s.post("/categories", {"name": "饮品"})["id"]
        p1 = s.product("矿泉水", code="00101", category=cat, buy_price="2", trade_price="10")
        p2 = s.product("=1+1", code="00102", buy_price="3", trade_price="10")
        c1, c2, sup = s.party("customer", "甲店"), s.party("customer", "乙店"), s.party("supplier", "大厂")
        alice = s.staff("sales", name="小王", perms=["sale.view", "sale.edit", "stock.view"], own_only=False)
        days = [shift(s.today, -i) for i in range(4, -1, -1)]
        s.doc("purchase", [(p1, 100, 2), (p2, 100, 3)], party=sup, date=days[0])
        s.doc("transfer", [(p2, 40)], to_warehouse=wh2, date=days[0])

        # 5 天各开销售单（含第 1 天 3 等分整单优惠检验无尾差）
        s.doc("sale", [(p1, 1, 10), (p1, 1, 10), (p1, 1, 10)], party=c1, discount="10", salesman=alice.account, date=days[0])
        s.doc("sale", [(p1, 2, 10)], party=c1, discount="2", salesman=alice.account, date=days[1])
        s.doc("sale", [(p2, 3, 10)], party=c2, warehouse=wh2, discount="3", date=days[2])
        s.doc("sale", [(p1, 4, 10)], party=c1, date=days[3])
        s.doc("sale", [(p2, 1, 10)], party=c2, warehouse=wh2, date=days[4])
        s.doc("sale_return", [(p1, 1, 10)], party=c1, salesman=alice.account, date=days[4])

        # 分页查询（size=2 共 3 页）
        pages = [s.get("/reports/sales-activity", since=days[0], until=days[-1], page=i, size=2) for i in (1, 2, 3)]
        self.assertEqual([len(x["rows"]) for x in pages], [2, 2, 1])
        all_rows = [r for x in pages for r in x["rows"]]
        self.assertEqual([r["date"] for r in all_rows], list(reversed(days)))
        for pg in pages:
            self.assertEqual(pg["count"], 5)
            self.assertEqual((pg["sale_docs"], pg["return_docs"], D(pg["discount"])), (5, 1, D("15")))

        # 完整导出（必须导齐 5 天 + 合计，不止一页）
        resp = self.export_raw(s, since=days[0], until=days[-1])
        self.assertEqual(resp.headers["content-type"], sales_activity.XLSX)
        self.assertIn(f"filename*=UTF-8''{quote('销售经营按天明细')}.xlsx", resp.headers["content-disposition"])
        _, ws, sheet = read_book(resp.content)
        self.assertEqual(ws.title, "销售经营按天明细")
        self.assertIn("=1+1商贸", sheet[0][0])
        self.assertFalse(str(sheet[0][0]).startswith("="))
        self.assertIn("期间经营概览", sheet[0][0])
        self.assertEqual(sheet[1], ["日期", "销售笔数", "退货笔数", "数量", "销售开单金额", "退货金额", "净销售额", "实际优惠", "成本", "毛利", "销售其他费用", "退货其他费用", "净其他费用"])
        self.assertEqual(len(sheet), 2 + 5 + 1)
        self.assertEqual([r[0] for r in sheet[2:-1]], list(reversed(days)))
        # 核对合计行单元格
        tot_row = sheet[-1]
        self.assertEqual(tot_row[0], "合计")
        self.assertEqual((tot_row[1], tot_row[2]), (5, 1))
        self.assertEqual((num_cell(tot_row[4]), num_cell(tot_row[5]), num_cell(tot_row[6]), num_cell(tot_row[7])),
                         (D("115"), D("10"), D("105"), D("15")))
        self.assertEqual((num_cell(tot_row[8]), num_cell(tot_row[9])), (D("28"), D("77")))

        # 筛选（warehouse/party/salesman/product/q）与导出一致，且筛选后不出现期间经营概览
        for flt in ({"warehouse": wh2}, {"party": c1}, {"salesman": alice.account}, {"product": p2}, {"q": "=1+1"}):
            rep = s.get("/reports/sales-activity", since=days[0], until=days[-1], **flt)
            ref = s.get("/reports/sales", since=days[0], until=days[-1], group="day", **flt)
            self.assertEqual((D(rep["net_amount"]), D(rep["return_amount"]), D(rep["cost"]), D(rep["profit"])),
                             (D(ref["amount"]), D(ref["returned"]), D(ref["cost"]), D(ref["profit"])))
            self.assertIsNone(rep["overview"])
            _, _, xrows = read_book(self.export_raw(s, since=days[0], until=days[-1], **flt).content)
            self.assertNotIn("期间经营概览", xrows[0][0])
            self.assertEqual(len(xrows) - 3, rep["count"])
            self.assertEqual(num_cell(xrows[-1][6]), D(rep["net_amount"]))

        # OpenAPI 导出响应契约
        op = app.openapi()["paths"]["/api/export/sales-activity"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), [sales_activity.XLSX])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

        # 超限拒绝，绝不静默删行
        with patch.object(sales_activity, "MAX_EXPORT", 2):
            self.refused(413, "最多导出 2 条", self.export_raw, s, since=days[0], until=days[-1])

        # 日期倒置拒绝 & 空期间正常导出表头
        self.refused(422, "不能晚于", s.get, "/reports/sales-activity", since=days[-1], until=days[0])
        self.refused(422, "不能晚于", self.export_raw, s, since=days[-1], until=days[0])
        empty = s.get("/reports/sales-activity", since="2020-01-01", until="2020-01-31")
        self.assertEqual((empty["count"], empty["rows"], empty["sale_docs"], empty["return_docs"]), (0, [], 0, 0))
        _, _, empty_sheet = read_book(self.export_raw(s, since="2020-01-01", until="2020-01-31").content)
        self.assertEqual(len(empty_sheet), 2)
        check(self, s.id)

    def test_overview_permissions_cost_own_only_and_warehouse_scope(self):
        """期间经营概览、成本/资金/报表权限、仅本人（制单与业务归属）与限仓/空仓严格隔离。"""
        s = Shop("权限与概览测试")
        wh1, wh2 = s.wh, s.warehouse("二仓")
        p = s.product("红茶", buy_price="4", trade_price="10")
        c, v = s.party("customer", "客户甲"), s.party("supplier", "总代")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        s.doc("purchase", [(p, 50, 4)], party=v, warehouse=wh1)
        s.doc("transfer", [(p, 20)], to_warehouse=wh2)

        own_u = s.staff("finance", own_only=True, perms=["report.view", "cash.view", "sale.view", "sale.edit", "stock.view"])
        # 主仓：老板自开 1 单(5@10=50)；own_u 制单但业务员归属老板 1 单(2@10=20)；老板制单但业务员归属 own_u 1 单(3@10=30)
        s.doc("sale", [(p, 5, 10)], party=c, warehouse=wh1)
        s.doc("sale", [(p, 2, 10)], party=c, warehouse=wh1, who=own_u, salesman=s.account)
        s.doc("sale", [(p, 3, 10)], party=c, warehouse=wh1, salesman=own_u.account)
        # 二仓：老板自开 1 单(4@10=40)
        s.doc("sale", [(p, 4, 10)], party=c, warehouse=wh2)
        # 期间其他收入 30、费用 12
        s.cash("income", 30, item=items["其他收入"])
        s.cash("expense", 12, item=items["房租"])
        day = {"since": s.today, "until": s.today}

        def disable(who: Client, role: str):
            s.put(f"/members/{who.account}", {"name": role, "role": role, "active": False})

        # 1) 全权账号（老板/财务）可见期间经营概览且与 /reports/profit 完全一致；新增 10 元费用联动变化
        rep = s.get("/reports/sales-activity", **day)
        prof = s.get("/reports/profit", **day)
        self.assertIsNotNone(rep["overview"])
        for k in ("income", "expense", "net", "gross", "orders"):
            self.assertEqual(D(str(rep["overview"][k])), D(str(prof[k])))
        s.cash("expense", 10, item=items["运费"])
        rep2 = s.get("/reports/sales-activity", **day)
        self.assertEqual(D(rep2["overview"]["expense"]), D(rep["overview"]["expense"]) + D("10"))
        self.assertEqual(D(rep2["overview"]["net"]), D(rep["overview"]["net"]) - D("10"))

        fin = s.staff("finance")
        self.assertEqual(fin.get("/reports/sales-activity", **day)["overview"], rep2["overview"])
        disable(fin, "finance")
        self.refused(403, "已停用", fin.get, "/reports/sales-activity", **day)
        self.refused(403, "已停用", self.export_raw, fin, **day)

        # 2) 有成本和报表权限但缺资金权限（无 cash.view）：可看成本毛利，但绝不返回全公司经营概览
        no_cash = s.staff("sales", perms=["report.view"], see_cost=True, own_only=False)
        r_nc = no_cash.get("/reports/sales-activity", **day)
        self.assertIn("profit", r_nc)
        self.assertIsNone(r_nc["overview"])
        _, _, nc_sheet = read_book(self.export_raw(no_cash, **day).content)
        self.assertNotIn("期间经营概览", nc_sheet[0][0])
        self.assertNotIn("其他收入", str(nc_sheet))
        disable(no_cash, "sales")

        # 3) 有资金和报表权限但禁看成本（店长）：不返回 cost/profit/overview，导出也不含成本毛利与经营概览
        mgr = s.staff("manager")
        r_mgr = mgr.get("/reports/sales-activity", **day, sort="profit")
        self.assertFalse(all_keys(r_mgr) & SECRET)
        self.assertIsNone(r_mgr["overview"])
        self.assertEqual((r_mgr["sale_docs"], D(r_mgr["sale_amount"])), (4, D("140")))
        _, _, mgr_sheet = read_book(self.export_raw(mgr, **day).content)
        self.assertNotRegex(str(mgr_sheet), "成本|毛利|期间经营概览|其他收入|费用支出|利润")
        disable(mgr, "manager")

        # 4) 仅本人（含制单与业务归属）：只看自己制单(20) + 业务员归属自己(30) = 50 (2单)，且无经营概览
        r_own = own_u.get("/reports/sales-activity", **day)
        self.assertEqual((r_own["sale_docs"], D(r_own["sale_amount"])), (2, D("50")))
        self.assertIsNone(r_own["overview"])
        _, _, own_sheet = read_book(self.export_raw(own_u, **day).content)
        self.assertNotIn("期间经营概览", own_sheet[0][0])
        self.assertEqual(num_cell(own_sheet[-1][4]), D("50"))
        disable(own_u, "finance")

        # 5) 限仓 & 空仓库列表：仅看授权仓且无经营概览；传越权仓返回空
        wh1_u = s.staff("finance", warehouses=[wh1])
        r_w1 = wh1_u.get("/reports/sales-activity", **day)
        self.assertEqual((r_w1["sale_docs"], D(r_w1["sale_amount"])), (3, D("100")))
        self.assertIsNone(r_w1["overview"])
        self.assertEqual(wh1_u.get("/reports/sales-activity", warehouse=wh2, **day)["count"], 0)
        _, _, w1_sheet = read_book(self.export_raw(wh1_u, **day).content)
        self.assertNotIn("期间经营概览", w1_sheet[0][0])
        self.assertEqual(num_cell(w1_sheet[-1][4]), D("100"))
        disable(wh1_u, "finance")

        empty_wh = s.staff("finance")
        rows("UPDATE member SET warehouses = '{}' WHERE company = $1 AND account = $2", s.id, empty_wh.account)
        r_empty = empty_wh.get("/reports/sales-activity", **day)
        self.assertEqual((r_empty["count"], r_empty["sale_docs"], r_empty["overview"]), (0, 0, None))
        disable(empty_wh, "finance")

        # 6) 无报表权限 & 未登录拒绝
        self.refused(401, "请先登录", Client().get, "/reports/sales-activity", **day)
        self.refused(401, "请先登录", self.export_raw, Client(), **day)
        for role in ("sales", "keeper", "buyer"):
            u = s.staff(role)
            self.refused(403, "查看报表", u.get, "/reports/sales-activity", **day)
            self.refused(403, "查看报表", self.export_raw, u, **day)
            disable(u, role)
        check(self, s.id)

    def test_cross_company_isolation_and_concurrency(self):
        """跨企业隔离：并发查询与并发导出互不串数、跨企筛选编号返回空、兼职切换企业隔离。"""
        a, b = Shop("甲销售公司"), Shop("乙销售公司")
        cat_a = a.post("/categories", {"name": "饮料"})["id"]
        cat_b = b.post("/categories", {"name": "饮料"})["id"]
        pa = a.product("同名可乐", code="SAME01", category=cat_a, buy_price="2", trade_price="10")
        pb = b.product("同名可乐", code="SAME01", category=cat_b, buy_price="3", trade_price="20")
        ca, va = a.party("customer", "同名客户"), a.party("supplier", "甲供")
        cb, vb = b.party("customer", "同名客户"), b.party("supplier", "乙供")
        a.doc("purchase", [(pa, 20, 2)], party=va)
        a.doc("sale", [(pa, 4, 10)], party=ca, discount="4")       # sale_amount=36, cost=8, gross=28
        ia = a.post("/cash-items", {"kind": "income", "name": "甲收入"})["id"]
        ea = a.post("/cash-items", {"kind": "expense", "name": "甲费用"})["id"]
        a.cash("income", 10, item=ia)
        a.cash("expense", 3, item=ea)                              # net = 28 + 10 - 3 = 35

        b.doc("purchase", [(pb, 20, 3)], party=vb)
        b.doc("sale", [(pb, 5, 20)], party=cb, discount="10")      # sale_amount=90, cost=15, gross=75
        ib = b.post("/cash-items", {"kind": "income", "name": "乙收入"})["id"]
        eb = b.post("/cash-items", {"kind": "expense", "name": "乙费用"})["id"]
        b.cash("income", 20, item=ib)
        b.cash("expense", 5, item=eb)                              # net = 75 + 20 - 5 = 90

        # 并发查报表与导出工作簿
        with ThreadPoolExecutor(4) as pool:
            q_futs = [pool.submit(who.get, "/reports/sales-activity", since=who.today, until=who.today) for who in (a, b, a, b)]
            e_futs = [pool.submit(self.export_raw, who, since=who.today, until=who.today) for who in (a, b, a, b)]
            q_res = [f.result() for f in q_futs]
            e_res = [f.result().content for f in e_futs]

        for rep, raw, want_sale, want_disc, want_net, tag, other in (
            (q_res[0], e_res[0], D("36"), D("4"), D("35"), "甲销售公司", "乙销售公司"),
            (q_res[1], e_res[1], D("90"), D("10"), D("90"), "乙销售公司", "甲销售公司"),
            (q_res[2], e_res[2], D("36"), D("4"), D("35"), "甲销售公司", "乙销售公司"),
            (q_res[3], e_res[3], D("90"), D("10"), D("90"), "乙销售公司", "甲销售公司"),
        ):
            self.assertEqual((D(rep["sale_amount"]), D(rep["discount"]), D(rep["overview"]["net"])), (want_sale, want_disc, want_net))
            _, _, sheet = read_book(raw)
            self.assertIn(tag, sheet[0][0])
            self.assertNotIn(other, sheet[0][0])
            self.assertEqual((num_cell(sheet[-1][4]), num_cell(sheet[-1][7])), (want_sale, want_disc))

        # 拿乙公司的仓/分类/客户/商品/业务员编号来甲公司查均返回空
        for flt in ({"warehouse": b.wh}, {"category": cat_b}, {"party": cb}, {"product": pb}, {"salesman": b.account}):
            got = a.get("/reports/sales-activity", since=a.today, until=a.today, **flt)
            self.assertEqual((got["count"], got["sale_docs"], got["overview"]), (0, 0, None))

        # 同一财务在两家公司任职，切企业后查询与导出严格隔离
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")
        fin.post("/choose", {"company": a.id})
        ra = fin.get("/reports/sales-activity", since=a.today, until=a.today)
        self.assertEqual((D(ra["sale_amount"]), D(ra["overview"]["net"])), (D("36"), D("35")))
        _, _, sa = read_book(self.export_raw(fin, since=a.today, until=a.today).content)
        self.assertEqual(num_cell(sa[-1][4]), D("36"))
        fin.post("/choose", {"company": b.id})
        rb = fin.get("/reports/sales-activity", since=b.today, until=b.today)
        self.assertEqual((D(rb["sale_amount"]), D(rb["overview"]["net"])), (D("90"), D("90")))
        _, _, sb = read_book(self.export_raw(fin, since=b.today, until=b.today).content)
        self.assertEqual(num_cell(sb[-1][4]), D("90"))
        check(self, a.id)
        check(self, b.id)


if __name__ == "__main__":
    unittest.main()
