import UIKit
import WebKit
import Capacitor

/// 系统打印内部支撑：规则校验、主队列状态机与 UIPrintInteractionController 适配。
/// 将策略与调度抽离在插件外，方便在不唤起系统弹窗、不扫描外设的检查程序中直接验证。
enum PrintSupport {
    enum Outcome: Equatable, Sendable {
        case submitted(Bool)
        case failure(String)
    }

    enum Presentation: Equatable, Sendable {
        case sheet
        case popover(CGRect)
    }

    struct PageSnapshot: Sendable {
        let url: URL?
        let allowedOrigins: [URL]
        let errorURL: URL?
        let title: String?
        let isLoading: Bool
        let hasWindow: Bool
        let idiom: UIUserInterfaceIdiom
        let hostBounds: CGRect
        let hostSafeArea: CGRect
    }

    struct PresentationResult: Sendable {
        let presented: Bool
        let cleanup: @Sendable (_ dismiss: Bool) -> Void
    }

    struct Driver: Sendable {
        var isPrintingAvailable: @Sendable () -> Bool
        var present: @Sendable (
            _ jobName: String,
            _ presentation: Presentation,
            _ completion: @escaping @Sendable (_ completed: Bool, _ error: Error?) -> Void
        ) -> PresentationResult
    }

    enum TargetResult: Sendable {
        case ready(PageSnapshot, Driver)
        case unavailable(String)
    }

    struct Dispatcher: Sendable {
        var isOnTargetQueue: @Sendable () -> Bool
        var schedule: @Sendable (@escaping @Sendable () -> Void) -> Void

        func runOnTargetQueue(_ work: @escaping @Sendable () -> Void) {
            if isOnTargetQueue() {
                work()
            } else {
                schedule(work)
            }
        }

        static let main = Dispatcher(
            isOnTargetQueue: { Thread.isMainThread },
            schedule: { DispatchQueue.main.async(execute: $0) }
        )
    }

    enum Policy {
        static let defaultJobName = "进销存单据"

        private static let disallowedOptionKeys: Set<String> = [
            "url", "uri", "src", "html", "markup", "content", "file", "filepath", "pdf", "data", "items", "baseurl", "source",
        ]
        private static let disallowedSchemes: Set<String> = ["about", "file", "data", "javascript", "blob"]

        static func validateOptions(_ options: [AnyHashable: Any]?) -> String? {
            guard let options, !options.isEmpty else { return nil }
            for (rawKey, value) in options {
                guard let key = rawKey as? String, !(value is NSNull) else { continue }
                if disallowedOptionKeys.contains(key.lowercased()) {
                    return "仅支持打印当前业务页面，不支持打印外部地址或网页内容"
                }
            }
            return nil
        }

        static func validatePageURL(_ url: URL?, allowedOrigins: [URL], errorURL: URL?) -> String? {
            guard let url else { return "当前页面尚未加载完成，无法打印" }
            guard let scheme = url.scheme?.lowercased(), !scheme.isEmpty,
                  !disallowedSchemes.contains(scheme),
                  url.user == nil, url.password == nil,
                  allowedOrigins.contains(where: { sameOrigin(url, $0) }) else {
                return "仅支持打印当前业务页面，不允许打印外部页面"
            }
            if let errorURL,
               sameOrigin(url, errorURL),
               url.standardized.path.lowercased() == errorURL.standardized.path.lowercased() {
                return "当前页面加载失败，无法打印"
            }
            return nil
        }

        static func sanitizeJobName(_ rawTitle: String?) -> String {
            guard let rawTitle else { return defaultJobName }
            var scalars = String.UnicodeScalarView()
            scalars.reserveCapacity(rawTitle.unicodeScalars.count)
            for scalar in rawTitle.unicodeScalars {
                if CharacterSet.controlCharacters.contains(scalar) || CharacterSet.newlines.contains(scalar) {
                    scalars.append(" ")
                } else {
                    scalars.append(scalar)
                }
            }
            let cleaned = String(scalars)
                .components(separatedBy: .whitespacesAndNewlines)
                .filter { !$0.isEmpty }
                .joined(separator: " ")
            guard !cleaned.isEmpty else { return defaultJobName }
            return cleaned.count > 120 ? String(cleaned.prefix(120)) : cleaned
        }

        static func presentation(idiom: UIUserInterfaceIdiom, bounds: CGRect, safeArea: CGRect) -> Presentation {
            (idiom == .pad || idiom == .mac) ? .popover(popoverAnchor(bounds: bounds, safeArea: safeArea)) : .sheet
        }

        static func popoverAnchor(bounds: CGRect, safeArea: CGRect) -> CGRect {
            guard isFiniteRect(bounds), bounds.width > 0, bounds.height > 0 else {
                return CGRect(x: 0, y: 0, width: 1, height: 1)
            }
            let region: CGRect
            if isFiniteRect(safeArea), safeArea.width > 0, safeArea.height > 0 {
                let clipped = bounds.intersection(safeArea)
                region = (!clipped.isNull && clipped.width > 0 && clipped.height > 0) ? clipped : bounds
            } else {
                region = bounds
            }
            let width = min(1, region.width)
            let height = min(1, region.height)
            let x = min(max(region.midX - width / 2, region.minX), region.maxX - width)
            let y = min(max(region.midY - height / 2, region.minY), region.maxY - height)
            return CGRect(x: x, y: y, width: width, height: height)
        }

        static func outcome(completed: Bool, error: Error?) -> Outcome {
            guard let error else { return .submitted(completed) }
            let nsError = error as NSError
            if nsError.domain == NSCocoaErrorDomain && nsError.code == NSUserCancelledError {
                return .submitted(false)
            }
            return .failure(errorMessage(for: nsError))
        }

        static func errorMessage(for error: Error) -> String {
            let nsError = error as NSError
            guard nsError.domain == UIPrintErrorDomain else {
                return "打印失败，请检查打印机后重试"
            }
            switch nsError.code {
            case UIPrintError.notAvailable.rawValue:
                return "当前设备暂不支持打印"
            case UIPrintError.noContent.rawValue:
                return "当前页面没有可打印的内容"
            case UIPrintError.unknownImageFormat.rawValue:
                return "当前打印内容格式不受支持"
            case UIPrintError.jobFailed.rawValue:
                return "系统打印任务失败，请检查打印机后重试"
            default:
                return "打印失败，请检查打印机后重试"
            }
        }

        private static func effectivePort(_ port: Int?, scheme: String?) -> Int? {
            if let port, port != 0 { return port }
            switch scheme?.lowercased() {
            case "http": return 80
            case "https": return 443
            default: return nil
            }
        }

        private static func sameOrigin(_ lhs: URL, _ rhs: URL) -> Bool {
            guard let lScheme = lhs.scheme?.lowercased(), !lScheme.isEmpty,
                  let rScheme = rhs.scheme?.lowercased(), lScheme == rScheme,
                  let lHost = lhs.host?.lowercased(), !lHost.isEmpty,
                  let rHost = rhs.host?.lowercased(), lHost == rHost else {
                return false
            }
            return effectivePort(lhs.port, scheme: lScheme) == effectivePort(rhs.port, scheme: rScheme)
        }

        private static func isFiniteRect(_ rect: CGRect) -> Bool {
            !rect.isNull && !rect.isInfinite &&
                rect.origin.x.isFinite && rect.origin.y.isFinite &&
                rect.size.width.isFinite && rect.size.height.isFinite
        }
    }

    /// 单次打印会话的一次性结算器：确保并发回调、同步失败或对象释放时都最多只回调一次且只清理一次。
    private final class Session: @unchecked Sendable {
        private let lock = NSLock()
        private var settled = false
        private var reply: (@Sendable (Outcome) -> Void)?
        private var cleanup: (@Sendable (_ dismiss: Bool) -> Void)?

        init(reply: @escaping @Sendable (Outcome) -> Void) {
            self.reply = reply
        }

        func attachCleanup(_ cleanup: @escaping @Sendable (_ dismiss: Bool) -> Void) {
            lock.lock()
            let alreadySettled = settled
            if !alreadySettled {
                self.cleanup = cleanup
            }
            lock.unlock()
            if alreadySettled {
                cleanup(false)
            }
        }

        func settle(_ outcome: Outcome, dismiss: Bool) {
            let (takenReply, takenCleanup) = take()
            takenCleanup?(dismiss)
            takenReply?(outcome)
        }

        func cancelOnRelease(dispatcher: Dispatcher) {
            let (takenReply, takenCleanup) = take()
            if let takenCleanup {
                dispatcher.runOnTargetQueue {
                    takenCleanup(true)
                }
            }
            takenReply?(.submitted(false))
        }

        private func take() -> ((@Sendable (Outcome) -> Void)?, (@Sendable (_ dismiss: Bool) -> Void)?) {
            lock.lock()
            defer { lock.unlock() }
            guard !settled else { return (nil, nil) }
            settled = true
            let pair = (reply, cleanup)
            reply = nil
            cleanup = nil
            return pair
        }
    }

    final class Coordinator: @unchecked Sendable {
        private let dispatcher: Dispatcher
        private var activeSession: Session?

        var isActive: Bool { activeSession != nil }

        init(dispatcher: Dispatcher = .main) {
            self.dispatcher = dispatcher
        }

        deinit {
            guard let session = activeSession else { return }
            activeSession = nil
            session.cancelOnRelease(dispatcher: dispatcher)
        }

        func start(
            options: [AnyHashable: Any]?,
            resolve: @escaping @Sendable () -> TargetResult,
            reply: @escaping @Sendable (Outcome) -> Void
        ) {
            let optionError = Policy.validateOptions(options)
            dispatcher.schedule { [weak self] in
                guard let self else {
                    reply(.submitted(false))
                    return
                }
                self.startOnTargetQueue(optionError: optionError, resolve: resolve, reply: reply)
            }
        }

        private func startOnTargetQueue(
            optionError: String?,
            resolve: () -> TargetResult,
            reply: @escaping @Sendable (Outcome) -> Void
        ) {
            if let optionError {
                return reply(.failure(optionError))
            }
            if activeSession != nil {
                return reply(.failure("正在打印，请稍候"))
            }

            let snapshot: PageSnapshot
            let driver: Driver
            switch resolve() {
            case .ready(let page, let resolvedDriver):
                snapshot = page
                driver = resolvedDriver
            case .unavailable(let message):
                return reply(.failure(message))
            }

            guard driver.isPrintingAvailable() else { return reply(.failure("当前设备不支持打印")) }
            guard snapshot.hasWindow else { return reply(.failure("当前页面尚未显示，无法打印")) }
            guard !snapshot.isLoading else { return reply(.failure("页面正在加载，请加载完成后再打印")) }
            if let urlError = Policy.validatePageURL(snapshot.url, allowedOrigins: snapshot.allowedOrigins, errorURL: snapshot.errorURL) {
                return reply(.failure(urlError))
            }

            let jobName = Policy.sanitizeJobName(snapshot.title)
            let presentation = Policy.presentation(idiom: snapshot.idiom, bounds: snapshot.hostBounds, safeArea: snapshot.hostSafeArea)

            let session = Session(reply: reply)
            activeSession = session
            let dispatcher = self.dispatcher

            let result = driver.present(jobName, presentation) { [weak self] completed, error in
                let outcome = Policy.outcome(completed: completed, error: error)
                dispatcher.runOnTargetQueue { [weak self] in
                    if self?.activeSession === session {
                        self?.activeSession = nil
                    }
                    session.settle(outcome, dismiss: false)
                }
            }
            session.attachCleanup(result.cleanup)

            if !result.presented {
                if activeSession === session {
                    activeSession = nil
                }
                session.settle(.failure("无法打开系统打印界面，请稍后重试"), dismiss: false)
            }
        }
    }

    final class WeakRef<T: AnyObject>: @unchecked Sendable {
        weak var value: T?
        init(_ value: T) { self.value = value }
    }

    struct SendableRef<T>: @unchecked Sendable {
        let value: T
        init(_ value: T) { self.value = value }
    }

    static func systemDriver(webView: WKWebView, hostView: UIView) -> Driver {
        Driver(
            isPrintingAvailable: {
                MainActor.assumeIsolated { UIPrintInteractionController.isPrintingAvailable }
            },
            present: { [weak webView, weak hostView] jobName, presentation, completion in
                MainActor.assumeIsolated {
                    guard let webView, let hostView else {
                        return PresentationResult(presented: false, cleanup: { _ in })
                    }
                    let controller = UIPrintInteractionController.shared
                    let formatter = webView.viewPrintFormatter()
                    let formatterRef = WeakRef(formatter)
                    let info = UIPrintInfo(dictionary: nil)
                    info.outputType = .general
                    info.orientation = .portrait
                    info.jobName = jobName

                    // 清理全局单例上可能残留的打印源，仅打印当前业务 WKWebView 的 viewPrintFormatter
                    controller.printingItem = nil
                    controller.printingItems = nil
                    controller.printPageRenderer = nil
                    controller.delegate = nil
                    controller.printInfo = info
                    controller.printFormatter = formatter
                    controller.showsNumberOfCopies = true
                    controller.showsPaperOrientation = true

                    let handler: UIPrintInteractionController.CompletionHandler = { _, completed, error in
                        completion(completed, error)
                    }
                    let presented: Bool
                    switch presentation {
                    case .sheet:
                        presented = controller.present(animated: true, completionHandler: handler)
                    case .popover(let rect):
                        presented = controller.present(from: rect, in: hostView, animated: true, completionHandler: handler)
                    }

                    let cleanup: @Sendable (_ dismiss: Bool) -> Void = { dismiss in
                        MainActor.assumeIsolated {
                            let shared = UIPrintInteractionController.shared
                            guard let current = formatterRef.value, shared.printFormatter === current else { return }
                            if dismiss {
                                shared.dismiss(animated: false)
                            }
                            shared.printFormatter = nil
                            shared.printInfo = nil
                            shared.delegate = nil
                        }
                    }
                    return PresentationResult(presented: presented, cleanup: cleanup)
                }
            }
        )
    }
}

/// iOS 系统打印（AirPrint）插件。
///
/// 仅打印当前受信业务 WKWebView 已呈现的内容（通过 viewPrintFormatter 保留原单与对账单的 @media print 样式），
/// 不接受任意外部 URL 或 HTML。仅在系统 completion 报告成功且无错时返回 submitted: true，取消或未提交返回 false；
/// 打印记录由现有上层页面在成功后提交。
@objc(PrintPlugin)
public class PrintPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "PrintPlugin"
    public let jsName = "ErpPrint"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "print", returnType: CAPPluginReturnPromise),
    ]

    private let coordinator = PrintSupport.Coordinator()

    @objc public func print(_ call: CAPPluginCall) {
        let pluginRef = PrintSupport.WeakRef(self)
        let callRef = PrintSupport.SendableRef(call)
        coordinator.start(
            options: call.options,
            resolve: {
                guard let plugin = pluginRef.value else {
                    return .unavailable("打印功能尚未就绪，请稍后重试")
                }
                return MainActor.assumeIsolated {
                    plugin.resolveCurrentTarget()
                }
            },
            reply: { outcome in
                switch outcome {
                case .submitted(let submitted):
                    callRef.value.resolve(["submitted": submitted])
                case .failure(let message):
                    callRef.value.reject(message)
                }
            }
        )
    }

    @MainActor
    private func resolveCurrentTarget() -> PrintSupport.TargetResult {
        guard let bridge else {
            return .unavailable("打印功能尚未就绪，请稍后重试")
        }
        guard let webView = bridge.webView ?? self.webView else {
            return .unavailable("当前页面不可用，无法打印")
        }
        let hostView = (bridge.viewController?.view.window != nil ? bridge.viewController?.view : nil) ?? webView
        let traitIdiom = hostView.traitCollection.userInterfaceIdiom
        let idiom = traitIdiom == .unspecified ? UIDevice.current.userInterfaceIdiom : traitIdiom
        let config = bridge.config
        let snapshot = PrintSupport.PageSnapshot(
            url: webView.url,
            allowedOrigins: [config.localURL, config.serverURL],
            errorURL: config.errorPathURL,
            title: webView.title,
            isLoading: webView.isLoading,
            hasWindow: webView.window != nil && hostView.window != nil,
            idiom: idiom,
            hostBounds: hostView.bounds,
            hostSafeArea: hostView.safeAreaLayoutGuide.layoutFrame
        )
        return .ready(snapshot, PrintSupport.systemDriver(webView: webView, hostView: hostView))
    }
}
