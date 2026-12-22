import Big from 'big.js'
import { amount, big, half } from '../../format.ts'

export type Numeric = string | number | null | undefined
export type RestockState = 'low' | 'minus'
export type RestockDocType = 'purchase_order' | 'purchase'
export type PriceSource = 'last' | 'catalog' | 'manual' | 'empty' | 'restricted'

export const MAX_DRAFT_LINES = 500
export const RESTOCK_STATES: readonly (readonly [RestockState, string])[] = [
  ['low', '不足'],
  ['minus', '负数'],
]

export type RestockAccess = {
  cost: boolean
  can: (perm: string) => boolean
  warehouses?: number[] | null
}

export type WarehouseRow = {
  id: number
  name: string
  is_default?: boolean
  active: boolean
}

export type StockRow = {
  id: number
  code?: string
  name: string
  spec?: string
  unit: string
  category: number | null
  qty: Numeric
  low_stock: Numeric
  units?: { name: string; factor: string }[] | null
}

export type ProductPriceRow = {
  id: number
  unit: string
  buy_price?: Numeric
  last_price?: Record<string, Numeric>
  active?: boolean
  stock?: Numeric
  low_stock?: Numeric
}

export type RestockCondition = {
  companyId: number
  warehouseId: number | null
  state: RestockState
  categoryId: number | null
}

export type RestockLine = {
  product: number
  code: string
  name: string
  spec: string
  unit: string
  category: number | null
  stock: string
  low_stock: string
  suggestedQty: string
  qty: string
  price: string
  priceSource: PriceSource
  priceTouched: boolean
  priceMasked: boolean
}

export type RestockSummary = {
  count: number
  validQtyCount: number
  invalidQtyCount: number
  unpricedCount: number
  restrictedCount: number
  totalQty: string
  totalAmount: string
}

export type RestockDraftLine = {
  product: number
  unit: string
  qty: string
  price: string
  rate: '100'
  gift: false
  note: ''
  src_line: null
  ago: 0
}

export type RestockDraftPayload = {
  key: string
  type: RestockDocType
  approve: false
  date: null
  party: number
  warehouse: number
  discount: '0'
  fee: '0'
  paid: '0'
  paid_fund: null
  note: string
  lines: RestockDraftLine[]
}

export type DraftDocResult = {
  id: number
  no: string
  status: string
  repeated?: boolean
}

export type BuildDraftInput = {
  access: RestockAccess
  permittedWarehouseIds: number[]
  type: string
  warehouseId: number | null
  partyId: number | null
  note: string
  key: string
  lines: RestockLine[]
}

export type SubmitDraftInput = Omit<BuildDraftInput, 'key'> & {
  companyId: number
}

export type SubmitOutcome =
  | { status: 'skipped' }
  | { status: 'ok'; doc: DraftDocResult; payload: RestockDraftPayload; repeatedMessage?: string }

function formatDecimal(value: Big, places: number): string {
  const fixed = half(value, places).toFixed(places)
  if (!fixed.includes('.')) return fixed
  const trimmed = fixed.replace(/0+$/, '').replace(/\.$/, '')
  return trimmed === '-0' || trimmed === '' ? '0' : trimmed
}

function parseNonNegative(value: Numeric): Big | null {
  if (value === null || value === undefined) return null
  const text = String(value).trim()
  if (!text) return null
  try {
    const parsed = new Big(text)
    return parsed.lt(0) ? null : parsed
  } catch {
    return null
  }
}

// ---------- 权限与仓库范围 ----------

/** 低库存补货入口资格：必须有成本权限、查看库存与开进货单权限，且未被限为空仓库列表。 */
export function canUseRestock(access: RestockAccess): boolean {
  if (!access.cost) return false
  if (!access.can('stock.view') || !access.can('buy.edit')) return false
  if (Array.isArray(access.warehouses) && access.warehouses.length === 0) return false
  return true
}

/** 补货单价手填与查看权限：与后端进货单口径一致，需成本权限、开进货单权限且服务端未屏蔽进价字段。 */
export function canEditRestockPrice(access: RestockAccess, productCostVisible = true): boolean {
  return Boolean(access.cost && access.can('buy.edit') && productCostVisible)
}

/** 供应商选择列表 /parties?kind=supplier 的查询资格。 */
export function canLoadSuppliers(access: RestockAccess): boolean {
  return access.can('buy.view') || access.can('supplier.edit') || access.can('cash.view')
}

export function getPermittedWarehouses(warehouses: WarehouseRow[], allowedIds: number[] | null): WarehouseRow[] {
  return warehouses.filter((w) => w.active && (allowedIds === null || allowedIds.includes(w.id)))
}

export function pickInitialWarehouse(
  warehouses: WarehouseRow[],
  allowedIds: number[] | null,
  initialWarehouse?: number,
): number | null {
  const permitted = getPermittedWarehouses(warehouses, allowedIds)
  if (!permitted.length) return null
  if (initialWarehouse && Number.isFinite(initialWarehouse) && permitted.some((w) => w.id === initialWarehouse)) {
    return initialWarehouse
  }
  return (permitted.find((w) => w.is_default) ?? permitted[0]).id
}

// ---------- 建议补货量与筛选口径 ----------

/**
 * 建议补足差量（按基本单位）：
 * - 已设库存下限（low_stock > 0）：目标补齐到 low_stock，差量 = low_stock - qty（含负库存缺口）
 * - 未设库存下限但为负库存（qty < 0）：至少补平到 0，差量 = -qty
 * - 无缺口返回 '0'
 */
export function calcSuggestedQty(row: { qty: Numeric; low_stock: Numeric }): string {
  const current = big(row.qty)
  const low = big(row.low_stock)
  const target = low.gt(0) ? low : big(0)
  const diff = target.minus(current)
  if (diff.lte(0)) return '0'
  return formatDecimal(diff, 6)
}

export function matchesStockState(row: { qty: Numeric; low_stock: Numeric }, state: RestockState): boolean {
  const current = big(row.qty)
  const low = big(row.low_stock)
  if (state === 'minus') return current.lt(0)
  return low.gt(0) && current.lt(low)
}

export function matchesCondition(
  row: { qty?: Numeric; stock?: Numeric; low_stock: Numeric; category: number | null },
  cond: { state: RestockState; categoryId: number | null },
): boolean {
  const qty = row.stock !== undefined ? row.stock : row.qty
  if (!matchesStockState({ qty, low_stock: row.low_stock }, cond.state)) return false
  if (cond.categoryId !== null && row.category !== cond.categoryId) return false
  return true
}

export function buildStockQueryParams(cond: {
  warehouseId: number
  state: RestockState
  categoryId: number | null
  q: string
  page: number
  size?: number
}) {
  return {
    warehouse: cond.warehouseId,
    state: cond.state,
    ...(cond.categoryId !== null ? { category: cond.categoryId } : {}),
    ...(cond.q.trim() ? { q: cond.q.trim() } : {}),
    page: cond.page,
    size: cond.size ?? 50,
  }
}

export function chunkIds(ids: number[], maxSize = MAX_DRAFT_LINES): number[][] {
  const unique = [...new Set(ids)].sort((a, b) => a - b)
  if (!unique.length) return []
  const size = Math.max(1, maxSize)
  const chunks: number[][] = []
  for (let i = 0; i < unique.length; i += size) {
    chunks.push(unique.slice(i, i + size))
  }
  return chunks
}

export function buildProductsPriceParams(cond: {
  ids: number[]
  warehouseId: number
  partyId: number | null
}) {
  const uniqueIds = [...new Set(cond.ids)].sort((a, b) => a - b)
  return {
    ids: uniqueIds.join(','),
    warehouse: cond.warehouseId,
    ...(cond.partyId !== null ? { party: cond.partyId } : {}),
    kind: 'purchase' as const,
    size: MAX_DRAFT_LINES,
  }
}

// ---------- 价格口径与汇总 ----------

/**
 * 复用 /products 采购价口径（按基本单位）：
 * 1. 需成本权限且接口明确返回 buy_price，否则视为受限屏蔽，绝不补零伪造；
 * 2. 优先上次对该供应商基本单位进价（last_price[unit] > 0）；
 * 3. 其次商品资料参考进价（buy_price > 0）；
 * 4. 否则为空（未填价，由有权限用户手填或带 0 进草稿待确认）。
 */
export function resolveRestockPrice(
  product: ProductPriceRow | undefined,
  canSeeCost: boolean,
): { price: string; source: PriceSource; masked: boolean } {
  if (!canSeeCost) return { price: '', source: 'restricted', masked: true }
  if (!product) return { price: '', source: 'empty', masked: false }
  if (!('buy_price' in product) || product.buy_price === undefined || product.buy_price === null) {
    return { price: '', source: 'restricted', masked: true }
  }
  const last = product.last_price?.[product.unit]
  if (last !== undefined && last !== null && String(last).trim() !== '' && big(last).gt(0)) {
    return { price: formatDecimal(big(last), 4), source: 'last', masked: false }
  }
  if (String(product.buy_price).trim() !== '' && big(product.buy_price).gt(0)) {
    return { price: formatDecimal(big(product.buy_price), 4), source: 'catalog', masked: false }
  }
  return { price: '', source: 'empty', masked: false }
}

export function calcLineAmount(qty: Numeric, unitPrice: Numeric): string {
  const q = parseNonNegative(qty)
  if (!q || q.lte(0)) return '0.00'
  const p = parseNonNegative(unitPrice) ?? big(0)
  return amount(q.toString(), p.toString(), '100').toFixed(2)
}

export function createRestockLine(
  row: StockRow,
  product?: ProductPriceRow,
  canSeeCost = true,
): RestockLine {
  const suggested = calcSuggestedQty(row)
  const priced = product ? resolveRestockPrice(product, canSeeCost) : canSeeCost
    ? { price: '', source: 'empty' as PriceSource, masked: false }
    : { price: '', source: 'restricted' as PriceSource, masked: true }
  return {
    product: row.id,
    code: row.code ?? '',
    name: row.name,
    spec: row.spec ?? '',
    unit: row.unit,
    category: row.category ?? null,
    stock: formatDecimal(big(row.qty), 6),
    low_stock: formatDecimal(big(row.low_stock), 6),
    suggestedQty: suggested,
    qty: suggested !== '0' ? suggested : '',
    price: priced.price,
    priceSource: priced.source,
    priceTouched: false,
    priceMasked: priced.masked,
  }
}

export function summarizeRestockLines(lines: RestockLine[]): RestockSummary {
  let validQtyCount = 0
  let invalidQtyCount = 0
  let unpricedCount = 0
  let restrictedCount = 0
  let totalQty = big(0)
  let totalAmount = big(0)

  for (const line of lines) {
    const q = parseNonNegative(line.qty)
    if (q && q.gt(0)) {
      validQtyCount++
      totalQty = totalQty.plus(q)
      const p = parseNonNegative(line.price)
      if (!line.priceMasked && p && p.gt(0)) {
        totalAmount = totalAmount.plus(amount(q.toString(), p.toString(), '100'))
      }
    } else {
      invalidQtyCount++
    }
    if (line.priceMasked || line.priceSource === 'restricted') {
      restrictedCount++
    } else {
      const p = parseNonNegative(line.price)
      if (!p || p.lte(0)) unpricedCount++
    }
  }

  return {
    count: lines.length,
    validQtyCount,
    invalidQtyCount,
    unpricedCount,
    restrictedCount,
    totalQty: formatDecimal(totalQty, 6),
    totalAmount: totalAmount.toFixed(2),
  }
}

// ---------- 条件切换清理与旧请求门控 ----------

export function reconcileSelectionOnConditionChange(
  selection: Record<number, RestockLine>,
  prev: RestockCondition,
  next: RestockCondition,
): { lines: Record<number, RestockLine>; removedCount: number; clearedAll: boolean } {
  const entries = Object.values(selection)
  if (!entries.length) return { lines: {}, removedCount: 0, clearedAll: false }

  if (prev.companyId !== next.companyId || prev.warehouseId !== next.warehouseId) {
    return { lines: {}, removedCount: entries.length, clearedAll: true }
  }

  if (prev.state === next.state && prev.categoryId === next.categoryId) {
    return { lines: selection, removedCount: 0, clearedAll: false }
  }

  const kept: Record<number, RestockLine> = {}
  let removedCount = 0
  for (const line of entries) {
    if (matchesCondition(line, { state: next.state, categoryId: next.categoryId })) {
      kept[line.product] = line
    } else {
      removedCount++
    }
  }
  return { lines: kept, removedCount, clearedAll: false }
}

export function reconcileSelectionWithProducts(
  selection: Record<number, RestockLine>,
  products: ProductPriceRow[],
  cond: RestockCondition,
  canSeeCost: boolean,
  opts: { requireAllPresent?: boolean } = {},
): { lines: Record<number, RestockLine>; droppedIds: number[]; priceUpdatedCount: number } {
  const byId = new Map<number, ProductPriceRow>(products.map((p) => [p.id, p]))
  const kept: Record<number, RestockLine> = {}
  const droppedIds: number[] = []
  let priceUpdatedCount = 0

  for (const line of Object.values(selection)) {
    const p = byId.get(line.product)
    if (!p) {
      if (opts.requireAllPresent) droppedIds.push(line.product)
      else kept[line.product] = line
      continue
    }
    if (p.active === false) {
      droppedIds.push(line.product)
      continue
    }
    const stock = p.stock !== undefined ? formatDecimal(big(p.stock), 6) : line.stock
    const lowStock = p.low_stock !== undefined ? formatDecimal(big(p.low_stock), 6) : line.low_stock
    if (!matchesStockState({ qty: stock, low_stock: lowStock }, cond.state)) {
      droppedIds.push(line.product)
      continue
    }
    const unit = p.unit || line.unit
    const suggestedQty = calcSuggestedQty({ qty: stock, low_stock: lowStock })
    const resolved = resolveRestockPrice(p, canSeeCost)

    let price = line.price
    let priceSource = line.priceSource
    let priceTouched = line.priceTouched
    let priceMasked = resolved.masked

    if (resolved.masked) {
      price = ''
      priceSource = 'restricted'
      priceTouched = false
      priceMasked = true
    } else if (line.priceTouched) {
      priceSource = line.price.trim() === '' ? 'empty' : 'manual'
      priceMasked = false
    } else {
      if (resolved.price !== line.price || resolved.source !== line.priceSource || line.priceMasked) {
        priceUpdatedCount++
      }
      price = resolved.price
      priceSource = resolved.source
      priceMasked = false
    }

    kept[line.product] = {
      ...line,
      unit,
      stock,
      low_stock: lowStock,
      suggestedQty,
      price,
      priceSource,
      priceTouched,
      priceMasked,
    }
  }

  return { lines: kept, droppedIds, priceUpdatedCount }
}

/** 切换供应商时立即清空未手改的“上次进价”，避免旧供应商成交价短暂残留在新供应商下。 */
export function resetUntouchedSupplierPrices(selection: Record<number, RestockLine>): Record<number, RestockLine> {
  let changed = false
  const next: Record<number, RestockLine> = {}
  for (const [id, line] of Object.entries(selection)) {
    if (!line.priceTouched && line.priceSource === 'last') {
      changed = true
      next[Number(id)] = { ...line, price: '', priceSource: 'empty' }
    } else {
      next[Number(id)] = line
    }
  }
  return changed ? next : selection
}

export function buildPricingScopeKey(
  companyId: number,
  warehouseId: number | null,
  partyId: number | null,
  ids: number[],
): string {
  const sorted = [...new Set(ids)].sort((a, b) => a - b).join(',')
  return `${companyId}:${warehouseId ?? 0}:${partyId ?? 0}:${sorted}`
}

export type RequestToken = {
  seq: number
  scopeKey: string
}

/** 轻量级请求代际门控：切换仓库/供应商/条件后，旧请求迟到响应一律判为过期丢弃。 */
export function createRequestGate() {
  let seq = 0
  let latestScope = ''
  return {
    next(scopeKey: string): RequestToken {
      seq++
      latestScope = scopeKey
      return { seq, scopeKey }
    },
    isCurrent(token: RequestToken): boolean {
      return token.seq === seq && token.scopeKey === latestScope
    },
    invalidate(): void {
      seq++
      latestScope = ''
    },
  }
}

// ---------- 草稿载荷、幂等提交与路由 ----------

export function buildRestockDraftPayload(input: BuildDraftInput): RestockDraftPayload {
  if (!canUseRestock(input.access)) {
    throw new Error('你没有低库存补货权限')
  }
  if (input.type !== 'purchase_order' && input.type !== 'purchase') {
    throw new Error('不支持的单据类型，只能生成进货预订单草稿或进货单草稿')
  }
  if (input.warehouseId === null || !input.permittedWarehouseIds.includes(input.warehouseId)) {
    throw new Error('请选择有权限的入库仓库')
  }
  if (input.partyId === null || !Number.isFinite(input.partyId) || input.partyId <= 0) {
    throw new Error('请选择供应商')
  }
  const key = input.key.trim()
  if (key.length < 8 || key.length > 64) {
    throw new Error('请求编号无效，请重试')
  }
  if (!input.lines.length) {
    throw new Error('请至少选择一个补货商品')
  }
  if (input.lines.length > MAX_DRAFT_LINES) {
    throw new Error(`单张草稿最多 ${MAX_DRAFT_LINES} 种商品，请分批补货`)
  }

  const seen = new Set<number>()
  const lines: RestockDraftLine[] = []
  for (const line of input.lines) {
    if (seen.has(line.product)) {
      throw new Error(`商品“${line.name}”重复选择`)
    }
    seen.add(line.product)
    if (line.priceMasked || line.priceSource === 'restricted') {
      throw new Error('缺少成本权限，不能提交进货价格信息')
    }
    const unit = line.unit.trim()
    if (!unit) {
      throw new Error(`“${line.name}”缺少基本单位`)
    }
    const q = parseNonNegative(line.qty)
    if (!q || q.lte(0)) {
      throw new Error(`“${line.name}”的补货数量必须大于 0`)
    }
    const trimmedPrice = line.price.trim()
    const p = trimmedPrice === '' ? big(0) : parseNonNegative(trimmedPrice)
    if (p === null) {
      throw new Error(`“${line.name}”的单价格式不对`)
    }
    lines.push({
      product: line.product,
      unit,
      qty: formatDecimal(q, 6),
      price: formatDecimal(p, 4),
      rate: '100',
      gift: false,
      note: '',
      src_line: null,
      ago: 0,
    })
  }

  return {
    key,
    type: input.type,
    approve: false,
    date: null,
    party: input.partyId,
    warehouse: input.warehouseId,
    discount: '0',
    fee: '0',
    paid: '0',
    paid_fund: null,
    note: input.note.trim().slice(0, 500),
    lines,
  }
}

export function draftRequestFingerprint(input: SubmitDraftInput): string {
  const normalizedLines = [...input.lines]
    .sort((a, b) => a.product - b.product)
    .map((l) => {
      const q = parseNonNegative(l.qty)
      const trimmedPrice = l.price.trim()
      const p = trimmedPrice === '' ? big(0) : parseNonNegative(trimmedPrice)
      return [
        l.product,
        l.unit.trim(),
        q ? formatDecimal(q, 6) : l.qty.trim(),
        p ? formatDecimal(p, 4) : trimmedPrice,
      ]
    })
  return JSON.stringify([
    input.companyId,
    input.type,
    input.warehouseId,
    input.partyId,
    input.note.trim().slice(0, 500),
    normalizedLines,
  ])
}

function asRepeatedConflict(err: unknown): { id: number; no: string; message: string } | null {
  if (!err || typeof err !== 'object') return null
  const e = err as { status?: number; message?: string; body?: { code?: string; id?: number; no?: string } }
  if (e.status === 409 && e.body?.code === 'repeated' && typeof e.body.id === 'number') {
    return { id: e.body.id, no: String(e.body.no ?? ''), message: e.message || '这张草稿刚才已经生成成功了' }
  }
  return null
}

/**
 * 幂等草稿提交器：
 * - 并发双击立即跳过，只发一次请求；
 * - 失败后相同内容重试复用同一 key（服务端按 company+key 幂等去重）；
 * - 任意条件或内容变更自动分配新 key；
 * - 409 repeated 视为上次已落库，直接带回原单 ID 跳转，绝不重复新建。
 */
export function createDraftSubmitter(makeKey: () => string) {
  let inFlight = false
  let completed = false
  let lastFingerprint: string | null = null
  let lastKey: string | null = null

  return {
    async submit(
      input: SubmitDraftInput,
      postDoc: (payload: RestockDraftPayload) => Promise<DraftDocResult>,
    ): Promise<SubmitOutcome> {
      if (inFlight || completed) return { status: 'skipped' }

      const fp = draftRequestFingerprint(input)
      const key = lastFingerprint === fp && lastKey ? lastKey : makeKey()
      const payload = buildRestockDraftPayload({ ...input, key })

      lastFingerprint = fp
      lastKey = key
      inFlight = true
      try {
        const doc = await postDoc(payload)
        completed = true
        return { status: 'ok', doc, payload }
      } catch (err) {
        const repeated = asRepeatedConflict(err)
        if (repeated) {
          completed = true
          return {
            status: 'ok',
            doc: { id: repeated.id, no: repeated.no, status: 'draft', repeated: true },
            payload,
            repeatedMessage: repeated.message,
          }
        }
        throw err
      } finally {
        inFlight = false
      }
    },
    reset() {
      inFlight = false
      completed = false
      lastFingerprint = null
      lastKey = null
    },
  }
}

export function getDraftTargetRoute(doc: { id: number; status?: string }): string {
  return doc.status && doc.status !== 'draft' ? `/doc/${doc.id}` : `/doc/${doc.id}/edit`
}
