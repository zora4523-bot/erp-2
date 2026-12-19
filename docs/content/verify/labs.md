---
title: "复现实验"
description: "三条路径分别验证接口与规则、同机数据库恢复、Odoo 单库通知及业务样单。"
weight: 20
type: docs
---

实验只接受合成输入。选择普通用户、独立目录和临时测试机。先按[开发指南](/docs/start/)准备 Python 3.12 和契约虚拟环境。第二、三项需要完整 PostgreSQL 18，包括客户端、服务器、备份工具和 `unaccent`、`pg_trgm`、`btree_gist` 扩展。

## 1. 快速测试

```sh
make test
make capacity
```

测试会解析 OpenAPI，检查工具可见性、凭据类型、撤权、重复确认、行金额和像素框。跨期和接管的顺序规则用于发现反例。名称带 `recorded` 的测试只核对仓库已有样本，不能据此断言在当前机器重跑了完整实验。

## 2. PostgreSQL 同机恢复

```sh
export PG_BIN="$(pg_config --bindir)"
"$PG_BIN/postgres" --version
make lab-pg PG_BIN="$PG_BIN"
```

运行 `tests/postgres/recover.py` 时不会接收现存的数据库地址。它创建同机临时主库、同步副本和还原实例，仅使用私有目录内的 Unix 套接字。**会异常停止它自己创建的临时主库**，之后手工提升副本，并在退出时清理。测试所用本地信任认证仅适合这个隔离目录。

通过条件包括备份通过验证、只有甲的恢复点前记录出现在新库、恢复后的附件摘要匹配、乙仍保留三次更新、已签发的 102 号未复用，以及提升后可以读取原来两笔已确认交易。对照 `examples/postgres-recovery.json`。技术序列可以跳号，检查新值未与既有记录冲突。

## 3. Odoo 与两家企业

```sh
make lab-setup
make lab-odoo PG_BIN="$PG_BIN"
```

`make lab-setup` 只在首次准备时运行。将下载五份固定版本的外部源码，在 `.refs` 目录展开，需要足够的磁盘空间和联网权限。若出现摘要差异，停止并核查上游提交和归档格式，不要跳过校验。已准备本地归档时可单独运行下载脚本并传入 `--archives /path/to/archives`。该目录应含 `odoo19.tar.gz`、`queue.tar.gz`、`server-tools.tar.gz`、`stock-logistics-workflow.tar.gz` 和 `reporting-engine.tar.gz`。

`tests/odoo/build_single_db.py` 对七个上游文件校验摘要，只改临时副本。`run_lab.py` 分别用开通和日常数据库角色执行前置安装及测试。上游签名、模块许可和依赖检查仍需在制品分发前另做。依赖锁仅用于复现实验，禁止未经生产审查直接作为上线镜像。

| 检查 | 对照 `examples/odoo19-evidence.json` |
|---|---|
| 库隔离 | 两个日常运行角色连接系统库、模板库和对方库共 6 次被拒 |
| 通知 | 两端同名通道各收到本库两种通知，另一库收到 0 条。错误配置被拒 |
| 门店 | 两名普通员工仅能读获准门店，互相不可见，不能查看完整成员清单或增删改门店 |
| 估值与结转 | 出库 21 元、退回 7 元，期末库存 207 元，毛利 10 元，结转借贷平衡 |
| 计税草稿 | 两个 3 件样单分别为 36 元、40.68 元。最小金额样单合计 0.01 元 |

### 证据边界

Odoo 实验使用原生 ORM，大部分账务样单由测试管理员操作，门店权限使用两个普通员工单独检查。没有开启 HTTP 和常驻调度，WebSocket 接收方为测试替身。数据库角色和应用员工是两种不同的身份。以上均不构成真实多租户安全评估、财税合规意见或生产性能数据。下一步按[上线清单](/verify/gates/)取得证据。
