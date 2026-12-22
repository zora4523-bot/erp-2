---
title: "Pigsty 部署与扩容"
description: "按试用、收费和扩容配置数据库，分开运行与运维身份，验证切主、备份和恢复。"
weight: 25
type: docs
---

使用仓库 `ops/pigsty/` 中的 `erp.yml`、`erp-alert.yml` 和《数据库规划》。模板对应 Debian 13、Pigsty 4.7.0 和 PostgreSQL 18。先替换示例内网地址，在仓库外生成正式配置，核对随机密码、证书、对象存储和通知接收人。只向应用开放 HTTPS，数据库走内网。

## 分阶段部署

| 阶段 | 数据库主机，不含应用主机 | 放行条件 |
|---|---|---|
| 内部试用 | 首组 `pg-erp` 1 台，含 `platform` 和 `biz0` | 可以接受停机。验证加密备份、归档和重建。单机无自动接管 |
| 收费前 | 启用模板【二】，首组共 3 台 | 三成员 etcd，Patroni 采用 quorum，要求 1 个同步副本。验证主库失联、旧主隔离、重连和账目 |
| 扩容 | 启用【三】，增加 `pg-biz1`，以后逐组增加 | 模板新增组为 2 台，降级到单机时再故障可能丢单。需要同等冗余时改用 3 台并复测 |

高峰 CPU 超过 50% 或单库超过 500 GB 时评估升级或加组。先按磁盘余量、恢复时长和实际负载提前扩容。容量估算不能代替压测。应用可按需增加进程或主机，所有实例共享附件桶。按主机数、进程数、库数和 `DB_POOL_MAX` 计算应用连接上限，另留运维余量。

## 连接与初始化

| 使用者 | 配置 | 地址 |
|---|---|---|
| FastAPI 的 `erp_app` | `DB_URLS` 中的 `platform`、`biz0` | 应用机 `127.0.0.1:5433` |
| 扩容后的 `erp_app` | `DB_URLS` 中的 `biz1` | 应用机 `127.0.0.1:5441` |
| 运维的 `erp_owner` | `DB_OWNER_URLS`，键与实际数据库名一致 | 对应集群内网 5436 主库入口，使用 TLS |
| 单企业恢复的来源 | `ERP_RESTORE_URL` | 隔离恢复机上指定业务库的 5436 入口 |

应用机的 HAProxy 根据 8008 主库健康检查，把流量转到当前主库的 PgBouncer 6432。组内切主不改地址。应用容器须能访问宿主机入口。新增组后更新所有实例的连接配置并滚动重启。运行服务只注入运行凭据。

1. 在每个库上以所有者授予运行角色连接权限，例如 `GRANT CONNECT ON DATABASE biz0 TO erp_app;`。对 `platform` 和新增库分别执行。表权限由迁移脚本逐张授予。
2. 激活虚拟环境并进入 `apps/server`，在独立运维环境设置 `DB_OWNER_URLS` 后执行 `python -m erp migrate`。新库 `bizN` 的序列从 `N × 10¹² + 1001` 起步。确认运行角色能经连接池登录，跨企业访问失败。
3. 在独立运维环境设置 `DB_OWNER_URLS` 和 `ERP_OPS_KEY`（至少 32 字节），管理运营后台账号：
   - `python -m erp vendor <手机号> <姓名> <角色>`：创建或更新运营账号（角色为 `admin`、`support`、`finance`、`release`）。每次都会重设密码、解除封禁，并退出该账号的全部登录。首次创建时只打印一次 `otpauth://` 动态码绑定地址，重复执行会保留原有 `totp_nonce`。
   - `python -m erp vendor-disable <手机号> [原因]`：停用该运营账号并清理其全部 `staff_session` 会话。只停后台权限，客户主站仍能登录；员工离职请由管理员在后台停用整个账号。
   - `python -m erp vendor-reset-totp <手机号> [原因]`：更换 `totp_nonce`、归零 `totp_step`、清理全部会话，并打印一次新的 `otpauth://` 绑定地址。
   客户要求带走数据或注销时，在同一环境执行，做法见[企业开通与账号](/docs/saas/#注销)：
   - `python -m erp export <企业编号> <文件.zip> <原因>`：导出一家的全部数据和图片，文件只有当前用户能读，已有同名文件时拒绝。
   - `python -m erp purge <企业编号> <原因>`：清除已暂停企业的业务数据、图片和登录账号。`DB_OWNER_URLS` 必须写全所有业务库，漏了会在动手前报错。
   - `python -m erp forget <手机号> <原因>`：注销一名员工的个人账号。

   清除图片要有附件桶的 `ListBucket` 和 `DeleteObject` 权限。应用平时只需读写，不必给它；执行时临时用另一把有权限的 `ERP_S3_KEY`、`ERP_S3_SECRET`。
4. 打开 `ERP_HTTPS`、关闭 `ERP_OPEN_SIGNUP`，不运行示例数据命令。按[配置表](/docs/architecture/#配置)设置附件桶。用 systemd 分别管理两个独立进程，由受信代理终止 HTTPS：
   - 客户主站：`ERP_ROLE=app uvicorn erp.main:app --host 127.0.0.1 --port 8000 --workers 4 --proxy-headers`
   - 运营后台：`ERP_ROLE=ops ERP_OPS_KEY=... ERP_OPS_WEB_DIR=/路径/apps/ops/dist uvicorn erp.main:app --host 127.0.0.1 --port 8001 --workers 2 --proxy-headers`
5. 开新组时只在新库就绪后执行[单企业迁移](/decisions/tenant/#搬家和找回)。验证已登录用户的下一次读写、重复开单、两边的路由和其他企业的连续性。

### 运营后台反向代理

- 为运营后台分配独立域名（如 `ops.example.com`），同源托管 `apps/ops/dist` 并反代 `/api/ops/*` 和 `/api/vendor/*` 到 `ERP_ROLE=ops` 进程。
- `--proxy-headers` 默认只信任本机的代理。代理在另一台机器上时，两个进程都要把 `--host` 换成应用机的内网地址、用防火墙只放行代理，并加 `--forwarded-allow-ips=<代理的 IP>`，否则登录审计和按 IP 锁定拿到的都是代理的地址。代理要用真实来源覆盖 `X-Forwarded-For`，不要原样转发客户端自带的值。
- 不配置 CORS（运营后台不接受跨域请求），不加载任何远程页面包。
- 必须启用 HTTPS：开启 `ERP_HTTPS=1` 后，会话 Cookie 使用 `__Host-erp_ops`（强制 `Secure`、`HttpOnly`、`Path=/`、无 `Domain`）。
- 建议在反向代理或防火墙层限制仅可通过 VPN 或公司出口 IP 白名单访问。

## 运维与恢复

pgBackRest 周一全备，其他日增量并持续归档 WAL，备份加密，目标覆盖最近 35 天。备份桶和附件桶分别开启版本控制，限制删除历史版本，密钥另行加密保管。附件桶另设一条生命周期规则：被删除或覆盖的历史版本 35 天后清除，和数据库备份同时过期，注销企业才算清干净。验证实际可恢复范围，包括最早可用全备、连续 WAL 和附件版本。演练备份过期、归档中断、磁盘不足和告警送达。模板的两条备份告警需要另接通知渠道。

误删单户时在隔离环境按时间点恢复当时的集群，再按[单企业恢复流程](/decisions/tenant/)只替换目标企业。每季度以及升级、扩容后重做演练。按[上线清单](/verify/gates/)记录实测结果，单机与双机降级期间不承诺零丢失。
