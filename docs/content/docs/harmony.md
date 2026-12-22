---
title: "鸿蒙客户端开发手册"
description: "从 ERP 2 主线生成随包页面，在测试机 2 构建、联调与检查 HarmonyOS 应用。"
weight: 37
type: docs
---

[方案与取舍](/decisions/harmony/)　[功能与岗位对照](/decisions/harmony-matrix/)　[专项验收](/verify/harmony/)　[评审与处置](/decisions/harmony-review/)

## 目录和运行方式

同一份 ERP 2 Web 源码为浏览器和鸿蒙提供表单、报表与金额展示。页面随 HAP 分发。应用只连接构建时选定的 ERP 服务，不接受网址参数、扫码跳转或服务器下发的脚本。业务库、库存、往来与资金规则继续由服务端控制。

| 目录，均相对 `apps/harmony` | 谁来处理 |
|---|---|
| `AppScope`、`entry/src/main/module.json5` | 包标识、图标、能力入口、支持设备、四项系统权限和后台扩展 |
| `entry/src/main/ets/entryability`、`pages` | 初始化 ArkWeb、单容器、原生底栏、系统返回、恢复和待办任务 |
| `entry/src/main/ets/core` | 协议校验、会话、RCP、地址与版本门禁、票据栅格 |
| `entry/src/main/ets/device` | 凭证、登录保留、加密草稿、选图、导入导出、打印、系统通知 |
| `web` | 内存路由、设备按钮和状态、桥客户端、请求、窄屏样式及页面差异补丁 |
| `tools`、`tests` | 构建、声明核对、隔离环境、契约和界面测试、取证脚本 |

## 在测试机 2 联调

鸿蒙开发默认使用**服务器 2（测试机 2）**。Windows 负责构建和运行手机模拟器，WSL 负责隔离服务。复测已安装的验收包可直接按下表启动。修改源码后请按下一节重新构建，重新记录包体和安装回执。

| 位置 | 2026 年 12 月 21 日核对的环境 |
|---|---|
| Windows | DevEco Studio 6.1.1.460、HarmonyOS SDK 6.1.1.125、Hvigor 6.24.7、hdc 3.2.0d |
| 手机模拟器 | HarmonyOS 6.1.1（API 24），x86_64。最低支持版本 API 18 仍需单独验证 |
| WSL | Ubuntu 24.04、FastAPI、Docker 中的一次性 PostgreSQL 18 数据库 |

在测试机 2 的 WSL 仓库根目录运行 `bash apps/harmony/tools/check-wsl.sh`，可核对工具链、服务依赖和选中的模拟器。此命令不安装或启动应用。

### 启动合并前的验收包

下表是并入主线以前的归档包，只能配它们自己的服务，不能连现在的服务端。

确认测试机 2 的 WSL、Docker 和指定模拟器已运行。**在已配置连接的 Mac 上**进入私有归档 `outputs/鸿蒙客户端-20261221/`，按测试范围选择一行，先检查再启动。两版只用演示账号和合成数据，各自连接独立服务。

| 版本和包名 | 应用回环端口 | 只检查 | 启动联调 |
|---|---|---|---|
| 主版 43，`com.erp2.harmony.lab` | `18082` | `./启动测试机2.command --check` | `./启动测试机2.command` |
| 扩展版 exp11，`com.erp2.harmony.integration.lab`，含零售、积分、套餐和发票 | `18084` | `./扩展联调/启动扩展联调.command --check` | `./扩展联调/启动扩展联调.command` |

1. 检查安装时间、安装回执、HAP 和服务脚本摘要。若不匹配，先核对安装批次与归档版本。不要跳过检查或改连其他服务。
2. 保存当前草稿再启动。脚本会重启所选应用，启动临时服务并建立 hdc 反向转发。保持终端打开。确认 `GET /api/open` 返回 HTTP 200、响应头 `X-ERP-Fixture` 为 `harmony-disposable`、响应中的 `harmony` 为 `1`，且模拟器显示对应应用的空白登录表单。
3. 完成后在启动终端按 `Ctrl+C`。确认本次临时数据库容器已销毁、WSL 已释放对应端口、Windows 同一回环端口不可达、该条 hdc 转发已移除。应用和已导出的文件仍保留。若回收中断，只排查本次会话的进程、容器和转发。

## 生成页面和构建

在仓库根执行 `make app-setup` 安装项目依赖。用 Node.js 24 执行 `cd apps/harmony` 和 `node tools/prepare.mjs lab`。脚本复制 `apps/web/src` 到 `.stage/src`，仅在副本应用 `web/pages.patch`，从路由清单生成工作簿参数表，并从锁定依赖生成许可证页。TypeScript 无输出检查、浏览器专用调用检查和 Vite 打包成功后，写入 `entry/src/main/resources/rawfile`、`core/Target.ets` 与 `pages/Startup.ets`。不要手改生成物。网页改过以后补丁套不上时，在仓库根运行 `bash apps/harmony/tools/repatch.sh`：以补丁上次更新时的网页为起点做三方合并，合得上就直接写回补丁，两边改了同一处的会列出文件，改好再加 `--continue` 运行一次。

在 DevEco Studio 打开 `apps/harmony`。也可用 Windows 构建脚本 `tools\windows-build.cmd debug`。使用 [HarmonyOS 命令行工具](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/ide-hmos-command-line-building-app/)与 DevEco 自带 JBR、ohpm、Hvigor。最低 5.1.0（API 18），目标 6.1.1（API 24）。[分层图标](https://developer.huawei.com/consumer/cn/doc/harmonyOS-guides/layered-image/)使用项目现有标志和独立背景。

| 模式 | 原生网络与隔离 | 验证 |
|---|---|---|
| lab | 固定 `com.erp2.harmony.integration.lab` 和 `http://127.0.0.1:18084`。仅用于隔离的合成数据 | 运行 `tools/run-lab-wsl.sh --start`。脚本检查 Windows 与 WSL 两侧的一次性服务标记，仅对指定本地模拟器建立反向转发 |
| release | 以 `ERP_HARMONY_BUNDLE` 和 `ERP_HARMONY_ORIGIN` 指定非测试包名、固定 HTTPS 源。地址不带路径 | 重新运行 `node tools/prepare.mjs release` 与 `tools\windows-build.cmd release`。核对实际企业域名、Bundle ID、签名配置、升级通道和最低服务端版本 |

发行使用正式包名和地址，默认拒绝示例域名与 `.verify` 等标记。用于复核工具链的两个命令可同时追加 `--compile-only`，只允许固定示例配置。演练包运行时拒绝示例地址和包名，在发送请求前提示未配置服务。正式 HAP 再由 `tests/inspect_hap.py --mode release --ship` 调用 [华为签名校验工具](https://developer.huawei.com/consumer/cn/doc/app/agc-help-cert-faq-0000002329508280/) 的 `verify-app`，临时提取证书链与 profile。再按 DevEco SDK 6.1.1 的 `hap-sign-tool.jar -h` 运行 `verify-profile -inFile grant.p7b -outFile verified.json`。要求两条命令成功，`verifiedPassed` 为真、`content.type` 为 `release`，且 `content.bundle-info.bundle-name` 等于 HAP 内的包名。签名文件只记录摘要，临时副本随检查清理。发版仍须核对 AGC 中的应用、发行证书和升级覆盖。

在开发环境先使用隔离服务的更高编号迁移和演示种子。已有企业如需上线，按[部署手册](/docs/pigsty/)管理备份和迁移。本次服务端新增平台迁移 `0002_devices.sql` 和 `0003_reminder.sql`。不修改业务库账务表或运行账号权限。服务端如未声明支持鸿蒙，应用在提交密码之前拒绝继续。首次安装、升级与回滚要验证[签名和证书](https://developer.huawei.com/consumer/cn/doc/app/agc-help-debug-overview-0000001955332054/)。无签名 HAP 只用于离线检查和支持该方式的模拟器。

## 容器与桥

[华为的启动优化指引](https://developer.huawei.com/consumer/cn/doc/doccenter-app-quality/bpta-web-develop-optimization/)允许在窗口创建时提前初始化引擎。这里用 `initializeWebEngine`（API 9），再创建一个 [同步渲染 Web](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/arkts-basic-components-web-e/)（API 12）。切换到不同路径时归顶，同页筛选保留滚动位置。标题、筛选和动作仍置于原页面，便于保留选择单据类型等组合控件。切换标签不重建 Web。窄屏用原生底栏，打开对话框时收起。平板沿用宽屏侧栏。返回顺序为弹窗、输入焦点、菜单、未保存提示及路由历史，底页交给系统。

- [JSBridge 对象及权限](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/arkts-basic-components-web-i/)的 `javaScriptProxy` 从 API 8 提供，`permission` 从 API 12 提供。仅暴露 `ErpHost.deliver`。允许 `resource://rawfile/index.html`，权限路径为 `/index.html`。[官方说明](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/web-in-page-app-function-invoking/)中的路径匹配还需配合主文档完整地址和资源清单。导航拦截从 API 12 使用。关闭文件访问、DOM 存储、弹窗、调试、外部网络和子框架。
- 发送帧按版本、会话代次、单调递增的请求号、分片序号和结束标记检查。页面每段最多 48 Ki 个 UTF-16 码元，不拆代理对。原生回传每段最多 48 KiB 字节，固定回调仅插入受限数字、布尔值和 Base64 数据。10 秒清理未收完的分片。桥有 32 项并发上限，会话最多 24 个并行读，仅允许一个写入或身份切换。
- [RCP](https://developer.huawei.com/consumer/en/doc/harmonyos-references/remote-communication-rcp/)会话自 API 11，目的回调和无进展超时自 API 12。禁重定向。普通请求连接、无进展、总传输超时分别为 6、12、25 秒，文件为 6、60、90 秒。普通 JSON 请求限 2 MiB，响应限 8 MiB。商品图由 [WebResourceResponse](https://developer.huawei.com/consumer/en/doc/harmonyos-references/arkts-basic-components-web-webresourceresponse/)（API 9）异步回填，校验当前代次、资源编号、媒体类型与大小，禁缓存。
- 只有网络失败或 503 下的 GET 和有幂等键保障的新建货单、资金单，才由页面最多补发两次。桥接失败、编辑、审核、核销、导入、打印记次不自动重放。出现待核对提示时，先查原单、库存流水或资金流水。没有离线过账队列。

### 测试机 2 的首屏复查

模拟器上曾出现控件树存在而登录画面发黑的情况。实验包首次无会话进入登录页时暂时禁用空表单，用本应用的 [getLastWindow](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/arkts-apis-window-f/) 和 [Window.snapshot](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/arkts-apis-window-window/)（API 9）检查未输入状态的画面。通过 [PixelMap](https://developer.huawei.com/consumer/en/doc/harmonyos-references/arkts-apis-image-pixelmap/) 读取六个背景点后立即释放，不写文件、不发送像素。登录控件仍不可用时，首次采样若六点全黑，再等 450 ms 对同一页面复查。仍然全黑，就在无身份、无用户输入的前提下自动重启进程一次，不在原进程里重建网页，[试过没有用](#启动黑屏查到哪一步)。只有测试包这样做。新进程从启动参数识别本次恢复，若仍失败则停在原生恢复页。release 准备脚本生成空诊断实现，验包排除实验标记。两种构建的原生恢复页均可由用户选择重新加载或重启应用。按 [ApplicationContext.restartApp](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-inner-application-applicationcontext/)（API 12）的限制，在前台主线程关闭旧桥和会话后只重启本包 EntryAbility，不依赖 onDestroy 回调，也不转发外部传入的参数。三秒内再次调用可能被系统拒绝，失败时保留恢复页。外部自动化另用 [uitest](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/uitest-guidelines/) 复查登录按钮颜色与黑色区域。出现单据或登录画面发黑时参见华为[Web 白屏排查](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/web-white-screen/)。同时核对资源加载、Web 控件树、像素、渲染进程状态和内存压力日志。遇到空白页停止操作，不能凭坐标提交单据。退出重进后先核对服务端处理结果。详见[调试包的异常记录](/verify/harmony/)。

性能采样使用 [HiDumper](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/hidumper/) 的主进程 PSS，可另采 ArkWeb 渲染进程并分开记录。

## 登录、企业和本地数据

`GET /api/open` 要求 `harmony=1`。账号级请求、企业头、最低版本与拒绝码见[客户端契约](/api/client/)。主令牌由原生保存，不回传脚本。每次重建身份使旧回调失效、清空查询和内存路由。前台恢复核对 `/me`。角色、权限、本人、成本或仓库范围变化时重取页面。受阻账号仍可切换企业与退出。

| 用途 | 保存和失效 |
|---|---|
| 保持登录 | 默认关闭。需用户同意、已设锁屏密码且设备已解锁。主凭据单独写 [ASSET](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/asset-js-add/)（API 11）。只有与同一安装中的有效标记相符才能恢复，最长七天。换店、加入、退出、改密或身份失效清理 |
| 快捷登录 | 不保存明文密码。启用时先用临时别名验证，成功再替换。按 [ASSET 认证查询](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/asset-js-query-auth/)使用 preQuery、挑战、令牌和 postQuery。[用户认证](https://developer.huawei.com/consumer/en/doc/harmonyos-references/js-apis-useriam-userauth/)采用 API 10 的系统认证实例和 SUCCESS 枚举。取消可改用口令。退出和关闭快捷登录为独立动作，共用设备应先关闭 |
| 本机新单 | [加密 RDB](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/data-persistence-by-rdb-store/)（API 9）按服务源、账号、企业、权限范围及单据类型隔离。新开且已有行的单据在编辑停顿 300 毫秒或页面隐藏时更新恢复副本。七天后不再读取，重新打开库时清理。恢复仍需本人登录和仓库校验。服务器草稿另行保存 |
| 收银偏好 | 本机加密 RDB 按服务源、账号、企业分开，首次读取时只迁移同一账号企业最新的旧记录。权限或账套变化不抹掉偏好，重读时核对可用账户。退出后仍保留，可在收银本机偏好中恢复默认并保存。挂单随登录结束清空 |
| 后台提醒 | 独立只读授权，ASSET 设为设备首次解锁后可读。工作任务不能取主令牌。关闭、退出及切店停止任务和通知。离线退出保留自撤销句柄，下次登录先撤回。通知只提示有新增待办 |

登录表单保留用户名和密码语义，便于[系统密码保险箱](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-guides/arkweb-access-password-safe/)识别。包内资源页的自动保存及跨设备填充尚未确认，不依赖该能力恢复登录。

鸿蒙使用 `ERP_MIN_HARMONY_VERSION` 单独控制 HAP 最低版本，留空仅关闭下限。版本为 1–4 个点分数字段，每段 1–8 位，缺位按零补齐。客户端缺头、格式不符或过旧返回 426，服务端下限格式错误返回 503 和 `version_config`。注销和撤销待办不受此限制，原端沿用 `ERP_MIN_APP_VERSION`。

收到 426 时保留一个清理入口。冷启动尚未进入企业时，只允许用本机已有的登录凭据退出，不开放业务路由。退出先使旧页面和在途文件选择失效，再清除 ASSET 会话及 RDB 保持标志，等待当前身份的草稿清理。冷启只有凭据和未过期同意标记同时匹配，才能按同一服务、账号和企业清理不同权限快照的单据草稿。不会跨企业清空，不删除纸型。本机清理失败会提示核对，仍可重试。`POST /logout` 与清理并行，单独最多等两秒，不重发。待办授权撤销另行等待，离线时提示剩余步骤。本地退出不保证远端已注销。系统已完成出纸而记次返回跨企业冲突时，保留冲突原因，清空旧身份，重新登录核对，避免重复打印。通知任务遇拒绝或升级时停调度并尝试撤回只读授权。

### 移动开单和查看

商品行按需展开折扣与行备注，价格和折扣复用原开单权限。明细毛利、列表成本列与汇总受原角色和成本可见性限制。窄屏支持卡片与可横向滚动的表格。底栏“商品”读取与“更多”相同的导航结果。ERP 2 登录成员可读商品，修改依赖 `product.edit`，当前服务没有独立的商品浏览权限。

## 设备与权限

仅声明 `INTERNET`、`PRINT`、`ACCESS_BIOMETRIC` 和 `ACCESS_BLUETOOTH`。蓝牙在选择小票通道时才申请。系统通知另行征得用户同意。设备能力、操作系统授权、企业权限需同时满足。

| 用户动作 | 华为能力与边界 |
|---|---|
| 扫码 | [Scan Kit 默认扫码](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/scan-scanbarcode/) API 11，支持相册。只读作商品或单位条码，拒绝控制字符，歧义时手选。相机不可用时可手输或用键盘型扫码枪 |
| 上传图片 | [PhotoViewPicker](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/select-user-file/) API 10 或 [CameraPicker](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-camerapicker/) API 11。识别 [EXIF 方向](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/arkts-apis-image-e/)，最长边 900 像素，重编码 JPEG，用 packToData（API 13）限 2 MiB |
| 文件与拨号 | [DocumentViewPicker](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-file-picker/) 的 Context 构造自 API 12，按所选 URI 用 [File I/O](https://developer.huawei.com/consumer/en/doc/harmonyos-references/js-apis-file-fs/) 分段读写。导入 XLSX 至多 8 MiB、5,000 行，导出至多 24 MiB。保存中断须核对目标文件。拨号仅调用 [makeCall](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-call/) 的 Context 重载（API 12） |
| 系统打印 | [Web 打印适配器](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/web-print/)和 [print 的四参重载](https://developer.huawei.com/consumer/en/doc/harmonyos-references/js-apis-print/)自 API 11，监听完成、取消、失败和阻塞。仅完成后单发计次。预览、取消、超时和停止等待不记。对账单不计单据次数 |
| 蓝牙小票 | [已配对设备](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-bluetooth-connection/) API 10，设备名称新重载 API 16。[离屏画布](https://developer.huawei.com/consumer/en/doc/harmonyos-references/ts-offscreencanvasrenderingcontext2d/) API 12 的像素单位转 384 或 576 点宽的黑白条带。[SPP](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/js-apis-bluetooth-socket/) 异步写入 API 18。连接限 15 秒，写入限 60 秒，含用户确认的等待总计限 120 秒。停止等待关闭连接，已交给设备的数据可能继续出纸。只打印预览可见文字，必须由店员确认完整出纸才记次。不主动扫描周边或自动配对 |
| 待办 | [WorkScheduler](https://developer.huawei.com/consumer/en/doc/harmonyos-references/js-apis-resourceschedule-workscheduler)（API 9）申请有网、持久化的 30 分钟周期任务。[实际频率受系统活跃分组限制](https://developer.huawei.com/consumer/cn/doc/harmonyOS-guides/work-scheduler/)，活跃组最小间隔 2 小时，经常使用组 4 小时，常用组 24 小时，极少使用组 48 小时，受限和从未使用组不执行。系统也可能因资源限制推迟调度，不能承诺半小时送达。实时核对使用首页待办。使用[通知授权](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/push-send-alert/)的 Context 重载（API 10）及 [WantAgent](https://developer.huawei.com/consumer/en/doc/harmonyos-references/js-apis-inner-wantagent-wantagentinfo) 的 actionType、actionFlags 和[服务提醒槽](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/notification-slot/)（API 11），点击只打开 ERP 2 |

## 源码在哪条线

鸿蒙工程已经并入主线，和网页、安卓、iOS、服务端同一个提交构建，不再另外生成副本。以前的主版（`com.erp2.harmony.lab`，18082）和扩展版（exp11、exp12）只作为归档包保留。现在的联调包用 `com.erp2.harmony.integration.lab` 和 18084。

- 页面以 `apps/web/src` 为准。`web/pages.patch` 只改鸿蒙必须不同的地方，`web/` 里同名文件替换网页自带的设备接口。网页改动后补丁套不上时，构建会直接失败，用 `tools/repatch.sh` 更新。
- 拨号、打开网址、本机记一笔这三件和系统有关的事在 `web/outside.tsx`，和网页的同名文件对应。用到它们的页面（客服、协议、公告）不用写进补丁。
- `core/Routes.ets` 要与 `docs/static/openapi/app.json` 逐项一致。页面用不到的标为 `internal`，桥会拒绝。
- 账套编号由原生层带上。换账套以后旧页面的请求会被拒绝，页面重建，登录保留。
- 运营后台单独部署，鸿蒙包不带厂商接口。

与电脑网页相比，鸿蒙没有这些：

- 首页布局自定义、标签版式设计、页面内视频和外部网页文章、直连蓝牙标签机、打印内容转图片分享。
- 三等分 241×93 和 190×130 两种针打纸。原生打印只认 A4、三联单和两种小票。
- 导出全部数据。那是一个很大的压缩包，原生保存只收 24 MiB 以内的 Excel，页面提示到电脑上导出。
- 直接打开外部网页。桥不传网址，协议和使用帮助点开后只显示地址，由用户自己到浏览器打开。

登录前可以读软件名称、客服、公告和协议网址，请求不带登录凭证。外壳把网页、跳转和残缺的答复都报成 502，登录前遇到就提示检查网络，不发登录请求。勾选过的协议、关掉的公告只在 App 打开期间记住。打印默认值只在本次登录内记住，所以收银自动出小票要先给销售单选好云打印盒子，重新登录后再选一次。蓝牙小票要店员确认出纸，不能自动打。

收银偏好经原生加密存储，等待保存成功后才更新界面缓存。偏好归属仅按服务源、账号和企业确定。账号、角色、权限、仓库或企业版本变化仍会隔离页面，旧请求不能把迟到的结果带进新会话。员工从不能收银变成允许收银时，等待当前偏好读取完成再挂载工作区。挂单只在当前登录会话内保留，离开收银页再回来可取单，切换身份或结束进程后清空。需要长期留存的业务数据按相应单据流程保存。结算结果未知时提示核账，人工确认重提沿用原请求键，不能自动重复收款。

表格导入由系统选择器返回文件，限制 8 MiB，按 256 KiB 上限循环读取，检查实际读取长度，取消、短读或退出后停止。服务端继续校验格式和业务规则。导出按声明的查询字段请求，核对 MIME 和工作簿签名后再用系统保存框写入。文件请求先去掉查询串再选择超时配置，保留实际请求的白名单筛选项。收包时从 RCP 回调复制到 256 KiB 块，最多累计 24 MiB。按实际字节处理跨包文件头和短写。仅失败且不超过 8 MiB 的 JSON 才整段解码。写入没有进展、保存中切店，或写入和同步出错时，不提示成功。文件可能不完整，应核对后再处理。已选图片或文件在本地读取失败返回 422，主动取消为 499。详见[扩展版验证](/verify/harmony/#扩展联调版)。

## 复验

### 2026 年 12 月 22 日跟上运营后台合并后的页面

`pages.patch` 按合并后的网页重新生成，原生层改了 `Session.ets`、`Journal.ets`、`Routes.ets` 三个文件。联调包在测试机 2 编译成功，未签名，只有 `Journal.ets` 那 2 条已知提醒。

- **浏览器回放**　整套页面全部通过，和同一份源码的网页对照 103 个视图一致。岗位权限、并发和结果未知后的对账各 8 组通过，服务端接口联调 26 组通过。新增两段场景：登录前看客服、公告和协议，勾选同意以后两种登录方式才能用；收银自动出小票，一笔只发一次，失败不影响结账。
- **设备验收**　在单独的 API 24 手机模拟器上，同一个包跑完菜单、岗位、交易、收银和退货、企业切换、恢复、长单、收银偏好和登录前流程，138 个画面和各步账目都通过。50 次冷启动都看得到登录页，可操作时间中位 1.6 秒，最慢 1.9 秒。
- **假答复**　服务端口只回网页、跳转或残缺内容时，点登录只提示连不上，没有把手机号发出去。
- **黑屏**　验收和专门复现时共有 5 次启动后看不到登录页，重启应用后恢复，见[启动黑屏查到哪一步](#启动黑屏查到哪一步)。
- **同一天的后续包**　改了黑屏恢复、日期框和重码扫码以后重新编译，从头再验一遍：九组操作的 138 个画面和各步账目都通过，50 次冷启动都看得到登录页。各组之间的启动里有一次黑屏，自动重启后还是黑，再打开正常。可操作时间中位 1.9 秒，最慢 2.1 秒；同一时段换回前一个包测是 1.9 到 2.0 秒，不是改动拖慢的。

### 启动黑屏查到哪一步

从 12 月 21 日起，模拟器上偶尔会在启动后整个网页区域全黑。12 月 22 日专门查了两轮。结论：黑屏出在网页引擎下面，模拟器的图形层里，应用改不了，只能换一个进程。具体是哪一处代码还不知道，真机上有没有也还没测。

- **什么时候出现**　都是用了一两分钟、强制关掉、再打开的时候。第一轮约 36 次里 5 次，第二轮 97 次里 13 次。关掉后马上打开会黑，等 8 秒再打开也会黑。连着做的 150 次冷启动里一次也没有。
- **什么样**　状态栏和鸿蒙自己的控件都正常，只有网页区域全黑。页面脚本、图片加载和原生接口照常工作，引擎照样报告“首屏已画出”。
- **日志看不出来**　黑屏和正常的进程，图形和网页日志没有稳定的差别，正式包没法靠日志或引擎的回调发现黑屏。
- **和着色器缓存无关**　曾以为是缓存坏了。实际上，从缓存读和重新编译的启动都出现过黑屏，故意写坏缓存，页面照样正常。
- **怎么恢复**　在黑了的进程里试过等待、重画、改尺寸、隐藏再显示、切换全屏、换渲染方式、重建网页，都没有用。重启应用试了 9 次，8 次都好；剩下一次新进程也是黑的，约 10 秒后再打开就正常。12 月 21 日还有过一次[反复重启两分多钟才好](/docs/log/#鸿蒙并入主线)。

联调包据此改成确认全黑就直接重启应用，不再先重建网页，做法见[首屏复查](#测试机-2-的首屏复查)。改完又测 48 次，黑了 2 次，都自动恢复到登录页，前后约 2 秒。自动重启只做一次，重启后还黑就停在原生恢复页，由人点“重新启动应用”；上面那 9 次里没好的一次就是这样，出现在最终包的整套验收里。

正式包没有加这层保护：要发现黑屏只能读屏幕像素，而真机上还没有见过黑屏。遇到时关掉重开。

**放行前**　在签名真机上测两种启动，各 50 次：连续冷启动；登录后用一两分钟、强制关掉、再打开。在模拟器上，只测前一种一次也没碰到。真机上只要出现一次，就要给正式包也加上恢复办法。

### 2026 年 12 月 22 日合并后的编译和回放

合入主线后的联调包在测试机 2 编译成功，未签名。浏览器回放全部通过，和同一提交的网页对照 103 个视图一致。在单独的 API 24 手机模拟器上从头跑完整套设备验收，122 个画面和各步账目都通过，50 次冷启动都看得到登录页。此前两次完整验收因网页区域黑屏中断，原因没有查明，放行前必须在签名真机上测连续启动。500 行订单从点修改到读出合计用了 34 秒，其中 18 次是系统没读全控件，不能当作页面打开速度。过程见[开发记录](/docs/log/#鸿蒙并入主线)。

### 2026 年 12 月 21 日联调记录

主版和扩展版均在测试机 2 完成调试包构建、模拟器启动、登录页检查和临时环境回收。主版基于 `497e011` 和移动端 `5278e39`，覆盖 23 个路由模板、81 个接口，服务端回归通过 106 项。扩展版基于四端快照 `54bb35a`，覆盖 34 个路由模板、152 个接口，服务端回归通过 308 项。两组数据对应不同快照。接口调用方式、模拟器黑屏和长单回执中断的复验过程见[专项验收](/verify/harmony/)。

私有归档中的 `environment/server2.txt` 记录工具版本，`tests/launcher43.txt` 和 `扩展联调/tests/launcher11.txt` 分别记录两版启动与回收。发行构建仅完成编译演练。正式包名、HTTPS 服务和签名仍需验证，API 18 与 API 24 的手机、平板还需逐机核对生物识别、相机、蓝牙打印和跨夜通知等项目。

### 真机验收和声明核对

私有验收归档内的 `开始验收.html` 可离线查阅五篇 OINK 正文、两份图册和真机验收单。单个机型的 29 项检查初始均为未测。填写后导出到归档以外的工作目录，读入同版 JSON 可继续记录。设备结论由验收人签核。HTML 文件不主动联网、不会自动保存。华为官方资料和站内其他页面分别需要联网或启动本机 OINK。图册、工作簿和验收记录不提交到公开站点。

`apps/harmony/README.md` 提供命令和输出位置。`tools/sdk-check.py` 负责构建时的 60 个声明。`tools/sdk-usage.py` 包含这 60 个声明，并按类、接口名和参数区分其余 120 个重载、回调、枚举或属性，结果见[声明核对表](/harmony/sdk.csv)。起始版本取华为 SDK 的 `@since`，同时排查废弃声明。表中的行号和文件摘要用于匹配 SDK 6.1.1.125。该表是选定接口的复查记录，完整类型检查使用 Hvigor，设备行为按[专项验收](/verify/harmony/)处理。
