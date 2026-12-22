import type { Trace } from '../OutboundTrace'
import { big, half, plain } from '../../format.ts'

export const MAX_EXCHANGE_LINES = 500

export type DraftLine = Trace & {
  uid: string
  product: number
  name: string
  spec: string
  unit: string
  stock: string
  qty: string
  unit_points: string
  note: string
}

export type ProductCandidate = {
  id: number
  name: string
  spec?: string
  code?: string
  barcode?: string
  unit: string
  stock?: string | number
  active?: boolean
  units?: { name: string; factor?: string | number; barcode?: string }[]
}

export type SourceExchangeLine = {
  n: number
  product: number
  code?: string
  barcode?: string
  product_active?: boolean
  name: string
  spec?: string
  unit: string
  qty: string | number
  unit_points: string | number
  points: string | number
  note?: string
}

export type SourceExchangeDetail = {
  id: number
  no: string
  status: string
  party: number
  party_name: string
  party_active?: boolean
  warehouse: number
  warehouse_name: string
  available_points: string | number | null
  doc_points: string | number
  actual_points: string | number
  paid_points: string | number
  lines: SourceExchangeLine[]
}

export type ExchangeDraftSeed = {
  nonce: string
  sourceId: number
  sourceNo: string
  sourceStatus: string
  party: { id: number; name: string } | null
  warehouseId: number
  lines: DraftLine[]
  warnings: string[]
}

export const uid = () => Math.random().toString(36).slice(2)

export const linePts = (l: Pick<DraftLine, 'qty' | 'unit_points'>) => half(big(l.qty).times(big(l.unit_points)), 2)

// ---------- 条码精确匹配（仅基本单位、不猜积分与辅单位） ----------

export type BarcodeMatch =
  | { ok: true; product: ProductCandidate }
  | { ok: false; reason: 'empty' | 'not_found' | 'non_base_unit' | 'ambiguous'; message: string }

export function resolveExactBarcode(rows: ProductCandidate[], rawCode: string): BarcodeMatch {
  const code = rawCode.trim()
  if (!code) return { ok: false, reason: 'empty', message: '' }

  // 只看启用商品，条码要完全相等（不把商品编号 code 当条码，也不模糊匹配）。
  // 企业可以允许重码：基本单位和大单位的条码都收齐再判断，不能见到第一个就用
  const hits: { p: ProductCandidate; aux?: { name: string } }[] = []
  for (const p of rows) {
    if (p.active === false) continue
    const base = String(p.barcode ?? '') === code
    const aux = base ? undefined : (p.units ?? []).find((u) => String(u.barcode ?? '') === code)
    if (base || aux) hits.push({ p, aux })
  }
  if (!hits.length) return { ok: false, reason: 'not_found', message: `未找到条码为“${code}”的启用商品` }
  if (hits.length > 1) return { ok: false, reason: 'ambiguous', message: `条码“${code}”匹配到多个商品，请手工选择` }

  const [{ p, aux }] = hits
  if (aux) {
    return {
      ok: false,
      reason: 'non_base_unit',
      message: `条码“${code}”对应“${p.name}”的大单位（${aux.name}），积分兑换仅支持基本单位（${p.unit}）`,
    }
  }
  return { ok: true, product: p }
}

/** 连续扫码加入明细：同商品基本单位数量 +1，新行不猜测每单位积分。 */
export function mergeScannedProduct(
  lines: DraftLine[],
  product: ProductCandidate,
  makeUid: () => string = uid,
): { lines: DraftLine[]; merged: boolean; error?: string } {
  const unit = product.unit
  const stock = String(product.stock ?? '0')
  const idx = lines.findIndex((l) => l.product === product.id && l.unit === unit)
  if (idx >= 0) {
    const next = lines.map((l, i) =>
      i === idx
        ? { ...l, name: product.name, spec: product.spec ?? '', stock, qty: plain(big(l.qty).plus(1).toString()) }
        : l,
    )
    return { lines: next, merged: true }
  }
  if (lines.length >= MAX_EXCHANGE_LINES) {
    return { lines, merged: false, error: `每张兑换单最多 ${MAX_EXCHANGE_LINES} 行` }
  }
  const added: DraftLine = {
    uid: makeUid(),
    product: product.id,
    name: product.name,
    spec: product.spec ?? '',
    unit,
    stock,
    qty: '1',
    unit_points: '',
    note: '',
  }
  return { lines: [...lines, added], merged: false }
}

// ---------- 顺序扫码队列 + 切换客户/仓库代际隔离 ----------

export type ScanController = {
  enqueue: <T>(lookup: () => Promise<T>, apply: (result: T) => void, onError?: (err: unknown) => void) => Promise<boolean>
  invalidate: () => void
  isScanning: () => boolean
  pending: () => number
  epoch: () => number
}

/**
 * 同上下文内严格 FIFO 执行扫码查询，保证连续扫同一条码不掉单；
 * 切换客户、切换仓库或关闭表单时 invalidate() 递增代际，旧扫码结果全部丢弃不串单。
 */
export function createScanController(onPendingChange?: (pending: number) => void): ScanController {
  let curEpoch = 0
  let activePending = 0
  let tail: Promise<unknown> = Promise.resolve()

  const emit = () => onPendingChange?.(activePending)

  const invalidate = () => {
    curEpoch += 1
    tail = Promise.resolve()
    if (activePending !== 0) {
      activePending = 0
      emit()
    }
  }

  const enqueue = <T,>(
    lookup: () => Promise<T>,
    apply: (result: T) => void,
    onError?: (err: unknown) => void,
  ): Promise<boolean> => {
    const myEpoch = curEpoch
    activePending += 1
    emit()
    const run = async (): Promise<boolean> => {
      if (myEpoch !== curEpoch) return false
      try {
        const res = await lookup()
        if (myEpoch !== curEpoch) return false
        apply(res)
        return true
      } catch (err) {
        if (myEpoch !== curEpoch) return false
        onError?.(err)
        return false
      } finally {
        if (myEpoch === curEpoch) {
          activePending = Math.max(0, activePending - 1)
          emit()
        }
      }
    }
    const task = tail.then(run, run)
    tail = task
    return task
  }

  return {
    enqueue,
    invalidate,
    isScanning: () => activePending > 0,
    pending: () => activePending,
    epoch: () => curEpoch,
  }
}

// ---------- 从历史兑换单复制明细到新单 ----------

export type CopyPlan = {
  ok: boolean
  error?: string
  isVoidSource: boolean
  skippedInactive: { product: number; name: string; code: string }[]
  skippedUnitMismatch: { product: number; name: string; unit: string; baseUnit: string }[]
  partyUnavailable: boolean
  warehouseChanged: boolean
  sourceHadDiscount: boolean
  insufficientPoints: boolean
  shortfallPoints: string
  copiedDocPoints: string
  availablePoints: string | null
  warnings: string[]
  seed: ExchangeDraftSeed | null
}

export function buildCopyPlan(input: {
  source: SourceExchangeDetail
  liveProducts: Record<number, ProductCandidate | undefined>
  allowedWarehouses: { id: number; name: string; active?: boolean; is_default?: boolean }[]
  canDiscount: boolean
  livePoints?: string | number | null
  makeUid?: () => string
  nonce?: string
}): CopyPlan {
  const { source, liveProducts, canDiscount } = input
  const makeUid = input.makeUid ?? uid
  const activeHomes = input.allowedWarehouses.filter((w) => w.active !== false)
  const isVoidSource = source.status === 'void'

  if (!activeHomes.length) {
    return {
      ok: false,
      error: '当前没有可用的授权仓库，无法新建兑换单',
      isVoidSource,
      skippedInactive: [],
      skippedUnitMismatch: [],
      partyUnavailable: false,
      warehouseChanged: false,
      sourceHadDiscount: false,
      insufficientPoints: false,
      shortfallPoints: '0.00',
      copiedDocPoints: '0.00',
      availablePoints: null,
      warnings: [],
      seed: null,
    }
  }

  const sameHome = activeHomes.find((w) => w.id === source.warehouse)
  const targetHome = sameHome ?? activeHomes.find((w) => w.is_default) ?? activeHomes[0]
  const warehouseChanged = !sameHome

  const copiedLines: DraftLine[] = []
  const skippedInactive: CopyPlan['skippedInactive'] = []
  const skippedUnitMismatch: CopyPlan['skippedUnitMismatch'] = []

  for (const line of source.lines) {
    const live = liveProducts[line.product]
    const active = !!live && live.active !== false && line.product_active !== false
    if (!active) {
      skippedInactive.push({ product: line.product, name: line.name, code: line.code ?? '' })
      continue
    }
    if (line.unit !== live.unit) {
      skippedUnitMismatch.push({ product: line.product, name: live.name, unit: line.unit, baseUnit: live.unit })
      continue
    }
    if (copiedLines.length >= MAX_EXCHANGE_LINES) break
    copiedLines.push({
      uid: makeUid(),
      product: live.id,
      name: live.name,
      spec: live.spec ?? line.spec ?? '',
      unit: live.unit,
      stock: String(live.stock ?? '0'),
      qty: plain(line.qty),
      unit_points: plain(line.unit_points),
      note: line.note ?? '',
    })
  }

  if (!copiedLines.length) {
    const names = [...skippedInactive.map((x) => x.name), ...skippedUnitMismatch.map((x) => x.name)]
    const detail = names.length ? `（${names.slice(0, 5).join('、')}${names.length > 5 ? ' 等' : ''}）` : ''
    return {
      ok: false,
      error: `原单商品均已停用或不可用${detail}，无法复制到新单`,
      isVoidSource,
      skippedInactive,
      skippedUnitMismatch,
      partyUnavailable: false,
      warehouseChanged,
      sourceHadDiscount: false,
      insufficientPoints: false,
      shortfallPoints: '0.00',
      copiedDocPoints: '0.00',
      availablePoints: null,
      warnings: [],
      seed: null,
    }
  }

  const availRaw = input.livePoints !== undefined ? input.livePoints : source.available_points
  const partyUsable = source.party_active !== false && availRaw !== null && availRaw !== undefined
  const party = partyUsable ? { id: source.party, name: source.party_name } : null
  const partyUnavailable = !partyUsable

  const copiedDocPts = copiedLines.reduce((acc, l) => acc.plus(linePts(l)), big(0))
  const availBig = partyUsable ? big(availRaw) : null
  const insufficientPoints = availBig !== null && copiedDocPts.gt(availBig)
  const shortfallPoints = insufficientPoints && availBig !== null ? copiedDocPts.minus(availBig).toFixed(2) : '0.00'
  const sourceHadDiscount =
    big(source.actual_points).lt(big(source.doc_points)) || big(source.paid_points).lt(big(source.actual_points))

  const warnings: string[] = []
  if (isVoidSource) {
    warnings.push(`原单 ${source.no} 已作废，复制后将作为全新兑换单重新校验，请确认是否继续。`)
  }
  if (skippedInactive.length) {
    const list = skippedInactive.slice(0, 5).map((x) => x.name).join('、')
    warnings.push(
      `以下 ${skippedInactive.length} 个商品已停用，已自动跳过：${list}${skippedInactive.length > 5 ? ' 等' : ''}。`,
    )
  }
  if (skippedUnitMismatch.length) {
    const list = skippedUnitMismatch.slice(0, 5).map((x) => x.name).join('、')
    warnings.push(`以下商品基本单位与原单不一致，已自动跳过：${list}。`)
  }
  if (partyUnavailable) {
    warnings.push(`原客户“${source.party_name}”已停用或不在当前权限范围内，请在新单中重新选择客户。`)
  }
  if (warehouseChanged) {
    warnings.push(`原仓库“${source.warehouse_name}”不可用，新单已切换为“${targetHome.name}”。`)
  }
  if (insufficientPoints && availBig !== null) {
    warnings.push(
      `客户当前可用积分 ${availBig.toFixed(2)}，低于复制明细合计 ${copiedDocPts.toFixed(2)}（还差 ${shortfallPoints}），审核前请调整或补充积分。`,
    )
  }
  if (sourceHadDiscount) {
    warnings.push(
      `原单含一次性积分优惠或减免，新单将按商品明细单据积分重算${canDiscount ? '，如需优惠请在新单中重新填写' : '（当前账号无改价权限，不能调低积分）'}。`,
    )
  }

  return {
    ok: true,
    isVoidSource,
    skippedInactive,
    skippedUnitMismatch,
    partyUnavailable,
    warehouseChanged,
    sourceHadDiscount,
    insufficientPoints,
    shortfallPoints,
    copiedDocPoints: copiedDocPts.toFixed(2),
    availablePoints: availBig !== null ? availBig.toFixed(2) : null,
    warnings,
    seed: {
      nonce: input.nonce ?? uid(),
      sourceId: source.id,
      sourceNo: source.no,
      sourceStatus: source.status,
      party,
      warehouseId: targetHome.id,
      lines: copiedLines,
      warnings,
    },
  }
}

// ---------- Ctrl+Q 新建表单内存草稿 & 双提交防护 ----------

export type ShortcutKeyEvent = {
  key: string
  code?: string
  ctrlKey: boolean
  metaKey: boolean
  altKey: boolean
  shiftKey: boolean
  repeat?: boolean
  isComposing?: boolean
}

export type DraftShortcutState = {
  isCreateFormOpen: boolean
  isTopModal: boolean
  isBusy: boolean
  isScanning: boolean
  hasSubmitted: boolean
}

export function isCtrlQ(e: ShortcutKeyEvent): boolean {
  return (
    e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    !e.shiftKey &&
    !e.isComposing &&
    (e.key === 'q' || e.key === 'Q' || e.code === 'KeyQ')
  )
}

export function shouldTriggerDraftShortcut(
  e: ShortcutKeyEvent,
  state: DraftShortcutState,
): 'trigger' | 'block_scanning' | 'ignore' {
  if (!state.isCreateFormOpen || !state.isTopModal) return 'ignore'
  if (!isCtrlQ(e)) return 'ignore'
  if (e.repeat) return 'ignore'
  if (state.isBusy || state.hasSubmitted) return 'ignore'
  if (state.isScanning) return 'block_scanning'
  return 'trigger'
}

export function createSubmitGuard() {
  let inFlight = false
  let finished = false
  return {
    tryEnter() {
      if (inFlight || finished) return false
      inFlight = true
      return true
    },
    markSucceeded() {
      finished = true
      inFlight = false
    },
    markFailed() {
      inFlight = false
    },
    isLocked: () => inFlight || finished,
    hasSucceeded: () => finished,
  }
}
