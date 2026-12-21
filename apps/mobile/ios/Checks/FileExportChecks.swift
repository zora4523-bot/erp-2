import Foundation

/// FileExportPlugin 核心逻辑自检（仅用合成数据，不弹出系统界面）。
/// 不含 @main，可直接与 App 源文件一起编入模拟器调试检查程序。
enum FileExportChecks {
    private struct CheckError: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    static func run() throws {
        try checkFileNames()
        try checkChunkDecoding()
        try checkMultiChunkAndFlush()
        try checkInvalidChunkAndSizeLimitCleanup()
        try checkConcurrencyReentrancyAndLifecycle()
        try checkIsolationCleanupAndNeighboringTasks()
    }

    // MARK: - 1. 文件名与路径越界

    private static func checkFileNames() throws {
        // 合法文件名（含中文、空格、括号、特殊符号、200 UTF-8 字节上限）
        try expectEqual(try FileExport.validateFileName("导出.xlsx"), "导出.xlsx", "中文文件名应通过")
        try expectEqual(try FileExport.validateFileName("销售单_2026-12-21 (1).xlsx"), "销售单_2026-12-21 (1).xlsx", "带空格和括号应通过")
        try expectEqual(try FileExport.validateFileName(" 报表 100% #1.csv "), "报表 100% #1.csv", "首尾空格应裁剪")
        try expectEqual(try FileExport.validateFileName("a.b.c.xlsx"), "a.b.c.xlsx", "多点文件名应通过")
        let exact200 = String(repeating: "a", count: FileExport.maxFileNameUTF8Bytes)
        try expectEqual(try FileExport.validateFileName(exact200), exact200, "恰好 200 字节应通过")

        // 非法或路径越界文件名必须全部拒绝
        let invalidNames: [String?] = [
            nil,
            "",
            "   ",
            "\u{3000}\u{3000}",
            ".",
            "..",
            " . ",
            " .. ",
            ".hidden",
            ".xlsx",
            "..xlsx",
            "../escape.xlsx",
            "a/../b.xlsx",
            "/etc/passwd",
            "sub/report.xlsx",
            "report.xlsx/",
            "sub\\report.xlsx",
            "..\\escape.xlsx",
            "a:b.xlsx",
            "a\0b.xlsx",
            "a\nb.xlsx",
            "a\rb.xlsx",
            "a\tb.xlsx",
            "a\u{001F}b.xlsx",
            "a\u{007F}b.xlsx",
            "a\u{2028}b.xlsx",
            "a\u{2029}b.xlsx",
            "a\u{202E}xslx.exe",
            String(repeating: "a", count: FileExport.maxFileNameUTF8Bytes + 1),
            String(repeating: "账", count: 67), // 67 * 3 = 201 UTF-8 字节
        ]
        for bad in invalidNames {
            try expectThrows("非法文件名应被拒绝: \(String(describing: bad))") {
                _ = try FileExport.validateFileName(bad)
            }
        }

        // begin 拒绝越界文件名时不创建任何目录，状态保持 idle
        try withTempRoot { root, _ in
            let coordinator = FileExport.Coordinator(root: root)
            try expectThrows("路径越界文件名在 begin 阶段应失败") {
                _ = try coordinator.begin(fileName: "../secret.xlsx")
            }
            try expect(coordinator.isIdle, "begin 失败后应保持 idle")
            let entries = (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? []
            try expect(entries.isEmpty, "begin 失败后不应创建临时目录")
        }
    }

    // MARK: - 2. 分块 Base64 与单块上限

    private static func checkChunkDecoding() throws {
        try expectEqual(try FileExport.decodeChunk(""), Data(), "空字符串可解码为空 Data（由状态机区分中间块/空文件）")
        try expectEqual(try FileExport.decodeChunk(Data([0x01]).base64EncodedString()), Data([0x01]), "1 字节补 == 块应正确解码")
        try expectEqual(try FileExport.decodeChunk(Data([0x01, 0x02]).base64EncodedString()), Data([0x01, 0x02]), "2 字节补 = 块应正确解码")
        try expectEqual(try FileExport.decodeChunk(Data([0x01, 0x02, 0x03]).base64EncodedString()), Data([0x01, 0x02, 0x03]), "3 字节无补齐块应正确解码")

        // 恰好 256 KiB 原始字节允许通过
        let exact256K = syntheticBytes(count: FileExport.maxChunkBytes, seed: 11)
        let decodedExact = try FileExport.decodeChunk(exact256K.base64EncodedString())
        try expectEqual(decodedExact, exact256K, "恰好 256 KiB 单块应原样还原")

        // 256 KiB + 1 字节（与 256 KiB 编码后长度同为 349,528）必须在解码后被拒绝
        let overByOne = syntheticBytes(count: FileExport.maxChunkBytes + 1, seed: 12)
        try expectEqual(overByOne.base64EncodedString().utf8.count, FileExport.maxBase64ChunkLength, "256KiB+1 与 256KiB 的 Base64 长度相同")
        try expectThrows("256 KiB + 1 字节单块应被拒绝") {
            _ = try FileExport.decodeChunk(overByOne.base64EncodedString())
        }

        // 256 KiB + 3 字节（Base64 长度超限）必须在解码前被拒绝
        let overByThree = syntheticBytes(count: FileExport.maxChunkBytes + 3, seed: 13)
        try expectThrows("超过 Base64 字符上限的单块应被拒绝") {
            _ = try FileExport.decodeChunk(overByThree.base64EncodedString())
        }

        // 各类无效 Base64 块
        let badChunks: [String?] = [nil, "YWJ", "YWJ!", "!!!!", "====", "A===", "AA=A", "A=AA", "YWJj====", "YWJj\n", "YWJj\r\n", " YWJj", "YWJj "]
        for bad in badChunks {
            try expectThrows("无效 Base64 块应被拒绝: \(String(describing: bad))") {
                _ = try FileExport.decodeChunk(bad)
            }
        }
    }

    // MARK: - 3. 单块、多块与末块空冲刷完整性

    private static func checkMultiChunkAndFlush() throws {
        try withTempRoot { root, _ in
            let coordinator = FileExport.Coordinator(root: root)

            // 场景 A：单块导出带 ZIP/XLSX 魔数与 NUL/高字节的合成二进制内容
            var singlePayload = Data([0x50, 0x4B, 0x03, 0x04, 0x00, 0xFF, 0x80, 0x7F])
            singlePayload.append(syntheticBytes(count: 1024, seed: 21))
            let started = try coordinator.begin(fileName: "库存汇总 100% #1.xlsx")
            try expect(coordinator.isWriting, "begin 后应处于 writing")
            try expect(started.fileURL.lastPathComponent == "库存汇总 100% #1.xlsx", "目标文件名应保持原样")

            var singleResults: [FileExport.FinishOutcome] = []
            let singleOut = try coordinator.write(base64: singlePayload.base64EncodedString(), last: true) {
                singleResults.append($0)
            }
            guard case .ready(let singleReady) = singleOut else {
                throw CheckError("单块末块应返回 ready")
            }
            try expect(coordinator.isPresenting, "末块关闭后应处于 presenting")
            try expectEqual(singleReady.bytesWritten, singlePayload.count, "单块写入字节数应一致")
            try expectEqual(try Data(contentsOf: singleReady.fileURL), singlePayload, "落盘内容应逐字节一致")

            let completed = coordinator.completePresentation(id: singleReady.id, outcome: .saved(true))
            try expect(completed, "首次完成保存应返回 true")
            try expectEqual(singleResults, [.saved(true)], "应收到 saved(true)")
            try expect(coordinator.isIdle, "完成后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: singleReady.directory.path), "保存完成后任务目录应已清理")

            // 场景 B：非 3 字节对齐的多块（含恰好 256 KiB）+ 末块空冲刷
            let chunks: [Data] = [
                Data([0x50]),                                           // 1B (==)
                Data([0x4B, 0x03]),                                     // 2B (=)
                Data([0x04, 0x00, 0xFE]),                               // 3B (无 =)
                syntheticBytes(count: 192 * 1024, seed: 31),            // 192 KiB
                syntheticBytes(count: FileExport.maxChunkBytes, seed: 32), // 256 KiB 上限
                syntheticBytes(count: 17, seed: 33),                    // 尾部零头
            ]
            var expected = Data()
            chunks.forEach { expected.append($0) }

            _ = try coordinator.begin(fileName: "销售统计.xlsx")
            for chunk in chunks {
                let out = try coordinator.write(base64: chunk.base64EncodedString(), last: false)
                try expectEqual(out, .more, "中间块应返回 .more")
            }
            var flushResults: [FileExport.FinishOutcome] = []
            let flushOut = try coordinator.write(base64: "", last: true) { flushResults.append($0) }
            guard case .ready(let multiReady) = flushOut else {
                throw CheckError("末块空冲刷应返回 .ready")
            }
            try expectEqual(multiReady.bytesWritten, expected.count, "多块总字节数应一致")
            try expectEqual(try Data(contentsOf: multiReady.fileURL), expected, "多块拼接落盘字节应完全一致")
            try expect(multiReady.directory != singleReady.directory, "相邻两次任务应使用不同随机目录")

            try expect(coordinator.completePresentation(id: multiReady.id, outcome: .saved(false)), "取消保存应命中活动任务")
            try expectEqual(flushResults, [.saved(false)], "取消保存应收到 saved(false)")
            try expect(!FileManager.default.fileExists(atPath: multiReady.directory.path), "取消保存后任务目录应已清理")
        }
    }

    // MARK: - 4. 无效分块、空文件与超大文件失败清理

    private static func checkInvalidChunkAndSizeLimitCleanup() throws {
        try expectEqual(FileExport.defaultMaxFileBytes, 50 * 1024 * 1024, "默认总大小上限应为 50 MiB")

        try withTempRoot { root, _ in
            let coordinator = FileExport.Coordinator(root: root, maxFileBytes: 300_000)

            // 4.1 空中间块拒绝并清理
            let t1 = try coordinator.begin(fileName: "empty-mid.xlsx")
            try expectThrows("空中间块应被拒绝") {
                _ = try coordinator.write(base64: "", last: false)
            }
            try expect(coordinator.isIdle, "空中间块失败后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: t1.directory.path), "空中间块失败后应清理临时目录")

            // 4.2 零字节末块文件拒绝并清理
            let t2 = try coordinator.begin(fileName: "empty-file.xlsx")
            try expectThrows("空文件应被拒绝") {
                _ = try coordinator.write(base64: "", last: true)
            }
            try expect(coordinator.isIdle, "空文件失败后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: t2.directory.path), "空文件失败后应清理临时目录")

            // 4.3 第 2 块 Base64 无效时清理已写入的半成品
            let t3 = try coordinator.begin(fileName: "bad-chunk2.xlsx")
            _ = try coordinator.write(base64: syntheticBytes(count: 1024, seed: 41).base64EncodedString(), last: false)
            try expectThrows("第 2 块无效 Base64 应失败") {
                _ = try coordinator.write(base64: "not-valid-base64!", last: true)
            }
            try expect(coordinator.isIdle, "无效分块失败后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: t3.directory.path), "无效分块失败后必须删除半成品目录")

            // 4.4 第 2 块超单块 256 KiB 时清理半成品
            let t4 = try coordinator.begin(fileName: "over-chunk.xlsx")
            _ = try coordinator.write(base64: Data([1, 2, 3]).base64EncodedString(), last: false)
            try expectThrows("超 256 KiB 单块应失败") {
                _ = try coordinator.write(base64: syntheticBytes(count: FileExport.maxChunkBytes + 1, seed: 42).base64EncodedString(), last: true)
            }
            try expect(coordinator.isIdle, "超单块失败后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: t4.directory.path), "超单块失败后必须删除临时目录")

            // 4.5 恰好等于总上限（300,000 B）允许通过
            _ = try coordinator.begin(fileName: "exact-limit.xlsx")
            _ = try coordinator.write(base64: syntheticBytes(count: 200_000, seed: 43).base64EncodedString(), last: false)
            let exactOut = try coordinator.write(base64: syntheticBytes(count: 100_000, seed: 44).base64EncodedString(), last: true)
            guard case .ready(let exactReady) = exactOut else {
                throw CheckError("恰好达到总大小上限应成功")
            }
            try expectEqual(exactReady.bytesWritten, 300_000, "恰好达到上限的字节数应一致")
            _ = coordinator.completePresentation(id: exactReady.id, outcome: .saved(true))

            // 4.6 超过总上限 1 字节（300,001 B）拒绝并清理半成品
            let t6 = try coordinator.begin(fileName: "over-limit.xlsx")
            _ = try coordinator.write(base64: syntheticBytes(count: 200_000, seed: 45).base64EncodedString(), last: false)
            try expectThrows("超过总文件上限应失败") {
                _ = try coordinator.write(base64: syntheticBytes(count: 100_001, seed: 46).base64EncodedString(), last: true)
            }
            try expect(coordinator.isIdle, "超大文件拒绝后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: t6.directory.path), "超大文件拒绝后必须删除临时目录")
        }
    }

    // MARK: - 5. 并发、重入、取消、失去 VC / 后台与退出清理

    private static func checkConcurrencyReentrancyAndLifecycle() throws {
        try withTempRoot { root, _ in
            let coordinator = FileExport.Coordinator(root: root)

            // 5.1 idle 时直接 write 应拒绝；idle 时 repeat cancel 应幂等
            try expectThrows("未创建文件直接 write 应失败") {
                _ = try coordinator.write(base64: Data([1, 2]).base64EncodedString(), last: true)
            }
            try expect(coordinator.cancel() == nil, "idle 状态下 cancel 应安全无副作用")
            try expect(coordinator.cancel() == nil, "重复 cancel 应幂等")

            // 5.2 writing 中拒绝并发 begin，且不破坏当前写入
            let part1 = syntheticBytes(count: 128, seed: 51)
            let part2 = syntheticBytes(count: 128, seed: 52)
            let active = try coordinator.begin(fileName: "first.xlsx")
            _ = try coordinator.write(base64: part1.base64EncodedString(), last: false)
            try expectThrows("writing 中并发 begin 应被拒绝") {
                _ = try coordinator.begin(fileName: "second.xlsx")
            }
            try expect(coordinator.isWriting, "拒绝并发 begin 后原任务仍应处于 writing")
            try expect(FileManager.default.fileExists(atPath: active.fileURL.path), "原写入文件不应被影响")

            var outcomes: [FileExport.FinishOutcome] = []
            let readyOut = try coordinator.write(base64: part2.base64EncodedString(), last: true) { outcomes.append($0) }
            guard case .ready(let ready) = readyOut else {
                throw CheckError("原任务应能正常写完进入 presenting")
            }

            // 5.3 presenting 中拒绝并发 begin 和 write，且不破坏待保存文件
            try expectThrows("presenting 中并发 begin 应被拒绝") {
                _ = try coordinator.begin(fileName: "third.xlsx")
            }
            try expectThrows("presenting 中并发 write 应被拒绝") {
                _ = try coordinator.write(base64: Data([9]).base64EncodedString(), last: true)
            }
            try expect(coordinator.isPresenting, "拒绝并发调用后原任务仍应处于 presenting")
            try expectEqual(try Data(contentsOf: ready.fileURL), part1 + part2, "待保存文件内容应完好无损")

            // 5.4 重入完成回调（如 didCancel + presentationControllerDidDismiss 连续触发）只生效一次
            try expect(coordinator.completePresentation(id: ready.id, outcome: .saved(true)), "首次回调应生效")
            try expect(!coordinator.completePresentation(id: ready.id, outcome: .saved(false)), "重复回调应被忽略")
            try expect(!coordinator.completePresentation(id: ready.id, outcome: .failed("重复")), "再次回调应被忽略")
            try expectEqual(outcomes, [.saved(true)], "回调只应触发一次")
            try expect(!FileManager.default.fileExists(atPath: ready.directory.path), "完成后应清理目录")

            // 5.5 模拟失去 VC / 无法弹出：failed 收尾清理目录并允许后续导出
            _ = try coordinator.begin(fileName: "lost-vc.xlsx")
            var lostOutcomes: [FileExport.FinishOutcome] = []
            let lostOut = try coordinator.write(base64: Data([7, 8, 9]).base64EncodedString(), last: true) { lostOutcomes.append($0) }
            guard case .ready(let lostReady) = lostOut else { throw CheckError("应进入 presenting") }
            try expect(coordinator.completePresentation(id: lostReady.id, outcome: .failed("当前页面不可用")), "失去 VC 失败收尾应命中")
            try expectEqual(lostOutcomes, [.failed("当前页面不可用")], "应传回失败信息")
            try expect(coordinator.isIdle, "失败收尾后应恢复 idle")
            try expect(!FileManager.default.fileExists(atPath: lostReady.directory.path), "失败收尾后必须删除临时目录")

            // 5.6 cancel() 在 writing 阶段放弃写入并清理
            let cancelWrite = try coordinator.begin(fileName: "cancel-write.xlsx")
            _ = try coordinator.write(base64: Data([1, 2, 3]).base64EncodedString(), last: false)
            try expect(coordinator.cancel() == nil, "writing 阶段 cancel 不需要关闭弹窗")
            try expect(coordinator.isIdle, "cancel 后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: cancelWrite.directory.path), "cancel 后应清理写入目录")
            try expectThrows("cancel 后继续 write 应失败") {
                _ = try coordinator.write(base64: Data([4]).base64EncodedString(), last: true)
            }

            // 5.7 cancel() 在 presenting 阶段打断当前保存，且旧任务迟到回调不串扰新任务
            _ = try coordinator.begin(fileName: "cancel-present.xlsx")
            var cancelledPresentOutcomes: [FileExport.FinishOutcome] = []
            let cpOut = try coordinator.write(base64: Data([10, 20]).base64EncodedString(), last: true) {
                cancelledPresentOutcomes.append($0)
            }
            guard case .ready(let cpReady) = cpOut else { throw CheckError("应进入 presenting") }
            let cancelledID = coordinator.cancel()
            try expectEqual(cancelledID, cpReady.id, "presenting 阶段 cancel 应返回被取消的任务 ID")
            try expectEqual(cancelledPresentOutcomes, [.saved(false)], "presenting 阶段 cancel 应以 saved(false) 结束原写入请求")
            try expect(!FileManager.default.fileExists(atPath: cpReady.directory.path), "presenting 阶段 cancel 应清理临时目录")

            // 立即开启新任务 B，验证旧任务 A 的迟到回调被忽略
            _ = try coordinator.begin(fileName: "new-task.xlsx")
            var newOutcomes: [FileExport.FinishOutcome] = []
            let newOut = try coordinator.write(base64: Data([30, 40]).base64EncodedString(), last: true) { newOutcomes.append($0) }
            guard case .ready(let newReady) = newOut else { throw CheckError("新任务应进入 presenting") }
            try expect(!coordinator.completePresentation(id: cpReady.id, outcome: .saved(true)), "旧任务迟到回调应被忽略")
            try expect(coordinator.isPresenting, "旧任务迟到回调不应影响新任务")
            try expect(FileManager.default.fileExists(atPath: newReady.fileURL.path), "新任务文件应保持完好")
            try expect(newOutcomes.isEmpty, "新任务回调不应被旧任务提前触发")

            // 5.8 进入后台：presenting 不被强行销毁，writing 被中断清理
            try expect(!coordinator.abortWritingForBackground(), "presenting 状态下退后台不应中断已打开的系统保存")
            try expect(FileManager.default.fileExists(atPath: newReady.fileURL.path), "presenting 文件应保留")
            _ = coordinator.completePresentation(id: newReady.id, outcome: .saved(true))

            let bgWrite = try coordinator.begin(fileName: "bg-write.xlsx")
            _ = try coordinator.write(base64: Data([55, 66]).base64EncodedString(), last: false)
            try expect(coordinator.abortWritingForBackground(), "writing 状态下退后台应中断并清理")
            try expect(coordinator.isIdle, "退后台中断写入后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: bgWrite.directory.path), "退后台中断后应删除半成品目录")

            // 5.9 进程退出 / 释放清理（覆盖 writing 与 presenting）
            let shutWrite = try coordinator.begin(fileName: "shut-write.xlsx")
            _ = try coordinator.write(base64: Data([1]).base64EncodedString(), last: false)
            coordinator.abortForShutdown()
            try expect(coordinator.isIdle, "shutdown 后应回到 idle")
            try expect(!FileManager.default.fileExists(atPath: shutWrite.directory.path), "shutdown 应清理 writing 目录")

            _ = try coordinator.begin(fileName: "shut-present.xlsx")
            var shutOutcomes: [FileExport.FinishOutcome] = []
            let shutOut = try coordinator.write(base64: Data([2]).base64EncodedString(), last: true) { shutOutcomes.append($0) }
            guard case .ready(let shutReady) = shutOut else { throw CheckError("应进入 presenting") }
            coordinator.abortForShutdown()
            try expect(coordinator.isIdle, "shutdown 后应回到 idle")
            try expectEqual(shutOutcomes.count, 1, "shutdown 应通知未决保存请求失败")
            try expect(!FileManager.default.fileExists(atPath: shutReady.directory.path), "shutdown 应清理 presenting 目录")

            // 5.10 Coordinator 释放（deinit）时自动清理未结束任务的临时目录
            var deinitDir: URL?
            do {
                let ephemeral = FileExport.Coordinator(root: root)
                let started = try ephemeral.begin(fileName: "deinit-clean.xlsx")
                _ = try ephemeral.write(base64: Data([9, 8, 7]).base64EncodedString(), last: false)
                deinitDir = started.directory
                try expect(FileManager.default.fileExists(atPath: started.directory.path), "释放前临时目录应存在")
            }
            if let deinitDir {
                try expect(!FileManager.default.fileExists(atPath: deinitDir.path), "Coordinator deinit 应自动清理临时目录")
            }
        }
    }

    // MARK: - 6. 随机隔离、只清理自身数据与相邻任务互不干扰

    private static func checkIsolationCleanupAndNeighboringTasks() throws {
        try withTempRoot { root, parentSandbox in
            let fm = FileManager.default

            // 在沙盒临时目录同级放无关文件，以及在 root 内放无关文件/目录，验证永远不被误删
            let siblingFile = parentSandbox.appendingPathComponent("other-plugin-keep.txt")
            try Data("sibling-data".utf8).write(to: siblingFile)

            _ = try FileExport.ensureExportRoot(root)
            let foreignFileInRoot = root.appendingPathComponent("keep-note.txt")
            let foreignDirInRoot = root.appendingPathComponent("foreign-folder", isDirectory: true)
            try fm.createDirectory(at: foreignDirInRoot, withIntermediateDirectories: true)
            let foreignNested = foreignDirInRoot.appendingPathComponent("keep.txt")
            try Data("foreign-file".utf8).write(to: foreignFileInRoot)
            try Data("foreign-nested".utf8).write(to: foreignNested)

            // 模拟上次崩溃残留的两个旧任务目录
            let stale1 = root.appendingPathComponent(FileExport.taskPrefix + UUID().uuidString.lowercased(), isDirectory: true)
            let stale2 = root.appendingPathComponent(FileExport.taskPrefix + UUID().uuidString.lowercased(), isDirectory: true)
            try fm.createDirectory(at: stale1, withIntermediateDirectories: true)
            try fm.createDirectory(at: stale2, withIntermediateDirectories: true)
            try Data("old1".utf8).write(to: stale1.appendingPathComponent("old1.xlsx"))
            try Data("old2".utf8).write(to: stale2.appendingPathComponent("old2.xlsx"))

            // 模拟一个指向 root 外部目录的恶意符号链接（名字伪装成 task-<UUID>），验证清理不会顺着删掉外部数据
            let outsideDir = parentSandbox.appendingPathComponent("outside-precious", isDirectory: true)
            try fm.createDirectory(at: outsideDir, withIntermediateDirectories: true)
            let outsidePrecious = outsideDir.appendingPathComponent("precious.txt")
            try Data("must-survive".utf8).write(to: outsidePrecious)
            let symlinkInRoot = root.appendingPathComponent(FileExport.taskPrefix + UUID().uuidString.lowercased())
            try fm.createSymbolicLink(at: symlinkInRoot, withDestinationURL: outsideDir)

            // 两个相邻任务共享同一个 root 且导出完全同名的文件
            let taskA = FileExport.Coordinator(root: root)
            let taskB = FileExport.Coordinator(root: root)
            let startedA = try taskA.begin(fileName: "对账单.xlsx")
            let startedB = try taskB.begin(fileName: "对账单.xlsx")

            try expect(startedA.directory != startedB.directory, "同名相邻任务必须隔离在不同随机目录")
            try expect(FileExport.isTaskDirectoryName(startedA.directory.lastPathComponent), "任务目录应为 task-<UUID> 格式")
            try expect(FileExport.isTaskDirectoryName(startedB.directory.lastPathComponent), "任务目录应为 task-<UUID> 格式")

            let payloadB = syntheticBytes(count: 4096, seed: 61)
            _ = try taskA.write(base64: syntheticBytes(count: 512, seed: 60).base64EncodedString(), last: false)
            _ = try taskB.write(base64: payloadB.prefix(2000).base64EncodedString(), last: false)

            // 任务 A 失败清理，不能伤及相邻任务 B 或任何无关文件
            try expectThrows("任务 A 写入无效分块应失败") {
                _ = try taskA.write(base64: "invalid!!!", last: true)
            }
            try expect(!fm.fileExists(atPath: startedA.directory.path), "任务 A 目录应被删除")
            try expect(fm.fileExists(atPath: startedB.fileURL.path), "任务 A 失败清理不得删除相邻任务 B")
            try expect(fm.fileExists(atPath: siblingFile.path), "沙盒临时目录同级无关文件应保留")
            try expect(fm.fileExists(atPath: foreignFileInRoot.path), "root 内无关文件应保留")

            // 在任务 B 活动期间运行残留清理（跳过任务 B）：旧残留被清，任务 B、无关文件和外部目标全保留
            taskB.pruneStale()
            try expect(!fm.fileExists(atPath: stale1.path), "旧残留目录 stale1 应被清理")
            try expect(!fm.fileExists(atPath: stale2.path), "旧残留目录 stale2 应被清理")
            try expect(fm.fileExists(atPath: startedB.fileURL.path), "pruneStale 不得删除当前活动任务 B")
            try expect(fm.fileExists(atPath: siblingFile.path), "pruneStale 不得删除同级无关文件")
            try expect(fm.fileExists(atPath: foreignFileInRoot.path), "pruneStale 不得删除 root 内无关文件")
            try expect(fm.fileExists(atPath: foreignNested.path), "pruneStale 不得删除 root 内无关子目录")
            try expect(fm.fileExists(atPath: outsidePrecious.path), "pruneStale 绝对不得跟随符号链接删除外部文件")

            // 任务 B 写完剩余部分并校验字节完整性
            let outB = try taskB.write(base64: payloadB.dropFirst(2000).base64EncodedString(), last: true)
            guard case .ready(let readyB) = outB else { throw CheckError("任务 B 应正常完成写入") }
            try expectEqual(try Data(contentsOf: readyB.fileURL), payloadB, "任务 B 内容应完整不受任务 A 与清理影响")

            // removeTaskDirectory 拒绝删除非任务目录或 root 外部目录
            FileExport.removeTaskDirectory(outsideDir, under: root)
            FileExport.removeTaskDirectory(foreignDirInRoot, under: root)
            FileExport.removeTaskDirectory(root, under: root)
            try expect(fm.fileExists(atPath: outsidePrecious.path), "不得删除 root 外部目录")
            try expect(fm.fileExists(atPath: foreignNested.path), "不得删除非 task-<UUID> 目录")
            try expect(fm.fileExists(atPath: readyB.fileURL.path), "不得误删活动任务 B")

            // 结束任务 B，仅任务 B 自身目录被删，无关文件依旧完好
            _ = taskB.completePresentation(id: readyB.id, outcome: .saved(true))
            try expect(!fm.fileExists(atPath: readyB.directory.path), "任务 B 完成后自身目录应被清理")
            try expectEqual(try Data(contentsOf: siblingFile), Data("sibling-data".utf8), "同级无关文件内容应原样保留")
            try expectEqual(try Data(contentsOf: foreignFileInRoot), Data("foreign-file".utf8), "root 内无关文件内容应原样保留")
            try expectEqual(try Data(contentsOf: outsidePrecious), Data("must-survive".utf8), "外部目录文件应原样保留")

            // 若 root 本身被替换成普通文件或符号链接，ensureExportRoot 必须拒绝
            let fileRoot = parentSandbox.appendingPathComponent("not-a-dir")
            try Data("x".utf8).write(to: fileRoot)
            try expectThrows("普通文件不能作为导出根目录") {
                _ = try FileExport.ensureExportRoot(fileRoot)
            }
            let linkRoot = parentSandbox.appendingPathComponent("link-root", isDirectory: true)
            try fm.createSymbolicLink(at: linkRoot, withDestinationURL: outsideDir)
            try expectThrows("符号链接不能作为导出根目录") {
                _ = try FileExport.ensureExportRoot(linkRoot)
            }
        }
    }

    // MARK: - 测试辅助

    private static func withTempRoot(_ body: (_ root: URL, _ parentSandbox: URL) throws -> Void) throws {
        let fm = FileManager.default
        let parent = fm.temporaryDirectory
            .appendingPathComponent("erp-file-export-check-\(UUID().uuidString.lowercased())", isDirectory: true)
        try fm.createDirectory(at: parent, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: parent) }
        let root = parent.appendingPathComponent(FileExport.rootDirectoryName, isDirectory: true)
        try body(root, parent)
    }

    private static func syntheticBytes(count: Int, seed: UInt8) -> Data {
        var bytes = [UInt8](repeating: 0, count: count)
        var x = UInt32(seed) &+ 1
        for i in 0..<count {
            x = x &* 1664525 &+ 1013904223
            bytes[i] = UInt8((x >> 16) & 0xFF)
        }
        return Data(bytes)
    }

    private static func expect(_ condition: @autoclosure () -> Bool, _ message: String) throws {
        if !condition() {
            throw CheckError(message)
        }
    }

    private static func expectEqual<T: Equatable>(_ actual: T, _ expected: T, _ message: String) throws {
        if actual != expected {
            throw CheckError("\(message)（实际：\(actual)，期望：\(expected)）")
        }
    }

    private static func expectThrows(_ message: String, _ block: () throws -> Void) throws {
        do {
            try block()
        } catch {
            return
        }
        throw CheckError(message)
    }
}
