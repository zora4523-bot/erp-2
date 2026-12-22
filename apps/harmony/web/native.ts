// 网页、安卓和 iOS 共用的平台模块在鸿蒙里的替身。登录凭证、服务器地址和文件都由原生侧保管，
// 页面只需要知道自己在 App 里。返回键和标签栏见 harmony.tsx。
import { about } from './about'

export { device as scanner } from './android'
export const platform: string = 'harmony'
export const inApp = true
export const appVersion = about.version
export const serverEditable = false
export const server = () => ''
export const scope = () => ''
