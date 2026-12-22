**总判定：REVISE**

整体安全边界（ArkWeb 禁网/禁存储/单入口分帧桥接、服务端不破 Web 兼容、弱网仅对带幂等键开单重试）设计扎实，但静态推演发现 **3 项阻塞缺陷**与若干局部/验收缺口，须修复后再审。

---

### 一、本轮阻塞（3 项）

1. **生物识别快捷登录必然失败（功能 / 官方 API）**
   - **依据**：`Vault.ets` `authenticate()` 判定 `if (result.result === 0 && result.token)`。依据华为 `@kit.UserAuthenticationKit`，`userAuth.UserAuthResultCode.SUCCESS` 为 `12500000`（而非 `0`）。
   - **复现**：`Session.biometric(true)` 调 `POST /devices` 并 `store(KEY)` 后调用 `read(KEY)` 验真，指纹/面容通过时返回 `12500000`，被判失败并进入 `catch` 撤销设备键、返回 `499`；`quickLogin` 同理必败。
   - **最小修复**：改为 `result.result === userAuth.UserAuthResultCode.SUCCESS && result.token`。
   - **断言**：单测注入 `result: 12500000` 与有效 `token` 时 resolve；注入 `0` 或 `12500003` 时 reject。

2. **并发切店与在途 GET 竞态导致误登出或状态错乱（会话隔离 / 异常）**
   - **依据**：`Session.ets` `run()` 未阻止 `change`（`/choose`、`/join`）与在途 `GET`（`reading > 0`）并发；`enter()` 先 `rotate(value)` 后 `await clearReminders()`；`Port.ets` `route()` 允许非 `change` 的 `409` 推进 `this.epoch`；`auth.py` `current()` 对旧 `x-erp-company` 返回 `409 scope`。
   - **复现**：A 店在途 `GET` 与 `POST /choose`（切 B 店）并发，服务端先提交切店，旧 `GET` 收到 `409 scope`：①若早于 `choose` 返回，`Session.run()` 执行 `rotate('')` 清空 `token` 强退（服务端会话未注销）；②若在 `choose` 已 `rotate(value)` 但尚在 `await clearReminders()` 期间返回，`Port.route()` 误让旧 `GET` 推进 `this.epoch` 并向前端回 `409`，导致 `host.ts` 用 `stale()` 丢弃 `choose` 响应。
   - **最小修复**：`Session.run()` 在 `this.transition` 为真时禁止非 `change` 请求触发 `rotate('')`；`enter()` 先 `await clearReminders().catch(()=>{})` 再同步 `rotate(value)`；`Port.route()` 仅允许实际执行旋转的请求推进 `this.epoch`。
   - **断言**：并发桩测试旧 `GET(409 scope)` 分别早于、晚于 `POST /choose(200)` 返回，`choose` 均成功、`token` 保留、`epoch` 仅加 1。

3. **导出参数白名单与列表筛选器不对齐，触发 400 拦截（功能对齐）**
   - **依据**：`api.ts` `download()` 注释表明表格传筛选对象且仅删 `sort/page`；`pages.patch` 中 `products.tsx` 的筛选对象 `f` 含 `active`；`Routes.ets` 列表接口含 `active/product/hot/size`，对应 `/export/*` 均未列入；`Policy.ets` `permitted()` 对任何未知 query 键返 `false`（`400`），而 Web 端 FastAPI 忽略多余参数。
   - **复现**：携带列表默认 `active=1` 或 `product`/`size` 触发 `download('/export/products' | '/export/parties' | '/export/docs' | '/export/sales' | '/export/stock', f)`，被本地策略直接拦截。
   - **最小修复**：在 `download()` 按导出端点白名单裁剪参数（或由调用方显式构造参数）并与 `Routes.ets` 对齐。
   - **断言**：单测覆盖所有 `/export/*` 传入列表页完整默认筛选对象，`permitted()` 全部通过。

---

### 二、局部问题（5 项）

1. **后台待办重启失效且开关失真（功能 / 官方 API）**
   - **依据**：`Reminders.ets` `JOB` 未设 `isPersisted: true`（系统重启后任务丢失），但 `Vault.ets` 以 `DEVICE_FIRST_UNLOCKED` 持久存 `TASK`，`Session.preferences()` 仅查 `label(TASK)` 未查 `workScheduler.getWorkStatus(ID)`；`publish()` 缺 `wantAgent` 致点击通知无法拉起应用。
   - **修复 / 断言**：补 `isPersisted: true` 与 `wantAgent`，`preferences()` 核验任务存在；断言重启/无任务时 `options.reminders === false`。
2. **原生底栏路由切换抖动（性能 / 体验）**
   - **依据**：`harmony.tsx` `NativeTabs` 在 `[shape]` 依赖的 `useEffect` 清理函数发送空 `bar`，每次切页先卸载底栏再重建，致 `Web` 高度反复重排闪烁。
   - **修复 / 断言**：将空栏清理拆至空依赖卸载 `useEffect`；断言 `/` 切 `/more` 过程不发 `items:[]`。
3. **大文件导入/导出共用 12s 静默超时（弱网异常 / 性能）**
   - **依据**：`Transport.ets` 全局 `inactivityMs: 12000`、`transferMs: 25000` 作用于 8 MB/5000 行导入与 24 MB 导出；服务端慢事务超 12s 即提前断连并弹不确定态，易致客户端误判而服务端已提交。
   - **修复 / 断言**：为 `import/save` 传入更长请求超时（如 60s/90s，低于 `host.ts` 240s 桥接超时）；断言不同操作超时配置生效。
4. **会话与设备边界瑕疵（安全 / 兼容）**
   - **依据**：`Session.ets` `/logout` 未 `await clearReminders()`，与紧随登录的 `releasePrevious()` 竞态；`biometric(true)` 先覆盖 `store(KEY)` 再认证，取消时 `forget(KEY)` 误删原账号凭据；`POST /password` 或 `quickLogin 401` 清凭据后 `Access` 未刷新 `options`；`module.json5` 含 `tablet` 但 `dial` 未检 `call.hasVoiceCapability()` 且未传 `this.context`，`Policy.ets` 正则拒收带括号/分机号电话。
   - **修复 / 断言**：`/logout` 改为 `await clearReminders().catch(()=>{})`；先验证再覆写或保留原键；凭据清理后刷新 `Access`；拨号加能力判断与 `context` 并放宽合法固话字符。
5. **验收与跨端缺口（跨端成本 / 合规）**
   - **依据**：`domStorageAccess(false)` 下 `drafts` 仅存内存，应用被杀/渲染崩溃丢失未存草稿与纸型（弱于 Web）；材料仅有 `pages.patch`，缺全量产物 `app.js` 无 `localStorage`/`window.open`/`tel:`/`<a href>`/`<input type=file>` 残留扫描，及禁止 `Target.ets` `LAB=true` 发版门禁。
   - **修复 / 断言**：补 CI 静态扫描与发布构建断言（`LAB === false && ORIGIN.startsWith('https://')`）。

---

### 三、需真机验证项（API 24 实机必测）

1. **`Index.ets` `javaScriptProxy` 路径匹配**：验证 `permission` 中 `"path":"index.html"` 对 `resource://rawfile/index.html` 是否需 `"/index.html"` 或 `""`（若被拒将致 `ErpHost.deliver` 不可用、18s 超时白屏）。
2. **`Transport.ets` `rcp` 分片缓冲**：`parts.push(new Uint8Array(part))` 为零拷贝视图，须防御性改为 `new Uint8Array(part.slice(0))` 并在真机压测大 JSON 与 24 MB 导出。
3. **`Printer.ets` 打印闭环**：验证 `print.print` 回调（`succeed/cancel/fail/block`）与 `@media print`；实测主流 ESC/POS 小票机对 `secure: true` RFCOMM 兼容性、高 DPI 下 `OffscreenCanvasRenderingContext2D(..., PX)` 位图，以及 `.paper.innerText` 将 `\t` 替为空格后的表格排版可读性。
4. **`Files.ets` 媒体与文档**：实测竖拍 EXIF 旋转经 `getImageInfo`+`desiredSize` 是否拉伸、`DocumentViewPicker.save` URI 使用 `WRITE_ONLY|TRUNC` 写入、及近 8 MB 文件单次 `fs.read` 完整性。
5. **终端特性**：实测 Wi-Fi 平板拨号行为、生物识别全链路及设备重启后 `WorkScheduler` 唤醒。
