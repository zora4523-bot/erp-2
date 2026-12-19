# 第三方来源与分发说明

ERP 2 的源代码归相应贡献者所有。上游 ERP、插件、数据库及文档主题通过各自渠道获取。独立客户端只依赖公开接口，不得把服务端代码复制进客户端包。

- [Odoo Community](https://github.com/odoo/odoo) 与 [OCA](https://github.com/OCA) 的固定来源、提交和归档校验值见 [sources.json](tests/odoo/sources.json)。集成实验在独立临时副本中应用可检查的单库变更。上游源树及修改后的制品未随此仓库分发。
- [PostgreSQL](https://www.postgresql.org/) 及 [Pigsty](https://github.com/pgsty/pigsty) 分别获取。实验需要独立的 PostgreSQL 工具目录。没有捆绑数据库或生产运维镜像。
- 本站使用 [OINK v1.9.1](https://github.com/pgsty/oink/tree/v1.9.1) Hugo 模块，基于 Docsy 开发。上游 [NOTICE](https://github.com/pgsty/oink/blob/v1.9.1/NOTICE)、[Apache License 2.0](https://github.com/pgsty/oink/blob/v1.9.1/LICENSE) 及 [浏览器组件清单](https://github.com/pgsty/oink/blob/v1.9.1/VENDOR.json) 单独适用。再次分发生成站点时应保留适用声明。
- 移动和桌面打包工具、硬件 SDK、OCR 权重、中文字体及模型服务均未随仓库分发。首次采用和版本变更时核定各自授权、用途及所需声明。

发布托管版本时，在产品界面为远程使用者提供对应版本源码、实际修订和构建说明。分发前检查实际依赖图、上游声明、许可证兼容性和应用商店要求。仓库的文件许可检查不覆盖未来制品。
