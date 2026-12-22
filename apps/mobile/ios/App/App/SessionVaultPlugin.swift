import Foundation
import Security
import Capacitor

/// iOS 登录凭证保险库的核心逻辑，独立于 Capacitor 便于注入 mock 做检查。
///
/// 凭证按服务器根地址隔离，仅存于本应用专属 Keychain service 的单条非同步、
/// 仅本机解锁后可用记录中；不接触面容 ID 登录记录或其他服务，不遍历系统记录。
final class SessionVault {
    /// 新建专属 service，与面容 ID 登录（erp.face-login）完全隔离。
    static let service = "erp.session-vault.v1"
    static let account = "current"
    static let maxServerLength = 512
    static let maxTokenLength = 4096

    #if DEBUG
    static let isDebugBuild = true
    #else
    static let isDebugBuild = false
    #endif

    enum Operation: Equatable {
        case read
        case write
        case clear
    }

    enum Failure: LocalizedError, Equatable {
        case invalidParameter
        case invalidServer(debug: Bool)
        case invalidToken
        case corruptedRecord
        case storageFailure(operation: Operation, status: OSStatus)
        case cancelled

        var errorDescription: String? {
            switch self {
            case .invalidParameter:
                return "参数格式不正确"
            case .invalidServer(let debug):
                if debug {
                    return "服务器地址无效，仅支持 HTTPS 根地址，调试模式仅额外支持 http://localhost 或 http://127.0.0.1"
                }
                return "服务器地址无效，仅支持 HTTPS 根地址"
            case .invalidToken:
                return "登录凭证格式无效"
            case .corruptedRecord:
                return "设备的登录状态已损坏，无法读取"
            case .storageFailure(let operation, let status):
                switch operation {
                case .read:
                    return "无法读取设备的登录状态（错误码：\(status)）"
                case .write:
                    return "无法保存设备的登录状态（错误码：\(status)）"
                case .clear:
                    return "无法清除设备的登录状态（错误码：\(status)）"
                }
            case .cancelled:
                return "登录状态操作已取消"
            }
        }
    }

    struct RestoreResult: Equatable {
        let debug: Bool
        let token: String?

        var payload: [String: Any] {
            if let token {
                return ["debug": debug, "token": token]
            }
            return ["debug": debug]
        }
    }

    protocol KeychainClient: AnyObject {
        func copyMatching(_ query: [String: Any]) -> (OSStatus, Data?)
        func add(_ item: [String: Any]) -> OSStatus
        func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus
        func delete(_ query: [String: Any]) -> OSStatus
    }

    final class SystemKeychain: KeychainClient {
        func copyMatching(_ query: [String: Any]) -> (OSStatus, Data?) {
            var output: CFTypeRef?
            let status = SecItemCopyMatching(query as CFDictionary, &output)
            return (status, output as? Data)
        }

        func add(_ item: [String: Any]) -> OSStatus {
            SecItemAdd(item as CFDictionary, nil)
        }

        func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
            SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        }

        func delete(_ query: [String: Any]) -> OSStatus {
            SecItemDelete(query as CFDictionary)
        }
    }

    /// 串行后台执行器：避免阻塞主线程与并发竞争，并在取消或释放时安全中止未开始的任务。
    final class Runner {
        private final class Ticket {
            private let lock = NSLock()
            private var settled = false
            private var onCancel: (() -> Void)?

            init(onCancel: @escaping () -> Void) {
                self.onCancel = onCancel
            }

            func complete(_ finish: () -> Void) {
                lock.lock()
                guard !settled else {
                    lock.unlock()
                    return
                }
                settled = true
                onCancel = nil
                lock.unlock()
                finish()
            }

            func cancel() {
                lock.lock()
                guard !settled else {
                    lock.unlock()
                    return
                }
                settled = true
                let handler = onCancel
                onCancel = nil
                lock.unlock()
                handler?()
            }
        }

        private let queue = DispatchQueue(label: "erp.session-vault", qos: .userInitiated)
        private let lock = NSLock()
        private var cancelled = false
        private var pending: [UUID: Ticket] = [:]

        deinit {
            cancelAll()
        }

        func cancelAll() {
            let tickets: [Ticket]
            lock.lock()
            cancelled = true
            tickets = Array(pending.values)
            pending.removeAll()
            lock.unlock()
            for ticket in tickets {
                ticket.cancel()
            }
        }

        func submit<T>(
            _ work: @escaping () throws -> T,
            completion: @escaping (Result<T, Error>) -> Void
        ) {
            let id = UUID()
            let ticket = Ticket {
                completion(.failure(Failure.cancelled))
            }

            lock.lock()
            if cancelled {
                lock.unlock()
                ticket.cancel()
                return
            }
            pending[id] = ticket
            lock.unlock()

            queue.async { [weak self, ticket, id] in
                guard let cancelledBefore = self?.isCancelled, !cancelledBefore else {
                    self?.removeTicket(id)
                    ticket.cancel()
                    return
                }
                let result: Result<T, Error>
                do {
                    result = .success(try work())
                } catch {
                    result = .failure(error)
                }
                guard let runner = self else {
                    ticket.cancel()
                    return
                }
                if runner.finishTicket(id) {
                    ticket.cancel()
                } else {
                    ticket.complete {
                        completion(result)
                    }
                }
            }
        }

        private var isCancelled: Bool {
            lock.lock()
            defer { lock.unlock() }
            return cancelled
        }

        private func removeTicket(_ id: UUID) {
            lock.lock()
            pending.removeValue(forKey: id)
            lock.unlock()
        }

        private func finishTicket(_ id: UUID) -> Bool {
            lock.lock()
            pending.removeValue(forKey: id)
            let stopped = cancelled
            lock.unlock()
            return stopped
        }
    }

    private struct Record: Codable, Equatable {
        let v: Int
        let server: String
        let token: String
    }

    let debug: Bool
    private let keychain: KeychainClient
    private let lock = NSLock()

    init(keychain: KeychainClient = SystemKeychain(), debug: Bool = SessionVault.isDebugBuild) {
        self.keychain = keychain
        self.debug = debug
    }

    /// 解析来自 JS 桥的服务器地址参数：缺失或 null 按空字符串处理，其他非字符串类型拒绝。
    static func parseServerOption(_ raw: Any?) throws -> String {
        guard let raw, !(raw is NSNull) else { return "" }
        guard let value = raw as? String else { throw Failure.invalidParameter }
        return value
    }

    /// 解析来自 JS 桥的凭证参数：缺失或 null 表示清理，其他非字符串类型拒绝。
    static func parseTokenOption(_ raw: Any?) throws -> String? {
        guard let raw, !(raw is NSNull) else { return nil }
        guard let value = raw as? String else { throw Failure.invalidParameter }
        return value
    }

    /// 仅接受标准根地址（https://主机[:端口]）；DEBUG 模式额外允许 http://localhost[:端口] 与 http://127.0.0.1[:端口]。
    static func isValidServer(_ server: String, debug: Bool) -> Bool {
        guard !server.isEmpty, server.utf8.count <= maxServerLength else { return false }
        for byte in server.utf8 {
            guard byte > 0x20, byte < 0x7F else { return false }
            switch byte {
            case UInt8(ascii: "\\"), UInt8(ascii: "@"), UInt8(ascii: "%"), UInt8(ascii: "?"), UInt8(ascii: "#"):
                return false
            default:
                break
            }
        }
        guard let components = URLComponents(string: server),
              let scheme = components.scheme,
              let host = components.host,
              !host.isEmpty,
              components.user == nil,
              components.password == nil,
              components.path.isEmpty,
              components.query == nil,
              components.fragment == nil else {
            return false
        }
        let allowedHost: Bool
        if scheme == "https" {
            allowedHost = isValidHost(host)
        } else if debug && scheme == "http" {
            allowedHost = host == "localhost" || host == "127.0.0.1"
        } else {
            allowedHost = false
        }
        guard allowedHost else { return false }

        if let port = components.port {
            guard (1...65535).contains(port) else { return false }
            return server == "\(scheme)://\(host):\(port)"
        }
        return server == "\(scheme)://\(host)"
    }

    /// 凭证必须为非空可见 ASCII 字符串，禁止空白、控制字符或超长内容。
    static func isValidToken(_ token: String) -> Bool {
        guard !token.isEmpty, token.utf8.count <= maxTokenLength else { return false }
        return token.utf8.allSatisfy { $0 > 0x20 && $0 < 0x7F }
    }

    /// 读取指定服务器根地址的登录凭证。
    /// DEBUG 下允许空地址启动（清理遗留记录后返回无数据）；切换服务器时仅清理本服务记录并返回无数据。
    func restore(server: String) throws -> RestoreResult {
        lock.lock()
        defer { lock.unlock() }

        if server.isEmpty {
            guard debug else {
                throw Failure.invalidServer(debug: false)
            }
            try clearLocked()
            return RestoreResult(debug: true, token: nil)
        }

        guard Self.isValidServer(server, debug: debug) else {
            throw Failure.invalidServer(debug: debug)
        }

        let (status, data) = keychain.copyMatching(readQuery)
        switch status {
        case errSecItemNotFound:
            return RestoreResult(debug: debug, token: nil)
        case errSecSuccess:
            guard let data, !data.isEmpty, let record = decodeRecord(data) else {
                throw Failure.corruptedRecord
            }
            guard record.server == server else {
                try clearLocked()
                return RestoreResult(debug: debug, token: nil)
            }
            guard Self.isValidToken(record.token) else {
                throw Failure.corruptedRecord
            }
            return RestoreResult(debug: debug, token: record.token)
        default:
            throw Failure.storageFailure(operation: .read, status: status)
        }
    }

    /// 写入或清除当前登录凭证。相同地址与凭证重复写入时跳过冗余写操作；token 为 nil 时仅清理本服务记录。
    func store(server: String, token: String?) throws {
        lock.lock()
        defer { lock.unlock() }

        guard let token else {
            try clearLocked()
            return
        }

        guard Self.isValidServer(server, debug: debug) else {
            throw Failure.invalidServer(debug: debug)
        }
        guard Self.isValidToken(token) else {
            throw Failure.invalidToken
        }

        let encoded = try encodeRecord(Record(v: 1, server: server, token: token))
        let (readStatus, existingData) = keychain.copyMatching(readQuery)
        switch readStatus {
        case errSecSuccess:
            if existingData == encoded {
                return
            }
            let updateStatus = keychain.update(baseQuery, attributes: writeAttributes(for: encoded))
            if updateStatus == errSecSuccess {
                return
            }
            if updateStatus == errSecItemNotFound {
                try addOrUpdateLocked(encoded)
                return
            }
            throw Failure.storageFailure(operation: .write, status: updateStatus)
        case errSecItemNotFound:
            try addOrUpdateLocked(encoded)
        default:
            throw Failure.storageFailure(operation: .write, status: readStatus)
        }
    }

    // MARK: - Keychain 查询与编解码

    private var baseQuery: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Self.service,
            kSecAttrAccount as String: Self.account,
            kSecAttrSynchronizable as String: kCFBooleanFalse!,
        ]
    }

    private var readQuery: [String: Any] {
        var query = baseQuery
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        query[kSecReturnData as String] = kCFBooleanTrue!
        return query
    }

    private func writeAttributes(for data: Data) -> [String: Any] {
        [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
    }

    private func addItem(for data: Data) -> [String: Any] {
        var item = baseQuery
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        item[kSecValueData as String] = data
        return item
    }

    private func addOrUpdateLocked(_ data: Data) throws {
        let addStatus = keychain.add(addItem(for: data))
        if addStatus == errSecSuccess {
            return
        }
        if addStatus == errSecDuplicateItem {
            let updateStatus = keychain.update(baseQuery, attributes: writeAttributes(for: data))
            if updateStatus == errSecSuccess {
                return
            }
            throw Failure.storageFailure(operation: .write, status: updateStatus)
        }
        throw Failure.storageFailure(operation: .write, status: addStatus)
    }

    private func clearLocked() throws {
        let status = keychain.delete(baseQuery)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw Failure.storageFailure(operation: .clear, status: status)
        }
    }

    private func encodeRecord(_ record: Record) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        do {
            return try encoder.encode(record)
        } catch {
            throw Failure.storageFailure(operation: .write, status: errSecParam)
        }
    }

    private func decodeRecord(_ data: Data) -> Record? {
        guard let record = try? JSONDecoder().decode(Record.self, from: data), record.v == 1 else {
            return nil
        }
        return record
    }

    private static func isValidHost(_ host: String) -> Bool {
        guard !host.isEmpty, host.utf8.count <= 253 else { return false }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        guard !labels.isEmpty else { return false }
        for label in labels {
            guard (1...63).contains(label.utf8.count),
                  let first = label.utf8.first,
                  let last = label.utf8.last,
                  isLowerAlphaNum(first),
                  isLowerAlphaNum(last),
                  label.utf8.allSatisfy({ isLowerAlphaNum($0) || $0 == UInt8(ascii: "-") }) else {
                return false
            }
        }
        if let last = labels.last, last.utf8.allSatisfy(isDigit) {
            guard labels.count == 4 else { return false }
            for label in labels {
                guard label.utf8.allSatisfy(isDigit),
                      label.utf8.count == 1 || label.utf8.first != UInt8(ascii: "0"),
                      let octet = Int(label),
                      (0...255).contains(octet) else {
                    return false
                }
            }
        }
        return true
    }

    private static func isDigit(_ byte: UInt8) -> Bool {
        byte >= UInt8(ascii: "0") && byte <= UInt8(ascii: "9")
    }

    private static func isLowerAlphaNum(_ byte: UInt8) -> Bool {
        isDigit(byte) || (byte >= UInt8(ascii: "a") && byte <= UInt8(ascii: "z"))
    }
}

// MARK: - Capacitor 插件

/// iOS 自有登录凭证存储插件。方法：restore({server})、store({server, token})。
@objc(SessionVaultPlugin)
public class SessionVaultPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SessionVaultPlugin"
    public let jsName = "ErpSessionVault"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "restore", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "store", returnType: CAPPluginReturnPromise),
    ]

    private let vault: SessionVault
    private let runner = SessionVault.Runner()

    public override init() {
        self.vault = SessionVault()
        super.init()
    }

    init(vault: SessionVault) {
        self.vault = vault
        super.init()
    }

    deinit {
        runner.cancelAll()
    }

    @objc func restore(_ call: CAPPluginCall) {
        let server: String
        do {
            server = try SessionVault.parseServerOption(call.options?["server"])
        } catch {
            call.reject(Self.errorMessage(for: error))
            return
        }
        let vault = self.vault
        runner.submit({ try vault.restore(server: server) }) { result in
            switch result {
            case .success(let restored):
                call.resolve(restored.payload)
            case .failure(let error):
                call.reject(Self.errorMessage(for: error))
            }
        }
    }

    @objc func store(_ call: CAPPluginCall) {
        let server: String
        let token: String?
        do {
            server = try SessionVault.parseServerOption(call.options?["server"])
            token = try SessionVault.parseTokenOption(call.options?["token"])
        } catch {
            call.reject(Self.errorMessage(for: error))
            return
        }
        let vault = self.vault
        runner.submit({ try vault.store(server: server, token: token) }) { result in
            switch result {
            case .success:
                call.resolve([:])
            case .failure(let error):
                call.reject(Self.errorMessage(for: error))
            }
        }
    }

    private static func errorMessage(for error: Error) -> String {
        if let failure = error as? SessionVault.Failure, let message = failure.errorDescription {
            return message
        }
        return "设备的登录状态操作失败"
    }
}
