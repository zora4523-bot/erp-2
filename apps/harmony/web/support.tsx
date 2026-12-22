// 客服、公告和软件名称在鸿蒙里的替身。鸿蒙端还不读公开配置，先按没填处理，页面不显示这几处。
import { readInfo } from './info'

export const useInfo = () => readInfo(undefined)
export const Support = (_: { className?: string; brief?: boolean }) => null
export const Notice = () => null
