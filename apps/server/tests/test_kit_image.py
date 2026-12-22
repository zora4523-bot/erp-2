"""商品套餐图像与未使用套餐安全移除验收测试。"""
import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import asyncpg

from .support import DB, Client, Fail, Shop, check, rows

from erp.move import copy, move, restore  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 32
SECRET = {"cost", "buy_price", "profit", "gross", "stock_value", "all_value", "last"}


def keys(x) -> set[str]:
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys(v)}
    return {k for v in x for k in keys(v)} if isinstance(x, list) else set()


class KitImageAndRemove(unittest.TestCase):
    def refused(self, status, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])
        return e.exception

    def setup_shop(self, name="套餐图像测试"):
        s = Shop(name)
        s.cat = s.post("/categories", {"name": "组合礼盒"})["id"]
        s.a = s.product("乌龙茶", unit="瓶", buy_price="2", trade_price="10", retail_price="12", min_price="8")
        s.b = s.product("苏打饼", unit="盒", buy_price="3", trade_price="20", retail_price="24", min_price="15")
        s.supplier = s.party("supplier", "供货商甲")
        s.buyer = s.party("customer", "客户甲")
        s.doc("purchase", [(s.a, 50, 2), (s.b, 50, 3)], party=s.supplier)
        return s

    def upload(self, client, raw=PNG) -> int:
        return client.call("POST", "/files", content=raw)["id"]

    def kit_body(self, s, **kw):
        body = {
            "name": "下午茶套餐",
            "trade_price": "36",
            "retail_price": "43.2",
            "items": [{"product": s.a, "qty": "2"}, {"product": s.b, "qty": "1"}],
        }
        body.update(kw)
        return body

    def test_kit_image_crud_list_detail_preview_and_replace(self):
        """套餐图片上传、绑定、列表/详情/条码读取、换图、移除图片与销售只读预览。"""
        s = self.setup_shop()
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)
        img3 = self.upload(s, WEBP)

        # 新建带图套餐
        created = s.post("/product-kits", self.kit_body(s, category=s.cat, barcode="690910000001", image=img1))
        kid = created["id"]
        self.assertEqual(created["image"], img1)
        self.assertEqual(created["version"], 1)

        # 列表、详情、条码查找都返回 image 与 used=False，不泄露成本字段
        listed = s.get("/product-kits")
        self.assertTrue(listed["can_manage"])
        self.assertTrue(listed["can_remove"])
        row = listed["rows"][0]
        self.assertEqual(row["id"], kid)
        self.assertEqual(row["image"], img1)
        self.assertFalse(row["used"])
        self.assertFalse(keys(listed) & SECRET)

        detail = s.get(f"/product-kits/{kid}")
        self.assertEqual(detail["image"], img1)
        self.assertFalse(detail["used"])
        self.assertEqual(s.get("/product-kits/barcode", barcode="690910000001")["image"], img1)
        self.assertEqual(s.get(f"/files/{img1}"), PNG)

        # 销售员只读套餐与图片预览
        sales = s.staff("sales")
        s_list = sales.get("/product-kits")
        self.assertFalse(s_list["can_manage"])
        self.assertFalse(s_list["can_remove"])
        self.assertEqual(s_list["rows"][0]["image"], img1)
        self.assertEqual(sales.get(f"/product-kits/{kid}")["image"], img1)
        self.assertEqual(sales.get(f"/files/{img1}"), PNG)

        # 更换套餐图片
        up1 = s.put(f"/product-kits/{kid}", self.kit_body(s, category=s.cat, barcode="690910000001", image=img2, version=detail["version"]))
        self.assertEqual(up1["image"], img2)
        self.assertEqual(up1["version"], 2)
        self.assertEqual(s.get(f"/product-kits/{kid}")["image"], img2)
        self.assertEqual(s.get(f"/files/{img2}"), JPG)

        # 显式传 image=None 移除套餐图片
        up2 = s.put(f"/product-kits/{kid}", self.kit_body(s, category=s.cat, barcode="690910000001", image=None, version=up1["version"]))
        self.assertIsNone(up2["image"])
        self.assertEqual(up2["version"], 3)
        self.assertIsNone(s.get(f"/product-kits/{kid}")["image"])
        self.assertIsNone(s.get("/product-kits")["rows"][0]["image"])

        # 再换成 WebP 图片，以及不带图新建
        up3 = s.put(f"/product-kits/{kid}", self.kit_body(s, category=s.cat, barcode="690910000001", image=img3, version=up2["version"]))
        self.assertEqual(up3["image"], img3)
        self.assertEqual(s.get(f"/files/{img3}"), WEBP)

        no_img = s.post("/product-kits", self.kit_body(s, name="无图套餐"))
        self.assertIsNone(no_img["image"])
        self.assertIsNone(s.get(f"/product-kits/{no_img['id']}")["image"])

    def test_kit_image_rejects_missing_invalid_and_cross_company_files(self):
        """拒绝不存在的文件、非法文件编号和其他企业的文件，并在数据库层验证复合外键。"""
        s1 = self.setup_shop("企业一")
        s2 = self.setup_shop("企业二")
        img1 = self.upload(s1, PNG)
        other_img = self.upload(s2, JPG)

        for bad in (0, -5, 99999999, other_img):
            self.refused(422, "图片", s1.post, "/product-kits", self.kit_body(s1, image=bad))

        kid = s1.post("/product-kits", self.kit_body(s1, image=img1))["id"]
        for bad in (0, -1, 99999999, other_img):
            self.refused(422, "图片", s1.put, f"/product-kits/{kid}", self.kit_body(s1, image=bad, version=1))
        # 失败修改不得破坏原图与版本号
        det = s1.get(f"/product-kits/{kid}")
        self.assertEqual(det["image"], img1)
        self.assertEqual(det["version"], 1)

        # 数据库复合外键直接阻断跨企业文件引用，并确认遵循 link_business_row 命名
        async def check_fk():
            conn = await asyncpg.connect(DB.url("erp_owner", "biz0"))
            try:
                fk = await conn.fetchrow(
                    """SELECT c.conname, c.confrelid::regclass::text AS parent
                    FROM pg_constraint c
                    WHERE c.conrelid = 'product_kit'::regclass AND c.contype = 'f' AND c.conname = 'business_link_image'"""
                )
                self.assertIsNotNone(fk)
                self.assertEqual(fk["parent"], "file")
                with self.assertRaises(asyncpg.ForeignKeyViolationError):
                    async with conn.transaction():
                        await conn.execute(
                            "UPDATE product_kit SET image = $2 WHERE company = $1 AND id = $3",
                            s1.id, other_img, kid,
                        )
            finally:
                await conn.close()
        asyncio.run(check_fk())

    def test_old_client_edit_preserves_image_and_version_retry(self):
        """旧客户端编辑不传 image 不能删图；更新必须版本校验且重复提交不失效。"""
        s = self.setup_shop()
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)
        key = uuid.uuid4().hex

        # 新建幂等：同 key 同图返回 repeated，同 key 换图拒绝
        create_payload = self.kit_body(s, key=key, image=img1)
        r1 = s.post("/product-kits", create_payload)
        r2 = s.post("/product-kits", create_payload)
        self.assertEqual(r1["id"], r2["id"])
        self.assertEqual(r2["image"], img1)
        self.assertTrue(r2.get("repeated"))
        e_rep = self.refused(409, "已经保存", s.post, "/product-kits", create_payload | {"image": img2})
        self.assertEqual(e_rep.body.get("code"), "repeated")
        self.refused(409, "已经保存", s.post, "/product-kits", create_payload | {"image": None})

        kid = r1["id"]

        # 旧版客户端编辑：请求体根本不包含 image 字段 -> 保留 img1
        old_client_body = self.kit_body(s, name="旧客户端改名", version=1)
        self.assertNotIn("image", old_client_body)
        ed1 = s.put(f"/product-kits/{kid}", old_client_body)
        self.assertEqual(ed1["version"], 2)
        self.assertEqual(ed1["image"], img1)
        self.assertEqual(s.get(f"/product-kits/{kid}")["image"], img1)

        # 旧客户端网络超时后重复提交同一个 PUT（携带原 version=1）-> 幂等成功，不报错、不升版本、不删图
        ed1_retry = s.put(f"/product-kits/{kid}", old_client_body)
        self.assertTrue(ed1_retry.get("repeated"))
        self.assertEqual(ed1_retry["version"], 2)
        self.assertEqual(ed1_retry["image"], img1)

        # 旧客户端未传 version 也未传 image -> 仍保留 img1
        ed_novers = s.put(f"/product-kits/{kid}", self.kit_body(s, name="旧客户端无版本改名"))
        self.assertEqual(ed_novers["version"], 3)
        self.assertEqual(ed_novers["image"], img1)

        # 新客户端换图并校验版本与重复提交
        replace_body = self.kit_body(s, name="换图版本", image=img2, version=3, key=uuid.uuid4().hex)
        ed2 = s.put(f"/product-kits/{kid}", replace_body)
        self.assertEqual(ed2["version"], 4)
        self.assertEqual(ed2["image"], img2)
        ed2_retry = s.put(f"/product-kits/{kid}", replace_body)
        self.assertTrue(ed2_retry.get("repeated"))
        self.assertEqual(ed2_retry["version"], 4)
        self.assertEqual(ed2_retry["image"], img2)

        # 过时版本但内容不同（改名或改图）必须拒绝 409 changed
        e_stale1 = self.refused(409, "刚刚改过", s.put, f"/product-kits/{kid}", self.kit_body(s, name="并发冲突", image=img2, version=3))
        self.assertEqual(e_stale1.body.get("code"), "changed")
        e_stale2 = self.refused(409, "刚刚改过", s.put, f"/product-kits/{kid}", self.kit_body(s, name="换图版本", image=img1, version=3))
        self.assertEqual(e_stale2.body.get("code"), "changed")

        # 停用状态切换后，旧版本的 PUT 不得被误判为重复提交；停用重试本身幂等
        off = s.post(f"/product-kits/{kid}/status", {"active": False, "version": 4})
        self.assertEqual(off["version"], 5)
        off_retry = s.post(f"/product-kits/{kid}/status", {"active": False, "version": 4})
        self.assertTrue(off_retry.get("repeated"))
        self.assertEqual(off_retry["version"], 5)
        self.refused(409, "刚刚改过", s.put, f"/product-kits/{kid}", replace_body)

        # 新客户端显式传 image=None 删图，并支持重试
        clear_body = self.kit_body(s, name="移除图片", image=None, active=False, version=5)
        ed3 = s.put(f"/product-kits/{kid}", clear_body)
        self.assertIsNone(ed3["image"])
        self.assertEqual(ed3["version"], 6)
        ed3_retry = s.put(f"/product-kits/{kid}", clear_body)
        self.assertTrue(ed3_retry.get("repeated"))
        self.assertIsNone(ed3_retry["image"])
        self.assertEqual(ed3_retry["version"], 6)

    def test_safe_remove_unused_kit_and_retry_defense(self):
        """店主确认移除未使用且已停用套餐：拒绝在用、缺确认/版本错误；软隐藏防重复新增并释放编号条码分类。"""
        s = self.setup_shop()
        img = self.upload(s, PNG)
        req_key = uuid.uuid4().hex
        create_body = self.kit_body(
            s,
            key=req_key,
            code="KIT-DEL-01",
            barcode="690920000001",
            category=s.cat,
            image=img,
        )
        created = s.post("/product-kits", create_body)
        kid = created["id"]

        # 在用套餐不允许移除
        self.refused(409, "先停用", s.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": True})
        # 缺少明确确认或缺少版本被拒绝
        self.refused(422, "确认", s.post, f"/product-kits/{kid}/remove", {"version": 1})
        self.refused(422, "确认", s.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": False})
        self.refused(422, "版本", s.post, f"/product-kits/{kid}/remove", {"confirm": True})

        # 先停用
        off = s.post(f"/product-kits/{kid}/status", {"active": False, "version": 1})
        self.assertEqual(off["version"], 2)

        # 过时版本不允许移除
        e_stale = self.refused(409, "刚刚改过", s.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": True})
        self.assertEqual(e_stale.body.get("code"), "changed")

        # 并发重复移除：全部成功（一次实际移除 + 其余幂等），无 500，只写一条移除日志
        def do_remove(_):
            c = Client().login(s.phone)
            return c.post(f"/product-kits/{kid}/remove", {"version": 2, "confirm": True, "key": uuid.uuid4().hex})

        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(do_remove, range(4)))
        self.assertTrue(all(r["removed"] and not r["active"] and r["version"] == 3 for r in results))
        self.assertEqual(sum(1 for r in results if not r.get("repeated")), 1)
        self.assertEqual(sum(1 for r in results if r.get("repeated")), 3)

        # 移除后再次重试（传移除前版本或移除后版本）仍幂等
        self.assertTrue(s.post(f"/product-kits/{kid}/remove", {"version": 2, "confirm": True}).get("repeated"))
        self.assertTrue(s.post(f"/product-kits/{kid}/remove", {"version": 3, "confirm": True}).get("repeated"))
        # 远古版本仍提示冲突
        self.refused(409, "刚刚改过", s.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": True})

        # 移除后在列表、详情、条码、编辑、启停、展开、销售单引用里均不可见/不可用
        self.assertEqual(s.get("/product-kits", active="true")["count"], 0)
        self.assertEqual(s.get("/product-kits", active="false")["count"], 0)
        self.refused(404, "找不到", s.get, f"/product-kits/{kid}")
        self.refused(404, "找不到", s.get, "/product-kits/barcode", barcode="690920000001")
        self.refused(404, "找不到", s.put, f"/product-kits/{kid}", self.kit_body(s, version=3))
        self.refused(404, "找不到", s.post, f"/product-kits/{kid}/status", {"active": True, "version": 3})
        self.refused(404, "找不到", s.post, f"/product-kits/{kid}/expand", {"price_type": "trade", "sets": "1"})
        self.refused(404, "不存在", s.post, "/docs", {
            "key": uuid.uuid4().hex, "type": "sale", "approve": True, "warehouse": s.wh, "party": s.buyer,
            "lines": [
                {"product": s.a, "unit": "瓶", "qty": "2", "price": "9", "rate": "100", "gift": False},
                {"product": s.b, "unit": "盒", "qty": "1", "price": "18", "rate": "100", "gift": False},
            ],
            "kits": [{"kit": kid, "version": 3, "sets": "1", "price_type": "trade", "first_line": 1, "last_line": 2}],
        })

        # 防御重试：用原创建 key 重放同一创建请求，不得新增第二条记录
        replay = s.post("/product-kits", create_body)
        self.assertEqual(replay["id"], kid)
        self.assertTrue(replay.get("repeated"))
        self.assertTrue(replay.get("removed"))
        self.assertEqual(s.get("/product-kits", active="true")["count"], 0)
        self.assertEqual(s.get("/product-kits", active="false")["count"], 0)
        self.assertEqual(rows("SELECT count(*) AS n FROM product_kit WHERE company = $1", s.id)[0]["n"], 1)
        # 用原创建 key 改内容重放也拒绝且不新增
        self.refused(409, "已移除", s.post, "/product-kits", create_body | {"name": "偷改名字"})
        self.assertEqual(rows("SELECT count(*) AS n FROM product_kit WHERE company = $1", s.id)[0]["n"], 1)

        # 数据库软删除行状态与最小权限核对
        db_row = rows("SELECT active, removed, barcode, category, image FROM product_kit WHERE company = $1 AND id = $2", s.id, kid)[0]
        self.assertEqual((db_row["active"], db_row["removed"], db_row["barcode"], db_row["category"], db_row["image"]), (False, True, "", None, None))
        self.assertEqual(rows("SELECT count(*) AS n FROM product_kit_item WHERE company = $1 AND kit = $2", s.id, kid)[0]["n"], 0)
        self.assertEqual(sum(1 for r in s.get("/logs")["rows"] if r["action"] == "移除商品套餐"), 1)

        # 移除后释放编号、条码和分类（商品与新套餐均可复用）
        s.call("DELETE", f"/categories/{s.cat}")
        recreated = s.post("/product-kits", self.kit_body(s, code="KIT-DEL-01", barcode="690920000001", name="复用编号条码的新套餐"))
        self.assertNotEqual(recreated["id"], kid)
        s.post(f"/product-kits/{recreated['id']}/status", {"active": False, "version": 1})
        s.post(f"/product-kits/{recreated['id']}/remove", {"version": 2, "confirm": True})
        p_reuse = s.product("复用条码的商品", barcode="690920000001")
        self.assertGreater(p_reuse, 0)

        # 数据库约束：erp_app 仍禁止物理 DELETE，且禁止 removed=true 与 active=true 共存
        async def check_db_guards():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                        await conn.execute("DELETE FROM product_kit WHERE id = $1", kid)
                with self.assertRaises(asyncpg.CheckViolationError):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true)", str(s.id))
                        await conn.execute("UPDATE product_kit SET active = true WHERE id = $1", kid)
            finally:
                await conn.close()
        asyncio.run(check_db_guards())

    def test_remove_denied_for_non_owner_roles_and_cross_company(self):
        """只有店主（owner）能移除未使用套餐；管理员、采购、店长、销售、仓管、财务及跨企业均被拒绝。"""
        s1 = self.setup_shop("主店")
        s2 = self.setup_shop("别家店")
        kid = s1.post("/product-kits", self.kit_body(s1, active=False))["id"]

        probe = s1.staff("admin")
        for role in ("admin", "buyer", "manager", "sales", "keeper", "finance"):
            s1.put(f"/members/{probe.account}", {"name": f"角色-{role}", "role": role, "active": True, "perms": None, "own_only": None, "warehouses": None})
            if role in ("admin", "buyer"):
                self.assertFalse(probe.get("/product-kits", active="false")["can_remove"], role)
            elif role in ("manager", "sales"):
                self.assertFalse(probe.get("/product-kits")["can_remove"], role)
            self.refused(403, "老板", probe.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": True})

        # 跨企业老板也不能移除他店套餐
        self.refused(404, "找不到", s2.post, f"/product-kits/{kid}/remove", {"version": 1, "confirm": True})

        # 原套餐完好
        self.assertEqual(s1.get(f"/product-kits/{kid}")["version"], 1)

    def test_historically_referenced_kit_cannot_be_removed(self):
        """已入账销售单、零售小票、草稿单、已作废单引用过的套餐均只能停用保留历史，严禁移除。"""
        s = self.setup_shop()
        img = self.upload(s, PNG)

        def make_kit(name):
            return s.post("/product-kits", self.kit_body(s, name=name, image=img))["id"]

        def expand_group(kid, price_type="trade"):
            q = s.post(f"/product-kits/{kid}/expand", {"price_type": price_type, "sets": "1", "warehouse": s.wh})
            return q["lines"], [{"kit": kid, "version": q["kit"]["version"], "sets": "1", "price_type": price_type, "first_line": 1, "last_line": len(q["lines"])}]

        # 1) 已审核销售单引用
        k_done = make_kit("已入账销售套餐")
        lines, kits = expand_group(k_done, "trade")
        sale_id = s.post("/docs", {"key": uuid.uuid4().hex, "type": "sale", "approve": True, "warehouse": s.wh, "party": s.buyer, "lines": lines, "kits": kits})["id"]

        # 2) 零售小票引用
        k_retail = make_kit("零售已结套餐")
        r_lines, r_kits = expand_group(k_retail, "retail")
        s.post("/retail/checkout", {"key": uuid.uuid4().hex, "type": "sale", "warehouse": s.wh, "party": s.buyer, "lines": r_lines, "kits": r_kits, "paid": "43.2", "paid_fund": s.funds["现金"]})

        # 3) 草稿销售单引用
        k_draft = make_kit("草稿引用套餐")
        d_lines, d_kits = expand_group(k_draft, "trade")
        s.post("/docs", {"key": uuid.uuid4().hex, "type": "sale", "approve": False, "warehouse": s.wh, "party": s.buyer, "lines": d_lines, "kits": d_kits})

        # 4) 已作废销售单引用（历史单据保留 doc_kit）
        k_void = make_kit("历史作废单套餐")
        v_lines, v_kits = expand_group(k_void, "trade")
        void_doc = s.post("/docs", {"key": uuid.uuid4().hex, "type": "sale", "approve": True, "warehouse": s.wh, "party": s.buyer, "lines": v_lines, "kits": v_kits})["id"]
        s.act(void_doc, "void")

        for kid in (k_done, k_retail, k_draft, k_void):
            det = s.get(f"/product-kits/{kid}")
            self.assertTrue(det["used"])
            off = s.post(f"/product-kits/{kid}/status", {"active": False, "version": det["version"]})
            self.refused(409, "已有单据引用", s.post, f"/product-kits/{kid}/remove", {"version": off["version"], "confirm": True})
            after = s.get(f"/product-kits/{kid}")
            self.assertFalse(after["active"])
            self.assertTrue(after["used"])
            self.assertEqual(after["image"], img)
            self.assertEqual(len(after["items"]), 2)

        # 历史销售单的套餐关联完整保留，全部账目勾稽通过
        self.assertEqual(s.get(f"/docs/{sale_id}")["kits"][0]["kit"], k_done)
        check(self, s.id)

    def test_move_and_restore_with_kit_image_and_removed_kit(self):
        """带图套餐、历史引用套餐和已软移除套餐在搬库与单企业恢复后状态与重试保护一致。"""
        s = self.setup_shop("搬库图像企业")
        img1 = self.upload(s, PNG)
        img2 = self.upload(s, JPG)

        k_live = s.post("/product-kits", self.kit_body(s, name="在用带图", code="MV-01", image=img1))["id"]
        removed_key = uuid.uuid4().hex
        removed_body = self.kit_body(s, name="已移除套餐", code="MV-DEL", barcode="690930000001", image=img2, key=removed_key, active=False)
        k_rem = s.post("/product-kits", removed_body)["id"]
        s.post(f"/product-kits/{k_rem}/remove", {"version": 1, "confirm": True})

        before_live = s.get(f"/product-kits/{k_live}")
        asyncio.run(move(s.id, "biz1"))
        self.assertEqual(s.get(f"/product-kits/{k_live}"), before_live)
        self.assertEqual(s.get(f"/files/{img1}"), PNG)
        self.refused(404, "找不到", s.get, f"/product-kits/{k_rem}")
        # 搬库后仍保留软删除记录的 key 防御重试
        replay = s.post("/product-kits", removed_body)
        self.assertEqual(replay["id"], k_rem)
        self.assertTrue(replay.get("repeated"))
        self.assertTrue(replay.get("removed"))

        asyncio.run(move(s.id, "biz0"))
        self.assertEqual(s.get(f"/product-kits/{k_live}"), before_live)

        # 备份到 biz1，再改动并恢复
        async def backup():
            a, b = [await asyncpg.connect(DB.url("erp_owner", n)) for n in ("biz0", "biz1")]
            try:
                await copy(a, b, s.id)
            finally:
                await a.close()
                await b.close()
        asyncio.run(backup())

        s.put(f"/product-kits/{k_live}", self.kit_body(s, name="恢复前删图", code="MV-01", image=None, version=1))
        self.assertIsNone(s.get(f"/product-kits/{k_live}")["image"])
        asyncio.run(restore(s.id, DB.url("erp_owner", "biz1"), lambda _: True))
        self.assertEqual(s.get(f"/product-kits/{k_live}"), before_live)
        self.assertEqual(s.get(f"/files/{img1}"), PNG)
        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
