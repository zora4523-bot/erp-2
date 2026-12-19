# ERP 2

面向多家独立企业的在线进销存工程。Web、Windows、Android 和 iOS 共享交易规则。Agent 可以辅助查数和识图，员工复核后才能建立销售草稿。

**当前阶段为工程骨架。** 仓库提供可安装的 Odoo 门店目录示例、两份 OpenAPI 契约、客户端状态函数、业务规则测试和本地 OINK 开发手册。完整 ERP、四端安装包、生产数据库集群及模型服务尚未交付。

[开始开发](docs/content/docs/start.md) · [四端架构](docs/content/docs/architecture.md) · [功能清单](docs/content/business/catalog.md) · [验收清单](docs/content/verify/gates.md) · [许可范围](LICENSE.md)

## 先跑检查

在 macOS 或 Linux 使用 Git、Make、Python 3.12 与 Node.js 24。首次安装依赖需要联网。Windows 可使用 WSL。

```sh
git clone https://github.com/zora4523-bot/erp-2.git
cd erp-2
make setup
make test
make test-clients
```

## 本地文档站

使用 Hugo 0.172.4、Go 1.27.5。文档主题以 [OINK v1.9.1](https://github.com/pgsty/oink/tree/v1.9.1) 模块固定，带本地全文搜索、Mermaid 图、Redoc、打印版和 Markdown。

```sh
make serve
```

打开 [http://127.0.0.1:1313/](http://127.0.0.1:1313/)。使用其他端口可运行 `make serve PORT=1414`。`make docs` 生成静态站，`make verify` 运行两组测试、生成文档并检查本地链接与接口文件。

## 代码地图

| 位置 | 包含的内容 |
|---|---|
| [addons/merchant_core](addons/merchant_core) | Odoo 19 只读门店目录、模型权限和成员记录规则 |
| [apps/control](apps/control) | 企业开通、冻结、恢复和关闭的状态转换 |
| [apps/agent_worker](apps/agent_worker) | 检查模型工具注册范围，只投影允许的进度字段 |
| [apps/mobile](apps/mobile) 与 [apps/desktop](apps/desktop) | TypeScript 断线查询与打印回执规则。移动计划采用 React Native 与 Expo，Windows 采用 Tauri 2 |
| [业务接口](docs/static/openapi/erp.json) 和 [身份接口](docs/static/openapi/identity.json) | OpenAPI 3.1 设计源文件。16 项业务操作和 9 项身份操作，只有 4 项可供模型使用 |
| [reference](reference) | 可执行核价、幂等、锁账、故障接管和容量样例，不能代替生产鉴权 |
| [tests](tests) 和 [examples](examples) | 合成测试、临时环境、固定上游来源与复验结果 |
| [docs](docs) | 开发手册源文件。Hugo 构建产物不入库 |

## 一笔可复验的销售

两仓各收 10 件，单价 5 元与 9 元。售出 3 件，再采购 3 件每件 27 元。平均成本升到 10 元后退回原销售 1 件，仍按原出库单位成本 7 元回冲。结转后存货 207 元、净销售成本 14 元、净收入 24 元、毛利 10 元。参见[核算样单](docs/content/decisions/valuation.md)。

独立数据库实验需要本地 PostgreSQL 18 完整工具和扩展。详见[复验说明](docs/content/verify/labs.md)。实验只使用私有临时目录中的一次性数据库，未部署生产 Pigsty 集群。请勿将客户数据、真实凭据或外部代码放入实验环境。

## 开源协作

自有服务端、插件与测试使用 AGPL-3.0-only，独立客户端与接口使用 Apache-2.0，自编文档使用 CC BY 4.0。具体范围见 [LICENSE.md](LICENSE.md)、[REUSE.toml](REUSE.toml) 与 [第三方声明](NOTICE.md)。欢迎按[贡献指南](CONTRIBUTING.md)附上可复现的失败用例和验证结果。
