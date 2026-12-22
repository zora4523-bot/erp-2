# 鸿蒙版对抗评审

使用本机可用的 Gemini Neon XHigh，模型标识 `gemini-4-neon-xhigh`。本目录的 [models.txt](models.txt) 记录 `agy models` 返回的可选模型。按三次里程碑各自计算有效轮次。每次用新的只读规划会话，提交限定材料和验收问题，要求注明证据、复现、修复与断言。评审是对代码和结果的独立复核。构建、数据库操作和模拟器测试由开发侧执行。

| 节点 | 第一轮 | 第二轮 | 处置 |
|---|---|---|---|
| 方案 | [调整](01-plan/review.md) | [再调整](01b-plan/review.md) | 补足服务端授权、请求域和打印边界。节点到此熔断，用代码和测试验证 |
| 核心 | [调整](02-core/review.md) | [通过](02b-core/review.md) | 3 项阻塞和 5 项局部问题已复核。另 4 项建议已落实并回归 |
| 收尾 | [调整](03-final/review.md) | [通过试点](03b-final/review.md) | 复核对象为 37 / 36。授权与同包验收问题闭环。第二轮新增的三个局部反馈由开发侧在 39 / 38 修正和复验，未发起第三轮 |

另对四端快照 `54bb35a` 的增量独立复核。第一轮[要求调整](integration/04-extended/review.md)，第二轮[通过设备联调](integration/04b-extended/review.md)。第二轮另提的旧预览显示问题由开发侧修复并复测。客户多人分配合并回公共 Web 暂时搁置。增量材料归档在 `扩展联调/review/`，本轮也没有第三次评审。

每个目录的 `run.json` 保留 CLI、开始和结束时间、输入字节、输入与响应 SHA-256、进程退出码。`review.md` 为返回正文。独立验收归档的 `review/节点/input.txt` 是该次实际投喂材料，`response.json` 是原始响应。两者留在评审归档，避免在发布源码中重复保存旧版工程。架构节点第一次收到空正文，留作调用故障记录，不当作有效评审。核心第二轮明确指出输入末段存在截断，未读取部分由本地契约和产物检查覆盖。

[双方意见和处置](../../../docs/content/decisions/harmony-review.md) · [验收证据](../../../docs/content/verify/harmony.md) · [复验方式](../README.md)
