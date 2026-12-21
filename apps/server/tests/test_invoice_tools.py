"""W036/W037/W103/W104 销售和进货开票检索与详情验收测试。

覆盖：
1. 销售与进货原单列表及汇总的组合筛选（商品名/编号/条码/大单位条码、原单号、备注、制单人、实际结算账户）、命中任一行统计全单、实收/实付展示与原单入口。
2. 销售与进货发票记录的明确查找（发票号、抬头、销售方、原单号、备注、经手人）及原单联查详情。
3. 汇总、待开、已开、批量登记/撤销口径一致。
4. 跨企业、限仓/空仓、仅本人、无成本权限与受限可见账户隔离，不可用筛选推断隐藏行或隐藏账户。
5. 日期校验、特殊字符、并发幂等与越权拒绝。
"""
import asyncio
import unittest
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import DB, D, Client, Fail, Shop, check

from erp import db, invoices  # noqa: E402


def crowd(n, fn):
    def one(i):
        for _ in range(20):
            try:
                return fn(i)
            except Fail as e:
                if e.status != 503:
                    return e.status
        return "busy"
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(one, range(n)))


class InvoiceToolsTests(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def register(self, who, side, party, no, items, **kw):
        body = {
            "key": kw.pop("key", uuid.uuid4().hex),
            "side": side,
            "party": party,
            "no": no,
            "items": [{"doc": d, "amount": str(a)} for d, a in items],
            **kw,
        }
        return who.post("/invoices", body)

    def test_split_payment_rounding_uses_whole_receipt_even_under_filter(self):
        s = Shop()
        v = s.party("supplier", "供货方")
        c = s.party("customer", "结算客户")
        p = s.product("折扣分摊商品", trade_price="100", buy_price="20")
        s.doc("purchase", [(p, 10, 20)], party=v)
        docs = [s.doc("sale", [(p, 1, 100)], party=c) for _ in range(3)]
        s.cash("receive", "299.99", party=c, discount="0.01", allocs=[dict(doc=x, amount="100") for x in docs])
        result = s.get("/invoices/docs", side="sales", party=c)
        amounts = {x["id"]: D(x["paid_amount"]) for x in result["rows"]}
        self.assertEqual(sum(amounts.values()), D("299.99"))
        self.assertEqual(D(result["paid_amount"]), D("299.99"))
        self.assertEqual(D(s.get("/invoices/summary", side="sales", party=c)["paid_amount"]), D("299.99"))
        for x in docs:
            one = s.get("/invoices/docs", side="sales", doc_no=s.get(f"/docs/{x}")["no"])
            self.assertEqual(D(one["paid_amount"]), amounts[x])
        registered = self.register(s, "sales", c, "FP-SPLIT", [(x, 100) for x in docs])
        detail = s.get(f"/invoices/{registered['id']}")
        self.assertEqual(sum(D(x["doc_paid_amount"]) for x in detail["items"]), D("299.99"))
        check(self, s.id)

    def test_sales_doc_and_summary_combined_filters_and_full_doc_stats(self):
        """销售原单列表及汇总支持商品/编号/条码/原单号/备注/制单人/实际结算账户组合筛选，命中任一行统计全单。"""
        s = Shop("星河商贸")
        p1 = s.product(
            "农夫山泉",
            code="SP-001",
            barcode="69011111",
            buy_price="10",
            trade_price="20",
            units=[{"name": "箱", "factor": "12", "barcode": "79011111", "trade_price": "240"}],
        )
        p2 = s.product("雪碧汽水", code="SP-002", barcode="69022222", buy_price="20", trade_price="40")
        v1 = s.party("supplier", "主供应商")
        c1 = s.party("customer", "客户甲")
        c2 = s.party("customer", "客户乙")
        s.doc("purchase", [(p1, 100, 10), (p2, 100, 20)], party=v1)

        m1 = s.staff(
            "manager",
            perms=["sale.view", "sale.edit", "sale.approve", "cash.view", "cash.edit"],
            see_cost=True,
            own_only=False,
        )
        m2 = s.staff(
            "finance",
            perms=["sale.view", "sale.edit", "sale.approve", "cash.view", "cash.edit"],
            see_cost=True,
            own_only=False,
        )

        # d1: 多行销售单（p1=200 + p2=200 -> 总额 400），制单 m1，当场现金 100 + 事后银行卡核销 150 + 原单退货 40 (offset_in)
        d1 = s.doc(
            "sale",
            [(p1, 10, 20), (p2, 5, 40)],
            who=m1,
            party=c1,
            paid="100",
            paid_fund=s.funds["现金"],
            note="加急专票",
        )
        c_bank = s.cash("receive", 150, party=c1, fund="银行卡", allocs=[{"doc": d1, "amount": "150"}])
        s.doc("sale_return", [{"product": p2, "qty": "1", "price": "40", "src_line": 2}], party=c1, src=d1)

        # d2: 单行销售单（p2=400），制单 m2，当场不收，事后微信收 380 + 抹零 20
        d2 = s.doc("sale", [(p2, 10, 40)], who=m2, party=c1, note="普通开票")
        s.cash("receive", 380, party=c1, fund="微信", discount="20", allocs=[{"doc": d2, "amount": "400"}])

        # d3: 单行销售单（p1=100），制单 m1，当场全收但 paid_fund 留空（实际走默认账户现金）
        d3 = s.doc("sale", [(p1, 5, 20)], who=m1, party=c2, paid="100", note="加急专票")

        # 改名后：历史行名“农夫山泉”和新商品名“山泉新版”都应可查到
        p1_info = s.get(f"/products/{p1}")
        s.put(
            f"/products/{p1}",
            {
                "code": p1_info["code"],
                "name": "山泉新版",
                "unit": p1_info["unit"],
                "barcode": p1_info["barcode"],
                "trade_price": "20",
                "units": [{"name": "箱", "factor": "12", "barcode": "79011111", "trade_price": "240"}],
                "version": p1_info["version"],
            },
        )

        # 无原单退货（客户乙，雪碧，微信退款 40），验证加条件时不误串入无关汇总
        s.doc("sale_return", [(p2, 1, 40)], who=m2, party=c2, paid="40", paid_fund=s.funds["微信"], note="独立退货")

        d1_no = s.get(f"/docs/{d1}")["no"]

        # 1) 按商品名（旧名/新名）、编号、主条码、大单位条码筛选 -> 命中 d1 的第 1 行，必须统计整张 d1（400 而非 200）
        for kw in ("农夫山泉", "山泉新版", "SP-001", "69011111", "79011111"):
            docs = s.get("/invoices/docs", side="sales", product_q=kw)
            self.assertEqual({r["id"] for r in docs["rows"]}, {d1, d3}, kw)
            self.assertEqual(D(docs["total"]), 500, kw)
            self.assertEqual(D(docs["returned"]), 40, kw)
            self.assertEqual(D(docs["invoiceable"]), 460, kw)
            self.assertEqual(D(docs["pending"]), 460, kw)
            self.assertEqual(D(docs["paid_amount"]), 350, kw)

            by_id = {r["id"]: r for r in docs["rows"]}
            r1 = by_id[d1]
            self.assertEqual(r1["maker"], m1.account)
            self.assertEqual(r1["maker_name"], "manager")
            self.assertEqual(D(r1["total"]), 400)
            self.assertEqual(D(r1["returned"]), 40)
            self.assertEqual(D(r1["invoiceable"]), 360)
            self.assertEqual(D(r1["settled"]), 290)      # 100 + 150 + 40 退货抵欠
            self.assertEqual(D(r1["paid_amount"]), 250)  # 实收只算现金 100 + 银行卡 150，不含 40 退货抵欠
            self.assertEqual({f["name"] for f in r1["funds"]}, {"现金", "银行卡"})
            self.assertIn("现金", r1["fund_names"])
            self.assertIn("银行卡", r1["fund_names"])

            sm = s.get("/invoices/summary", side="sales", product_q=kw)
            self.assertEqual(sm["count"], 2, kw)
            self.assertEqual(D(sm["doc_total"]), D(docs["total"]), kw)
            self.assertEqual(D(sm["returned"]), D(docs["returned"]), kw)
            self.assertEqual(D(sm["invoiceable"]), D(docs["invoiceable"]), kw)
            self.assertEqual(D(sm["pending"]), D(docs["pending"]), kw)
            self.assertEqual(D(sm["paid_amount"]), D(docs["paid_amount"]), kw)
            self.assertEqual(D(sm["unlinked_returned"]), 0, kw)  # 客户乙的雪碧无原单退货不串入

        # 2) 按原单号、备注、制单人、实际结算账户单独和组合筛选
        by_no = s.get("/invoices/docs", side="sales", doc_no=d1_no)
        self.assertEqual([r["id"] for r in by_no["rows"]], [d1])
        sm_no = s.get("/invoices/summary", side="sales", doc_no=d1_no)
        self.assertEqual([r["party"] for r in sm_no["rows"]], [c1])
        self.assertEqual(D(sm_no["invoiceable"]), 360)
        self.assertEqual(D(sm_no["unlinked_returned"]), 0)

        self.assertEqual({r["id"] for r in s.get("/invoices/docs", side="sales", note="加急")["rows"]}, {d1, d3})
        self.assertEqual({r["id"] for r in s.get("/invoices/docs", side="sales", maker=m2.account)["rows"]}, {d2})

        # 实际结算账户：银行卡仅 d1，微信仅 d2（实收 380 不含抹零 20），现金含 d1 和 paid_fund 留空的 d3
        bank_docs = s.get("/invoices/docs", side="sales", fund=s.funds["银行卡"])
        self.assertEqual([r["id"] for r in bank_docs["rows"]], [d1])
        wx_docs = s.get("/invoices/docs", side="sales", fund=s.funds["微信"])
        self.assertEqual([r["id"] for r in wx_docs["rows"]], [d2])
        self.assertEqual(D(wx_docs["rows"][0]["paid_amount"]), 380)
        self.assertEqual(D(wx_docs["rows"][0]["settled"]), 400)
        cash_docs = s.get("/invoices/docs", side="sales", fund=s.funds["现金"])
        self.assertEqual({r["id"] for r in cash_docs["rows"]}, {d1, d3})

        # 组合筛选：全部条件同时叠加，汇总与原单列表一致
        combo = dict(side="sales", product_q="79011111", doc_no=d1_no, note="加急", maker=m1.account, fund=s.funds["银行卡"])
        c_docs = s.get("/invoices/docs", **combo)
        c_sm = s.get("/invoices/summary", **combo)
        self.assertEqual([r["id"] for r in c_docs["rows"]], [d1])
        self.assertEqual(D(c_sm["invoiceable"]), D(c_docs["invoiceable"]))
        self.assertEqual(D(c_sm["paid_amount"]), D(c_docs["paid_amount"]))

        # 取消核销后：银行卡不再命中 d1，实收立即回落到 100
        s.post(f"/cash/{c_bank}/release")
        self.assertEqual(s.get("/invoices/docs", side="sales", fund=s.funds["银行卡"])["count"], 0)
        self.assertEqual(s.get("/invoices/summary", side="sales", fund=s.funds["银行卡"])["count"], 0)
        d1_after = s.get("/invoices/docs", side="sales", doc_no=d1_no)["rows"][0]
        self.assertEqual(D(d1_after["paid_amount"]), 100)
        self.assertEqual([f["name"] for f in d1_after["funds"]], ["现金"])

        # 无筛选时原单汇总仍完整保留无原单退货提示
        full_sm = {r["party"]: r for r in s.get("/invoices/summary", side="sales")["rows"]}
        self.assertEqual(D(full_sm[c2]["unlinked_returned"]), 40)

        # 日期校验：开始晚于结束应拒
        for path in ("/invoices/summary", "/invoices/docs", "/invoices"):
            self.refused(422, "不能晚于", s.get, path, side="sales", since="2026-05-10", until="2026-05-01")

        check(self, s.id)

    def test_purchases_doc_and_summary_filters_and_cost_gate(self):
        """进货原单与汇总支持组合筛选、实付及实际结算账户展示，并保持成本门禁与开票口径一致。"""
        s = Shop("北方采购")
        p1 = s.product(
            "钢材A",
            code="GC-100",
            barcode="69100001",
            buy_price="50",
            units=[{"name": "捆", "factor": "10", "barcode": "79100001", "buy_price": "500"}],
        )
        p2 = s.product("钢材B", code="GC-200", barcode="69100002", buy_price="30")
        v1 = s.party("supplier", "华东钢厂")
        v2 = s.party("supplier", "南方铝厂")
        buyer = s.staff(
            "buyer",
            perms=["buy.view", "buy.edit", "buy.approve", "cash.view", "cash.edit"],
            see_cost=True,
            own_only=False,
        )

        # b1: 多行进货单（p1=500 + p2=300 -> 800），制单 buyer，当场现金付 200 + 事后银行卡付 350 + 退货 150
        b1 = s.doc(
            "purchase",
            [(p1, 10, 50), (p2, 10, 30)],
            who=buyer,
            party=v1,
            paid="200",
            paid_fund=s.funds["现金"],
            note="一批进项",
        )
        s.cash("pay", 350, party=v1, fund="银行卡", allocs=[{"doc": b1, "amount": "350"}])
        s.doc("purchase_return", [{"product": p2, "qty": "5", "price": "30", "src_line": 2}], party=v1, src=b1)

        # b2: 老板制单，p2=300，支付宝付 300
        b2 = s.doc("purchase", [(p2, 10, 30)], party=v2, paid="300", paid_fund=s.funds["支付宝"], note="二批进项")
        b1_no = s.get(f"/docs/{b1}")["no"]

        # 按条码+原单号+备注+制单人+实际结算账户组合筛选
        q = dict(side="purchases", product_q="79100001", doc_no=b1_no, note="一批", maker=buyer.account, fund=s.funds["银行卡"])
        pdocs = s.get("/invoices/docs", **q)
        psm = s.get("/invoices/summary", **q)
        self.assertEqual([r["id"] for r in pdocs["rows"]], [b1])
        row = pdocs["rows"][0]
        self.assertEqual(row["maker"], buyer.account)
        self.assertEqual(row["maker_name"], "buyer")
        self.assertEqual(D(row["total"]), 800)
        self.assertEqual(D(row["returned"]), 150)
        self.assertEqual(D(row["invoiceable"]), 650)
        self.assertEqual(D(row["paid_amount"]), 550)   # 实付 200 + 350，不含退货抵扣 150
        self.assertEqual({f["name"] for f in row["funds"]}, {"现金", "银行卡"})
        self.assertEqual(D(psm["invoiceable"]), 650)
        self.assertEqual(D(psm["paid_amount"]), 550)

        # 登记部分进货发票 400 后，筛选下的汇总、待开、已开口径一致
        inv = self.register(s, "purchases", v1, "JHP-001", [(b1, 400)], note="首批进项票")
        pdocs2 = s.get("/invoices/docs", **q)
        psm2 = s.get("/invoices/summary", **q)
        self.assertEqual((D(pdocs2["invoiced"]), D(pdocs2["pending"])), (400, 250))
        self.assertEqual((D(psm2["invoiced"]), D(psm2["pending"])), (400, 250))

        # 撤销后恢复
        s.post("/invoices/void", {"ids": [inv["id"]], "side": "purchases", "reason": "重开"})
        psm3 = s.get("/invoices/summary", **q)
        self.assertEqual((D(psm3["invoiced"]), D(psm3["pending"])), (0, 650))

        # 无成本权限即使带上新筛选参数仍被 403 拒绝
        no_cost = s.staff("manager", see_cost=False)
        self.refused(403, "成本", no_cost.get, "/invoices/docs", **q)
        self.refused(403, "成本", no_cost.get, "/invoices/summary", **q)
        self.refused(403, "成本", no_cost.get, "/invoices", side="purchases", seller="华东")
        self.assertEqual(b2, s.get("/invoices/docs", side="purchases", fund=s.funds["支付宝"])["rows"][0]["id"])
        check(self, s.id)

    def test_history_explicit_search_and_doc_linkage(self):
        """原记录支持发票号、抬头、销售方、原单号、备注、经手人的明确查找和原单联查。"""
        s = Shop("星河商贸")
        s.put("/settings", {"print_title": "星河商贸有限公司"})
        p = s.product("矿泉水", code="KQS-01", buy_price="10", trade_price="20")
        c1 = s.party("customer", "宏远科技")
        c2 = s.party("customer", "晨光百货")
        v1 = s.party("supplier", "华东供应")
        v2 = s.party("supplier", "南方制造")
        fin = s.staff("finance")

        buy1 = s.doc("purchase", [(p, 50, 10)], party=v1, paid="500", paid_fund=s.funds["银行卡"], note="进货原单备注一")
        buy2 = s.doc("purchase", [(p, 30, 10)], party=v2, note="进货原单备注二")
        sale1 = s.doc("sale", [(p, 20, 20)], party=c1, paid="300", paid_fund=s.funds["微信"], note="销售原单备注甲")
        sale2 = s.doc("sale", [(p, 10, 20)], party=c1, note="销售原单备注乙")
        sale3 = s.doc("sale", [(p, 10, 20)], party=c2, note="销售原单备注丙")

        inv_s1 = self.register(s, "sales", c1, "XS-FP-101", [(sale1, 400), (sale2, 100)], note="销售专票首期")["id"]
        inv_s2 = self.register(fin, "sales", c2, "XS-FP-102", [(sale3, 200)], note="普票电子")["id"]
        # 财务撤销老板登记的 inv_s1：经手人仍为老板，撤销人为财务
        fin.post("/invoices/void", {"ids": [inv_s1], "side": "sales", "reason": "税号有误"})

        inv_p1 = self.register(fin, "purchases", v1, "JH-FP-201", [(buy1, 500)], note="进项专票一")["id"]
        inv_p2 = self.register(s, "purchases", v2, "JH-FP-202", [(buy2, 300)], note="进项普票二")["id"]

        sale1_no = s.get(f"/docs/{sale1}")["no"]
        sale2_no = s.get(f"/docs/{sale2}")["no"]
        buy1_no = s.get(f"/docs/{buy1}")["no"]

        # --- 销售侧明确查找 ---
        # 1. 发票号
        r = s.get("/invoices", side="sales", invoice_no="XS-FP-101")
        self.assertEqual([x["id"] for x in r["rows"]], [inv_s1])
        self.assertEqual(s.get("/invoices", side="sales", invoice_no=sale1_no)["count"], 0)  # 原单号不误中发票号

        # 2. 抬头（销售发票=客户）
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", title="宏远")["rows"]], [inv_s1])
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", title="CGBH")["rows"]], [inv_s2])
        self.assertEqual(s.get("/invoices", side="sales", title="星河商贸")["count"], 0)  # 销售方不误中抬头

        # 3. 销售方（销售发票=本企业，支持 print_title 和 tenant.name）
        self.assertEqual({x["id"] for x in s.get("/invoices", side="sales", seller="星河商贸有限公司")["rows"]}, {inv_s1, inv_s2})
        self.assertEqual({x["id"] for x in s.get("/invoices", side="sales", seller="星河商贸")["rows"]}, {inv_s1, inv_s2})
        self.assertEqual(s.get("/invoices", side="sales", seller="宏远科技")["count"], 0)
        self.assertEqual(s.get("/invoices", side="sales", seller="不存在的公司")["count"], 0)

        # 4. 原单号
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", doc_no=sale1_no)["rows"]], [inv_s1])
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", doc_no=sale2_no)["rows"]], [inv_s1])

        # 5. 备注（含撤销原因，但不串到原单备注）
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", note="专票首期")["rows"]], [inv_s1])
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", note="税号有误")["rows"]], [inv_s1])
        self.assertEqual(s.get("/invoices", side="sales", note="销售原单备注甲")["count"], 0)

        # 6. 经手人（inv.maker，不把撤销人当经手人）
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", maker=s.account)["rows"]], [inv_s1])
        self.assertEqual([x["id"] for x in s.get("/invoices", side="sales", maker=fin.account)["rows"]], [inv_s2])

        # 7. 销售组合查找 + 原记录结构含抬头、销售方、关联原单数组
        row1 = s.get(
            "/invoices",
            side="sales",
            invoice_no="XS-FP-101",
            title="宏远",
            seller="星河",
            doc_no=sale1_no,
            note="首期",
            maker=s.account,
            status="void",
        )["rows"][0]
        self.assertEqual(row1["title"], "宏远科技")
        self.assertEqual(row1["seller"], "星河商贸有限公司")
        self.assertEqual([d["id"] for d in row1["docs"]], [sale1, sale2])
        self.assertEqual([d["no"] for d in row1["docs"]], [sale1_no, sale2_no])

        # --- 进货侧明确查找 ---
        # 抬头（进货发票=本企业）
        self.assertEqual({x["id"] for x in s.get("/invoices", side="purchases", title="星河商贸有限公司")["rows"]}, {inv_p1, inv_p2})
        self.assertEqual(s.get("/invoices", side="purchases", title="华东供应")["count"], 0)
        # 销售方（进货发票=供应商）
        self.assertEqual([x["id"] for x in s.get("/invoices", side="purchases", seller="华东")["rows"]], [inv_p1])
        self.assertEqual([x["id"] for x in s.get("/invoices", side="purchases", seller="NFZZ")["rows"]], [inv_p2])
        self.assertEqual(s.get("/invoices", side="purchases", seller="星河商贸")["count"], 0)
        # 原单号、备注、经手人组合
        p_got = s.get(
            "/invoices",
            side="purchases",
            invoice_no="JH-FP-201",
            title="星河",
            seller="华东",
            doc_no=buy1_no,
            note="进项专票",
            maker=fin.account,
        )
        self.assertEqual([x["id"] for x in p_got["rows"]], [inv_p1])
        self.assertEqual(p_got["rows"][0]["title"], "星河商贸有限公司")
        self.assertEqual(p_got["rows"][0]["seller"], "华东供应")
        self.assertEqual([d["id"] for d in p_got["rows"][0]["docs"]], [buy1])

        # --- 详情原单联查 ---
        det_s = s.get(f"/invoices/{inv_s1}")
        self.assertEqual(det_s["title"], "宏远科技")
        self.assertEqual(det_s["seller"], "星河商贸有限公司")
        item_s1 = next(x for x in det_s["items"] if x["doc"] == sale1)
        self.assertEqual(item_s1["doc_no"], sale1_no)
        self.assertEqual(item_s1["maker_name"], "老板")
        self.assertEqual(item_s1["doc_note"], "销售原单备注甲")
        self.assertEqual(D(item_s1["doc_paid_amount"]), 300)
        self.assertEqual(item_s1["doc_fund_names"], "微信")
        # 可直接联查原单详情
        self.assertEqual(s.get(f"/docs/{item_s1['doc']}")["no"], sale1_no)

        det_p = s.get(f"/invoices/{inv_p1}")
        self.assertEqual(det_p["title"], "星河商贸有限公司")
        self.assertEqual(det_p["seller"], "华东供应")
        item_b1 = det_p["items"][0]
        self.assertEqual(item_b1["doc_no"], buy1_no)
        self.assertEqual(D(item_b1["doc_paid_amount"]), 500)
        self.assertEqual(item_b1["doc_fund_names"], "银行卡")
        self.assertEqual(s.get(f"/docs/{item_b1['doc']}")["no"], buy1_no)

    def test_security_no_inference_across_tenant_warehouse_own_and_visible_accounts(self):
        """不能通过任何筛选推断别的公司、限仓/空仓、仅本人不可见单据或隐藏资金账户。"""
        s = Shop("甲公司")
        p_pub = s.product("公开品", code="PUB-1", barcode="69500001", buy_price="10", trade_price="20")
        p_wh1 = s.product(
            "主仓秘密品",
            code="SEC-WH1",
            barcode="69500002",
            buy_price="10",
            trade_price="20",
            units=[{"name": "箱", "factor": "6", "barcode": "79500002"}],
        )
        p_b = s.product("乙专属品", code="SEC-B", barcode="69500003", buy_price="10", trade_price="20")
        wh2 = s.warehouse("分仓")
        c1 = s.party("customer", "公共客户")
        v1 = s.party("supplier", "公共供应商")

        s.doc("purchase", [(p_pub, 50, 10), (p_wh1, 50, 10), (p_b, 50, 10)], party=v1)
        s.doc("transfer", [(p_pub, 20)], to_warehouse=wh2)

        # 主仓销售与分仓销售
        sale_wh1 = s.doc(
            "sale",
            [(p_wh1, 5, 20)],
            party=c1,
            warehouse=s.wh,
            paid="100",
            paid_fund=s.funds["银行卡"],
            note="主仓秘密备注",
        )
        sale_wh2 = s.doc(
            "sale",
            [(p_pub, 5, 20)],
            party=c1,
            warehouse=wh2,
            paid="100",
            paid_fund=s.funds["现金"],
            note="分仓备注",
        )
        buy_wh1 = s.doc(
            "purchase",
            [(p_wh1, 5, 10)],
            party=v1,
            warehouse=s.wh,
            paid="50",
            paid_fund=s.funds["银行卡"],
            note="主仓进货秘注",
        )
        inv_wh1 = self.register(s, "sales", c1, "WH1-ONLY", [(sale_wh1, 50)], note="主仓发票")["id"]
        inv_wh2 = self.register(s, "sales", c1, "WH2-ONLY", [(sale_wh2, 50)], note="分仓发票")["id"]
        inv_mix = self.register(s, "sales", c1, "WH-MIX", [(sale_wh1, 20), (sale_wh2, 20)], note="跨仓混合")["id"]
        pinv_wh1 = self.register(s, "purchases", v1, "PWH1-ONLY", [(buy_wh1, 50)], note="主仓进票")["id"]

        sale_wh1_no = s.get(f"/docs/{sale_wh1}")["no"]
        sale_wh2_no = s.get(f"/docs/{sale_wh2}")["no"]

        # 1) 限仓用户（仅分仓 wh2）：不能靠任何过滤探出 wh1 或混合发票
        wh_user = s.staff("finance", warehouses=[wh2])
        for params in (
            dict(product_q="主仓秘密品"),
            dict(product_q="SEC-WH1"),
            dict(product_q="69500002"),
            dict(product_q="79500002"),
            dict(doc_no=sale_wh1_no),
            dict(note="主仓秘密备注"),
            dict(fund=s.funds["银行卡"]),
            dict(warehouse=s.wh),
        ):
            self.assertEqual(wh_user.get("/invoices/docs", side="sales", **params)["count"], 0, params)
            self.assertEqual(wh_user.get("/invoices/summary", side="sales", **params)["count"], 0, params)
            self.assertEqual(D(wh_user.get("/invoices/summary", side="sales", **params)["invoiceable"]), 0, params)

        for params in (
            dict(invoice_no="WH1-ONLY"),
            dict(invoice_no="WH-MIX"),
            dict(doc_no=sale_wh1_no),
            dict(note="跨仓混合"),
        ):
            self.assertEqual(wh_user.get("/invoices", side="sales", **params)["count"], 0, params)
        # 用可见单号 sale_wh2_no 查历史，只出现 inv_wh2，绝不出现含主仓的 inv_mix
        self.assertEqual([x["id"] for x in wh_user.get("/invoices", side="sales", doc_no=sale_wh2_no)["rows"]], [inv_wh2])
        self.assertEqual(wh_user.get("/invoices", side="purchases", invoice_no="PWH1-ONLY")["count"], 0)
        self.refused(403, "仓库", wh_user.get, f"/invoices/{inv_wh1}")
        self.refused(403, "仓库", wh_user.get, f"/invoices/{inv_mix}")
        self.refused(403, "仓库", wh_user.get, f"/invoices/{pinv_wh1}")

        # 2) 空仓授权（warehouses=[]）：全部查询均返回空
        empty_wh = s.staff("finance", warehouses=[])
        self.assertEqual(empty_wh.get("/invoices/docs", side="sales", product_q="PUB-1")["count"], 0)
        self.assertEqual(empty_wh.get("/invoices/summary", side="sales", fund=s.funds["现金"])["count"], 0)
        self.assertEqual(empty_wh.get("/invoices", side="sales", invoice_no="WH2-ONLY")["count"], 0)

        # 3) 仅本人（own_only=True）：不能靠筛选探出同事或老板的单据和发票
        a = s.staff(
            "sales",
            perms=["sale.view", "sale.edit", "sale.approve", "buy.view", "buy.edit", "buy.approve", "cash.view", "cash.edit", "customer.edit"],
            see_cost=True,
            own_only=True,
        )
        b = s.staff(
            "sales",
            perms=["sale.view", "sale.edit", "sale.approve", "cash.view", "cash.edit", "customer.edit"],
            own_only=True,
        )
        c_b = b.post("/parties", {"kind": "customer", "name": "乙专属客户"})["id"]
        sale_a = s.doc("sale", [(p_pub, 3, 20)], who=a, party=c1, paid="60", paid_fund=s.funds["现金"], note="甲本人单")
        sale_b = s.doc("sale", [(p_b, 4, 20)], who=b, party=c_b, paid="80", paid_fund=s.funds["支付宝"], note="乙秘密单")
        inv_b = self.register(b, "sales", c_b, "B-OWN-FP", [(sale_b, 80)], note="乙秘密票")["id"]
        inv_boss_mix = self.register(s, "sales", c1, "BOSS-MIX-FP", [(sale_a, 20), (sale_wh1, 20)], note="老板混开")["id"]
        sale_b_no = b.get(f"/docs/{sale_b}")["no"]

        for params in (
            dict(product_q="SEC-B"),
            dict(product_q="69500003"),
            dict(doc_no=sale_b_no),
            dict(note="乙秘密单"),
            dict(maker=b.account),
            dict(maker=s.account),
            dict(fund=s.funds["支付宝"]),
            dict(fund=s.funds["银行卡"]),
            dict(party=c_b),
        ):
            self.assertEqual(a.get("/invoices/docs", side="sales", **params)["count"], 0, params)
            self.assertEqual(a.get("/invoices/summary", side="sales", **params)["count"], 0, params)

        for params in (
            dict(invoice_no="B-OWN-FP"),
            dict(invoice_no="BOSS-MIX-FP"),
            dict(title="乙专属客户"),
            dict(doc_no=sale_b_no),
            dict(note="乙秘密票"),
            dict(maker=b.account),
        ):
            self.assertEqual(a.get("/invoices", side="sales", **params)["count"], 0, params)
        # 进货侧仅本人同样看不到老板的进货单和进货发票
        self.assertEqual(a.get("/invoices/docs", side="purchases", product_q="SEC-WH1")["count"], 0)
        self.assertEqual(a.get("/invoices", side="purchases", invoice_no="PWH1-ONLY")["count"], 0)
        self.refused(403, "不归你管", a.get, f"/invoices/{inv_b}")
        self.refused(403, "不是你经手的", a.get, f"/invoices/{inv_boss_mix}")

        # 4) 跨企业隔离：乙公司不能用甲公司的任何 ID 或唯一关键字查出甲公司数据
        other = Shop("乙公司")
        op = other.product("乙公司品", code="OT-1", buy_price="5", trade_price="10")
        oc = other.party("customer", "乙公司客户")
        other.doc("purchase", [(op, 10, 5)], party=other.party("supplier", "乙公司供"))
        osale = other.doc("sale", [(op, 5, 10)], party=oc, paid="50", paid_fund=other.funds["现金"])
        other_inv = self.register(other, "sales", oc, "OTHER-FP", [(osale, 20)])["id"]
        # 单号按企业从 001 独立生成。同号时允许看到本企业的原单和登记，但金额和关联记录不得串到甲公司。
        self.assertEqual(other.get(f"/docs/{osale}")["no"], sale_wh1_no)
        same = other.get("/invoices/docs", side="sales", doc_no=sale_wh1_no)
        self.assertEqual([r["id"] for r in same["rows"]], [osale])
        visible = other.get("/invoices", side="sales", doc_no=sale_wh1_no)
        self.assertEqual([r["id"] for r in visible["rows"]], [other_inv])
        self.assertEqual(other.get("/invoices/summary", side="sales", doc_no=sale_wh1_no)["count"], 1)

        for params in (
            dict(product_q="SEC-WH1"),
            dict(product_q="79500002"),
            dict(doc_no=sale_wh2_no),
            dict(note="主仓秘密备注"),
            dict(maker=s.account),
            dict(fund=s.funds["银行卡"]),
            dict(party=c1),
            dict(warehouse=s.wh),
        ):
            self.assertEqual(other.get("/invoices/docs", side="sales", **params)["count"], 0, params)
            self.assertEqual(other.get("/invoices/summary", side="sales", **params)["count"], 0, params)

        for params in (
            dict(invoice_no="WH1-ONLY"),
            dict(title="公共客户"),
            dict(seller="甲公司"),
            dict(doc_no=sale_wh2_no),
            dict(note="主仓发票"),
            dict(maker=s.account),
        ):
            self.assertEqual(other.get("/invoices", side="sales", **params)["count"], 0, params)
        self.refused(404, "找不到", other.get, f"/invoices/{inv_wh1}")

        # 5) 可见账户范围（scopes["fund"]）：不可见账户不显示、不可通过 fund 筛选推断
        sale_dual = s.doc("sale", [(p_pub, 10, 20)], party=c1, paid="80", paid_fund=s.funds["现金"], note="双账户单")
        s.cash("receive", 120, party=c1, fund="银行卡", allocs=[{"doc": sale_dual, "amount": "120"}])
        inv_dual = self.register(s, "sales", c1, "DUAL-FP", [(sale_dual, 200)])["id"]

        async def check_fund_scope():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    w = db.Work(conn, s.id, s.account, dict(me))
                    w.scopes = {"fund": [s.funds["现金"]]}

                    # 尝试筛选不可见的银行卡 -> 必须 0 行（不可探知 sale_wh1 或 sale_dual）
                    hidden_docs = await invoices.invoice_docs(w, side="sales", fund=s.funds["银行卡"])
                    hidden_sm = await invoices.summary(w, side="sales", fund=s.funds["银行卡"])
                    # 筛选可见的现金 -> 命中 sale_dual，且只暴露可见账户现金，隐藏银行卡
                    vis_docs = await invoices.invoice_docs(w, side="sales", fund=s.funds["现金"], note="双账户单")
                    det = await invoices.detail(w, inv_dual)
                    return hidden_docs, hidden_sm, vis_docs, det
            finally:
                await conn.close()

        hidden_docs, hidden_sm, vis_docs, det = asyncio.run(check_fund_scope())
        self.assertEqual(hidden_docs["count"], 0)
        self.assertEqual(hidden_sm["count"], 0)
        self.assertEqual([r["id"] for r in vis_docs["rows"]], [sale_dual])
        self.assertEqual([f["name"] for f in vis_docs["rows"][0]["funds"]], ["现金"])
        self.assertEqual(vis_docs["rows"][0]["fund_names"], "现金")
        self.assertEqual([f["name"] for f in det["items"][0]["doc_funds"]], ["现金"])
        self.assertEqual(det["items"][0]["doc_fund_names"], "现金")

        # 6) 特殊通配符与引号字符安全不报错
        weird = "%_'\\"
        for path in ("/invoices/docs", "/invoices/summary"):
            self.assertEqual(s.get(path, side="sales", q=weird, product_q=weird, doc_no=weird, note=weird)["count"], 0)
        self.assertEqual(
            s.get("/invoices", side="sales", q=weird, invoice_no=weird, title=weird, seller=weird, doc_no=weird, note=weird)["count"],
            0,
        )
        check(self, s.id)

    def test_idempotency_concurrency_and_consistency_under_filters(self):
        """重复提交幂等、并发登记不超额、越权拒绝，且筛选前后待开/已开/汇总口径一致。"""
        s = Shop("并发开票测试")
        p = s.product("商品X", code="PX-01", barcode="69333333", buy_price="10", trade_price="20")
        v = s.party("supplier", "供X")
        c = s.party("customer", "客X")
        s.doc("purchase", [(p, 50, 10)], party=v)
        d = s.doc("sale", [(p, 25, 20)], party=c, paid="500", paid_fund=s.funds["微信"], note="并发单")  # 500

        team = [Client() for _ in range(10)]
        for cli in team:
            cli.http.cookies = s.http.cookies

        # 重复 key 并发只登记一次
        same_key = uuid.uuid4().hex
        body = {"key": same_key, "side": "sales", "party": c, "no": "DUP-01", "items": [{"doc": d, "amount": "100"}]}
        ids = crowd(6, lambda i: team[i].post("/invoices", body)["id"])
        self.assertEqual(len(set(ids)), 1)

        # 剩余 400，并发 8 次每次 100 -> 恰好 4 次成功，4 次 409
        res = crowd(8, lambda i: "ok" if team[i].post("/invoices", {
            "key": uuid.uuid4().hex, "side": "sales", "party": c, "no": f"C-{i}",
            "items": [{"doc": d, "amount": "100"}],
        }) else None)
        self.assertEqual(Counter(res), {"ok": 4, 409: 4})

        # 在商品+备注+账户筛选下核对汇总、待开、已开和历史总额严格一致
        f = dict(side="sales", product_q="69333333", note="并发单", fund=s.funds["微信"])
        docs = s.get("/invoices/docs", **f)
        sm = s.get("/invoices/summary", **f)
        hist = s.get("/invoices", side="sales", doc_no=docs["rows"][0]["no"], status="done")
        self.assertEqual((D(docs["invoiceable"]), D(docs["invoiced"]), D(docs["pending"])), (500, 500, 0))
        self.assertEqual((D(sm["invoiceable"]), D(sm["invoiced"]), D(sm["pending"])), (500, 500, 0))
        self.assertEqual(D(hist["active_amount"]), 500)
        self.assertEqual(hist["active_count"], 5)

        # 只读角色不可登记或撤销
        ro = s.staff("sales", perms=["sale.view", "cash.view"], own_only=False)
        self.refused(403, "登记收付款", ro.post, "/invoices/void", {"ids": [ids[0]], "side": "sales"})
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
