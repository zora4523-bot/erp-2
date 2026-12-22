/** 第一阶段只用合成商品和整数分。这里没有交易、登录、打印记次接口。 */
export const sheets = {
  a4: { name: 'A4 销售单', width: 210, height: 297, margin: 12 },
  triple: { name: '三联单', width: 241, height: 140, margin: 7 },
  r80: { name: '80 mm 小票', width: 80, height: 0, margin: 4 },
  r58: { name: '58 mm 小票', width: 58, height: 0, margin: 5 },
  statement: { name: 'A4 对账单', width: 210, height: 297, margin: 12 }
} as const

export type Sheet = keyof typeof sheets
export type Line = { id: number; qty: number }
export type Sample = { paper: Sheet; prices: boolean; rows: Line[] }
/** 新预览响应可能晚于关闭、编辑或已取消的旧请求。仅接受当前请求，并拒绝已关闭的标识。 */
export class PreviewRequest {
  private epoch = 0
  private pending = false
  private closed = new Set<string>()
  begin() {
    this.closed.clear()
    this.pending = true
    return ++this.epoch
  }
  close(id:string) {
    if (this.pending) this.closed.add(id)
  }
  cancel() {
    ++this.epoch
    this.closed.clear()
    this.pending=false
  }
  accept(epoch:number,id:string) {
    if (epoch !== this.epoch || !this.pending) return false
    this.pending=false
    const valid=!!id && !this.closed.has(id)
    this.closed.clear()
    return valid
  }
}

export type Output = { id: string; message: string }
export interface Bridge {
  preview(sample: Sample): Promise<Output>
  system(id: string): Promise<string>
  dismiss(): Promise<void>
}

const seed = [
  ['000001', '山泉水', '瓶', 200],
  ['000002', '轻焙乌龙茶', '盒', 2860],
  ['000003', '海盐苏打饼干', '袋', 850],
  ['A104', '云南小粒咖啡豆 · 中度烘焙 250 克', '包', 4950],
  ['000005', '山泉水 24 瓶装', '箱', 4200],
] as const

export const goods = Array.from({ length: 10_000 }, (_, index) => {
  const id = index + 1
  const [code, name, unit, cents] = seed[index] ??
    [String(id).padStart(6, '0'), '样品商品 ' + id, '件', 100 + id]
  return { id, code, name, unit, cents }
})
const codes = new Map(goods.map(g => [g.code as string, [g.id]]))
codes.set('DUP', [1, 5])

export type Scan = { ids: number[]; error?: string }
/** 组字期间和结束当次的回车不能入单。新的粘贴和独立按键不沿用旧拒绝状态。 */
export function createScanGuard(defer: (f: () => void) => void = f => { setTimeout(f, 0) }) {
  let active = false
  let ended = false
  let revision = 0
  function reset() {
    revision++
    ended = false
  }
  return {
    start() { reset(); active = true },
    finish() {
      active = false
      ended = true
      const token = ++revision
      defer(() => { if (token === revision) ended = false })
    },
    composing: () => active,
    rejectEnter: (native: boolean) => active || ended || native,
    freshInput(native: boolean, type = '') {
      if (active || native || /composition/i.test(type)) return false
      reset()
      return true
    },
    clear(input: { value: string } | null) {
      reset()
      if (input) input.value = ''
    }
  }
}

export function identify(input: string, composing = false): Scan {
  if (composing) return { ids: [], error: '请切换英文输入法后重扫' }
  const code = input.replace(/[０-９ａ-ｚＡ-Ｚ]/g, c => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
  if (!/^[!-~]{1,40}$/.test(code)) return { ids: [], error: '请检查条码中的空格、字符和长度' }
  const ids = codes.get(code)
  return ids ? { ids: [...ids] } : { ids: [], error: '没有匹配的样品，请重新扫码' }
}

export function add(rows: Line[], id: number): Line[] {
  if (!Number.isSafeInteger(id) || !goods[id - 1]) throw new Error('找不到样品')
  const found = rows.find(r => r.id === id)
  if (found) {
    if (found.qty >= 9999) throw new Error('每行最多 9,999 件')
    return rows.map(r => r.id === id ? { id, qty: r.qty + 1 } : r)
  }
  if (rows.length >= 500) throw new Error('每张样单最多 500 行')
  return [...rows, { id, qty: 1 }]
}

export function sum(rows: Line[]) {
  return rows.reduce((v, r) => v + goods[r.id - 1].cents * r.qty, 0)
}

export function money(cents: number) {
  return Math.floor(cents / 100).toLocaleString('en-US') + '.' + String(cents % 100).padStart(2, '0')
}

export function sampleRows() {
  return [{ id: 1, qty: 2 }, { id: 2, qty: 1 }, { id: 3, qty: 3 }, { id: 4, qty: 1 }]
}

function exact(value: unknown, names: string[]): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === names.length && names.every(k => Object.hasOwn(value, k))
}

export function parseSample(data: unknown): Sample {
  if (!exact(data, ['rows', 'prices', 'paper']) ||
    typeof data.paper !== 'string' || !Object.hasOwn(sheets, data.paper) ||
    typeof data.prices !== 'boolean' || !Array.isArray(data.rows) ||
    data.rows.length < 1 || data.rows.length > 500 ||
    (data.paper === 'statement' && !data.prices)) throw new Error('样张参数无效')
  const ids = new Set<number>()
  const rows: Line[] = []
  for (const row of data.rows) {
    if (!exact(row, ['id', 'qty']) || typeof row.id !== 'number' || typeof row.qty !== 'number' ||
      !Number.isSafeInteger(row.id) || !Number.isSafeInteger(row.qty) || !goods[row.id - 1] ||
      ids.has(row.id) || row.qty < 1 || row.qty > 9999) throw new Error('样张商品行无效')
    ids.add(row.id)
    rows.push({ id: row.id, qty: row.qty })
  }
  return { paper: data.paper as Sheet, prices: data.prices, rows }
}

/** 仅在两端样单对照时注入，使用相同页面时钟，剔除外层输入驱动的往返。 */
export function installScanProbe() {
  const samples: {ms: number; qty: number}[] = []
  const field = document.querySelector<HTMLInputElement>('#barcode')!
  const onEnter = (e: KeyboardEvent) => {
    if (e.key !== 'Enter' || e.repeat || e.isComposing) return
    const start = performance.now()
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const qty = Number(document.querySelector('#count')!.textContent)
      samples.push({ms: performance.now() - start, qty})
    }))
  }
  field.addEventListener('keydown', onEnter, true)
  Object.defineProperty(window, 'finishScanMeasurement', {
    configurable: true,
    value: () => {
      field.removeEventListener('keydown', onEnter, true)
      Reflect.deleteProperty(window, 'finishScanMeasurement')
      return samples
    }
  })
}

export type PrintResult = 'accepted' | 'cancelled' | 'unknown'
export type PrintMode = 'direct' | 'system'
type Deadline = (fn: () => void, delay: number) => () => void

/** 只对指定队列直打计时。迟到、重复回调和已中断的任务不能改变结论。 */
export function dispatch(mode: PrintMode, submit: (done: (ok: boolean, reason: string) => void) => void,
  signal: AbortSignal, after: Deadline = (fn, ms) => {
    const id = setTimeout(fn, ms)
    return () => clearTimeout(id)
  }): Promise<PrintResult> {
  return new Promise(resolve => {
    let settled = false
    let stop = () => {}
    const finish = (outcome: PrintResult) => {
      if (settled) return
      settled = true
      stop()
      signal.removeEventListener('abort', interrupt)
      resolve(outcome)
    }
    const interrupt = () => finish('unknown')
    if (signal.aborted) return interrupt()
    signal.addEventListener('abort', interrupt, { once: true })
    if (mode === 'direct') stop = after(interrupt, 30_000)
    try {
      submit((ok, why) => finish(ok ? 'accepted' :
        /^(?:print job canceled|print job cancelled|canceled|cancelled)$/i.test(why) ? 'cancelled' : 'unknown'))
    } catch { interrupt() }
  })
}
