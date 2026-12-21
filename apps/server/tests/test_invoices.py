"""销售与采购发票登记回归测试：口径、退货超额、权限范围、并发幂等、搬库恢复与原单拦截 helper。"""
import asyncio
import logging
import unittest
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import CHECKS, DB, D, Client, Fail, Shop, check, rows

from erp import db, invoices  # noqa: E402
from erp.move import copy, move, restore  # noqa: E402
from erp.rules import Stop  # noqa: E402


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


class DeadlockWatch(logging.Handler):
    seen = 0

    def emit(self, record):
        DeadlockWatch.seen += "Deadlock" in record.getMessage()


logging.getLogger("erp").addHandler(DeadlockWatch())


class InvoiceTests(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def make_shop(self):
        s = Shop("发票测试")
        s.p = s.product("商品甲", buy_price="10", trade_price="20", retail_price="25")
        s.c1 = s.party("customer", "客户甲")
        s.c2 = s.party("customer", "客户乙")
        s.v1 = s.party("supplier", "供应商甲")
        s.v2 = s.party("supplier", "供应商乙")
        s.buy1 = s.doc("purchase", [(s.p, 100, 10)], party=s.v1)         # 1000
        s.buy2 = s.doc("purchase", [(s.p, 50, 10)], party=s.v1)          # 500
        s.buy_other = s.doc("purchase", [(s.p, 20, 10)], party=s.v2)     # 200
        s.sale1 = s.doc("sale", [(s.p, 20, 20)], party=s.c1)             # 400
        s.sale2 = s.doc("sale", [(s.p, 30, 20)], party=s.c1)             # 600
        s.sale_other = s.doc("sale", [(s.p, 10, 20)], party=s.c2)        # 200
        return s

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

    def test_sales_and_purchases_lifecycle_and_batch_void(self):
        """批量勾选同单位多单登记、部分开票、查询历史与批量撤销（保留原记录、操作人与日志）。"""
        s = self.make_shop()

        # 初始销售汇总与可开票单据
        sm = s.get("/invoices/summary", side="sales")
        by_party = {r["party"]: r for r in sm["rows"]}
        self.assertEqual(D(by_party[s.c1]["doc_total"]), 1000)
        self.assertEqual(D(by_party[s.c1]["invoiceable"]), 1000)
        self.assertEqual(D(by_party[s.c1]["invoiced"]), 0)
        self.assertEqual(D(by_party[s.c1]["pending"]), 1000)
        self.assertEqual(D(by_party[s.c1]["over_invoiced"]), 0)
        self.assertFalse(by_party[s.c1]["needs_offset"])

        # 合并勾选同一客户两张单：sale1 全额 400，sale2 部分 250，共 650
        inv1 = self.register(s, "sales", s.c1, "XSFP-001", [(s.sale1, 400), (s.sale2, 250)], amount="650", note="首期专票")
        self.assertEqual(D(inv1["amount"]), 650)
        self.assertEqual(inv1["doc_count"], 2)

        # 检查单据明细状态
        docs = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}
        self.assertEqual((D(docs[s.sale1]["invoiced"]), D(docs[s.sale1]["pending"]), docs[s.sale1]["invoice_state"]), (400, 0, "done"))
        self.assertEqual((D(docs[s.sale2]["invoiced"]), D(docs[s.sale2]["pending"]), docs[s.sale2]["invoice_state"]), (250, 350, "part"))

        # 再把 sale2 剩余 350 开完
        inv2 = self.register(s, "sales", s.c1, "XSFP-002", [(s.sale2, 350)], note="尾款")
        self.assertEqual(D(inv2["amount"]), 350)
        sm2 = {r["party"]: r for r in s.get("/invoices/summary", side="sales")["rows"]}
        self.assertEqual((D(sm2[s.c1]["invoiced"]), D(sm2[s.c1]["pending"])), (1000, 0))

        # 进货发票批量登记
        pinv = self.register(s, "purchases", s.v1, "JHFP-001", [(s.buy1, 600), (s.buy2, 500)], note="进项专票")
        self.assertEqual(D(pinv["amount"]), 1100)
        psm = {r["party"]: r for r in s.get("/invoices/summary", side="purchases")["rows"]}
        self.assertEqual((D(psm[s.v1]["invoiceable"]), D(psm[s.v1]["invoiced"]), D(psm[s.v1]["pending"])), (1500, 1100, 400))

        # 查询历史与详情
        hist = s.get("/invoices", side="sales", q="XSFP-001")
        self.assertEqual(hist["count"], 1)
        self.assertEqual(D(hist["active_amount"]), 650)
        detail = s.get(f"/invoices/{inv1['id']}")
        self.assertEqual(detail["no"], "XSFP-001")
        self.assertEqual(detail["maker_name"], "老板")
        self.assertEqual({x["doc"]: D(x["amount"]) for x in detail["items"]}, {s.sale1: 400, s.sale2: 250})

        # 批量撤销两张销售发票，由财务执行
        fin = s.staff("finance")
        res = fin.post("/invoices/void", {"ids": [inv1["id"], inv2["id"]], "side": "sales", "reason": "抬头填错"})
        self.assertEqual(res["count"], 2)
        self.assertEqual(set(res["voided"]), {inv1["id"], inv2["id"]})

        # 原记录、明细、操作人、撤销人、日志全部保留
        v1 = s.get(f"/invoices/{inv1['id']}")
        self.assertEqual(v1["status"], "void")
        self.assertEqual(v1["maker_name"], "老板")
        self.assertEqual(v1["void_by_name"], "finance")
        self.assertEqual(v1["void_reason"], "抬头填错")
        self.assertIsNotNone(v1["void_at"])
        self.assertEqual(len(v1["items"]), 2)

        # 历史查询按状态筛选准确，撤销后不计入 active_amount
        all_h = s.get("/invoices", side="sales")
        self.assertEqual((all_h["count"], all_h["active_count"], D(all_h["active_amount"]), all_h["void_count"], D(all_h["void_amount"])), (2, 0, 0, 2, 1000))
        self.assertEqual(s.get("/invoices", side="sales", status="done")["count"], 0)
        self.assertEqual(s.get("/invoices", side="sales", status="void")["count"], 2)

        # 撤销后额度恢复，可用原发票号重新登记
        docs_after = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}
        self.assertEqual((D(docs_after[s.sale1]["pending"]), D(docs_after[s.sale2]["pending"])), (400, 600))
        reinv = self.register(s, "sales", s.c1, "XSFP-001", [(s.sale1, 400)])
        self.assertEqual(reinv["status"], "done")

        # 审计日志：销售可见，进货对无成本权限隐藏金额
        logs_boss = s.get("/logs", size=100)["rows"]
        actions = [r["action"] for r in logs_boss]
        self.assertIn("登记销售发票", actions)
        self.assertIn("撤销销售发票", actions)
        self.assertIn("登记进货发票", actions)
        auditor = s.staff("sales", perms=["log.view"], see_cost=False, own_only=False)
        self.assertEqual(auditor.get("/logs", q="1,100")["count"], 0)
        self.assertEqual(auditor.get("/logs", q="进项专票")["count"], 0)
        pinv_log = next(r for r in auditor.get("/logs", size=100)["rows"] if r["action"] == "登记进货发票")
        self.assertEqual(pinv_log["detail"], "")
        check(self, s.id)

    def test_returns_deduct_invoiceable_and_detect_over_invoicing(self):
        """原单退货扣减可开票额；先登记后退货识别超额，且待开金额永不为负。"""
        s = self.make_shop()

        # 1) 先退货再开票：sale1=400，原单退货 100 -> 可开票 300
        s.doc("sale_return", [{"product": s.p, "qty": "5", "price": "20", "src_line": 1}], party=s.c1, src=s.sale1)
        d1 = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}[s.sale1]
        self.assertEqual((D(d1["total"]), D(d1["returned"]), D(d1["invoiceable"]), D(d1["pending"]), D(d1["over_invoiced"])), (400, 100, 300, 300, 0))
        self.refused(409, "待开票金额只有 300.00", self.register, s, "sales", s.c1, "FP-OVER", [(s.sale1, "300.01")])
        self.register(s, "sales", s.c1, "FP-OK", [(s.sale1, 300)])

        # 2) 先开票后退货：sale2=600，先全额登记 600，再原单退货 200 -> invoiceable=400, invoiced=600, pending=0 (不负!), over_invoiced=200
        inv2 = self.register(s, "sales", s.c1, "FP-PRE", [(s.sale2, 600)])
        s.doc("sale_return", [{"product": s.p, "qty": "10", "price": "20", "src_line": 1}], party=s.c1, src=s.sale2)
        d2 = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}[s.sale2]
        self.assertEqual((D(d2["invoiceable"]), D(d2["invoiced"]), D(d2["pending"]), D(d2["over_invoiced"]), d2["invoice_state"]), (400, 600, 0, 200, "over"))
        self.refused(409, "待开票金额只有 0.00", self.register, s, "sales", s.c1, "FP-MORE", [(s.sale2, "0.01")])

        # 同一客户还有第三张未开票销售单 200：汇总应如实反映待开 200 且超额需冲减 200（两笔不互相掩盖）
        s.doc("sale", [(s.p, 10, 20)], party=s.c1)
        sm = {r["party"]: r for r in s.get("/invoices/summary", side="sales")["rows"]}[s.c1]
        self.assertEqual((D(sm["invoiceable"]), D(sm["invoiced"]), D(sm["pending"]), D(sm["over_invoiced"])), (900, 900, 200, 200))
        self.assertTrue(sm["needs_offset"])
        self.assertEqual([r["party"] for r in s.get("/invoices/summary", side="sales", state="over")["rows"]], [s.c1])
        self.assertEqual([r["id"] for r in s.get("/invoices/docs", side="sales", state="over")["rows"]], [s.sale2])

        # 历史列表中也能标记该笔发票对应单据已超额
        h_row = next(r for r in s.get("/invoices", side="sales")["rows"] if r["id"] == inv2["id"])
        self.assertTrue(h_row["over_invoiced"])

        # 撤销超额发票后恢复 400 可开
        s.post("/invoices/void", {"ids": [inv2["id"]]})
        d2_after = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}[s.sale2]
        self.assertEqual((D(d2_after["pending"]), D(d2_after["over_invoiced"])), (400, 0))

        # 3) 无原单退货作为往来冲减提示，不扣错具体单据、不产生负待开
        s.doc("sale_return", [(s.p, 2, 20)], party=s.c2)
        sm_c2 = {r["party"]: r for r in s.get("/invoices/summary", side="sales")["rows"]}[s.c2]
        self.assertEqual((D(sm_c2["pending"]), D(sm_c2["unlinked_returned"]), sm_c2["needs_offset"]), (200, 40, True))

        # 4) 进货侧同样支持先开票后退货识别超额
        self.register(s, "purchases", s.v1, "PFP-1", [(s.buy2, 500)])
        s.doc("purchase_return", [{"product": s.p, "qty": "15", "price": "10", "src_line": 1}], party=s.v1, src=s.buy2)
        pb = {r["id"]: r for r in s.get("/invoices/docs", side="purchases", party=s.v1)["rows"]}[s.buy2]
        self.assertEqual((D(pb["invoiceable"]), D(pb["invoiced"]), D(pb["pending"]), D(pb["over_invoiced"]), pb["invoice_state"]), (350, 500, 0, 150, "over"))
        check(self, s.id)

    def test_validation_boundaries_and_atomicity(self):
        """草稿、作废、非购销单、跨方向、跨往来、超额、金额不符必须拒绝且原子回滚。"""
        s = self.make_shop()
        draft = s.doc("sale", [(s.p, 5, 20)], party=s.c1, approve=False)
        voided = s.doc("sale", [(s.p, 5, 20)], party=s.c1)
        s.act(voided, "void")
        order = s.doc("sale_order", [(s.p, 5, 20)], party=s.c1)
        ret = s.doc("sale_return", [(s.p, 1, 20)], party=s.c1)

        # 草稿、作废、订单、退货单均不出现在可开票列表
        ids = {r["id"] for r in s.get("/invoices/docs", side="sales")["rows"]}
        self.assertFalse(ids & {draft, voided, order, ret})

        # 各种越界登记全被拒
        self.refused(409, "还没审核", self.register, s, "sales", s.c1, "F1", [(s.sale1, 100), (draft, 50)])
        self.refused(409, "已作废", self.register, s, "sales", s.c1, "F2", [(voided, 50)])
        self.refused(409, "不是销售单", self.register, s, "sales", s.c1, "F3", [(order, 50)])
        self.refused(409, "不是销售单", self.register, s, "sales", s.c1, "F4", [(ret, 10)])
        self.refused(409, "不是销售单", self.register, s, "sales", s.c1, "F5", [(s.buy1, 100)])
        self.refused(409, "不属于当前往来单位", self.register, s, "sales", s.c1, "F6", [(s.sale1, 100), (s.sale_other, 50)])
        self.refused(422, "往来单位类型不对", self.register, s, "sales", s.v1, "F7", [(s.buy1, 100)])
        self.refused(422, "不一致", self.register, s, "sales", s.c1, "F8", [(s.sale1, 100)], amount="120")
        self.refused(422, "不能重复", self.register, s, "sales", s.c1, "F9", [(s.sale1, 50), (s.sale1, 50)])
        self.refused(422, "大于 0", self.register, s, "sales", s.c1, "F10", [(s.sale1, 0)])
        self.refused(422, "发票号", self.register, s, "sales", s.c1, "   ", [(s.sale1, 50)])
        self.refused(422, "勾选", self.register, s, "sales", s.c1, "F-EMPTY", [])
        self.refused(422, "选择", s.post, "/invoices/void", {"ids": []})
        # 结账日期保护：不能登记或撤销已结账日期的发票，但结账后日期仍可登记旧单发票
        inv_old = self.register(s, "sales", s.c1, "LOCK-OLD", [(s.sale1, 50)], date="2026-01-15")["id"]
        s.put("/settings", {"lock_date": "2026-01-31"})
        self.refused(409, "已经结账", self.register, s, "sales", s.c1, "LOCK-NO", [(s.sale1, 50)], date="2026-01-20")
        self.refused(409, "已经结账", s.post, "/invoices/void", {"ids": [inv_old]})
        inv_new = self.register(s, "sales", s.c1, "LOCK-OK", [(s.sale1, 50)], date=s.today)["id"]
        s.post("/invoices/void", {"ids": [inv_new]})
        s.put("/settings", {"lock_date": ""})
        s.post("/invoices/void", {"ids": [inv_old]})
        # 原子性：第一张合法、第二张超额 -> 整批回滚
        e = self.refused(409, "待开票金额只有", self.register, s, "sales", s.c1, "F11", [(s.sale1, 100), (s.sale2, 999)])
        self.assertEqual(e.body.get("code"), "over")
        self.assertEqual(s.get("/invoices", side="sales", status="done")["count"], 0)
        self.assertEqual(D({r["id"]: r for r in s.get("/invoices/docs", side="sales")["rows"]}[s.sale1]["invoiced"]), 0)

    def test_permissions_and_cost_gate(self):
        """权限组合与进货成本门禁：缺 cash.view/sale.view/buy.view/cash.edit 或无成本权限均被拒绝。"""
        s = self.make_shop()
        inv_s = self.register(s, "sales", s.c1, "S-PERM", [(s.sale1, 100)])["id"]
        inv_p = self.register(s, "purchases", s.v1, "P-PERM", [(s.buy1, 200)])["id"]

        # 缺 cash.view
        no_cash = s.staff("sales", perms=["sale.view", "buy.view"], see_cost=True, own_only=False)
        self.refused(403, "资金和往来账", no_cash.get, "/invoices/summary", side="sales")
        self.refused(403, "资金和往来账", no_cash.get, "/invoices", side="purchases")

        # 缺 sale.view / 缺 buy.view
        no_sale = s.staff("sales", perms=["cash.view", "cash.edit", "buy.view"], see_cost=True, own_only=False)
        self.refused(403, "查看销售单", no_sale.get, "/invoices/docs", side="sales")
        self.refused(403, "查看销售单", self.register, no_sale, "sales", s.c1, "NO-S", [(s.sale1, 10)])
        self.assertGreater(no_sale.get("/invoices/docs", side="purchases")["count"], 0)

        no_buy = s.staff("sales", perms=["cash.view", "cash.edit", "sale.view"], see_cost=True, own_only=False)
        self.refused(403, "查看进货单", no_buy.get, "/invoices/docs", side="purchases")
        self.refused(403, "查看进货单", no_buy.post, "/invoices/void", {"ids": [inv_p]})

        # 只读（无 cash.edit）
        readonly = s.staff("sales", perms=["cash.view", "sale.view", "buy.view"], see_cost=True, own_only=False)
        self.assertGreater(readonly.get("/invoices", side="sales")["count"], 0)
        self.assertGreater(readonly.get("/invoices", side="purchases")["count"], 0)
        self.refused(403, "登记收付款", self.register, readonly, "sales", s.c1, "RO-1", [(s.sale1, 10)])
        self.refused(403, "登记收付款", readonly.post, "/invoices/void", {"ids": [inv_s]})

        # 禁成本（店长无 see_cost）：销售可读写，进货全部 403
        s.put(f"/members/{no_cash.account}", {"name": "off", "role": "sales", "active": False})
        mgr = s.staff("manager")
        self.assertGreater(mgr.get("/invoices/summary", side="sales")["count"], 0)
        self.refused(403, "成本", mgr.get, "/invoices/summary", side="purchases")
        self.refused(403, "成本", mgr.get, "/invoices/docs", side="purchases")
        self.refused(403, "成本", mgr.get, "/invoices", side="purchases")
        self.refused(403, "成本", mgr.get, f"/invoices/{inv_p}")
        self.refused(403, "成本", self.register, mgr, "purchases", s.v1, "NO-COST", [(s.buy1, 10)])
        self.refused(403, "成本", mgr.post, "/invoices/void", {"ids": [inv_p]})
        # 撤销方向不一致也要拒绝
        self.refused(409, "方向", s.post, "/invoices/void", {"ids": [inv_s], "side": "purchases"})

    def test_warehouse_own_and_cross_tenant(self):
        """限仓（含空仓列表无授权）、仅本人（含进货 salesman IS NULL 边界）与跨企业隔离。"""
        s = self.make_shop()
        wh2 = s.warehouse("分仓")
        s.doc("transfer", [(s.p, 30)], to_warehouse=wh2)
        sale_wh2 = s.doc("sale", [(s.p, 10, 20)], party=s.c1, warehouse=wh2)       # 200
        buy_wh2 = s.doc("purchase", [(s.p, 10, 10)], party=s.v1, warehouse=wh2)    # 100

        inv_s_wh1 = self.register(s, "sales", s.c1, "S-WH1", [(s.sale1, 100)])["id"]
        inv_s_wh2 = self.register(s, "sales", s.c1, "S-WH2", [(sale_wh2, 100)])["id"]
        inv_s_mix = self.register(s, "sales", s.c1, "S-MIX", [(s.sale1, 50), (sale_wh2, 50)])["id"]
        inv_p_wh1 = self.register(s, "purchases", s.v1, "P-WH1", [(s.buy1, 200)])["id"]

        # 1) 限仓：仅管分仓 wh2，看不到 wh1 和跨仓混合发票，也不能登记或撤销
        wh_user = s.staff("finance", warehouses=[wh2])
        self.assertEqual([r["id"] for r in wh_user.get("/invoices/docs", side="sales")["rows"]], [sale_wh2])
        self.assertEqual([r["id"] for r in wh_user.get("/invoices/docs", side="purchases")["rows"]], [buy_wh2])
        self.assertEqual([r["id"] for r in wh_user.get("/invoices", side="sales")["rows"]], [inv_s_wh2])
        self.refused(403, "仓库", wh_user.get, f"/invoices/{inv_s_wh1}")
        self.refused(403, "仓库", wh_user.get, f"/invoices/{inv_s_mix}")
        self.refused(403, "仓库", self.register, wh_user, "sales", s.c1, "BAD-WH", [(s.sale1, 10)])
        self.refused(403, "仓库", self.register, wh_user, "sales", s.c1, "BAD-MIX", [(sale_wh2, 10), (s.sale1, 10)])
        self.refused(403, "仓库", wh_user.post, "/invoices/void", {"ids": [inv_s_wh2, inv_s_mix]})
        self.assertEqual(s.get(f"/invoices/{inv_s_wh2}")["status"], "done")      # 批量撤销原子失败，wh2 那张也未被撤销
        wh_own = self.register(wh_user, "sales", s.c1, "WH2-OK", [(sale_wh2, 20)])["id"]
        wh_user.post("/invoices/void", {"ids": [wh_own]})

        # 2) 空仓库列表 warehouses=[] 必须是无授权（绝非全仓库！）
        empty_wh = s.staff("finance", warehouses=[])
        self.assertEqual(empty_wh.get("/invoices/summary", side="sales")["count"], 0)
        self.assertEqual(empty_wh.get("/invoices/docs", side="sales")["count"], 0)
        self.assertEqual(empty_wh.get("/invoices", side="sales")["count"], 0)
        self.assertEqual(empty_wh.get("/invoices/docs", side="purchases")["count"], 0)
        self.refused(403, "仓库", empty_wh.get, f"/invoices/{inv_s_wh1}")
        self.refused(403, "仓库", self.register, empty_wh, "sales", s.c1, "EMPTY-WH", [(s.sale1, 10)])
        self.refused(403, "仓库", empty_wh.post, "/invoices/void", {"ids": [inv_s_wh1]})

        # 3) 仅本人（own_only=True），同时覆盖销售和进货（进货单 salesman 为 NULL）
        a = s.staff("sales", perms=["sale.view", "sale.edit", "buy.view", "buy.edit", "cash.view", "cash.edit", "customer.edit"], see_cost=True, own_only=True)
        b = s.staff("sales", perms=["sale.view", "sale.edit", "cash.view", "cash.edit", "customer.edit"], own_only=True)
        c_b = b.post("/parties", {"kind": "customer", "name": "乙专属客户"})["id"]
        sale_a = s.doc("sale", [(s.p, 5, 20)], who=a, party=s.c1)          # 100
        sale_b = s.doc("sale", [(s.p, 5, 20)], who=b, party=c_b)           # 100
        buy_a = s.doc("purchase", [(s.p, 5, 10)], who=a, party=s.v1)       # 50
        self.assertEqual([r["id"] for r in a.get("/invoices/docs", side="sales")["rows"]], [sale_a])
        self.assertEqual([r["id"] for r in a.get("/invoices/docs", side="purchases")["rows"]], [buy_a])
        self.assertEqual(a.get("/invoices", side="purchases")["count"], 0)   # 不能看到老板的进货发票 inv_p_wh1
        self.refused(403, "不是你经手的", a.get, f"/invoices/{inv_p_wh1}")
        self.refused(403, "不是你经手的", self.register, a, "sales", s.c1, "OWN-NO1", [(s.sale1, 10)])
        self.refused(403, "不归你管", self.register, a, "sales", c_b, "OWN-NO2", [(sale_b, 10)])
        # 老板替 A 的单登记发票：A 可看到，但不能撤销老板登记的发票
        boss_on_a = self.register(s, "sales", s.c1, "BOSS-A", [(sale_a, 30)])["id"]
        self.assertEqual(a.get(f"/invoices/{boss_on_a}")["can_void"], False)
        self.refused(403, "不是你经手的", a.post, "/invoices/void", {"ids": [boss_on_a]})
        # 老板把 A 的单和老板自己的单合开一张：A 看不到也撤不了
        boss_mix = self.register(s, "sales", s.c1, "BOSS-MIX", [(sale_a, 10), (s.sale1, 10)])["id"]
        self.assertNotIn(boss_mix, [r["id"] for r in a.get("/invoices", side="sales")["rows"]])
        self.refused(403, "不是你经手的", a.get, f"/invoices/{boss_mix}")
        # A 自己登记并撤销自己单据的销售与进货发票：允许
        a_inv = self.register(a, "sales", s.c1, "A-OK", [(sale_a, 40)])["id"]
        a_pinv = self.register(a, "purchases", s.v1, "AP-OK", [(buy_a, 50)])["id"]
        self.assertEqual(a.get(f"/invoices/{a_inv}")["can_void"], True)
        a.post("/invoices/void", {"ids": [a_inv, a_pinv]})

        # 4) 跨企业隔离
        other = Shop("另一家企业")
        op = other.product("他司商品", buy_price="5", trade_price="10")
        oc = other.party("customer", "他司客户")
        other.doc("purchase", [(op, 10, 5)], party=other.party("supplier", "他司供"))
        osale = other.doc("sale", [(op, 5, 10)], party=oc)
        oinv = self.register(other, "sales", oc, "OTHER-1", [(osale, 20)])["id"]
        self.assertEqual(other.get("/invoices", side="sales")["count"], 1)
        self.refused(404, "找不到", other.get, f"/invoices/{inv_s_wh1}")
        self.refused(404, "找不到", self.register, other, "sales", s.c1, "CROSS-1", [(s.sale1, 10)])
        self.refused(404, "不存在", self.register, other, "sales", oc, "CROSS-2", [(s.sale1, 10)])
        self.refused(404, "不存在", other.post, "/invoices/void", {"ids": [oinv, inv_s_wh1]})
        self.assertEqual(other.get(f"/invoices/{oinv}")["status"], "done")      # 原子回滚

    def test_idempotency_and_concurrency_over_invoice_guard(self):
        """重复请求幂等、篡改内容拒绝、并发超额防护与反向批量撤销无死锁。"""
        s = self.make_shop()
        DeadlockWatch.seen = 0
        team = []
        for _ in range(16):
            c = Client()
            c.http.cookies = s.http.cookies
            team.append(c)

        # 1) 同 key 并发 12 次提交：只创建 1 条发票
        same_key = uuid.uuid4().hex
        body = {"key": same_key, "side": "sales", "party": s.c1, "no": "IDEM-001", "items": [{"doc": s.sale1, "amount": "100"}]}
        got = crowd(12, lambda i: team[i].post("/invoices", body)["id"])
        self.assertEqual(len(set(got)), 1)
        inv_id = got[0]
        again = s.post("/invoices", body)
        self.assertTrue(again.get("repeated"))
        self.assertEqual(again["id"], inv_id)
        # 同 key 改金额重发 -> 409 repeated
        bad = self.refused(409, "没有存进去", s.post, "/invoices", body | {"items": [{"doc": s.sale1, "amount": "120"}]})
        self.assertEqual(bad.body.get("code"), "repeated")

        # 2) 并发超额防护：sale2 总额 600，16 个并发请求各开 100 -> 恰好 6 个成功，10 个 409
        res = crowd(16, lambda i: "ok" if team[i].post("/invoices", {
            "key": uuid.uuid4().hex, "side": "sales", "party": s.c1, "no": f"CONC-{i}",
            "items": [{"doc": s.sale2, "amount": "100"}],
        }) else None)
        self.assertEqual(Counter(res), {"ok": 6, 409: 10})
        d2 = {r["id"]: r for r in s.get("/invoices/docs", side="sales", party=s.c1)["rows"]}[s.sale2]
        self.assertEqual((D(d2["invoiced"]), D(d2["pending"]), D(d2["over_invoiced"])), (600, 0, 0))

        # 3) 批量撤销幂等 + 跨单位反序并发撤销无死锁
        inv_c1 = self.register(s, "sales", s.c1, "LOCK-C1", [(s.sale1, 50)])["id"]
        inv_c2 = self.register(s, "sales", s.c2, "LOCK-C2", [(s.sale_other, 50)])["id"]
        vgot = crowd(10, lambda i: team[i].post("/invoices/void", {
            "ids": [inv_c1, inv_c2] if i % 2 == 0 else [inv_c2, inv_c1],
            "reason": f"并发{i}",
        })["count"])
        self.assertEqual(sum(vgot), 2)          # 精确只有 2 次有效状态翻转，其余均幂等跳过
        self.assertEqual(s.post("/invoices/void", {"ids": [inv_c1, inv_c2]})["already_void"], sorted([inv_c1, inv_c2]))
        logs_c1 = [r for r in s.get("/logs", q="LOCK-C1")["rows"] if r["action"] == "撤销销售发票"]
        self.assertEqual(len(logs_c1), 1)       # 不重复写撤销日志
        self.assertEqual(DeadlockWatch.seen, 0, "并发发票操作出现了死锁")
        check(self, s.id)

    def test_engine_guard_helpers(self):
        """原单反审核和作废检查。有有效发票时拦截且不泄金额，撤销后放行。"""
        s = self.make_shop()

        async def check_helper(doc_id: int):
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await db._prepare(conn)
                async with conn.transaction():
                    me = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    w = db.Work(conn, s.id, s.account, dict(me))
                    found = await invoices.active_invoices_for_doc(w, doc_id)
                    try:
                        await invoices.ensure_doc_not_invoiced(w, doc_id, action="反审核")
                        return found, None
                    except Stop as e:
                        return found, e
            finally:
                await conn.close()

        found, err = asyncio.run(check_helper(s.buy1))
        self.assertEqual((found, err), ([], None))

        inv = self.register(s, "purchases", s.v1, "GUARD-001", [(s.buy1, 333)])["id"]
        found, err = asyncio.run(check_helper(s.buy1))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["no"], "GUARD-001")
        self.assertIsNotNone(err)
        self.assertEqual(err.status, 409)
        self.assertEqual(err.extra.get("code"), "invoiced")
        self.assertIn("GUARD-001", err.message)
        self.assertNotIn("333", err.message)       # 不在原单拦截报错里泄露进货发票金额

        for action in ("unapprove", "void"):
            refused = self.refused(409, "已有有效发票登记", s.act, s.buy1, action)
            self.assertEqual(refused.body["code"], "invoiced")
        self.assertEqual(s.get(f"/docs/{s.buy1}")["status"], "done")
        s.post("/invoices/void", {"ids": [inv]})
        found, err = asyncio.run(check_helper(s.buy1))
        self.assertEqual((found, err), ([], None))

        s.act(s.buy1, "unapprove")
        self.assertEqual(s.get(f"/docs/{s.buy1}")["status"], "draft")
        check(self, s.id)

    def test_full_amount_retry_follows_current_scope(self):
        s = self.make_shop()
        u = s.staff("finance", warehouses=[s.wh])
        body = dict(key=uuid.uuid4().hex, side="sales", no="重试-001", party=s.c1,
                    items=[dict(doc=s.sale1, amount="400")])
        team = [Client() for _ in range(8)]
        for client in team:
            client.http.cookies = u.http.cookies
        got = crowd(len(team), lambda i: team[i].post("/invoices", body)["id"])
        inv = u.post("/invoices", body)
        self.assertTrue(inv["repeated"])
        self.assertEqual(got, [inv["id"]] * len(team))
        self.assertEqual(s.get("/invoices", side="sales")["count"], 1)
        rows("UPDATE member SET warehouses = '{}' WHERE company = $1 AND account = $2", s.id, u.account)
        err = self.refused(409, "请求编号已被使用", u.post, "/invoices", body)
        self.assertFalse({"id", "no", "amount"}.intersection(err.body))

    def test_minimal_privileges_rls_move_and_restore(self):
        """erp_app 最小权限、RLS 隔离，以及搬库与单企业恢复兼容。"""
        s = self.make_shop()
        other = Shop("他司")
        inv_id = self.register(s, "sales", s.c1, "MV-001", [(s.sale1, 150), (s.sale2, 250)])["id"]

        # 1) erp_app 不能 DELETE invoice/invoice_doc，不能篡改金额/单号，不能跨公司读取
        async def probe_db():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("DELETE FROM invoice WHERE id = $1", inv_id)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("DELETE FROM invoice_doc WHERE invoice = $1", inv_id)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("UPDATE invoice SET amount = 1 WHERE id = $1", inv_id)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                    with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("UPDATE invoice_doc SET amount = 1 WHERE invoice = $1", inv_id)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.company', $1, true)", str(other.id))
                    self.assertEqual(await conn.fetchval("SELECT count(*) FROM invoice WHERE id = $1", inv_id), 0)
                    self.assertEqual(await conn.fetchval("SELECT count(*) FROM invoice_doc WHERE invoice = $1", inv_id), 0)
            finally:
                await conn.close()
        asyncio.run(probe_db())

        # 2) 搬库到 biz1 再搬回 biz0
        before = s.get(f"/invoices/{inv_id}")
        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(s.get(f"/invoices/{inv_id}"), before)
        inv_on_biz1 = self.register(s, "sales", s.c1, "MV-002", [(s.sale1, 50)])["id"]
        self.assertGreater(inv_on_biz1, 10 ** 12)
        for name, sql in CHECKS.items():
            self.assertFalse(rows(sql, s.id, db_name="biz1"), name)
        asyncio.run(move(s.id, "biz0"))
        self.assertEqual(s.get("/invoices", side="sales")["count"], 2)

        # 3) 备份到 biz1 后再改动，再用单企业恢复还原
        async def backup():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()
        asyncio.run(backup())
        s.post("/invoices/void", {"ids": [inv_id]})
        self.assertEqual(s.get(f"/invoices/{inv_id}")["status"], "void")
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        company = s.get("/me")["company"]
        if "generation" in company:
            s.http.headers["X-ERP-Book"] = str(company["generation"])
        self.assertEqual(s.get(f"/invoices/{inv_id}")["status"], "done")
        self.assertEqual(s.get("/invoices", side="sales")["count"], 2)
        check(self, s.id)

    def test_filters_pagination_and_cross_date_return_invoice(self):
        """按日期、关键字、仓库、状态筛选及分页准确；跨日期退货与开票仍准确反映在原单上。"""
        s = self.make_shop()
        d_old = s.doc("sale", [(s.p, 10, 20)], party=s.c1, date="2026-01-10")       # 200
        # 2 月退货、3 月开票
        s.doc("sale_return", [{"product": s.p, "qty": "2", "price": "20", "src_line": 1}], party=s.c1, src=d_old, date="2026-02-05")
        inv = self.register(s, "sales", s.c1, "DATE-001", [(d_old, 100)], date="2026-03-01", note="跨期开票")

        # 仅查 1 月单据：应准确带出 2 月退货 40 与 3 月已开票 100 -> 可开 160，待开 60
        jan = s.get("/invoices/docs", side="sales", since="2026-01-01", until="2026-01-31")
        self.assertEqual([r["id"] for r in jan["rows"]], [d_old])
        row = jan["rows"][0]
        self.assertEqual((D(row["returned"]), D(row["invoiceable"]), D(row["invoiced"]), D(row["pending"])), (40, 160, 100, 60))

        # 仅查 1 月汇总：同理
        jan_sm = s.get("/invoices/summary", side="sales", since="2026-01-01", until="2026-01-31")
        self.assertEqual(jan_sm["count"], 1)
        self.assertEqual((D(jan_sm["returned"]), D(jan_sm["invoiceable"]), D(jan_sm["invoiced"]), D(jan_sm["pending"])), (40, 160, 100, 60))

        # 历史查询按发票日期、单号、备注搜索与分页
        self.assertEqual(s.get("/invoices", side="sales", since="2026-03-01", until="2026-03-31")["count"], 1)
        self.assertEqual(s.get("/invoices", side="sales", since="2026-01-01", until="2026-01-31")["count"], 0)
        doc_no = row["no"]
        self.assertEqual([r["id"] for r in s.get("/invoices", side="sales", q=doc_no)["rows"]], [inv["id"]])
        self.assertEqual([r["id"] for r in s.get("/invoices", side="sales", q="跨期")["rows"]], [inv["id"]])
        self.assertEqual(s.get("/invoices/docs", side="sales", page=1, size=1)["rows"][0]["id"] != s.get("/invoices/docs", side="sales", page=2, size=1)["rows"][0]["id"], True)


if __name__ == "__main__":
    unittest.main()
