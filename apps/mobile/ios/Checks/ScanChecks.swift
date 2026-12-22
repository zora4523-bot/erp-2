import AVFoundation
import Capacitor
import CoreGraphics
import Foundation
import UIKit

/// 扫码插件纯逻辑检查：不调用相机、系统弹窗或钥匙串，可与应用源码一起编入调试检查程序。
enum ScanChecks {
    private struct CheckError: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    static func run() throws {
        try checkPluginMetadata()
        try checkSupportedTypes()
        try checkValidBarcodes()
        try checkInvalidBarcodes()
        try checkPickFirstValid()
        try checkLongerCodes()
        try checkPreflight()
        try checkSessionStateTransitions()
        try checkSafeAreaGeometry()
        try checkOrientationMapping()
    }

    private static func expect(_ condition: @autoclosure () -> Bool, _ message: String) throws {
        guard condition() else { throw CheckError(message) }
    }

    private static func checkPluginMetadata() throws {
        let plugin = ScanPlugin()
        try expect(plugin.identifier == "ScanPlugin", "插件 identifier 应为 ScanPlugin")
        try expect(plugin.jsName == "ErpScan", "插件 jsName 应为 ErpScan")
        try expect(plugin.pluginMethods.count == 1, "只应公开一个 scan 方法")
        let method = plugin.pluginMethods[0]
        try expect(method.name == "scan", "公开方法名应为 scan")
        try expect(method.returnType == CAPPluginReturnPromise, "scan 应返回 Promise")
    }

    private static func checkSupportedTypes() throws {
        let required: [AVMetadataObject.ObjectType] = [.ean8, .ean13, .code128, .qr]
        for type in required {
            try expect(ScanLogic.supportedTypes.contains(type), "应支持常见条码类型：\(type.rawValue)")
        }

        let filtered = ScanLogic.usableTypes(available: [.face, .qr, .ean13, .code128])
        try expect(filtered == [.ean13, .code128, .qr], "应按支持列表过滤可用条码类型，排除非条码类型")

        let empty = ScanLogic.usableTypes(available: [.face])
        try expect(empty.isEmpty, "相机不支持任何条码类型时应返回空数组")
    }

    private static func checkValidBarcodes() throws {
        let validCases = [
            "6901234567890",
            "12345670",
            "00012345",
            "0069012345678",
            "00000000",
            "0",
            "CODE-128_A/01",
            "https://erp.example.com/p/1",
            String(repeating: "0", count: ScanLogic.maxCodeLength),
            String(repeating: "商", count: ScanLogic.maxCodeLength),
        ]
        for sample in validCases {
            switch ScanLogic.validate(sample) {
            case .success(let code):
                try expect(code == sample, "有效条码应原样保留（含前导零）：\(sample)")
            case .failure(let error):
                throw CheckError("有效条码不应被拒绝：\(sample)（\(error.message)）")
            }
        }
    }

    private static func checkInvalidBarcodes() throws {
        let emptyCases: [String?] = [nil, "", " ", "   ", "\u{00A0}\u{3000} "]
        for sample in emptyCases {
            try expect(ScanLogic.validate(sample) == .failure(.empty), "空或全空白条码应拒绝")
        }

        let controlCases = [
            "690\u{0000}123",
            "690\u{0007}123",
            "690\t123",
            "690\n123",
            "690123\n",
            "\r690123",
            "690\r\n123",
            "690\u{001B}123",
            "690\u{001F}123",
            "690\u{007F}123",
            "690\u{0085}123",
            "690\u{009F}123",
            "690\u{2028}123",
            "690\u{2029}123",
        ]
        for sample in controlCases {
            try expect(ScanLogic.validate(sample) == .failure(.controlCharacter), "包含控制符的条码应拒绝")
        }

        let tooLongCases = [
            String(repeating: "9", count: ScanLogic.maxCodeLength + 1),
            "https://example.com/very/long/qr/payload/123456",
            "a" + String(repeating: "\u{0301}", count: ScanLogic.maxCodeLength),
            String(repeating: "📦", count: 21),
        ]
        for sample in tooLongCases {
            try expect(ScanLogic.validate(sample) == .failure(.tooLong(40)), "超长条码应拒绝")
        }

        for error in [ScanCodeError.empty, .controlCharacter, .tooLong(40)] {
            try expect(!error.message.isEmpty, "非法条码错误提示不能为空")
        }
    }

    private static func checkPickFirstValid() throws {
        try expect(ScanLogic.pickFirst(in: []) == .none, "空候选列表应返回 none")

        let onlyInvalid = ScanLogic.pickFirst(in: [nil, "", "   ", "bad\ncode", String(repeating: "1", count: 41)])
        try expect(onlyInvalid == .invalid(.empty), "全部非法时不应产出有效码")

        let controlFirst = ScanLogic.pickFirst(in: ["bad\ncode", String(repeating: "1", count: 41)])
        try expect(controlFirst == .invalid(.controlCharacter), "无有效码时应返回首个非法原因")

        let mixed = ScanLogic.pickFirst(in: [
            nil,
            "",
            "   ",
            "bad\ncode",
            String(repeating: "1", count: 41),
            "0069012345678",
            "6909999999999",
        ])
        try expect(mixed == .valid("0069012345678"), "应跳过非法候选，仅回传首个有效非空码并保留前导零")
    }

    /// 登录码 43 个字、串码最多 100、打印盒子配对码 92 左右：页面说了要多长，就按它放行。
    private static func checkLongerCodes() throws {
        try expect(ScanLogic.limit(nil) == 40, "页面没说长度时按商品条码")
        try expect(ScanLogic.limit(100) == 100 && ScanLogic.limit(160) == 160, "页面要的长度应照办")
        try expect(ScanLogic.limit(0) == 40 && ScanLogic.limit(-1) == 40, "不像样的长度按商品条码")
        try expect(ScanLogic.limit(5000) == 160, "再长也有上限")

        let login = "erp2:login:" + String(repeating: "a", count: 32)
        try expect(ScanLogic.validate(login) == .failure(.tooLong(40)), "收商品条码的地方仍不收登录码")
        try expect(ScanLogic.pickFirst(in: [login], limit: 160) == .valid(login), "登录码应能扫进来")
        try expect(ScanLogic.validate(String(repeating: "S", count: 100), limit: 100) == .success(String(repeating: "S", count: 100)), "100 个字的串码应能扫进来")
        try expect(ScanLogic.validate(String(repeating: "S", count: 101), limit: 100) == .failure(.tooLong(100)), "超过页面要的长度应拒绝")
        try expect(ScanCodeError.tooLong(100).message.contains("100"), "提示里的长度应和页面要的一致")

        var state = ScanSessionState()
        guard let long = state.start(limit: 160) else { throw CheckError("首次启动扫码应成功") }
        try expect(state.receive([login], token: long) == .finish(.code(login)), "会话应按这一次的长度判断")
        state.completeClose(token: long)
        guard let short = state.start() else { throw CheckError("关闭后应允许再次启动扫码") }
        try expect(state.receive([login], token: short) == .rejectedCandidate(.tooLong(40)), "上一次放宽的长度不能带到下一次")
    }

    private static func checkPreflight() throws {
        // 缺少或空白的 Info.plist 相机用途说明 -> 配置错误，不触发权限弹窗
        for missing in [nil, "", "   "] as [String?] {
            try expect(
                ScanLogic.preflight(usageDescription: missing, authorizationStatus: .authorized, hasCamera: true)
                    == .reject(ScanLogic.Message.missingUsageDescription),
                "缺少 NSCameraUsageDescription 时应报配置错误"
            )
            try expect(
                ScanLogic.preflight(usageDescription: missing, authorizationStatus: .notDetermined, hasCamera: false)
                    == .reject(ScanLogic.Message.missingUsageDescription),
                "配置缺失应优先于无相机与权限请求"
            )
        }

        // 权限拒绝 / 受限
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .denied, hasCamera: true)
                == .reject(ScanLogic.Message.permissionDenied),
            "权限被拒应拒绝并提示去设置"
        )
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .restricted, hasCamera: false)
                == .reject(ScanLogic.Message.permissionRestricted),
            "设备限制相机时应返回受限提示，即使设备列表为空"
        )

        // 无可用相机
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .notDetermined, hasCamera: false)
                == .reject(ScanLogic.Message.noCamera),
            "无相机时不应请求权限，应直接提示无可用相机"
        )
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .authorized, hasCamera: false)
                == .reject(ScanLogic.Message.noCamera),
            "已授权但无相机时应提示无可用相机"
        )

        // 待授权 / 已授权
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .notDetermined, hasCamera: true)
                == .requestPermission,
            "有相机且未决定权限时应发起权限请求"
        )
        try expect(
            ScanLogic.preflight(usageDescription: "扫描商品条码", authorizationStatus: .authorized, hasCamera: true)
                == .ready,
            "配置完整、有相机且已授权时应允许启动扫码"
        )
    }

    private static func checkSessionStateTransitions() throws {
        var state = ScanSessionState()
        try expect(!state.isBusy, "初始状态应为空闲")

        // 启动与防重入
        guard let t1 = state.start() else { throw CheckError("首次启动扫码应成功") }
        try expect(state.isBusy && state.isActive(token: t1), "启动后应处于活动状态")
        try expect(state.start() == nil, "扫码进行中必须拒绝重入")

        // 非法候选不结束扫码，仍可继续扫到有效码
        let bad = state.receive(["   ", "bad\ncode"], token: t1)
        try expect(bad == .rejectedCandidate(.empty), "非法候选不应结束会话")
        try expect(state.isActive(token: t1), "遇到非法候选后仍应保持活动状态")

        // 首个有效码结束识别并进入关闭阶段；重复识别、取消、进后台、报错全部忽略
        let first = state.receive(["bad\t1", "00012345", "6909999999999"], token: t1)
        try expect(first == .finish(.code("00012345")), "应只回传首个有效码")
        try expect(state.isBusy && !state.isActive(token: t1), "关闭动画期间仍应防重入且不再接收结果")
        try expect(state.start() == nil, "关闭未完成前应阻止重入")
        try expect(state.receive(["6909999999999"], token: t1) == .ignored, "重复识别必须忽略")
        try expect(state.cancel(token: t1) == nil, "识别成功后取消必须忽略")
        try expect(state.enterBackground(token: t1) == nil, "识别成功后进后台必须忽略")
        try expect(state.fail("异常", token: t1) == nil, "识别成功后报错必须忽略")

        state.completeClose(token: t1)
        try expect(!state.isBusy, "关闭完成后应回到空闲状态")

        // 第二次扫码：验证取消与旧令牌隔离
        guard let t2 = state.start() else { throw CheckError("关闭后应允许再次启动扫码") }
        try expect(t2 != t1, "每次扫码令牌应不同")
        try expect(state.receive(["6901111111111"], token: t1) == .ignored, "旧会话的延迟回调不得影响新会话")
        try expect(state.cancel(token: t1) == nil, "旧会话的取消不得影响新会话")
        state.completeClose(token: t1)
        try expect(state.isActive(token: t2), "旧会话的关闭完成不得释放新会话")

        try expect(state.cancel(token: t2) == .cancelled, "用户取消应返回 cancelled")
        try expect(state.cancel(token: t2) == nil, "重复取消应忽略")
        try expect(state.receive(["6901234567890"], token: t2) == .ignored, "取消后的识别回调应忽略")
        state.completeClose(token: t2)
        try expect(!state.isBusy, "取消关闭后应回到空闲状态")

        // 第三次扫码：验证进后台结束
        guard let t3 = state.start() else { throw CheckError("取消后应允许再次启动扫码") }
        try expect(state.enterBackground(token: t3) == .cancelled, "应用进后台应按取消结束扫码")
        try expect(state.enterBackground(token: t3) == nil, "重复进后台通知应忽略")
        try expect(state.cancel(token: t3) == nil, "进后台后再取消应忽略")
        state.completeClose(token: t3)

        // 第四次扫码：验证运行异常结束
        guard let t4 = state.start() else { throw CheckError("进后台关闭后应允许再次启动扫码") }
        try expect(state.fail(ScanLogic.Message.cameraRuntimeFailed, token: t4) == .failure(ScanLogic.Message.cameraRuntimeFailed), "异常应返回失败消息")
        try expect(state.cancel(token: t4) == nil, "失败后取消应忽略")
        state.completeClose(token: t4)
        try expect(!state.isBusy, "失败关闭后应回到空闲状态")
    }

    private static func checkSafeAreaGeometry() throws {
        // 竖屏（含顶部状态栏/灵动岛与底部横条安全区）
        let portraitSafe = CGRect(x: 0, y: 59, width: 393, height: 759)
        let portraitBox = ScanLogic.scanFrame(in: portraitSafe)
        try expect(portraitBox.width > 100 && portraitBox.height > 100, "竖屏取景框尺寸应合理")
        try expect(portraitBox.minX >= portraitSafe.minX, "竖屏取景框不得超出左安全区")
        try expect(portraitBox.maxX <= portraitSafe.maxX, "竖屏取景框不得超出右安全区")
        try expect(portraitBox.minY >= portraitSafe.minY + 56, "竖屏取景框应避开顶部取消栏")
        try expect(portraitBox.maxY <= portraitSafe.maxY - 68, "竖屏取景框应避开底部提示栏")

        // 横屏（含左右灵动岛/刘海与底部横条安全区）
        let landscapeSafe = CGRect(x: 59, y: 0, width: 734, height: 372)
        let landscapeBox = ScanLogic.scanFrame(in: landscapeSafe)
        try expect(landscapeBox.width > 120 && landscapeBox.height > 100, "横屏取景框尺寸应合理")
        try expect(landscapeBox.minX >= landscapeSafe.minX, "横屏取景框不得侵入左侧刘海安全区")
        try expect(landscapeBox.maxX <= landscapeSafe.maxX, "横屏取景框不得侵入右侧安全区")
        try expect(landscapeBox.minY >= landscapeSafe.minY + 56, "横屏取景框应避开顶部取消栏")
        try expect(landscapeBox.maxY <= landscapeSafe.maxY - 68, "横屏取景框应避开底部提示栏")

        // 零或极小区域不产生负值或 NaN
        let tinyBox = ScanLogic.scanFrame(in: .zero)
        try expect(!tinyBox.isNull && !tinyBox.isInfinite && tinyBox.width >= 0 && tinyBox.height >= 0, "零区域不得产生非法矩形")
    }

    private static func checkOrientationMapping() throws {
        try expect(ScanLogic.videoOrientation(for: .portrait) == .portrait, "竖屏方向映射错误")
        try expect(ScanLogic.videoOrientation(for: .portraitUpsideDown) == .portraitUpsideDown, "倒置竖屏方向映射错误")
        try expect(ScanLogic.videoOrientation(for: .landscapeLeft) == .landscapeLeft, "左横屏方向映射错误")
        try expect(ScanLogic.videoOrientation(for: .landscapeRight) == .landscapeRight, "右横屏方向映射错误")
        try expect(ScanLogic.videoOrientation(for: .unknown) == .portrait, "未知方向应回退为竖屏")
    }
}
