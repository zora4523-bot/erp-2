**总判定：PASS**

本轮逐项核对了首轮 3 项阻塞、5 项局部问题的源码修复，并静态推演新增的加密草稿、打印停止等待及并发边界。首轮问题均已闭环，未引入权限越界、租户串数、Web/后端破坏或弱网重复动账风险；**本轮阻塞为 0 项**，余下 4 项轻微局部瑕疵可随真机联调顺手打磨，实物打印、生物认证与关机调度等按计划进入真机验收门禁。

---

### 一、首轮问题闭环核验

1. **首轮 3 项阻塞均已修复**：
   - `Vault.ets` `authenticate()` 已改用 `userAuth.UserAuthResultCode.SUCCESS && result.token`。
   - `Session.ets` `run()` 在 `this.transition` 为真时阻断非 `change` 请求旋转，`enter()` 先 `await clearReminders()` 再同步 `rotate(value)`，`Port.ets` `route()` 仅在 `answer.next === next` 时推进 `this.epoch`，`session.mjs` 已覆盖前后两种到达序。
   - `api.ts` `download()` 按 `workbookFields` 白名单裁剪查询参数，与 `Routes.ets`/`Policy.ets` 对齐并覆盖全部 8 个工作簿端点。
2. **首轮 5 项局部问题均已落地**：
   - `Reminders.ets` 已补 `isPersisted: true`、`remindersActive()` 核验 `workScheduler.getWorkStatus(ID)` 及通知权限、`checkReminders()` 补齐 `wantAgent`；`harmony.tsx` `NativeTabs` 空栏清理移至卸载 `useEffect`。
   - `Transport.ets` 对导入/导出/模板/上传单独放宽超时（60s/90s 且保留 `autoRedirect: false`），分片已改为 `part.slice(0)` 拷贝，`configured()` 对非 lab/非 Debug 强门禁拦截 `LAB=true`。
   - `Session.ets` 改用 `TEMP_KEY` 先验真再覆盖 `KEY`，`/logout` 等待 `suspendReminders()`，改密与 `quickLogin` 401 刷新 `Access`，`dial` 增加 `call.hasVoiceCapability()` 与 `context` 并放宽固话字符；新增 `Journal.ets`（S3 加密 RDB、按 `ORIGIN|scope` 隔离、7 天过期、切店/登出清除）修复杀进程草稿丢失；`Index.ets` 代理路径改为 `"/index.html"`，`Printer.ets` 补 `stopWaiting()` 与 `LengthMetricsUnit.PX`，`Files.ets` 改为分块读写。

---

### 二、本轮阻塞（0 项）

无。

---

### 三、局部瑕疵（4 项，非阻塞，建议联调顺手修复）

1. **共机改密误清他号快捷登录标记（安全边界 / 体验）**
   - **依据**：`Session.ets` 处理 `POST /password` 成功时直接执行 `await forget(KEY)`，未像 `biometric(false)` 那样校验 `label(KEY)` 归属当前账号。
   - **复现**：A 账号开启快捷登录后退出，B 账号密码登录并改密，A 账号本机快捷入口被清除。
   - **最小修复**：改为 `if ((await label(KEY)).startsWith(this.account.toString() + ':')) await forget(KEY).catch(() => {})`。
   - **断言**：单测 A 启用生物认证后切换 B 改密，`label(KEY)` 仍保留 A。
2. **蓝牙打印前置失败与出纸未确认提示混同（异常提示）**
   - **依据**：`Printer.ets` `bluetooth()` 将无权限、未配对、连接超时等统一 `catch` 返回 `false`，`submit()` 统一提示“未确认出纸，未记次”。
   - **复现**：未配对蓝牙小票机直接点“蓝牙小票”，仍弹出“未确认出纸”误导排查。
   - **最小修复**：区分未授权/无已配对设备返回明确 `fail(400/403, ...)`，仅在发出数据后提示核对出纸。
   - **断言**：空配对列表桩测试返回 `400` 且文案不含“出纸”。
3. **通知接口使用弃用字段且未指定槽位（官方 API 规范）**
   - **依据**：`Reminders.ets` `wantAgent.getWantAgent` 使用已弃用字段 `operationType`/`wantAgentFlags`（API 11+ 推荐 `actionType`/`actionFlags`）；`notificationManager.publish` 未指定 `notificationSlotType`（默认 `OTHER_TYPES`，可能被静默折叠）。
   - **复现**：后台待办触发通知时在部分系统策略下无横幅提示。
   - **最小修复**：改用 `actionType`/`actionFlags`，按需显式设置 `notificationSlotType`。
   - **断言**：SDK 6.1.1 编译无弃用告警，真机通知可正常提示并拉起 `EntryAbility`。
4. **426 强制升级页退出按钮交互（体验）**
   - **依据**：`harmony.tsx` `Harmony` 在 `!ready` 阶段收到 `426` 时同样渲染“退出登录”按钮，且直调 `send('api','POST','/logout','{}')` 无反馈提示。
   - **复现**：未登录启动即遇 `426` 点击退出无响应；已登录遇 `426` 点击退出无已退出提示。
   - **最小修复**：仅在 `ready` 后展示该按钮，成功后提示已退出并收起按钮。
   - **断言**：组件测试 `!ready && upgrade` 不渲染退出按钮。

---

### 四、需真机与发版前验收项

1. **硬件与系统闭环（实机必测）**：真机验证指纹/面容全链路（含未设锁屏密码与取消回滚）；多款主流 ESC/POS 小票机实测 `secure: true` RFCOMM 连通性、位图清晰度及 `.paper.innerText` 去 `\t` 后列对齐可读性；真机系统打印 `succeed/cancel/fail/block` 与“停止等待”释放写锁；设备重启后 `WorkScheduler` 唤醒及点击通知拉起 `EntryAbility`；真机竖拍 EXIF 照片压缩旋转及 Wi-Fi 平板拨号降级。
2. **发版与审计门禁**：本轮材料中 `tests/policy.mjs` 后段截断，发版 CI 须确认其对 `Routes.ets`/OpenAPI 一致性及全量产物 `app.js` 无 `localStorage`/`window.open`/`tel:`/`<a href>`/`<input type=file>` 残留的门禁为绿，并在正式包将 `Target.ets` 切为 `LAB = false` 与生产 HTTPS 域名。
