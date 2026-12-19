# 在 ERP 2 中协作

## 改动入口

- 先阅读 [开发指南](docs/content/docs/start.md)、[架构](docs/content/docs/architecture.md)、[验收清单](docs/content/verify/gates.md)和 [许可分界](LICENSE.md)。确定当前修改针对哪个动作、哪个岗位、哪个企业以及一条必须失败的路径。
- 业务方法位于 Odoo 插件，平台编排只管理企业生命周期。参考行为代码和测试身份不能导入生产鉴权。
- 所有接口的源文件位于 `docs/static/openapi/`。有破坏性的变化同时更新消费端、接口版本、用例与升级说明。任何新增操作默认不允许模型调用。
- 客户端和接口只可引用边界内允许的代码。模型不得自行确认、审批、付款、打印或跨企业查询。不要将密钥、用户凭据、真实客户数据、第三方安装包或本地路径放入示例与提交。

## 验证

- `make test` 检查 Python 契约与业务规则，`make test-clients` 检查两端状态，`make verify` 再构建并核对文档输出。完整环境要求见根目录说明。
- 改 Odoo、估值、角色或通知时，用 `make lab-odoo` 在一次性实例复测。恢复相关修改另跑 `make lab-pg`。明确区分实跑结果、归档样本和设计要求。
- 站点使用 [OINK](https://oink.pgsty.com/docs/start/) Hugo 模块。站点自有部分为 `docs/hugo.yml`、`docs/data`、`docs/content`、`docs/static`、`docs/assets` 与构建检查脚本。优先使用内置组件和 Markdown，不直接编辑依赖缓存或生成目录。保持站点预览仅绑定本机，核查中文搜索、暗色、手机、图表和接口。
- 发布时只列入仓库源码，核对 REUSE 清单与第三方来源。记录构建版本、实际覆盖和未验证条件。
