---
title: "从这里开始"
description: "用一套合成样单跑通接口、价格与权限检查，再启动本地开发手册。"
weight: 10
type: docs
---

ERP 2 是面向多家独立企业的在线进销存项目。这里提供工程骨架、两份 OpenAPI 契约、业务规则样例和隔离测试。仓库当前没有可登录的 ERP 服务或四端安装包。

## 先看一张单

从 [销售样单](/business/sale/) 开始。客户订了 3 件，确认预留时货还在库里。交货以后库存减少。客户退货时，应收金额要等到贷项入账并核销后才变化。顺着这笔单据，分别检查业务记录、库存作业和会计凭证。

## 在本机运行检查

准备 Git、Make 和 Python 3.12。以下命令适用于 macOS 与 Linux，在 Windows 开发环境可使用 WSL。首次安装依赖需要联网。只阅读文档可跳到下一节。

```sh
git clone https://github.com/zora4523-bot/erp-2.git
cd erp-2
make setup
make test
```

`make setup` 只在项目内创建 `.venv`。如 Python 可执行文件名不同，可运行 `make setup PYTHON=/path/to/python3.12`。`make test` 校验接口、证据文件和顺序行为，不需要数据库或 API 密钥。成功时末行显示 `OK`。

> [!NOTE]
> 本机没有安装 Odoo 也能跑第一组检查。要重建两套临时账本或演练恢复，请看[隔离实验](/verify/labs/)。不要将真实企业数据放进测试。

## 启动文档

采用 [OINK 项目文档模式](https://oink.pgsty.com/docs/start/add-docs/)。在本仓库使用 Hugo 0.172.4、Go 1.27.5 和 OINK v1.9.1。主题通过 `docs/go.mod` 与 `docs/go.sum` 固定。首次解析模块需要联网，无需 Node 构建工具。

```sh
make serve
```

访问 [本地手册](http://127.0.0.1:1313/)。更换端口可运行 `make serve PORT=1414`。前台执行时按 Ctrl+C 停止。文档服务只监听本机，不会启动交易 API、连接线上数据库或调用模型。

| 命令 | 结果 |
|---|---|
| `make test` | 在独立虚拟环境中执行契约和规则测试 |
| `make test-clients` | 用 Node.js 24 运行移动端断线和桌面打印状态检查 |
| `make capacity` | 计算 10、50、100 家企业的示例预算 |
| `make docs` | 验证 Hugo 模块并生产构建到 `docs/public` |
| `make verify` | 运行两组测试，构建文档，检查本地链接和机器可读文件。需要 Node.js 24 |
| `make lab-pg PG_BIN=/path/to/bin` | 用指定 PostgreSQL 18 工具在临时目录内验证同步和恢复 |

## 修改第一处规则

1. 阅读[模块与复用范围](/docs/modules/)与[权限矩阵](/business/roles/)，写下一条应通过和一条应拒绝的用例。
2. 若改动影响客户端，先更新 [OpenAPI](/api/) 和相应向量，再修改业务插件。模型能调用的工具需单独复核。
3. 用 `make verify` 检查本地工程。交易代码另外跑相关数据库实验并记录回滚步骤。
4. 维护[验收清单](/verify/gates/)，写明实际执行了什么、哪些条件仍待满足。
