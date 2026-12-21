import { Capacitor, registerPlugin } from '@capacitor/core'

interface Device {
  restore(o: { server: string }): Promise<{ token?: string; debug: boolean }>
  store(o: { server: string; token: string | null }): Promise<void>
  scan(): Promise<{ code?: string }>
  createFile(o: { name: string }): Promise<{ ready: boolean }>
  writeFile(o: { data: string; last: boolean }): Promise<void>
  cancelFile(): Promise<void>
  reminders(o: { scope: string; enabled?: boolean }): Promise<{ enabled: boolean }>
}

interface Printer {
  print(o: { lines?: string[]; width?: number }): Promise<{ submitted: boolean }>
}

const android = Capacitor.getPlatform() === 'android'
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
export async function saveDocument(blob: Blob, name: string) {
  if (!blob.size) throw new Error('服务器返回的文件为空')
  if (!device || !(await device.createFile({ name })).ready) return
  try {
    const size = 192 * 1024
    for (let i = 0; i < blob.size; i += size) {
      const data = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onerror = () => reject(new Error('无法读取导出文件'))
        reader.onload = () => resolve(String(reader.result).split(',')[1])
        reader.readAsDataURL(blob.slice(i, i + size))
      })
      await device.writeFile({ data, last: i + size >= blob.size })
    }
  } catch (e) {
    await device.cancelFile()
    throw e
  }
}
