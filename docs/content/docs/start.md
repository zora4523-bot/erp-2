---
title: "从这里开始"
description: "在自己电脑上打开进销存，跑一遍测试，再改第一处规则。"
weight: 10
type: docs
---

ERP 2 是给中小企业用的在线进销存。一家企业买下后可以给员工开多个账号，电脑和手机用浏览器打开就能用。很多家企业共用一个程序，各家数据互相看不到。服务器程序在 `apps/server`，页面在 `apps/web`，iOS 和安卓 App 的壳在 `apps/mobile`（见 [iOS App](/docs/ios/)、[安卓 App](/docs/android/)）。整体结构见[技术架构](/docs/architecture/)，接下来补什么见[待完善功能与开发方案](/docs/roadmap/)。

安卓采用原生导航和设备操作，开单、库存、统计与后台使用同一套接口。先看[按功能验收的规划](/docs/android-business/)，再按[设备操作说明](/docs/printing/)配置扫码、分享和打印。只在临时企业测试新开账套和恢复。

## 先看一张单

从[一笔销售](/business/sale/)开始：两个仓库进货，卖出 3 件，涨价后再进货，客户退回 1 件。顺着这张单可以看到库存、成本、欠款各在哪一步变化。这组数字由测试 `test_average_cost_sample` 每次核对。

## 在本机打开

需要 Python 3.12、Node.js 24 和 PostgreSQL 18，适用于 macOS 和 Linux，Windows 可用 WSL。第一次安装要联网。

```sh
git clone https://github.com/zora4523-bot/erp-2.git
cd erp-2
make app-setup
make app
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。示例账号的密码都是 `demo1234`：

| 账号 | 岗位 |
|---|---|
| 13800000000 | 老板 |
| 13800000001、13800000002 | 销售员，只看自己的客户 |
| 13800000003 | 仓管员 |
| 13800000004 | 财务 |

运营后台在 [http://127.0.0.1:8001](http://127.0.0.1:8001)，要单独建账号：开着 `make app`，在另一个终端运行 `make ops-user PHONE=13900000001 NAME=管理员 ROLE=admin`，设好密码后把打印的 `otpauth://` 地址加进身份验证器。角色还有 `support`、`finance`、`release`。

`make app` 会在仓库的 `.lab/` 里启动一个自己的 PostgreSQL，第一次运行时建表并放入示例数据。停掉再开数据还在，想从头再来就删掉 `.lab/pgdata`。找不到 PostgreSQL 时用 `make app PG_BIN=/路径/bin` 指明位置。让同一个无线网里的手机也能打开，用 `make app HOST=0.0.0.0`。按 Ctrl+C 停止。

> [!NOTE]
> 示例账号和密码只用于本机试用。正式环境会拒绝生成示例数据。

本机开发不依赖 Pigsty。试用环境和收费环境按 [Pigsty 部署](/docs/pigsty/)准备，使用单独的应用主机、数据库主机和两个对象存储桶。

## 跑测试

```sh
make -j6 test-app
```

服务端测试默认可用 `make -j6 test-app` 同时跑六组，CPU 核多时可以加大这个数字，每组自己起一个临时数据库，不碰 `.lab/` 里的数据。业务用例创建独立企业并核对库存、成本、往来和资金是否都等于流水合计。各组测什么见[测试](/verify/labs/)。

## 常用命令

| 命令 | 结果 |
|---|---|
| `make app` | 在本机打开带示例数据的进销存和运营后台。端口被占用时用 `APP_PORT`、`OPS_PORT` 换，两个不能一样 |
| `make ops-user` | 给本机运营后台建账号，要先开着 `make app` |
| `make -j6 test-app` | 用临时数据库跑全部服务端测试 |
| `make test-web` | 核对收银计价、挂单、权限和销售曲线 |
| `make test-migrations` | 用合成脚本测试迁移检查工具 |
| `make test-app-move` | 验证搬库、单企业恢复和附件 |
| `make web` | 改了客户页面以后重新打包 |
| `make ops-web` | 改了运营后台页面以后重新打包 |
| `make android` | 生成安卓调试包，[安装到手机或模拟器](/docs/android/) |
| `make android-check`、`make android-device` | 安卓单元测试和静态检查、专用模拟器测试 |
| `make bundle` | 把页面打成可以[远程下发](/docs/remote/)的包 |
| `make api` | 改了接口以后，重新导出[接口说明](/api/app/) |
| `make serve` | 在本机打开这个文档站 |
| `make verify` | 跑测试、核对接口说明、生成文档站并检查链接 |

## 打开文档站

文档站用 Hugo 0.172.4、Go 1.27.5 和 [OINK](https://oink.pgsty.com/) v1.9.1 主题，版本固定在 `docs/go.mod`。第一次运行要联网下载主题。

```sh
make serve
```

打开 [http://127.0.0.1:1313/](http://127.0.0.1:1313/)。换端口用 `make serve PORT=1414`。文档站只监听本机。

## 改第一处规则

1. 先在 `apps/server/tests/` 里写一个会失败的测试，用合成的企业和单据。动到库存、资金或权限时，再写一条重复提交、一条同时操作和一条越权的。
2. 改 `apps/server/erp/` 里的程序。改了表结构就在 `erp/migrations/` 里新增一个编号更大的脚本，不要改已经上线的脚本。
3. 页面在 `apps/web/src/` 里改，`make web` 打包后在电脑和手机宽度下各看一遍。
4. 跑 `make -j6 test-app`。改了接口就 `make api`，并同步这里的文档。代码在哪见[代码地图](/docs/modules/)。
