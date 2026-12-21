---
title: "技术架构"
description: "React 网页与 FastAPI 共用一套业务规则。Pigsty 管理 PostgreSQL，平台库路由到按企业隔离的共享业务库。"
weight: 20
type: docs
---

电脑和手机使用同一套 React 页面。FastAPI 校验身份、执行业务事务并提供打包好的静态文件。每家企业只有一个活动业务库，多个企业可共享该库。应用主机和数据库主机分别扩容。

```mermaid
flowchart TB
  B[浏览器 · React] -->|HTTPS| P[反向代理]
  N[iOS、安卓 App · 原生导航与设备功能] --- W[随包安装的 React 页面]
  W -->|HTTPS · 凭证和版本| P
  V[厂商后台 · 开通企业、发布页面版本] --> P
  P --> A[FastAPI · asyncpg]
  A -->|5433| H[应用机 HAProxy]
  H -->|6432| G[pg-erp 当前主库的 PgBouncer]
  G --> PL[(platform · 账号与企业路由)]
  G --> Z[(biz0 · 共享业务库)]
  A -->|5441| H1[应用机 HAProxy · 扩容后]
  H1 -->|6432| G1[pg-biz1 当前主库的 PgBouncer]
  G1 --> O[(biz1 · 共享业务库)]
  A --> F[附件桶]
  M[Pigsty · PostgreSQL 18] -.-> G
  M -.-> G1
  M --> R[pgBackRest · 独立备份桶]
```

## 技术栈

| 层 | 用的东西 | 版本 | 说明 |
|---|---|---|---|
| 服务器语言 | Python | 3.12 | 金额全部用 `Decimal`，不用浮点数 |
| 接口框架 | FastAPI、Starlette、Pydantic | 0.168.3、1.11.2、2.14.4 | Pydantic 校验每个请求，错误转成中文提示 |
| 运行 | uvicorn，带 uvloop 和 httptools | 0.58.0 | 状态都在数据库里，可以开多个进程 |
| 数据库 | PostgreSQL | 18 | 本机开发使用持久化实例，测试使用临时实例。部署用 [Pigsty](https://pigsty.cc/) 4.7.0 |
| 数据库驱动 | asyncpg | 0.32.0 | 直接写 SQL，没有 ORM，值一律走参数 |
| 图片存储 | boto3 | 1.45.5 | 连对象存储。图片名字随机、只写一次，数据库恢复到以前也对得上 |
| Excel 和搜索 | openpyxl、pypinyin | 3.1.5、0.56.0 | 导入导出 Excel；商品和客户可按拼音首字母搜 |
| 页面 | React、TypeScript、Vite | 19.3.1、7.1.2、8.4.4 | 一套页面，电脑显示侧边菜单，手机显示底部导航 |
| 页面里的工具 | React Router、TanStack Query、big.js、Lucide | 8.5.5、5.108.9、7.0.1、1.94.0 | 路由、接口缓存与重试、金额计算、图标。样式是手写 CSS |
| 手机 App | Capacitor | 9.2 | 把同一套页面装进 iOS（16 及以上）和安卓（8 及以上）App，两端共用页面和原生导航协议，扫码、打印、文件这些设备能力各自接入，见 [iOS App](/docs/ios/)、[安卓 App](/docs/android/) |
| Windows 客户端 | Electron | 45 | 把同一套页面装进 Windows 程序，能直接打到指定的打印机 |
| 文档 | Hugo、OINK 主题 | 0.172.4、1.9.1 | 就是本站 |

服务器依赖固定在 `apps/server/requirements.txt`，页面依赖固定在 `apps/web/package-lock.json`。页面已经打包成静态文件，由同一个程序发出。

刻意没用的东西：Redis、消息队列、微服务、ORM、界面组件库。第一版的规模用不上它们，少一样就少一处会坏的地方。

## 平台库和业务库

| 库 | 放什么 | 谁来连 |
|---|---|---|
| 平台库 `platform` | 登录账号、买家企业（账号数、到期日、暂停）、谁在哪家企业上班、登录凭证摘要、输错密码计数、远程下发的页面版本 | 程序和厂商后台 |
| 业务库 `biz0`、`biz1` 等 | 每家企业的员工权限、商品、客户、仓库、单据、三本流水、日志、图片记录 | 程序 |

业务库的企业主表使用 `tenant.id`，其余业务表使用 `company`，均启用 PostgreSQL 行级安全（RLS）。每个请求一开始调用 `enter(企业, 账号)`，在本事务内写入当前企业。之后的每条查询都自动只看本企业的行，程序哪里忘了写企业条件也查不到别家。详见[企业之间怎么隔开](/decisions/tenant/)。

程序平时用 `erp_app` 身份连库。它不能建表改表，流水和日志只能新增，不能修改和删除。建表升级、迁移和恢复使用独立运维身份 `erp_owner`，通过所属集群的 5436 主库入口连接。

## 一个请求怎么走

1. 浏览器带着 Cookie `erp_session` 发请求。改数据的请求还要带请求头 `x-erp: 1`，别的网站伪造不了。
   手机 App 随包安装页面，发请求时用凭证和版本号。系统检查待办也复用[这套身份和权限](/api/client/)。
2. 程序拿凭证摘要到平台库查登录，得出账号和当前企业。库里只存凭证的 SHA-256 摘要，库被看到也拿不到能用的凭证。
3. 同一次查询还取出这家企业在哪个业务库、账号数、到期日和是否暂停。到那个业务库开一个事务，调用 `enter`。员工被停用、企业被暂停或已过期，都在这一步挡住。
4. 接口函数核对权限、仓库范围和能否看成本，然后做事。库存、成本、往来和资金只在 `erp/engine.py` 里变动。
5. 事务提交成功后才回复成功。数据库忙、换主库或两张单互相等待时回复 503 和 `code: retry`。页面只对重复了也无妨的请求自动重试：查询、带着单据编号的提交，以及审核、作废这类动作。同一个编号重复提交不会开出两张单，同一个动作重复做也只算一次。

## 记账的核心规则

- 库存、往来、资金各有一本流水：`stock_move`、`party_move`、`fund_move`。只加不改，反审核时再记一笔相反的。余额表随时可以由流水合计重算，测试每次都核对。
- 成本是全公司按商品的移动平均，数量分仓库记。规则见[库存成本](/decisions/valuation/)。
- 加锁顺序固定为：往来单位 → 单据 → 商品成本 → 仓库库存 → 收付款单 → 资金账户。很多人同时开单也不会互相卡死。
- 金额 2 位小数，单价 4 位，数量 6 位。接口里金额和数量都用字符串传，页面用 big.js 计算，不丢分。

## 安全

- 密码用 scrypt 加盐保存，至少 8 位。同一个手机号连续输错 5 次、同一个 IP 输错 50 次，锁 10 分钟。
- Cookie 设为 HttpOnly、SameSite=Lax。打开 `ERP_HTTPS` 后只走加密连接，并发出 HSTS。
- 每个回复都带内容安全策略、禁止被嵌入等响应头。接口回复不缓存。
- 没有看成本权限的人，接口里不返回进价、成本和利润。从供应商欠款能推出进价，所以也一并隐藏。

## 时间

“今天”按 `ERP_TIMEZONE` 计算，默认 `Asia/Shanghai`，与服务器自己的时区无关。单据日期、报表日期都用这个时区。时间以当地时间发给浏览器，页面照着显示。页面在当地零点会重新取一次“今天”。

## 配置

程序只读环境变量。默认值只适合在自己电脑上试。

| 变量 | 作用 | 默认 |
|---|---|---|
| `DB_URLS` | 运行服务按库配置 JSON。platform 和 biz0 用 5433，biz1 用 5441 | 空 |
| `DB_OWNER_URLS` | 仅运维命令使用的直连地址，格式同上 | 空 |
| `ERP_RESTORE_URL` | 仅恢复命令使用，指向隔离还原的业务库 | 空 |
| `DB_POOL_MAX` | 每个进程对每个库的连接数上限 | 10 |
| `ERP_TIMEZONE` | “今天”按哪里算 | Asia/Shanghai |
| `ERP_HTTPS` | 对外用 HTTPS 时必须打开 | 关 |
| `ERP_OPEN_SIGNUP` | 允许自己注册企业。正式收费时关掉，由厂商后台开通 | 关 |
| `ERP_TRIAL_DAYS`、`ERP_TRIAL_SEATS` | 自己注册时的试用天数和账号数 | 30、5 |
| `ERP_APP_ORIGINS` | 允许的 App 来源，以逗号分隔，不带 Cookie | `capacitor://localhost,https://localhost` |
| `ERP_MIN_APP_VERSION` | App 最低版本，例如 `0.1.0`，低于此版本提示升级 | 空 |
| `ERP_SESSION_DAYS` | 登录多久后要重新登录 | 30 |
| `ERP_S3_BUCKET` | 放商品图片的对象存储桶。空着就放本机文件夹，正式环境要填 | 空 |
| `ERP_S3_ENDPOINT`、`ERP_S3_REGION`、`ERP_S3_KEY`、`ERP_S3_SECRET` | 对象存储的地址、地域和钥匙。用 S3 协议 | 空 |
| `ERP_S3_STYLE` | 桶名放在域名里填 `virtual`，自己搭的存储多半填 `path` | virtual |
| `ERP_FILES_DIR` | 没填桶名时，图片放在哪个文件夹 | `.lab/files` |
| `ERP_WEB_DIR` | 打包好的页面在哪 | `apps/web/dist` |
| `ERP_API_DOCS` | 打开后可在 `/api/docs-ui` 看接口 | 关 |
| `ERP_APP_ORIGINS` | 允许哪些 App 页面跨域调接口，逗号隔开 | `capacitor://localhost,https://localhost` |
| `ERP_MIN_APP_VERSION` | App 低于这个版本就请用户升级 | 空，不检查 |

## 部署和扩容

本机用 `make app`。云上试用为独立应用主机和一台数据库主机。收费前把首组扩到三节点，实测同步复制、主库故障和备份恢复。高峰 CPU 超过 50%、单库超过 500 GB，或磁盘余量不足时提前评估升配或增加业务库组。

按 [Pigsty 部署](/docs/pigsty/)配置网络、身份、连接、备份与监控，按[企业隔离与恢复](/decisions/tenant/)迁移和找回单户。开通收费以[上线清单](/verify/gates/)为准。
