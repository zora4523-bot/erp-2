### 总判定：**PASS（可进入设备联调）**

已完整读取全部封闭材料，输入未截断，末尾标记回显：**`E2H-54-FOLLOW-09-F2`**。本轮仅复核 `04-extended` 所列六项及本次修正引入的影响，不重开已关闭的主版三节点；所有结论均基于封闭代码与测试证据静态推演。

---

### 一、六项逐项复核结论

1. **POS 偏好权限/厂商自营与 RDB 残留 — 闭环**
   - **证据**：`Journal.ets` 新增 `terminalOwner()`（兼容 `true|false`）、以 `ORIGIN|accountId:companyId` 为 `pos` 主键，并在 `recall`/`remember` 前通过 `migrateTerminal()` 按 `touched DESC, rowid DESC LIMIT 1` 将旧键 `INSERT OR IGNORE` 迁移后清理；`terminalConfig()` 改为校验 `accountId:companyId`。`session.mjs` 实跑 `node:sqlite` 验证了厂商账号、角色/仓库/generation 变更、中断迁移恢复及跨租户/跨来源隔离（纸型沿用原粒度属既有**实现取舍**，不重开）。
2. **带筛选参数的导出命中长超时 — 闭环**
   - **证据**：`Transport.ets` 改为先剥离查询串 `route = path.split('?')[0]` 再匹配长超时白名单（`connectMs: 6000, inactivityMs: 60000, transferMs: 90000`）。`session.mjs` 断言 `/retail/export?since=...` 与 `/exchanges/export?since=...` 命中长超时且普通接口保持短超时；`slow_exports.mjs` 经 15s 延迟实测返回 200 并由 `openpyxl` 校验内容与摘要。
3. **后端鸿蒙版本门禁防绕过与多端配置解耦 — 闭环**
   - **证据**：`config.py` 新增独立 `MIN_HARMONY_VERSION`；`main.py` 在 `x-erp-platform == "harmony"` 分支下，对非法 `need` 返回 `503 (version_config)` 闭失败，对缺失或非法 `have` 统一返回 `426`，并继续放行 `/api/logout` 与 `DELETE /api/reminders`。`test_people.py` 覆盖 `MIN_APP_VERSION` 互不干扰、5 种畸形配置、缺失/旧/新版本头及 Capacitor/Web 原逻辑。
4. **`useRecovery` 动态切 `'pos'` 首帧漏读 — 闭环**
   - **证据**：`harmony.tsx` 改为追踪 `settledKey`，返回 `!key || drafts.has(key) || settledKey === key`，在 `'' -> 'pos'` 切换首帧同步门控挂载。`journeys.mjs` 的 `dynamicTerminal` 通过冻结 SQLite `pos` 查询确认 `auto_approve` 开启恢复后，读取完成前 `PosWorkspace` 不提前挂载、完成后正确呈现已存偏好。
5. **导入/选图取消（499）清空预览与误报 — 闭环（附 1 项非阻塞局部瑕疵）**
   - **证据**：`line-import/index.tsx`、`ReturnImport.tsx` 改为成功后才覆盖 `preview`/`fileName`，三处（含 `product-kits.tsx` 相册与拍照）均对 `ApiError.status === 499` 静默返回；`journeys.mjs` 3 处 `cancelPick` 均验证无请求发出、无错字且保留原状态。
6. **跨端维护漂移、测试覆盖与性能/合规 — 分别闭环 / 搁置 / 真机待测**
   - **客户批量分配（局部闭环 + 搁置）**：`pages/customer-prices.tsx` 已补 `keep`、去重、200 人上限及单人 `PUT`/多人 `POST` 保留策略，并经 `journeys.mjs` 与丢回执核对验证；因约束暂不回写并行公共 Web，属明确**搁置（实现取舍，需单列主线合并建议）**。
   - **测试覆盖（闭环）**：`supplement.txt` 补齐 91 项导出角色矩阵（54 允许/37 拒绝）、33 项写/预览 403、20 项跨租户引用拒访（404/422）与 6 项空列表；补齐零售、退货、兑换、开票、商品批量与客户批量弱网丢回执核对（不自动重发、同键不重账）；补齐 7 类导出 2 万行/731 日压测（`exchanges` 12.77s、`orders` 12.59s、`commission` 14.79s 均在长超时内）及 20001 行 413 拒绝。
   - **版本正则与合规（闭环）**：`Policy.ets` 与 `bundles.py` 同约束 3 段 1~4 位他端包版本，与 `main.py` 1~4 段 HAP 版本分属两类对象，不合并属正确**实现取舍**；`harmony.tsx` `About` 已补充 POS 偏好跨退出加密保留、恢复默认与挂单有效期披露。
   - **大文件读写（代码闭环 / 峰值真机待测）**：`Transport.ets` `Download` 以 256 KB 分块缓存并在 `Files.save` 中分块写盘与 `fsync`，消除导出 2 倍连续拼接峰值（`session.mjs` 已验 24 MiB 边界、单字节分片、部分写与错误体回退）；上传侧普通 Excel 限 8 MiB、30 MiB 仅限厂商 `/vendor/bundles`，仍持单块 `ArrayBuffer` 交 `rcp`，真机峰值待测。

---

### 二、本轮修正引入的局部问题（确有证据，非阻塞）

- **导入重选坏文件（非 499 错误）后旧预览与新报错并存**
  - **依据**：`line-import/index.tsx` 与 `ReturnImport.tsx` 补丁删除了上传前清空 `preview`/`previewCtx`/`fileName` 的语句，`catch` 分支仅在非 499 时 `setUploadError`，未清空旧预览；补丁未展示确认按钮下游代码，故不断言其可误提交，但界面状态与原 Web 不一致且缺对应负面用例。
  - **复现**：已成功预览工作簿 A 后，点“重新选择 .xlsx”并选超 8 MB 或损坏文件 B -> 触发 413/415/422 报错，但旧预览与“已选择工作簿”仍滞留。
  - **最小修复**：两文件 `catch` 中在 `499` 提前 `return` 之后，显式重置 `setPreview(null)`、`setPreviewCtx(null)`、`setFileName('')`。
  - **可验证断言**：已有预览下模拟 `device('import')` 返回 415/422，断言 `uploadError` 非空且旧 `preview` 与应用入口被清除。

---

### 三、进入设备联调后的必测项（真机待测）

1. **签名与真实网络栈**：当前为未签名 Hvigor 构建与 SDK 替身测试；真机须实测签名安装、正式 HTTPS 校验及 `rcp.Request` `destination` 回调缓冲区复用与 60s/90s 超时表现。
2. **大文件内存峰值**：低内存真机实测 24 MiB 导出写盘与 30 MiB 厂商 ZIP 上传（含 `rcp` 原生层拷贝）的实际内存峰值及 OOM 边界。
3. **系统硬件与外设**：实机验证 `cameraPicker`（含 EXIF 旋转）、`PhotoViewPicker`、`DocumentViewPicker`（`.xlsx`/`.zip` 过滤）、4 处 `scanBarcode` 及 58/80mm 蓝牙 SPP 与系统打印中断不记次。
4. **发布与合规衔接**：`MIN_HARMONY_VERSION` 变更当前仅在 WSL 临时实例运行，上线前须随后端发布并独立配置；上架提审材料需说明厂商上传包仅管理他端，鸿蒙纯离线加载 HAP。
