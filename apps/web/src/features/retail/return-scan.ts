import type Big from 'big.js'
import { big, plain, qty } from '../../format.ts'
import { maxReturnQty } from './model.ts'

export type ReturnDocLine = {
  n: number
  batches?: { batch: string }[]
  serials?: string[]
  secondary_unit?: string
  qtyDigits?: number
  product?: number
  name: string
  spec?: string
  code?: string | null
  barcode?: string | null
  unit: string
  base_unit?: string | null
  factor: string | number
  qty?: string | number
  base: string | number
  done: string | number
  price?: string | number
  rate?: string | number
  gift?: boolean
  note?: string | null
}

export type ReturnQtyMap = Record<number, string>

export type AmbiguityReason = 'multi_line' | 'non_base_unit' | 'gift'

export type MatchSource = 'barcode' | 'code' | 'both'

export type ScanCandidate = {
  line: ReturnDocLine
  max: string
  current: string
  remaining: string
  isBaseUnit: boolean
  isGift: boolean
  canStepOne: boolean
  matchedBy: MatchSource
}

export type AmbiguousScan = {
  kind: 'ambiguous'
  code: string
  reasons: AmbiguityReason[]
  candidates: ScanCandidate[]
}

export type ReturnScanResolution =
  | { kind: 'empty' }
  | { kind: 'not_found'; code: string }
  | { kind: 'exhausted'; code: string; lines: ReturnDocLine[] }
  | {
      kind: 'over_limit'
      code: string
      lines: ReturnDocLine[]
      line?: ReturnDocLine
      max?: string
      current?: string
      remaining?: string
    }
  | AmbiguousScan
  | {
      kind: 'increment'
      code: string
      line: ReturnDocLine
      prevQty: string
      nextQty: string
      max: string
      remainingAfter: string
      qtys: ReturnQtyMap
    }

export type CandidatePickResult =
  | {
      ok: true
      line: ReturnDocLine
      prevQty: string
      nextQty: string
      max: string
      remainingAfter: string
      qtys: ReturnQtyMap
    }
  | {
      ok: false
      reason: 'not_found' | 'exhausted' | 'non_base_unit' | 'over_limit'
      line?: ReturnDocLine
      max?: string
      current?: string
      remaining?: string
    }

export type ReturnFormState<TPreview = unknown> = {
  qtys: ReturnQtyMap
  preview: TPreview | null
  key: string
}

export type SelectedReturnLine = {
  line: ReturnDocLine
  qty: string
  max: Big
}

export type ReturnGuardInput = {
  loading: boolean
  hasError: boolean
  done: boolean
  canApproveReturn: boolean
  doc: {
    type?: string
    ticket_kind?: string
    status?: string
    closed?: boolean
    can?: { retail_return?: boolean }
    lines?: ReturnDocLine[]
  } | null | undefined
  previewing: boolean
  submitting: boolean
  selectedCount: number
}

export type ReturnGuardResult = {
  editable: boolean
  canScan: boolean
  canEditQty: boolean
  canPreview: boolean
  refundableCount: number
  reason: 'ok' | 'error' | 'loading' | 'done' | 'no_permission' | 'invalid_doc' | 'exhausted' | 'busy'
}

export type ShortcutKeyEvent = {
  key?: string
  code?: string
  ctrlKey?: boolean
  metaKey?: boolean
  altKey?: boolean
  shiftKey?: boolean
  repeat?: boolean
  isComposing?: boolean
  keyCode?: number
}

/** 仅去除首尾空白，完整保留前导零与原始字符。 */
export function normalizeScanCode(raw: string): string {
  return raw.trim()
}

/** 判断原单行是否为商品基本单位（倍数为 1 且单位名与基本单位一致）。 */
export function isBaseUnitLine(line: Pick<ReturnDocLine, 'unit' | 'base_unit' | 'factor'>): boolean {
  if (!big(line.factor).eq(1)) return false
  if (line.base_unit && line.unit !== line.base_unit) return false
  return true
}

function lineMatchSource(line: ReturnDocLine, token: string): MatchSource | null {
  const barcode = typeof line.barcode === 'string' ? line.barcode.trim() : ''
  const code = typeof line.code === 'string' ? line.code.trim() : ''
  const hitBarcode = barcode !== '' && barcode === token
  const hitCode = code !== '' && code === token
  if (hitBarcode && hitCode) return 'both'
  if (hitBarcode) return 'barcode'
  if (hitCode) return 'code'
  return null
}

function toCandidate(line: ReturnDocLine, qtys: ReturnQtyMap, matchedBy: MatchSource): ScanCandidate {
  const max = maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty)
  const curRaw = qtys[line.n] ?? ''
  const current = curRaw === '' ? big(0) : big(curRaw)
  const rem = max.minus(current)
  const remaining = rem.gt(0) ? rem : big(0)
  const isBaseUnit = isBaseUnitLine(line)
  const isGift = Boolean(line.gift)
  const canStepOne = isBaseUnit && current.plus(1).lte(max)
  return {
    line,
    max: plain(max.toString()),
    current: plain(current.toString()),
    remaining: plain(remaining.toString()),
    isBaseUnit,
    isGift,
    canStepOne,
    matchedBy,
  }
}

export function selectedReturnLines(lines: ReturnDocLine[], qtys: ReturnQtyMap): SelectedReturnLine[] {
  return lines
    .map((line) => ({ line, qty: qtys[line.n] ?? '', max: maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty) }))
    .filter((x) => x.qty !== '' && big(x.qty).gt(0))
}

/**
 * 仅在当前原单行可见的基本单位商品条码（barcode）或原商品编号（code）上精确匹配，保持前导零。
 * 遇到多行同码、非基本单位或含赠品时返回歧义列表由用户选择，绝不猜测换算或选错行。
 */
export function resolveReturnScan(lines: ReturnDocLine[], qtys: ReturnQtyMap, rawCode: string): ReturnScanResolution {
  const code = normalizeScanCode(rawCode)
  if (!code) return { kind: 'empty' }

  const matched: Array<{ line: ReturnDocLine; matchedBy: MatchSource; max: Big }> = []
  for (const line of lines) {
    const matchedBy = lineMatchSource(line, code)
    if (matchedBy) matched.push({ line, matchedBy, max: maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty) })
  }
  if (!matched.length) return { kind: 'not_found', code }

  const refundable = matched.filter((x) => x.max.gt(0))
  if (!refundable.length) {
    return { kind: 'exhausted', code, lines: matched.map((x) => x.line) }
  }

  const candidates = refundable.map((x) => toCandidate(x.line, qtys, x.matchedBy))
  if (candidates.every((c) => big(c.remaining).lte(0))) {
    const only = candidates.length === 1 ? candidates[0] : undefined
    return {
      kind: 'over_limit',
      code,
      lines: candidates.map((c) => c.line),
      ...(only ? { line: only.line, max: only.max, current: only.current, remaining: only.remaining } : {}),
    }
  }

  const reasons: AmbiguityReason[] = []
  if (candidates.length > 1) reasons.push('multi_line')
  if (candidates.some((c) => !c.isBaseUnit)) reasons.push('non_base_unit')
  if (candidates.some((c) => c.isGift)) reasons.push('gift')

  if (reasons.length > 0) {
    return { kind: 'ambiguous', code, reasons, candidates }
  }

  const target = candidates[0]
  const cur = big(target.current)
  const max = big(target.max)
  const next = cur.plus(1)
  if (next.gt(max)) {
    return {
      kind: 'over_limit',
      code,
      lines: [target.line],
      line: target.line,
      max: target.max,
      current: target.current,
      remaining: target.remaining,
    }
  }

  const nextQty = plain(next.toString())
  const remainingAfter = plain(max.minus(next).toString())
  return {
    kind: 'increment',
    code,
    line: target.line,
    prevQty: target.current,
    nextQty,
    max: target.max,
    remainingAfter,
    qtys: { ...qtys, [target.line.n]: nextQty },
  }
}

/** 用户在歧义列表中显式选择基本单位可退行后递增 1；非基本单位拒绝自动换算，由用户手动填写。 */
export function applyCandidateStep(lines: ReturnDocLine[], qtys: ReturnQtyMap, lineNo: number): CandidatePickResult {
  const line = lines.find((x) => x.n === lineNo)
  if (!line) return { ok: false, reason: 'not_found' }
  const max = maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty)
  if (max.lte(0)) return { ok: false, reason: 'exhausted', line }
  const cur = big(qtys[line.n] ?? '')
  const rem = max.minus(cur)
  const remaining = plain((rem.gt(0) ? rem : big(0)).toString())
  if (!isBaseUnitLine(line)) {
    return {
      ok: false,
      reason: 'non_base_unit',
      line,
      max: plain(max.toString()),
      current: plain(cur.toString()),
      remaining,
    }
  }
  const next = cur.plus(1)
  if (next.gt(max)) {
    return {
      ok: false,
      reason: 'over_limit',
      line,
      max: plain(max.toString()),
      current: plain(cur.toString()),
      remaining,
    }
  }
  const nextQty = plain(next.toString())
  return {
    ok: true,
    line,
    prevQty: plain(cur.toString()),
    nextQty,
    max: plain(max.toString()),
    remainingAfter: plain(max.minus(next).toString()),
    qtys: { ...qtys, [line.n]: nextQty },
  }
}

export function applyScanToReturnState<TPreview>(
  lines: ReturnDocLine[],
  state: ReturnFormState<TPreview>,
  rawCode: string,
  nextKey: () => string,
): { state: ReturnFormState<TPreview>; result: ReturnScanResolution; changed: boolean } {
  const result = resolveReturnScan(lines, state.qtys, rawCode)
  if (result.kind !== 'increment') return { state, result, changed: false }
  return {
    state: { qtys: result.qtys, preview: null, key: nextKey() },
    result,
    changed: true,
  }
}

export function applyCandidateToReturnState<TPreview>(
  lines: ReturnDocLine[],
  state: ReturnFormState<TPreview>,
  lineNo: number,
  nextKey: () => string,
): { state: ReturnFormState<TPreview>; result: CandidatePickResult; changed: boolean } {
  const result = applyCandidateStep(lines, state.qtys, lineNo)
  if (!result.ok) return { state, result, changed: false }
  return {
    state: { qtys: result.qtys, preview: null, key: nextKey() },
    result,
    changed: true,
  }
}

export function applyFillAllToReturnState<TPreview>(
  lines: ReturnDocLine[],
  _state: ReturnFormState<TPreview>,
  fillAll: boolean,
  nextKey: () => string,
): ReturnFormState<TPreview> {
  const qtys: ReturnQtyMap = {}
  for (const l of lines) {
    const m = maxReturnQty(l.base, l.done, l.factor, l.qtyDigits, l.qty)
    qtys[l.n] = fillAll && m.gt(0) ? plain(m.toString()) : ''
  }
  return { qtys, preview: null, key: nextKey() }
}

export function applyManualQtyToReturnState<TPreview>(
  lines: ReturnDocLine[],
  state: ReturnFormState<TPreview>,
  lineNo: number,
  rawValue: string,
  nextKey: () => string,
): ReturnFormState<TPreview> {
  const line = lines.find((l) => l.n === lineNo)
  if (!line) return state
  const m = maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty)
  const clamped = m.lte(0) ? '' : rawValue !== '' && big(rawValue).gt(m) ? plain(m.toString()) : rawValue
  return {
    qtys: { ...state.qtys, [lineNo]: clamped },
    preview: null,
    key: nextKey(),
  }
}

export function applyStepQtyToReturnState<TPreview>(
  lines: ReturnDocLine[],
  state: ReturnFormState<TPreview>,
  lineNo: number,
  delta: 1 | -1,
  nextKey: () => string,
): ReturnFormState<TPreview> {
  const line = lines.find((l) => l.n === lineNo)
  if (!line) return state
  const m = maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty)
  if (m.lte(0)) return state
  const cur = big(state.qtys[lineNo] ?? '')
  let nextVal: string
  if (delta < 0) {
    nextVal = cur.gt(1) ? plain(cur.minus(1).toString()) : ''
  } else {
    const n = cur.plus(1)
    nextVal = plain((n.gt(m) ? m : n).toString())
  }
  return {
    qtys: { ...state.qtys, [lineNo]: nextVal },
    preview: null,
    key: nextKey(),
  }
}

export function applyScanSequence<TPreview>(
  lines: ReturnDocLine[],
  initial: ReturnFormState<TPreview>,
  codes: string[],
  nextKey: () => string,
): { state: ReturnFormState<TPreview>; results: ReturnScanResolution[] } {
  let state = initial
  const results: ReturnScanResolution[] = []
  for (const code of codes) {
    const step = applyScanToReturnState(lines, state, code, nextKey)
    state = step.state
    results.push(step.result)
  }
  return { state, results }
}

/** 统一校验退货弹窗当前是否允许扫码、改量与核算。 */
export function getReturnGuard(input: ReturnGuardInput): ReturnGuardResult {
  const lines = input.doc?.lines ?? []
  const refundableCount = lines.filter((l) => maxReturnQty(l.base, l.done, l.factor, l.qtyDigits, l.qty).gt(0)).length

  if (input.hasError) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'error' }
  }
  if (input.loading || !input.doc) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'loading' }
  }
  if (input.done) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'done' }
  }
  if (!input.canApproveReturn) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'no_permission' }
  }
  if (
    (input.doc.type !== undefined && input.doc.type !== 'sale')
    || input.doc.ticket_kind !== 'sale'
    || input.doc.status !== 'done'
    || Boolean(input.doc.closed)
  ) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'invalid_doc' }
  }
  if (refundableCount <= 0) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount: 0, reason: 'exhausted' }
  }
  if (input.doc.can?.retail_return === false) {
    return { editable: false, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'invalid_doc' }
  }
  if (input.previewing || input.submitting) {
    return { editable: true, canScan: false, canEditQty: false, canPreview: false, refundableCount, reason: 'busy' }
  }
  return {
    editable: true,
    canScan: true,
    canEditQty: true,
    canPreview: input.selectedCount > 0,
    refundableCount,
    reason: 'ok',
  }
}

/** 仅匹配独立 Ctrl+Q（无按键重复、无输入法组合、无 Alt/Meta/Shift 组合）。 */
export function isReturnPreviewShortcut(e: ShortcutKeyEvent): boolean {
  if (!e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return false
  if (e.repeat) return false
  if (e.isComposing || e.key === 'Process' || e.keyCode === 229) return false
  const k = typeof e.key === 'string' ? e.key.toLowerCase() : ''
  return k === 'q' || ((k === '' || k === 'unidentified') && e.code === 'KeyQ')
}

export function shouldTriggerPreviewShortcut(e: ShortcutKeyEvent, canPreview: boolean): boolean {
  return canPreview && isReturnPreviewShortcut(e)
}

export function formatAmbiguityTitle(res: AmbiguousScan): string {
  const tags: string[] = []
  if (res.reasons.includes('multi_line')) tags.push('原单多行同码')
  if (res.reasons.includes('non_base_unit')) tags.push('含非基本单位')
  if (res.reasons.includes('gift')) tags.push('含赠品')
  return `条码/编号“${res.code}”存在歧义（${tags.join('、')}），请手动选择对应可退行`
}

export function formatScanMessage(res: ReturnScanResolution): string {
  switch (res.kind) {
    case 'empty':
      return ''
    case 'not_found':
      return `原单中未找到条码或编号“${res.code}”`
    case 'exhausted': {
      const names = [...new Set(res.lines.map((l) => l.name))].slice(0, 2).join('、')
      return `原单中“${names}”（${res.code}）已全部退完，没有剩余可退数量`
    }
    case 'over_limit': {
      if (res.line && res.remaining && big(res.remaining).gt(0)) {
        return `第 ${res.line.n} 行“${res.line.name}”剩余可退 ${qty(res.remaining)} ${res.line.unit}，不足 1 ${res.line.unit}，请手动调整数量`
      }
      if (res.line && res.max) {
        return `第 ${res.line.n} 行“${res.line.name}”已达原单可退上限 ${qty(res.max)} ${res.line.unit}`
      }
      return `条码/编号“${res.code}”对应的可退行均已达原单可退上限`
    }
    case 'ambiguous':
      return formatAmbiguityTitle(res)
    case 'increment':
      return `已录入第 ${res.line.n} 行“${res.line.name}” +1 ${res.line.unit}（当前 ${qty(res.nextQty)} / 可退 ${qty(res.max)} ${res.line.unit}）`
  }
}

export function formatCandidatePickMessage(res: CandidatePickResult): string {
  if (res.ok) {
    return `已选择第 ${res.line.n} 行“${res.line.name}” +1 ${res.line.unit}（当前 ${qty(res.nextQty)} / 可退 ${qty(res.max)} ${res.line.unit}）`
  }
  switch (res.reason) {
    case 'not_found':
      return '未找到对应原单行'
    case 'exhausted':
      return res.line ? `第 ${res.line.n} 行“${res.line.name}”已全部退完` : '该行已全部退完'
    case 'non_base_unit':
      return res.line
        ? `第 ${res.line.n} 行“${res.line.name}”按非基本单位（${res.line.unit}）售出，不自动换算，请手动填写数量`
        : '非基本单位行请手动填写数量'
    case 'over_limit':
      if (res.line && res.remaining && big(res.remaining).gt(0)) {
        return `第 ${res.line.n} 行“${res.line.name}”仅剩 ${qty(res.remaining)} ${res.line.unit}，不足 1 ${res.line.unit}，请手动填写数量`
      }
      return res.line && res.max
        ? `第 ${res.line.n} 行“${res.line.name}”已达原单可退上限 ${qty(res.max)} ${res.line.unit}`
        : '已达原单可退上限'
  }
}
