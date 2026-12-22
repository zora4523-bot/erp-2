/// <reference types="vite/client" />

/** 打包时由 vite.config.ts 填进来，就是 package.json 里的版本号 */
declare const __APP_VERSION__: string

interface ImportMetaEnv {
  /** 打包 App 时写进去的服务器地址，例如 https://erp.example.com。网页用不到 */
  readonly VITE_SERVER?: string
  /** 填 1 是测试包：登录页可以改服务器地址。正式包不填，地址写死，而且必须是 https */
  readonly VITE_SERVER_EDITABLE?: string
  /** 填 1 是给 Windows 客户端打的页面，由 apps/desktop 的打包脚本设 */
  readonly VITE_DESKTOP?: string
}
