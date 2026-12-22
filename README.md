# ERP 2

给中小企业用的在线进销存。一家企业买回去，可以给员工开多个账号，电脑和手机用浏览器打开就能用。手机 App 有[安卓、iOS](docs/content/docs/apps.md)和[鸿蒙](docs/content/docs/harmony.md)，都还是测试版。很多家企业共用一套程序，各家的数据互相看不到。

**现行架构**采用 React 和 TypeScript 网页、FastAPI 和 asyncpg 服务端、Pigsty 4.7.0 管理的 PostgreSQL 18。平台库记录企业路由，业务库按企业编号启用行级安全（RLS）。本机开发直接运行 PostgreSQL。云上试用从一台数据库主机开始，收费前首组须通过三节点验收，之后按组扩容。详见[部署手册](docs/content/docs/pigsty.md)和[单企业恢复](docs/content/decisions/tenant.md)。

**现在能用的功能**

- 销售、进货：订单、出入库单、退货，订单可以分几次交货，定金自动抵；客户等级价、套餐、贴一段文字开单
- 零售：扫码收银、挂单、退货、积分兑换和储值，结账后能自动出小票
- 库存：多仓库、调拨、盘点、组装拆卸、其他出入库，按移动平均算成本；批次和保质期、串码、颜色尺码、多单位
- 往来和资金：收付款、核销、对账单、多个资金账户、日常收支、凭证、开票登记
- 报表：销售和进货统计、进销对比、订单进度、经营利润、收发存，能导出 Excel
- 员工：按岗位给权限，可以限制看成本、只看自己的客户、只用指定仓库
- 打印：A4、三种针打纸、58 和 80 毫米小票、商品标签，能接云打印盒子
- 数据：商品和往来单位从 Excel 导入，老板能一次导出全部数据，账套可以归档，企业和账号可以注销
- 运营后台，单独部署：开通企业、续期、加账号、重设密码、登记金额、查审计

**还没有的功能**：正式会计账和报税、短信验证码、在线付款、断网开单、拍照识别单据。接下来补什么、哪些先不做，见[待完善功能](docs/content/docs/roadmap.md)。还没有上线，上线前要做的事见[上线清单](docs/content/verify/gates.md)。

## 打开进销存

需要 Python 3.12、Node.js 24 和 PostgreSQL 18，适用于 macOS 和 Linux，Windows 可用 WSL。第一次先安装，以后只要 `make app`。

```sh
make app-setup
make app
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，用示例老板 `13800000000`、密码 `demo1234` 登录。销售员是 `13800000001`，密码相同。示例账号只用于本机试用。

运营后台在 [http://127.0.0.1:8001](http://127.0.0.1:8001)，要单独建账号。开着 `make app`，在另一个终端运行下面这条，设好密码后把打印的 `otpauth://` 地址加进身份验证器：

```sh
make ops-user PHONE=13900000001 NAME=管理员 ROLE=admin
```

同一个无线网里的手机也想打开时，用 `make app HOST=0.0.0.0`。数据都在 `.lab/` 里，想从头再来就删掉 `.lab/pgdata`。找不到 PostgreSQL 时，用 `make app PG_BIN=/路径/bin` 指明位置。

## 改代码

| 命令 | 什么时候用 |
|---|---|
| `make -j6 test-app` | 改完代码，用临时数据库跑全部测试 |
| `make test-web` | 改了页面，跑客户页面和运营后台的前端测试 |
| `make test-app-move` | 单独验证跨库迁移、单企业恢复和附件 |
| `make web` | 改了客户页面，重新打包 |
| `make ops-web` | 改了运营后台页面，重新打包 |
| `make android` | 用 JDK 21 和 Android SDK 构建安卓调试 APK，见[详细步骤](docs/content/docs/android.md) |
| `make android-check`、`make android-device` | 分别跑安卓单元测试和 lint、专用模拟器上的设备测试 |
| `make ios`、`make ios-check` | 同步并打开 iOS 工程，单独编译原生文件的检查 |
| `make harmony-check` | 改了页面或接口后，检查鸿蒙的页面补丁和接口清单，见[鸿蒙手册](docs/content/docs/harmony.md) |
| `make api` | 改了接口，重新导出接口说明 |
| `make serve` | 在本机打开开发手册，[http://127.0.0.1:1313/](http://127.0.0.1:1313/) |
| `make verify` | 提交前：跑测试、核对接口说明、生成文档站并检查链接 |

文档站用 Hugo 0.172.4、Go 1.27.5 和 [OINK v1.9.1](https://github.com/pgsty/oink/tree/v1.9.1) 主题。

[从这里开始](docs/content/docs/start.md) · [技术架构](docs/content/docs/architecture.md) · [功能清单](docs/content/business/catalog.md) · [上线清单](docs/content/verify/gates.md) · [许可范围](LICENSE.md)

## 代码地图

| 位置 | 包含的内容 |
|---|---|
| [apps/server](apps/server) | 服务器程序，Python 和 FastAPI。记账规则在 `erp/engine.py`，表结构在 `erp/migrations/`，测试在 `tests/` |
| [apps/web](apps/web) | 页面，React 和 TypeScript，电脑和手机共用一套 |
| [apps/ops](apps/ops) | 运营后台的页面，单独部署 |
| [apps/mobile](apps/mobile) | 安卓和 iOS 的外壳：原生导航、系统返回、相机、打印、文件、登录凭证，安卓还有待办提醒 |
| [apps/harmony](apps/harmony) | 鸿蒙工程，页面取自 `apps/web`，鸿蒙不同的地方放在补丁里 |
| [ops/pigsty](ops/pigsty) | 部署模板、备份告警与操作步骤。正式配置和密钥在仓库外生成 |
| [tools](tools) | 导出接口说明、生成和检查文档站 |
| [docs](docs) | 开发手册源文件。生成的站点不入库 |

## 一笔可复验的销售

两个仓库各进 10 件，单价 5 元与 9 元。卖出 3 件，再进 3 件每件 27 元。平均成本升到 10 元后客户退回 1 件，仍按原出库成本 7 元冲回。最后存货 207 元、销售成本 14 元、销售净额 24 元、毛利 10 元。测试 `test_average_cost_sample` 每次都核对这组数字，过程见[一笔销售](docs/content/business/sale.md)。

## 开源协作

服务器程序、工具和构建配置使用 AGPL-3.0-only，页面和接口说明使用 Apache-2.0，自编文档使用 CC BY 4.0。具体范围见 [LICENSE.md](LICENSE.md)、[REUSE.toml](REUSE.toml) 与 [第三方声明](NOTICE.md)。欢迎按[贡献指南](CONTRIBUTING.md)附上可复现的失败用例和验证结果。
