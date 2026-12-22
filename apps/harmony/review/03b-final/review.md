PASS

**总判定：PASS（自主开发阶段通过，准予进入真机与签名试点；不构成正式上线放行）**。已静态核验全部封闭材料至末尾 `apps/harmony/tools/acceptance.py`，范围限定为主线 `497e011`、移动 `5278e39`（后续分支 `b060b97` 的 5 个页面分发接口未启用且已单列）。

---

### 一、第 1 轮 `03-final` 问题逐条复核

1. **三项授权隔离逻辑（均已修复并有回归证据）**
   - `Retention.clear()`：`Retention.ets` 改为双路独立清理且均成功才返 `true` 并清 `possible`；`regression-37.mjs` 已断言部分失败返 `507`、恢复后重试可清零 ASSET。
   - 打印 `409 scope`：`Printer.ets` 透传 `409 && code==='scope'` 并提示已打印需核对，由 `Session.run()` 触发 `rotate('')` 与清授权；回归测试已覆盖。
   - 冷启动 `426` 清理：`Session.ets` 记录 `upgrade = (status === 426)` 并放行 `/logout`，`leave()` 读取保留令牌并调 `retention.clear(true)` 与 `retireReminders()`；`harmony.tsx` 升级页无条件提供清理按钮；Node 回归与 `version37.txt` 已验证（模拟器因无锁屏密码，带保留凭据路径目前仅替身验证，须在真机复验）。
2. **同安装闭环证据（已闭合）**
   - `acceptance.py` 强制核验 `37-lab-unsigned.hap`（`adcc25a0...`, `updateTime=1797855233201`）同一安装下完成 38 画面、14 张七岗、11 节点交易账本、10 节点多企冻结、50 次冷启与 20k 商品双进程导出，且与 `36-verify` 的 10 个 `rawfile` 仅差 `lab` 标志位。
3. **退出、提醒撤销、岗位、导出与发行边界（均已收口）**
   - **退出与撤销**：`Session.run()` 已豁免 `/logout` 的 `writing` 锁；`Journal` 增加 `pendingDiscard` 且 `leave()`/`run()` 均 `await this.discarded`；`Reminders.checkReminders()` 遇 `402/403/409/426` 或关通知、`Session.identify()` 范围变化均改调 `retireReminders()` 撤销服务端凭据。
   - **岗位**：服务端商品查询无 `product.view`（仅 `product.edit`）；`NativeTabs` 已加 `products: boolean` 门控，`reference37.log` 已验自定义无权、仅资金查看及前台撤回清余额；81 组原 Web 同账对照 252 控件一致；8 阶段升级回滚未破坏旧 Web 会话与账本。
   - **导出与性能**：补齐其余 5 类 10k–20k 行导出（0.74–14.30s）及 10,001 单据 `413` 上限；同轮采样主+渲染进程 PSS（合增 25.85 MiB，渲染仅 +0.03 MiB）；`Index.ets` release 启动延迟已归 `0ms`。
   - **发行校验**：`check-build.mjs` 与 `inspect_hap.py --ship` 已阻断 `example.*`/占位包名并接入官方 `hap-sign-tool.jar`（7 组负向与未签名拒绝全过）；4 权限与 60 项 API≤18 声明合规。

---

### 二、本轮阻塞问题

**无**（未发现新的跨租户越权、重复动账或破坏既有 Web/后端的阻塞级代码缺陷，满足进入真机与签名试点条件）。

---

### 三、仍有证据可复现的局部问题（建议试点期间收口）

1. **冷启动 `426` 清理未清本源 RDB 旧草稿，且 `leave()` 未等待在线 `/logout` 送达**
   - **依据**：`Session.ets` `leave()` 在 `!this.ready` 时先调 `rotate('')`，此时 `company=0, scope=''`，`journal.discard('')` 直接返 `true`，仅删 `kind='restore'` 未清 `kind<>'paper'` 草稿（`regression-37.mjs` 第 3 条未预置草稿故未暴露）。另 `net.api('POST','/logout',saved)` 未 `await`，退出后立刻划掉应用将触发 `net.close()` 取消在途登出，远端会话滞留至到期。
   - **复现**：(a) 预置 `sale` 草稿与 `retain`，冷启遇 `426` 点击清理后查 `recent` 仍存 `sale` 行（虽跨账号按 `ORIGIN|scope` 隔离不可读，但本机业务草稿未清除）；(b) 延迟 `/logout` 500ms，在 `leave()` 返 `200` 后立即 `session.close()`，服务端未收到登出。
   - **最小修复**：`Journal.discard()` 在 `!this.ready` 清理时按 `ORIGIN|...` 清空非 `paper` 草稿；`leave()` 对 `POST /logout` 增加短时等待（如 2–3s `Promise.race`）。
   - **可验证断言（Node）**：冷启 `426` 预置草稿清理后 `recent` 非 `paper` 行数为 `0`；正常网络下 `leave()` resolve 前服务端已收到 `POST /logout`。

2. **`inspect_hap.py --ship` 未校验签名 profile 为正式 `release` 类型**
   - **依据**：`inspect_hap.py` `verify_signature()` 仅判 `hap-sign-tool.jar verify-app` 返回 0 且 `grant.p7b` 非空，未核验 profile 的 `type` 与 `bundleName`。
   - **复现**：以调试 profile（`debug`）签名一个 `buildMode=release` 且用正式包名的 HAP，运行 `--ship` 将误判通过。
   - **最小修复**：解析 `grant.p7b` 载荷，断言 `type == 'release'` 且 `bundle-info.bundle-name == profile['bundleName']`（试点用调试签名时单独走非 `--ship` 检查）。
   - **可验证断言（Python）**：对 debug profile 签名的 release 包运行 `--ship`，断言非零退出。

3. **`setReminders(false)` 遇 `426` 丢失版本号（轻微）**
   - **依据与复现**：`Reminders.ets` 第 59 行将 `426` 重写为 `fail(426, ...)`，缺失 `need` 字段，升级页仅能兜底显示“最新版本”。
   - **最小修复与断言（Node）**：`if (disabled.status === 409 || disabled.status === 426) return disabled`，断言关闭提醒遇 `426` 保留 `need`。

---

### 四、需真机与正式发行放行项（另一放行阶段，试点必测）

- **冷启首帧暗屏风险（高优先）**：`candidate37.log` 显示干净 `37-lab` 50 次冷启第 1 次发生 1 次进程恢复（`5,164 ms`，两次 `blankSurface` 暗屏后靠 `lab` 专属 `restartApp` 自救）；而 `release` 包无 `120ms` 延迟与暗屏检测，握手后 `ready=true` 亦不触发 `18s watchdog`。**真机试点须首测 API 18 与现版真机在 release 模式下连续 50 次冷启（含装包首启）验证 `RenderMode.SYNC_RENDER` 零暗屏**。
- **硬件与系统特性**：API 18/现版手机与平板实测锁屏密码下“保持登录”与带凭据冷启 `426` 清理、生物特征增删取消、扫码光照与系统相机直拍、拨号、横竖屏/软键盘、`WorkScheduler` 30 分钟自然调度/整夜待机/重启/关通知（当前自然调度仍在独立观察，不得视作已验证）。
- **实体打印与正式发布**：A4/三联系统打印；经典蓝牙 58/80 mm 小票机实测 `sppConnect(secure: true)` 兼容性、60s 写超时与缺纸断连不误记次；正式包名/HTTPS/正式 release 签名覆盖升级及生产库迁移回滚演练。
