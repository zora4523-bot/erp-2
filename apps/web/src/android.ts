import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'

interface Device {
  restore(o: { server: string }): Promise<{ token?: string; debug: boolean }>
  store(o: { server: string; token: string | null }): Promise<void>
  scan(o?: { maxLength?: 100 | 160 }): Promise<{ code?: string }>
  createFile(o: { name: string; png?: boolean }): Promise<{ ready: boolean }>
  writeFile(o: { data: string; last: boolean }): Promise<void>
  cancelFile(): Promise<void>
  reminders(o: { scope: string; enabled?: boolean }): Promise<{ enabled: boolean }>
}

interface Printer {
  print(o: { lines?: string[]; width?: number }): Promise<{ submitted: boolean }>
}

export type Pda = { enabled: boolean; action: string; extra: string; encoding: string }
interface Input {
  listen(o: Pda): Promise<void>
  addListener(name: 'barcode', f: (v: { code: string }) => void): Promise<PluginListenerHandle>
}
interface Share {
  begin(): Promise<void>
  write(o: { data: string; last: boolean }): Promise<void>
  cancel(): Promise<void>
}
export type Transport = 'ble' | 'classic'
export type Peer = { address: string; name: string; transport: Transport; paired?: boolean }
export type LinkState = { connected: boolean; busy?: boolean; sending?: boolean; interrupted?: boolean; name?: string; address?: string; transport?: Transport; channels?: string[] }
interface Radio {
  discover(o: { transport: Transport; operation: string }): Promise<{ devices: Peer[] }>
  connect(o: Pick<Peer, 'address' | 'transport'> & { operation?: string }): Promise<LinkState>
  status(): Promise<LinkState>
  acknowledge(): Promise<void>
  disconnect(o?: { operation: string }): Promise<void>
  send(o: { address: string; transport: Transport; channel?: string; pacing?: number; data: string }): Promise<void>
  addListener(name: 'status', f: (status: LinkState) => void): Promise<PluginListenerHandle>
}
const android = Capacitor.getPlatform() === 'android'
export const input = android && Capacitor.isPluginAvailable('ErpInput') ? registerPlugin<Input>('ErpInput') : null
export const radio = android && Capacitor.isPluginAvailable('ErpRadio') ? registerPlugin<Radio>('ErpRadio') : null
const share = android && Capacitor.isPluginAvailable('ErpShare') ? registerPlugin<Share>('ErpShare') : null
export const device = android ? registerPlugin<Device>('ErpDevice') : null
export const printer = android ? registerPlugin<Printer>('ErpPrinter') : null

/** 只接受服务器的根地址。调试包连接本机时用 adb reverse，局域网也走 HTTPS。 */
export function validServer(address: string, debug: boolean) {
  try {
    const u = new URL(address)
    return u.origin === address && (u.protocol === 'https:' ||
      (debug && u.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(u.hostname)))
  } catch {
    return false
  }
}

/** 大工作簿分块写。桥上同时最多一段 256 KiB 的 Base64，不为整个文件再造一个字符串。 */
export async function saveDocument(blob: Blob, name: string, sharing = false) {
  if (!blob.size) throw new Error('服务器返回的文件为空')
  const png = blob.type === 'image/png'
  if (!device || !share) throw new Error('需要安卓设备')
  if (sharing) await share.begin()
  else if (!(await device.createFile({ name, png })).ready) return
  try {
    const size = 192 * 1024
    for (let i = 0; i < blob.size; i += size) {
      const data = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onerror = () => reject(new Error('无法读取导出文件'))
        reader.onload = () => resolve(String(reader.result).split(',')[1])
        reader.readAsDataURL(blob.slice(i, i + size))
      })
      const part = { data, last: i + size >= blob.size }
      if (sharing) await share.write(part)
      else await device.writeFile(part)
    }
  } catch (e) {
    await (sharing ? share.cancel() : device.cancelFile())
    throw e
  }
}
