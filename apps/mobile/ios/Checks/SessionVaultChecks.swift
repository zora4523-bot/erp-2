import Foundation
import Security
import Capacitor

/// SessionVaultPlugin 的离线检查（仅使用内存 mock、纯函数与合成标记，不访问系统钥匙串或弹窗）。
enum SessionVaultChecks {
    private struct CheckError: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    private struct KeychainKey: Hashable {
        let service: String
        let account: String
        let synchronizable: Bool
    }

    private struct KeychainEntry {
        var data: Data
        var accessible: String
    }

    /// 内存钥匙串替身：严格校验每一次查询与写入的属性约束，禁止宽泛删除或遍历系统记录。
    private final class MockKeychain: SessionVault.KeychainClient {
        private var entries: [KeychainKey: KeychainEntry] = [:]
        var readCount = 0
        var addCount = 0
        var updateCount = 0
        var deleteCount = 0
        var violations: [String] = []

        var forcedReadStatus: OSStatus?
        var forcedAddStatus: OSStatus?
        var forcedUpdateStatus: OSStatus?
        var forcedDeleteStatus: OSStatus?
        var simulateDuplicateOnAddOnce = false
        var onRead: (() -> Void)?

        func seedForeign(service: String, account: String, text: String) {
            let key = KeychainKey(service: service, account: account, synchronizable: false)
            entries[key] = KeychainEntry(
                data: Data(text.utf8),
                accessible: kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly as String
            )
        }

        func seedRawVaultData(_ data: Data) {
            let key = KeychainKey(
                service: SessionVault.service,
                account: SessionVault.account,
                synchronizable: false
            )
            entries[key] = KeychainEntry(
                data: data,
                accessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String
            )
        }

        func entry(service: String, account: String) -> KeychainEntry? {
            entries[KeychainKey(service: service, account: account, synchronizable: false)]
        }

        func count(forService service: String) -> Int {
            entries.keys.filter { $0.service == service }.count
        }

        func copyMatching(_ query: [String: Any]) -> (OSStatus, Data?) {
            readCount += 1
            onRead?()
            guard let key = validateScopedQuery(query, operation: "copyMatching") else {
                return (errSecParam, nil)
            }
            if let limit = query[kSecMatchLimit as String] as? String {
                if limit != (kSecMatchLimitOne as String) {
                    violations.append("copyMatching 使用了非单条限制：\(limit)")
                    return (errSecParam, nil)
                }
            } else {
                violations.append("copyMatching 缺少 kSecMatchLimitOne")
                return (errSecParam, nil)
            }
            if !isCFBool(query[kSecReturnData as String], expected: true) {
                violations.append("copyMatching 缺少 kSecReturnData=true")
                return (errSecParam, nil)
            }
            if let forced = forcedReadStatus {
                return (forced, nil)
            }
            guard let found = entries[key] else {
                return (errSecItemNotFound, nil)
            }
            return (errSecSuccess, found.data)
        }

        func add(_ item: [String: Any]) -> OSStatus {
            addCount += 1
            guard let key = validateScopedQuery(item, operation: "add") else {
                return errSecParam
            }
            if item[kSecMatchLimit as String] != nil || item[kSecReturnData as String] != nil {
                violations.append("add 不应包含查询限定字段")
                return errSecParam
            }
            guard let accessible = item[kSecAttrAccessible as String] as? String,
                  accessible == (kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String) else {
                violations.append("add 保护等级不是 kSecAttrAccessibleWhenUnlockedThisDeviceOnly")
                return errSecParam
            }
            guard let data = item[kSecValueData as String] as? Data else {
                violations.append("add 缺少 kSecValueData")
                return errSecParam
            }
            if item[kSecAttrLabel as String] != nil || item[kSecAttrDescription as String] != nil {
                violations.append("add 不应写入明文元数据属性")
                return errSecParam
            }
            if let forced = forcedAddStatus {
                return forced
            }
            if simulateDuplicateOnAddOnce {
                simulateDuplicateOnAddOnce = false
                entries[key] = KeychainEntry(data: Data("{\"v\":1,\"server\":\"https://race.example.com\",\"token\":\"syn-race-old\"}".utf8), accessible: accessible)
                return errSecDuplicateItem
            }
            if entries[key] != nil {
                return errSecDuplicateItem
            }
            entries[key] = KeychainEntry(data: data, accessible: accessible)
            return errSecSuccess
        }

        func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
            updateCount += 1
            guard let key = validateScopedQuery(query, operation: "update") else {
                return errSecParam
            }
            if query[kSecMatchLimit as String] != nil || query[kSecReturnData as String] != nil {
                violations.append("update 查询不应包含匹配或返回字段")
                return errSecParam
            }
            if attributes[kSecClass as String] != nil || attributes[kSecAttrSynchronizable as String] != nil {
                violations.append("update 属性包含非法固定字段")
                return errSecParam
            }
            guard let accessible = attributes[kSecAttrAccessible as String] as? String,
                  accessible == (kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String) else {
                violations.append("update 保护等级不是 kSecAttrAccessibleWhenUnlockedThisDeviceOnly")
                return errSecParam
            }
            guard let data = attributes[kSecValueData as String] as? Data else {
                violations.append("update 缺少 kSecValueData")
                return errSecParam
            }
            if let forced = forcedUpdateStatus {
                return forced
            }
            guard entries[key] != nil else {
                return errSecItemNotFound
            }
            entries[key] = KeychainEntry(data: data, accessible: accessible)
            return errSecSuccess
        }

        func delete(_ query: [String: Any]) -> OSStatus {
            deleteCount += 1
            guard let key = validateScopedQuery(query, operation: "delete") else {
                return errSecParam
            }
            if query[kSecMatchLimit as String] != nil || query[kSecReturnData as String] != nil || query[kSecValueData as String] != nil {
                violations.append("delete 查询包含多余字段")
                return errSecParam
            }
            if let forced = forcedDeleteStatus {
                return forced
            }
            if entries.removeValue(forKey: key) != nil {
                return errSecSuccess
            }
            return errSecItemNotFound
        }

        private func validateScopedQuery(_ query: [String: Any], operation: String) -> KeychainKey? {
            guard let secClass = query[kSecClass as String] as? String,
                  secClass == (kSecClassGenericPassword as String) else {
                violations.append("\(operation) 缺少 kSecClassGenericPassword")
                return nil
            }
            guard let service = query[kSecAttrService as String] as? String, !service.isEmpty else {
                violations.append("\(operation) 缺少专属 service")
                return nil
            }
            if service == "erp.face-login" || service != SessionVault.service {
                violations.append("\(operation) 访问了非专属 service：\(service)")
                return nil
            }
            guard let account = query[kSecAttrAccount as String] as? String,
                  account == SessionVault.account else {
                violations.append("\(operation) 未限定专属 account")
                return nil
            }
            guard isCFBool(query[kSecAttrSynchronizable as String], expected: false) else {
                violations.append("\(operation) 未显式禁用同步（kSecAttrSynchronizable=false）")
                return nil
            }
            return KeychainKey(service: service, account: account, synchronizable: false)
        }

        private func isCFBool(_ raw: Any?, expected: Bool) -> Bool {
            guard let raw else { return false }
            let target: CFBoolean = expected ? kCFBooleanTrue : kCFBooleanFalse
            return CFEqual(raw as CFTypeRef, target)
        }
    }

    static func run() throws {
        try checkServerValidation()
        try checkEmptyServerStartup()
        try checkAttributesAndServiceIsolation()
        try checkServerIsolationAndSwitching()
        try checkClearAndLogout()
        try checkAntiDuplicateWriteAndRaceRecovery()
        try checkFailureConditionsAndNoSecretLeak()
        try checkOptionParsing()
        try checkRunnerSerializationAndCancellation()
        try checkPluginMetadata()
        try checkPluginBridgeCalls()
    }

    // MARK: - 具体检查项

    private static func checkServerValidation() throws {
        let validHttps = [
            "https://erp.example.com",
            "https://erp.example.com:8443",
            "https://erp.example.com:443",
            "https://a-1.b-2.example.com",
            "https://127.0.0.1:8443",
            "https://localhost:8443",
        ]
        for addr in validHttps {
            try expect(SessionVault.isValidServer(addr, debug: false), "正式模式应接受 HTTPS 根地址：\(addr)")
            try expect(SessionVault.isValidServer(addr, debug: true), "调试模式应接受 HTTPS 根地址：\(addr)")
        }

        let debugLoopback = [
            "http://localhost",
            "http://localhost:8000",
            "http://127.0.0.1",
            "http://127.0.0.1:8000",
        ]
        for addr in debugLoopback {
            try expect(SessionVault.isValidServer(addr, debug: true), "调试模式应接受本机地址：\(addr)")
            try expect(!SessionVault.isValidServer(addr, debug: false), "正式模式必须拒绝 HTTP 本机地址：\(addr)")
        }

        let alwaysInvalid = [
            "",
            " ",
            " https://erp.example.com",
            "https://erp.example.com ",
            "https://erp.example.com\n",
            "http://erp.example.com",
            "http://192.168.1.5:8000",
            "http://localhost.example.com",
            "http://127.0.0.1.example.com",
            "http://127.0.0.2:8000",
            "http://0.0.0.0:8000",
            "http://[::1]:8000",
            "http://LOCALHOST:8000",
            "HTTPS://erp.example.com",
            "https://ERP.example.com",
            "https://erp.example.com/",
            "https://erp.example.com/api",
            "https://erp.example.com?x=1",
            "https://erp.example.com?",
            "https://erp.example.com#top",
            "https://erp.example.com#",
            "https://user@erp.example.com",
            "https://user:pass@erp.example.com",
            "https://@erp.example.com",
            "https://erp.example.com:",
            "https://erp.example.com:0",
            "https://erp.example.com:65536",
            "https://erp.example.com:08443",
            "https://999.999.999.999",
            "https://127.0.0.01",
            "https://a.123",
            "https://..",
            "https://-bad.example.com",
            "https://bad-.example.com",
            "https://bad..example.com",
            "https://erp.example.com.",
            "https://",
            "http://",
            "file:///data",
            "capacitor://localhost",
            "ftp://erp.example.com",
            "javascript:alert(1)",
        ]
        for addr in alwaysInvalid {
            try expect(!SessionVault.isValidServer(addr, debug: true), "调试模式应拒绝非法地址：\(addr)")
            try expect(!SessionVault.isValidServer(addr, debug: false), "正式模式应拒绝非法地址：\(addr)")
        }
    }

    private static func checkEmptyServerStartup() throws {
        let mock = MockKeychain()
        mock.seedForeign(service: "erp.face-login", account: "https://one.example.com|1", text: "syn-face-key")

        let debugVault = SessionVault(keychain: mock, debug: true)
        let emptyBoot = try debugVault.restore(server: "")
        try expect(emptyBoot == SessionVault.RestoreResult(debug: true, token: nil), "DEBUG 空地址启动应允许无数据")
        try expect(emptyBoot.payload["debug"] as? Bool == true && emptyBoot.payload["token"] == nil, "无数据时 payload 不应包含 token")

        // DEBUG 下已有旧记录时，空地址启动应清理自身记录并返回无数据，不动面容记录
        try debugVault.store(server: "http://127.0.0.1:8000", token: "syn-debug-tok-001")
        let clearedBoot = try debugVault.restore(server: "")
        try expect(clearedBoot == SessionVault.RestoreResult(debug: true, token: nil), "DEBUG 空地址启动应返回无数据")
        let afterClear = try debugVault.restore(server: "http://127.0.0.1:8000")
        try expect(afterClear.token == nil, "DEBUG 空地址启动后旧凭证应已清理")
        try expect(mock.entry(service: "erp.face-login", account: "https://one.example.com|1") != nil, "不得触碰面容登录记录")

        // 正式模式空地址启动必须拒绝
        let releaseVault = SessionVault(keychain: mock, debug: false)
        try expectFailure(
            { _ = try releaseVault.restore(server: "") },
            expected: .invalidServer(debug: false),
            context: "正式模式空地址 restore 应拒绝"
        )

        // 无论调试或正式模式，空地址写入非空凭证都必须拒绝且不写入
        let writesBefore = mock.addCount + mock.updateCount
        try expectFailure(
            { try debugVault.store(server: "", token: "syn-empty-write") },
            expected: .invalidServer(debug: true),
            context: "调试模式空地址写入凭证应拒绝"
        )
        try expectFailure(
            { try releaseVault.store(server: "", token: "syn-empty-write") },
            expected: .invalidServer(debug: false),
            context: "正式模式空地址写入凭证应拒绝"
        )
        try expect(mock.addCount + mock.updateCount == writesBefore, "空地址写入失败时不得触碰存储")
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkAttributesAndServiceIsolation() throws {
        try expect(SessionVault.service != "erp.face-login", "必须使用新建专属 service，不能复用 erp.face-login")
        try expect(!SessionVault.service.isEmpty, "service 不能为空")

        let mock = MockKeychain()
        mock.seedForeign(service: "erp.face-login", account: "https://one.example.com|42", text: "syn-face-secret")
        mock.seedForeign(service: "com.other.synthetic", account: "other-slot", text: "syn-other-secret")

        let vault = SessionVault(keychain: mock, debug: false)
        let server = "https://one.example.com"
        let token = "syn-tok-alpha-001"
        try vault.store(server: server, token: token)

        guard let stored = mock.entry(service: SessionVault.service, account: SessionVault.account) else {
            throw CheckError("专属 service 下未写入记录")
        }
        try expect(
            stored.accessible == (kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String),
            "必须使用 kSecAttrAccessibleWhenUnlockedThisDeviceOnly 保护等级"
        )
        try expect(mock.count(forService: SessionVault.service) == 1, "专属 service 下只应有 1 条记录")

        let restored = try vault.restore(server: server)
        try expect(restored == SessionVault.RestoreResult(debug: false, token: token), "同地址应还原出原凭证")
        try expect(restored.payload["debug"] as? Bool == false, "正式模式 debug 字段应为 false")
        try expect(restored.payload["token"] as? String == token, "payload 应包含还原出的凭证")

        try expect(
            mock.entry(service: "erp.face-login", account: "https://one.example.com|42")?.data == Data("syn-face-secret".utf8),
            "面容登录记录必须完好无损"
        )
        try expect(
            mock.entry(service: "com.other.synthetic", account: "other-slot")?.data == Data("syn-other-secret".utf8),
            "其他服务记录必须完好无损"
        )
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkServerIsolationAndSwitching() throws {
        let mock = MockKeychain()
        mock.seedForeign(service: "erp.face-login", account: "https://one.example.com|1", text: "syn-face-keep")
        let vault = SessionVault(keychain: mock, debug: false)

        // 写入 A 后用 B 读取：必须返回无数据并清理自身旧记录，回到 A 也不再恢复
        try vault.store(server: "https://one.example.com", token: "syn-tok-server-a")
        let switched = try vault.restore(server: "https://two.example.com")
        try expect(switched == SessionVault.RestoreResult(debug: false, token: nil), "不同地址不得读出原凭证")
        let backToOne = try vault.restore(server: "https://one.example.com")
        try expect(backToOne.token == nil, "切换地址后旧地址记录应已清理")
        try expect(mock.entry(service: "erp.face-login", account: "https://one.example.com|1") != nil, "切换地址不得清理面容记录")

        // 同域名不同端口也必须隔离
        try vault.store(server: "https://one.example.com:8443", token: "syn-tok-port-8443")
        let diffPort = try vault.restore(server: "https://one.example.com")
        try expect(diffPort.token == nil, "不同端口必须隔离")

        // 写入非法地址时不得破坏当前已保存的有效记录
        try vault.store(server: "https://one.example.com", token: "syn-tok-stay")
        try expectFailure(
            { try vault.store(server: "http://evil.example.com", token: "syn-tok-evil") },
            expected: .invalidServer(debug: false),
            context: "非法地址写入必须拒绝"
        )
        let stillValid = try vault.restore(server: "https://one.example.com")
        try expect(stillValid.token == "syn-tok-stay", "非法写入被拒后原有效凭证不得被破坏")

        // 切换到新服务器写入：覆盖原记录，不留多条副本
        try vault.store(server: "https://two.example.com", token: "syn-tok-server-b")
        try expect(mock.count(forService: SessionVault.service) == 1, "切换写入后只应保留 1 条自身记录")
        try expect(try vault.restore(server: "https://two.example.com").token == "syn-tok-server-b", "新服务器应能读出新凭证")

        // DEBUG 下 localhost 与 127.0.0.1 也按地址隔离
        let debugVault = SessionVault(keychain: mock, debug: true)
        try debugVault.store(server: "http://127.0.0.1:8000", token: "syn-tok-loopback")
        try expect(try debugVault.restore(server: "http://127.0.0.1:8000").token == "syn-tok-loopback", "DEBUG 本机 IP 应可读写")
        try expect(try debugVault.restore(server: "http://localhost:8000").token == nil, "127.0.0.1 与 localhost 必须按地址隔离")
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkClearAndLogout() throws {
        let mock = MockKeychain()
        mock.seedForeign(service: "erp.face-login", account: "https://one.example.com|7", text: "syn-face-intact")
        let vault = SessionVault(keychain: mock, debug: false)

        try vault.store(server: "https://one.example.com", token: "syn-tok-logout")
        try vault.store(server: "https://one.example.com", token: nil)
        try expect(mock.entry(service: SessionVault.service, account: SessionVault.account) == nil, "退出登录应清理自身记录")
        try expect(try vault.restore(server: "https://one.example.com").token == nil, "清理后应返回无数据")
        try expect(mock.entry(service: "erp.face-login", account: "https://one.example.com|7") != nil, "退出登录不得清理面容记录")

        // 重复退出应幂等成功
        try vault.store(server: "https://one.example.com", token: nil)
        try vault.store(server: "", token: nil)
        try expect(mock.entry(service: "erp.face-login", account: "https://one.example.com|7") != nil, "重复清理不得影响面容记录")
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkAntiDuplicateWriteAndRaceRecovery() throws {
        let mock = MockKeychain()
        let vault = SessionVault(keychain: mock, debug: false)
        let server = "https://one.example.com"

        // 首次写入走 add
        try vault.store(server: server, token: "syn-tok-dup-1")
        try expect(mock.addCount == 1 && mock.updateCount == 0, "首次写入应只执行一次 add")

        // 相同地址与相同凭证重复写入应直接跳过，不产生冗余写操作
        try vault.store(server: server, token: "syn-tok-dup-1")
        try vault.store(server: server, token: "syn-tok-dup-1")
        try expect(mock.addCount == 1 && mock.updateCount == 0, "相同凭证重复写入应防重复写")
        try expect(mock.count(forService: SessionVault.service) == 1, "只应存在 1 条记录")

        // 凭证更新应走 update 而非制造重复项
        try vault.store(server: server, token: "syn-tok-dup-2")
        try expect(mock.addCount == 1 && mock.updateCount == 1, "换新凭证应走单次 update")
        try expect(try vault.restore(server: server).token == "syn-tok-dup-2", "更新后应读出最新凭证")

        // 模拟并发竞态导致的 errSecDuplicateItem，应自动回退到 update 成功
        try vault.store(server: server, token: nil)
        mock.simulateDuplicateOnAddOnce = true
        try vault.store(server: server, token: "syn-tok-race-win")
        try expect(try vault.restore(server: server).token == "syn-tok-race-win", "遇到 errSecDuplicateItem 应更新成功")
        try expect(mock.count(forService: SessionVault.service) == 1, "竞态恢复后仍只保留 1 条记录")
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkFailureConditionsAndNoSecretLeak() throws {
        let mock = MockKeychain()
        let vault = SessionVault(keychain: mock, debug: false)
        let server = "https://secret-host.example.com"
        let secret = "syn-secret-do-not-leak-999"

        // 读取失败不得静默降级为无数据，且错误信息不含敏感内容
        mock.forcedReadStatus = errSecInteractionNotAllowed
        try expectFailure(
            { _ = try vault.restore(server: server) },
            expected: .storageFailure(operation: .read, status: errSecInteractionNotAllowed),
            mustNotContain: [secret, server],
            context: "Keychain 读取被锁定时必须报错而非降级"
        )
        mock.forcedReadStatus = nil

        // 写入失败（add / update）必须显式报错且不输出凭证或地址
        mock.forcedAddStatus = errSecIO
        try expectFailure(
            { try vault.store(server: server, token: secret) },
            expected: .storageFailure(operation: .write, status: errSecIO),
            mustNotContain: [secret, server],
            context: "Keychain add 失败必须报错且不泄露凭证"
        )
        mock.forcedAddStatus = nil

        try vault.store(server: server, token: secret)
        mock.forcedUpdateStatus = errSecAuthFailed
        let rotated = "syn-rotated-secret-888"
        try expectFailure(
            { try vault.store(server: server, token: rotated) },
            expected: .storageFailure(operation: .write, status: errSecAuthFailed),
            mustNotContain: [secret, rotated, server],
            context: "Keychain update 失败必须报错且不泄露凭证"
        )
        mock.forcedUpdateStatus = nil

        // 清理失败（退出、切换服务器、DEBUG 空地址启动）均不得静默忽略
        mock.forcedDeleteStatus = errSecInteractionNotAllowed
        try expectFailure(
            { try vault.store(server: server, token: nil) },
            expected: .storageFailure(operation: .clear, status: errSecInteractionNotAllowed),
            mustNotContain: [secret, server],
            context: "退出清理失败必须报错"
        )
        try expectFailure(
            { _ = try vault.restore(server: "https://other.example.com") },
            expected: .storageFailure(operation: .clear, status: errSecInteractionNotAllowed),
            mustNotContain: [secret, server, "https://other.example.com"],
            context: "切换服务器清理旧记录失败必须报错"
        )
        let debugVault = SessionVault(keychain: mock, debug: true)
        try expectFailure(
            { _ = try debugVault.restore(server: "") },
            expected: .storageFailure(operation: .clear, status: errSecInteractionNotAllowed),
            mustNotContain: [secret, server],
            context: "DEBUG 空地址清理遗留记录失败必须报错"
        )
        mock.forcedDeleteStatus = nil

        // 损坏记录不得静默降级为无数据，且错误信息不回显损坏数据
        let corruptedCases: [Data] = [
            Data(),
            Data("corrupted-secret-payload".utf8),
            Data("{\"v\":99,\"server\":\"https://secret-host.example.com\",\"token\":\"syn-bad-ver\"}".utf8),
            Data("{\"v\":1,\"server\":\"https://secret-host.example.com\",\"token\":\"\"}".utf8),
        ]
        for bad in corruptedCases {
            mock.seedRawVaultData(bad)
            try expectFailure(
                { _ = try vault.restore(server: server) },
                expected: .corruptedRecord,
                mustNotContain: ["corrupted-secret-payload", "syn-bad-ver", server],
                context: "损坏记录必须显式报错且不输出内容"
            )
        }

        // 重新登录写入应能覆盖损坏记录恢复正常
        try vault.store(server: server, token: secret)
        try expect(try vault.restore(server: server).token == secret, "新写入应覆盖损坏记录并恢复读取")

        // 非法凭证必须拒绝且不写入、不回显内容
        let invalidTokens = [
            "",
            " ",
            "syn tok space",
            "syn-tok\nnewline",
            "syn-tok\0nul",
            String(repeating: "a", count: SessionVault.maxTokenLength + 1),
        ]
        let writesBefore = mock.addCount + mock.updateCount
        for badToken in invalidTokens {
            try expectFailure(
                { try vault.store(server: server, token: badToken) },
                expected: .invalidToken,
                mustNotContain: badToken.isEmpty ? [] : [badToken],
                context: "非法凭证必须被拒绝"
            )
        }
        try expect(mock.addCount + mock.updateCount == writesBefore, "非法凭证被拒时不得执行写入")
        try expect(mock.violations.isEmpty, "Keychain 约束违规：\(mock.violations)")
    }

    private static func checkOptionParsing() throws {
        try expect(try SessionVault.parseServerOption(nil) == "", "缺失 server 应解析为空字符串")
        try expect(try SessionVault.parseServerOption(NSNull()) == "", "NSNull server 应解析为空字符串")
        try expect(try SessionVault.parseServerOption("https://one.example.com") == "https://one.example.com", "字符串 server 应原样解析")
        try expectFailure(
            { _ = try SessionVault.parseServerOption(123) },
            expected: .invalidParameter,
            context: "非字符串 server 参数必须拒绝"
        )

        try expect(try SessionVault.parseTokenOption(nil) == nil, "缺失 token 应解析为 nil")
        try expect(try SessionVault.parseTokenOption(NSNull()) == nil, "NSNull token 应解析为 nil")
        try expect(try SessionVault.parseTokenOption("syn-tok-1") == "syn-tok-1", "字符串 token 应原样解析")
        try expectFailure(
            { _ = try SessionVault.parseTokenOption(["bad"]) },
            expected: .invalidParameter,
            context: "非字符串非空 token 参数必须拒绝"
        )
    }

    private static func checkRunnerSerializationAndCancellation() throws {
        // 验证后台串行执行顺序且不在主线程执行
        let runner = SessionVault.Runner()
        let orderLock = NSLock()
        var order: [Int] = []
        var ranOffMain = true
        let group = DispatchGroup()
        for step in 1...5 {
            group.enter()
            runner.submit({
                if Thread.isMainThread {
                    orderLock.lock()
                    ranOffMain = false
                    orderLock.unlock()
                }
                orderLock.lock()
                order.append(step)
                orderLock.unlock()
                return step
            }) { _ in
                group.leave()
            }
        }
        try expect(group.wait(timeout: .now() + 5) == .success, "串行任务执行超时")
        try expect(ranOffMain, "存储操作不得在主线程执行")
        try expect(order == [1, 2, 3, 4, 5], "重复并发调用必须严格串行按序执行")

        // 验证取消与释放：尚未开始执行的排队任务不得执行，且回调仅触发一次 cancelled
        let gateStarted = DispatchSemaphore(value: 0)
        let releaseGate = DispatchSemaphore(value: 0)
        let secondDone = DispatchSemaphore(value: 0)
        var secondExecuted = false
        var secondCallbacks = 0
        var secondError: SessionVault.Failure?
        let stateLock = NSLock()

        do {
            let scopedRunner = SessionVault.Runner()
            scopedRunner.submit({
                gateStarted.signal()
                _ = releaseGate.wait(timeout: .now() + 5)
                return true
            }) { _ in }

            try expect(gateStarted.wait(timeout: .now() + 5) == .success, "首任务未启动")

            scopedRunner.submit({
                stateLock.lock()
                secondExecuted = true
                stateLock.unlock()
                return true
            }) { result in
                stateLock.lock()
                secondCallbacks += 1
                if case .failure(let err as SessionVault.Failure) = result {
                    secondError = err
                }
                stateLock.unlock()
                secondDone.signal()
            }
            // 离开作用域释放 scopedRunner，触发 deinit -> cancelAll()
        }

        try expect(secondDone.wait(timeout: .now() + 5) == .success, "释放后未收到取消回调")
        releaseGate.signal()
        // 等待后台队列排空，确保被取消的排队任务确实不会执行
        Thread.sleep(forTimeInterval: 0.05)

        stateLock.lock()
        let executed = secondExecuted
        let callbacks = secondCallbacks
        let err = secondError
        stateLock.unlock()

        try expect(!executed, "取消/释放后未开始的排队任务不得执行")
        try expect(callbacks == 1, "取消回调必须仅触发一次，实际：\(callbacks)")
        try expect(err == .cancelled, "取消后应返回 Failure.cancelled")
    }

    private static func checkPluginMetadata() throws {
        let plugin = SessionVaultPlugin()
        try expect(plugin.identifier == "SessionVaultPlugin", "插件 identifier 必须为 SessionVaultPlugin")
        try expect(plugin.jsName == "ErpSessionVault", "插件 jsName 必须为 ErpSessionVault")
        let methods = Set(plugin.pluginMethods.map(\.name))
        try expect(methods == ["restore", "store"], "插件方法必须为 restore 与 store")
    }

    private static func checkPluginBridgeCalls() throws {
        let mock = MockKeychain()
        mock.seedForeign(service: "erp.face-login", account: "https://one.example.com|9", text: "syn-face-bridge")
        let plugin = SessionVaultPlugin(vault: SessionVault(keychain: mock, debug: true))

        // DEBUG 空地址 restore -> {debug: true}
        let emptyResult = try invoke(plugin, method: "restore", options: ["server": ""])
        guard case .resolved(let emptyData) = emptyResult else {
            throw CheckError("DEBUG 空地址 bridge restore 应 resolve")
        }
        try expect(emptyData?["debug"] as? Bool == true && emptyData?["token"] == nil, "DEBUG 空地址应返回 {debug: true}")

        // store({server, token}) -> {}
        let secret = "syn-bridge-token-001"
        let stored = try invoke(plugin, method: "store", options: ["server": "http://localhost:8000", "token": secret])
        guard case .resolved(let storeData) = stored else {
            throw CheckError("bridge store 应 resolve")
        }
        try expect(storeData?.isEmpty == true, "store 成功后应返回空对象 {}")

        // restore({server}) -> {debug: true, token: secret}
        let restored = try invoke(plugin, method: "restore", options: ["server": "http://localhost:8000"])
        guard case .resolved(let restoreData) = restored else {
            throw CheckError("bridge restore 应 resolve")
        }
        try expect(restoreData?["debug"] as? Bool == true, "restore 应返回 debug=true")
        try expect(restoreData?["token"] as? String == secret, "restore 应返回保存的合成凭证")

        // store({server, token: NSNull()}) -> {} 并清理自身记录
        let cleared = try invoke(plugin, method: "store", options: ["server": "http://localhost:8000", "token": NSNull()])
        guard case .resolved(let clearData) = cleared else {
            throw CheckError("bridge store(null) 应 resolve")
        }
        try expect(clearData?.isEmpty == true, "store(null) 应返回 {}")
        try expect(mock.entry(service: "erp.face-login", account: "https://one.example.com|9") != nil, "bridge 清理不得影响面容记录")

        // 非法参数与底层失败走 reject 且不泄露内容
        let badParam = try invoke(plugin, method: "restore", options: ["server": 42])
        guard case .rejected(let badMessage) = badParam else {
            throw CheckError("非字符串 server 参数应 reject")
        }
        try expect(!badMessage.isEmpty, "reject 应带中文错误提示")

        mock.forcedAddStatus = errSecInteractionNotAllowed
        let failedWrite = try invoke(plugin, method: "store", options: ["server": "https://one.example.com", "token": secret])
        mock.forcedAddStatus = nil
        guard case .rejected(let failMessage) = failedWrite else {
            throw CheckError("Keychain 写入失败应 reject")
        }
        try expect(!failMessage.isEmpty && !failMessage.contains(secret), "reject 错误提示不得包含凭证内容")

        // 插件实例释放时应取消尚未开始的排队调用
        let cancelMock = MockKeychain()
        let firstStarted = DispatchSemaphore(value: 0)
        let unblockFirst = DispatchSemaphore(value: 0)
        let queuedSettled = DispatchSemaphore(value: 0)
        var queuedMessage: String?
        let msgLock = NSLock()
        cancelMock.onRead = {
            firstStarted.signal()
            _ = unblockFirst.wait(timeout: .now() + 5)
        }
        do {
            let transientPlugin = SessionVaultPlugin(vault: SessionVault(keychain: cancelMock, debug: false))
            guard let firstCall = CAPPluginCall(
                callbackId: "c1",
                methodName: "restore",
                options: ["server": "https://one.example.com"],
                success: { _, _ in },
                error: { _ in }
            ), let queuedCall = CAPPluginCall(
                callbackId: "c2",
                methodName: "store",
                options: ["server": "https://one.example.com", "token": "syn-never-written"],
                success: { _, _ in
                    msgLock.lock()
                    queuedMessage = "UNEXPECTED_RESOLVE"
                    msgLock.unlock()
                    queuedSettled.signal()
                },
                error: { error in
                    msgLock.lock()
                    queuedMessage = error?.message ?? ""
                    msgLock.unlock()
                    queuedSettled.signal()
                }
            ) else {
                throw CheckError("无法构造取消测试的 CAPPluginCall")
            }
            transientPlugin.restore(firstCall)
            try expect(firstStarted.wait(timeout: .now() + 5) == .success, "首条插件调用未进入执行")
            transientPlugin.store(queuedCall)
            // 释放 transientPlugin 触发 deinit -> runner.cancelAll()
        }
        try expect(queuedSettled.wait(timeout: .now() + 5) == .success, "插件释放后排队调用未收到取消 reject")
        unblockFirst.signal()
        Thread.sleep(forTimeInterval: 0.05)
        msgLock.lock()
        let cancelledMsg = queuedMessage
        msgLock.unlock()
        try expect(cancelledMsg == SessionVault.Failure.cancelled.errorDescription, "插件释放后排队调用应返回取消提示")
        try expect(cancelMock.addCount == 0 && cancelMock.updateCount == 0, "被取消的写入不得落盘")

        try expect(mock.violations.isEmpty && cancelMock.violations.isEmpty, "Keychain 约束违规：\(mock.violations + cancelMock.violations)")
    }

    private enum CallOutcome {
        case resolved([String: Any]?)
        case rejected(String)
    }

    private static func invoke(
        _ plugin: SessionVaultPlugin,
        method: String,
        options: [String: Any]
    ) throws -> CallOutcome {
        let done = DispatchSemaphore(value: 0)
        var outcome: CallOutcome?
        let lock = NSLock()
        guard let call = CAPPluginCall(
            callbackId: UUID().uuidString,
            methodName: method,
            options: options,
            success: { result, _ in
                lock.lock()
                outcome = .resolved(result?.data)
                lock.unlock()
                done.signal()
            },
            error: { error in
                lock.lock()
                outcome = .rejected(error?.message ?? "")
                lock.unlock()
                done.signal()
            }
        ) else {
            throw CheckError("无法构造 CAPPluginCall")
        }
        switch method {
        case "restore":
            plugin.restore(call)
        case "store":
            plugin.store(call)
        default:
            throw CheckError("未知测试方法：\(method)")
        }
        try expect(done.wait(timeout: .now() + 5) == .success, "插件调用 \(method) 超时")
        lock.lock()
        let finalOutcome = outcome
        lock.unlock()
        guard let finalOutcome else {
            throw CheckError("插件调用 \(method) 未返回结果")
        }
        return finalOutcome
    }

    // MARK: - 断言工具

    private static func expect(_ condition: Bool, _ message: String) throws {
        if !condition {
            throw CheckError(message)
        }
    }

    private static func expectFailure(
        _ action: () throws -> Void,
        expected: SessionVault.Failure,
        mustNotContain forbidden: [String] = [],
        context: String
    ) throws {
        do {
            try action()
            throw CheckError("\(context)：预期抛出 \(expected)，但实际成功")
        } catch let failure as SessionVault.Failure {
            try expect(failure == expected, "\(context)：预期 \(expected)，实际 \(failure)")
            let description = failure.errorDescription ?? ""
            try expect(!description.isEmpty, "\(context)：错误提示不能为空")
            for secret in forbidden where !secret.isEmpty {
                try expect(!description.contains(secret), "\(context)：错误提示泄露了敏感内容")
            }
        } catch {
            throw CheckError("\(context)：抛出了非预期错误类型 \(error)")
        }
    }
}
