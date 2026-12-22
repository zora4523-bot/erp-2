---
title: "鸿蒙客户端方案"
description: "以 ERP 2 页面和权限为基线，明确 ArkWeb、ArkTS、接口、系统能力和验收责任。"
weight: 48
type: docs
---

> [!NOTE]
> 本页记录并入主线以前的主版（81 个接口）和扩展版（152 个接口）。现在的源码、接口数和与网页的差别见[开发手册](/docs/harmony/#源码在哪条线)，合并后的检查结果见[开发记录](/docs/log/#鸿蒙并入主线)。

## 交付口径

本页主版以 497e011 为准。另见[四端联调快照的独立适配](#四端联调快照的独立适配)。

目标是用户在同一企业、同一岗位、同一批数据上能完成 ERP 2 已有的每项操作，金额、库存、可见行、拒绝原因与原端一致。基准是 main 的 497e011。对照 feat/clients 的 5278e39，补齐安卓及 iOS 的移动交互。对照分支只读，鸿蒙代码与主线 Web 分开。厂商登录也保留。另有企云记 5.3.1 的 55 组、190 个静态页、16 类单据、202 条操作条件和平台声明。它们用于逐项查漏。静态注册不能证明 ERP 2 已有相应服务或权限，不能从样本擅自添加财务动作。以[业务清单](/business/catalog/)和当前服务器规则判定差异，单列样本缺项。

### 源码与移动版的对应关系

[接口逐项比较表](/harmony/contracts.csv)按 HTTP 方法和路径取并集。`tools/contracts.py` 对照四份 OpenAPI。主线 75 项声明原样保留，5278e39 移动端的 79 项请求、响应和数据模型均匹配。三处设备登录说明改用跨端名称。另加申请和撤销只读待办授权两项，合计 81 项。各项至少有一次隔离环境成功请求。协议覆盖和权限覆盖要分别看。

| 对照点 | 鸿蒙实现与边界 |
|---|---|
| `apps/web/src/native.ts` 的返回、导航和版本 | 物理返回键先交弹层和未保存表单，ArkUI 底栏按权限重组，标题和页面按钮保留在 React。收到 426 时阻断业务并提供本机退出。 |
| 服务器、凭证和 `face.ts` | 对应移动端锁定服务器的发行配置，正式地址在构建时指定。测试包固定回环，借测试机 2 转发，未开放用户输入任意地址。系统认证和 ASSET 替代平台专用面容凭证。保留登录框自动填充语义，系统密码管家接管效果待真机测。 |
| `mobile.tsx`、文件和打印 | 系统扫码、图片选择、生成工作簿和选择保存位置、系统打印及配对小票机均经单项桥操作。工作调度使用只读待办授权。无权限或无硬件时见下表。 |
| 主线与后续分支 | `feat/clients` 的 b060b97 和 dce6159 具有相同的 OpenAPI，比移动基准多了应用版本检查、上报、厂商页面包列表、上传、发布这五项。它们依赖另一套页面分发服务和协议，主线没有。此版仍通过 HAP 更新，未接入这套远程发布与热切换。 |

选择只加载包内代码，便于审计获得桥权限的脚本和重现安装结果。参考华为 [ArkWeb 安全开发](https://developer.huawei.com/consumer/cn/doc/doccenter-app-security/bpta-arkweb-component-security/) 与[应用市场审核指南](https://developer.huawei.com/consumer/cn/doc/50104)。这是工程上的信任边界，不能据此概括成平台禁止所有动态内容。将来合并页面分发服务时，应协调 426 的升级与重载语义、退出和撤销授权豁免、平台头和厂商权限，单独验证混合版本。平台迁移按完整文件名计入 `schema_version.name`。`0002_devices.sql` 与对照分支一致，`0003_reminder.sql` 和 `0003_bundles.sql` 名称不同。在测试机 2 以 dce6159 和本次版本分别建库，双向切换、回退和再切换通过。迁移记录可以共存。两套版本中间件仍需在合并分支时统一，详见[升级实测](/verify/harmony/)。

## 四端联调快照的独立适配

另以 `integration/four-review` 的固定提交 `54bb35ac2a26d98dbfdad920c1722f75e2bdce52` 做兼容验证。这份源码已有主线尚未提供的业务。将鸿蒙适配和测试放在独立副本，保留原 Web、安卓和 iOS 的源码。主版使用 `com.erp2.harmony.lab` 与 18082，扩展版使用 `com.erp2.harmony.integration.lab` 与 18084。两边各用一个暂存数据库环境。页面、服务和迁移都应选择同一列。

| 组成 | 主版 | 扩展联调版 |
|---|---|---|
| 业务来源 | 497e011 和 5278e39 的移动交互 | 54bb35a 的 Web、移动端及服务端 |
| 业务路由 | 23 个模板 | 34 个模板，增加 11 个 |
| 接口 | 81 项 | 152 项，保留该快照 150 项请求和响应，另加两项只读待办凭据管理 |
| 版本更新 | 随 HAP 发布 | 同样随 HAP 发布。保留厂商对其他客户端页面版本的管理 |
| 独立验证 | 主线单据、库存、资金、跨企业、打印、恢复 | 另验收银、退货、积分、开票、调拨、提成、履约、套餐、客户价和更多工作簿 |

相对主版，新增的 71 项中有 66 项业务操作、5 项其他端的页面分发操作。已有的 `GET /api/stock/moves` 增加来源、商品搜索、分类、往来单位、经手人和文本筛选。单据输入增加可选的 `kits`，设置输入增加可选的 `points_rate`。用 [152 项协议表](/harmony/expanded/contracts.csv) 分清路径、输入模型和用途。原端三条面容登录说明统一改为设备快捷登录。可选字段与迁移记录可共存，无法据此认定不同版本服务能混用。

**信任边界。** 继续采用一个 ArkWeb。厂商页面只能调用声明过的查询、选取 ZIP 上传和变更版本状态。设备先校验厂商身份，服务端复核角色和文件。选中的二进制经系统文件接口和原生 RCP 发送，Web 拿不到文件路径或任意地址的请求能力。鸿蒙桥拒绝其他端的 `/app/check` 与 `/app/report`，不会在本机执行上传的页面。测试只使用隔离库的草稿，未在真实环境更改分发状态。

**性能取舍。** 复用原端 React 状态和金额算法能避免在原生侧再维护一次收银与退款。代价是扩展版打包了更多脚本，冷启动需要加载整个本地资源。导出先把网络片段收进最多 96 个 256 KiB 缓冲块，再逐块保存。该路径不用再次拼成整份文件，仍占用最多 24 MiB 文件内容和系统缓冲。上传用一份连续内存，普通表格至多 8 MiB，厂商管理其他端的 ZIP 至多 30 MiB。进程峰值还受渲染和 SDK 分配影响。大包导入和高频扫码需要在目标硬件另测。

## 两条半原生路径

| 方案 | 操作路径 | 工程代价 | 性能和风险 |
|---|---|---|---|
| ArkUI 为主，复杂报表和打印留给 ArkWeb | 登录、企业、资料、单据、库存、资金用原生页面，ArkTS 维护表单、缓存和路由 | 至少再实现十类货单、多种资金动作和七个岗位的可见性。每次改价、核销、转单和盘点需双端回归 | 高频录入可少一次跨端传输，原生长列表能独立优化。原生表单和 Web 打印间要传上下文。两份状态与金额展示更难保持一致 |
| **单 ArkWeb 复用 React，ArkUI 负责外壳与设备** | 随包加载一套页面，受限 JSBridge 接 ArkTS 网络、凭证、系统选择器、扫码、打印和通知 | 同一套路由、表单和 big.js。只在构建副本中接入鸿蒙适配，接口与主线同步检查 | 首次要启动 Web 引擎。保留一个实例，列表分页，报文分块限流，二进制文件尽量不穿桥。设备与页面恢复要单测 |

选择第二条。先实测分辨率、冷启动、包体、扫码到行、500 行单据与大工作簿，再决定是否局部迁移。模拟器时延包含转发和调试成本，不折算真机指标。只有定位到单个热点时才迁移该组件。没有两套实现的同机性能结论。

## 调用边界与失效策略

1. Stage 单 UIAbility。包内 resource://rawfile/index.html 加载经典脚本和样式，React 管理内存路由。禁止外部导航、窗口、文件系统、Web 网络和子框架。CSP 仅允许包内脚本和受控图片。JSBridge 的对象白名单限定 resource、rawfile 和入口，另核对主框架完整地址。离开时删除注册。缺桥、版本不合、渲染崩溃显示本地恢复界面。
2. 只接受定长编号、协议版本、当前代次和枚举操作。校验方法、路径、query、体积与并发，按 OpenAPI 核对清单。禁止透传地址、头、命令、文件路径、任意脚本。消息分片有总量、顺序、超时和取消上限。回包只注入编码后的数据，设备操作由用户主动触发。
3. 原生 RCP 固定 HTTPS 根，证书按系统校验，禁止重定向。调试包另用独立标识和固定回环，借 hdc rport 连隔离测试库。正式构建禁止调试地址。原生发送 `X-ERP`、`X-ERP-App`、`X-ERP-Platform` 和 `X-ERP-Version`。登录后按请求附 Bearer。企业业务、文件和提醒必须带 `X-ERP-Company`。原生令牌、Cookie 和设备钥匙不返回页面。利用原生 ASSET 配合系统用户认证可选快捷登录，仍可输入密码。后台待办须另行授权，切换、注销、失效即清理。普通业务只在前台发起。
4. 登录、注册、选企业、加入、退出串行。每次变更使旧回调和查询缓存失效，清理内存草稿、图像与导航。选店后重新获取 /me，受阻账号仍能换店和退出。旧店在途写未决时禁止切店。服务器对鸿蒙业务请求强制检查期望企业头，与实际会话比对，按平台库唯一活动路由进入业务库，执行原有权限、RLS、库存及资金事务。只移植移动端必要的设备、版本与提醒接口，保持原 Web Cookie 路径。
5. 查询可有限重试，新建单据与收付使用原 key，未知结果应先核对。同一用户可见结果以服务端为准。修改、打印记次、核销和其他非幂等操作不自动重放。断网保留当前输入和已加载内容，恢复时刷新，禁止离线排队过账。退出使本地会话失效，异步通知服务端并提示离线时远端会话可能存续至到期。权限收回或账号变化清理旧视图。
6. 拒绝摄像头、选图、蓝牙、通知、系统认证或打印失败时保留人工输入、密码、系统打印或首页检查路径。蓝牙仅限用户选中的已配对经典小票机。系统打印等任务成功，直打在确认出纸后才请求 printed 一次。预览、取消、失败、超时、切店后的旧任务不计。提醒只比较本人当前企业分类数量，不展示客户和金额。

## 功能和拒绝路径

| 入口 | 必须完成 | 必须拒绝或隔离 |
|---|---|---|
| 登录、试用、邀请、换店、改密、厂商 | 口令与系统认证、单店自动进入、多店选择、临时密码、暂停提示、开通续费与重设 | 非厂商后台、未加入企业、跨店旧请求、无效设备 |
| 首页、更多、员工、设置、日志 | 七岗位菜单、21 权限、本人范围、仓库、成本、审核与结账配置 | 停用账号、受限岗位越权、无成本利润 |
| 商品、单位、分类、图片、客户和供应商 | 系统选图、扫码与手输、Excel 模板、导入、导出、信用与期初 | 超限文件、歧义条码误加、他人客户 |
| 销售和采购 | 订单、定金、分次转单、退货、草稿、复制、修改、生效、反审、作废、预览 | 重复入账、超量退货、未授权改价和低价 |
| 库存 | 入库、出库、调拨、盘点、仓库、存量与流水 | 越仓、无权成本、盘点重复行 |
| 资金 | 收付、退款、预收预付、核销与撤销、其他收支、互转、余额调整与对账 | 重复记账、越权查看供应商欠款 |
| 报表、文件与打印 | 购销、经营利润、收发存、六类导出、四种纸型和对账单 | 缺权限导出、取消记次、打印失败自动重打 |

## 华为依据

测试机 2 使用 HarmonyOS 6.1.1 SDK API 24。各接口使用对应 SDK 声明，最低版本以工程 compatibleSdkVersion 为准。设备能力还需运行时判断。

本组文档的 50 个华为链接已在浏览器加载。核对响应、重定向后的文档标识及实际一级标题，记录在验收归档 `environment/huawei-pages.csv`。旧版打印、设备配对、延迟任务与拨号链接虽返回 HTTP 200，实际进入版本总览，已换为对应章节。API 等级另以[测试机 2 的官方 SDK 声明核对表](/harmony/sdk.csv)为依据。

| 领域 | 接口、起始级别和说明 |
|---|---|
| 容器 | [Web](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/arkts-basic-components-web/) 与 [WebviewController](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/arkts-apis-webview-webviewcontroller/) 自 API 9 使用控制器。[JSBridge 权限](https://developer.huawei.com/consumer/cn/doc/harmonyOS-faqs/faqs-arkweb-160/)与[导航拦截](https://developer.huawei.com/consumer/en/doc/harmonyos-references/arkts-basic-components-web-events/)从 API 12 使用。异步方法通过回调返回，权限路径是前缀匹配，需配合入口检查。 |
| 通信与身份 | [RCP](https://developer.huawei.com/consumer/en/doc/harmonyos-references/remote-communication-rcp/) 会话自 API 11，接收回调与无进展超时自 API 12。[ASSET](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-asset/) 自 API 11，[带认证的查询](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/asset-js-query-auth/)用挑战值、系统认证及完成清理。 |
| 扫码与文件 | [Scan Kit 默认界面](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/scan-scanbarcode/)从 API 11，系统预授权。[文档选择器](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-file-picker/)自 API 9，[选图](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/select-user-file/)用 PhotoAccessHelper。 |
| 输出 | [Web 打印适配器](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/web-print/) API 11，[PrintTask](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-print) API 10。[配对设备](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-bluetooth-connection/) API 10。 |
| 待办 | [延迟任务](https://developer.huawei.com/consumer/cn/doc/harmonyOS-guides/work-scheduler/)由系统按条件调度，结合[通知授权](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/push-send-alert/)，不保证准点。 |
| 构建 | [命令行构建](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/ide-hmos-command-line-building-app/)与[调试签名](https://developer.huawei.com/consumer/cn/doc/app/agc-help-debug-overview-0000001955332054/)分开验收。模拟器不代表真机签名。 |

更多 API 的引入版本、权限和设备限制见[鸿蒙开发手册](/docs/harmony/)。[功能对照](/decisions/harmony-matrix/)逐行链接参考清单，[专项验收](/verify/harmony/)按证据区分接口、界面和真机。[评审记录](/decisions/harmony-review/)保留各轮异议、修改与剩余验证项。

## 评审后冻结的契约

- **版本与路由。** [版本对应关系](https://developer.huawei.com/consumer/en/doc/harmonyos-releases/app-compatibility-upgrade/)为最低 5.1.0(18)，目标 6.1.1(24)。使用 React Router 内存路由，useLocation 处理选择企业和厂商页，所有内部链接、返回、打开打印和退出均经适配。禁止依赖地址栏、localStorage 和浏览器历史。401、换店、加入、登出取消查询并清空 QueryClient、按代次重挂载页面。受阻仍能进入选择企业页。
- **服务器契约。** X-ERP-Platform 为 harmony 时 GET /open 必须有 harmony=1，旧服禁止发密码。登录只取原生 Bearer，RCP 不设 CookieRepository，鸿蒙登录响应不设 Cookie。业务请求缺少 X-ERP-Company 或与真实会话不符时返回 409 scope。账号级的 /me、选企、加入、改密、退出、设备和厂商请求不带企业头，以便处理企业过期、未选店与账号受阻。Web 不要求新头。GET /me 在新身份下先读取真实企业及权限，再允许业务。鸿蒙使用 `ERP_MIN_HARMONY_VERSION` 单独控制 HAP 最低版本，留空仅关闭下限。版本为 1–4 个点分数字段，每段 1–8 位，缺位按零补齐。客户端缺头、格式不符或过旧返回 426，服务端下限格式错误返回 503 和 `version_config`。注销和撤销待办不受此限制，原端沿用 `ERP_MIN_APP_VERSION`。端点按方法、路径与查询参数逐项核对 OpenAPI，新增路径需显式批准。
- **授权分开。** 从 5278e39 定向移入 POST /devices、DELETE /devices/{ref}、POST /login/device 和 GET /home/reminders。设备钥匙用系统认证保护。主 Bearer 默认只留内存。用户明确开启保持登录后，ASSET 要求已设锁屏凭证且设备已解锁，另须加密数据库中的七天标记有效。恢复时重新核对账号和企业，实际期限取服务端会话和本地标记较短者。新增 POST /reminders 开关专用随机只读凭据，后台只带 Reminder 方案、原企业号和版本读取 /home/reminders，不能访问业务。该凭据在 ASSET 单独保存，服务器只存摘要。退出、改密、停用提醒、加入、换店和到期后失效。账号停用或企业冻结沿用业务库检查。离线退出先撤任务与本地计数，只保留撤销所需的专用凭据。进程重启后再登录，先凭该凭据 DELETE /reminders 自撤销，清理失败时阻止新操作者接手。后台通知仅有通用文案。
- **重试。** 仅页面对 GET 的网络失败、503 及服务端有 key 保证的 POST /docs、POST /cash 有限重试。桥错误和其他写零次。写中拒绝切换，传输超时或回执丢失提示查原单和流水，再由人决定。旧代次不得自动补发。RCP 不增加重试循环。打印计次从通用动作剥离，成功后在原生通道单发。
- **传输与设备。** 固定方法收分片，回包脚本只含约束后的编号、整数与 Base64 数据，禁止拼入业务文本。商品图使用 [WebResourceResponse](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/arkts-basic-components-web-webresourceresponse/) 传二进制，带代次，禁止缓存。上传由系统相册或[拍摄控件](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-camerapicker/)选取，压缩后限 2 MiB。工作簿导入 8 MiB，导出限 24 MiB。原生按响应分片累加、超限取消，完成格式和会话检查后再打开系统保存面板，按 256 KiB 分段写。系统打印采用 SDK 24 的 print(jobName, adapter, attributes, context) 重载，声明为 Promise&lt;PrintTask&gt;，监听 succeed、fail、cancel、block，完成、停止等待或 120 秒超时均解绑。停止等待不能撤回已传给系统的任务。[蓝牙 SPP](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/js-apis-bluetooth-socket/) 使用 API 18 的 sppWriteAsync。只发净化后的小票，写完须再次确认出纸。切店、超时或取消不得自动重打或记次。
- **隐私和成本。** 仅 INTERNET、PRINT、ACCESS_BIOMETRIC、ACCESS_BLUETOOTH。无设备硬件标识、定位、跟踪、全盘文件、麦克风或静默呼叫。禁 Web 调试和外网。批次、串码、组拆、积分储值、AI、云盒、标签、微信小程序等仅有样本依据的内容单列差异。建议同一真机从安装开始做 50 次冷启动，其他交互各跑 20 次。冷启至登录 P95 ≤ 3 秒，包体 ≤ 10 MiB，500 行编辑输入响应 P95 ≤ 150 ms，取得条码至唯一行显示 P95 ≤ 800 ms（网络往返 ≤ 100 ms），大表导出进程增量 ≤ 120 MiB。超限先记录耗时和内存，定位后才局部迁移。这些是拟定门槛，不能当成测量值。
