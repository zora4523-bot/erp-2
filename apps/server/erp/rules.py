"""单据种类、权限、岗位和算账用的小函数。"""
import decimal
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

decimal.DefaultContext.prec = 60        # 再大的数也算得准、放得下，不会因为位数不够出错
decimal.setcontext(decimal.DefaultContext.copy())

CENT = Decimal("0.01")
ZERO = Decimal(0)


class Stop(Exception):
    """不能继续，直接把原因告诉用户。"""

    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def rounded(value: Decimal, digits: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)


def unit_price(p, u, field: str, digits: int) -> Decimal:
    """档案查询的换算单位可能来自 JSON，整单核价则直接从数据库读取。"""
    value = Decimal(p[field] or 0)
    if u is not None:
        value = Decimal(u[field] or 0) or value * Decimal(u["factor"])
    return rounded(value, digits)


def cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, ROUND_HALF_UP)


def spread(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """把一笔钱按比例分到各行，分到分，加起来一分不差。"""
    whole = sum(weights, ZERO)
    if not weights:
        return []
    if whole == 0:
        weights, whole = [Decimal(1)] * len(weights), Decimal(len(weights))
    out, used, seen = [], ZERO, ZERO
    for w in weights:
        seen += w
        upto = cents(total * seen / whole)
        out.append(upto - used)
        used = upto
    return out


@dataclass(frozen=True)
class Kind:
    name: str
    prefix: str
    module: str           # 看哪组权限
    party: str = ""       # 往来单位是客户还是供应商
    stock: int = 0        # 审核后库存：1 增加，-1 减少
    owe: int = 0          # 审核后往来余额：1 增加，-1 减少
    pays: str = ""        # 开单时当场收付，生成哪种钱的单


DOCS = {
    "sale": Kind("销售单", "XS", "sale", "customer", -1, 1, "receive"),
    "sale_return": Kind("销售退货单", "XT", "sale", "customer", 1, -1, "refund"),
    "sale_order": Kind("销售订单", "XD", "sale", "customer", pays="receive"),
    "purchase": Kind("进货单", "JH", "buy", "supplier", 1, 1, "pay"),
    "purchase_return": Kind("进货退货单", "JT", "buy", "supplier", -1, -1, "pay_back"),
    "purchase_order": Kind("进货订单", "JD", "buy", "supplier", pays="pay"),
    "stock_in": Kind("其他入库单", "QR", "stock", stock=1),
    "stock_out": Kind("其他出库单", "QC", "stock", stock=-1),
    "transfer": Kind("调拨单", "DB", "stock"),
    "assemble": Kind("组装单", "ZZ", "stock"),
    "disassemble": Kind("拆卸单", "CX", "stock"),
    "count": Kind("盘点单", "PD", "stock"),
    "debt": Kind("期初欠款", "QK", "cash", owe=1),
}
# 从哪种单可以转成哪种单
TURNS = {"sale_order": ("sale",), "purchase_order": ("purchase",), "sale": ("sale_return",), "purchase": ("purchase_return",)}
SOURCE = {to: frm for frm, all_to in TURNS.items() for to in all_to}


@dataclass(frozen=True)
class Cash:
    name: str
    prefix: str
    flow: int             # 账户里的钱：1 进，-1 出
    party: str = ""
    owe: int = 0          # 往来余额：-1 减少，1 增加
    inner: bool = False   # 程序自己记的，没有真的收付钱，不放进收付款列表


CASHES = {
    "recharge": Cash("客户储值", "CZ", 1, inner=True),
    "redeem": Cash("储值抵扣", "DK", 0, "customer", -1, True),
    "purchase_fee": Cash("进货支出", "JC", -1, inner=True),
    "sale_fee": Cash("销售支出", "XC", -1, inner=True),
    "receive": Cash("收款单", "SK", 1, "customer", -1),
    "refund": Cash("退款给客户", "TK", -1, "customer", 1),
    "pay": Cash("付款单", "FK", -1, "supplier", -1),
    "pay_back": Cash("供应商退款", "GT", 1, "supplier", 1),
    "income": Cash("其他收入", "SR", 1),
    "expense": Cash("费用支出", "ZC", -1),
    "move": Cash("账户互转", "ZZ", 0),
    "pre_in": Cash("期初预收", "YS", 0, "customer", -1),       # 启用系统前就多付的钱，账户里早就有了，所以不动账户
    "pre_out": Cash("期初预付", "YF", 0, "supplier", -1),
    "offset_in": Cash("退货抵欠款", "DX", 0, "customer", -1, True),    # 赊账卖出的货退回来，先抵原单没收的钱
    "offset_out": Cash("退货抵欠款", "DJ", 0, "supplier", -1, True),
}

VOUCHER_PREFIXES = {
    "recharge": "CZD", "match": "HX", "income": "QSR", "expense": "QZC", "receive": "SKD", "pay": "FKD",
}

PERMS = {
    "print.cloud":"使用云打印盒子",
    "sale.view": "查看销售单", "sale.edit": "开销售单", "sale.approve": "审核销售单",
    "buy.view": "查看进货单", "buy.edit": "开进货单", "buy.approve": "审核进货单",
    "stock.view": "查看库存", "stock.edit": "开出入库、调拨和盘点单", "stock.approve": "审核出入库、调拨和盘点单",
    "cash.approve": "审核和反审核收支及核销单", "cash.view": "查看资金和往来账", "cash.edit": "登记收付款和收支",
    "product.edit": "管理商品", "customer.edit": "管理客户", "supplier.edit": "管理供应商",
    "doc.assign": "指定其他职员为制单人",
    "price.edit": "开单时改价、给优惠和赠品", "price.low": "低于最低售价开单", "credit.over": "改欠款额度、超额度开单",
    "report.view": "查看报表", "setting.edit": "修改系统设置", "member.edit": "管理员工", "log.view": "查看操作日志",
}
ALL_PERMS = frozenset(PERMS)

ROLES = {
    "owner": ("老板", tuple(PERMS), True, False),
    "admin": ("管理员", tuple(PERMS), True, False),
    "manager": ("店长", ("sale.view", "sale.edit", "sale.approve", "buy.view", "buy.edit", "stock.view", "stock.edit", "stock.approve", "cash.view", "cash.edit",
                       "customer.edit", "price.edit", "report.view"), False, False),
    "sales": ("销售员", ("sale.view", "sale.edit", "customer.edit", "stock.view"), False, True),
    "buyer": ("采购员", ("buy.view", "buy.edit", "stock.view", "product.edit", "supplier.edit", "price.edit"), True, False),
    "keeper": ("仓管员", ("stock.view", "stock.edit", "sale.view", "buy.view"), False, False),
    "finance": ("财务", ("sale.view", "buy.view", "stock.view", "cash.view", "cash.edit", "cash.approve", "report.view"), True, False),
}

STOCK_IN_REASONS = {"opening": "期初库存", "gift": "供应商赠送", "surplus": "盘盈", "other": "其他入库"}
STOCK_OUT_REASONS = {"loss": "报损", "shortage": "盘亏", "gift": "赠送客户", "use": "自己用", "other": "其他出库"}


class Pool:
    """一个商品全公司的数量和金额，按移动平均算成本。"""

    def __init__(self, qty: Decimal, value: Decimal, last: Decimal, digits: int = 6):
        self.step = Decimal(1).scaleb(-max(6, digits))
        self.qty, self.value, self.last, self.off = qty, value, last, ZERO       # off：要单独记一笔的成本调整

    def unit(self) -> Decimal:
        return self.value / self.qty if self.qty > 0 else self.last

    def put(self, qty: Decimal, amount: Decimal, *, price: bool = False):
        """入库。price 表示这是真正的进价，记成最近进价。"""
        was, self.qty = self.qty, self.qty + qty
        self.value += amount
        if was < 0 < self.qty:        # 先卖后补的货：剩下的按这次进来的价算，和账面差的是前面卖掉那些的成本
            self._set(cents(self.qty * amount / qty))
        if price and qty > 0:
            self.last = (amount / qty).quantize(self.step, ROUND_HALF_UP)

    def take(self, qty: Decimal) -> Decimal:
        """按平均成本出库，返回成本。全部出清时把剩下的零头一起带走。"""
        amount = self.value if qty == self.qty else cents(self.unit() * qty)
        self.qty -= qty
        self.value -= amount
        return amount

    def remove(self, qty: Decimal, amount: Decimal):
        """按指定金额出库：进货退货、进货单反审核。"""
        self.qty -= qty
        self.value -= amount

    def _set(self, value: Decimal):
        self.off, self.value = self.off + value - self.value, value

    def settle(self, guide: Decimal) -> Decimal:
        """数量归零或金额变成负数时，把账面金额调回合理值。返回一共调整了多少，平时是 0。"""
        if self.qty == 0:
            self._set(ZERO)
        elif self.qty > 0 > self.value:
            self._set(cents(self.qty * guide))
        return self.off


def initials(text: str) -> str:
    """农夫山泉 → NFSQ，方便用拼音首字母快速查。"""
    from pypinyin import Style, lazy_pinyin

    return "".join(lazy_pinyin(text, style=Style.FIRST_LETTER, errors=lambda x: [c for c in x if c.isalnum()])).upper()[:60]
