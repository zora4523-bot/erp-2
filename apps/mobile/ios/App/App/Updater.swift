import Foundation
import CryptoKit
import Capacitor

/// 远程下发页面：不用重新上架，把服务器上新一版页面（apps/web 打的包）下到手机上用。
///
/// 什么时候下、什么时候换由页面自己决定（见 apps/web/src/update.ts），这里只管：
/// 把指定的一版下到 Library/NoCloud/ionic_built_snapshots/<版本>/ 并逐个核对；换回安装包里的页面；删掉用不着的旧版本；
/// 冷启动时问一下服务器正在用的这一版撤回了没有。
/// 换过去的那一版要等页面确认能用才记住（WebView.persistServerBasePath），没确认前 App 被杀，下次打开还是原来的页面。
///
/// 这一段只用 Foundation 和 CryptoKit，不碰 Capacitor，方便单独拿出来测。
enum Updater {
    /// 外壳的能力级别。页面要用到外壳新加的能力时加一，安卓的 UpdaterPlugin.NATIVE 要一起改
    static let native = 1

    /// 下发的页面放这里：Capacitor 冷启动只会从这个文件夹里找上次记住的那一版
    static var root: URL {
        FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0].appendingPathComponent("NoCloud/ionic_built_snapshots", isDirectory: true)
    }

    /// 安装包里自带的 public/app-server.json：写死的服务器和验签公钥。只认安装包里这份，下发来的文件夹里那份不算
    struct Builtin {
        var server = ""
        var keys: [String] = []
    }

    /// 测试包没有这个文件，当作没写死服务器、不要求签名；文件在却读不出来给 nil，这时什么都不下
    static let builtin: Builtin? = {
        guard let url = Bundle.main.url(forResource: "app-server", withExtension: "json", subdirectory: "public") else { return Builtin() }
        guard let data = try? Data(contentsOf: url), let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        return Builtin(server: json["server"] as? String ?? "", keys: json["keys"] as? [String] ?? [])
    }()

    struct Fail: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    struct File: Decodable {
        let path: String
        let sha256: String
        let size: Int
    }

    private struct Manifest: Decodable {
        let version: String
        let minNative: Int
        let server: String
        let files: [File]
    }

    private static let digits = Set("0123456789".utf8)
    private static let hexDigits = Set("0123456789abcdefABCDEF".utf8)
    private static let plain = Set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-.".utf8)
    private static let types: Set<String> = ["html", "js", "css", "json", "svg", "png", "jpg", "jpeg", "webp", "ico", "woff2", "txt", "webmanifest", "map"]
    private static let limit = 30 << 20
    private static let session = URLSession(configuration: .ephemeral, delegate: NoRedirect(), delegateQueue: nil)      // 不用缓存、不存 Cookie、不跟跳转

    /// 30x 不跟过去，原样当成失败：清单、签名、文件和撤回检查都只认那台服务器自己的回答，和安卓 setInstanceFollowRedirects(false) 一样
    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    /// 版本号：三段数字，每段 1 到 4 位，例如 0.1.1
    static func validVersion(_ v: String) -> Bool {
        let parts = v.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 3 && parts.allSatisfy { (1...4).contains($0.utf8.count) && $0.utf8.allSatisfy(digits.contains) }
    }

    /// 文件路径：用 / 分段，每段只有字母、数字和 _ - .，不以 . 开头（也就没有 .. 和隐藏文件），总长不超过 200
    static func validPath(_ p: String) -> Bool {
        p.utf8.count <= 200 && p.split(separator: "/", omittingEmptySubsequences: false).allSatisfy {
            guard let first = $0.utf8.first, first != UInt8(ascii: ".") else { return false }
            return $0.utf8.allSatisfy(plain.contains)
        }
    }

    /// 服务器地址只能是 http(s)://主机[:端口]，后面不带路径
    static func validOrigin(_ s: String) -> Bool {
        guard let u = URLComponents(string: s), let scheme = u.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return false }
        return !(u.host ?? "").isEmpty && u.path.isEmpty && u.query == nil && u.fragment == nil && u.user == nil && u.password == nil
    }

    /// bundle.sig 是 DER 格式 ECDSA P-256/SHA-256 签名的 base64，签的是 bundle.json 原样的字节。正用的、备用的公钥任意一把验过就行
    static func verify(_ manifest: Data, signature: Data, keys: [String]) -> Bool {
        guard let der = Data(base64Encoded: signature, options: .ignoreUnknownCharacters),
              let sig = try? P256.Signing.ECDSASignature(derRepresentation: der) else { return false }
        return keys.contains { (try? P256.Signing.PublicKey(pemRepresentation: $0))?.isValidSignature(sig, for: manifest) == true }
    }

    /// 解析并核对清单（规则和服务器上传时一样），返回要下的文件
    static func check(_ data: Data, version: String, server: String, native: Int) throws -> [File] {
        guard let m = try? JSONDecoder().decode(Manifest.self, from: data) else { throw Fail("页面清单读不出来") }
        guard m.version == version else { throw Fail("页面清单的版本号对不上") }
        guard m.server == server else { throw Fail("这一版页面不是给这台服务器的") }
        guard m.minNative <= native else { throw Fail("这一版页面要先更新 App") }
        // 先逐个限大小再求和，算总数不会溢出
        guard m.files.count <= 300, m.files.allSatisfy({ (0...limit).contains($0.size) }), m.files.reduce(0, { $0 + $1.size }) <= limit else {
            throw Fail("页面文件太多或太大")
        }
        var seen = Set<String>()
        for f in m.files {
            let lower = f.path.lowercased()
            guard validPath(f.path), types.contains((lower as NSString).pathExtension), lower != "bundle.json", lower != "bundle.sig",
                  f.sha256.utf8.count == 64, f.sha256.utf8.allSatisfy(hexDigits.contains), seen.insert(lower).inserted else {
                throw Fail("页面清单里有不对的文件：\(f.path)")
            }
        }
        guard m.files.contains(where: { $0.path == "index.html" }) else { throw Fail("页面清单里没有 index.html") }
        return m.files
    }

    static func hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// 这一版已经完整下好（整个文件夹是下完才改名过来的）就返回它，否则 nil。不联网，只看两个文件在不在
    static func ready(_ version: String, root: URL) -> URL? {
        let dir = root.appendingPathComponent(version, isDirectory: true)
        func file(_ name: String) -> Bool {
            var folder: ObjCBool = false
            return FileManager.default.fileExists(atPath: dir.appendingPathComponent(name).path, isDirectory: &folder) && !folder.boolValue
        }
        return validVersion(version) && file("index.html") && file("bundle.json") ? dir : nil
    }

    /// 下载一版页面，返回它的文件夹。会等网络，不能在主线程调用，同一时间只能有一个在跑。
    /// 从哪台服务器下只认安装包里写死的；清单先验签再解析；每个文件核对大小和 SHA-256；
    /// 全写进 <版本>.part，最后一次改名成 <版本>，中途出错或 App 被杀都不会留下半个版本
    static func download(_ version: String, server: String, builtin: Builtin?, native: Int, root: URL) throws -> URL {
        guard validVersion(version) else { throw Fail("版本号不对") }
        if let dir = ready(version, root: root) { return dir }
        let fm = FileManager.default
        let dir = root.appendingPathComponent(version, isDirectory: true)
        guard let builtin else { throw Fail("安装包里的服务器配置读不出来") }
        if !builtin.server.isEmpty && builtin.keys.isEmpty { throw Fail("这个安装包没带页面签名公钥，不能远程更新页面") }
        let base = builtin.server.isEmpty ? server : builtin.server      // 测试包没写死服务器，才用页面传来的地址
        guard validOrigin(base) else { throw Fail("服务器地址不对") }

        func get(_ name: String) throws -> Data {
            guard let url = URL(string: "\(base)/b/\(version)/\(name)") else { throw Fail("下载地址不对") }
            let (status, data) = try fetch(url)
            guard status == 200 else { throw Fail("下载 \(name) 失败（\(status)）") }
            return data
        }

        let manifest = try get("bundle.json")
        if !builtin.keys.isEmpty, !verify(manifest, signature: try get("bundle.sig"), keys: builtin.keys) {
            throw Fail("页面签名不对，不能用")
        }
        let files = try check(manifest, version: version, server: builtin.server, native: native)

        let part = root.appendingPathComponent(version + ".part", isDirectory: true)
        try? fm.removeItem(at: part)
        do {
            try fm.createDirectory(at: part, withIntermediateDirectories: true)
            // 只按字面去掉 . 和 ..：standardizedFileURL 会看文件在不在、去掉开头的 /private，还没写的文件和 .part 就对不上了
            let inside = part.standardized.path + "/"
            for f in files {
                let data = try get(f.path)
                guard data.count == f.size, hex(data) == f.sha256.lowercased() else { throw Fail("页面文件对不上：\(f.path)") }
                let to = part.appendingPathComponent(f.path).standardized
                guard to.path.hasPrefix(inside) else { throw Fail("页面文件路径不对：\(f.path)") }
                try fm.createDirectory(at: to.deletingLastPathComponent(), withIntermediateDirectories: true)
                try data.write(to: to)
            }
            try manifest.write(to: part.appendingPathComponent("bundle.json"))
            try Data(base.utf8).write(to: part.appendingPathComponent(".source"))      // 冷启动问“撤回了没有”时找这台服务器
            try? fm.removeItem(at: dir)      // 上次留下的不完整的同名文件夹
            try fm.moveItem(at: part, to: dir)
        } catch {
            try? fm.removeItem(at: part)
            throw error
        }
        return dir
    }

    /// 删掉 root 下 keep 以外的所有东西。先改名成 trash-… 再删：删到一半 App 被杀，也不会剩下一个看着完整的版本
    static func prune(root: URL, keep: Set<String>) {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: root.path)) ?? [] where !keep.contains(name) {
            var old = root.appendingPathComponent(name)
            if !name.hasPrefix("trash-") {
                let trash = root.appendingPathComponent("trash-" + UUID().uuidString)
                guard (try? fm.moveItem(at: old, to: trash)) != nil else { continue }
                old = trash
            }
            try? fm.removeItem(at: old)
        }
    }

    /// dir 是下发来的页面时，问它的来源服务器这一版还能不能用。服务器明确回答不能用才调用 withdrawn；没网、出错都当没事
    static func checkWithdrawn(_ dir: URL, root: URL, withdrawn: @escaping () -> Void) {
        let version = dir.lastPathComponent
        guard dir.resolvingSymlinksInPath().deletingLastPathComponent().path == root.resolvingSymlinksInPath().path, validVersion(version),
              let source = try? String(contentsOf: dir.appendingPathComponent(".source"), encoding: .utf8), validOrigin(source),
              let url = URL(string: "\(source)/api/app/check?version=\(version)") else { return }
        session.dataTask(with: URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 3)) { data, response, _ in
            guard (response as? HTTPURLResponse)?.statusCode == 200, let data,
                  let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], json["allowed"] as? Bool == false else { return }
            withdrawn()
        }.resume()
    }

    /// 取一个文件，等它回来再往下走。15 秒没有动静算超时
    private static func fetch(_ url: URL) throws -> (Int, Data) {
        final class Reply {
            var status = 0
            var data = Data()
            var error: Error?
        }
        let reply = Reply(), done = DispatchSemaphore(value: 0)
        session.dataTask(with: URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)) { data, response, error in
            reply.status = (response as? HTTPURLResponse)?.statusCode ?? 0
            reply.data = data ?? Data()
            reply.error = error
            done.signal()
        }.resume()
        done.wait()
        if let error = reply.error { throw Fail("连不上服务器：\(error.localizedDescription)") }
        return (reply.status, reply.data)
    }
}

// MARK: - 插件

/// 页面调用的插件 Updater。方法：info（外壳级别、正在用的页面文件夹）、download、reset（换回安装包里的页面）、prune
@objc(UpdaterPlugin)
public class UpdaterPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "UpdaterPlugin"
    public let jsName = "Updater"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "info", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "download", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "reset", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "prune", returnType: CAPPluginReturnPromise),
    ]
    /// 下载和清理排成一队，不会两个同时动同一个文件夹；也不占着插件的公共队列
    private static let queue = DispatchQueue(label: "erp.updater", qos: .utility)

    @objc func info(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            call.resolve(["native": Updater.native, "path": self.bridge?.config.appLocation.path ?? ""])
        }
    }

    @objc func download(_ call: CAPPluginCall) {
        let version = call.getString("version") ?? "", server = call.getString("server") ?? ""
        // 已经下好的当场回：页面每次换版前都来确认一次，不能排在别的下载后面干等
        if let dir = Updater.ready(version, root: Updater.root) {
            return call.resolve(["path": dir.path])
        }
        Self.queue.async {
            do {
                let dir = try Updater.download(version, server: server, builtin: Updater.builtin, native: Updater.native, root: Updater.root)
                call.resolve(["path": dir.path])
            } catch {
                call.reject(error.localizedDescription)
            }
        }
    }

    @objc func reset(_ call: CAPPluginCall) {
        call.resolve()
        DispatchQueue.main.async { self.backToBuiltin() }
    }

    @objc func prune(_ call: CAPPluginCall) {
        let keep = call.getArray("keep", String.self) ?? []
        DispatchQueue.main.async {
            // 正在用的和记住的那一版，页面没说也留着
            var names = Set(keep)
            names.insert(self.bridge?.config.appLocation.lastPathComponent ?? "")
            if let saved = KeyValueStore.standard["serverBasePath", as: String.self] {
                names.insert(URL(fileURLWithPath: saved, isDirectory: true).lastPathComponent)
            }
            Self.queue.async {
                Updater.prune(root: Updater.root, keep: names)
                call.resolve()
            }
        }
    }

    /// 忘掉记住的那一版，换回安装包里的页面，网页视图会重新加载。在主线程调用
    func backToBuiltin() {
        KeyValueStore.standard["serverBasePath"] = nil as String?
        guard let builtin = Bundle.main.url(forResource: "public", withExtension: nil) else { return }
        (bridge?.viewController as? CAPBridgeViewController)?.setServerBasePath(path: builtin.path)
    }

    /// 冷启动、网页视图加载之前调用：记住的那一版文件夹里没有 index.html（比如从备份恢复到新手机，文件没跟过来），
    /// 就忘掉它，用安装包里的页面，不然会一直白屏。Capacitor 也是按文件夹名到 root 下找的
    static func forgetBroken() {
        guard let saved = KeyValueStore.standard["serverBasePath", as: String.self], !saved.isEmpty else { return }
        let dir = Updater.root.appendingPathComponent(URL(fileURLWithPath: saved, isDirectory: true).lastPathComponent, isDirectory: true)
        if !FileManager.default.fileExists(atPath: dir.appendingPathComponent("index.html").path) {
            KeyValueStore.standard["serverBasePath"] = nil as String?
        }
    }

    /// 网页视图开始加载以后调用：用的是下发的页面，就问服务器这一版撤回了没有，撤回了换回安装包里的页面
    func checkWithdrawn() {
        guard let dir = bridge?.config.appLocation else { return }
        Updater.checkWithdrawn(dir, root: Updater.root) { [weak self] in
            DispatchQueue.main.async { self?.backToBuiltin() }
        }
    }
}
