### 总判定：**REVISE**

已完整读至材料末尾 `apps/harmony/tests/inspect_hap.py`。

### 自主开发验收就绪度与合规基线
- **正向基线**：`contract.diff` 将鸿蒙逻辑隔离在 `x-erp-platform`/`x-erp-version` 下，不破坏既有 Web 与后端；ArkWeb 禁网/禁 DOM 存储/限定 `javaScriptProxy` URL、epoch 隔离、仅 `POST /docs` 与 `/cash` 带幂等键重试且无离线重放队列；最小 4 项权限与系统选择器符合华为官方规范（已核 59 项声明最高 API 18 ≤ `minAPIVersion`）；`harmony.md` 明确区分 ERP 2 原服务与参考样本边界（`harmony-matrix` 未随本包提供，外部无原服务能力如离线重放/三方推送须继续单列，不作交付项）。
- **就绪评估**：当前具备用户自主编译、联调与二次开发条件，但距**代码封板进入真机/上线验收**仍有 **3 个纯逻辑授权隔离缺陷**和 **1 个同包模拟器证据断层**（26 巡检、23 冷启动、28/29 离线验包分属不同构建，七岗模拟器与自然调度尚在排期，不能合并视作终包通过）。

---

### 一、本轮阻塞（须修复并复验）

1. **`Retention.clear()` 或逻辑缺陷导致安全存储残留 Bearer 令牌**
   - **依据**：`Retention.ets` `clear()` 对 `forget(SESSION)` 与 `journal.consent('')` 任一成功即置 `removed = true`、`this.possible = false`。
   - **复现**：开启保持登录后，令 `asset.remove(SESSION)` 抛错而 RDB 清理成功，退出/改密时 `clear()` 误返 `true` 且永久跳过后续清理，明文会话令牌滞留系统 ASSET，违背交还设备返回 `507` 提示的承诺。
   - **最小修复**：要求两者均成功才返回 `true` 并清 `possible`；任一失败保留 `possible = true` 并返 `false`。
   - **可验证断言（Node）**：mock `asset.remove` 失败 + RDB 成功，断言 `POST /logout` 返回 `507`；恢复 `asset.remove` 后再次清理，断言 ASSET 记录被删。

2. **`Printer.submit()` 吞掉 `409 scope`，破坏切店会话隔离**
   - **依据**：`Printer.ets` `submit()` 记次仅透传 `200/401/426`，将其余状态统一改写为 `502 local`；导致 `Session.ets` `run()` 的 `409 && code==='scope'` 分支失效。
   - **复现**：确认出纸前他端切换企业，服务端 `POST /docs/{ref}/act` (`{"do":"printed"}`) 返回 `409 {"code":"scope"}`；客户端误报 `502` 且不执行 `rotate('')`、不清旧店缓存与保持登录。
   - **最小修复**：`Printer.submit()` 透传 `409` 且 `code==='scope'` 给 `Session.run()` 触发重置，提示“已打印但企业已变更，请重新登录核对记次”。
   - **可验证断言（Node/Playwright）**：mock 记次返回 `409 {"code":"scope"}`，断言 `Session.epoch` 递增、`token`/缓存/底栏清空并退回登录。

3. **保持登录态冷启动遇 `426` 无法本地退出清理授权**
   - **依据**：`Session.ets` `hello` 先调 `GET /open` 遇 `426` 即返回，未执行 `retention.restore()` 与 `ready=true`；`harmony.tsx` 升级页仅在 `ready && signedIn()` 为真时才显示“退出登录”。
   - **复现**：开启保持登录与提醒后服务端上调 `ERP_MIN_APP_VERSION`，冷启动进入 `426` 拦截页且隐藏退出按钮，用户升级前无法清除本机 ASSET 中的 `SESSION`/`TASK` 与已调度任务。
   - **最小修复**：`426` 页无条件提供“清理本机授权”动作，调用 `retention.clear()` 与 `releasePrevious(net)`（`main.py` 已对 `DELETE /api/reminders` 与 `/api/logout` 豁免 426）。
   - **可验证断言（Node/Playwright/模拟器）**：预置 `Retention`+`TASK`，设 `ERP_MIN_APP_VERSION=1.1.0` 冷启动遇 `426`，点击清理后断言 ASSET `SESSION`/`TASK` 为空且 `WorkScheduler` 取消。

4. **最终包 `29-lab-unsigned.hap` 缺少同包模拟器运行闭环**
   - **依据**：`acceptance-29.txt` 中 38 画面巡检跑在 `26-scroll`，50 次冷启动跑在 `23-form`，阶段操作记录基于更早包；`29-lab` 仅有编译与 `inspect_hap.py` 验包，且七岗模拟器尚未执行。
   - **最小修复**：修复上述缺陷后出统一候选包，在同一 HAP SHA-256 上重跑 38 画面、七岗菜单/越权与冷启动采样。
   - **可验证断言（模拟器）**：验收清单中 `lab.sha256`、`emulator`、`cold` 与七岗记录指向同一包且全量通过。

---

### 二、局部问题（建议收尾前修复）

1. **自定义岗位底栏权限错位**：`harmony.tsx` `NativeTabs` 在 `!create` 或 `create && !stock && !cash` 时硬编码插入 `'products'`（7 个内置岗位恰含 `/products` 掩盖了问题）。**修复**：新增 `products: boolean` 入参。**断言（Playwright）**：无 `product.view` 自定义角色登录后 `bar.items` 不含 `'products'`。
2. **退出与提醒撤销边界**：
   - `Session.run()` 将 `POST /logout` 归为 `write`，若 90s 导入/导出在途时并发 `GET` 触发 `426`，退出会被 `429` 拦截；且 `rotate()` 中 `journal.discard()` 未 `await`，退出后强杀可能遗留草稿。
   - `Reminders.ets` `checkReminders()` 遇 `402/403/426` 直接 `clearReminders()` 未先调 `releasePrevious(net)`，`Session.identify()` 权限变更也只 `suspendReminders()`，致服务端 `session.reminder` 未及时清零。
   - **修复**：`/logout` 豁免 `writing` 锁并 `await journal.discard()`；`402/403/426` 与 `scope` 变更补撤销服务端提醒凭据。**断言（Node）**：在途 `save` 期间 `/logout` 返回 `200` 且 RDB 草稿已删；`checkReminders` 遇 `426` 触发 `DELETE /reminders`。
3. **大表性能与发行校验收口**：`sheets.py` 仅 `export_products` 改用 `size=5000`，其余 5 类导出无 20k 行证据；`Transport.ets` 缓冲拷贝占 2× 内存（7.9 MB 主进程 PSS 增 36.47 MiB 且未计渲染进程）；`check-build.mjs`/`inspect_hap.py` 未阻断正式包残留 `example.*`/`.verify` 及未签名状态；`Index.ets` `begin()` 在 release 仍空等 `120ms`。**修复**：核查其余导出分段、增加正式发版严格验包开关并评估移除 release 120ms 延迟。**断言**：20k 单据/库存导出不超时且记录主+渲染进程 PSS；发版校验拒绝 `erp.example.org` 与未签名 HAP。

---

### 三、需真机与正式发行验证（非代码失败，上生产前必过）

- **发行与升级**：正式包名/HTTPS/证书签名、覆盖升级、旧版 `426` 与两项平台库迁移/回滚演练。
- **API 18 与现版真机（手机+平板）**：横竖屏与软键盘、锁屏密码及生物特征增删/取消、扫码光照与系统相机直拍、拨号、`WorkScheduler` 30 分钟自然调度/整夜待机/重启/系统关通知。
- **实体打印**：系统打印 A4/三联单；经典蓝牙 58/80 mm 小票机实测 `sppConnect(secure: true)` 兼容性、60s 写超时对长中文小票的影响，以及缺纸/断连后仅确认完整出纸才记次。
