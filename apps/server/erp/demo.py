"""示例企业：一家饮料批发部，最近 45 天的进货、销售、收付款。走的是和页面一样的程序，账都是真算出来的。"""
import datetime as dt
import random
import uuid
from decimal import Decimal as D

from . import catalog, docs, money
from .auth import MemberIn, add_member, create_company, make_password
from .db import platform, work

GOODS = [  # 名称, 规格, 分类, 单位, 大单位, 倍数, 进价, 批发价, 零售价, 卖得多不多
    ("农夫山泉饮用水", "550ml", "饮用水", "瓶", "箱", 24, "0.95", "1.2", "2", 9), ("怡宝纯净水", "555ml", "饮用水", "瓶", "箱", 24, "0.9", "1.15", "2", 8), ("百岁山矿泉水", "570ml", "饮用水", "瓶", "箱", 24, "1.75", "2.2", "3", 5),
    ("可口可乐", "500ml", "碳酸饮料", "瓶", "箱", 24, "2.05", "2.5", "3.5", 8), ("百事可乐", "500ml", "碳酸饮料", "瓶", "箱", 24, "2", "2.45", "3.5", 6), ("雪碧", "500ml", "碳酸饮料", "瓶", "箱", 24, "2.05", "2.5", "3.5", 6),
    ("康师傅冰红茶", "500ml", "茶饮料", "瓶", "箱", 15, "1.95", "2.4", "3", 7), ("东方树叶茉莉花茶", "500ml", "茶饮料", "瓶", "箱", 15, "3.4", "4.1", "5", 6), ("三得利乌龙茶", "500ml", "茶饮料", "瓶", "箱", 15, "3.3", "4", "5", 4),
    ("红牛维生素功能饮料", "250ml", "功能饮料", "罐", "箱", 24, "4.6", "5.3", "6", 6), ("东鹏特饮", "500ml", "功能饮料", "瓶", "箱", 24, "3.2", "3.9", "5", 8), ("脉动青柠", "600ml", "功能饮料", "瓶", "箱", 15, "3.1", "3.8", "5", 4),
    ("伊利纯牛奶", "250ml", "乳品", "盒", "箱", 16, "2.3", "2.75", "3.5", 5), ("旺仔牛奶", "245ml", "乳品", "罐", "箱", 12, "3.9", "4.6", "6", 4), ("青岛啤酒经典", "500ml", "啤酒", "罐", "箱", 12, "3.6", "4.3", "6", 5), ("雪花勇闯天涯", "500ml", "啤酒", "瓶", "箱", 12, "2.9", "3.6", "5", 5),
]
CUSTOMERS = [("王记超市", "王老板", "建设路 12 号"), ("惠民便利店", "李姐", "人民路 88 号"), ("阳光小学食堂", "陈主任", "学府街 3 号"), ("老张烧烤", "张师傅", "夜市 A06"), ("好邻居超市", "周老板", "幸福里小区南门"),
             ("金海湾酒店", "采购部刘经理", "滨江大道 200 号"), ("社区团购三站", "小赵", "和平里 5 栋"), ("顺达加油站", "孙站长", "国道 107 旁")]
HALF = "示例企业（没建完）"
SUPPLIERS = [("农夫山泉经销处", "吴经理", "0.95"), ("太古可乐配送中心", "郑经理", "2"), ("恒兴食品批发", "何老板", "3")]


async def make():
    plat = platform()
    made = await plat.fetchval("SELECT c.note FROM account a JOIN company c ON c.owner = a.id WHERE a.phone = '13800000000' ORDER BY c.id LIMIT 1")
    if made == HALF:
        print("上次建示例数据时中断了，内容不全。想重来就先停掉程序，删掉 .lab/pgdata 再启动")
    if made is not None:
        return
    today = await plat.fetchval("SELECT current_date")
    await plat.execute("INSERT INTO account(phone, name, password, vendor) VALUES ('13900000000', '厂商客服', $1, true) ON CONFLICT DO NOTHING", await make_password("demo1234"))
    boss, company = await create_company("13800000000", "demo1234", "林老板", "清源饮料批发部", 8, today.replace(year=today.year + 1, day=min(today.day, 28)), HALF)
    r = random.Random(20)
    key = lambda: uuid.UUID(int=r.getrandbits(128)).hex
    async with work(company, boss) as w:
        w.today = today - dt.timedelta(days=45)          # 期初都记在开始用系统的前一天
        for phone, name, role in (("13800000001", "小陈", "sales"), ("13800000002", "小黄", "sales"), ("13800000003", "老周", "keeper"), ("13800000004", "吴会计", "finance")):
            await add_member(w, MemberIn(phone=phone, name=name, password="demo1234", role=role))
        team = [x["account"] for x in await w.db.fetch("SELECT account FROM member WHERE role = 'sales' ORDER BY account")]
        main = await w.db.fetchval("SELECT id FROM warehouse")
        van = (await catalog.add_warehouse(w, catalog.WarehouseIn(name="送货车")))["id"]
        fund = {x["name"]: x["id"] for x in await w.db.fetch("SELECT id, name FROM fund")}
        item = {x["name"]: x["id"] for x in await w.db.fetch("SELECT id, name FROM cash_item")}
        await w.db.execute("UPDATE tenant SET settings = $1", {"print_phone": "0571-8888 0000", "print_address": "城北农贸市场 3 排 18 号", "print_foot": "货物请当面点清，如有破损请在当天联系。"})
        for name, amount in (("现金", 3000), ("微信", 8000), ("银行卡", 180000)):
            await money.adjust_fund(w, fund[name], money.AdjustIn(balance=D(amount), note="期初余额"))
        groups, goods = {}, []
        for i, (name, spec, cat, unit, big, factor, buy, trade, retail, hot) in enumerate(GOODS):
            if cat not in groups:
                groups[cat] = (await catalog.add_category(w, catalog.CategoryIn(name=cat, sort=len(groups))))["id"]
            ref = await catalog.save_product(w, catalog.ProductIn(name=name, spec=spec, category=groups[cat], unit=unit, barcode=f"69{20000000000 + i * 137:011d}", buy_price=D(buy), trade_price=D(trade), retail_price=D(retail), low_stock=D(factor * 5),
                                                                  units=[catalog.UnitIn(name=big, factor=D(factor), trade_price=(D(trade) * factor * D("0.97")).quantize(D("0.5")))]))
            goods.append({"id": ref, "unit": unit, "big": big, "factor": factor, "buy": D(buy), "trade": D(trade), "box": (D(trade) * factor * D("0.97")).quantize(D("0.5")), "retail": D(retail), "hot": hot})
        customers = [(await catalog.add_party(w, catalog.PartyIn(kind="customer", name=n, contact=c, phone=f"139{r.randrange(10 ** 8):08d}", address=a, salesman=team[i % 2], credit_limit=D(8000) if i % 3 == 0 else None, opening=D(r.choice([0, 0, 680, 1250])))))["id"]
                     for i, (n, c, a) in enumerate(CUSTOMERS)]
        suppliers = [(await catalog.add_party(w, catalog.PartyIn(kind="supplier", name=n, contact=c, phone=f"137{r.randrange(10 ** 8):08d}")))["id"] for n, c, _ in SUPPLIERS]
        walkin = await w.db.fetchval("SELECT id FROM party WHERE is_default")

    stock = {g["id"]: 0 for g in goods}

    async def buy(w, day, some):
        for s, ref in enumerate(suppliers):
            part = [g for i, g in enumerate(goods) if i % 3 == s and g in some]
            if part:
                lines = [docs.LineIn(product=g["id"], unit=g["big"], qty=D(r.randint(8, 12) * max(g["hot"] - 1, 2)), price=(g["buy"] * g["factor"] * D(r.choice(["1", "1", "0.98", "1.02"]))).quantize(D("0.01"))) for g in part]
                for g, x in zip(part, lines):
                    stock[g["id"]] += int(x.qty) * g["factor"]
                total = sum(x.qty * x.price for x in lines).quantize(D("0.01"))
                await docs.create(w, docs.DocIn(key=key(), type="purchase", date=day, party=ref, warehouse=main, lines=lines, approve=True, paid=total if r.random() < 0.4 else D(0), paid_fund=fund["银行卡"]))

    for back in range(44, -1, -1):
        day = today - dt.timedelta(days=back)
        async with work(company, boss) as w:
            low = goods if back == 44 else [g for g in goods if stock[g["id"]] < g["factor"] * g["hot"] * 4]
            if low and (back % 3 == 2 or back == 44):
                await buy(w, day, low)
        busy = 1.35 if day.weekday() in (4, 5) else 0.75 if day.weekday() == 0 else 1
        for n in range(int(r.randint(4, 8) * busy)):
            who = r.randrange(len(customers))
            seller = team[who % 2]
            retail = r.random() < 0.18
            async with work(company, boss if retail else seller) as w:
                lines = []
                for g in sorted({g["id"]: g for g in r.choices(goods, [g["hot"] for g in goods], k=r.randint(1, 5))}.values(), key=lambda g: g["id"]):
                    boxes = r.randint(1, 4) if retail else r.randint(1, 6)
                    if stock[g["id"]] < boxes * g["factor"]:
                        continue
                    stock[g["id"]] -= boxes if retail else boxes * g["factor"]
                    lines.append(docs.LineIn(product=g["id"], unit=g["unit"] if retail else g["big"], qty=D(boxes), price=g["retail"] if retail else g["box"]))
                if not lines:
                    continue
                total = sum(x.qty * x.price for x in lines).quantize(D("0.01"))
                cut = total % 1 if r.random() < 0.3 and not retail else D(0)
                pay = total if retail else r.choice([D(0), D(0), total - cut, D(100) if total > 150 else D(0)])
                # 示例销量随星期和月初费用变化。赊销会超额度时改为当场结清，仍走原销售员的审核与收款流程。
                if not retail and pay < total - cut:
                    available = await w.db.fetchval("SELECT credit_limit - balance FROM party WHERE id = $1", customers[who])
                    if available is not None and total - cut - pay > available:
                        pay = total - cut
                made = await docs.create(w, docs.DocIn(key=key(), type="sale", date=day, party=walkin if retail else customers[who], warehouse=main, lines=lines, discount=cut, paid=pay, paid_fund=fund[r.choice(["微信", "微信", "现金", "支付宝"])], approve=True))
                if r.random() < 0.05 and not retail and back:
                    x = lines[0]
                    stock[x.product] += next(g["factor"] for g in goods if g["id"] == x.product)
                    back_ = docs.DocIn(key=key(), type="sale_return", date=day, party=customers[who], warehouse=main, src=made["id"], note="包装破损", lines=[docs.LineIn(product=x.product, unit=x.unit, qty=D(1), price=x.price, src_line=1)], approve=True)
                    sold = await docs.origin_of(w, back_, None)
                    back_.discount = sold.share(await docs.build_lines(w, back_, None, sold))          # 卖的时候抹过零，退的时候扣回来
                    await docs.create(w, back_)
        async with work(company, boss) as w:
            if back % 6 == 1:
                for c in r.sample(customers, 4):
                    owed = await w.db.fetchval("SELECT balance FROM party WHERE id = $1", c)
                    if owed > 300:
                        amount = (owed * D(r.choice(["0.5", "0.8", "1"]))).quantize(D("1"))
                        await money.create(w, money.CashIn(key=key(), type="receive", date=day, party=c, funds=[money.FundPart(fund=fund[r.choice(["微信", "银行卡"])], amount=min(amount, owed))], auto=True))
            if back % 10 == 3:
                for s in suppliers:
                    owed = await w.db.fetchval("SELECT balance FROM party WHERE id = $1", s)
                    if owed > 0:
                        await money.create(w, money.CashIn(key=key(), type="pay", date=day, party=s, funds=[money.FundPart(fund=fund["银行卡"], amount=(owed * D("0.7")).quantize(D("1")))], auto=True))
            if day.day == 5:
                for name, amount, note in (("房租", 1800, "仓库月租"), ("工资", 4500, ""), ("水电", 486, "")):
                    await money.create(w, money.CashIn(key=key(), type="expense", date=day, item=item[name], funds=[money.FundPart(fund=fund["银行卡"], amount=D(amount))], note=note))
            if back % 4 == 0:
                await money.create(w, money.CashIn(key=key(), type="expense", date=day, item=item["运费"], funds=[money.FundPart(fund=fund["现金"], amount=D(r.randint(60, 180)))], note="送货油费"))
            if back == 12:
                await docs.create(w, docs.DocIn(key=key(), type="stock_out", date=day, warehouse=main, reason="loss", note="搬运时摔坏", lines=[docs.LineIn(product=goods[14]["id"], qty=D(7))], approve=True))
            if back == 9:
                g = goods[0]
                have = await w.db.fetchval("SELECT qty FROM stock WHERE warehouse = $1 AND product = $2", main, g["id"])
                await docs.create(w, docs.DocIn(key=key(), type="count", date=day, warehouse=main, note="月中抽盘", lines=[docs.LineIn(product=g["id"], qty=have - 5)], approve=True))
                stock[g["id"]] -= 5
            if back == 2:
                await docs.create(w, docs.DocIn(key=key(), type="transfer", date=day, warehouse=main, to_warehouse=van, lines=[docs.LineIn(product=g["id"], unit=g["big"], qty=D(3)) for g in goods[:4]], approve=True))
            if back == 1:
                await docs.create(w, docs.DocIn(key=key(), type="sale_order", date=day, party=customers[5], warehouse=main, note="周六上午送到", paid=D(500), paid_fund=fund["银行卡"], lines=[docs.LineIn(product=goods[i]["id"], unit="箱", qty=D(10), price=goods[i]["box"]) for i in (3, 14)], approve=True))
                await docs.create(w, docs.DocIn(key=key(), type="purchase_order", date=day, party=suppliers[0], warehouse=main, lines=[docs.LineIn(product=goods[0]["id"], unit="箱", qty=D(60), price=D("22.8"))], approve=True))
            if back == 0:
                await docs.create(w, docs.DocIn(key=key(), type="sale", date=day, party=customers[2], warehouse=main, note="等陈主任确认数量", lines=[docs.LineIn(product=goods[12]["id"], unit="箱", qty=D(6), price=goods[12]["box"])]))
    await plat.execute("UPDATE company SET note = '示例企业' WHERE id = $1", company)
