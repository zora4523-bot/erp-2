"""从进销存程序导出接口说明，放进文档站。

python tools/app_openapi.py          重新生成 docs/static/openapi/app.json
python tools/app_openapi.py --check  只核对文档里的和程序里的是否一样

每个接口都要在 NAMES 里有一句中文说明，新加的接口漏写了会报出来。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/static/openapi/app.json"
sys.path.insert(0, str(ROOT / "apps/server"))

from erp.main import app  # noqa: E402

NAMES = {
    "GET /api/health": "检查程序和数据库是否正常",
    "POST /api/login": "手机号和密码登录",
    "POST /api/logout": "退出登录",
    "POST /api/login/device": "面容 ID 登录：用设备钥匙换一个新的登录",
    "POST /api/devices": "打开这台设备的面容 ID 登录，得到设备钥匙",
    "DELETE /api/devices/{ref}": "关掉这台设备的面容 ID 登录",
    "GET /api/me": "当前账号、企业、岗位和权限",
    "POST /api/choose": "在几家企业之间切换",
    "POST /api/join": "填加入码，加入别家企业",
    "POST /api/password": "改自己的密码",
    "GET /api/open": "是否允许自己注册",
    "POST /api/signup": "注册新企业，开始试用",
    "GET /api/members": "员工列表",
    "POST /api/members": "添加员工",
    "PUT /api/members/{account}": "修改员工的岗位、权限、仓库，或停用",
    "POST /api/members/{account}/password": "给员工重设密码",
    "GET /api/products": "商品列表，开单选商品也用它",
    "POST /api/products": "新建商品",
    "GET /api/products/{ref}": "一个商品的资料和各仓库存",
    "PUT /api/products/{ref}": "修改商品",
    "GET /api/categories": "商品分类",
    "POST /api/categories": "新建分类",
    "PUT /api/categories/{ref}": "修改分类",
    "DELETE /api/categories/{ref}": "删除分类",
    "GET /api/parties": "客户或供应商列表",
    "POST /api/parties": "新建客户或供应商",
    "GET /api/parties/{ref}": "一个客户或供应商的资料和欠款",
    "PUT /api/parties/{ref}": "修改客户或供应商",
    "GET /api/parties/{ref}/statement": "对账单",
    "GET /api/warehouses": "仓库列表",
    "POST /api/warehouses": "新建仓库",
    "PUT /api/warehouses/{ref}": "修改仓库",
    "POST /api/files": "上传商品图片",
    "GET /api/files/{ref}": "取图片",
    "PUT /api/settings": "修改系统设置",
    "GET /api/retail/points/{party}": "查看客户当前可用积分",
    "POST /api/retail/checkout": "零售收银并结清货款",
    "POST /api/retail/return/preview": "按小票计算本次退款和扣回积分",
    "POST /api/retail/return": "按零售小票退回商品、退款和扣回积分",
    "GET /api/logs": "操作日志",
    "GET /api/docs": "单据列表",
    "POST /api/docs": "开单：存草稿，或直接审核",
    "GET /api/docs/{ref}": "一张单的全部内容",
    "PUT /api/docs/{ref}": "修改草稿",
    "POST /api/docs/{ref}/act": "审核、反审核、作废、终止、恢复",
    "GET /api/docs/{ref}/turn": "订单转销售单、销售单转退货单时，带出还没处理的行",
    "GET /api/cash": "收付款单列表",
    "POST /api/cash": "登记收付款、日常收支或账户互转",
    "GET /api/cash/{ref}": "一张收付款单",
    "POST /api/cash/{ref}/void": "作废收付款单",
    "POST /api/cash/{ref}/settle": "把没用完的预收预付核销到单据上",
    "POST /api/cash/{ref}/release": "取消这笔钱的核销",
    "GET /api/funds": "资金账户和余额",
    "POST /api/funds": "新建资金账户",
    "PUT /api/funds/{ref}": "修改资金账户",
    "POST /api/funds/{ref}/adjust": "账户余额和实际对不上时，改成实际数",
    "GET /api/funds/moves": "资金流水",
    "GET /api/cash-items": "收支项目",
    "POST /api/cash-items": "新建收支项目",
    "PUT /api/cash-items/{ref}": "修改收支项目",
    "GET /api/stock": "库存查询",
    "GET /api/stock/moves": "库存流水",
    "GET /api/reports/flow": "收发存",
    "GET /api/reports/sales": "销售统计",
    "GET /api/reports/purchases": "进货统计",
    "GET /api/reports/profit": "经营利润",
    "GET /api/home/reminders": "当前账号和企业可见的待办数量",
    "GET /api/home": "首页的数字和图表",
    "GET /api/products/template": "商品导入模板",
    "GET /api/parties/template": "客户、供应商导入模板",
    "POST /api/products/import": "从 Excel 导入商品",
    "POST /api/parties/import": "从 Excel 导入客户或供应商",
    "GET /api/export/products": "导出商品",
    "GET /api/export/parties": "导出客户或供应商",
    "GET /api/export/docs": "导出单据",
    "GET /api/export/stock": "导出库存",
    "GET /api/export/sales": "导出销售统计",
    "GET /api/export/profit": "导出经营利润",
    "GET /api/export/statement/{ref}": "导出对账单",
    "GET /api/vendor/companies": "厂商后台：企业列表",
    "POST /api/vendor/companies": "厂商后台：开通企业",
    "GET /api/vendor/companies/{ref}": "厂商后台：一家企业的情况",
    "PUT /api/vendor/companies/{ref}": "厂商后台：续期、改账号数、暂停",
    "POST /api/vendor/password": "厂商后台：替客户重设密码",
    "GET /api/reports/compare": "按商品和日期对比进销数量、退货、成交金额与毛利",
    "GET /api/reports/inventory": "核对商品收发明细、来源汇总和期初期末存货",
    "GET /api/reports/orders": "按商品、往来单位或明细查看销售和进货订单履约与在库数量",
    "GET /api/customer-prices/tiers": "查询客户价格等级与启用状态",
    "POST /api/customer-prices/tiers": "新建客户价格等级",
    "PUT /api/customer-prices/tiers/{ref}": "修改名称或启停客户价格等级",
    "GET /api/customer-prices/customers": "按客户查询所属价格等级",
    "POST /api/customer-prices/customers/batch": "批量调整客户所属价格等级",
    "PUT /api/customer-prices/customers/{party}": "设置或清除单个客户的价格等级",
    "GET /api/customer-prices/items": "查询等级商品价及填入方式",
    "PUT /api/customer-prices/tiers/{tier}/items": "设置客户等级的商品价格",
    "DELETE /api/customer-prices/tiers/{tier}/items/{product}": "清除指定商品的等级价",
    "GET /api/customer-prices/applicable": "查询当前客户和商品单位适用的开单价格",
    "GET /api/commission/plans": "查询提成方案及生效日期",
    "POST /api/commission/plans": "保存新的提成方案版本",
    "POST /api/commission/plans/{ref}/disable": "停用指定的提成方案版本",
    "GET /api/reports/commission": "按员工或业务员核对提成及来源明细",
    "GET /api/export/commission": "导出提成汇总和来源明细",
    "GET /api/invoices/summary": "按客户或供应商核对已开和未开发票金额",
    "GET /api/invoices/docs": "按往来单位查看可登记发票的已审核货单",
    "GET /api/invoices": "查询销售或进货发票登记记录",
    "POST /api/invoices": "为选中的货单批量登记发票",
    "POST /api/invoices/void": "批量撤销内部发票登记",
    "GET /api/invoices/{ref}": "查看发票登记记录与关联货单",
    "GET /api/product-kits": "查询商品套餐、组成与可用状态",
    "POST /api/product-kits": "新建含组成和定价的商品套餐",
    "GET /api/product-kits/barcode": "按条码精确查找商品套餐",
    "GET /api/product-kits/{ref}": "查看商品套餐及子商品库存",
    "PUT /api/product-kits/{ref}": "修改商品套餐及其定价",
    "POST /api/product-kits/{ref}/status": "启用或停用商品套餐",
    "POST /api/product-kits/{ref}/expand": "按批发价或零售价分摊套餐金额并展开商品行",
    "GET /api/retail/tickets": "按小票或商品明细查看收银与退款记录",
    "POST /api/exchanges": "新开积分兑换单并按需审核出库",
    "GET /api/exchanges": "按客户和日期查看兑换明细与实收积分",
    "GET /api/exchanges/{ref}": "查看兑换商品和积分明细",
    "POST /api/exchanges/{ref}/act": "审核、反审核或作废积分兑换单",
    "GET /api/export/orders": "按筛选和分组导出销售待交或进货待收订单",
    "GET /api/retail/picks": "查询收银台热销、已建档客户常购及全部商品",
    "GET /api/transfers": "按调出、调入账户和状态核对调拨记录",
    "GET /api/transfers/{ref}": "查看资金调拨详情及对应的两笔账户流水",
    "GET /api/export/transfers": "导出资金调拨记录和冲回后的有效金额",
    "POST /api/product-kits/{ref}/remove": "移除从未使用过的商品套餐并保留历史重试记录",
    "GET /api/products/batch/items": "按分类、启用状态和库存条件筛选批量维护的商品",
    "POST /api/products/batch/preview": "在保存前核对每项商品的原值、新值和变更限制",
    "POST /api/products/batch/apply": "按预览版本一次性保存确认过的商品变更",
    "GET /api/export/stock-moves": "按商品、仓库与来源筛选导出收发流水和可核对的结存",
    "GET /api/exchanges/export": "按条件导出积分兑换单、实际积分和实收积分",
    "GET /api/export/cash": "按筛选条件导出收付款和收支明细",
    "GET /api/export/fund-moves": "按账户和日期导出资金流水",
    "GET /api/export/funds": "导出收款账户状态及有权查看的余额",
    "GET /api/export/compare": "按品牌、制单人、备注等条件导出进销对比分析",
    "GET /api/retail/export": "按当前筛选导出零售或退货小票及商品明细",
    "GET /api/export/inventory": "导出按商品、按来源或逐商品分来源的进销存表",
    "POST /api/customer-prices/tiers/{tier}/discount/preview": "预览指定商品按基本单位价格和比例计算的客户等级价",
    "POST /api/customer-prices/tiers/{tier}/discount/apply": "核对商品和原配置后一次性更新所选等级商品价",
    "GET /api/line-import/template": "按单据类型与权限下载商品行 Excel 模板",
    "POST /api/line-import/preview": "只读核对开单商品行、数量、单位、价格和权限",
    "GET /api/vendor/bundles": "厂商后台：页面版本、在用人数和失败次数",
    "POST /api/vendor/bundles": "厂商后台：上传页面包，存成草稿",
    "PUT /api/vendor/bundles/{version}": "厂商后台：试点、全部发布、撤回页面版本",
    "GET /api/app/check": "App 启动时问正在用的页面版本有没有被撤回",
    "POST /api/app/report": "App 换上新页面没能打开、退回原来的页面时报一声",
    "GET /api/reports/sales-activity": "按天统计销售、退货、优惠与可见的期间经营概览",
    "GET /api/export/sales-activity": "按当前筛选导出销售经营按天明细",
    "GET /api/return-import/template": "下载指定原小票可退行的 Excel 模板",
    "POST /api/return-import/preview": "按原小票逐行核对本次退货数量，不退款或记账",
    "GET /api/reports/profit/sources": "按经营利润项目分页核对单据或流水、项目金额和对利润的影响",
    "GET /api/exchange-import/template": "下载积分兑换商品行模板",
    "POST /api/exchange-import/preview": "核对客户、仓库、兑换商品、数量与积分，不创建兑换单",
}
GROUPS = [  # 按路径开头分组，先写的先匹配
    ("/api/transfers", "收付款和收支"),
    ("/api/line-import", "开单导入"),
    ("/api/return-import", "开单导入"),
    ("/api/exchange-import", "开单导入"),
    ("/api/retail", "零售和积分"),
    ("/api/customer-prices", "客户和供应商"),
    ("/api/commission", "库存和报表"),
    ("/api/invoices", "开票登记"),
    ("/api/product-kits", "商品"),
    ("/api/exchanges", "零售和积分"),
    ("/api/vendor", "厂商后台"), ("/api/export", "Excel"), ("/api/products/import", "Excel"), ("/api/parties/import", "Excel"),
    ("/api/products/template", "Excel"), ("/api/parties/template", "Excel"), ("/api/products", "商品"), ("/api/categories", "商品"),
    ("/api/files", "商品"), ("/api/parties", "客户和供应商"), ("/api/warehouses", "仓库"), ("/api/docs", "货单"),
    ("/api/cash", "收付款和收支"), ("/api/funds", "收付款和收支"), ("/api/stock", "库存和报表"), ("/api/reports", "库存和报表"),
    ("/api/home", "库存和报表"), ("/api/settings", "设置和日志"), ("/api/logs", "设置和日志"), ("/api/health", "运行状态"), ("/api/app", "页面更新"), ("/api", "登录和员工"),
]

spec = app.openapi()
spec["info"] |= {"version": "0.1.0", "description": "进销存程序的全部接口，由 tools/app_openapi.py 从程序里导出。路径都以 /api 开头。"
                 "网页靠登录后的 Cookie；手机 App 登录时带请求头 x-erp-app（ios、android 或 desktop），拿到凭证后放进 Authorization: Bearer。"
                 "页面都带 x-erp-version 说明自己是哪一版，答复里的 x-erp-bundle 是该换成的版本。"}
missing = []
for path, ops in spec["paths"].items():
    for method, op in ops.items():
        key = f"{method.upper()} {path}"
        if key not in NAMES:
            missing.append(key)
        op["summary"] = NAMES.get(key, op.get("summary", ""))
        op["tags"] = [next(name for start, name in GROUPS if path.startswith(start))]
if missing or set(NAMES) - {f"{m.upper()} {p}" for p, ops in spec["paths"].items() for m in ops}:
    sys.exit("这些接口在 NAMES 里没对上，请补上或删掉：\n" + "\n".join(sorted(set(missing) | (set(NAMES) - {f"{m.upper()} {p}" for p, ops in spec["paths"].items() for m in ops}))))
spec["tags"] = [{"name": n} for n in dict.fromkeys(name for _, name in GROUPS)]
text = json.dumps(spec, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
if sys.argv[1:] == ["--check"]:
    if not OUT.is_file() or OUT.read_text(encoding="utf-8") != text:
        sys.exit("docs/static/openapi/app.json 和程序里的接口不一样，请运行 make api")
    print("接口说明和程序一致")
else:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"写好了 {OUT.relative_to(ROOT)}：{sum(len(o) for o in spec['paths'].values())} 个接口")
