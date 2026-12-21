import type { Params, Row } from '../../api'

export const MAX_IMPORT_LINES = 500
export const MAX_IMPORT_BYTES = 8 * 1024 * 1024

export type ImportRow = {
  product: Row
  unit: string
  qty: string
  price?: string
  note: string
}

export type ImportContext = {
  type: string
  warehouse: number
  party: number | null
}

export type PreviewRow = {
  row: number
  product: Row
  unit: string
  qty: string
  price?: string | null
  note: string
}

export type PreviewError = {
  row: number
  field: string
  code: string
  message: string
}

export type PreviewResult = {
  ok: boolean
  type: string
  warehouse: number
  party: number | null
  priced: boolean
  can_price: boolean
  total: number
  valid_count: number
  error_count: number
  limit: number
  rows: PreviewRow[]
  errors: PreviewError[]
}

export type ApplyBlockReason = 'disabled' | 'busy' | 'empty' | 'stale' | 'error' | 'over_limit' | null

export function clampRemaining(remaining: number): number {
  if (!Number.isFinite(remaining)) return 0
  return Math.max(0, Math.min(MAX_IMPORT_LINES, Math.floor(remaining)))
}

export function sameContext(a: ImportContext | null, b: ImportContext): boolean {
  return !!a && a.type === b.type && a.warehouse === b.warehouse && a.party === b.party
}

export function buildPreviewParams(ctx: ImportContext, remaining: number): Params {
  return {
    type: ctx.type,
    warehouse: ctx.warehouse,
    party: ctx.party,
    remaining: clampRemaining(remaining),
  }
}

export function validateFile(file: { name?: string; size: number }): string | null {
  if (!file || file.size <= 0) return '所选文件是空的，请重新选择 .xlsx 文件'
  if (file.size > MAX_IMPORT_BYTES) return '文件太大（超过 8 MB），请分几次导入'
  const name = (file.name ?? '').trim().toLowerCase()
  if (name && !name.endsWith('.xlsx')) return '只支持 .xlsx 格式的 Excel 表格'
  return null
}

export function applyBlockReason(state: {
  disabled?: boolean
  busy: boolean
  ctx: ImportContext
  previewCtx: ImportContext | null
  preview: PreviewResult | null
  uploadError: string | null
  remaining: number
}): ApplyBlockReason {
  if (state.disabled) return 'disabled'
  if (state.busy) return 'busy'
  if (state.uploadError) return 'error'
  if (!state.preview) return 'empty'
  if (!sameContext(state.previewCtx, state.ctx)) return 'stale'
  if (!state.preview.ok || state.preview.errors.length > 0) return 'error'
  if (state.preview.rows.length === 0) return 'empty'
  const cap = clampRemaining(state.remaining)
  if (cap <= 0 || state.preview.rows.length > cap || state.preview.rows.length > state.preview.limit) return 'over_limit'
  return null
}

/** 仅转换核对通过的合格行；输入留空的价格保持 undefined，绝不用 '0' 冒充。 */
export function toImportRows(rows: PreviewRow[]): ImportRow[] {
  return rows.map((r) => {
    const out: ImportRow = {
      product: r.product,
      unit: r.unit,
      qty: r.qty,
      note: r.note ?? '',
    }
    if (r.price !== undefined && r.price !== null && r.price !== '') {
      out.price = r.price
    }
    return out
  })
}

export function previewHint(type: string, canPriceEdit: boolean, seeCost: boolean): string {
  if (type === 'count') return '盘点单数量可填 0，同一商品只能出现一行，无需填写单价。'
  if (type === 'transfer' || type === 'stock_out') return '此类单据无需填写单价，按商品编号或条码精确匹配后导入。'
  if (type === 'purchase' || type === 'purchase_order' || type === 'purchase_return' || type === 'stock_in') {
    return seeCost
      ? '单价留空时由开单页按进价或上次进货价自动带出；编号和条码前导零请设为文本格式。'
      : '当前账号无成本权限，请将单价留空，由系统按现有开单口径处理。'
  }
  return canPriceEdit
    ? '单价留空时由开单页按客户等级价、上次成交价或默认价自动带出；前导零请设为文本格式。'
    : '当前账号无改价权限，建议将单价留空，由开单页按现有价格规则自动带出。'
}
