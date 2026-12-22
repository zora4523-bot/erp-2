# ERP 2 鸿蒙客户端

鸿蒙工程和网页、安卓、iOS、运营后台在同一条主线上，页面直接取自 `apps/web/src`，服务端用同一份 `apps/server`。以前按固定快照另装一份副本的做法不再使用。

| 项目 | 范围 |
|---|---|
| 联调包 | ERP 2 联调，`com.erp2.harmony.integration.lab`，回环 18084 |
| 平台 | Stage、ArkTS、ArkUI、ArkWeb、API 18 起，DevEco 编译目标 API 24。只执行 HAP 自带的页面和脚本 |
| 业务 | 与手机网页相同的菜单，老板 50 项。包括账套切换、批次与串码、组装拆卸、凭证与核销、储值、积分、套餐、开票登记和云打印盒子 |
| 服务 | `docs/static/openapi/app.json` 225 项，全部列入 `core/Routes.ets`，与接口说明不一致时测试失败。页面用不到的列为 `internal`，桥会拒绝 |
| 运营后台 | 单独部署的 `apps/ops`，鸿蒙包没有入口，也不带厂商接口 |
| 只在电脑或其他端可用 | 首页布局自定义、标签版式设计、页面内播放视频和打开外部网页、直连蓝牙标签机、把打印内容转成图片分享、三等分和 190×130 针打纸、导出全部数据 |
| 打印默认值 | 只在本次登录内记住，退出后回到企业默认 |
| 边界 | 未签名，仅作测试。开票为内部台账。挂单留在当前界面会话内，注销或切换身份后清空 |

换了账套后，原生层在每个业务请求上带当前账套编号。服务器回 `book_changed` 时清掉旧页面、查询和提醒，保持登录，重新进入首页。

> [!NOTE]
> 合入主线后的联调包已在测试机 2 编译，浏览器回放全部通过。装到模拟器后只核对到登录页，登录以后的设备验收和真机都还没有做。下文的 HAP、设备和截图步骤写于 exp12 以前，`tools/` 里核对归档的脚本（`check_integration.py`、`extra_evidence.py`、`audit_*.py`、`acceptance.py`、`expanded_contracts.py`）仍按那一批的接口数和场景写死。下一批设备验收时要一起更新。

鸿蒙使用 `ERP_MIN_HARMONY_VERSION` 单独控制 HAP 最低版本，留空仅关闭下限。版本为 1–4 个点分数字段，每段 1–8 位，缺位按零补齐。客户端缺头、格式不符或过旧返回 426，服务端下限格式错误返回 503 和 `version_config`。注销和撤销待办不受此限制，原端沿用 `ERP_MIN_APP_VERSION`。

收银偏好按环境、账号和企业写入加密 RDB。关闭前台或退出登录后可重读。权限变化时保留偏好，默认收款账户必须仍属于当前可用列表。挂单只随当前登录存在。

## 生成与检查

在解包出的工程根目录执行。建议使用 Python 3.12、Node.js 24、Git、已安装的官方 DevEco Studio 与 HarmonyOS SDK。

```sh
python3.12 -m venv .venv-app
.venv-app/bin/python -m pip install -r apps/server/requirements-dev.txt
npm ci --prefix apps/web
make web
make api-check
make harmony-check
```

`tools/prepare.mjs` 将 Web 复制到 `.stage/src`，移除原端更新器和平台绑定，在副本应用 `web/pages.patch`，检查类型和禁止项并打包。网页改过以后补丁套不上时，在仓库根运行 `bash apps/harmony/tools/repatch.sh` 更新。主工程 `apps/web/src` 原封保留。`entry/src/main/resources/rawfile`、`Target.ets` 和 `Startup.ets` 由该步骤生成。Windows 在 `apps/harmony` 执行 `tools\windows-build.cmd debug`，或在 DevEco 选择 entry debug 构建。使用 `python tests/inspect_hap.py 文件.hap --mode debug --out 记录.json` 对照已生成资源。

exp11 和 exp12 会提示 `Journal.ets` 的两次 `executeSql` 需要处理异常。调用它们的 `apply` 会捕获迁移错误并返回 507。`make harmony-check` 另运行 `node --test tests/terminal_errors.mjs`，分别在插入和删除前模拟同步异常和异步拒绝，检查原记录、同一队列后续操作和其他企业的设置。

菜单较长时，自动化要把目标滚入 Web 内容区，避开原生底栏的边缘。`python3 -B apps/harmony/tests/check_menu.py -v` 重放测试机 2 上实际的“其他入库”截断位置，并检查顶部裁切和滚动仍找不到入口时的失败路径。此检查只验证操作脚本。

可以用 `node tests/browser.mjs thermal` 单独复跑蓝牙小票的软件检查。先准备同一版打包资源、独立演示服务与具备中文字体的 Playwright 环境，按联调段设置 `ERP_LAB_PORT`、`ERP_HARMONY_OUT` 和 `NODE_PATH`。测试使用实际包内页面生成两种纸宽、各有价和无价的四份内容。再将 `Printer.ets` 和 `Ticket.ets` 的逻辑在隔离页面执行，用浏览器 Canvas 和模拟蓝牙接收端取得指令并逐点还原。核对长备注末尾、金额、页边、分段、送纸、未确认打印和库存。原件在输出目录的 `browserthermal.json`、`*.dat`、`*.png`。该操作不会连接或控制实际打印机。

用 `python3 -B apps/harmony/tests/check_rewards.py -v` 复核积分兑换自动化。当前手机把商品名和库存信息合并为一个按钮。脚本需要完全匹配且只有一个结果。选中后要显式关闭连选弹层，再核对名称、库存和数量，按“每单位积分”定位输入框。检查也覆盖相同标签、库存不符、控件类型不符及弹层无法关闭。

`python3 -B apps/harmony/tests/check_terminal.py -v` 检查收银窗口标题设置。系统自动输入会在已有值后追加。上次测试如中途退出，脚本只在独立验收企业中、已核对老板身份和测试生成的标题格式时，点击表单内的恢复默认，确认输入框为空后再填。发现其他内容、员工已有设置或控件不唯一均停止操作。

## 测试机 2

使用已配置的测试机 2。以下操作均在独立的 WSL 测试目录中运行，Python 能导入服务端依赖、openpyxl、Pillow。Node 环境中另装 Playwright 和配套 Chromium。模拟器操作使用本机回环 HDC 目标，安装会替换同名联调包。`python3 -B apps/harmony/tests/check_emulator.py -v` 单测目标限制、模式和安装回执。设备端需要独占一台模拟器。测试机 2 的 `127.0.0.1:5555` 由别的项目使用，在上面装包或启动会让对方的界面测试失败。请另开一台，用 `ERP_HARMONY_EMULATOR=127.0.0.1:端口` 指定，两台可以同时测试。新模拟器首次使用时，要先在输入法里同意协议，否则文字输不进去。

界面测试会检查 20 个常用汉字是否正确绘制。测试机 2 的 WSL 可以临时使用同机已有的微软雅黑，在命令前加 `bash apps/harmony/tools/with-zh-fonts.sh`。不修改全局字体设置。参见主版的测试说明。

1. 可以单独执行 `bash apps/harmony/tools/replay-server2.sh`。默认 18085，先后运行 Web 规则、桥、签名策略、数据库联调、岗位、双端并发、界面和同账对照。输出保存在 `apps/harmony/.stage/replays` 中。数据库使用容器 tmpfs，任务退出即清理。
2. 模拟器联调在根目录运行 `bash apps/harmony/tools/run-lab-wsl.sh`，前台运行并保留此终端。只使用带 `X-ERP-Fixture` 标记的临时测试服务。测试后以 Ctrl+C 关闭，清除临时数据库和这次添加的转发。
3. 在另一终端执行 `ERP_LAB_PORT=18084 make harmony-lab`。需要从模拟器验证时，使用下列命令，前两个参数为 Windows 挂载盘里的 HAP 和全新结果目录。

```sh
bash apps/harmony/tools/accept-device-wsl.sh "$HAP" "$RESULTS" apps/harmony/tests/menus.csv
```

在 `apps/harmony` 目录用 `node tests/browser.mjs staff` 单独复查七个岗位。先设置 `ERP_LAB_PORT` 为独立临时服务的端口，并把 `ERP_HARMONY_OUT` 指向全新目录。额外需要与 `parity` 相同的原 Web 构建环境。脚本为同一合成企业准备十类货单、两个仓库、收款和七个岗位，逐一打开每个岗位的首页和所有可见菜单入口。390 × 844 与 1366 × 900 分开运行，比较页面文本、表单状态、选项和带文字按钮的禁用状态。输入控件和业务文字另做逐项比较。`staff.json` 保留两侧规范化摘要、字段和按钮数量、构建文件摘要及前后账本。`browserstaff.json` 保留执行状态和汉字绘制检查。它不检查仅有图标的按钮，也不代替过账测试。 在扩展版中必须先在根目录执行 `make web`，比较使用 `apps/web/dist` 中的实际构建产物。

## 金额与文件校验

另可在独立库上执行 `node tests/browser.mjs proofs` 检查打印。使用合成企业和客户，从实际页面生成 13 个 PDF。执行 `python3 tools/check_print.py "$ERP_HARMONY_OUT" --hap "$LAB_HAP" --out "$ERP_HARMONY_OUT/checks.json"`，需要 pypdf、Pillow 和 Poppler 的 pdftoppm。检查每份文件的纸张尺寸、价格和欠款显示、长单行号、重复表头、分页、四边及空白区。纸张大小以 PDF 媒体框为准。Chromium 生成长卷不代表实体设备支持该长度。此步骤不下发任务，不产生打印记次。

在 `apps/harmony` 单独执行 `node tests/browser.mjs weak`，配合相同的浏览器变量和独立临时库复查长单读取、前台刷新和保存回执中断，结果见 `browserweak.json`。测试会刻意等待 15 秒以上。

在 `apps/harmony` 执行 `node tests/browser.mjs reconciliation`，复查实际过账后丢回执的四个界面操作。脚本等待应用给出“提交结果待核对”，另一个会话先核账，再在测试环境手动重复前三项。撤销登记不重复。该组也包含在 `replay-server2.sh` 和 `make harmony-lab` 中。

`tests/concurrent.mjs` 使用两套独立桥和一个采购岗位，验证同键收银、积分不足、超量退款、开票与重复撤销。运行 `bash apps/harmony/tools/scale-server2.sh` 另起 18086 临时实例，核对两万件商品、两万名客户和一万张销售单下的十种工作簿。使用合成资料，需 Docker 与 Python 服务依赖。脚本正常退出会关闭该次实例。

在已经生成调试资源的工程中，`tests/inspect_hap.py` 需要 HAP 和构建源，生成的 JSON 必须和 HAP 同名、仅替换扩展名。复核浏览器与设备证据时可用以下命令。两个浏览器目录来自两次独立运行，均含 `integration.json`、`roles.json`、`concurrent.json`、`browser.json`、`browserreconciliation.json`、`browserparity.json` 和 `parity.json`。需要核对模拟器结果时使用 `--device`，仅核对浏览器结果可改成 `--browser-only`。

```sh
python3 -B apps/harmony/tools/check_integration.py \
  --hap "$HAP" --lab "$SERVER2" --cross "$SECOND" \
  --device "$RESULTS" --scale "$SCALE_LOG" --out "$SUMMARY" \
  --web-dist apps/web/dist --release "$VERIFY_HAP" --render "$OFFLINE"

python3 -B apps/harmony/tools/test_records.py \
  --hap "$HAP" --lab "$SERVER2" --scale "$SCALE_LOG" \
  --device "$RESULTS" --release "$VERIFY_HAP" --render "$OFFLINE"
```

`--web-dist` 逐文件核对重建的 Web 资源。`--release` 核对演练 HAP，`--render` 复核其首屏测试、保留帧和卸载状态。没有演练证据时省略这两个参数。`test_records.py` 先确认原始记录能通过，再用临时副本验证缺少页面、岗位授权错误、回执不符、重复记账、暗屏或金额变化会被拒绝。只做浏览器复验时，省略 `--device` 和 `--render`。不能使用优化模式 `python -O`。

### 对同一张长单复查服务出错

1. 另开一套隔离服务。在 `apps/harmony` 目录的 WSL 终端执行 `LAB_EDITOR_FAULTS=1 bash tools/run-lab-wsl.sh`。此轮不同时观察待办调度。仅 `tests/lab.py` 会加载这个测试场景，常规配置不改变任何回执。
2. 在第二个终端设置 `ERP_LAB_PORT` 为同版服务的端口，把 `ERP_HARMONY_OUT` 指向空目录，执行 `node tests/browser.mjs serverAck`。先通过独立读账会话确认指定的测试订单，真实服务只对这张单的第一次成功详情查询与第一次成功编辑改回 503。对照 `browserserverAck.json` 与服务日志中 `ORDER_REPLY` 的方法、内部状态和返回状态。复查其他企业与请求不受影响可执行 `python3 -B tests/check_order_replies.py`。
3. 也可在已经安装本轮测试包的专用模拟器执行 `python3 -B tests/device_editor.py --hdc "$HDC" --target 127.0.0.1:5555 --screens --test-replies --out "$ACK_TEST"` 和 `python3 -B tests/frames.py "$ACK_TEST"`。`ERP_HARMONY_RECEIPT` 指向同一安装回执。脚本通过真实 App 打开自己新建的订单，已保存但未获成功确认时先用另一会话核对订单，才允许丢弃本机编辑态。
4. 每次使用新的企业及 500 行销售订单草稿。首行从 1 增到 6，合计从 1,500 增到 1,515 元。先经一次读取重试恢复。保存时只允许一次编辑，出现“提交结果待核对”，独立逐行回读版本 2、库存 17、应收 0，无已过账销售。此场景验证 HTTP 错误，不模拟无线信号强度。

专用模拟器若能显示长单，却不能通过 `uitest dumpLayout` 读取编辑控件，可在新测试库用同一命令加 `--visual`。只限 1316 × 2832 中文竖屏、默认字号和本测试的合成订单。启动后立即在开发机 Mac 的 `apps/harmony` 目录另起终端，使用已配置的测试机别名、Swift 工具链和带 Pillow 的 Python 运行。`ACK_TEST` 是同一个 WSL 路径，例如 `/mnt/c/Test/postcommit11d`。开发机通过 ssh 收取选定目录的十张测试图，只写回同目录的识别结果。见 `tests/watch_order.py` 和 `tests/order.swift`。系统识别只用于测试，不进入 HAP。

```sh
python3 -B tests/watch_order.py --config "$SSH_CONFIG" --server "$TEST_ALIAS" "$ACK_TEST"
```

WSL 核对截图摘要、画面、文字和位置，按实际数量 1 到 6 逐次核算行金额与合计。每次点击前再次截屏比对，找不到加号、按钮变化或画面偏移就中止。出现提交结果待核对时，仍需独立会话核账后，才会关闭提示及放弃本地编辑态。`python3 -B tests/device_order_vision.py "$ACK_TEST"` 在存有原件的电脑上复查十帧和八次点击前比对。计时包括设备操作、截图和本地识别，不能与纯控件计时直接比较。用 `python3 -B tests/check_order_images.py "$ACK_TEST"` 复验早先识别结果错配、少字段、弱识别、位置变化和画面变化等 14 种异常。不会操作模拟器。

## Release 编译演练

另用一份干净的源码，在 `apps/harmony` 目录的 Windows 命令提示符执行以下命令。仅生成编译演练包，示例配置会在运行时阻止网络访问，不能用于分发。重新执行 `node tools\prepare.mjs lab` 恢复本地测试模式。

```bat
set ERP_HARMONY_BUNDLE=com.erp2.harmony.integration.verify
set ERP_HARMONY_ORIGIN=https://erp.example.org
node tools\prepare.mjs release --compile-only
tools\windows-build.cmd release --compile-only
```

在同一个生成目录中运行 `tests/inspect_hap.py 演练包.hap --mode release --out 演练包.json`。另在 WSL 调用 `python3 tests/rehearsal.py --hdc "$HDC" --target 127.0.0.1:5555 --hap "$VERIFY_HAP" --samples 50 --out "$OFFLINE"`，要求 HAP 及同名 JSON 位于 Windows 挂载盘、输出目录不存在、未安装同名包。只安装并清理该次演练包，不能覆盖其他安装。

正式版本与同一提交的服务端一起发布。在组织控制的环境中设置登记包名和正式 HTTPS 地址，去除演练标志，按华为签名流程完成证书、授权和 profile 检验。远程下发的页面包不用于鸿蒙，升级只能换 HAP。准备好正式版资源后，在 `apps/harmony` 中执行 `python3 tests/inspect_hap.py "$SIGNED_HAP" --mode release --ship --java "$JAVA" --sign-tool "$HAP_SIGN_TOOL"`，分别传入已签名 HAP、DevEco 的 Java 和 SDK 的 `hap-sign-tool.jar`。这一步会用官方工具校验证书和对应的发行 profile。

## SDK 和演示数据

`python3 -B apps/harmony/tools/sdk-usage.py "$HARMONY_SDK"` 从所安装的华为 SDK 声明核对调用及起始 API。`python3 -B apps/harmony/tests/seed_calendar.py --through 2026-12-22` 使用分开的演示临时库复查周内、月初、年初等日期，校验授信和重复运行。只复查指定单日可追加 `--only`。

### 角色、偏好和业务边界

以下命令在 `apps/harmony` 内运行。为每组开独立临时服务，客户端环境变量 `ERP_LAB_PORT` 要与正在使用的回环端口一致。每次使用新建的空目录作为 `ERP_HARMONY_OUT`，并设置可运行 openpyxl 的 `ERP_PYTHON`。浏览器测试另需前述 Playwright 变量和中文字体。压测仅在临时库执行，不与设备验收或待办观察共用服务。

| 运行方法 | 验收对象 |
|---|---|
| `node tests/boundaries.mjs` | 7 个岗位分别尝试 13 种导出，解析允许的表格，复核越权写入、预览和另一家企业的编号，独立核账 |
| `node tests/browser.mjs layouts` | 登录、首页、更多和老板菜单的可滚动位置。8 种内容区尺寸，检查元素命中，未模拟系统键盘 |
| `node tests/browser.mjs previewRecovery` | 开单及原单退货分别保留取消前预览。格式错、超限、读取失败时旧预览和文件名清空，不发预览请求。重新选择有效文件后才允许带入 |
| `node tests/browser.mjs dynamicTerminal` | 销售员前台恢复时才获收银权限。暂停加密库替身的读取，验证读取完成后才装载偏好 |
| `node tests/browser.mjs batchReconciliation` | 商品批量调整、客户批量分配。服务成功后屏蔽回执，复核版本与手工重试 |
| `node tests/slow_exports.mjs` | 服务端单独以 `LAB_DELAY_EXPORT=1 python3 -B tests/lab.py --port 18086` 启动。核对带参数的零售与兑换表延迟 15 秒仍能读回 |
| `python3 -B -u tests/retail_scale.py --count 32` | 先用短样本核对 7 个导出及原始工作簿 |
| `python3 -B -u tests/retail_scale.py --count 20000` | 在新实例执行 80,004 次单行业务写入，逐行验证跨 731 日的工作簿和超过上限的响应。此步骤耗时较长 |

### 设备上的开票、积分与慢速保存

在安装回执与服务均匹配时，分别运行 `python3 -B -u tests/device_register.py invoice --hdc "$HDC" --target 127.0.0.1:5555 --out "$BILLS"` 和 `python3 -B -u tests/device_register.py rewards --hdc "$HDC" --target 127.0.0.1:5555 --out "$POINTS"`，逐目录再跑 `python3 tests/frames.py`。`python3 tests/device_register.py check` 只验证测试夹具。请为每次设备试验选择不存在的 Windows 挂载目录。

在普通测试服务上运行 `python3 -B -u tests/device_terminal.py --observe-reentry --hdc "$HDC" --target 127.0.0.1:5555 --out "$TERMINAL"` 和 `python3 -B tests/frames.py "$TERMINAL"`。先用老板和员工分别保存收银偏好，再把员工从管理员改为仅管理一个仓库的店长，重新启动并检查。最后分别复原设置，独立回读小票、兑换和资金。此次使用 `--observe-reentry` 额外保存未输入的登录画面。若首次重启失败，记录该次中断，脚本不再输入。仅在实测人员通过原生恢复页重新见到本应用空登录页后，才可在另一终端建立 `$TERMINAL/reentry/returned.ok` 继续另一阶段。程序还会独立核对安装批次、界面和像素。报告把手动恢复记录与直接成功分开。默认不带此参数，看到恢复页即中断。仅验证数据准备及角色变更时使用 `python3 -B tests/device_terminal.py --check`。

登录前的客服、公告和协议要另启一套 `LAB_PUBLIC_INFO=1 bash tools/run-lab-wsl.sh`，它把运营后台的公开信息填成测试内容。运行 `python3 -B -u tests/device_info.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$INFO"`：没勾选同意时不登录，协议只显示地址，勾选后能登录，应用不关不再问，重新打开后再问一次。这套服务要先勾选才能登录，不能用来跑其他设备组。

另启一套 `LAB_DELAY_EXPORT=1 bash tools/run-lab-wsl.sh`。这个模式不能和待办观察或 503 测试同开。使用同一安装，在干净登录页运行 `python3 -B -u tests/device_delayed.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$SLOW"` 与 `python3 -B tests/frames.py "$SLOW"`。服务日志仅保留两条路由与延迟毫秒数。独立取回两份系统保存的工作簿，核对摘要、单据号、客户、数量、金额和积分。

### 扫码、商品图及待办开关

保持同一安装回执和临时库。以下命令从测试机 2 的 WSL 内 `apps/harmony` 运行，`ERP_LAB_PORT` 与对应版本一致。仅使用专用、无私人照片的模拟器。`MEDIA` 与 `NOTICE` 指向 Windows 挂载盘上两个新目录。相册中只放归档根目录的 `tests/erp2-barcode.jpg`，其 SHA-256 为 `f50c7cfd3e05fa1c327ee5d6f726b0d847dcf8172aaeab211a79f0260b03c222`。

```sh
python3 -Bu tests/device_media.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$MEDIA"
python3 -B tests/frames.py "$MEDIA"
```

脚本负责建店、操作应用和读账。前两次等待时，在系统扫码界面分别从图库选用同一张合成二维码。第三次在系统照片选择器中选用该图片。每次仅在返回应用后，在第二个终端依次执行 `touch "$MEDIA/first.ok"`、`touch "$MEDIA/second.ok"`、`touch "$MEDIA/picked.ok"`。标记只用于同步。每次盘点数量由界面核对，草稿、库存、打印次数和商品图片均由独立会话验证。图片回读比较 961 个黑白采样点，允许重新编码。不能据此判定摄像头对焦与低照度表现。

观察待办时，启动临时服务前设置 `LAB_OBSERVE_REMINDERS=1`，把其输出保存至 `SERVICE_LOG`。按表逐步执行，保持原账号与企业。此检查不调用调度命令。

| 顺序 | 执行方式 |
|---|---|
| 准备 | `python3 -Bu tests/device_notice.py start "$NOTICE" "$HDC" 127.0.0.1:5555`，在演示企业定位提醒开关 |
| 监听 | 在第二个终端执行 `node tests/notice_probe.mjs arm "$NOTICE/receipt.json" "$SERVICE_LOG"`，等到 ARMED |
| 操作 | 将第一步的 `start` 换为 `click`，在模拟器确认通知权限，再以 `background` 回桌面。核对草稿计数确实加一 |
| 观察 | 记录系统通知中心和只读查询的时刻。如有对应通知则点击回到应用。以 `return` 检查开关。单次查询或开关有效不能证明自然送达 |
| 收尾 | `node tests/notice_probe.mjs retire "$NOTICE/receipt.json"` 仅作废本轮标记的草稿，复查原计数。再以 `disable` 关闭提醒并退出。运行 `python3 -B tests/frames.py "$NOTICE"` 校验应用截图 |

### 设备能力受限时的回归

在同一台无锁屏密码、缺少系统相机且没有配对打印机的验收模拟器，使用同一组环境变量和新的 `LIMIT_CASE` 目录，执行 `python3 -Bu tests/device_limits.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$LIMIT_CASE"`。只操作新建的合成企业。脚本检查保持登录前的确认、未满足条件的提示及拍照失败后仍能选图。只测试取消打印，无需同意系统条款或连接外设。

1. 系统打印面板出现后选择取消，返回 ERP，执行 `touch "$LIMIT_CASE/cancelled.ok"`。脚本如仍在等待会点停止，并查询草稿。
2. 看到提示切换纸型后，在预览中选择小票 58 毫米，执行 `touch "$LIMIT_CASE/slip.ok"`。只检查蓝牙不可用的路径。若有申请蓝牙权限的弹窗，选不允许，不接触真实设备。
3. 自动退出后用 `python3 -B tests/frames.py "$LIMIT_CASE"` 校验。`ledger.json` 包含独立账号会话对销售订单、打印次数、图片和库存的五次回读。

在导入表格和拍照时，弹层外的错误提示有时只出现在图像中。若脚本输出 `WAIT inspect`，请读同目录的指定 JPEG，只将能辨认的实际提示原文抄入指定的 .txt 再继续。脚本核对文字、提示颜色和图像摘要。缺图、内容不符及等待超时都不通过。这个步骤需要阅图，不能用脚本里的预期文字直接填空。

### 断网重连及升级中途退出

在测试机 2 的 WSL 进入 `apps/harmony`，保留同一安装回执。此项自行启动及关闭一个全新的隔离服务。先停掉上一轮的本地服务与专用转发。`UPDATE_CASE` 是 Windows 挂载盘上不存在的目录，`ERP_HARMONY_RECEIPT` 指向验收批次的 `install.json`。

```sh
python3 -Bu tests/device_update.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$UPDATE_CASE"
python3 -B tests/frames.py "$UPDATE_CASE"
```

可选 `--pause-after-signout`。两次清理分别显示“已在本机退出登录”且截图可见后，按系统 Home 键并等五秒，再强停进程冷启。默认清理后直接强停冷启。两种方式都必须看到三次真实冷启、两次 426 和最后两个退出响应。发现画面异常时当次终止，保留原记录，不在黑块上点击。

先在没有端口转发时冷启，再点击重连。用新建的合成企业录入一行未保存的其他入库单，退到后台后把临时服务最低版本提高到 1.1.0。回到前台检查身份请求的 426 与退出响应。再强停冷启，验证服务检查的 426 和本机清理提示。恢复版本后重新登录，确认未保存的明细不再出现，独立会话核对仍为 17 箱且只有期初单。只在本次服务进程内切换配置，未更改实际服务器配置或覆盖安装应用。冷启阶段无有效的保持登录凭据，这项留给有锁屏密码的签名真机。

仅复跑临时服务、无需启动模拟器时，可用 `python3 -B tests/check_rollout.py --port 18123 --out "$EMPTY_PATH"`。端口应在本地空闲，输出路径不存在。常规服务不要设置 `LAB_ACCEPT_UPGRADE`。验收脚本在独立进程创建并移除自己的临时目录。记录筛选后的状态码、操作阶段和库存，不保存口令和授权头。

### 从系统文件选择器导入

在测试机 2 的 WSL 进入 `apps/harmony`，按当前调试包设置 `ERP_LAB_PORT`、`ERP_HARMONY_RECEIPT` 与 `HDC`。仅使用测试专用手机模拟器、未登录界面和新建临时数据库，结果目录位于 Windows 挂载盘且事先不存在。

```bash
python3 -B tests/check_import.py -v
python3 -B tests/check_import.py --fixture
python3 -B -u tests/device_import.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$IMPORT_DIR"
python3 -B tests/frames.py "$IMPORT_DIR"
```

前两步为选择规则单测和临时 API 验证，最后两步才经过已安装的 HAP。脚本在 Download 暂存随机命名的测试表，逐步核对目录、文件名和摘要。仅移除本轮创建且内容未变的夹具，不按“最近”列表位置选取文件。选择器布局与语言不符时会停止。依次核对取消、5,001 行拒绝和 5,000 行导入，再由另一个登录会话导出，逐行核对商品编号、名称、基本单位和等号开头的长备注。

### 在模拟器保存大工作簿

在 Windows 挂载目录写入全新结果。先执行前述安装及设备组，保持同一个 HAP 和临时服务，确认模拟器无待保存内容、无其他操作者。`ERP_HARMONY_RECEIPT` 指向本次 `install.json`。在 WSL 的 `apps/harmony` 下执行：

```bash
python3 -B tests/check_export.py -v
python3 -B -u tests/device_export.py --hdc "$HDC" --target 127.0.0.1:5555 --out "$NEW_EXPORT"
python3 -B tests/frames.py "$NEW_EXPORT"
```

脚本创建一次性账号，导入 4 批各 5,000 个商品并核对 API 工作簿。登录后只在测试机 2 的专用手机模拟器上确认本次生成的文件，要求 Download 目录、唯一文件名与明确的保存控件。文件对话框有变动时先人工复查。导出到系统后核对设备与回读文件摘要、20,000 个商品和长备注。另计算主进程与 ArkWeb 渲染进程的 PSS 总量。该脚本不会删除下载目录中的文件。

## 后台观察

在 `apps/harmony` 下执行。在需要核验自然调度时，单独运行 `LAB_OBSERVE_REMINDERS=1 bash tools/run-lab-wsl.sh` 并把日志留在测试机。另一个终端将 `ERP_LAB_PORT` 指向该临时服务，先登录演示企业，进入提醒开关。确保本库没有其他操作。在打开提醒之前运行 `node tests/notice_probe.mjs arm "$NEW_RECEIPT" "$SERVICE_LOG"`，看到 ARMED 后操作开关。脚本只等下一次成功的前台计数读取，最多 120 秒。随后新建一笔带专属标识的未审核入库草稿。脚本不会调用设备接口、系统调度或通知命令。

只有在草稿创建后观察到独立的 `REMINDER_CHECK restricted 200`、系统显示通用通知并能正常点回应用，才可记录本次自然送达。完成后运行 `node tests/notice_probe.mjs retire "$NEW_RECEIPT"` 验证并作废这张草稿，关闭应用内的提醒及退出。不要把 `check` 自检当成自然送达。自检只用临时服务验证计数和清理。

## 账务与升级

`tests/upgrade.py` 只对临时数据库生效。运行 `python apps/harmony/tests/upgrade.py "$OLD_SERVER"`，其中旧源码目录取自可信快照的 `apps/server`。按完整文件名比较脚本内容和应执行的增量。两个分支已各自执行过平台库的 `0003_bundles.sql` 和 `0003_reminder.sql`，因此保留各自的名称。升级时只补缺少的脚本，验证旧会话、数量和余额，再回退服务程序并再次升级。不要在真实集群运行联调脚本。

所有签名证书、正式域名、真机能力、外设和发行授权均需在对应环境另验。此副本没有嵌入构建账号、证书、私钥、依赖缓存或第三方安装包。
