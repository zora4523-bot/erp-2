// 外设设置在鸿蒙里的替身。蓝牙小票由打印页的按钮走原生配对，这里只管系统打印和云打印盒子的默认值。
// 页面不能写本机存储，默认值只在本次登录期间保留。纸型由 harmony.tsx 另行加密保存。
import type { Pda, Peer } from './android'
import { drafts } from './host'
import { useMe } from './session'

export type PrinterPlan = {
  mode: 'system' | 'bluetooth' | 'cloud'
  peer?: Peer
  channel?: string
  box?: number
  paper: string
  font: 1 | 2
  title: string
  template: 'standard' | 'simple'
  sizes: boolean
  attributes: boolean
  footer: string
  pacing: 0 | 10 | 30
  protocol: 'escpos' | 'tspl' | 'zpl'
  layout: string
}

export function readOption<T>(key: string, defaults: T): T {
  try {
    return { ...defaults, ...JSON.parse(drafts.get(key) || '{}') }
  } catch {
    return defaults
  }
}

export function planFor(prefix: string, type: string) {
  const labels = type === 'label'
  return readOption<PrinterPlan>(prefix + type, {
    mode: labels ? 'cloud' : 'system',
    paper: drafts.get('paper') ?? 'a4',
    font: 1,
    title: '',
    template: 'standard',
    sizes: false,
    attributes: true,
    footer: '',
    pacing: 10,
    protocol: labels ? 'tspl' : 'escpos',
    layout: '',
  })
}

export function usePeripheralKey() {
  const { account, company } = useMe()
  return `peripheral:${company.id}:${account.id}:`
}

export const initialPda: Pda = { enabled: false, action: '', extra: '', encoding: 'UTF-8' }

/** 鸿蒙没有手持机广播。键盘式扫码枪照常往输入框里打字。 */
export function useBarcode(_receive: (code: string) => void, _active = true, _inSheet = false, _saved?: Pda) {
  return false
}
