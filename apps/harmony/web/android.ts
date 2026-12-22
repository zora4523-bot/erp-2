// 安卓外设接口在鸿蒙里的替身。只有相机扫码有对应能力，手持机广播、直连标签机和分享图片没有，页面按“没有这个设备”处理。
import { readCode } from './harmony'

export type Pda = { enabled: boolean; action: string; extra: string; encoding: string }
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
  addListener(name: 'status', f: (status: LinkState) => void): Promise<{ remove(): Promise<void> }>
}
interface Input {
  listen(o: Pda): Promise<void>
  addListener(name: 'barcode', f: (v: { code: string }) => void): Promise<{ remove(): Promise<void> }>
}
export const input = null as Input | null
export const radio = null as Radio | null
export const printer = null
export const device = {
  scan: async (o?: { maxLength?: number }): Promise<{ code?: string }> => ({ code: await readCode(o?.maxLength) }),
}
