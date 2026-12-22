import { Capacitor, registerPlugin } from '@capacitor/core'
import type { DocumentWriter } from './native-file'

type Vault = {
  restore(o: { server: string }): Promise<{ token?: string; debug: boolean }>
  store(o: { server: string; token: string | null }): Promise<void>
}

// 同一套网页也会下发给旧外壳，不能只凭平台名判断插件存在。
const plugin = <T extends object>(name: string) =>
  Capacitor.getPlatform() === 'ios' && Capacitor.isPluginAvailable(name) ? registerPlugin<T>(name) : null

export const iosScan = plugin<{ scan(o?: { maxLength?: 100 | 160 }): Promise<{ code?: string }> }>('ErpScan')
export const iosFiles = plugin<DocumentWriter>('ErpFileExport')
export const airPrint = plugin<{ print(): Promise<{ submitted: boolean }> }>('ErpPrint')
export const iosVault = plugin<Vault>('ErpSessionVault')
