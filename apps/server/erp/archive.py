"""把一家企业的全部数据打包带走：每张表一个 CSV，图片单独放一个文件夹。

老板在网页上自己导；企业已经到期、暂停，或者数据多到网页导不完时，运维用命令行导，走的是同一段程序。
导哪些表现查数据库，不靠清单：以后加了表忘记起中文名，也会按原名导出，不会悄悄漏掉。
"""
import asyncio
import datetime as dt
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

import asyncpg
from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from . import config, storage
from .auth import route
from .db import ZONE, Work
from .move import tables_of
from .rules import CASHES, DOCS, PERMS, ROLES, STOCK_IN_REASONS, STOCK_OUT_REASONS, Stop
from .vouchers import TITLES

router = APIRouter(prefix="/api")
SECONDS = 50                # 网页上最多打这么久，反向代理一般等 60 秒
TURN = asyncio.Lock()       # 打包占着一个数据库连接，每个程序进程同时只打一个
PIECE = 1 << 18

# 每张表叫什么，按这个顺序写进说明。左边是表名
TABLES = {
    "tenant": "企业设置", "member": "员工", "store": "门店", "salesperson": "业务员", "directory": "基础资料选项", "cash_item": "收支项目", "content": "消息和教程",
    "file": "图片和附件清单", "printer_box": "云打印盒子", "ledger_book": "账套", "log": "操作日志",
    "category": "商品分类", "product": "商品", "product_unit": "商品大单位", "product_cost": "商品成本", "product_kit": "商品套餐", "product_kit_item": "商品套餐明细",
    "party": "客户和供应商", "customer_price_tier": "价格等级", "customer_price_party": "客户的价格等级", "customer_price_item": "等级商品价格",
    "warehouse": "仓库", "stock": "库存", "stock_move": "库存流水", "lot": "批次", "trace_stock": "批次库存", "trace_move": "批次流水", "serial_card": "串码", "serial_step": "串码流水",
    "doc": "单据", "doc_line": "单据明细", "doc_kit": "单据里的套餐", "retail_ticket": "零售小票", "exchange": "积分兑换", "exchange_line": "积分兑换明细",
    "fund": "资金账户", "cash": "收付款", "cash_fund": "收付款账户明细", "alloc": "收付款核销", "voucher": "收支和核销凭证", "voucher_split": "核销凭证明细",
    "fund_move": "资金流水", "party_move": "往来流水", "wallet_move": "储值和积分流水", "invoice": "发票登记", "invoice_doc": "发票对应单据", "commission_plan": "提成方案",
}
SKIPPED = {
    "counter": "单号计数：只供程序接着往下编号",
    "print_job": "云打印任务：临时排队用，两分钟后失效",
    "product_batch_receipt": "批量改商品的提交记录：只用来防止重复提交",
    "tier_batch_receipt": "批量改价的提交记录：只用来防止重复提交",
}
# 程序自己用的字段：防重复提交、改动次数、登录和存储凭据，带走也没有意义
HIDDEN = {"company", "edition", "key", "hash", "pinyin"} | {tuple(x.split(".")) for x in """tenant.frozen tenant.generation tenant.pending tenant.id_shift member.read_through file.name printer_box.proof
    party.version product.version product_kit.version customer_price_tier.version customer_price_item.version voucher.version doc.version commission_plan.rev commission_plan.employee_ref commission_plan.salesperson_ref
    doc.accounts doc.line_warehouses cash.accounts cash.allocation_version cash.last_manual voucher.accounts retail_ticket.native""".split()}

# 字段叫什么。("", 字段) 是各张表通用的叫法
LABELS = {("", k): v for k, v in dict(
    id="内部编号", no="单号", code="编号", name="名称", type="类型", kind="类型", date="日期", at="时间", status="状态", state="状态", note="备注", active="启用", created_at="创建时间", updated_at="修改时间", sort="排序", version="版本",
    maker="制单人", approver="审核人", approved_at="审核时间", prepared_by="实际录入人", void_by="作废人", void_at="作废时间", void_reason="作废原因", salesman="业务员", attachments="附件编号", image="图片编号", undo="是冲回",
    party="往来单位", product="商品", warehouse="仓库", to_warehouse="调入仓库", store="门店", category="分类", fund="账户", paid_fund="收付账户", item="收支项目", doc="单据", src="来源单据", cash="收付款", voucher="凭证", tier="价格等级", kit="套餐", invoice="发票",
    contact="联系人", phone="电话", address="地址", is_default="默认", balance="余额", amount="金额", after="变动后", cost="成本", qty="数量", secondary="副数量", batch="批号", n="行号", price="价格", points="积分", discount="优惠",
    spec="规格", brand="品牌", unit="单位", barcode="条码", buy_price="进价", trade_price="批发价", retail_price="零售价", factor="换算倍数", removed="已删除", title="标题", body="正文", url="网址", info="门店资料", options="可选值", purpose="用在哪里",
).items()} | {tuple(k.split(".")): v for k, v in {
    "tenant.name": "企业名称", "tenant.settings": "设置", "tenant.edition": "当前账套编号",
    "member.account": "内部编号", "member.name": "姓名", "member.phone": "手机号", "member.role": "岗位", "member.perms": "权限", "member.see_cost": "可看成本", "member.own_only": "只看自己经手的", "member.warehouses": "可用仓库的内部编号", "member.scopes": "数据范围",
    "salesperson.name": "姓名", "content.kind": "栏目", "content.maker": "发布人", "content.at": "发布时间", "printer_box.seen": "最近在线",
    "file.kind": "格式", "file.size": "大小（字节）", "file.maker": "上传人", "file.book": "账套编号", "file.parent": "所属单据或凭证的内部编号",
    "ledger_book.id": "账套编号", "ledger_book.mode": "怎么来的", "ledger_book.archived_at": "归档时间", "ledger_book.maker": "操作人", "ledger_book.totals": "归档时的数量",
    "log.account": "员工内部编号", "log.name": "姓名", "log.action": "操作", "log.target": "对象", "log.detail": "说明", "log.secret": "说明里有成本",
    "product.code": "商品编号", "product.name": "商品名称", "product.unit": "基本单位", "product.min_price": "最低售价", "product.low_stock": "库存下限", "product.batched": "管理批次", "product.shelf_days": "保质期天数", "product.require_expiry": "必须填到期日",
    "product.serialized": "管理串码", "product.secondary_unit": "副单位", "product.location": "货位", "product.attributes": "属性", "product.family": "系列", "product.sale_unit": "默认销售单位", "product.buy_unit": "默认进货单位",
    "product_unit.name": "大单位", "product_cost.value": "库存金额", "product_cost.last": "最近进价", "product_kit.code": "套餐编号", "product_kit.name": "套餐名称",
    "party.level": "默认价格", "party.credit_limit": "欠款额度", "party.balance": "往来余额", "party.profile": "更多资料", "party.walkin": "散客", "customer_price_item.mode": "价格含义",
    "stock_move.qty": "变动数量", "stock_move.cost": "变动金额", "stock_move.after": "变动后数量", "lot.made": "生产日期", "lot.expires": "到期日", "trace_move.qty": "变动数量", "trace_move.secondary": "变动副数量",
    "serial_card.code": "串码", "serial_card.step": "最近一条串码流水的内部编号", "serial_step.code": "串码", "serial_step.prior": "上一条串码流水的内部编号",
    "doc.goods": "商品金额", "doc.fee": "其他费用", "doc.total": "应收应付", "doc.paid": "开单时收付", "doc.settled": "已结清", "doc.closed": "剩余不再交货", "doc.reason": "出入库原因", "doc.printed": "打印次数", "doc.tax": "税额",
    "doc.expense": "另付支出", "doc.expenses": "另付支出明细", "doc.redeem": "储值抵扣", "doc.deposit": "定金抵扣", "doc.invoice": "发票信息", "doc.price_level": "价格类型", "doc.delivery": "配送方式", "doc.price_auto": "价格类型由程序选",
    "doc_line.name": "开单时名称", "doc_line.spec": "开单时规格", "doc_line.base": "基本单位数量", "doc_line.price": "单价", "doc_line.rate": "折扣（%）", "doc_line.net": "分摊后金额", "doc_line.gift": "赠品", "doc_line.book": "盘点账面数", "doc_line.counted_at": "盘点时间",
    "doc_line.src_line": "来源单据行号", "doc_line.done": "已转或已退数量", "doc_line.output": "组装拆卸的产出", "doc_line.weight": "成本分摊权重", "doc_line.tracking": "填写的批次和串码", "doc_line.batches": "实际进出的批次", "doc_line.tax_rate": "税率（%）",
    "doc_line.tax_included": "单价含税", "doc_line.tax": "税额", "doc_line.expense": "分摊支出", "doc_line.bundle": "组合名称", "doc_kit.first_line": "起始行号", "doc_kit.last_line": "结束行号", "doc_kit.version": "套餐版本", "doc_kit.sets": "套数", "doc_kit.price_type": "价格类型",
    "retail_ticket.party": "会员", "retail_ticket.line_points": "各行积分", "exchange.doc_points": "单据积分", "exchange.actual_points": "实际积分", "exchange.paid_points": "实收积分", "exchange_line.unit_points": "每件积分",
    "fund.opening_date": "开账日期", "cash.used": "已核销", "cash.doc": "随单收付的单据", "alloc.payment_date": "收付日期", "voucher.object": "收付对象", "voucher.entries": "填写内容",
    "fund_move.after": "变动后余额", "party_move.after": "变动后余额", "wallet_move.delta": "储值变动", "wallet_move.bonus": "其中赠送", "wallet_move.points": "积分变动", "wallet_move.balance": "储值余额", "wallet_move.score": "积分余额",
    "invoice.side": "方向", "invoice.no": "发票号", "invoice.date": "开票日期", "invoice.maker": "登记人", "commission_plan.account": "适用员工", "commission_plan.basis": "按什么提成", "commission_plan.rate": "提成比例（%）",
    "commission_plan.effective_from": "开始日期", "commission_plan.effective_to": "结束日期", "commission_plan.disabled_at": "停用时间", "commission_plan.disabled_by": "停用人",
}.items()}

# 存着别的资料编号的字段：指向哪张表。导出时先写名称，再写内部编号
LINKS = {"party": "party", "product": "product", "warehouse": "warehouse", "to_warehouse": "warehouse", "store": "store", "category": "category", "fund": "fund", "paid_fund": "fund", "item": "cash_item",
         "doc": "doc", "src": "doc", "cash": "cash", "voucher": "voucher", "tier": "customer_price_tier", "kit": "product_kit", "invoice": "invoice"}
PEOPLE = {"maker", "approver", "prepared_by", "void_by", "disabled_by", "salesman", ("commission_plan", "account")}

_DOC = {"draft": "未审核", "done": "已审核", "void": "已作废"}
_ROW = {"done": "有效", "void": "已作废"}
_LEVEL = {"trade": "批发价", "retail": "零售价"}
_FLOW = {k: v.name for k, v in DOCS.items()} | {"fix": "成本尾差"}
_MONEY = {k: v.name for k, v in CASHES.items()} | {"opening": "期初余额", "adjust": "余额调整"}
# 程序里的代号换成中文，认不出的照原样写
WORDS = {tuple(k.split(".")): v for k, v in {
    "member.role": {k: v[0] for k, v in ROLES.items()}, "member.perms": PERMS, "cash_item.kind": {"income": "收入", "expense": "支出"},
    "directory.kind": {"unit": "计量单位", "brand": "品牌", "attribute": "商品属性", "customer": "客户分类", "grade": "客户等级", "supplier": "供应商分类"},
    "content.kind": {"notice": "消息", "guide": "行业教程", "article": "文章", "video": "视频", "web": "网页"},
    "file.purpose": {"": "商品图片或设置", "sale": "销售单", "buy": "进货单", "stock": "库存单", "cash": "收支凭证"},
    "ledger_book.mode": {"initial": "最初的账套", "keep": "保留商品新开", "all": "重建商品新开"},
    "party.kind": {"customer": "客户", "supplier": "供应商"}, "party.level": _LEVEL, "customer_price_item.mode": {"price": "单价", "discounted": "折后单价"},
    "stock_move.kind": _FLOW, "trace_move.kind": _FLOW, "serial_step.state": {"in": "在库", "sold": "已售", "out": "已出库", "void": "已作废"},
    "doc.type": _FLOW, "doc.status": _DOC, "doc.reason": STOCK_IN_REASONS | STOCK_OUT_REASONS, "doc.price_level": _LEVEL, "doc_kit.price_type": _LEVEL,
    "retail_ticket.kind": {"sale": "零售收银", "sale_return": "零售退货", "exchange": "积分兑换"},
    "cash.type": _MONEY, "cash.status": _ROW, "voucher.type": TITLES, "voucher.status": _DOC, "fund_move.kind": _MONEY, "party_move.kind": _FLOW | _MONEY,
    "invoice.side": {"sales": "销项", "purchases": "进项"}, "invoice.status": _ROW, "commission_plan.basis": {"sales": "销售额", "profit": "毛利"},
}.items()}

EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
GUIDE = """{name}　全部数据
导出时间：{at}
导出人：{by}

怎么看
· 每个 .csv 文件是一张表，可以用 WPS 或 Excel 打开。条码这类长数字显示成 6.92E+12 时，改用“数据 → 从文本/CSV”导入，把那一列选成文本。
· “企业资料”是整家企业共用的，“当前账套”是正在用的账。新开过账套的，以前的账在“归档账套”里。
· “内部编号”用来把几张表连起来，例如“单据明细”里的“单据内部编号”就是“单据”里的“内部编号”。
· 图片和附件按“图片和附件清单”里的内部编号命名。
· 用 = + - @ 开头的文字，前面加了一个 '，免得表格软件把它当公式执行。
· 登录密码不在里面，我们也只存了无法还原的摘要。

没有放进来的
{skipped}

文件清单
{files}
"""


async def shape(conn) -> dict[str, list[tuple[str, str]]]:
    """每张业务表有哪些字段、是什么类型。排序用的主键放在 "表名:" 下面。"""
    out: dict[str, list[tuple[str, str]]] = {}
    for r in await conn.fetch("""SELECT c.relname::text AS t, a.attname::text AS n, y.typname::text AS kind FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type y ON y.oid = a.atttypid
            WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY($1) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY c.relname, a.attnum""", await tables_of(conn)):
        out.setdefault(r["t"], []).append((r["n"], r["kind"]))
    return out


def _quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _safe(x: str) -> str:
    """= + - @ 开头的文字，表格软件会当公式执行，前面加一个撇号。"""
    return f"CASE WHEN {x} ~ '^[=+@\\t\\r-]' THEN '''' || {x} ELSE {x} END"


def _value(table: str, col: str, kind: str) -> str:
    x, words = f't."{col}"', WORDS.get((table, col))
    if words and kind.startswith("_"):
        pairs = ", ".join(f"({_quoted(k)}, {_quoted(v)})" for k, v in words.items())
        return f"(SELECT string_agg(coalesce(w.v, e.x), '、' ORDER BY e.i) FROM unnest({x}) WITH ORDINALITY e(x, i) LEFT JOIN (VALUES {pairs}) w(k, v) ON w.k = e.x)"
    if words:
        return f"CASE {x} " + " ".join(f"WHEN {_quoted(k)} THEN {_quoted(v)}" for k, v in words.items()) + f" ELSE {_safe(x)} END"
    if kind.startswith("_"):
        return _safe(f"array_to_string({x}, '、')")
    return {"bool": f"CASE WHEN {x} THEN '是' WHEN NOT {x} THEN '否' END", "numeric": f"trim_scale({x})", "timestamptz": f"to_char({x}, 'YYYY-MM-DD HH24:MI:SS')", "text": _safe(x),
            "jsonb": f"nullif(nullif({x}::text, '{{}}'), '[]')"}.get(kind, x)


def _label(table: str, col: str) -> str:
    return LABELS.get((table, col)) or LABELS.get(("", col)) or col


def columns(table: str, found: dict) -> list[tuple[str, str]]:
    """这张表导出哪些列：表头和取值。"""
    out = []
    for col, kind in found[table]:
        if (table, col) in HIDDEN or (col in HIDDEN and (table, col) not in LABELS):
            continue
        label, j = _label(table, col), f'"{col}_"'
        if kind == "int8" and (col in PEOPLE or (table, col) in PEOPLE):
            out += [(label, _safe(f"coalesce({j}.name, {j[:-1]}s\".name)")), (label + "内部编号", f't."{col}"')]
        elif kind == "int8" and LINKS.get(col) == "product":
            out += [("商品编号", _safe(f"{j}.code")), ("商品名称", _safe(f"{j}.name")), ("商品内部编号", f't."{col}"')]
        elif kind == "int8" and col in LINKS:
            out += [(label, _safe(f"{j}.{'no' if any(c == 'no' for c, _ in found[LINKS[col]]) else 'name'}")), (label + "内部编号", f't."{col}"')]
        else:
            out.append((label, _value(table, col, kind)))
    return out


def _query(table: str, found: dict, order: list[str], company: int, edition: int | None) -> str:
    joins = []
    for col, kind in found[table]:
        if kind != "int8":
            continue
        if col in PEOPLE or (table, col) in PEOPLE:         # 业务员的编号是负数，和员工账号分开
            joins.append(f'LEFT JOIN member "{col}_" ON "{col}_".company = t.company AND "{col}_".account = t."{col}" LEFT JOIN salesperson "{col}_s" ON "{col}_s".company = t.company AND "{col}_s".id = t."{col}"')
        elif parent := LINKS.get(col):
            book = " AND {0}.edition = t.edition".format(f'"{col}_"') if any(c == "edition" for c, _ in found[parent]) else ""
            joins.append(f'LEFT JOIN "{parent}" "{col}_" ON "{col}_".company = t.company{book} AND "{col}_".id = t."{col}"')
    picks = ", ".join(f'{x} AS "{label}"' for label, x in columns(table, found))
    mine = f"t.{'id' if table == 'tenant' else 'company'} = {int(company)}" + (f" AND t.edition = {int(edition)}" if edition is not None else "")
    return f'SELECT {picks} FROM "{table}" t {" ".join(joins)} WHERE {mine} ORDER BY {", ".join(f't."{c}"' for c in order)}'


class _Out:
    """压缩包写到哪里。先写临时文件，轮到图片时换成内存，攒一块发一块。不提供 tell，zipfile 就按不能回头改的方式写。"""

    def __init__(self, to):
        self.to = to

    def write(self, data) -> int:
        return self.to.write(data)

    def flush(self):
        pass


def _entry(name: str) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name, dt.datetime.now(ZONE).timetuple()[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.external_attr = 0o600 << 16
    return entry


async def tables(conn, company: int, box: zipfile.ZipFile, name: str, by: str, *, files: bool = True, big: bool = False) -> tuple[int, list]:
    """把每张表写进压缩包，返回总行数和要带上的图片。conn 要在一个快照里，前后几张表才对得上。
    条件里都写明企业和账套，所以程序账号和运维账号走同一段。"""
    # 行级隔离的条件会让数据库以为单据只有一行，选中嵌套循环，行数多了按平方变慢。只在这个事务里关掉
    await conn.execute("SET LOCAL enable_nestloop = off")
    found = await shape(conn)
    keys = {r["t"]: [c for c in r["cols"] if c not in ("company", "edition")] for r in await conn.fetch("""SELECT c.relname::text AS t, array_agg(a.attname::text ORDER BY array_position(i.indkey::int2[], a.attnum)) AS cols
        FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey) WHERE i.indisprimary AND c.relnamespace = 'public'::regnamespace GROUP BY 1""")}
    now = await conn.fetchval("SELECT edition FROM tenant WHERE id = $1", company)
    if now is None:
        raise Stop(404, "这家企业还没有数据")
    books = [(now, "当前账套"), *((r["id"], f"归档账套 {r['id']}") for r in await conn.fetch("SELECT id FROM ledger_book WHERE company = $1 AND id <> $2 ORDER BY id", company, now))]
    listed, total = [], 0
    names = [t for t in [*TABLES, *sorted(set(found) - set(TABLES) - set(SKIPPED))] if t in found]
    shared = {t for t in names if t == "tenant" or all(c != "edition" for c, _ in found[t])}        # 不分账套的表，只导一份
    for edition, folder in [(None, "企业资料"), *books]:
        if edition is not None:
            await conn.execute("SELECT set_config('app.edition', $1, true)", str(edition))
        for t in names:
            if (t in shared) != (edition is None):
                continue
            path = f"{folder}/{TABLES.get(t, t)}.csv"
            n = await _pour(conn, _query(t, found, keys[t], company, edition), box, path, big)
            listed.append(f"{path}　{n} 行")
            total += n
    await conn.execute("SELECT set_config('app.edition', $1, true)", str(now))
    pictures = [tuple(r) for r in await conn.fetch("SELECT id, name, kind FROM file WHERE company = $1 ORDER BY id", company)] if files else []
    listed.append(f"图片和附件/　{len(pictures)} 个" if files else "这次没有选图片和附件")
    guide = GUIDE.format(name=name, at=dt.datetime.now(ZONE).strftime("%Y-%m-%d %H:%M"), by=by, skipped="\n".join("· " + v for v in SKIPPED.values()), files="\n".join(listed))
    box.writestr(_entry("说明.txt"), "\ufeff" + guide.replace("\n", "\r\n"))
    return total, pictures


async def _pour(conn, query: str, box, path: str, big: bool) -> int:
    """数据库直接吐 CSV，攒够一块再压缩。压缩放在线程里，不占着别人的请求。"""
    waiting = bytearray("\ufeff".encode())
    with box.open(_entry(path), "w", force_zip64=big) as file:
        async def take(part: bytes):
            waiting.extend(part)
            if len(waiting) >= PIECE:
                part = bytes(waiting)
                waiting.clear()
                await asyncio.to_thread(file.write, part)
        done = await conn.copy_from_query(query, output=take, format="csv", header=True, timeout=None if big else SECONDS)
        file.write(bytes(waiting))
    return int(done.split()[-1])


async def pictures(box: zipfile.ZipFile, company: int, files):
    """一张一张取，取一张给一张。库里有记录、存储里却没有的，在包里列出来。"""
    lost = []
    for ref, name, kind in files:
        body = await storage.load(company, name)
        if body is None:
            lost.append(str(ref))
            continue
        await asyncio.to_thread(box.writestr, _entry(f"图片和附件/{ref}.{EXT.get(kind, 'bin')}"), body, zipfile.ZIP_DEFLATED, 1)
        yield ref
    if lost:
        box.writestr(_entry("图片和附件/找不到的图片.txt"), "\ufeff这些图片有记录，但文件不在存储里：\r\n" + "\r\n".join(lost))


@route(router, "GET", "/export/all", responses={200: {"description": "全部数据的压缩包：每张表一个 CSV，外加图片", "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
async def everything(w: Work, files: bool = True):
    if w.me["role"] != "owner":
        raise Stop(403, "只有老板能导出全部数据")
    if TURN.locked():
        raise Stop(429, "正在给别的企业打包，请过一两分钟再试")
    async with TURN:
        file = tempfile.TemporaryFile()
        box = zipfile.ZipFile(out := _Out(file), "w")
        try:
            async with asyncio.timeout(SECONDS):
                total, wanted = await tables(w.db, w.company, box, w.me["tenant_name"], w.me["name"], files=files)
        except BaseException as e:
            box.close()
            file.close()
            if isinstance(e, (TimeoutError, asyncpg.QueryCanceledError)):
                raise Stop(413, "数据比较多，网页上导不完。请联系客服，由后台帮你导出") from e
            raise
    await w.log("导出全部数据", "", f"{total} 行，图片 {len(wanted)} 张" if files else f"{total} 行，没有选图片")
    out.to = io.BytesIO()       # 剩下的写在内存里，边写边发。下载到一半断开时，压缩包的结尾也写在这里，不会去碰关掉的文件

    async def body():
        with file:
            file.seek(0)
            while part := await asyncio.to_thread(file.read, PIECE):
                yield part
            async for _ in pictures(box, w.company, wanted):
                yield out.to.getvalue()
                out.to = io.BytesIO()
            box.close()
            yield out.to.getvalue()
    title = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", w.me["tenant_name"])
    return StreamingResponse(body(), media_type="application/zip", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{title}全部数据-{w.today:%Y%m%d}.zip')}"})


async def save(plat, company: int, path: Path, reason: str) -> tuple[int, int]:
    """命令行导出，写到一个新文件里。不限时间，图片也一起带上。"""
    from .ops_governance import log_audit

    at = await plat.fetchrow("SELECT name, db, state FROM company WHERE id = $1", company)
    if at is None or at["state"] != "active":
        raise RuntimeError(f"企业 {company} 不存在，或者没有业务数据")
    if at["db"] == "platform" or at["db"] not in config.DB_OWNER_URLS:
        raise RuntimeError(f"没有配置业务库 {at['db']}")
    try:
        raw = open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")    # 里面有客户和员工的资料，只让自己读
    except FileExistsError:
        raise RuntimeError(f"{path} 已经有了，请换一个文件名") from None
    conn = done = None
    try:
        conn = await asyncpg.connect(config.DB_OWNER_URLS[at["db"]], server_settings={"timezone": config.TIMEZONE})
        with raw, zipfile.ZipFile(raw, "w") as box:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                total, wanted = await tables(conn, company, box, at["name"], "服务商代为导出，" + reason, big=True)
            count = len([ref async for ref in pictures(box, company, wanted)])
        done = await log_audit(plat, None, "company.export", target_company=company, after_data={"rows": total, "pictures": count}, reason=reason)
    finally:
        raw.close()
        if not done:            # 没写完的压缩包打不开，留着只会让人误会
            path.unlink(missing_ok=True)
        if conn is not None:
            await conn.close()
    return total, count
