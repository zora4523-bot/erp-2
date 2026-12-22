### 总判定：**REVISE（暂缓进入设备联调）**

已完整读取全部封闭材料，输入未被截断，末尾标记确认：**`E2H-54-REVIEW-7B`**。本次新增 66 个业务操作与 5 个他端分发接口的协议路由、同键幂等与 JSBridge 拒绝边界总体清晰，但静态推演发现 **3 项本轮阻塞缺陷**及若干局部与验收缺口，须修复并补跑断言后再进入设备联调。

---

### 一、本轮阻塞

#### 1. 厂商账号在自有企业无法保存 POS 偏好，且权限/账套变更致偏好丢失与 RDB 永久残留
- **依据**：`Session.ets` 构造 `scope` 为 `accountId:vendor:companyId:role:perms:see_cost:own_only:warehouses:edition:generation`；`pages/vendor.tsx` 允许 `vendor=true` 账号进入自有企业。但 `Journal.ets` 的 `terminalConfig()` 硬编码 `identity.startsWith(accountId + ':false:' + companyId + ':')`（同文件 `discard()` 却兼容 `false`/`true`）；同时 `pos` 以完整 `scope` 为主键，且 `open()`/`discard()` 均 `kind NOT IN ('paper','pos')` 不清理。
- **复现**：
  1. `vendor=true` 账号进入自有企业，在零售收银保存本机偏好 -> Native 返回 `400 收银设置格式不对`，前端报保存失败。
  2. 普通员工保存 POS 偏好后，管理员调整其任意权限/仓库或账套 `edition/generation` 变化 -> 重新登录后 `scope` 变更，偏好静默回退默认，旧行永久滞留 `erp_recovery.db`（与 `PosPreferences.tsx` “不影响企业权限”及 Web 端按账号+企业隔离口径冲突）。
- **最小修复**：`Journal.ets` 对 `kind==='pos'` 改以 `ORIGIN|accountId:companyId` 存储；`terminalConfig()` 改为校验 `scope` 中账号/企业与 `Session` 一致并允许 `vendor` 为 `true`/`false`。
- **可验证断言**：`vendor=true` 账号在自有企业保存/重读 `pos` 返回 200；变更员工权限与仓库后重登，原 POS 偏好不丢失且表中同 `(accountId, companyId, 'pos')` 仅 1 行。

#### 2. 新增 `/retail/export` 与 `/exchanges/export` 带筛选参数无法命中长超时配置
- **依据**：`api.ts` 的 `download()` 将 `path + query(filters)` 传给 Native；`Transport.ets` 用 `path.endsWith('/export')` 判断是否启用 90s/60s 长超时。只要携带任何查询参数（如 `?since=...&until=...`），均不命中并退回默认短超时（`inactivityMs: 12000, transferMs: 25000`）。`review-evidence.md` 显示 2 万行 `stock-moves` 生成耗时已达 `9.8s`，且 `scale.exports` 恰好漏测此二接口。
- **复现**：零售或积分兑换页按日期导出大表，服务端打包超过 12s 未吐首字节时即被 `inactivityMs` 断连，前端报网络超时。
- **最小修复**：`Transport.ets` 先取 `const route = path.split('?')[0]`，所有超时白名单判断改为匹配 `route`。
- **可验证断言**：单测验证 `/retail/export?since=...` 与 `/exchanges/export?since=...` 命中 `transferMs=90000, inactivityMs=60000`；服务端延迟 15s 返回时仍导出 200。

#### 3. 生产后端 `server/erp/main.py` 鸿蒙版本门禁存在静默绕过与多端配置冲突风险
- **依据**：`delta.diff` 修改 `main.py` 新增 `version(text)`，对不匹配 `[0-9]{1,8}(?:\.[0-9]{1,8}){0,3}` 返回空元组 `()`，并用 `version(have or "") < version(config.MIN_APP_VERSION)` 判定 426，直接复用多端共享的 `config.MIN_APP_VERSION`（尽管注释自承鸿蒙传 App 版本而非远程 Web 页面版本）。
- **复现**：若 `MIN_APP_VERSION` 配置含非纯数字（如 `v2.0.0`、`2.0.0-rc1`），`version(need)` 为 `()`，任意旧版或空版本号 `< ()` 恒为 `False`，强制升级失效；若多端按不同版本轨更新 `MIN_APP_VERSION`，将误锁鸿蒙或误伤他端。
- **最小修复**：为鸿蒙独立配置最低版本项（如 `MIN_HARMONY_VERSION`），启动或解析时严格校验格式，禁止 `version(need)` 为空时静默放行，且对缺失/畸形 `have` 统一返回 426。
- **可验证断言**：覆盖合法/非法配置值及空/旧/新鸿蒙版本头单测，断言无静默绕过且不改变 Web/他端既有 426 与 bundle 撤回行为。

---

### 二、局部问题与验收缺口

#### 4. `useRecovery` 在 `key` 动态变更为 `'pos'` 时首帧漏读本机偏好
- **依据**：`retail.tsx` 用 `useRecovery(canCheckout ? 'pos' : '')`，而 `canApproveSale` 依赖不在 `Session.scope` 中的 `auto_approve`。`harmony.tsx` 的 `useRecovery` 仅在 `useState` 初始化时判空，未在 `key` 变化时门控返回值。
- **复现**：无 `sale.approve` 的销售员停留 `/retail` 时企业开启 `auto_approve` -> 刷新 `/me` 后 `key` 由 `''` 变 `'pos'`，`prefsReady` 同步帧仍为 `true`，`PosWorkspace` 直接以默认偏好挂载。
- **最小修复**：`useRecovery` 记录已加载完成的 `settledKey`，返回 `!key || drafts.has(key) || settledKey === key`。
- **可验证断言**：单测模拟 `key` 由 `''` 切为 `'pos'`，断言 `recall` 完成前返回 `false`、完成后返回 `true` 且偏好生效。

#### 5. 整行/退货导入重选文件取消时清空既有预览并误报错误
- **依据**：`line-import/index.tsx` 与 `ReturnImport.tsx` 在调用 `device('import', ...)` 前即清空 `fileName`/`preview`/`previewCtx`；取消选择器时 `Files.ets` 返回 `499 已取消导入`，触发异常分支丢失原预览并显红错（`product-kits.tsx` 取消选图/拍照同报 499 错误）。
- **复现**：已有导入预览时点击“重新选择 .xlsx”后取消选择器 -> 预览被清且出现错误提示。
- **最小修复**：仅在成功响应后覆盖预览态，对 `ApiError.status === 499` 视为主动取消静默返回。
- **可验证断言**：已有预览下模拟 `device('import')` 返回 499，原 `preview` 保留且 `uploadError` 为空。

#### 6. 跨端维护漂移、测试覆盖与性能/合规缺口
- **依据**：
  1. `pages/customer-prices.tsx` 在鸿蒙 `pages.patch` 中将单选分配改写为多选并调 `/customer-prices/customers/batch`（且 `<Combo text="">` 未传 `keep`），造成业务分叉；
  2. `extensionPermissionTests` 仅测 15 个新增 GET，缺少新增写/导出接口越权 403 及**跨租户 ID 隔离**用例；`weak` 仅测普通单据修改，未覆零售/退货/兑换/开票/批量写接口的弱网丢回执；`scale.exports` 中 `sales-activity` 仅 1 行，缺 `/retail/export`、`/exchanges/export`、`orders`、`commission`、`transfers`、`cash` 压测；
  3. `Policy.ets` 仅允许 3 段 1~4 位版本号 `/vendor/bundles/{version}`，与 `main.py` 1~4 段 1~8 位规则不一；`Files.ets` 的 30 MB 上传与 24 MB 导出均为全量内存读写（下载拼接峰值 ~48 MB）；`harmony.tsx` `About` 声明未披露 `pos` 偏好长期落库且退出不清理。
- **最小修复**：批量分配回流公共 Web 源码；补齐上述权限/跨租户/弱网/导出压测与 `About` 说明；统一版本号正则并评估大文件流式读写。
- **可验证断言**：异租户与无权角色调新增写/导出均拒；弱网丢回执下新增动账写操作均触发 `uncertain` 核对且无自动重发；新增导出全量跑通压测。

---

### 三、需真机验证项（修复阻塞项并进入设备联调后必测）

- **依据**：`review-evidence.md` 表明当前 SDK/ArkWeb 均为替身驱动、打印为 Chromium CSS 模拟，且本扩展包尚未在模拟器安装验证。
- **必验点**：
  1. 实机验证 `cameraPicker.pick`（套餐拍照与 EXIF 旋转）、`PhotoViewPicker`、`DocumentViewPicker`（`.xlsx`/`.zip` 过滤及 30 MB 上传 / 24 MB 导出内存峰值）、`scanBarcode.startScanForResult`（零售/退货/兑换/套餐 4 处扫码）。
  2. 实机 58mm/80mm 蓝牙热敏打印（SPP）与系统打印，核验零售小票与退货单（含积分/抹零/套餐明细）排版及中断不记次。
  3. 上架提审材料明确说明厂商端页面包上传仅管理其他端，鸿蒙纯离线加载 HAP。
