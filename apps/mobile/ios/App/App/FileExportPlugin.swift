import Foundation
import UIKit
import Capacitor
import Darwin

/// 导出文件到 iOS 系统“存储到文件”的核心逻辑：仅操作沙盒临时目录下的独立子目录，
/// 负责文件名与路径越界校验、单块 Base64 解码、大小上限控制、随机隔离与精准清理。
///
/// 不依赖系统弹窗，便于在检查程序中直接用合成数据验证。
enum FileExport {
    /// 单块原始字节上限：256 KiB
    static let maxChunkBytes = 256 * 1024
    /// 256 KiB 对应的标准 Base64 字符数上限（含补齐等号）
    static let maxBase64ChunkLength = ((maxChunkBytes + 2) / 3) * 4
    /// 单文件默认总大小上限：50 MiB
    static let defaultMaxFileBytes = 50 * 1024 * 1024
    /// 文件名 UTF-8 字节上限，给系统“文件”重名追加序号留出余量
    static let maxFileNameUTF8Bytes = 200
    /// 沙盒临时目录内专属子目录名，只清理本插件创建的数据
    static let rootDirectoryName = "erp-file-export"
    /// 每次导出任务的随机目录前缀：task-<UUID>
    static let taskPrefix = "task-"

    static var defaultRoot: URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent(rootDirectoryName, isDirectory: true)
    }

    struct Fail: LocalizedError, Equatable, Sendable {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    struct ReadyFile: Equatable, Sendable {
        let id: UUID
        let directory: URL
        let fileURL: URL
        let bytesWritten: Int
    }

    enum WriteOutcome: Equatable, Sendable {
        case more
        case ready(ReadyFile)
    }

    enum FinishOutcome: Equatable, Sendable {
        case saved(Bool)
        case failed(String)
    }

    /// 校验文件名：拒绝空名、隐藏文件、路径分隔符、控制字符、双向控制符及过长文件名
    static func validateFileName(_ raw: String?) throws -> String {
        guard let raw else {
            throw Fail("缺少文件名")
        }
        // 在裁剪首尾空格前先拦截控制字符和双向覆盖字符，避免换行或制表符被悄悄吞掉
        for scalar in raw.unicodeScalars {
            let v = scalar.value
            if v < 0x20 || (v >= 0x7F && v <= 0x9F) || v == 0x2028 || v == 0x2029
                || (v >= 0x202A && v <= 0x202E) || (v >= 0x2066 && v <= 0x2069) {
                throw Fail("文件名包含非法字符")
            }
        }
        let name = raw.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty else {
            throw Fail("文件名不能为空")
        }
        if name == "." || name == ".." || name.hasPrefix(".") {
            throw Fail("文件名不能以点开头")
        }
        if name.contains("/") || name.contains("\\") || name.contains(":") {
            throw Fail("文件名不能包含路径分隔符")
        }
        guard name.utf8.count <= maxFileNameUTF8Bytes else {
            throw Fail("文件名过长")
        }
        return name
    }

    /// 校验并解码单块独立 Base64（不忽略空白或非法字符），解码前后均限制原始不大于 256 KiB
    static func decodeChunk(_ raw: String?) throws -> Data {
        guard let raw else {
            throw Fail("缺少文件数据块")
        }
        let utf8 = raw.utf8
        let count = utf8.count
        guard count <= maxBase64ChunkLength else {
            throw Fail("单个文件数据块超过 256 KiB 上限")
        }
        if count == 0 {
            return Data()
        }
        guard count % 4 == 0 else {
            throw Fail("文件数据块格式无效")
        }
        let eq = UInt8(ascii: "=")
        let lastIndex = utf8.index(before: utf8.endIndex)
        let secondLastIndex = utf8.index(before: lastIndex)
        let lastIsEq = utf8[lastIndex] == eq
        let secondLastIsEq = utf8[secondLastIndex] == eq
        if secondLastIsEq && !lastIsEq {
            throw Fail("文件数据块格式无效")
        }
        let padding = (lastIsEq ? 1 : 0) + (secondLastIsEq ? 1 : 0)
        // 严格 RFC 4648：除末尾最多 2 个补齐 '=' 外，其余位置不得出现 '='（避免 Foundation 把 "====" 视作空数据）
        if utf8.prefix(count - padding).contains(eq) {
            throw Fail("文件数据块格式无效")
        }
        guard let decoded = Data(base64Encoded: raw),
              decoded.count == (count / 4) * 3 - padding else {
            throw Fail("文件数据块格式无效")
        }
        guard decoded.count <= maxChunkBytes else {
            throw Fail("单个文件数据块超过 256 KiB 上限")
        }
        return decoded
    }

    static func isTaskDirectoryName(_ name: String) -> Bool {
        guard name.hasPrefix(taskPrefix) else { return false }
        return UUID(uuidString: String(name.dropFirst(taskPrefix.count))) != nil
    }

    /// 确保导出根目录存在且本身是真实目录（不是符号链接或普通文件）
    static func ensureExportRoot(_ root: URL) throws -> URL {
        let fm = FileManager.default
        var st = stat()
        if root.path.withCString({ Darwin.lstat($0, &st) }) == 0 {
            guard (st.st_mode & S_IFMT) == S_IFDIR else {
                throw Fail("导出临时目录无效")
            }
        } else {
            do {
                try fm.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            } catch {
                throw Fail("无法创建导出临时目录")
            }
            guard root.path.withCString({ Darwin.lstat($0, &st) }) == 0,
                  (st.st_mode & S_IFMT) == S_IFDIR else {
                throw Fail("导出临时目录无效")
            }
        }
        return root.resolvingSymlinksInPath().standardized
    }

    /// 仅删除 root 直接子级下、属于本插件（task-<UUID>）且不是符号链接的任务目录
    static func removeTaskDirectory(_ directory: URL, under root: URL) {
        let dirName = directory.lastPathComponent
        guard isTaskDirectoryName(dirName) else { return }
        var rootStat = stat()
        guard root.path.withCString({ Darwin.lstat($0, &rootStat) }) == 0,
              (rootStat.st_mode & S_IFMT) == S_IFDIR else {
            return
        }
        let canonicalRoot = root.resolvingSymlinksInPath().standardized
        let parent = directory.deletingLastPathComponent().resolvingSymlinksInPath().standardized
        guard parent.path == canonicalRoot.path else { return }
        let target = canonicalRoot.appendingPathComponent(dirName, isDirectory: true)
        var st = stat()
        guard target.path.withCString({ Darwin.lstat($0, &st) }) == 0,
              (st.st_mode & S_IFMT) == S_IFDIR else {
            return
        }
        try? FileManager.default.removeItem(at: target)
    }

    /// 清理 root 下本插件上次异常退出残留的 task-<UUID> 目录，跳过活动任务与任何无关条目
    static func pruneStale(in root: URL, excluding activeDirectoryNames: Set<String> = []) {
        var st = stat()
        guard root.path.withCString({ Darwin.lstat($0, &st) }) == 0,
              (st.st_mode & S_IFMT) == S_IFDIR else {
            return
        }
        let canonicalRoot = root.resolvingSymlinksInPath().standardized
        let entries = (try? FileManager.default.contentsOfDirectory(atPath: canonicalRoot.path)) ?? []
        for name in entries where isTaskDirectoryName(name) && !activeDirectoryNames.contains(name) {
            removeTaskDirectory(canonicalRoot.appendingPathComponent(name, isDirectory: true), under: canonicalRoot)
        }
    }

    /// 单实例导出任务状态机：idle -> writing -> presenting -> idle。
    /// 所有读写与状态切换均应在同一串行队列中调用。
    final class Coordinator {
        let root: URL
        let maxFileBytes: Int

        private struct WritingSession {
            let id: UUID
            let directory: URL
            let fileURL: URL
            var handle: FileHandle?
            var writtenBytes: Int
        }

        private struct PresentingSession {
            let id: UUID
            let directory: URL
            let fileURL: URL
            let onFinish: (FinishOutcome) -> Void
        }

        private enum State {
            case idle
            case writing(WritingSession)
            case presenting(PresentingSession)
        }

        private var state: State = .idle

        init(root: URL = FileExport.defaultRoot, maxFileBytes: Int = FileExport.defaultMaxFileBytes) {
            self.root = root
            self.maxFileBytes = max(1, maxFileBytes)
        }

        deinit {
            abortForShutdown()
        }

        var isIdle: Bool {
            if case .idle = state { return true }
            return false
        }

        var isWriting: Bool {
            if case .writing = state { return true }
            return false
        }

        var isPresenting: Bool {
            if case .presenting = state { return true }
            return false
        }

        var activeTaskID: UUID? {
            switch state {
            case .idle: return nil
            case .writing(let s): return s.id
            case .presenting(let s): return s.id
            }
        }

        var activeDirectoryName: String? {
            switch state {
            case .idle: return nil
            case .writing(let s): return s.directory.lastPathComponent
            case .presenting(let s): return s.directory.lastPathComponent
            }
        }

        /// 开始一次新的导出：在沙盒临时目录下创建随机隔离目录并独占打开目标文件
        @discardableResult
        func begin(fileName: String?) throws -> ReadyFile {
            switch state {
            case .idle:
                break
            case .writing:
                throw Fail("正在导出另一个文件，请等待当前导出完成")
            case .presenting:
                throw Fail("正在保存文件，请等待当前操作完成")
            }

            let safeName = try FileExport.validateFileName(fileName)
            let canonicalRoot = try FileExport.ensureExportRoot(root)

            let id = UUID()
            let dirName = FileExport.taskPrefix + id.uuidString.lowercased()
            let taskDir = canonicalRoot.appendingPathComponent(dirName, isDirectory: true)
            guard taskDir.path.withCString({ Darwin.mkdir($0, 0o700) }) == 0 else {
                throw Fail("无法创建导出临时目录")
            }

            do {
                let fileURL = taskDir.appendingPathComponent(safeName, isDirectory: false)
                guard fileURL.lastPathComponent == safeName,
                      fileURL.standardized.deletingLastPathComponent().path == taskDir.standardized.path,
                      fileURL.standardized.path.hasPrefix(taskDir.standardized.path + "/") else {
                    throw Fail("导出文件路径越界")
                }

                let fd = fileURL.path.withCString {
                    Darwin.open($0, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode_t(0o600))
                }
                guard fd >= 0 else {
                    throw Fail("无法创建导出临时文件")
                }
                let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)

                let canonicalTaskDir = taskDir.resolvingSymlinksInPath().standardized
                let canonicalFile = fileURL.resolvingSymlinksInPath().standardized
                guard canonicalTaskDir.deletingLastPathComponent().path == canonicalRoot.path,
                      canonicalFile.deletingLastPathComponent().path == canonicalTaskDir.path,
                      canonicalFile.lastPathComponent == safeName else {
                    try? handle.close()
                    throw Fail("导出文件路径越界")
                }

                state = .writing(WritingSession(
                    id: id,
                    directory: canonicalTaskDir,
                    fileURL: canonicalFile,
                    handle: handle,
                    writtenBytes: 0
                ))
                return ReadyFile(id: id, directory: canonicalTaskDir, fileURL: canonicalFile, bytesWritten: 0)
            } catch {
                FileExport.removeTaskDirectory(taskDir, under: canonicalRoot)
                throw error
            }
        }

        /// 写入一块数据；末块关闭文件并切到 presenting 状态等待系统保存结果。
        /// 写入阶段发生任何错误都会立即关闭文件、删除临时目录并回到 idle。
        func write(base64: String?, last: Bool, onFinish: @escaping (FinishOutcome) -> Void = { _ in }) throws -> WriteOutcome {
            switch state {
            case .idle:
                throw Fail("尚未创建导出文件，请先开始导出")
            case .presenting:
                throw Fail("正在保存文件，请等待当前操作完成")
            case .writing(var session):
                do {
                    let chunk = try FileExport.decodeChunk(base64)
                    if chunk.isEmpty && !last {
                        throw Fail("文件数据块不能为空")
                    }
                    guard chunk.count <= maxFileBytes - session.writtenBytes else {
                        throw Fail("导出文件超过大小上限")
                    }
                    if !chunk.isEmpty {
                        guard let handle = session.handle else {
                            throw Fail("导出文件已关闭，请重新导出")
                        }
                        do {
                            try handle.write(contentsOf: chunk)
                        } catch {
                            throw Fail("写入导出文件失败，请检查设备可用空间后重试")
                        }
                        session.writtenBytes += chunk.count
                    }
                    if !last {
                        state = .writing(session)
                        return .more
                    }
                    guard session.writtenBytes > 0 else {
                        throw Fail("导出文件不能为空")
                    }
                    if let handle = session.handle {
                        session.handle = nil
                        do {
                            try handle.close()
                        } catch {
                            throw Fail("保存导出文件失败，请检查设备可用空间后重试")
                        }
                    }
                    let ready = ReadyFile(
                        id: session.id,
                        directory: session.directory,
                        fileURL: session.fileURL,
                        bytesWritten: session.writtenBytes
                    )
                    state = .presenting(PresentingSession(
                        id: session.id,
                        directory: session.directory,
                        fileURL: session.fileURL,
                        onFinish: onFinish
                    ))
                    return .ready(ready)
                } catch {
                    state = .idle
                    try? session.handle?.close()
                    session.handle = nil
                    FileExport.removeTaskDirectory(session.directory, under: root)
                    throw error
                }
            }
        }

        /// 按任务 ID 幂等结束系统保存阶段，先清理临时目录再通知调用方；重复或过期回调直接忽略
        @discardableResult
        func completePresentation(id: UUID, outcome: FinishOutcome) -> Bool {
            guard case .presenting(let session) = state, session.id == id else {
                return false
            }
            state = .idle
            FileExport.removeTaskDirectory(session.directory, under: root)
            session.onFinish(outcome)
            return true
        }

        /// 取消当前写入或弹出任务并清理临时目录。若打断了弹出阶段，返回被取消的任务 ID 供关闭弹窗
        @discardableResult
        func cancel() -> UUID? {
            switch state {
            case .idle:
                return nil
            case .writing(var session):
                state = .idle
                try? session.handle?.close()
                session.handle = nil
                FileExport.removeTaskDirectory(session.directory, under: root)
                return nil
            case .presenting(let session):
                state = .idle
                FileExport.removeTaskDirectory(session.directory, under: root)
                session.onFinish(.saved(false))
                return session.id
            }
        }

        /// 进入后台时放弃未完成的写入句柄与临时目录；已经打开的系统“文件”选择器保持交由系统与用户处理
        @discardableResult
        func abortWritingForBackground() -> Bool {
            guard case .writing(var session) = state else {
                return false
            }
            state = .idle
            try? session.handle?.close()
            session.handle = nil
            FileExport.removeTaskDirectory(session.directory, under: root)
            return true
        }

        /// 进程退出或插件释放时彻底清理任意活动任务的句柄与临时目录
        func abortForShutdown() {
            switch state {
            case .idle:
                return
            case .writing(var session):
                state = .idle
                try? session.handle?.close()
                session.handle = nil
                FileExport.removeTaskDirectory(session.directory, under: root)
            case .presenting(let session):
                state = .idle
                FileExport.removeTaskDirectory(session.directory, under: root)
                session.onFinish(.failed("应用已关闭，导出已取消"))
            }
        }

        /// 清理本根目录下非当前活动任务的残留目录
        func pruneStale() {
            let active: Set<String> = activeDirectoryName.map { [$0] } ?? []
            FileExport.pruneStale(in: root, excluding: active)
        }
    }
}

// MARK: - Capacitor 插件

/// 导出 Excel 等文件到 iOS 系统“存储到文件”。
///
/// 桥协议：
/// - `createFile({ name }) -> { ready: true }`
/// - `writeFile({ data, last }) -> {}`（中间块），末块关闭后弹出系统保存，返回 `{ saved: true }` 或 `{ saved: false }`
/// - `cancelFile() -> void`（放弃写入或关闭当前保存并清理临时目录）
@objc(FileExportPlugin)
public class FileExportPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "FileExportPlugin"
    public let jsName = "ErpFileExport"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "createFile", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "writeFile", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "cancelFile", returnType: CAPPluginReturnPromise),
    ]

    /// 文件读写与状态切换统一走专用串行队列，不阻塞主线程，也不与插件公共队列互相卡死
    private let queue = DispatchQueue(label: "erp.file-export", qos: .userInitiated)
    private let coordinator = FileExport.Coordinator()

    /// 跨队列同步当前允许弹出的任务 ID，防止 cancelFile 抢在主线程弹出之前完成时仍弹出过期界面
    private let stateLock = NSLock()
    private var activePresentationID: UUID?

    /// 仅在主线程访问的当前弹窗引用（picker 用 weak，避免在非主线程释放 UIViewController）
    private struct PresentedPicker {
        let id: UUID
        weak var picker: UIDocumentPickerViewController?
        let delegate: PickerDelegate
    }
    private var presented: PresentedPicker?
    private var observers: [NSObjectProtocol] = []

    override public func load() {
        super.load()
        if observers.isEmpty {
            let center = NotificationCenter.default
            observers.append(center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in
                self?.handleDidEnterBackground()
            })
            observers.append(center.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
                self?.handleDidBecomeActiveOnMain()
            })
            observers.append(center.addObserver(forName: UIApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
                self?.handleWillTerminate()
            })
        }
        queue.async { [weak self] in
            self?.coordinator.pruneStale()
        }
    }

    deinit {
        observers.forEach(NotificationCenter.default.removeObserver)
        observers.removeAll()
        stateLock.lock()
        activePresentationID = nil
        stateLock.unlock()
        coordinator.abortForShutdown()
    }

    @objc func createFile(_ call: CAPPluginCall) {
        let rawValue = call.getValue("name")
        let name = call.getString("name")
        queue.async { [weak self] in
            guard let self else {
                call.reject("导出服务已停止")
                return
            }
            if rawValue != nil && name == nil {
                if !self.coordinator.isIdle {
                    call.reject(self.coordinator.isPresenting ? "正在保存文件，请等待当前操作完成" : "正在导出另一个文件，请等待当前导出完成")
                } else {
                    call.reject("文件名格式无效")
                }
                return
            }
            do {
                _ = try self.coordinator.begin(fileName: name)
                call.resolve(["ready": true])
            } catch {
                call.reject(error.localizedDescription)
            }
        }
    }

    @objc func writeFile(_ call: CAPPluginCall) {
        let data = call.getString("data")
        let last = Self.parseLastFlag(call)
        queue.async { [weak self] in
            guard let self else {
                call.reject("导出服务已停止")
                return
            }
            guard let last else {
                if self.coordinator.isPresenting {
                    call.reject("正在保存文件，请等待当前操作完成")
                } else if self.coordinator.isWriting {
                    _ = self.coordinator.cancel()
                    call.reject("文件数据块参数无效")
                } else {
                    call.reject("尚未创建导出文件，请先开始导出")
                }
                return
            }
            do {
                let outcome = try self.coordinator.write(base64: data, last: last) { finish in
                    switch finish {
                    case .saved(let saved):
                        call.resolve(["saved": saved])
                    case .failed(let message):
                        call.reject(message)
                    }
                }
                switch outcome {
                case .more:
                    call.resolve([:])
                case .ready(let ready):
                    self.setActivePresentationID(ready.id)
                    DispatchQueue.main.async { [weak self] in
                        self?.presentPickerOnMain(id: ready.id, fileURL: ready.fileURL)
                    }
                }
            } catch {
                call.reject(error.localizedDescription)
            }
        }
    }

    @objc func cancelFile(_ call: CAPPluginCall) {
        queue.async { [weak self] in
            guard let self else {
                call.resolve()
                return
            }
            if let cancelledID = self.coordinator.cancel() {
                self.clearActivePresentationIDIfMatching(cancelledID)
                DispatchQueue.main.async { [weak self] in
                    self?.dismissPickerOnMain(id: cancelledID)
                }
            }
            call.resolve()
        }
    }

    // MARK: - 系统保存弹窗（主线程）

    private func presentPickerOnMain(id: UUID, fileURL: URL) {
        guard isActivePresentation(id) else { return }
        guard UIApplication.shared.applicationState != .background else {
            finishPresentation(id: id, outcome: .failed("应用在后台，无法打开系统保存界面，请返回应用后重试"))
            return
        }
        guard let presenter = resolvePresenterOnMain() else {
            finishPresentation(id: id, outcome: .failed("当前页面不可用，无法打开系统保存界面"))
            return
        }

        let picker = UIDocumentPickerViewController(forExporting: [fileURL], asCopy: true)
        picker.shouldShowFileExtensions = true
        picker.modalPresentationStyle = .formSheet

        let delegate = PickerDelegate { [weak self] outcome in
            self?.handlePickerEventOnMain(id: id, outcome: outcome)
        }
        picker.delegate = delegate
        picker.presentationController?.delegate = delegate

        // iPad 下即使系统将样式调整为 popover，也始终给出基于当前视图坐标系的锚点，防止崩溃
        if let popover = picker.popoverPresentationController, let sourceView = presenter.view {
            let safe = sourceView.safeAreaLayoutGuide.layoutFrame
            let rect = safe.isEmpty ? sourceView.bounds : safe
            popover.sourceView = sourceView
            popover.sourceRect = CGRect(x: rect.midX, y: rect.midY, width: 1, height: 1)
            popover.permittedArrowDirections = []
            popover.delegate = delegate
        }

        guard isActivePresentation(id) else { return }
        presented = PresentedPicker(id: id, picker: picker, delegate: delegate)

        presenter.present(picker, animated: true) { [weak self, weak picker] in
            guard let self else { return }
            if picker?.presentingViewController == nil {
                self.handlePickerEventOnMain(id: id, outcome: .failed("无法打开系统文件保存界面"))
            }
        }
    }

    private func resolvePresenterOnMain() -> UIViewController? {
        guard var presenter = bridge?.viewController else { return nil }
        while let next = presenter.presentedViewController {
            if next.isBeingDismissed || next.isBeingPresented || next is UIDocumentPickerViewController {
                return nil
            }
            presenter = next
        }
        guard let window = presenter.viewIfLoaded?.window,
              !presenter.isBeingDismissed,
              !presenter.isBeingPresented else {
            return nil
        }
        if let scene = window.windowScene,
           scene.activationState == .background || scene.activationState == .unattached {
            return nil
        }
        return presenter
    }

    private func handlePickerEventOnMain(id: UUID, outcome: FileExport.FinishOutcome) {
        if presented?.id == id {
            presented = nil
        }
        finishPresentation(id: id, outcome: outcome)
    }

    private func dismissPickerOnMain(id: UUID) {
        guard presented?.id == id else { return }
        let picker = presented?.picker
        presented = nil
        if let picker, picker.presentingViewController != nil, !picker.isBeingDismissed {
            picker.dismiss(animated: false)
        }
    }

    private func finishPresentation(id: UUID, outcome: FileExport.FinishOutcome) {
        clearActivePresentationIDIfMatching(id)
        queue.async { [weak self] in
            _ = self?.coordinator.completePresentation(id: id, outcome: outcome)
        }
    }

    // MARK: - 生命周期处理

    private func handleDidEnterBackground() {
        if let active = presented,
           active.picker == nil || (active.picker?.presentingViewController == nil && active.picker?.isBeingPresented == false) {
            handlePickerEventOnMain(id: active.id, outcome: .failed("系统保存界面已关闭，请重新导出"))
        }
        queue.async { [weak self] in
            _ = self?.coordinator.abortWritingForBackground()
        }
    }

    private func handleDidBecomeActiveOnMain() {
        guard let active = presented else { return }
        let hostAlive = bridge?.viewController?.viewIfLoaded?.window != nil
        guard let picker = active.picker else {
            handlePickerEventOnMain(id: active.id, outcome: .failed("系统保存界面已关闭，请重新导出"))
            return
        }
        if !hostAlive {
            if picker.presentingViewController != nil && !picker.isBeingDismissed {
                picker.dismiss(animated: false)
            }
            handlePickerEventOnMain(id: active.id, outcome: .failed("当前页面已关闭，导出已取消"))
            return
        }
        if picker.presentingViewController == nil && !picker.isBeingPresented {
            handlePickerEventOnMain(id: active.id, outcome: .saved(false))
        }
    }

    private func handleWillTerminate() {
        stateLock.lock()
        activePresentationID = nil
        stateLock.unlock()
        presented = nil
        queue.sync {
            coordinator.abortForShutdown()
        }
    }

    // MARK: - 辅助方法

    private static func parseLastFlag(_ call: CAPPluginCall) -> Bool? {
        guard let raw = call.getValue("last") else { return false }
        if let number = raw as? NSNumber {
            return CFGetTypeID(number) == CFBooleanGetTypeID() ? number.boolValue : nil
        }
        return raw as? Bool
    }

    private func setActivePresentationID(_ id: UUID) {
        stateLock.lock()
        activePresentationID = id
        stateLock.unlock()
    }

    private func isActivePresentation(_ id: UUID) -> Bool {
        stateLock.lock()
        let match = activePresentationID == id
        stateLock.unlock()
        return match
    }

    private func clearActivePresentationIDIfMatching(_ id: UUID) {
        stateLock.lock()
        if activePresentationID == id {
            activePresentationID = nil
        }
        stateLock.unlock()
    }
}

/// 单次保存弹窗的独立代理，避免跨任务串扰与循环引用
private final class PickerDelegate: NSObject, UIDocumentPickerDelegate, UIPopoverPresentationControllerDelegate {
    private let onFinish: (FileExport.FinishOutcome) -> Void

    init(onFinish: @escaping (FileExport.FinishOutcome) -> Void) {
        self.onFinish = onFinish
    }

    func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
        onFinish(.saved(true))
    }

    func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        onFinish(.saved(false))
    }

    func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
        onFinish(.saved(false))
    }
}
