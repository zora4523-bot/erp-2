import Foundation
import UIKit
import Capacitor

/// PrintPlugin 行为与安全边界验证（纯合成数据，不唤起真实打印界面、不搜索外设、不改动系统）。
public enum PrintChecks {
    private struct CheckError: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    private final class OutcomeLog: @unchecked Sendable {
        var items: [PrintSupport.Outcome] = []
        func append(_ outcome: PrintSupport.Outcome) { items.append(outcome) }
    }

    private final class QueuedDispatcher: @unchecked Sendable {
        var onTarget = false
        private var pending: [@Sendable () -> Void] = []

        var pendingCount: Int { pending.count }

        var dispatcher: PrintSupport.Dispatcher {
            PrintSupport.Dispatcher(
                isOnTargetQueue: { [weak self] in self?.onTarget ?? false },
                schedule: { [weak self] work in self?.pending.append(work) }
            )
        }

        func flush() {
            while !pending.isEmpty {
                let batch = pending
                pending.removeAll()
                let previous = onTarget
                onTarget = true
                for work in batch {
                    work()
                }
                onTarget = previous
            }
        }
    }

    private final class FakeDriver: @unchecked Sendable {
        struct Record {
            let jobName: String
            let presentation: PrintSupport.Presentation
            let completion: @Sendable (Bool, Error?) -> Void
        }

        var available = true
        var nextPresented = true
        var syncResult: (Bool, Error?)?
        var records: [Record] = []
        var cleanups: [Bool] = []

        var driver: PrintSupport.Driver {
            PrintSupport.Driver(
                isPrintingAvailable: { [weak self] in self?.available ?? false },
                present: { [weak self] jobName, presentation, completion in
                    guard let self else {
                        return PrintSupport.PresentationResult(presented: false, cleanup: { _ in })
                    }
                    self.records.append(Record(jobName: jobName, presentation: presentation, completion: completion))
                    if let sync = self.syncResult {
                        self.syncResult = nil
                        completion(sync.0, sync.1)
                    }
                    let presented = self.nextPresented
                    return PrintSupport.PresentationResult(presented: presented) { [weak self] dismiss in
                        self?.cleanups.append(dismiss)
                    }
                }
            )
        }
    }

    private static let appOrigin = URL(string: "capacitor://localhost")!
    private static let errorPage = URL(string: "capacitor://localhost/webview-error.html")!

    private static func makeSnapshot(
        url: URL? = URL(string: "capacitor://localhost/print/doc/1001"),
        allowedOrigins: [URL] = [appOrigin],
        errorURL: URL? = errorPage,
        title: String? = "销售单 XS20260001",
        isLoading: Bool = false,
        hasWindow: Bool = true,
        idiom: UIUserInterfaceIdiom = .phone,
        bounds: CGRect = CGRect(x: 0, y: 0, width: 390, height: 844),
        safeArea: CGRect = CGRect(x: 0, y: 59, width: 390, height: 751)
    ) -> PrintSupport.PageSnapshot {
        PrintSupport.PageSnapshot(
            url: url,
            allowedOrigins: allowedOrigins,
            errorURL: errorURL,
            title: title,
            isLoading: isLoading,
            hasWindow: hasWindow,
            idiom: idiom,
            hostBounds: bounds,
            hostSafeArea: safeArea
        )
    }

    private static func expect(_ condition: @autoclosure () -> Bool, _ message: String) throws {
        if !condition() {
            throw CheckError(message)
        }
    }

    private static func expectFailure(_ log: OutcomeLog, contains fragment: String, _ label: String) throws {
        try expect(log.items.count == 1, "\(label)：应只回调一次，实际 \(log.items.count)")
        guard case .failure(let message) = log.items[0] else {
            throw CheckError("\(label)：应返回中文错误，实际 \(log.items[0])")
        }
        try expect(message.contains(fragment), "\(label)：错误信息「\(message)」缺少「\(fragment)」")
    }

    public static func run() throws {
        try checkPluginMetadata()
        try checkSuccessAndSequentialPrint()
        try checkCancelAndUserCancelledError()
        try checkSystemFailuresAndErrorPrecedence()
        try checkUnsupportedAndMissingPage()
        try checkPresentFailureNoHang()
        try checkDuplicateInitiation()
        try checkDuplicateCallbackAndSessionIsolation()
        try checkMainThreadDispatch()
        try checkReleaseWhileActive()
        try checkSecurityBoundaries()
        try checkPhoneAndPadPresentation()
    }

    private static func checkPluginMetadata() throws {
        let plugin = PrintPlugin()
        try expect(plugin.identifier == "PrintPlugin", "插件 identifier 应为 PrintPlugin")
        try expect(plugin.jsName == "ErpPrint", "插件 jsName 应为 ErpPrint")
        try expect(plugin.pluginMethods.count == 1, "插件应只暴露一个 print 方法")
        let method = plugin.pluginMethods[0]
        try expect(method.name == "print", "方法名应为 print")
        try expect(method.returnType == CAPPluginReturnPromise, "print 返回类型应为 Promise")
        try expect(plugin.responds(to: NSSelectorFromString("print:")), "PrintPlugin 应响应 print: selector")
    }

    private static func checkSuccessAndSequentialPrint() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let first = OutcomeLog()
        coordinator.start(
            options: [:],
            resolve: { .ready(makeSnapshot(), fake.driver) },
            reply: { first.append($0) }
        )
        queue.flush()

        try expect(fake.records.count == 1, "成功路径应发起一次打印呈现")
        try expect(fake.records[0].jobName == "销售单 XS20260001", "任务名应取自业务页标题")
        try expect(fake.records[0].presentation == .sheet, "iPhone 应使用 sheet 呈现")
        try expect(first.items.isEmpty, "仅弹出打印面板时不应提前返回 submitted:true")
        try expect(coordinator.isActive, "打印进行中应保持 active 状态")

        queue.onTarget = true
        fake.records[0].completion(true, nil)
        queue.onTarget = false

        try expect(first.items == [.submitted(true)], "系统 completion 成功才应返回 submitted:true")
        try expect(fake.cleanups == [false], "结束后应清理打印控制器，不触发强行 dismiss")
        try expect(!coordinator.isActive, "完成后应释放活动状态")

        // 随后打印对账单应正常发起
        let second = OutcomeLog()
        let statement = makeSnapshot(
            url: URL(string: "capacitor://localhost/print/statement/2002?since=2026-12-01&until=2026-12-21"),
            title: "示例客户 对账单"
        )
        coordinator.start(
            options: nil,
            resolve: { .ready(statement, fake.driver) },
            reply: { second.append($0) }
        )
        queue.flush()
        try expect(fake.records.count == 2, "上一次完成后应允许再次打印对账单")
        try expect(fake.records[1].jobName == "示例客户 对账单", "对账单任务名应保留标题")

        queue.onTarget = true
        fake.records[1].completion(true, nil)
        queue.onTarget = false
        try expect(second.items == [.submitted(true)], "对账单打印完成应返回 submitted:true")
    }

    private static func checkCancelAndUserCancelledError() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let canceled = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { canceled.append($0) })
        queue.flush()

        queue.onTarget = true
        fake.records[0].completion(false, nil)
        queue.onTarget = false

        try expect(canceled.items == [.submitted(false)], "用户取消应返回 submitted:false")
        try expect(!coordinator.isActive, "取消后应恢复空闲")
        try expect(fake.cleanups == [false], "取消后应清理 formatter")

        let cocoaCanceled = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { cocoaCanceled.append($0) })
        queue.flush()

        queue.onTarget = true
        fake.records[1].completion(false, NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError))
        queue.onTarget = false

        try expect(cocoaCanceled.items == [.submitted(false)], "系统 NSUserCancelledError 应视为取消返回 submitted:false")
    }

    private static func checkSystemFailuresAndErrorPrecedence() throws {
        let cases: [(Int, String)] = [
            (UIPrintError.notAvailable.rawValue, "暂不支持打印"),
            (UIPrintError.noContent.rawValue, "没有可打印的内容"),
            (UIPrintError.unknownImageFormat.rawValue, "格式不受支持"),
            (UIPrintError.jobFailed.rawValue, "打印任务失败"),
        ]
        for (code, expectedText) in cases {
            let queue = QueuedDispatcher()
            let fake = FakeDriver()
            let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)
            let outcomes = OutcomeLog()
            coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { outcomes.append($0) })
            queue.flush()

            queue.onTarget = true
            fake.records[0].completion(false, NSError(domain: UIPrintErrorDomain, code: code))
            queue.onTarget = false

            try expectFailure(outcomes, contains: expectedText, "UIPrintError(\(code))")
            try expect(!coordinator.isActive, "失败后应释放活动状态")
        }

        // 即使 completed 为 true，只要 error 非空（且非取消）也绝不能返回 submitted:true
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)
        let outcomes = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { outcomes.append($0) })
        queue.flush()

        queue.onTarget = true
        fake.records[0].completion(true, NSError(domain: "TestPrintError", code: 99))
        queue.onTarget = false
        try expectFailure(outcomes, contains: "打印失败", "error 非空优先于 completed")
    }

    private static func checkUnsupportedAndMissingPage() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        fake.available = false
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let unsupported = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { unsupported.append($0) })
        queue.flush()
        try expectFailure(unsupported, contains: "不支持打印", "设备不支持打印")
        try expect(fake.records.isEmpty, "不支持打印时不应调用 present")

        let missing = OutcomeLog()
        coordinator.start(options: [:], resolve: { .unavailable("当前页面不可用，无法打印") }, reply: { missing.append($0) })
        queue.flush()
        try expectFailure(missing, contains: "不可用", "WebView 缺失")
    }

    private static func checkPresentFailureNoHang() throws {
        // 场景 A：present 返回 false 且系统未调用 completion，不能挂起
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        fake.nextPresented = false
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let outcomes = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { outcomes.append($0) })
        queue.flush()

        try expectFailure(outcomes, contains: "无法打开系统打印界面", "present 返回 false 无回调")
        try expect(!coordinator.isActive, "present 失败后不能卡在 active")
        try expect(fake.cleanups == [false], "present 失败后应清理控制器")

        // 事后若系统迟到触发 completion，必须忽略
        queue.onTarget = true
        fake.records[0].completion(false, nil)
        queue.onTarget = false
        try expect(outcomes.items.count == 1, "迟到 completion 不应重复回调")

        // 场景 B：present 内部同步触发 completion 后再返回 false，应保留原错误且只回调一次
        fake.nextPresented = false
        fake.syncResult = (false, NSError(domain: UIPrintErrorDomain, code: UIPrintError.notAvailable.rawValue))
        let syncOutcomes = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { syncOutcomes.append($0) })
        queue.flush()

        try expectFailure(syncOutcomes, contains: "暂不支持打印", "present 同步回调后返回 false")
        try expect(fake.cleanups.count == 2, "同步回调路径也必须执行一次清理")
        try expect(!coordinator.isActive, "同步回调结束后应为空闲")
    }

    private static func checkDuplicateInitiation() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let first = OutcomeLog()
        let second = OutcomeLog()

        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { first.append($0) })
        queue.flush()

        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { second.append($0) })
        queue.flush()

        try expectFailure(second, contains: "正在打印", "打印进行中再次发起应拒绝")
        try expect(fake.records.count == 1, "重复发起不应再次调用 present")
        try expect(first.items.isEmpty, "首个任务不应被重复调用打断")

        queue.onTarget = true
        fake.records[0].completion(true, nil)
        queue.onTarget = false
        try expect(first.items == [.submitted(true)], "首个任务完成后应正常返回 submitted:true")
    }

    private static func checkDuplicateCallbackAndSessionIsolation() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let first = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { first.append($0) })
        queue.flush()

        queue.onTarget = true
        fake.records[0].completion(true, nil)
        queue.onTarget = false
        try expect(first.items == [.submitted(true)], "第一次回调应返回 submitted:true")

        // 立刻发起第二次打印，再模拟第一次的重复回调到达
        let second = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { second.append($0) })
        queue.flush()
        try expect(coordinator.isActive, "第二次打印应处于 active")

        queue.onTarget = true
        fake.records[0].completion(false, nil)
        fake.records[0].completion(false, NSError(domain: UIPrintErrorDomain, code: UIPrintError.jobFailed.rawValue))
        queue.onTarget = false

        try expect(first.items.count == 1, "第一次的重复回调不能重复触发 reply")
        try expect(second.items.isEmpty, "旧会话的迟到回调不能影响新会话")
        try expect(coordinator.isActive, "旧会话的迟到回调不能清空新会话状态")

        queue.onTarget = true
        fake.records[1].completion(false, nil)
        queue.onTarget = false
        try expect(second.items == [.submitted(false)], "第二次打印取消应返回 submitted:false")
        try expect(!coordinator.isActive, "第二次结束后应为空闲")
    }

    private static func checkMainThreadDispatch() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let first = OutcomeLog()
        let second = OutcomeLog()
        // 模拟后台线程同时发起两次调用
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { first.append($0) })
        coordinator.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { second.append($0) })

        try expect(fake.records.isEmpty, "未切到主队列前不应访问视图或发起打印")
        try expect(queue.pendingCount == 2, "两次调用均应排入主队列")

        queue.flush()
        try expect(fake.records.count == 1, "串行主队列执行后应只发起一次打印")
        try expectFailure(second, contains: "正在打印", "排队中的第二次并发调用应拒绝")

        // 模拟 completion 从非主线程返回，应自动切回主队列再结算
        queue.onTarget = false
        fake.records[0].completion(true, nil)
        try expect(first.items.isEmpty, "非主线程 completion 应先排入主队列")
        try expect(queue.pendingCount == 1, "应产生一条主队列结算任务")
        queue.flush()
        try expect(first.items == [.submitted(true)], "主队列执行后应返回 submitted:true")
    }

    private static func checkReleaseWhileActive() throws {
        // 场景 A：面板打开期间协调器释放，应解挂为 submitted:false 并请求 dismiss 清理
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        var coordinator: PrintSupport.Coordinator? = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        let outcomes = OutcomeLog()
        coordinator?.start(options: [:], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { outcomes.append($0) })
        queue.flush()
        try expect(fake.records.count == 1, "应已发起打印")

        queue.onTarget = false
        coordinator = nil
        try expect(outcomes.items == [.submitted(false)], "释放时应以 submitted:false 结束挂起调用")
        try expect(fake.cleanups.isEmpty && queue.pendingCount == 1, "非主线程释放应把 UIKit 清理切到主队列")
        queue.flush()
        try expect(fake.cleanups == [true], "主队列清理应执行 dismiss=true")

        // 释放后若系统仍调用 completion，不应崩溃或重复回调
        fake.records[0].completion(true, nil)
        queue.flush()
        try expect(outcomes.items.count == 1, "释放后的迟到回调不得重复触发")

        // 场景 B：调用尚未在主队列执行前即释放，也不得挂起
        let queue2 = QueuedDispatcher()
        let fake2 = FakeDriver()
        var pendingOnly: PrintSupport.Coordinator? = PrintSupport.Coordinator(dispatcher: queue2.dispatcher)
        let pendingOutcomes = OutcomeLog()
        pendingOnly?.start(options: [:], resolve: { .ready(makeSnapshot(), fake2.driver) }, reply: { pendingOutcomes.append($0) })
        pendingOnly = nil
        queue2.flush()
        try expect(pendingOutcomes.items == [.submitted(false)], "主队列尚未执行即释放时也应返回 submitted:false")
        try expect(fake2.records.isEmpty, "释放后不应再唤起打印")
    }

    private static func checkSecurityBoundaries() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        // 拒绝外部 URL / HTML / 原始内容参数
        let forbiddenOptions: [[String: Any]] = [
            ["url": "https://example.invalid/doc.pdf"],
            ["URL": "https://example.invalid/doc.pdf"],
            ["uri": "file:///etc/hosts"],
            ["src": "https://example.invalid/raw.html"],
            ["html": "<h1>伪造单据</h1>"],
            ["HTML": "<script>alert(1)</script>"],
            ["markup": "<p>raw</p>"],
            ["content": "arbitrary"],
            ["file": "invoice.pdf"],
            ["filePath": "/tmp/a.pdf"],
            ["pdf": "JVBERi0="],
            ["data": "JVBERi0="],
            ["items": ["https://example.invalid/1.png"]],
            ["baseURL": "https://example.invalid"],
            ["source": "external"],
        ]
        for options in forbiddenOptions {
            let outcomes = OutcomeLog()
            coordinator.start(options: options, resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { outcomes.append($0) })
            queue.flush()
            try expectFailure(outcomes, contains: "仅支持打印当前业务页面", "拒绝外部参数 \(options.keys.joined(separator: ","))")
        }
        try expect(fake.records.isEmpty, "被拒绝的外部参数绝不能调用 present")

        // NSNull 值不应误拒
        let nullOptionOutcomes = OutcomeLog()
        coordinator.start(options: ["url": NSNull()], resolve: { .ready(makeSnapshot(), fake.driver) }, reply: { nullOptionOutcomes.append($0) })
        queue.flush()
        try expect(fake.records.count == 1, "空值 url:NSNull 不应阻断正常当前页打印")
        queue.onTarget = true
        fake.records[0].completion(false, nil)
        queue.onTarget = false

        // 拒绝非业务来源 URL、加载错误页、未加载完、未挂载窗口
        let badSnapshots: [(PrintSupport.PageSnapshot, String, String)] = [
            (makeSnapshot(url: nil), "尚未加载完成", "空 URL"),
            (makeSnapshot(url: URL(string: "https://example.invalid/print/doc/1")), "不允许打印外部页面", "外部 HTTPS"),
            (makeSnapshot(url: URL(string: "http://localhost:9999/print/doc/1")), "不允许打印外部页面", "不同端口与协议"),
            (makeSnapshot(url: URL(string: "about:blank")), "不允许打印外部页面", "about:blank"),
            (makeSnapshot(url: URL(string: "file:///var/mobile/doc.html")), "不允许打印外部页面", "file URL"),
            (makeSnapshot(url: URL(string: "data:text/html,%3Ch1%3Efake%3C/h1%3E")), "不允许打印外部页面", "data URL"),
            (makeSnapshot(url: URL(string: "capacitor://user:pass@localhost/print/doc/1")), "不允许打印外部页面", "带凭据 URL"),
            (makeSnapshot(url: errorPage), "加载失败", "Capacitor 错误页"),
            (makeSnapshot(isLoading: true), "正在加载", "页面仍在加载"),
            (makeSnapshot(hasWindow: false), "尚未显示", "视图未挂载窗口"),
        ]
        for (snapshot, expectedFragment, label) in badSnapshots {
            let outcomes = OutcomeLog()
            coordinator.start(options: [:], resolve: { .ready(snapshot, fake.driver) }, reply: { outcomes.append($0) })
            queue.flush()
            try expectFailure(outcomes, contains: expectedFragment, label)
        }
        try expect(fake.records.count == 1, "不受信页面绝不能调用 present")

        // 校验默认端口归一化（https:443 与 https 默认端口视为同源）
        let httpsOrigin = URL(string: "https://erp.example.test")!
        let httpsPage = URL(string: "https://erp.example.test:443/print/doc/88")
        try expect(
            PrintSupport.Policy.validatePageURL(httpsPage, allowedOrigins: [httpsOrigin], errorURL: nil) == nil,
            "显式默认端口 443 应与同源 https 匹配"
        )
        let wrongPort = URL(string: "https://erp.example.test:8443/print/doc/88")
        try expect(
            PrintSupport.Policy.validatePageURL(wrongPort, allowedOrigins: [httpsOrigin], errorURL: nil) != nil,
            "不同端口 8443 应被拒绝"
        )
    }

    private static func checkPhoneAndPadPresentation() throws {
        let queue = QueuedDispatcher()
        let fake = FakeDriver()
        let coordinator = PrintSupport.Coordinator(dispatcher: queue.dispatcher)

        // iPad 正常安全区：应使用 popover 且锚点严格落在安全区与视图范围内
        let padBounds = CGRect(x: 0, y: 0, width: 1024, height: 768)
        let padSafe = CGRect(x: 0, y: 24, width: 1024, height: 724)
        let padSnapshot = makeSnapshot(
            title: "  销售单\nXS20260009  ",
            idiom: .pad,
            bounds: padBounds,
            safeArea: padSafe
        )
        let outcomes = OutcomeLog()
        coordinator.start(options: [:], resolve: { .ready(padSnapshot, fake.driver) }, reply: { outcomes.append($0) })
        queue.flush()

        try expect(fake.records.count == 1, "iPad 应成功发起呈现")
        try expect(fake.records[0].jobName == "销售单 XS20260009", "任务名应清理换行与多余空白")
        guard case .popover(let anchor) = fake.records[0].presentation else {
            throw CheckError("iPad 必须使用 popover 锚点呈现")
        }
        try expect(!anchor.isEmpty && !anchor.isNull && !anchor.isInfinite, "iPad 锚点必须非空且有限")
        try expect(padBounds.contains(anchor) && padSafe.contains(anchor), "iPad 锚点应位于安全区与视图内")

        queue.onTarget = true
        fake.records[0].completion(false, nil)
        queue.onTarget = false

        // iPad 空安全区回退到 bounds；空 bounds 回退到 1x1 有效矩形
        let fallbackAnchor = PrintSupport.Policy.popoverAnchor(bounds: CGRect(x: 0, y: 0, width: 500, height: 600), safeArea: .zero)
        try expect(CGRect(x: 0, y: 0, width: 500, height: 600).contains(fallbackAnchor) && !fallbackAnchor.isEmpty, "空安全区应回退到 bounds 中心")

        let zeroAnchor = PrintSupport.Policy.popoverAnchor(bounds: .zero, safeArea: .zero)
        try expect(zeroAnchor == CGRect(x: 0, y: 0, width: 1, height: 1), "空 bounds 应回退到安全 1x1 矩形")

        // iPhone 使用 sheet
        try expect(
            PrintSupport.Policy.presentation(idiom: .phone, bounds: padBounds, safeArea: padSafe) == .sheet,
            "iPhone 应选择 sheet"
        )

        // 标题清洗边界：空白回退默认名，超长截断
        try expect(PrintSupport.Policy.sanitizeJobName(nil) == PrintSupport.Policy.defaultJobName, "nil 标题应回退默认任务名")
        try expect(PrintSupport.Policy.sanitizeJobName("   \n\t ") == PrintSupport.Policy.defaultJobName, "纯空白标题应回退默认任务名")
        let longTitle = String(repeating: "单", count: 200)
        try expect(PrintSupport.Policy.sanitizeJobName(longTitle).count <= 120, "超长标题应截断")
    }
}
