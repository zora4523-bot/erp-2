import UIKit
import Capacitor
import LocalAuthentication
import Security
import AuthenticationServices

/// 面容 ID 登录和“记住密码”。
///
/// 面容 ID：服务器给这台设备发的钥匙存在钥匙串里，设成刷脸才能取、只在这台手机上；
/// 重新录入面容以后取不出来，要用密码登录一次再开。页面拿钥匙去 /api/login/device 换登录。
///
/// 记住密码：登录成功后请 iPhone 的“密码”App 存下账号密码。要等 App 和正式域名绑定好
/// （Xcode 里打开 Associated Domains，填 webcredentials:域名；服务器配 ERP_APPLE_APP_IDS）才会弹出，否则什么也不发生。
@objc(FaceLoginPlugin)
public class FaceLoginPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "FaceLoginPlugin"
    public let jsName = "FaceLogin"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "check", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "save", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "load", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "remove", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "savePassword", returnType: CAPPluginReturnPromise),
    ]
    private let service = "erp.face-login"

    /// 这台手机能不能用：kind 是 face（面容 ID）、touch（触控 ID），没录入或不支持就是 none
    @objc func check(_ call: CAPPluginCall) {
        let context = LAContext()
        var error: NSError?
        let ok = context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &error)
        let kind: String
        switch context.biometryType {
        case .faceID: kind = "face"
        case .touchID: kind = "touch"
        default: kind = "none"
        }
        call.resolve(["ok": ok && kind != "none", "kind": ok ? kind : "none"])
    }

    /// 存钥匙：刷脸才能取，只留在这台手机上；手机没设锁屏密码就存不了
    @objc func save(_ call: CAPPluginCall) {
        guard let key = call.getString("key"), let value = call.getString("value") else {
            return call.reject("缺少内容")
        }
        guard let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, .biometryCurrentSet, nil) else {
            return call.reject("这台手机不能用面容 ID")
        }
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: key]
        SecItemDelete(base as CFDictionary)
        var item = base
        item[kSecAttrAccessControl as String] = access
        item[kSecValueData as String] = Data(value.utf8)
        let status = SecItemAdd(item as CFDictionary, nil)
        if status == errSecSuccess {
            call.resolve()
        } else {
            call.reject("钥匙串存不进去（\(status)）")
        }
    }

    /// 刷脸取钥匙。先自己弹面容 ID（第一次会先问“允许使用面容 ID”），过了再拿这次的验证去钥匙串取，不会再弹第二次。
    /// 用户点了取消给 canceled；没认出来、被锁住等给 failed 和系统的错误码，钥匙留着；
    /// 脸认出来了却取不出钥匙（重新录过面容、关掉过锁屏密码，钥匙已经作废）给 missing
    @objc func load(_ call: CAPPluginCall) {
        guard let key = call.getString("key") else {
            return call.reject("缺少内容")
        }
        let context = LAContext()
        context.localizedFallbackTitle = ""      // 不显示“输入密码”，没认出来就回到页面上用密码登录
        context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, localizedReason: call.getString("reason") ?? "登录进销存") { ok, error in
            guard ok else {
                switch (error as? LAError)?.code {
                case .userCancel?, .appCancel?, .systemCancel?, .userFallback?:
                    call.resolve(["canceled": true])
                default:
                    call.resolve(["failed": (error as NSError?)?.code ?? -1])
                }
                return
            }
            let query: [String: Any] = [
                kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: self.service, kSecAttrAccount as String: key,
                kSecReturnData as String: true, kSecUseAuthenticationContext as String: context,
            ]
            var out: CFTypeRef?
            switch SecItemCopyMatching(query as CFDictionary, &out) {
            case errSecSuccess:
                call.resolve(["value": String(data: out as? Data ?? Data(), encoding: .utf8) ?? ""])
            case errSecUserCanceled:
                call.resolve(["canceled": true])
            case errSecItemNotFound, errSecAuthFailed:
                call.resolve(["missing": true])
            case let status:
                call.resolve(["failed": Int(status)])
            }
        }
    }

    @objc func remove(_ call: CAPPluginCall) {
        guard let key = call.getString("key") else {
            return call.reject("缺少内容")
        }
        SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: key] as CFDictionary)
        call.resolve()
    }

    /// 请 iPhone 记住账号密码，会弹出系统的“存储密码”。iOS 26.2 起用新接口，更早的系统用老接口
    @objc func savePassword(_ call: CAPPluginCall) {
        guard let host = call.getString("host"), let user = call.getString("user"), let password = call.getString("password") else {
            return call.reject("缺少内容")
        }
        if #available(iOS 26.2, *) {
            DispatchQueue.main.async {
                guard let window = self.bridge?.viewController?.view.window else {
                    return call.resolve(["saved": false])
                }
                Task { @MainActor in
                    do {
                        try await ASCredentialDataManager().save(password: ASPasswordCredential(user: user, password: password), for: ASAutoFillURLScope(host: host), anchor: window)
                        call.resolve(["saved": true])
                    } catch {
                        call.resolve(["saved": false])
                    }
                }
            }
        } else {
            SecAddSharedWebCredential(host as CFString, user as CFString, password as CFString) { error in
                call.resolve(["saved": error == nil])
            }
        }
    }
}
