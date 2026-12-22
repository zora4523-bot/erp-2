---
title: "代码地图"
description: "服务器、页面、测试和工具各在哪里，新功能该往哪里加。"
weight: 30
type: docs
---

## 服务器 `apps/server`

| 文件 | 负责什么 |
|---|---|
| `local.py` | 本机一键启动：起一个自己的 PostgreSQL，建表、放示例数据，再启动程序 |
| `erp/__main__.py` | 命令行：`migrate` 建表升级并对齐两边的企业名，`vendor` 建或更新运营账号，`vendor-disable` 停用运营账号并踢出会话，`vendor-reset-totp` 重置动态码，`demo` 放示例数据，`move` 搬家，`restore` 从备份找回一家 |
| `erp/config.py` | 所有配置，都从环境变量读 |
| `erp/main.py` | 程序入口：挂上各组接口，统一错误提示，安全响应头，发网页文件 |
| `erp/db.py` | 连接池、每个请求的事务、`Work`（谁、哪家企业、能做什么）、建表升级 |
| `erp/rules.py` | 单据种类、收付款种类、权限、岗位，以及移动平均成本的算法 |
| `erp/engine.py` | 审核、反审核、收付款、核销。库存、成本、往来和资金只在这里变动 |
| `erp/docs.py` | 货单接口：开单、改草稿、审核、作废、查询、转单 |
| `erp/retail_core.py` | 零售结算、原单分次退货、积分余额与兑换。以小票标识货单，由原有审核流程记账 |
| `erp/money.py` | 钱的接口：收付款、收支、互转、核销、对账单、资金账户 |
| `erp/catalog.py` | 资料：商品、分类、客户、供应商、仓库、图片、设置、日志 |
| `erp/directory.py`、`erp/recognize.py` | 门店与业务员、基础选项、文字开单候选 |
| `erp/tracking.py` | 行仓库、批次效期、串码和副数校验与查询。实际出入库由 `engine.py` 处理 |
| `erp/vouchers.py`、`erp/wallet.py` | 收支与核销单、审批、充值、储值和积分 |
| `erp/printing.py`、`erp/attachments.py` | 小票和标签、设备绑定及任务回执、附件归属 |
| `erp/portal.py`、`erp/books.py` | 电脑登录确认、企业内容和已读、套餐、账套预览与确认 |
| `erp/reports.py` | 库存查询、收发存、销售和进货统计、经营利润、首页 |
| `erp/trade_compare.py` | 按商品、天或月份核对进销、退货、均价、分摊成本和毛利 |
| `erp/inventory_flow.py` | 商品收发明细、业务来源汇总和进销存变动数量与金额 |
| `erp/order_report.py` | 销售与进货预定统计、已转数量和金额、未履约与当前库存 |
| `erp/customer_prices.py` | 客户等级、商品定价和开单适用价 |
| `erp/commission.py` | 按员工、业务员和生效方案核对提成与退货冲回 |
| `erp/invoices.py` | 按客户或供应商登记和撤销发票，核对已开和未开金额 |
| `erp/product_kits.py` | 套餐组成、条码、定价与拆分开单 |
| `erp/retail.py` | 零售小票和商品明细查询 |
| `erp/kit_sales.py` | 核对套餐版本、组成和价格，关联销售单上的整组商品 |
| `erp/report_scope.py` | 按账套支持的字段确定明细仓库、制单职员和业务员，沿用货单的经手范围 |
| `erp/exchange.py` | 会员用积分换商品、审核和作废 |
| `erp/sheets.py` | Excel 模板、导入和导出。导入逐行调用保存商品、往来单位的同一段代码 |
| `erp/profit_export.py` | 经营利润导出 Excel，复用经营利润报表口径与权限 |
| `erp/auth.py` | 客户主站登录、注册、切换企业、加入码、员工管理、开通企业 |
| `erp/ops_auth.py` | 运营后台独立认证、TOTP（RFC 6238，纯标准库）、角色权限矩阵（`admin`/`support`/`finance`/`release`）与 `staff_session` 会话管理 |
| `erp/vendor.py` | 运营后台：企业列表和使用量、开通企业、补完没开好的企业、替客户重设密码，上传和发布页面版本 |
| `erp/ops_governance.py` | 运营后台：续期、改席位等[企业变更](/docs/saas/)、更正金额、用户管理、更换手机号、操作审计。提交编号和审计脱敏也在这里 |
| `erp/ops_ledger.py` | 运营后台：跨企业的变更台账、登记金额合计和 Excel 导出 |
| `erp/ops_config.py` | 运营后台概览和软件配置，以及公开给客户页面的 `/api/public/info` |
| `erp/move.py` | 把一家企业整个拷到另一个业务库，或从备份库拷回来。按外键顺序列表、清空一家也在这里，注销时共用 |
| `erp/archive.py` | [导出全部数据](/docs/saas/#注销)：逐表转成中文表头的 CSV，边读边压缩，带上图片。新表要在这里起中文名，否则测试不过 |
| `erp/purge.py` | [注销企业和个人账号](/docs/saas/#注销)，只能从命令行执行 |
| `erp/storage.py` | 图片存取和按企业清除：对象存储，或本机文件夹 |
| `erp/bundles.py` | [远程下发](/docs/remote/)的页面版本：校验上传的包，解包到本机，按企业挑版本，发 `/b/` 下的文件 |
| `erp/demo.py` | 示例企业和示例单据 |
| `erp/migrations/` | 平台库和业务库的建表脚本，按编号执行。平台库含 `0005_ops_governance.sql`（操作审计、变更台账，企业的用途、订阅类型和版本，账号封禁）、`0006_ops_config.sql`（软件配置和变更历史）、`0007_ops_sub_kind_backfill.sql`（历史试用企业回填 `sub_kind` 并允许 `plan` 流水）、`0008_ops_staff.sql`（`staff` 与 `staff_session` 表及 `erp_app` 最小权限）、`0009_ops_ledger_adjust.sql`（台账允许 `adjust` 更正，增加提交编号和内容指纹）、`0011_company_close.sql`（企业可以是已注销，软件配置加两个协议网址）。`0010` 留给 Windows 客户端 |

## 手机 App `apps/mobile`

Capacitor 9 的工程，只是个壳：把 `apps/web` 打包好的页面装进去，界面和功能都不在这里写。`capacitor.config.json` 写着包名（现在是临时的 `com.erp2.app`，上架前要换）、名字和页面从哪来。各端怎么开发、做到哪一步见 [iOS App](/docs/ios/) 和[安卓 App](/docs/android/)，两端一起排的计划见[手机和电脑 App](/docs/apps/)。

| 位置 | 内容 |
|---|---|
| `ios/App/App/NativeBars.swift` | iOS 半原生外壳：原生导航栏、标签栏和 `Bars` 插件 |
| `ios/App/App/FaceLogin.swift` | 面容 ID 登录和记住密码 |
| `ios/App/App/ScanPlugin.swift`、`PrintPlugin.swift`、`FileExportPlugin.swift`、`SessionVaultPlugin.swift` | iOS 的相机扫码、AirPrint、存储到文件、登录凭证，各有一份检查在 `ios/Checks` |
| `ios/App/App/Updater.swift` | 远程下发：下载、验签、退回自带页面、清理旧版本 |
| `ios/App/App/Info.plist`、`Assets.xcassets` | 权限说明、网络设置，图标和启动图 |
| `android/.../MainActivity.java`、`BarsPlugin.java` | 安卓：注册插件、原生导航栏和标签栏、系统返回、键盘与系统栏留白 |
| `android/.../DevicePlugin.java`、`ScanActivity.java` | 扫码、系统文件选择与分块写入、提醒开关 |
| `android/.../PrinterPlugin.java`、`Receipt.java` | 系统打印、已配对的经典蓝牙小票机、中文小票编码 |
| `android/.../InputPlugin.java`、`SharePlugin.java` | 手持机广播、生成临时图片并调用系统分享 |
| `android/.../RadioPlugin.java`、`PrintFrame.java` | 经典与低功耗蓝牙发现和连接、写入通道、分包及超时 |
| `android/.../SessionStore.java`、`ReminderJob.java` | 加密存取登录凭证、后台检查待办 |
| `android/.../FaceLoginPlugin.java`、`FaceVault.java` | 指纹登录：弹系统指纹框，设备钥匙加密后存在本机 |
| `android/.../UpdaterPlugin.java` | 远程下发：下载、验签、退回自带页面、清理旧版本 |
| `android/app/src/test`、`android/app/src/androidTest` | JVM 单元测试、模拟器或专用测试机的设备测试 |

安卓的 Java 代码都在 `android/app/src/main/java/com/erp2/app/`，上表用 `android/...` 代替这段路径。`make ios` 打测试包、同步进 iOS 工程、打开 Xcode；`make android` 打安卓调试包。开发时在登录页的“服务器地址”填 `http://127.0.0.1:8000`；正式服务器必须是 https。

## 页面 `apps/web/src`

| 文件 | 负责什么 |
|---|---|
| `main.tsx` | 页面地址和登录前后的切换 |
| `features/business-pages.tsx` | 扩展页面的菜单分组、访问权限和按需加载 |
| `shell.tsx` | 电脑的侧边菜单，手机的底部导航和“开单”按钮 |
| `api.ts` | 调接口、出错提示、安全重试、缓存刷新；App 里带凭证和版本号，处理版本过旧和登录失效 |
| `native.ts` | 和平台有关的事都在这里：在网页、iOS、安卓还是 Windows，连哪台服务器，凭证放哪，文件怎么存，怎么打印，要不要升级，返回顺序，原生导航栏和标签栏显示什么，扫码用哪个相机，以及刷脸或指纹登录的钥匙和请 iPhone 记住密码 |
| `android.ts` | 安卓设备接口：凭证、文件、打印、扫码、提醒 |
| `mobile.tsx` | 页面中的扫码按钮和待办提醒开关 |
| `face.ts` | 刷脸和指纹登录的开启、关闭，改密码后换新钥匙，密码登录后问要不要开 |
| `update.ts` | [远程下发](/docs/remote/)：看服务器说该用哪一版，网页找时机刷新，App 下载、试用、跑通才固定，失败退回 |
| `info.ts`、`support.tsx` | 读运营后台填的软件名称、客服、帮助链接、公告和协议网址，显示在登录页、公告条和到期提醒里；登录前请人勾选同意协议 |
| `outside.tsx` | 页面以外的三件事：拨号、用浏览器打开网址、在这台设备上记一笔。鸿蒙用自己的同名文件替换 |
| `session.tsx` | 当前账号、企业、权限，以及零点刷新“今天” |
| `ui.tsx` | 通用部件：选择框（手机上是从底部弹出的列表）、对话框、提示 |
| `format.ts` | 金额、数量、日期的显示 |
| `kinds.ts` | 单据种类的名字和颜色 |
| `pages/` | 各个页面：首页、单据列表和开单、单据详情、商品、往来、库存、收付款、报表、员工和设置、打印 |
| `directory.tsx`、`pages/organization.tsx`、`pages/variants.tsx` | 基础选项、门店、业务员和商品组合 |
| `fields.ts` | 字段改名和隐藏的规则，开单、详情和打印共用；服务器小票在 `erp/printing.py` 里按同样的规则取 |
| `pages/entry.tsx`、`pages/line-options.tsx`、`pages/trade-options.tsx` | 文字与跨单带入、批次串码、单据费用和配送 |
| `pages/tracking.tsx`、`pages/balances.tsx`、`pages/vouchers.tsx` | 追溯明细、往来汇总、收支与核销凭证 |
| `peripherals.ts`、`pages/devices.tsx`、`pages/labels.tsx`、`paper-image.ts` | 本机设备设置、任务、标签和保存或分享单据图片 |
| `receipt.ts` | 小票的抬头和页脚、发到蓝牙小票机，以及结账后自动出一张 |
| `pages/computer-login.tsx`、`pages/portal.tsx` | 电脑和手机登录确认、消息、服务和账套 |
| `pages/parameters.tsx`、`pages/numbering.tsx` | 参数、授权、单号和字段配置 |
| `features/sales-analysis/` | 销售统计的按天曲线图表、分页取齐与局部样式 |
| `features/retail/`、`pages/retail.tsx` | 扫码收银、挂单取单、零售退货和小票记录 |
| `features/KitPicker.tsx`、`pages/doc-edit.tsx` | 套餐选择、等级价、扫码和草稿回填 |
| `pages/product-kits.tsx`、`pages/customer-prices.tsx` | 维护套餐和客户等级定价 |
| `pages/exchange.tsx`、`pages/invoices.tsx` | 积分兑换与销售、进货开票登记 |
| `pages/order-report.tsx`、`pages/trade-compare.tsx`、`pages/commission.tsx` | 订单履约、进销对比和业绩提成 |
| `pages/inventory-flow.tsx`、`pages/stock.tsx` | 进销存变动、来源汇总和出入流水 |
| `features/OutboundTrace.tsx` | 收银、按原单退货及兑换的批次、串码和副数量 |
| `style.css` | 全站共用样式 |

## 运营后台 `apps/ops`

独立于客户主站的前端工程，只在 `ERP_ROLE=ops` 进程中同源提供构建产物 `apps/ops/dist`，不接入远程页面包下发，也不引入第三方 UI 组件库。通过 `make ops-web` 打包，本地启动 `make app` 会同时拉起主站和运营后台，账号用 `make ops-user` 建。

| `apps/ops/src` 里的文件 | 负责什么 |
|---|---|
| `main.tsx`、`layout.tsx`、`auth.tsx` | 页面切换、菜单、登录状态和按权限显示 |
| `api.ts` | 同源请求、错误提示、下载。筛选条件还没生效时不让导出 |
| `vendorApi.ts`、`types.ts` | 接口地址、提交前校验、代码和中文名称的对照、返回内容的类型 |
| `ui.tsx` | 表单弹窗、确认框、日期范围、分页等通用部件 |
| `pages/` | 概览、企业、变更台账、用户、页面版本、操作审计、软件配置和登录 |

## 测试 `apps/server/tests`

| 文件 | 测什么 |
|---|---|
| `support.py` | 临时 PostgreSQL、真实的 HTTP 服务，`Shop` 帮你开企业、建资料、开单，`check` 核对各种余额都等于流水合计 |
| `test_flow.py` | 业务流程：数量、成本、欠款、资金每一步都和手工算的一致 |
| `test_people.py` | 谁能看什么、能做什么；几家企业之间互相看不见 |
| `test_isolation.py` | 每个接口收的每个编号都换成别家的试一遍，全部试完逐张表核对；新接口在这里登记一条请求 |
| `test_queries.py` | 所有查询接口的所有筛选条件都试一遍，新接口会自动加入 |
| `test_load.py` | 很多人同时用：不超卖、不重复开单、不卡死，账始终对得上 |
| `test_move.py` | 搬家、从备份找回一家、图片放对象存储 |
| `test_archive.py`、`test_purge.py` | 导出全部数据、注销企业和个人账号 |
| `test_sheets.py` | Excel 导入导出，以及算钱用的小函数 |
| `test_acceptance_batches.py`、`test_tracking.py` | 批次、效期、串码、副数量、调拨、盘点及组装拆卸 |
| `test_business.py`、`test_directory.py` | 文字开单、单号、资料和数据范围 |
| `test_trade.py`、`test_vouchers.py` | 税价、储值积分、费用、统计、核销、重试和并发 |
| `test_books.py`、`test_portal.py`、`test_printing.py` | 新账套和恢复、扫码和试用、打印指令、领取与回执 |
| `test_combined_schema.py`、`test_integrated_business.py` | 两种历史库升级、跨账套及交易链路，含积分、追溯和退货尾差 |
| `test_profit_export.py` | 经营利润导出 Excel：口径核对、费用增减、退货、空期间、跨企业隔离与权限拒绝 |
| `test_retail_core.py` | 收银重试、并发退货、分摊尾差、作废冲回、散客和企业隔离 |
| `test_ops_integration.py` | 运营后台端到端：企业开通与变更、重试不重复登记、变更台账、更换手机号、企业名同步 |
| `test_ops_governance.py`、`test_ops_config.py` | 用户管理、审计脱敏和只追加，软件配置的校验、并发和公开内容 |
| `test_demo.py` | 示例数据换个日期也造得出来 |
| `test_ops_security.py` | 运营后台安全测试：防爆破、TOTP 重放拒绝、Cookie 隔离、越权与跨进程路由拒绝 |

全部测试组及运行命令见[测试](/verify/labs/)。零售及报表的页面入口、操作顺序和金额核对见[收银、退货和对账](/business/retail/)。

## 工具和文档

| 位置 | 内容 |
|---|---|
| `ops/pigsty/` | 集群与告警模板、操作步骤。见 [Pigsty 部署](/docs/pigsty/) |
| `tools/print_box.py` | [云打印接收端](/docs/printing/)，支持写文件验证和发送到局域网打印机 |
| `tools/app_openapi.py` | 从程序导出接口说明到 `docs/static/openapi/app.json`，每个接口一句中文说明 |
| `tools/docs.sh`、`tools/check_site.py` | 生成文档站、检查站内链接 |
| `tools/ios_check.sh` | 编译 iOS 工程，在模拟器里跑 `ios/Checks` 的原生检查 |
| `tools/bundle.py` | 把打包好的页面做成远程下发的压缩包，离线签名 |
| `docs/` | 本站源文件。生成的 `docs/public/` 不入库 |
| `Makefile` | 常用命令，`make help` 可以列出来 |

## 新功能往哪加

- 新的单据种类：先在 `rules.py` 的 `DOCS` 里登记它对库存和欠款的影响，再在 `docs.py` 核对内容，在 `engine.py` 记账。
- 新的钱的单：在 `rules.py` 的 `CASHES` 里登记，记账写在 `engine.py`。
- 新的权限：加进 `rules.py` 的 `PERMS`，再决定哪些岗位默认带上。页面按权限显示菜单。
- 新的报表：写在 `reports.py`，只读已审核的单据和流水，不另存一份数字。
- 新的表或字段：在 `migrations/biz/` 新增脚本。新明细表用 `company` 隔离，企业主表用 `tenant.id`。启用 RLS，逐表授予 `erp_app` 最小权限，核对外键复制顺序和[恢复测试](/verify/labs/)。指向大表的外键要有对应索引，否则恢复和注销时每删一行都要扫整张表。
