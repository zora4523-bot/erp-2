# 第三方来源与分发说明

ERP 2 的源代码归相应贡献者所有。数据库、依赖和文档主题通过各自渠道获取，不随仓库分发。

- 进销存程序运行时从 PyPI 和 npm 安装依赖，版本固定在 [requirements.txt](apps/server/requirements.txt) 和 [package-lock.json](apps/web/package-lock.json)，仓库不附带它们的代码。服务器依赖为 FastAPI、Starlette、Pydantic、uvicorn、uvloop、httptools、boto3、asyncpg、openpyxl、pypinyin 和 tzdata，使用 MIT、BSD-3-Clause 或 Apache-2.0 许可。页面打包后含有 React、React Router、TanStack Query、big.js 和 Lucide 图标，分发打包结果时应保留各自的 MIT 或 ISC 声明。
- Windows 技术验证版版本见 [桌面依赖锁](apps/desktop/package-lock.json)。测试包随附 Electron 的 LICENSE 和 LICENSES.chromium.html，应用归档内保留 React、React DOM、Scheduler 和 Lucide 声明。Windows SDK 仅用于构建验证。[浏览器对照测试依赖](apps/desktop/tests/browser/package-lock.json)中的 Playwright Core 采用 Apache-2.0 许可，仅运行测试时使用。后续发行仍需按实际打包内容复核。
- [PostgreSQL](https://www.postgresql.org/) 与 [Pigsty](https://github.com/pgsty/pigsty) 分别获取。[运维目录](ops/pigsty)提供项目使用的 Pigsty 4.7.0 配置模板与告警规则。仓库不捆绑数据库或运维镜像。
- 本站使用 [OINK v1.9.1](https://github.com/pgsty/oink/tree/v1.9.1) Hugo 模块，基于 Docsy 开发。上游 [NOTICE](https://github.com/pgsty/oink/blob/v1.9.1/NOTICE)、[Apache License 2.0](https://github.com/pgsty/oink/blob/v1.9.1/LICENSE) 及 [浏览器组件清单](https://github.com/pgsty/oink/blob/v1.9.1/VENDOR.json) 单独适用。再次分发生成站点时应保留适用声明。

发布托管版本时，在产品界面为远程使用者提供对应版本源码、实际修订和构建说明。分发前检查实际依赖图、上游声明和许可证兼容性。仓库的文件许可检查不覆盖未来制品。
