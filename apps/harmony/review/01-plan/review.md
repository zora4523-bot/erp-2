### 总判定：REVISE（暂不可进入编码）

选型方向（单 ArkWeb 复用 React + ArkUI 外壳/设备能力）可避免重写 11 类单据、11 类资金动作、7 岗位 21 权限与高精度算账逻辑，跨端成本最优。但静态对照封闭材料中的前后端代码与华为官方 API，存在 **4 项本轮阻塞、1 项局部缺口、1 项需真机量化项**，须先修订架构并锁定契约后方可编码。

---

### 一、本轮阻塞（须修订方案后方可进入编码）

#### 1. [阻塞｜功能/路由] 内存路由与 `main.tsx` 直接读取 `location.pathname` 冲突
- **依据**：`harmony.md` 规定 `resource://rawfile/index.html` + React 内存路由；`apps/web/src/main.tsx` 使用 `BrowserRouter`，且直接判定 `location.pathname.startsWith('/vendor')` 与 `location.pathname === '/choose'`。
- **静态复现**：在 `rawfile` 下切换 `MemoryRouter` 后，`window.location.pathname` 恒为入口路径。(1) 员工被停用/到期（`/me` 返回 `blocked`）后跳转 `/choose` 无法命中分支，卡死在 `<Blocked />` 或空页，破坏“受阻账号仍能换店”；(2) 已关联企业的厂商账号无法进入 `/vendor`。
- **最小修复**：明确鸿蒙适配层替换 `BrowserRouter` 为 `MemoryRouter`，并将 `main.tsx` 路径判断改为 React Router `useLocation().pathname`；同时审清 `rawfile` 不透明源下禁用 `localStorage`/History API 的降级。
- **可验证断言**：静态检查路由分支零依赖 `location.pathname`；单测中受阻账号与有店厂商账号在 `MemoryRouter` 下可直达 `/choose` 与 `/vendor`。

#### 2. [阻塞｜会话隔离/后端契约] 期望企业头未落地、后台待办鉴权与 ASSET 矛盾、清缓存不彻底
- **依据**：`harmony.md` 声称“服务器用可选期望企业头比对”“ASSET 配系统认证”“后台待办另行授权”且“只移植必要接口”；但 `apps/server/erp/auth.py` 的 `current()`/`route()` 无企业头校验，`open_session()` 对 `X-ERP-App: 1` 仍下发 `Set-Cookie`，`set_password()` 清理其他 `session`；`apps/web/src/api.ts` 在 `401` 仅置空 `['/me']` 且全局启用 `placeholderData: old => old`。
- **静态复现**：(1) 后端无企业头校验，跨店竞态请求无服务端兜底；(2) `WorkScheduler` 后台无交互，无法触发带 `UserAuth` 的 ASSET；若主 Bearer 不加认证则削弱凭据保护，若另建令牌则 `POST /choose` 不会同步切店、`change_password()` 致其失效或失控；(3) `401`/切店未清缓存，`placeholderData` 会在加载期闪现旧店数据；RCP 若自动存 Cookie 会与 Bearer 混用。
- **最小修复**：(1) 明确服务端增量契约：定义可选企业头名（如 `X-ERP-Company`）、校验范围及失配错误码（409），不破坏 Web Cookie 路径；(2) 明确后台提醒最小只读授权方案及与切店/改密/注销的联动吊销，或无独立凭据时回退前台提醒；(3) RCP 禁 Cookie 持久化；(4) 切店/401/注销执行 `cancelQueries + client.clear()` 并按会话代次重挂载根组件以清内存草稿。
- **可验证断言**：错带企业头写请求返回 409；切店/401 后缓存与表单状态归零、旧代次回调丢弃率 100%；改密/注销后后台提醒令牌同步失效。

#### 3. [阻塞｜弱网异常/不重复动账] `api.ts` 自动重试策略与方案“非幂等不重放”冲突
- **依据**：`apps/web/src/api.ts` 将含 `'key' in body || 'do' in body` 均视为 `safe`，断网重试 3 次、`503` 重试 7 次；`harmony.md` 禁止核销、修改、打印记次等非幂等操作自动重放，并要求未知结果先核对。
- **静态复现**：(1) 带 `do` 参数的非幂等操作遇写超时或 503 会被自动重放；(2) JSBridge 拦截/取消/代次过期若抛异常，会被 `catch` 误判为断网重发 3 次；(3) 若原生 RCP 同时重试将造成重试放大。
- **最小修复**：明确单层重试边界（RCP 禁自动重试）；移除 `'do' in body` 泛化重试，按接口显式限定仅 GET 与服务端强幂等 `key` 建单/收付可重试，桥接错误码独立分型不重试；明确“旧店在途写未决”超时解锁与核对状态机。
- **可验证断言**：超时/503 注入测试中，核销/修改/打印记次重试次数=0，桥接错误重试次数=0，同 `key` 建单重发仅落账 1 次。

#### 4. [阻塞｜设备 API/二进制边界] 蓝牙打印、系统打印回调及文件不穿桥协议缺口
- **依据**：`harmony.md` 仅列 `bluetooth.connection(API 10)`、`Web 打印适配器(API 11)`、`PrintTask(API 10)`，承诺“直打确认出纸后计 `printed`”“禁 Web 网络、二进制尽量不穿桥”；`api.ts` 走 `fetch` Blob 上传与 `<a download>` 导出；`catalog.md` 含商品图与 6 类 Excel 导出。
- **静态复现**：(1) `@ohos.bluetooth.connection` 仅查配对，无法发打印数据，经典小票机须用 `@ohos.bluetooth.socket`（SPP）及 `ACCESS_BLUETOOTH`，且串口写入成功≠确认出纸；(2) `WebPrintDocumentAdapter` 重载不返回 `PrintTask`，无法直接监听 `succeed` 计次；(3) 禁 Web 网络且无 Cookie 时，商品 `<img>`、图片上传与大工作簿导出无受控通道。
- **最小修复**：补齐 `@ohos.bluetooth.socket` 与小票报文生成路径，将“确认出纸”修正为可工程实现口径（写完+状态回读/防重确认）；核定系统打印状态回调路径（API 24 适配器事件或 `createPdf`+`PrintTask`）；定义受控图片拦截（`WebSchemeHandler`/`onInterceptRequest`）与“不透明句柄+原生直传 RCP/系统选择器”协议，切店清磁盘缓存。
- **可验证断言**：抓包/拦截确认 Web 零直连外网；图片与 Excel 不经 JSBridge 传 base64；打印取消/切店 `printed` 请求数=0。

---

### 二、局部问题（跨端成本、安全与合规）

#### 5. [局部｜安全/合规/范围] OpenAPI 同步、桥接回包方式、SDK 基线与范围清单未锁定
- **依据**：`harmony.md` 要求按 OpenAPI 核对清单、回包注入编码数据、构建副本适配、正式包禁调试地址，但未固定 `compatibleSdkVersion`、移动端接口增量清单、样本排除表与隐私合规项。
- **静态复现**：手工维护 OpenAPI 路由白名单易与 `main` 漂移；`runJavaScript` 拼串回包增注入面；缺 `setWebDebuggingAccess(false)` 与权限/设备标识约束易触鸿蒙上架拒审；未落盘 `feat/clients` 接口清单及“企云记 5.3.1 样本缺项对照表”易致编码范围蔓延（误引入 `catalog.md` 明确未做的批次/会员/会计账）。
- **最小修复**：由 FastAPI OpenAPI 自动生成并 CI 校验桥接白名单；回包优先 `asyncMethodList` 或 `WebMessagePort`；锁定 `compatibleSdkVersion`（≥API 12，若用 `createPdf` 需适配≥14）及 `canIUse` 降级；明确 release 禁 Web 调试与明文流量、设备 ID 用安装随机 UUID 并列出 `module.json5` 最小权限清单；附 `feat/clients` 移植接口清单与样本排除表。
- **可验证断言**：CI 校验 OpenAPI 与白名单零漂移；release 包静态扫描无调试地址/无 `setWebDebuggingAccess(true)`；无样本越界功能。

---

### 三、需真机验证项（API 24 真机与外设）

#### 6. [需真机｜性能与运行时] 局部迁移门槛未量化，关键运行行为须真机实测
- **依据**：`harmony.md` 声明先测冷启动、包体、扫码到行、500 行单据与大工作簿再决定迁移，但无数值红线；`resource://rawfile/` 下经典脚本与 CSP `'self'` 匹配、API 24 打印完成事件、58/80mm 蓝牙小票机 SPP 稳定性与 `WorkScheduler` 唤醒均需真机验证。
- **最小修复**：补齐可判定性能阈值（冷启动、HAP 体积、500 行列表帧率/输入时延、扫码到行耗时、大工作簿导出内存峰值）作为 ArkUI 局部迁移触发线。
- **可验证断言**：在测试机 2（API 24）及目标 58/80mm 打印机输出实测数据与异常录屏/日志，超阈值项触发迁移评审。

---

### 四、进入编码前门槛与代码阶段落实门槛

- **架构修订准入门槛（本轮通过前提）**：补齐上述 4 项阻塞与第 5 项范围/API 基线修订，冻结服务端增量契约（企业头 + 移动设备/版本/提醒接口）与真机性能阈值。
- **代码阶段硬门槛（后续节点验收）**：(1) 零改动破坏现有 Web 与生产后端既有路径，Web 与服务端原回归全绿；(2) 静态/CI 检查通过（OpenAPI 白名单同步、`location.pathname` 清理、非幂等零重试、release 无调试开关）；(3) 租户/岗位/受阻账号/弱网重复提交/打印记次自动化用例全通；(4) 真机完成性能、扫码、选图、Excel 导出、系统打印与蓝牙小票实测。
