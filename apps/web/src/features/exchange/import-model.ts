import type { Params } from '../../api'
import { big, half, plain } from '../../format.ts'
import { linePts, MAX_EXCHANGE_LINES, uid, type DraftLine } from './model.ts'

export const MAX_EXCHANGE_IMPORT_LINES = MAX_EXCHANGE_LINES
export const MAX_EXCHANGE_IMPORT_BYTES = 8 * 1024 * 1024

export type ExchangeImportContext = {
  partyId: number | null
  warehouseId: number
}

export type ExchangePreviewProduct = {
  id: number
  code: string
  barcode: string
  name: string
  spec: string
  unit: string
  /** 无权查这个仓的库存时不返回 */
  stock?: string | number
  active?: boolean
}

export type ExchangePreviewRow = {
  row: number
  product: ExchangePreviewProduct
  unit: string
  qty: string
  unit_points: string
  points: string
  note: string
}

export type ExchangePreviewError = {
  row: number
  field: string
  code: string
  message: string
}

export type ExchangePreviewResult = {
  ok: boolean
  party: number
  party_name: string
  warehouse: number
  warehouse_name: string
  available_points: string
  doc_points: string
  insufficient_points: boolean
  shortfall_points: string
  total: number
  valid_count: number
  error_count: number
  limit: number
  rows: ExchangePreviewRow[]
  errors: ExchangePreviewError[]
}

export type ExistingDuplicate = {
  row: number
  productId: number
  name: string
  code: string
}

export type PointsSummary = {
  existingDocPoints: string
  importedDocPoints: string
  projectedDocPoints: string
  availablePoints: string | null
  insufficientPoints: boolean
  shortfallPoints: string
  remainingPoints: string | null
}

export type ExchangeApplyBlockReason =
  | 'disabled'
  | 'busy'
  | 'missing_context'
  | 'empty'
  | 'stale'
  | 'error'
  | 'over_limit'
  | 'batch_invalid'
  | 'existing_duplicate'
  | 'manual_points_ack'
  | null

export function clampRemaining(remaining: number): number {
  if (!Number.isFinite(remaining)) return 0
  return Math.max(0, Math.min(MAX_EXCHANGE_IMPORT_LINES, Math.floor(remaining)))
}

export function hasValidContext(ctx: ExchangeImportContext): boolean {
  return ctx.partyId !== null && ctx.partyId > 0 && ctx.warehouseId > 0
}

export function sameImportContext(a: ExchangeImportContext | null, b: ExchangeImportContext): boolean {
  return !!a && a.partyId === b.partyId && a.warehouseId === b.warehouseId
}

export function buildExchangePreviewParams(ctx: ExchangeImportContext, remaining: number): Params {
  return {
    party: ctx.partyId,
    warehouse: ctx.warehouseId,
    remaining: clampRemaining(remaining),
  }
}

export function validateImportFile(file: { name?: string; size: number } | null | undefined): string | null {
  if (!file || file.size <= 0) return '所选文件是空的，请重新选择 .xlsx 文件'
  if (file.size > MAX_EXCHANGE_IMPORT_BYTES) return '文件太大（超过 8 MB），请分几次导入'
  const name = (file.name ?? '').trim().toLowerCase()
  if (name && !name.endsWith('.xlsx')) return '只支持 .xlsx 格式的 Excel 表格'
  return null
}

export function hasManualPointOverride(actualIn: string, paidIn: string): boolean {
  return actualIn.trim() !== '' || paidIn.trim() !== ''
}

export function findExistingDuplicates(
  previewRows: ExchangePreviewRow[],
  existingLines: Pick<DraftLine, 'product'>[],
): ExistingDuplicate[] {
  if (!previewRows.length || !existingLines.length) return []
  const existingIds = new Set(existingLines.map((l) => l.product))
  const out: ExistingDuplicate[] = []
  for (const r of previewRows) {
    if (existingIds.has(r.product.id)) {
      out.push({
        row: r.row,
        productId: r.product.id,
        name: r.product.name,
        code: r.product.code ?? '',
      })
    }
  }
  return out
}

/** 兜底校验导入批次内的基本单位、启用状态、正数与批次内去重。 */
export function findBatchIssues(previewRows: ExchangePreviewRow[]): string[] {
  const issues: string[] = []
  const seen = new Map<number, number>()
  for (const r of previewRows) {
    if (r.product.active === false) {
      issues.push(`第 ${r.row} 行 商品“${r.product.name}”已停用，不能导入`)
    }
    if (r.unit !== r.product.unit) {
      issues.push(`第 ${r.row} 行 商品“${r.product.name}”仅支持基本单位（${r.product.unit}）`)
    }
    const q = big(r.qty)
    const up = big(r.unit_points)
    const lp = half(q.times(up), 2)
    if (q.lte(0) || up.lte(0) || lp.lte(0)) {
      issues.push(`第 ${r.row} 行 数量、每件兑换积分及行积分须大于 0`)
    }
    const prev = seen.get(r.product.id)
    if (prev !== undefined) {
      issues.push(`第 ${r.row} 行 商品“${r.product.name}”与第 ${prev} 行重复`)
    } else {
      seen.set(r.product.id, r.row)
    }
  }
  return issues
}

export function computePointsSummary(
  existingLines: Pick<DraftLine, 'qty' | 'unit_points'>[],
  previewRows: ExchangePreviewRow[],
  availablePoints: string | number | null,
): PointsSummary {
  const existingDoc = existingLines.reduce((acc, l) => acc.plus(linePts(l)), big(0))
  const importedDoc = previewRows.reduce((acc, r) => acc.plus(half(big(r.qty).times(big(r.unit_points)), 2)), big(0))
  const projectedDoc = existingDoc.plus(importedDoc)
  const hasAvail = availablePoints !== null && availablePoints !== undefined && String(availablePoints).trim() !== ''
  const avail = hasAvail ? big(availablePoints) : null
  const insufficientPoints = avail !== null && projectedDoc.gt(avail)
  const shortfallPoints = insufficientPoints && avail !== null ? projectedDoc.minus(avail).toFixed(2) : '0.00'
  const remainingPoints = !insufficientPoints && avail !== null ? avail.minus(projectedDoc).toFixed(2) : null
  return {
    existingDocPoints: existingDoc.toFixed(2),
    importedDocPoints: importedDoc.toFixed(2),
    projectedDocPoints: projectedDoc.toFixed(2),
    availablePoints: avail !== null ? avail.toFixed(2) : null,
    insufficientPoints,
    shortfallPoints,
    remainingPoints,
  }
}

export function applyBlockReason(state: {
  disabled?: boolean
  busy: boolean
  ctx: ExchangeImportContext
  previewCtx: ExchangeImportContext | null
  preview: ExchangePreviewResult | null
  uploadError: string | null
  remaining: number
  existingLines: Pick<DraftLine, 'product'>[]
  hasManualPoints: boolean
  ackResetManualPoints: boolean
}): ExchangeApplyBlockReason {
  if (state.disabled) return 'disabled'
  if (state.busy) return 'busy'
  if (!hasValidContext(state.ctx)) return 'missing_context'
  if (state.uploadError) return 'error'
  if (!state.preview) return 'empty'
  if (
    !sameImportContext(state.previewCtx, state.ctx)
    || state.preview.party !== state.ctx.partyId
    || state.preview.warehouse !== state.ctx.warehouseId
  ) {
    return 'stale'
  }
  if (!state.preview.ok || state.preview.errors.length > 0) return 'error'
  if (state.preview.rows.length === 0) return 'empty'
  const cap = clampRemaining(state.remaining)
  if (cap <= 0 || state.preview.rows.length > cap || state.preview.rows.length > state.preview.limit) {
    return 'over_limit'
  }
  if (findBatchIssues(state.preview.rows).length > 0) return 'batch_invalid'
  if (findExistingDuplicates(state.preview.rows, state.existingLines).length > 0) return 'existing_duplicate'
  if (state.hasManualPoints && !state.ackResetManualPoints) return 'manual_points_ack'
  return null
}

/** 整批原子合并到新建兑换单明细：任一行不合规或与已有行重复则拒绝整批，绝不部分导入。 */
export function mergeImportedLines(
  currentLines: DraftLine[],
  previewRows: ExchangePreviewRow[],
  makeUid: () => string = uid,
): { ok: true; lines: DraftLine[]; addedCount: number; addedDocPoints: string } | { ok: false; error: string } {
  if (!previewRows.length) {
    return { ok: false, error: '没有可带入的商品行' }
  }
  if (currentLines.length + previewRows.length > MAX_EXCHANGE_IMPORT_LINES) {
    return { ok: false, error: `带入后将超过每张兑换单最多 ${MAX_EXCHANGE_IMPORT_LINES} 行的上限，本次未导入任何行` }
  }
  const issues = findBatchIssues(previewRows)
  if (issues.length > 0) {
    return { ok: false, error: `${issues[0]}，本次未导入任何行` }
  }
  const dups = findExistingDuplicates(previewRows, currentLines)
  if (dups.length > 0) {
    return {
      ok: false,
      error: `第 ${dups[0].row} 行“${dups[0].name}”已经在当前兑换单中，请先移除重复项或修改表格。本次未导入任何行。`,
    }
  }
  let addedPts = big(0)
  const additions: DraftLine[] = previewRows.map((r) => {
    const qtyStr = plain(r.qty)
    const upStr = plain(r.unit_points)
    addedPts = addedPts.plus(half(big(qtyStr).times(big(upStr)), 2))
    return {
      uid: makeUid(),
      product: r.product.id,
      name: r.product.name,
      spec: r.product.spec ?? '',
      unit: r.product.unit,
      stock: String(r.product.stock ?? '0'),
      qty: qtyStr,
      unit_points: upStr,
      note: r.note ?? '',
    }
  })
  return {
    ok: true,
    lines: [...currentLines, ...additions],
    addedCount: additions.length,
    addedDocPoints: addedPts.toFixed(2),
  }
}

/** 控制异步预览代际与单次确认防重，防止旧请求覆盖新上下文及双击重复带入。 */
export function createPreviewGuard() {
  let seq = 0
  let appliedSeq = -1
  return {
    begin(): number {
      seq += 1
      return seq
    },
    isCurrent(token: number): boolean {
      return token === seq
    },
    invalidate(): number {
      seq += 1
      return seq
    },
    tryApply(token: number): boolean {
      if (token <= 0 || token !== seq || appliedSeq === token) return false
      appliedSeq = token
      return true
    },
    rollbackApply(token: number) {
      if (appliedSeq === token) appliedSeq = -1
    },
    current(): number {
      return seq
    },
  }
}
