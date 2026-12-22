### 总判定：REVISE（须补齐 2 项服务端/契约阻塞后再进入编码）

相比首轮，冻结契约与已落地服务端增量（`auth.py`、`main.py`）已实质解决首轮 4 项核心阻塞：校正 SDK 24 `print(..., context): Promise<PrintTask>` 并补齐 API 18 `sppWriteAsync` 与出纸确认；锁定内存路由、`QueryClient` 清空与代次重挂载、单层有限重试、无 Cookie 路径、`426` 版本门禁、最小权限、样本排除表及性能门槛，且未破坏 Web 与现有后端路径。

但静态推演已落地的 `auth.py`、`Routes.ets`、`module.json5` 与冻结契约，仍存在 **2 项本轮阻塞、2 项局部缺口、1 组需真机验证项**；前两项涉及已冻结的服务端/桥接契约，须在编码前闭环。

---

### 一、本轮阻塞（须修订契约与服务端增量）

#### 1. [阻塞｜会话隔离/凭据吊销] 内存 Bearer 丢失重登后，旧会话待办凭据 `S1.reminder` 在服务端无法按契约失效
- **依据**：`harmony.md` 冻结“主 Bearer 只留内存”“待办凭据单独存 ASSET，退出、改密、停用提醒、加入、换店和到期后失效”；`auth.py` 中 `login()`、`login_device()` 均新建 `session` 行且仅删已过期行，`set_reminders()`、`logout()`、`choose()`、`join()` 均仅按当前 `WHERE token = $1` 更新/删除当前会话。
- **静态复现**：(1) 登录建会话 `S1`，进企业 A，调用 `POST /reminders` 置 `S1.reminder = H(R1)`，本机 ASSET 存 `R1`；(2) App 被系统回收或划掉，内存中的 `S1` Bearer 丢失，服务端 `S1` 仍在 `SESSION_DAYS` 内有效；(3) 重开 App 经密码或快捷登录新建会话 `S2`；(4) 用户换店（`/choose`）、加店（`/join`）、关闭提醒（`/reminders {enabled:false}`）或退出（`/logout`），乃至共用设备切换他人账号。因服务端全按 `S2` 匹配且无独立吊销接口，**`S1.reminder` 在服务端持续有效**；若客户端未在重启/切账号时撤销并清本地 `R1`，后台还会继续拉取旧企业 A/上一账号待办。
- **最小修复**：(1) 服务端新增 `DELETE /api/reminders`（允许凭 `Authorization: Reminder <R1>` 仅执行 `UPDATE session SET reminder = NULL WHERE reminder = $1`，并在 `main.py` 对该路径豁免 `426`），或在 `POST /reminders` 支持传入旧 `R1` 按摘要清除；(2) 契约锁定客户端在退出、换店、加店、关提醒及重登/换账号时先凭本地 `R1` 调服务端吊销，再删 ASSET、清计数并 `stopWork`（同账号同店仍开启时再对新会话重签 `R2`）。
- **可验证断言**：自动化测试模拟建 `S1` 开提醒→丢弃 `S1` 令牌→建 `S2` 后执行关闭提醒/换店/退出/换号，旧 `R1` 再访 `GET /api/home/reminders` 必返回 `401`。

#### 2. [阻塞｜租户隔离/契约边界] `X-ERP-Company` 作用域与认证/打印通道未在 `auth.py` 与 `Routes.ets` 闭环
- **依据**：`auth.py` 的 `current()` 对所有 `Depends(current)` 接口无差别比对 `x-erp-company`，而 `me()` 在账号受阻（402/403）时返回 `company: None`（库内 `session.company` 仍为原 ID），且 `route()` 对 `x-erp-platform == "harmony"` 未强制要求 `x-erp-company`；`Routes.ets` 将 `POST /login`、`POST /signup`（`open_session()` 对 `x-erp-app: 1` 在 JSON 返回明文 `token`）、账号/厂商路由（`/me`、`/choose`、`/join`、`/logout`、`/password`、`/vendor/*`）、`POST /docs/{ref}/act` 与企业业务接口混标为 `api|`。
- **静态复现**：(1) **受阻/漂移 409 死锁**：企业 12 到期后 `GET /me` 回 `company: null, blocked`，若客户端据此附带 `X-ERP-Company: 0`（或跨店漂移后带旧 ID）请求 `/choose`、`/join`、`/logout`、`/me`、`/password`、`/vendor/*`，`current()` 返回 `409 scope`，卡死受阻换店、退出与厂商入口；(2) **业务接口漏带放行**：`harmony` 业务/文件接口若漏带 `X-ERP-Company`，`route()` 静默跳过校验；(3) **凭据与计次越界**：若 `api` 桥未分流，`/login`、`/signup` 明文 `token` 可能回流 Web，或未校验 `/open` 的 `harmony=1` 即发密码；Web 也可经 `POST /docs/{ref}/act` 直接发 `{do: "printed"}` 绕过原生打印门禁。
- **最小修复**：(1) `Routes.ets` 显式拆分路由类别/作用域：`public`（`/open`）、`auth`（`/login`、`/signup`、`/choose`、`/join`、`/logout`，原生串行接管并剥离 `token`、前置 `harmony=1` 校验）、`account`（`/me`、`/password`、`/vendor/*`、`/devices*`，**禁止**附带 `X-ERP-Company`）、`company`（全部业务 `api`/`save`/`import`/`photo`/`image` 及提醒接口，**必须**附带 `X-ERP-Company`）；(2) `auth.py:route()` 在 `x-erp-platform == "harmony"` 时强制要求 `x-erp-company` 存在（不影响 Web 与他端）；(3) 原生 `api` 桥拦截并拒绝 `POST /docs/{ref}/act` 中的 `do === "printed"`。
- **可验证断言**：受阻账号带空企业态可完成 `/me`、`/choose`、`/logout`、`/vendor/*`；`harmony` 业务/文件请求缺 `X-ERP-Company` 返回 `409 scope`；Web 侧抓包/桥日志不含 `token` 且直接发 `printed` 被拒。

---

### 二、局部问题（编码前同步修正）

#### 3. [局部｜华为官方 API/清单] `module.json5` 缺 `WorkSchedulerExtensionAbility` 声明，后台 ASSET 访问级别与异常退避未写明
- **依据**：`module.json5` 仅含 `abilities: [EntryAbility]`，无 `extensionAbilities`；`harmony.md` 依赖 `WorkScheduler` 后台读 ASSET 调 `/home/reminders`。按华为 Stage 模型规范，延迟任务必须声明 `"type": "workScheduler"` 的 `extensionAbilities`。
- **最小修复**：在 `module.json5` 增补 `workScheduler` 类型 `extensionAbilities`；契约明确设备钥匙用 ASSET `AUTH_TYPE: ANY`，待办凭据用 `AUTH_TYPE: NONE` + `ACCESSIBILITY: DEVICE_FIRST_UNLOCKED`（避免锁屏后台读取失败），且后台遇 `401/409/402/403/426` 即 `stopWork` 并清理本地凭据与计数。
- **可验证断言**：构建清单校验含 `workScheduler` 扩展且仍仅声明 4 项最小权限；后台模拟 `401/409/426` 后任务注销、本地待办凭据归零。

#### 4. [局部｜文档与运行边界] 请求头清单同步与打印/IO 细节补全
- **依据**：`harmony.md` 正文第 3 条漏列 `X-ERP-Platform` 与 `X-ERP-Company`（与文末冻结契约不一致）；`PrintTask` 仅列 `succeed`/`fail`/`cancel`，未列 `block`（缺纸/离线）与注销监听。
- **最小修复**：统一正文必发请求头；`PrintTask` 增补 `block` 提示与结束/超时/切店 `off()` 清理；`WebResourceResponse` 商品图走 `setResponseIsReady(false)` 异步回填，大表导出原生流式写文件句柄以守住 `≤ 120 MiB` 内存门槛。
- **可验证断言**：切店/超时后不再触发旧 `PrintTask` 回调；商品图不阻塞 ArkWeb IO 线程。

---

### 三、需真机验证项（后续设备与验收节点落实，不阻塞本轮）

在测试机 2（API 24）及目标 58/80mm 蓝牙小票机实测并留存证据：(1) `print(jobName, adapter, attributes, context)` 返回 `PrintTask` 的 `succeed`/`cancel`/`fail`/`block` 精确触发时机；(2) `resource://rawfile/index.html` 下经典脚本、CSP `img-src` 与 `WebResourceResponse` 异步图片加载及切店清缓存；(3) `sppWriteAsync` 蓝牙分包写入、断连与人工确认出纸；(4) `WorkSchedulerExtensionAbility` 锁屏拉起读 ASSET 与通知权限拒绝降级；(5) 20 次同机性能基线（冷启 P95 ≤ 3s、HAP ≤ 10 MiB、500 行输入 P95 ≤ 150ms、扫码到行 P95 ≤ 800ms、导出内存增量 ≤ 120 MiB）。

**结论**：补齐上述 **2 项阻塞**（`auth.py` 待办凭据跨重启吊销 + `harmony` 业务接口必带企业头，`Routes.ets` 作用域/认证分流与 `printed` 禁直调）及 `module.json5` 扩展声明后，即可进入编码阶段。
