# 在 ERP 2 中协作

## 改动入口

- 先读[从这里开始](docs/content/docs/start.md)、[技术架构](docs/content/docs/architecture.md)、[代码地图](docs/content/docs/modules.md)、[Pigsty 部署](docs/content/docs/pigsty.md)和[上线清单](docs/content/verify/gates.md)。确定这次修改针对哪个动作、哪个岗位、哪家企业，以及一条必须被拒绝的路径。
- 服务器在 `apps/server`，页面在 `apps/web`。平台库通过 `company.db` 定位唯一活动业务库。业务库用 `tenant.id` 和明细表的 `company` 做 RLS 隔离。库存、往来、资金三本流水只增不改；金额用 Decimal，接口里用字符串。库存、成本、往来和资金只在 `erp/engine.py` 里变动，并按固定顺序加锁。
- 新增会动账的动作时，重复提交、同时操作和越权各写一条测试。新业务明细表要带 `company` 列、打开行级隔离，并只给 `erp_app` 需要的权限。表结构改动写成 `erp/migrations/` 里编号更大的新脚本。
- 调整业务表时同步验证搬库和单企业恢复，保留外键校验及当前授权。运行服务只用 `erp_app`。迁移和恢复用单独的 `erp_owner` 运维环境。调整拓扑时同步 `ops/pigsty/`、部署手册和验收用例。
- 不要把密钥、用户凭据、真实客户数据、第三方安装包或本地路径放进代码、示例和提交。

## 验证

- 改了服务器跑 `make -j6 test-app`，它会自己起临时数据库，不碰 `.lab/` 里的数据。改了页面先 `make web`，再在电脑和手机宽度下各看一遍。
- 改了接口跑 `make api`，重新导出 `docs/static/openapi/app.json`，并给新接口在 `tools/app_openapi.py` 里写一句中文说明。
- 行为变了就同步 `docs/content` 里对应的页面。提交前跑 `make verify`：测试、核对接口说明、生成文档站并检查链接。
- 文档站使用 [OINK](https://oink.pgsty.com/docs/start/) Hugo 模块。站点自有部分为 `docs/hugo.yml`、`docs/data`、`docs/content`、`docs/static`、`docs/assets` 与 `tools/` 里的脚本。优先用内置组件和 Markdown，不直接编辑依赖缓存或生成目录。站点预览只绑定本机。
- 发布时只列入仓库源码，核对 REUSE 清单与第三方来源。
