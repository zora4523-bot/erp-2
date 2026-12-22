import { useEffect, useMemo, useRef } from 'react'
import { input, type Pda, type Peer } from './android'
import { prefs } from './desktop'
import { scope } from './native'
import { useMe } from './session'
import { toast } from './ui'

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
    return { ...defaults, ...JSON.parse(prefs.getItem(key) || '{}') }
  } catch {
    return defaults
  }
}
export function planFor(prefix: string, type: string) {
  const labels = type === 'label'
  return readOption<PrinterPlan>(prefix + type, {
    mode: labels ? (input ? 'bluetooth' : 'cloud') : 'system',
    paper: prefs.getItem('paper') ?? 'a4',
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
  return `peripheral:${scope()}${company.id}:${account.id}:`
}

export const initialPda: Pda = { enabled: false, action: '', extra: '', encoding: 'UTF-8' }

let receivers = 0
// 只在有明确接收目标的页面注册。输入仅用于查找、编辑，不代替任何确认操作。
export function useBarcode(receive: (code: string) => void, active = true, inSheet = false, saved?: Pda) {
  const key = usePeripheralKey() + 'pda',
    callback = useRef(receive)
  callback.current = receive
  const config = useMemo(() => saved ?? readOption(key, initialPda), [key, saved])
  useEffect(() => {
    const listener = input
    if (!listener || !active || !config.enabled) return
    let closed = false
    receivers += 1
    const handle = listener.addListener('barcode', ({ code }) => {
      if (!closed && document.visibilityState === 'visible' && (inSheet || !document.querySelector('dialog[open]'))) callback.current(code)
    })
    listener.listen(config).catch((e) => {
      if (!closed) toast(e.message, 'bad')
    })
    return () => {
      closed = true
      if (--receivers === 0) void listener.listen(initialPda).catch(() => {})
      void handle.then((h) => h.remove()).catch(() => {})
    }
  }, [key, active, inSheet, config.enabled, config.action, config.extra, config.encoding])
  return config.enabled && !!input
}
