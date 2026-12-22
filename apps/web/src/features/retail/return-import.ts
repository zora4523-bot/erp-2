import { big, half, plain } from '../../format.ts'
import { maxReturnQty } from './model.ts'
import type { ReturnDocLine, ReturnFormState, ReturnQtyMap } from './return-scan.ts'

export const MAX_RETURN_IMPORT_BYTES = 8 * 1024 * 1024

export type ReturnImportRow = {
  row: number
  src_line: number
  product: number
  code: string
  barcode: string
  name: string
  spec: string
  unit: string
  base_unit: string
  factor: string
  gift: boolean
  orig_qty: string
  max_qty: string
  qty: string
}

export type ReturnImportError = {
  row: number
  field: string
  code: string
  message: string
}

export type ReturnImportPreview = {
  ok: boolean
  src: number
  ticket_no: string
  doc_version: number
  warehouse: number
  warehouse_name: string
  party_name: string
  filled_count: number
  skipped_count: number
  valid_count: number
  error_count: number
  rows: ReturnImportRow[]
  errors: ReturnImportError[]
}

export type ReturnImportContext = {
  src: number
  ticketNo: string
  docSig: string
  docVersion?: number
}

export type ReturnImportBlockReason = 'disabled' | 'busy' | 'empty' | 'stale' | 'error' | null

export type ImportLineValidation =
  | { ok: true }
  | {
      ok: false
      reason: 'empty' | 'duplicate_line' | 'missing_line' | 'unit_mismatch' | 'product_mismatch' | 'invalid_qty' | 'over_limit'
      srcLine?: number
      message: string
    }

export type ApplyImportResult<TPreview = unknown> =
  | {
      ok: true
      state: ReturnFormState<TPreview>
      appliedCount: number
      replacedExisting: boolean
      existingCount: number
    }
  | {
      ok: false
      reason: 'empty' | 'duplicate_line' | 'missing_line' | 'unit_mismatch' | 'product_mismatch' | 'invalid_qty' | 'over_limit'
      srcLine?: number
      message: string
    }

const POSITIVE_DEC_RE = /^\d+(?:\.\d{1,8})?$/

export function returnDocSignature(
  doc: {
    id?: number
    version?: number
    status?: string
    closed?: boolean
    lines?: Array<Pick<ReturnDocLine, 'n' | 'base' | 'done'>>
  } | null | undefined,
): string {
  if (!doc || !doc.id) return ''
  const linesSig = (doc.lines ?? []).map((l) => `${l.n}:${l.base}:${l.done}`).join(',')
  return `${doc.id}:${doc.version ?? ''}:${doc.status ?? ''}:${doc.closed ? 1 : 0}:${linesSig}`
}

export function sameReturnImportContext(a: ReturnImportContext | null, b: ReturnImportContext): boolean {
  if (!a) return false
  if (a.src !== b.src || a.ticketNo !== b.ticketNo || a.docSig !== b.docSig) return false
  if (a.docVersion !== undefined && b.docVersion !== undefined && a.docVersion !== b.docVersion) return false
  return true
}

export function validateReturnImportFile(file: { name?: string; size: number }): string | null {
  if (!file || file.size <= 0) return '所选文件是空的，请重新选择 .xlsx 文件'
  if (file.size > MAX_RETURN_IMPORT_BYTES) return '文件太大（超过 8 MB），请分几次导入'
  const name = (file.name ?? '').trim().toLowerCase()
  if (name && !name.endsWith('.xlsx')) return '只支持 .xlsx 格式的 Excel 表格'
  return null
}

export function countExistingReturnInputs(lines: ReturnDocLine[], qtys: ReturnQtyMap): number {
  let count = 0
  for (const l of lines) {
    const raw = (qtys[l.n] ?? '').trim()
    if (!raw) continue
    if (big(raw).gt(0) || raw.endsWith('.')) count += 1
  }
  return count
}

export function needsReplaceConfirm(lines: ReturnDocLine[], qtys: ReturnQtyMap, hasPreview: boolean): boolean {
  return countExistingReturnInputs(lines, qtys) > 0 || hasPreview
}

export function buildReplaceConfirmBody(existingCount: number, importCount: number, hasPreview: boolean): string {
  const currentText = existingCount > 0
    ? `当前已填写 ${existingCount} 行退货数量${hasPreview ? '（含已核算的退款试算结果）' : ''}。`
    : '当前已有核算好的退款试算结果。'
  return `${currentText}\n确认后将按本次导入的 ${importCount} 行整体替换退货数量，未在导入表中的商品会被清空，旧的试算结果会作废，必须重新核算退款与扣分才能提交。`
}

export function validateImportRowsAgainstLines(lines: ReturnDocLine[], rows: ReturnImportRow[]): ImportLineValidation {
  if (!rows.length) {
    return { ok: false, reason: 'empty', message: '没有可带入的退货商品行' }
  }
  const byLine = new Map<number, ReturnDocLine>()
  for (const l of lines) byLine.set(l.n, l)

  const seen = new Set<number>()
  for (const r of rows) {
    if (seen.has(r.src_line)) {
      return { ok: false, reason: 'duplicate_line', srcLine: r.src_line, message: `原单第 ${r.src_line} 行重复，不能带入` }
    }
    seen.add(r.src_line)

    const line = byLine.get(r.src_line)
    if (!line) {
      return { ok: false, reason: 'missing_line', srcLine: r.src_line, message: `原单中找不到第 ${r.src_line} 行，请重新核对` }
    }
    if (line.product !== undefined && r.product !== line.product) {
      return { ok: false, reason: 'product_mismatch', srcLine: r.src_line, message: `原单第 ${r.src_line} 行商品与导入结果不一致，请重新核对` }
    }
    if (r.unit !== line.unit) {
      return { ok: false, reason: 'unit_mismatch', srcLine: r.src_line, message: `原单第 ${r.src_line} 行单位为“${line.unit}”，与导入结果不一致` }
    }

    const rawQty = String(r.qty ?? '').trim()
    if (!POSITIVE_DEC_RE.test(rawQty) || big(rawQty).lte(0)) {
      return { ok: false, reason: 'invalid_qty', srcLine: r.src_line, message: `原单第 ${r.src_line} 行退货数量无效` }
    }
    const qtyVal = big(rawQty)
    const max = maxReturnQty(line.base, line.done, line.factor, line.qtyDigits, line.qty)
    if (max.lte(0) || qtyVal.gt(max)) {
      return { ok: false, reason: 'over_limit', srcLine: r.src_line, message: `原单第 ${r.src_line} 行“${line.name}”剩余可退数量已变化，请重新核对` }
    }
    const rawBase = qtyVal.times(line.factor)
    const full = qtyVal.eq(big(line.qty)) || rawBase.eq(big(line.base).minus(line.done))
    if (!full && (!qtyVal.eq(half(qtyVal, line.qtyDigits ?? 6)) || half(rawBase, Math.max(6, line.qtyDigits ?? 6)).lte(0))) {
      return { ok: false, reason: 'invalid_qty', srcLine: r.src_line, message: `原单第 ${r.src_line} 行退货数量过小` }
    }
  }
  return { ok: true }
}

export function getReturnImportApplyBlock(state: {
  disabled?: boolean
  busy: boolean
  ctx: ReturnImportContext
  previewCtx: ReturnImportContext | null
  preview: ReturnImportPreview | null
  uploadError: string | null
  lines: ReturnDocLine[]
}): ReturnImportBlockReason {
  if (state.disabled) return 'disabled'
  if (state.busy) return 'busy'
  if (state.uploadError) return 'error'
  if (!state.preview) return 'empty'
  if (!sameReturnImportContext(state.previewCtx, state.ctx)) return 'stale'
  if (state.preview.src !== state.ctx.src || state.preview.ticket_no !== state.ctx.ticketNo) return 'stale'
  if (state.ctx.docVersion !== undefined && state.preview.doc_version !== state.ctx.docVersion) return 'stale'
  if (!state.preview.ok || state.preview.errors.length > 0) return 'error'
  if (state.preview.rows.length === 0) return 'empty'
  const checked = validateImportRowsAgainstLines(state.lines, state.preview.rows)
  if (!checked.ok) return 'stale'
  return null
}

/** 整体替换当前退货数量，作废旧试算结果并重置幂等键，绝不直接触发核算或提交退款。 */
export function applyImportToReturnState<TPreview>(
  lines: ReturnDocLine[],
  state: ReturnFormState<TPreview>,
  rows: ReturnImportRow[],
  nextKey: () => string,
): ApplyImportResult<TPreview> {
  const checked = validateImportRowsAgainstLines(lines, rows)
  if (!checked.ok) return checked

  const existingCount = countExistingReturnInputs(lines, state.qtys)
  const qtys: ReturnQtyMap = {}
  for (const r of rows) {
    qtys[r.src_line] = plain(r.qty)
  }
  return {
    ok: true,
    state: {
      qtys,
      preview: null,
      key: nextKey(),
    },
    appliedCount: rows.length,
    replacedExisting: existingCount > 0,
    existingCount,
  }
}
