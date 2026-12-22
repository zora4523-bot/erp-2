import Foundation

// 不进 App，由 make ios-check 和被测源码一起编成小程序，在模拟器里跑。
let checks: [(String, () throws -> Void)] = [
    ("扫码", ScanChecks.run), ("打印", PrintChecks.run), ("导出文件", FileExportChecks.run), ("登录凭证", SessionVaultChecks.run),
]
var bad = 0
for (name, run) in checks {
    do {
        try run()
        print("通过 \(name)")
    } catch {
        bad += 1
        print("没过 \(name)：\(error.localizedDescription)")
    }
}
exit(bad == 0 ? 0 : 1)
