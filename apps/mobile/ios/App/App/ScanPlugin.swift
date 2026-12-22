@preconcurrency import AVFoundation
@preconcurrency import Capacitor
import CoreGraphics
import Foundation
import UIKit

/// 条码内容校验错误。
enum ScanCodeError: Error, Equatable, Sendable {
    case empty
    case controlCharacter
    case tooLong(Int)

    var message: String {
        switch self {
        case .empty: return "条码不能为空"
        case .controlCharacter: return "条码包含非法控制字符"
        case .tooLong(let limit): return "条码长度不能超过 \(limit) 个字符"
        }
    }
}

/// 单帧候选条码筛选结果。
enum ScanPick: Equatable, Sendable {
    case valid(String)
    case invalid(ScanCodeError)
    case none
}

/// 启动扫码前的配置、设备与权限判定结果。
enum ScanPreflight: Equatable, Sendable {
    case ready
    case requestPermission
    case reject(String)
}

/// 一次扫码请求的最终结果：成功回传条码、取消回传空对象、失败返回中文提示。
enum ScanOutcome: Equatable, Sendable {
    case code(String)
    case cancelled
    case failure(String)
}

/// 活动会话接收到一帧候选条码后的状态迁移结果。
enum ScanReceiveResult: Equatable, Sendable {
    case finish(ScanOutcome)
    case rejectedCandidate(ScanCodeError)
    case ignored
}

/// 扫码纯逻辑：条码校验、权限/配置前置检查、取景框安全区排版、方向映射。
/// 不依赖相机硬件与界面实例，供插件与检查程序共用。
enum ScanLogic {
    /// 与服务端 ProductIn/UnitIn、网页输入框和安卓扫码一致的条码最大长度。页面没说要多长时用它。
    static let maxCodeLength = 40
    /// 页面最多能要多长：串码 100，电脑登录码和打印盒子配对码 160，和安卓一致。
    static let longestCodeLength = 160

    /// 常见零售与仓储一维码、二维码（实际配置前与相机能力取交集）。
    static let supportedTypes: [AVMetadataObject.ObjectType] = [
        .ean13, .ean8, .code128, .upce, .code39, .code39Mod43, .code93,
        .interleaved2of5, .itf14, .codabar, .gs1DataBar, .gs1DataBarExpanded, .gs1DataBarLimited,
        .qr, .dataMatrix, .pdf417, .aztec, .microQR,
    ]

    enum Message {
        static let busy = "正在扫码，请先完成或取消当前扫码"
        static let missingUsageDescription = "应用未配置相机权限说明，暂时无法扫码"
        static let permissionDenied = "没有相机权限，请在系统设置中允许相机，或手动输入条码"
        static let permissionRestricted = "当前设备限制使用相机，无法扫码，请手动输入条码"
        static let permissionUnknown = "无法获取相机权限，请手动输入条码"
        static let noCamera = "当前设备没有可用相机，请手动输入条码"
        static let unsupportedCamera = "当前相机不支持条码识别，请手动输入条码"
        static let cameraSetupFailed = "无法初始化相机，请重试或手动输入条码"
        static let cameraRuntimeFailed = "相机出现异常，请重试或手动输入条码"
        static let presenterUnavailable = "当前页面无法打开扫码，请稍后重试"
        static let promptDefault = "请将条码或二维码放在框内"
        static let interruptedSplitScreen = "分屏模式下无法使用相机，请全屏打开或取消后手动输入"
    }

    static func limit(_ asked: Int?) -> Int {
        guard let asked, asked > 0 else { return maxCodeLength }
        return min(asked, longestCodeLength)
    }

    /// 校验条码：原样保留前导零，拒绝空串、空白、控制字符与超长内容，绝不解析或打开网址。
    static func validate(_ raw: String?, limit: Int = maxCodeLength) -> Result<String, ScanCodeError> {
        guard let raw, !raw.isEmpty else { return .failure(.empty) }
        if raw.unicodeScalars.contains(where: isControlScalar) { return .failure(.controlCharacter) }
        if raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return .failure(.empty) }
        if raw.utf16.count > limit { return .failure(.tooLong(limit)) }
        return .success(raw)
    }

    /// 从同帧多个识别结果中挑出首个有效非空码；全非法时返回首个原因，供取景器提示。
    static func pickFirst(in candidates: [String?], limit: Int = maxCodeLength) -> ScanPick {
        var firstError: ScanCodeError?
        for candidate in candidates {
            switch validate(candidate, limit: limit) {
            case .success(let code): return .valid(code)
            case .failure(let error): if firstError == nil { firstError = error }
            }
        }
        return firstError.map(ScanPick.invalid) ?? .none
    }

    /// 仅启用当前相机明确支持的条码类型，避免 AVFoundation 抛出非法参数异常。
    static func usableTypes(available: [AVMetadataObject.ObjectType]) -> [AVMetadataObject.ObjectType] {
        let allowed = Set(available)
        return supportedTypes.filter { allowed.contains($0) }
    }

    /// 启动相机前按顺序检查：Info.plist 说明 -> 系统拒绝/受限 -> 相机可用性 -> 授权状态。
    static func preflight(
        usageDescription: String?,
        authorizationStatus: AVAuthorizationStatus,
        hasCamera: Bool
    ) -> ScanPreflight {
        guard let description = usageDescription?.trimmingCharacters(in: .whitespacesAndNewlines),
              !description.isEmpty else {
            return .reject(Message.missingUsageDescription)
        }
        switch authorizationStatus {
        case .denied: return .reject(Message.permissionDenied)
        case .restricted: return .reject(Message.permissionRestricted)
        case .authorized: return hasCamera ? .ready : .reject(Message.noCamera)
        case .notDetermined: return hasCamera ? .requestPermission : .reject(Message.noCamera)
        @unknown default: return .reject(Message.permissionUnknown)
        }
    }

    /// 在安全区内为顶部取消栏与底部提示文字留白后，计算竖横屏自适应取景框区域。
    static func scanFrame(in safeRect: CGRect, topBarHeight: CGFloat = 56, bottomPromptHeight: CGFloat = 68) -> CGRect {
        guard safeRect.isFinite else { return .zero }
        let usableMinY = safeRect.minY + topBarHeight
        let usableWidth = max(0, safeRect.width - 32)
        let usableHeight = max(0, safeRect.maxY - bottomPromptHeight - usableMinY)
        guard usableWidth > 0, usableHeight > 0 else {
            return CGRect(x: safeRect.midX, y: safeRect.midY, width: 0, height: 0)
        }
        let rawWidth: CGFloat
        let rawHeight: CGFloat
        if usableWidth >= usableHeight {
            rawHeight = min(usableHeight, 220)
            rawWidth = min(usableWidth, max(rawHeight, min(rawHeight * 1.5, 360)))
        } else {
            rawWidth = min(usableWidth, 320)
            rawHeight = min(usableHeight, max(min(rawWidth, 160), rawWidth * 0.72))
        }
        let width = floor(rawWidth), height = floor(rawHeight)
        let x = safeRect.minX + floor((safeRect.width - width) / 2)
        let y = usableMinY + floor((usableHeight - height) / 2)
        return CGRect(x: x, y: y, width: width, height: height)
    }

    /// iOS 16 回退路径：将界面方向映射为预览连接方向。
    static func videoOrientation(for interfaceOrientation: UIInterfaceOrientation) -> AVCaptureVideoOrientation {
        switch interfaceOrientation {
        case .portrait: return .portrait
        case .portraitUpsideDown: return .portraitUpsideDown
        case .landscapeLeft: return .landscapeLeft
        case .landscapeRight: return .landscapeRight
        default: return .portrait
        }
    }

    /// 优先选用支持自动微距的后置多摄，回退后置广角或任意可用视频设备。
    static func preferredCamera() -> AVCaptureDevice? {
        let discovery = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInTripleCamera, .builtInDualWideCamera, .builtInDualCamera, .builtInWideAngleCamera],
            mediaType: .video,
            position: .back
        )
        return discovery.devices.first
            ?? AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
            ?? AVCaptureDevice.default(for: .video)
    }

    private static func isControlScalar(_ scalar: Unicode.Scalar) -> Bool {
        let v = scalar.value
        return v <= 0x1F || (v >= 0x7F && v <= 0x9F) || v == 0x2028 || v == 0x2029
    }
}

private extension CGRect {
    var isFinite: Bool {
        !isNull && !isInfinite && origin.x.isFinite && origin.y.isFinite && size.width.isFinite && size.height.isFinite
    }
}

/// 单次扫码会话状态机：防重入、仅回传首个结果、隔离过期令牌、关闭完成后才释放下一次扫码。
struct ScanSessionState: Sendable {
    private enum Phase: Equatable, Sendable {
        case idle
        case active(UInt64)
        case closing(UInt64)
    }

    private var phase: Phase = .idle
    private var nextToken: UInt64 = 0
    /// 这一次扫码收多长的码，每次开始时重新定。
    private(set) var limit = ScanLogic.maxCodeLength

    var isBusy: Bool { phase != .idle }
    func isActive(token: UInt64) -> Bool { phase == .active(token) }

    mutating func start(limit: Int = ScanLogic.maxCodeLength) -> UInt64? {
        guard phase == .idle else { return nil }
        self.limit = limit
        nextToken &+= 1
        if nextToken == 0 { nextToken = 1 }
        phase = .active(nextToken)
        return nextToken
    }

    mutating func receive(_ candidates: [String?], token: UInt64) -> ScanReceiveResult {
        guard phase == .active(token) else { return .ignored }
        switch ScanLogic.pickFirst(in: candidates, limit: limit) {
        case .valid(let code):
            phase = .closing(token)
            return .finish(.code(code))
        case .invalid(let error):
            return .rejectedCandidate(error)
        case .none:
            return .ignored
        }
    }

    mutating func cancel(token: UInt64) -> ScanOutcome? {
        guard phase == .active(token) else { return nil }
        phase = .closing(token)
        return .cancelled
    }

    mutating func enterBackground(token: UInt64) -> ScanOutcome? { cancel(token: token) }

    mutating func fail(_ message: String, token: UInt64) -> ScanOutcome? {
        guard phase == .active(token) else { return nil }
        phase = .closing(token)
        return .failure(message)
    }

    mutating func completeClose(token: UInt64) {
        if phase == .closing(token) || phase == .active(token) { phase = .idle }
    }
}

// MARK: - 相机采集会话（非主线程隔离）

private enum ScanViewEvent: Sendable {
    case candidates([String?])
    case cancel
    case background
    case dismissed
    case failure(String)
}

/// 隔离管理 AVCaptureSession 与元数据回调队列，避免阻塞主线程与并发隔离冲突。
private final class ScanCaptureSession: NSObject, AVCaptureMetadataOutputObjectsDelegate, @unchecked Sendable {
    let camera: AVCaptureDevice
    let limit: Int
    let session = AVCaptureSession()

    private let metadataOutput = AVCaptureMetadataOutput()
    private let sessionQueue = DispatchQueue(label: "erp.scan.session", qos: .userInitiated)
    private let metadataQueue = DispatchQueue(label: "erp.scan.metadata", qos: .userInitiated)
    private var isStarted = false      // 仅在 sessionQueue 访问
    private var isClosed = false       // 仅在 sessionQueue 访问
    private var didEmitValidCode = false      // 仅在 metadataQueue 访问
    private var onCandidates: (@Sendable ([String?]) -> Void)?

    init(camera: AVCaptureDevice, limit: Int) {
        self.camera = camera
        self.limit = limit
        super.init()
    }

    deinit {
        let capture = session, queue = sessionQueue
        queue.async { if capture.isRunning { capture.stopRunning() } }
    }

    func start(
        onReady: @escaping @Sendable () -> Void,
        onFailure: @escaping @Sendable (String) -> Void,
        onCandidates: @escaping @Sendable ([String?]) -> Void
    ) {
        metadataQueue.async { [weak self] in self?.onCandidates = onCandidates }
        sessionQueue.async { [weak self] in
            guard let self, !self.isStarted, !self.isClosed else { return }
            self.isStarted = true
            if let errorMessage = self.configureSession() {
                DispatchQueue.main.async { onFailure(errorMessage) }
                return
            }
            guard !self.isClosed else { return }
            self.session.startRunning()
            DispatchQueue.main.async { onReady() }
        }
    }

    func stop() {
        metadataQueue.async { [weak self] in
            self?.didEmitValidCode = true
            self?.onCandidates = nil
        }
        sessionQueue.async { [weak self] in
            guard let self else { return }
            self.isClosed = true
            if self.session.isRunning { self.session.stopRunning() }
        }
    }

    private func configureSession() -> String? {
        session.beginConfiguration()
        defer { session.commitConfiguration() }
        if session.canSetSessionPreset(.high) { session.sessionPreset = .high }

        let input: AVCaptureDeviceInput
        do {
            input = try AVCaptureDeviceInput(device: camera)
        } catch let error as NSError
            where error.domain == AVFoundationErrorDomain
                && error.code == AVError.applicationIsNotAuthorizedToUseDevice.rawValue
        {
            return ScanLogic.Message.permissionDenied
        } catch {
            return ScanLogic.Message.cameraSetupFailed
        }
        guard session.canAddInput(input) else { return ScanLogic.Message.cameraSetupFailed }
        session.addInput(input)

        guard session.canAddOutput(metadataOutput) else { return ScanLogic.Message.cameraSetupFailed }
        session.addOutput(metadataOutput)
        metadataOutput.setMetadataObjectsDelegate(self, queue: metadataQueue)

        let types = ScanLogic.usableTypes(available: metadataOutput.availableMetadataObjectTypes)
        guard !types.isEmpty else { return ScanLogic.Message.unsupportedCamera }
        metadataOutput.metadataObjectTypes = types

        if (try? camera.lockForConfiguration()) != nil {
            if camera.isFocusModeSupported(.continuousAutoFocus) { camera.focusMode = .continuousAutoFocus }
            if camera.isAutoFocusRangeRestrictionSupported { camera.autoFocusRangeRestriction = .near }
            if camera.isExposureModeSupported(.continuousAutoExposure) { camera.exposureMode = .continuousAutoExposure }
            camera.unlockForConfiguration()
        }
        return nil
    }

    func metadataOutput(
        _ output: AVCaptureMetadataOutput,
        didOutput metadataObjects: [AVMetadataObject],
        from connection: AVCaptureConnection
    ) {
        guard !didEmitValidCode, let deliver = onCandidates else { return }
        let candidates = metadataObjects.map { ($0 as? AVMetadataMachineReadableCodeObject)?.stringValue }
        switch ScanLogic.pickFirst(in: candidates, limit: limit) {
        case .valid:
            didEmitValidCode = true
            onCandidates = nil
            let capture = session
            sessionQueue.async { if capture.isRunning { capture.stopRunning() } }
            DispatchQueue.main.async { deliver(candidates) }
        case .invalid:
            DispatchQueue.main.async { deliver(candidates) }
        case .none:
            break
        }
    }
}

/// 统一保管主线程通知令牌，释放时自动反注册，避免后台线程通知触碰 UI。
private final class NotificationBag: @unchecked Sendable {
    private var tokens: [NSObjectProtocol] = []

    func observe(_ name: Notification.Name, object: Any? = nil, handler: @escaping @MainActor (Notification) -> Void) {
        let token = NotificationCenter.default.addObserver(forName: name, object: object, queue: .main) { notification in
            MainActor.assumeIsolated { handler(notification) }
        }
        tokens.append(token)
    }

    deinit {
        for token in tokens { NotificationCenter.default.removeObserver(token) }
    }
}

// MARK: - 相机取景器

/// 全屏扫码界面：AVFoundation 实时识别、竖横屏安全区自适应、取消按钮与中文状态提示。
@MainActor
private final class ScanViewController: UIViewController {
    private let capture: ScanCaptureSession
    private let notifications = NotificationBag()
    private var previewLayer: AVCaptureVideoPreviewLayer?
    private let maskLayer = CAShapeLayer()
    private let borderLayer = CAShapeLayer()
    private let topBar = UIView()
    private let cancelButton = UIButton(type: .system)
    private let titleLabel = UILabel()
    private let promptContainer = UIView()
    private let promptLabel = UILabel()

    private var rotationCoordinatorStorage: AnyObject?
    private var rotationObservation: NSKeyValueObservation?
    private var resetPromptWorkItem: DispatchWorkItem?
    private var lastInvalidPromptAt: TimeInterval = 0

    var onEvent: ((ScanViewEvent) -> Void)?

    init(camera: AVCaptureDevice, limit: Int, onEvent: @escaping (ScanViewEvent) -> Void) {
        self.capture = ScanCaptureSession(camera: camera, limit: limit)
        self.onEvent = onEvent
        super.init(nibName: nil, bundle: nil)
        modalPresentationStyle = .fullScreen
    }

    required init?(coder: NSCoder) { fatalError("只用代码创建") }

    deinit {
        resetPromptWorkItem?.cancel()
        capture.stop()
    }

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }
    override var supportedInterfaceOrientations: UIInterfaceOrientationMask {
        UIDevice.current.userInterfaceIdiom == .pad ? .all : .allButUpsideDown
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        setupLayers()
        setupControls()
        registerNotifications()
        capture.start(
            onReady: { [weak self] in
                Task { @MainActor [weak self] in
                    self?.setupRotationCoordinatorIfNeeded()
                    self?.updatePreviewOrientation()
                }
            },
            onFailure: { [weak self] message in
                Task { @MainActor [weak self] in self?.onEvent?(.failure(message)) }
            },
            onCandidates: { [weak self] candidates in
                Task { @MainActor [weak self] in self?.onEvent?(.candidates(candidates)) }
            }
        )
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        updatePreviewOrientation()
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        layoutCameraOverlay()
        updatePreviewOrientation()
    }

    override func viewSafeAreaInsetsDidChange() {
        super.viewSafeAreaInsetsDidChange()
        layoutCameraOverlay()
    }

    override func viewWillTransition(to size: CGSize, with coordinator: UIViewControllerTransitionCoordinator) {
        super.viewWillTransition(to: size, with: coordinator)
        coordinator.animate(alongsideTransition: { _ in
            self.layoutCameraOverlay()
            self.updatePreviewOrientation()
        }, completion: { _ in
            self.layoutCameraOverlay()
            self.updatePreviewOrientation()
        })
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        if isBeingDismissed || presentingViewController == nil {
            stopCaptureSession()
            onEvent?(.dismissed)
        }
    }

    func showInvalidCodeHint(_ error: ScanCodeError) {
        guard error != .empty else { return }
        let now = ProcessInfo.processInfo.systemUptime
        guard now - lastInvalidPromptAt >= 0.4 else { return }
        lastInvalidPromptAt = now

        let hint = "\(error.message)，请换一个码"
        if promptLabel.text != hint { promptLabel.text = hint }
        resetPromptWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.promptLabel.text = ScanLogic.Message.promptDefault
        }
        resetPromptWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0, execute: work)
    }

    func stopCaptureSession() {
        resetPromptWorkItem?.cancel()
        resetPromptWorkItem = nil
        rotationObservation?.invalidate()
        rotationObservation = nil
        rotationCoordinatorStorage = nil
        capture.stop()
    }

    private func setupLayers() {
        let preview = AVCaptureVideoPreviewLayer(session: capture.session)
        preview.videoGravity = .resizeAspectFill
        preview.frame = view.bounds
        view.layer.addSublayer(preview)
        previewLayer = preview

        maskLayer.fillRule = .evenOdd
        maskLayer.fillColor = UIColor.black.withAlphaComponent(0.55).cgColor
        view.layer.addSublayer(maskLayer)

        borderLayer.fillColor = UIColor.clear.cgColor
        borderLayer.strokeColor = UIColor.white.withAlphaComponent(0.92).cgColor
        borderLayer.lineWidth = 2
        view.layer.addSublayer(borderLayer)
    }

    private func setupControls() {
        topBar.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(topBar)

        var buttonConfig = UIButton.Configuration.filled()
        buttonConfig.title = "取消"
        buttonConfig.baseBackgroundColor = UIColor.black.withAlphaComponent(0.55)
        buttonConfig.baseForegroundColor = .white
        buttonConfig.cornerStyle = .capsule
        buttonConfig.contentInsets = NSDirectionalEdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16)
        cancelButton.configuration = buttonConfig
        cancelButton.accessibilityLabel = "取消扫码"
        cancelButton.translatesAutoresizingMaskIntoConstraints = false
        cancelButton.addTarget(self, action: #selector(tapCancel), for: .touchUpInside)
        topBar.addSubview(cancelButton)

        titleLabel.text = "扫码"
        titleLabel.textColor = .white
        titleLabel.font = .systemFont(ofSize: 17, weight: .semibold)
        titleLabel.layer.shadowColor = UIColor.black.cgColor
        titleLabel.layer.shadowOpacity = 0.6
        titleLabel.layer.shadowRadius = 3
        titleLabel.layer.shadowOffset = CGSize(width: 0, height: 1)
        titleLabel.translatesAutoresizingMaskIntoConstraints = false
        topBar.addSubview(titleLabel)

        promptContainer.backgroundColor = UIColor.black.withAlphaComponent(0.68)
        promptContainer.layer.cornerRadius = 10
        promptContainer.clipsToBounds = true
        promptContainer.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(promptContainer)

        promptLabel.text = ScanLogic.Message.promptDefault
        promptLabel.textColor = .white
        promptLabel.font = .systemFont(ofSize: 14, weight: .medium)
        promptLabel.textAlignment = .center
        promptLabel.numberOfLines = 0
        promptLabel.translatesAutoresizingMaskIntoConstraints = false
        promptContainer.addSubview(promptLabel)

        let safe = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            topBar.topAnchor.constraint(equalTo: safe.topAnchor),
            topBar.leadingAnchor.constraint(equalTo: safe.leadingAnchor),
            topBar.trailingAnchor.constraint(equalTo: safe.trailingAnchor),
            topBar.heightAnchor.constraint(equalToConstant: 52),

            cancelButton.leadingAnchor.constraint(equalTo: topBar.leadingAnchor, constant: 16),
            cancelButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),
            cancelButton.heightAnchor.constraint(greaterThanOrEqualToConstant: 40),

            titleLabel.centerXAnchor.constraint(equalTo: topBar.centerXAnchor),
            titleLabel.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),
            cancelButton.trailingAnchor.constraint(lessThanOrEqualTo: titleLabel.leadingAnchor, constant: -12),

            promptContainer.centerXAnchor.constraint(equalTo: safe.centerXAnchor),
            promptContainer.leadingAnchor.constraint(greaterThanOrEqualTo: safe.leadingAnchor, constant: 20),
            promptContainer.trailingAnchor.constraint(lessThanOrEqualTo: safe.trailingAnchor, constant: -20),
            promptContainer.bottomAnchor.constraint(equalTo: safe.bottomAnchor, constant: -16),

            promptLabel.topAnchor.constraint(equalTo: promptContainer.topAnchor, constant: 8),
            promptLabel.bottomAnchor.constraint(equalTo: promptContainer.bottomAnchor, constant: -8),
            promptLabel.leadingAnchor.constraint(equalTo: promptContainer.leadingAnchor, constant: 14),
            promptLabel.trailingAnchor.constraint(equalTo: promptContainer.trailingAnchor, constant: -14),
        ])
    }

    private func layoutCameraOverlay() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)

        previewLayer?.frame = view.bounds
        let safeRect = view.bounds.inset(by: view.safeAreaInsets)
        let bottomReserve = max(68, ceil(promptContainer.bounds.height) + 24)
        let box = ScanLogic.scanFrame(in: safeRect, topBarHeight: 56, bottomPromptHeight: bottomReserve)

        let outer = UIBezierPath(rect: view.bounds)
        let cutout = UIBezierPath(roundedRect: box, cornerRadius: 12)
        outer.append(cutout)
        maskLayer.frame = view.bounds
        maskLayer.path = outer.cgPath

        borderLayer.frame = view.bounds
        borderLayer.path = box.isEmpty ? nil : cutout.cgPath
        CATransaction.commit()
    }

    private func setupRotationCoordinatorIfNeeded() {
        guard #available(iOS 17.0, *), rotationCoordinatorStorage == nil, let previewLayer else { return }
        let coordinator = AVCaptureDevice.RotationCoordinator(device: capture.camera, previewLayer: previewLayer)
        rotationCoordinatorStorage = coordinator
        applyRotationAngle(coordinator.videoRotationAngleForHorizonLevelPreview)
        rotationObservation = coordinator.observe(\.videoRotationAngleForHorizonLevelPreview, options: [.new]) { [weak self] _, change in
            guard let angle = change.newValue else { return }
            Task { @MainActor [weak self] in self?.applyRotationAngle(angle) }
        }
    }

    private func updatePreviewOrientation() {
        guard let connection = previewLayer?.connection else { return }
        if #available(iOS 17.0, *) {
            if rotationCoordinatorStorage == nil { setupRotationCoordinatorIfNeeded() }
            if let coordinator = rotationCoordinatorStorage as? AVCaptureDevice.RotationCoordinator {
                applyRotationAngle(coordinator.videoRotationAngleForHorizonLevelPreview)
            }
        } else if connection.isVideoOrientationSupported {
            let orientation = view.window?.windowScene?.interfaceOrientation ?? .portrait
            connection.videoOrientation = ScanLogic.videoOrientation(for: orientation)
        }
    }

    @available(iOS 17.0, *)
    private func applyRotationAngle(_ angle: CGFloat) {
        guard let connection = previewLayer?.connection, connection.isVideoRotationAngleSupported(angle) else { return }
        connection.videoRotationAngle = angle
    }

    private func registerNotifications() {
        notifications.observe(UIApplication.didEnterBackgroundNotification) { [weak self] _ in
            self?.stopCaptureSession()
            self?.onEvent?(.background)
        }
        notifications.observe(UIScene.didEnterBackgroundNotification) { [weak self] notification in
            guard let self, let scene = notification.object as? UIScene, scene === self.view.window?.windowScene else { return }
            self.stopCaptureSession()
            self.onEvent?(.background)
        }
        notifications.observe(.AVCaptureSessionRuntimeError, object: capture.session) { [weak self] _ in
            self?.stopCaptureSession()
            self?.onEvent?(.failure(ScanLogic.Message.cameraRuntimeFailed))
        }
        notifications.observe(.AVCaptureSessionWasInterrupted, object: capture.session) { [weak self] notification in
            guard let raw = notification.userInfo?[AVCaptureSessionInterruptionReasonKey] as? Int,
                  let reason = AVCaptureSession.InterruptionReason(rawValue: raw),
                  reason == .videoDeviceNotAvailableWithMultipleForegroundApps else { return }
            self?.promptLabel.text = ScanLogic.Message.interruptedSplitScreen
        }
        notifications.observe(.AVCaptureSessionInterruptionEnded, object: capture.session) { [weak self] _ in
            self?.promptLabel.text = ScanLogic.Message.promptDefault
        }
    }

    @objc private func tapCancel() {
        stopCaptureSession()
        onEvent?(.cancel)
    }
}

// MARK: - 主线程协调器与插件

/// 在主线程持有活动请求与扫码界面，保证并发安全与严格单次结算。
@MainActor
private final class ScanCoordinator {
    private var state = ScanSessionState()
    private var activeCall: CAPPluginCall?
    private weak var activeScanner: ScanViewController?
    private var isPresentingScanner = false
    private var deferredDismiss: (() -> Void)?

    deinit {
        activeCall?.resolve([:])
        if let scanner = activeScanner {
            Task { @MainActor in
                scanner.onEvent = nil
                scanner.stopCaptureSession()
                if scanner.presentingViewController != nil, !scanner.isBeingDismissed {
                    scanner.dismiss(animated: false)
                }
            }
        }
    }

    func begin(_ call: CAPPluginCall, bridge: CAPBridgeProtocol?) {
        guard let token = state.start(limit: ScanLogic.limit(call.getInt("maxLength"))) else {
            call.reject(ScanLogic.Message.busy)
            return
        }
        activeCall = call

        let usageDescription = Bundle.main.object(forInfoDictionaryKey: "NSCameraUsageDescription") as? String
        let status = AVCaptureDevice.authorizationStatus(for: .video)
        let canInspectCamera = (status == .authorized || status == .notDetermined)
            && !(usageDescription?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        let camera = canInspectCamera ? ScanLogic.preferredCamera() : nil

        switch ScanLogic.preflight(usageDescription: usageDescription, authorizationStatus: status, hasCamera: camera != nil) {
        case .reject(let message):
            failActive(token: token, message: message, animated: false)
        case .ready:
            presentScanner(token: token, camera: camera, bridge: bridge)
        case .requestPermission:
            AVCaptureDevice.requestAccess(for: .video) { [weak self, weak bridge] granted in
                Task { @MainActor [weak self, weak bridge] in
                    guard let self, self.state.isActive(token: token) else { return }
                    guard granted else {
                        self.failActive(token: token, message: ScanLogic.Message.permissionDenied, animated: false)
                        return
                    }
                    self.presentScanner(token: token, camera: ScanLogic.preferredCamera(), bridge: bridge)
                }
            }
        }
    }

    private func presentScanner(token: UInt64, camera: AVCaptureDevice?, bridge: CAPBridgeProtocol?) {
        guard state.isActive(token: token) else { return }
        guard let camera else {
            failActive(token: token, message: ScanLogic.Message.noCamera, animated: false)
            return
        }
        guard let presenter = presenterController(from: bridge) else {
            failActive(token: token, message: ScanLogic.Message.presenterUnavailable, animated: false)
            return
        }

        let scanner = ScanViewController(camera: camera, limit: state.limit) { [weak self] event in
            self?.handleScannerEvent(event, token: token)
        }
        activeScanner = scanner
        isPresentingScanner = true
        presenter.present(scanner, animated: true) { [weak self] in
            guard let self else { return }
            self.isPresentingScanner = false
            if let finish = self.deferredDismiss {
                self.deferredDismiss = nil
                finish()
            }
        }
    }

    private func handleScannerEvent(_ event: ScanViewEvent, token: UInt64) {
        switch event {
        case .candidates(let candidates):
            switch state.receive(candidates, token: token) {
            case .finish(let outcome):
                settle(token: token, outcome: outcome, animated: true)
            case .rejectedCandidate(let error):
                activeScanner?.showInvalidCodeHint(error)
            case .ignored:
                break
            }
        case .cancel:
            if let outcome = state.cancel(token: token) { settle(token: token, outcome: outcome, animated: true) }
        case .background:
            if let outcome = state.enterBackground(token: token) { settle(token: token, outcome: outcome, animated: false) }
        case .dismissed:
            if let outcome = state.cancel(token: token) { settle(token: token, outcome: outcome, animated: false) }
        case .failure(let message):
            failActive(token: token, message: message, animated: true)
        }
    }

    private func failActive(token: UInt64, message: String, animated: Bool) {
        if let outcome = state.fail(message, token: token) {
            settle(token: token, outcome: outcome, animated: animated)
        }
    }

    private func settle(token: UInt64, outcome: ScanOutcome, animated: Bool) {
        guard let call = activeCall else {
            state.completeClose(token: token)
            return
        }
        activeCall = nil
        let scanner = activeScanner
        activeScanner = nil
        scanner?.onEvent = nil
        scanner?.stopCaptureSession()

        let deliver = { [weak self] in
            self?.state.completeClose(token: token)
            switch outcome {
            case .code(let value): call.resolve(["code": value])
            case .cancelled: call.resolve([:])
            case .failure(let message): call.reject(message)
            }
        }

        let dismissAndDeliver = {
            if let scanner, scanner.presentingViewController != nil, !scanner.isBeingDismissed {
                scanner.dismiss(animated: animated, completion: deliver)
            } else {
                deliver()
            }
        }

        if isPresentingScanner {
            deferredDismiss = dismissAndDeliver
        } else {
            dismissAndDeliver()
        }
    }

    private func presenterController(from bridge: CAPBridgeProtocol?) -> UIViewController? {
        guard let base = bridge?.viewController else { return nil }
        var top: UIViewController = base.navigationController ?? base
        while let presented = top.presentedViewController {
            if presented.isBeingDismissed { return nil }
            top = presented
        }
        guard top.viewIfLoaded?.window != nil else { return nil }
        return top
    }
}

/// 商品条码与二维码扫码插件：只回传首个有效非空条码，不自动打开网址或提交。
///
/// 公开 `scan({ maxLength })`，不给 `maxLength` 时按商品条码收 40 个字以内的：
/// - 扫到有效码：`resolve(["code": code])`
/// - 用户取消或应用进后台/关闭：`resolve([:])`
/// - 权限拒绝、无相机、配置缺失或重复请求：`reject` 中文提示
@objc(ScanPlugin)
public class ScanPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "ScanPlugin"
    public let jsName = "ErpScan"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "scan", returnType: CAPPluginReturnPromise),
    ]

    @MainActor
    private lazy var coordinator = ScanCoordinator()

    @objc public func scan(_ call: CAPPluginCall) {
        let bridge = self.bridge
        Task { @MainActor [weak self] in
            guard let self else {
                call.resolve([:])
                return
            }
            self.coordinator.begin(call, bridge: bridge)
        }
    }
}
