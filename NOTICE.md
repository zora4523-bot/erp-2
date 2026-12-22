# 第三方来源与分发说明

- 鸿蒙应用使用华为 DevEco Studio、HarmonyOS SDK、Hvigor 和 ArkWeb。独立获取构建环境，仓库不分发 SDK、模拟器或开发者密钥。打包页面在“关于”列出随包依赖的许可正文。

ERP 2 的源代码归相应贡献者所有。数据库、应用依赖和文档主题由各自渠道获取。

- 安卓依赖见 [Gradle 配置](apps/mobile/android/app/build.gradle) 和[版本表](apps/mobile/android/variables.gradle)。[AndroidX](https://developer.android.com/jetpack/androidx)、[ZXing Android Embedded](https://github.com/journeyapps/zxing-android-embedded) 与 [ZXing Core](https://github.com/zxing/zxing) 采用 Apache-2.0 许可。仓库中的 [Gradle Wrapper](https://gradle.org/) 来自 Gradle 项目，按 Apache-2.0 许可使用。安卓构建将本文件、Apache-2.0 正文和 Capacitor Android 许可放入 assets，页面依赖的许可在 `assets/public/third-party-licenses.txt` 和 `assets/public/barcode-licenses.txt`。
- 进销存程序运行时从 PyPI 和 npm 安装依赖，版本固定在 [requirements.txt](apps/server/requirements.txt) 和 [package-lock.json](apps/web/package-lock.json)，仓库不附带它们的代码。服务器依赖为 FastAPI、Starlette、Pydantic、uvicorn、uvloop、httptools、boto3、asyncpg、openpyxl、pypinyin 和 tzdata，使用 MIT、BSD-3-Clause 或 Apache-2.0 许可。页面打包后含有 React、React Router、TanStack Query、big.js、Lucide 图标、[html-to-image](https://github.com/bubkoo/html-to-image)、[JsBarcode](https://github.com/lindell/JsBarcode/blob/master/MIT-LICENSE.txt) 和 [qrcode.react](https://github.com/zpao/qrcode.react)（含 [Project Nayuki 的二维码生成器](https://github.com/zpao/qrcode.react/blob/trunk/src/third-party/qrcodegen/index.ts)），分发打包结果时应保留各自的 MIT 或 ISC 声明。手机 App 另含 [Capacitor](https://capacitorjs.com/)（MIT），版本固定在 [apps/mobile/package-lock.json](apps/mobile/package-lock.json)。
- [PostgreSQL](https://www.postgresql.org/) 与 [Pigsty](https://github.com/pgsty/pigsty) 分别获取。[运维目录](ops/pigsty)提供项目使用的 Pigsty 4.7.0 配置模板与告警规则。仓库不捆绑数据库或运维镜像。
- 本站使用 [OINK v1.9.1](https://github.com/pgsty/oink/tree/v1.9.1) Hugo 模块，基于 Docsy 开发。上游 [NOTICE](https://github.com/pgsty/oink/blob/v1.9.1/NOTICE)、[Apache License 2.0](https://github.com/pgsty/oink/blob/v1.9.1/LICENSE) 及 [浏览器组件清单](https://github.com/pgsty/oink/blob/v1.9.1/VENDOR.json) 单独适用。再次分发生成站点时应保留适用声明。

发布托管版本时，在产品界面为远程使用者提供对应版本源码、实际修订和构建说明。分发前检查实际依赖图、上游声明和许可证兼容性。仓库的文件许可检查不覆盖未来制品。
