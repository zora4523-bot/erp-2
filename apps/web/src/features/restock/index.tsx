import { AlertTriangle, Minus, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { api, ApiError, newKey, post, query, refresh, useGet, type Row } from '../../api'
import { big, money, plain, price as showPrice, qty as showQty } from '../../format'
import { useMe } from '../../session'
import { ask, Badge, Combo, Empty, Field, Loading, Num, Pager, Pick, Search, Sheet, Text, toast, useNarrow } from '../../ui'
import {
  MAX_DRAFT_LINES,
  RESTOCK_STATES,
  buildPricingScopeKey,
  buildProductsPriceParams,
  buildStockQueryParams,
  calcLineAmount,
  calcSuggestedQty,
  canEditRestockPrice,
  canLoadSuppliers,
  canUseRestock,
  chunkIds,
  createDraftSubmitter,
  createRequestGate,
  createRestockLine,
  getDraftTargetRoute,
  getPermittedWarehouses,
  matchesCondition,
  pickInitialWarehouse,
  reconcileSelectionOnConditionChange,
  reconcileSelectionWithProducts,
  resetUntouchedSupplierPrices,
  resolveRestockPrice,
  summarizeRestockLines,
  type DraftDocResult,
  type PriceSource,
  type ProductPriceRow,
  type RestockCondition,
  type RestockDocType,
  type RestockLine,
  type RestockState,
  type StockRow,
  type WarehouseRow,
} from './model'
import './restock.css'

export type RestockProps = {
  initialWarehouse?: number
  initialQuery?: string
  initialCategory?: number
  onClose: () => void
}

type SupplierPick = { id: number; name: string }
type PricingStatus = { state: 'idle' | 'loading' | 'ready' | 'error'; scopeKey: string; message?: string }

const PAGE_SIZE = 50

const SOURCE_LABELS: Record<PriceSource, string> = {
  last: '上次进价',
  catalog: '参考进价',
  manual: '已手填',
  empty: '待填价',
  restricted: '无权限',
}

export { canUseRestock }

export default function Restock(props: RestockProps) {
  const me = useMe()
  const access = { cost: me.cost, can: me.can, warehouses: me.company.warehouses }
  if (!canUseRestock(access)) return null
  return <RestockSheet key={me.company.id} {...props} />
}

function RestockSheet({ initialWarehouse, initialQuery, initialCategory, onClose }: RestockProps) {
  const me = useMe()
  const small = useNarrow()
  const navigate = useNavigate()
  const access = useMemo(
    () => ({ cost: me.cost, can: me.can, warehouses: me.company.warehouses }),
    [me.cost, me.can, me.company.warehouses],
  )
  const supplierAllowed = canLoadSuppliers(access)

  const homesQ = useGet<{ rows: WarehouseRow[] }>('/warehouses', { purpose: 'stock' })
  const groupsQ = useGet<{ rows: Row[] }>('/categories')

  const permittedWarehouses = useMemo(
    () => getPermittedWarehouses(homesQ.data?.rows ?? [], me.company.warehouses),
    [homesQ.data, me.company.warehouses],
  )
  const permittedWarehouseIds = useMemo(() => permittedWarehouses.map((w) => w.id), [permittedWarehouses])

  const [warehouseId, setWarehouseId] = useState<number | null>(null)
  const [state, setState] = useState<RestockState>('low')
  const [categoryId, setCategoryId] = useState<number | null>(
    initialCategory && Number.isFinite(initialCategory) && initialCategory > 0 ? initialCategory : null,
  )
  const [q, setQ] = useState(initialQuery ?? '')
  const [page, setPage] = useState(1)
  const [tab, setTab] = useState<'list' | 'selected'>('list')
  const [supplier, setSupplier] = useState<SupplierPick | null>(null)
  const [note, setNote] = useState('')
  const [selection, setSelection] = useState<Record<number, RestockLine>>({})
  const [productsCache, setProductsCache] = useState<{
    scope: string
    rows: Record<number, ProductPriceRow>
    tried: Record<number, true>
  }>({
    scope: '',
    rows: {},
    tried: {},
  })
  const [pricingStatus, setPricingStatus] = useState<PricingStatus>({ state: 'idle', scopeKey: '' })
  const [pricingRetry, setPricingRetry] = useState(0)
  const [submittingType, setSubmittingType] = useState<RestockDocType | null>(null)

  const pricingGateRef = useRef(createRequestGate())
  const submitterRef = useRef(createDraftSubmitter(newKey))
  const prevCondRef = useRef<RestockCondition>({
    companyId: me.company.id,
    warehouseId: null,
    state: 'low',
    categoryId: initialCategory && Number.isFinite(initialCategory) && initialCategory > 0 ? initialCategory : null,
  })

  // 初始化并校验当前选定仓库必须是有权且在用仓库
  useEffect(() => {
    if (!homesQ.data) return
    setWarehouseId((current) => {
      if (current !== null && permittedWarehouseIds.includes(current)) return current
      return pickInitialWarehouse(homesQ.data.rows, me.company.warehouses, initialWarehouse)
    })
  }, [homesQ.data, permittedWarehouseIds, me.company.warehouses, initialWarehouse])

  const currentCond: RestockCondition = useMemo(
    () => ({ companyId: me.company.id, warehouseId, state, categoryId }),
    [me.company.id, warehouseId, state, categoryId],
  )

  // 关键条件切换：清理不再适用的已选商品、使旧请求与旧幂等键失效
  useEffect(() => {
    const prev = prevCondRef.current
    if (
      prev.companyId === currentCond.companyId &&
      prev.warehouseId === currentCond.warehouseId &&
      prev.state === currentCond.state &&
      prev.categoryId === currentCond.categoryId
    ) {
      return
    }
    prevCondRef.current = currentCond
    pricingGateRef.current.invalidate()
    submitterRef.current.reset()
    if (prev.companyId !== currentCond.companyId || prev.warehouseId !== currentCond.warehouseId) {
      setProductsCache({ scope: '', rows: {}, tried: {} })
    }
    setSelection((old) => {
      const reconciled = reconcileSelectionOnConditionChange(old, prev, currentCond)
      if (reconciled.clearedAll && reconciled.removedCount > 0) {
        toast('已切换仓库，之前的补货选择已清空')
      } else if (reconciled.removedCount > 0) {
        toast(`已移除 ${reconciled.removedCount} 种不再符合当前条件的商品`)
      }
      return reconciled.lines
    })
  }, [currentCond])

  const stockParams = useMemo(
    () => (warehouseId !== null ? buildStockQueryParams({ warehouseId, state, categoryId, q, page, size: PAGE_SIZE }) : undefined),
    [warehouseId, state, categoryId, q, page],
  )
  const stockQ = useGet<{ rows: StockRow[]; page: number; size: number; count: number; value?: string }>(
    warehouseId !== null ? '/stock' : null,
    stockParams,
    { keep: false },
  )

  const serverStockMasked = Boolean(stockQ.data && !('value' in stockQ.data))
  const pageRows: StockRow[] = stockQ.data?.rows ?? []
  const selectedIds = useMemo(() => Object.keys(selection).map(Number).sort((a, b) => a - b), [selection])
  const selectedList = useMemo(() => selectedIds.map((id) => selection[id]).filter(Boolean), [selectedIds, selection])
  const visibleIds = useMemo(() => pageRows.map((r) => r.id), [pageRows])

  const neededIds = useMemo(() => [...new Set([...selectedIds, ...visibleIds])].sort((a, b) => a - b), [selectedIds, visibleIds])
  const partyId = supplier?.id ?? null
  const supplierScope = `${me.company.id}:${warehouseId ?? 0}:${partyId ?? 0}`
  const freshProducts = productsCache.scope === supplierScope ? productsCache.rows : {}
  const triedProducts = productsCache.scope === supplierScope ? productsCache.tried : {}
  const missingIds = useMemo(
    () => neededIds.filter((id) => !triedProducts[id]),
    [neededIds, triedProducts],
  )
  const missingIdsKey = missingIds.join(',')
  const fetchScopeKey = useMemo(
    () => buildPricingScopeKey(me.company.id, warehouseId, partyId, missingIds),
    [me.company.id, warehouseId, partyId, missingIds],
  )

  // 拉取当前仓库与供应商的 /products 进价（按需增量 + 500 分片，切换供应商或仓库后自动全量刷新）
  useEffect(() => {
    const gate = pricingGateRef.current
    if (warehouseId === null || !missingIds.length) {
      gate.invalidate()
      setPricingStatus((old) => (old.state === 'loading' ? { state: 'ready', scopeKey: supplierScope } : old))
      return
    }
    const token = gate.next(fetchScopeKey)
    const condSnapshot: RestockCondition = { companyId: me.company.id, warehouseId, state, categoryId }
    setPricingStatus({ state: 'loading', scopeKey: supplierScope })

    let aborted = false
    const run = async () => {
      try {
        const chunks = chunkIds(missingIds, MAX_DRAFT_LINES)
        const allRows: ProductPriceRow[] = []
        for (const idsChunk of chunks) {
          const res = await api<{ rows: ProductPriceRow[] }>(
            'GET',
            '/products' + query(buildProductsPriceParams({ ids: idsChunk, warehouseId, partyId })),
          )
          if (aborted || !gate.isCurrent(token)) return
          allRows.push(...(res.rows ?? []))
        }
        if (aborted || !gate.isCurrent(token)) return

        const fetchedById: Record<number, ProductPriceRow> = {}
        for (const r of allRows) fetchedById[r.id] = r
        const triedNext: Record<number, true> = {}
        for (const id of missingIds) triedNext[id] = true

        setProductsCache((old) =>
          old.scope === supplierScope
            ? { scope: supplierScope, rows: { ...old.rows, ...fetchedById }, tried: { ...old.tried, ...triedNext } }
            : { scope: supplierScope, rows: fetchedById, tried: triedNext },
        )

        const requestedSet = new Set(missingIds)
        setSelection((old) => {
          const touchedSelection: Record<number, RestockLine> = {}
          const untouchedSelection: Record<number, RestockLine> = {}
          for (const [k, line] of Object.entries(old)) {
            if (requestedSet.has(line.product)) touchedSelection[Number(k)] = line
            else untouchedSelection[Number(k)] = line
          }
          if (!Object.keys(touchedSelection).length) return old
          const synced = reconcileSelectionWithProducts(touchedSelection, allRows, condSnapshot, me.cost, {
            requireAllPresent: true,
          })
          if (synced.droppedIds.length > 0) {
            toast(`有 ${synced.droppedIds.length} 种商品已停用或库存不再符合当前条件，已自动移出`, 'bad')
          }
          return { ...untouchedSelection, ...synced.lines }
        })
        setPricingStatus({ state: 'ready', scopeKey: supplierScope })
      } catch (err) {
        if (aborted || !gate.isCurrent(token)) return
        setPricingStatus({
          state: 'error',
          scopeKey: supplierScope,
          message: err instanceof Error ? err.message : '获取商品进价失败，请重试',
        })
      }
    }
    void run()

    return () => {
      aborted = true
      gate.invalidate()
    }
  }, [me.company.id, me.cost, warehouseId, partyId, state, categoryId, missingIdsKey, fetchScopeKey, supplierScope, pricingRetry]) // eslint-disable-line react-hooks/exhaustive-deps

  const summary = useMemo(() => summarizeRestockLines(selectedList), [selectedList])
  const serverMasked = serverStockMasked || summary.restrictedCount > 0
  const pricingBusy = pricingStatus.state === 'loading' && pricingStatus.scopeKey === supplierScope
  const pricingError = pricingStatus.state === 'error' && pricingStatus.scopeKey === supplierScope ? pricingStatus.message : null
  const allSelectedPriced =
    selectedList.length > 0 && selectedIds.every((id) => Boolean(freshProducts[id]))
  const pricingReady = allSelectedPriced && !pricingBusy && !pricingError && !stockQ.isFetching

  const canGenerate =
    !serverMasked &&
    warehouseId !== null &&
    permittedWarehouseIds.includes(warehouseId) &&
    supplier !== null &&
    summary.count > 0 &&
    summary.count <= MAX_DRAFT_LINES &&
    summary.invalidQtyCount === 0 &&
    pricingReady &&
    submittingType === null

  // ---------- 交互处理 ----------

  const handleWarehouseChange = (v: string) => {
    const id = Number(v)
    if (!Number.isFinite(id) || !permittedWarehouseIds.includes(id)) return
    setWarehouseId(id)
    setPage(1)
    setTab('list')
  }

  const handleStateChange = (next: RestockState) => {
    if (next === state) return
    setState(next)
    setPage(1)
  }

  const handleCategoryChange = (v: string) => {
    const id = v ? Number(v) : null
    setCategoryId(id && Number.isFinite(id) ? id : null)
    setPage(1)
  }

  const handleQueryChange = (next: string) => {
    setQ(next)
    setPage(1)
  }

  const handlePickSupplier = (r: Row | null) => {
    const next = r ? { id: Number(r.id), name: String(r.name) } : null
    if (next?.id === supplier?.id) return
    pricingGateRef.current.invalidate()
    setProductsCache({ scope: '', rows: {}, tried: {} })
    setSupplier(next)
    setSelection((old) => resetUntouchedSupplierPrices(old))
  }

  const toggleRow = (row: StockRow) => {
    if (selection[row.id]) {
      setSelection((old) => {
        const next = { ...old }
        delete next[row.id]
        return next
      })
      return
    }
    if (freshProducts[row.id]?.active === false) {
      toast('该商品已停用，无法补货', 'bad')
      return
    }
    if (!matchesCondition(row, { state, categoryId }) || calcSuggestedQty(row) === '0') {
      toast('该商品当前不需要补货', 'bad')
      return
    }
    if (selectedList.length >= MAX_DRAFT_LINES) {
      toast(`单张草稿最多选择 ${MAX_DRAFT_LINES} 种商品`, 'bad')
      return
    }
    const line = createRestockLine(row, freshProducts[row.id], me.cost)
    setSelection((old) => ({ ...old, [row.id]: line }))
  }

  const eligiblePageRows = useMemo(
    () => pageRows.filter((r) => matchesCondition(r, { state, categoryId }) && calcSuggestedQty(r) !== '0'),
    [pageRows, state, categoryId],
  )
  const allPageSelected = eligiblePageRows.length > 0 && eligiblePageRows.every((r) => Boolean(selection[r.id]))

  const togglePageAll = () => {
    if (stockQ.isFetching || !eligiblePageRows.length) return
    if (allPageSelected) {
      setSelection((old) => {
        const next = { ...old }
        for (const r of eligiblePageRows) delete next[r.id]
        return next
      })
      return
    }
    setSelection((old) => {
      const next = { ...old }
      let count = Object.keys(next).length
      let capped = false
      for (const r of eligiblePageRows) {
        if (next[r.id]) continue
        if (count >= MAX_DRAFT_LINES) {
          capped = true
          break
        }
        next[r.id] = createRestockLine(r, freshProducts[r.id], me.cost)
        count++
      }
      if (capped) toast(`单张草稿最多选择 ${MAX_DRAFT_LINES} 种商品，超出部分未勾选`, 'bad')
      return next
    })
  }

  const updateQty = (productId: number, qtyValue: string) => {
    setSelection((old) => {
      const line = old[productId]
      if (!line) return old
      return { ...old, [productId]: { ...line, qty: qtyValue } }
    })
  }

  const stepQty = (line: RestockLine, delta: number) => {
    const cur = big(line.qty || 0)
    const next = cur.plus(delta)
    updateQty(line.product, next.gt(0) ? plain(next.toString()) : cur.gt(0) ? plain(cur.toString()) : '1')
  }

  const updatePrice = (productId: number, priceValue: string) => {
    setSelection((old) => {
      const line = old[productId]
      if (!line || !canEditRestockPrice(access, !line.priceMasked)) return old
      return {
        ...old,
        [productId]: {
          ...line,
          price: priceValue,
          priceTouched: true,
          priceSource: priceValue.trim() === '' ? 'empty' : 'manual',
        },
      }
    })
  }

  const restoreSuggestedQtyAll = () => {
    setSelection((old) => {
      const next: Record<number, RestockLine> = {}
      for (const [k, line] of Object.entries(old)) {
        next[Number(k)] = { ...line, qty: line.suggestedQty !== '0' ? line.suggestedQty : line.qty }
      }
      return next
    })
  }

  const removeSelected = (productId: number) => {
    setSelection((old) => {
      const next = { ...old }
      delete next[productId]
      return next
    })
  }

  const handleLeave = async () => {
    if (submittingType !== null) return
    if (selectedList.length === 0) {
      onClose()
      return
    }
    const ok = await ask({
      title: '还没生成草稿，要关闭吗？',
      body: '刚才勾选的商品和修改的数量不会保存。',
      ok: '关闭',
      danger: true,
    })
    if (ok) onClose()
  }

  const handleGenerate = async (type: RestockDocType) => {
    if (submittingType !== null) return
    if (!pricingReady) {
      toast(pricingError ? '进价获取失败，请先重试获取进价' : '正在核对当前供应商进价，请稍候', 'bad')
      return
    }
    setSubmittingType(type)
    try {
      const outcome = await submitterRef.current.submit(
        {
          companyId: me.company.id,
          access,
          permittedWarehouseIds,
          type,
          warehouseId,
          partyId: supplier?.id ?? null,
          note,
          lines: selectedList,
        },
        (payload) => post<DraftDocResult>('/docs', payload),
      )
      if (outcome.status === 'skipped') return
      await refresh()
      const label = type === 'purchase_order' ? '进货预订单草稿' : '进货单草稿'
      toast(outcome.repeatedMessage ?? (outcome.doc.repeated ? '这张草稿刚才已经生成成功了' : `已生成${label} ${outcome.doc.no}`))
      onClose()
      navigate(getDraftTargetRoute(outcome.doc))
    } catch (err) {
      toast(err instanceof Error ? err.message : '生成草稿失败，请稍后再试', 'bad')
      if (err instanceof ApiError && err.status === 409) {
        void refresh()
        setProductsCache({ scope: '', rows: {}, tried: {} })
        setPricingRetry((n) => n + 1)
      }
    } finally {
      setSubmittingType(null)
    }
  }

  // ---------- 渲染辅助 ----------

  const pricePreview = (rowId: number) => resolveRestockPrice(freshProducts[rowId], me.cost)

  const renderDesktopRow = (row: StockRow | RestockLine, isSelectedView: boolean) => {
    const id = 'product' in row ? row.product : row.id
    const line = selection[id]
    const checked = Boolean(line)
    const rawStock = 'stock' in row ? row.stock : row.qty
    const stockVal = line ? line.stock : String(rawStock)
    const lowVal = line ? line.low_stock : String(row.low_stock)
    const suggested = line ? line.suggestedQty : calcSuggestedQty({ qty: rawStock, low_stock: row.low_stock })
    const unit = row.unit
    const preview = line ? { price: line.price, source: line.priceSource, masked: line.priceMasked } : pricePreview(id)
    const invalidQty = checked && (line.qty.trim() === '' || big(line.qty).lte(0))
    const canEditPrice = checked && canEditRestockPrice(access, !line.priceMasked)
    const lineAmt = checked ? calcLineAmount(line.qty, line.price) : ''

    return (
      <tr key={id} className={invalidQty ? 'invalid' : checked ? 'picked' : ''}>
        {!isSelectedView && (
          <td>
            <input
              type="checkbox"
              className="restock-check"
              aria-label={`选择 ${row.name}`}
              checked={checked}
              onChange={() => toggleRow(row as StockRow)}
            />
          </td>
        )}
        <td>
          <b>{row.name}</b>
          <span className="sub">{[row.spec, row.code, `基本单位 ${unit}`].filter(Boolean).join(' · ')}</span>
        </td>
        <td className="r">
          <span className="strong bad-text">
            {showQty(stockVal)} {unit}
          </span>
          <span className="sub">{big(lowVal).gt(0) ? `下限 ${showQty(lowVal)} ${unit}` : '负库存'}</span>
        </td>
        <td className="r">
          <span className="strong">
            {showQty(suggested)} {unit}
          </span>
        </td>
        <td className="r">
          {checked ? (
            <div className="restock-num-cell">
              <Num
                places={6}
                aria-label={`${row.name} 补货数量`}
                value={line.qty}
                placeholder={suggested}
                onChange={(v) => updateQty(id, v)}
              />
              <span className="soft">{unit}</span>
            </div>
          ) : (
            <span className="mute">—</span>
          )}
          {checked && line.qty !== suggested && suggested !== '0' && (
            <button type="button" className="restock-reset" onClick={() => updateQty(id, suggested)}>
              恢复建议 {showQty(suggested)}
            </button>
          )}
        </td>
        <td className="r">
          {checked ? (
            <div className="restock-price-cell">
              <Num
                places={4}
                aria-label={`${row.name} 进价`}
                value={line.price}
                placeholder={line.priceMasked ? '无权限' : '待填价'}
                disabled={!canEditPrice}
                onChange={(v) => updatePrice(id, v)}
              />
              <span className={`restock-source ${line.priceSource === 'empty' ? 'warn' : line.priceSource === 'restricted' ? 'bad' : ''}`}>
                {SOURCE_LABELS[line.priceSource]}
              </span>
            </div>
          ) : (
            <div className="restock-price-cell">
              <span className={preview.price ? 'soft' : 'mute'}>{preview.price ? showPrice(preview.price) : '待填价'}</span>
              <span className={`restock-source ${preview.source === 'empty' ? 'warn' : preview.source === 'restricted' ? 'bad' : ''}`}>
                {SOURCE_LABELS[preview.source]}
              </span>
            </div>
          )}
        </td>
        <td className="r">
          {checked ? (
            <span className={big(lineAmt).gt(0) ? 'strong' : 'mute'}>
              {line.price.trim() ? `¥${money(lineAmt)}` : '待确认'}
            </span>
          ) : (
            <span className="mute">—</span>
          )}
        </td>
        {isSelectedView && (
          <td className="r">
            <button type="button" className="icon-btn" aria-label={`移出 ${row.name}`} onClick={() => removeSelected(id)}>
              <Trash2 size={16} />
            </button>
          </td>
        )}
      </tr>
    )
  }

  const renderNarrowCard = (row: StockRow | RestockLine, isSelectedView: boolean) => {
    const id = 'product' in row ? row.product : row.id
    const line = selection[id]
    const checked = Boolean(line)
    const rawStock = 'stock' in row ? row.stock : row.qty
    const stockVal = line ? line.stock : String(rawStock)
    const lowVal = line ? line.low_stock : String(row.low_stock)
    const suggested = line ? line.suggestedQty : calcSuggestedQty({ qty: rawStock, low_stock: row.low_stock })
    const unit = row.unit
    const preview = line ? { price: line.price, source: line.priceSource, masked: line.priceMasked } : pricePreview(id)
    const invalidQty = checked && (line.qty.trim() === '' || big(line.qty).lte(0))
    const canEditPrice = checked && canEditRestockPrice(access, !line.priceMasked)
    const lineAmt = checked ? calcLineAmount(line.qty, line.price) : ''

    return (
      <div key={id} className={`restock-card ${invalidQty ? 'invalid' : checked ? 'picked' : ''}`}>
        <div className="restock-card-top">
          {!isSelectedView && (
            <input
              type="checkbox"
              className="restock-check"
              aria-label={`选择 ${row.name}`}
              checked={checked}
              onChange={() => toggleRow(row as StockRow)}
            />
          )}
          <div className="restock-card-main">
            <div className="line">
              <b className="ell">{row.name}</b>
              <span className="n strong bad-text">
                库存 {showQty(stockVal)} {unit}
              </span>
            </div>
            <div className="line soft">
              <small className="ell">
                {[row.spec, row.code, big(lowVal).gt(0) ? `下限 ${showQty(lowVal)}${unit}` : '负库存'].filter(Boolean).join(' · ')}
              </small>
              <small className="n">
                建议补 {showQty(suggested)} {unit}
              </small>
            </div>
            {checked ? (
              <div className="line" style={{ marginTop: 4 }}>
                <span className="row" style={{ gap: 6 }}>
                  {line.priceSource === 'empty' && <Badge tone="warn">待填价</Badge>}
                  {line.priceSource === 'last' && <Badge tone="main">上次进价</Badge>}
                  {line.priceSource === 'catalog' && <Badge>参考进价</Badge>}
                  {line.priceSource === 'manual' && <Badge tone="ok">已手填</Badge>}
                </span>
                <span className="amount">{line.price.trim() ? `¥${money(lineAmt)}` : '金额待确认'}</span>
              </div>
            ) : (
              <div className="line mute" style={{ marginTop: 2 }}>
                <small>基本单位 {unit}</small>
                <small>{preview.price ? `${SOURCE_LABELS[preview.source]} ${showPrice(preview.price)}` : '未填进价'}</small>
              </div>
            )}
          </div>
          {isSelectedView && (
            <button type="button" className="icon-btn" aria-label={`移出 ${row.name}`} onClick={() => removeSelected(id)}>
              <Trash2 size={17} />
            </button>
          )}
        </div>
        {checked && (
          <div className="restock-card-edit">
            <div className="restock-card-field">
              <span>
                <span>补货数量（{unit}）</span>
                {line.qty !== suggested && suggested !== '0' && (
                  <button type="button" className="restock-reset" onClick={() => updateQty(id, suggested)}>
                    恢复建议
                  </button>
                )}
              </span>
              <span className="stepper">
                <button type="button" aria-label="减少数量" onClick={() => stepQty(line, -1)}>
                  <Minus size={15} />
                </button>
                <Num
                  places={6}
                  aria-label={`${row.name} 补货数量`}
                  value={line.qty}
                  placeholder={suggested}
                  onChange={(v) => updateQty(id, v)}
                />
                <button type="button" aria-label="增加数量" onClick={() => stepQty(line, 1)}>
                  <Plus size={15} />
                </button>
              </span>
            </div>
            <div className="restock-card-field">
              <span>
                <span>单价（{SOURCE_LABELS[line.priceSource]}）</span>
              </span>
              <Num
                places={4}
                aria-label={`${row.name} 进价`}
                value={line.price}
                placeholder={line.priceMasked ? '无权限' : '待填价'}
                disabled={!canEditPrice}
                onChange={(v) => updatePrice(id, v)}
              />
            </div>
          </div>
        )}
      </div>
    )
  }

  const footerHint = () => {
    if (serverMasked) return <small className="bad-text">当前账号无成本权限，无法生成草稿</small>
    if (summary.count === 0) return <small className="soft">请先勾选需要补货的商品</small>
    if (summary.invalidQtyCount > 0) return <small className="bad-text">有 {summary.invalidQtyCount} 种商品数量未填或为 0</small>
    if (!supplier) return <small className="soft">请选择供应商后再生成草稿</small>
    if (pricingBusy) return <small className="soft">正在核对当前供应商进价…</small>
    if (pricingError) return <small className="bad-text">进价获取失败，请先重试</small>
    if (summary.unpricedCount > 0) return <small style={{ color: 'var(--warn)' }}>含 {summary.unpricedCount} 种未填价（可手填，也可在草稿中确认）</small>
    return <small className="soft">仅生成未审核草稿，完成后进入原草稿开单页</small>
  }

  const foot = (
    <div className="restock-foot">
      <div className="restock-foot-sum">
        <span>
          已选 <b>{summary.count}</b> 种 · 共 <b>{showQty(summary.totalQty)}</b> · 预估{' '}
          <b>¥{money(summary.totalAmount)}</b>
        </span>
        {footerHint()}
      </div>
      <div className="restock-foot-actions">
        <button type="button" className="btn restock-cancel" disabled={submittingType !== null} onClick={onClose}>
          取消
        </button>
        <button
          type="button"
          className="btn"
          disabled={!canGenerate}
          onClick={() => void handleGenerate('purchase_order')}
        >
          {submittingType === 'purchase_order' ? '生成中…' : '生成进货预订单草稿'}
        </button>
        <button
          type="button"
          className="btn main"
          disabled={!canGenerate}
          onClick={() => void handleGenerate('purchase')}
        >
          {submittingType === 'purchase' ? '生成中…' : '生成进货单草稿'}
        </button>
      </div>
    </div>
  )

  return (
    <Sheet title="低库存补货" wide tall onClose={onClose} onLeave={handleLeave} foot={foot}>
      {homesQ.error ? (
        <Empty text={homesQ.error.message}>
          <button type="button" className="btn" onClick={() => homesQ.refetch()}>
            重试
          </button>
        </Empty>
      ) : !homesQ.data ? (
        <Loading />
      ) : permittedWarehouses.length === 0 ? (
        <Empty text="还没有能用的仓库，请找管理员开通" />
      ) : (
        <div className="restock-body">
          <div className="restock-head">
            <Field label="入库仓库" must>
              <Pick
                aria-label="入库仓库"
                value={warehouseId ?? ''}
                disabled={submittingType !== null || permittedWarehouses.length <= 1}
                onChange={handleWarehouseChange}
                options={permittedWarehouses.map((w) => [w.id, w.name] as const)}
              />
            </Field>
            <Field label="供应商" must>
              {supplierAllowed ? (
                <Combo
                  text={supplier?.name ?? ''}
                  disabled={submittingType !== null}
                  title="选择供应商"
                  placeholder="选择供应商"
                  load={(term, more) => ['/parties', { kind: 'supplier', q: term, size: more.size, hot: true }]}
                  show={(r) => (
                    <span className="opt">
                      <span>
                        {r.name}
                        <small>{r.phone}</small>
                      </span>
                      {r.balance !== undefined && !big(r.balance).eq(0) && (
                        <span className="side-info">
                          {big(r.balance).gt(0)
                            ? `欠 ${money(r.balance)}`
                            : `预付 ${money(big(r.balance).abs().toString())}`}
                        </span>
                      )}
                    </span>
                  )}
                  onPick={(r) => handlePickSupplier(r)}
                  onClear={supplier ? () => handlePickSupplier(null) : undefined}
                />
              ) : (
                <span className="soft" style={{ fontSize: 13 }}>
                  缺少查看供应商权限，请联系管理员开通
                </span>
              )}
            </Field>
            <Field label="草稿备注">
              <Text
                value={note}
                maxLength={500}
                disabled={submittingType !== null}
                placeholder="可选，例如：低库存补货"
                onChange={setNote}
              />
            </Field>
          </div>

          <div className={`restock-notice ${serverMasked || pricingError ? 'bad' : ''}`}>
            {serverMasked ? (
              <>
                <AlertTriangle size={16} />
                <span>当前账号无成本权限，已禁止查看进价和生成补货草稿。</span>
              </>
            ) : pricingError ? (
              <>
                <AlertTriangle size={16} />
                <span>获取进价失败：{pricingError}</span>
                <button
                  type="button"
                  className="btn tiny"
                  onClick={() => {
                    setProductsCache({ scope: '', rows: {}, tried: {} })
                    setPricingRetry((n) => n + 1)
                  }}
                >
                  重试获取进价
                </button>
              </>
            ) : (
              <span>按基本单位生成未审核草稿，不会自动入账，也不覆盖已有草稿；量价可在草稿页继续确认。</span>
            )}
          </div>

          <div className="restock-tabs">
            <div className="restock-seg" role="tablist" aria-label="补货视图">
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'list'}
                className={tab === 'list' ? 'on' : ''}
                onClick={() => setTab('list')}
              >
                待补商品{stockQ.data ? ` (${stockQ.data.count})` : ''}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'selected'}
                className={tab === 'selected' ? 'on' : ''}
                onClick={() => setTab('selected')}
              >
                已选清单 ({summary.count})
              </button>
            </div>
            {pricingBusy && <span className="soft" style={{ fontSize: 12.5 }}>正在刷新进价…</span>}
          </div>

          <div className="restock-panel">
            {tab === 'list' ? (
              <>
                <div className="restock-filters">
                  <div className="chips">
                    {RESTOCK_STATES.map(([v, label]) => (
                      <button
                        type="button"
                        key={v}
                        className={`chip ${state === v ? 'on' : ''}`}
                        onClick={() => handleStateChange(v)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  {(groupsQ.data?.rows.length ?? 0) > 0 && (
                    <Pick
                      aria-label="分类"
                      value={categoryId ?? ''}
                      empty="全部分类"
                      onChange={handleCategoryChange}
                      options={(groupsQ.data?.rows ?? []).map((c: Row) => [c.id, c.name] as const)}
                    />
                  )}
                  <Search value={q} onChange={handleQueryChange} placeholder="搜名称、编号、条码、拼音首字母" />
                </div>

                <div className="restock-batch">
                  <button
                    type="button"
                    className="btn tiny"
                    disabled={stockQ.isFetching || !eligiblePageRows.length}
                    onClick={togglePageAll}
                  >
                    {allPageSelected ? '取消本页' : '全选本页'}
                  </button>
                  {summary.count > 0 && (
                    <button type="button" className="btn tiny" onClick={() => setSelection({})}>
                      清空已选
                    </button>
                  )}
                  <span className="push" />
                  <span className="soft">当前仓按基本单位计算缺口</span>
                </div>

                {stockQ.error ? (
                  <Empty text={stockQ.error.message}>
                    <button type="button" className="btn" onClick={() => stockQ.refetch()}>
                      重试
                    </button>
                  </Empty>
                ) : !stockQ.data ? (
                  <Loading />
                ) : !pageRows.length ? (
                  <Empty text={state === 'low' ? '当前仓库没有库存不足的商品' : '当前仓库没有负库存商品'} />
                ) : small ? (
                  <div className="cards">{pageRows.map((row) => renderNarrowCard(row, false))}</div>
                ) : (
                  <div className="table-box">
                    <table className="dense restock-table">
                      <thead>
                        <tr>
                          <th style={{ width: 38 }}>
                            <input
                              type="checkbox"
                              className="restock-check"
                              aria-label="全选本页"
                              disabled={stockQ.isFetching || !eligiblePageRows.length}
                              checked={allPageSelected}
                              onChange={togglePageAll}
                            />
                          </th>
                          <th>商品</th>
                          <th className="r">当前库存</th>
                          <th className="r">建议补足</th>
                          <th className="r">补货数量</th>
                          <th className="r">单价</th>
                          <th className="r">预估金额</th>
                        </tr>
                      </thead>
                      <tbody>{pageRows.map((row) => renderDesktopRow(row, false))}</tbody>
                    </table>
                  </div>
                )}

                {stockQ.data && (
                  <Pager page={stockQ.data.page} size={stockQ.data.size} count={stockQ.data.count} onPage={setPage} />
                )}
              </>
            ) : (
              <>
                <div className="restock-batch">
                  <button
                    type="button"
                    className="btn tiny"
                    disabled={summary.count === 0}
                    onClick={restoreSuggestedQtyAll}
                  >
                    <RotateCcw size={13} />
                    全部恢复建议量
                  </button>
                  <button type="button" className="btn tiny" disabled={summary.count === 0} onClick={() => setSelection({})}>
                    清空已选
                  </button>
                  <span className="push" />
                  <span className="soft">共 {summary.count} 种，单张草稿上限 {MAX_DRAFT_LINES} 种</span>
                </div>
                {!selectedList.length ? (
                  <Empty text="还没有勾选要补货的商品">
                    <button type="button" className="btn" onClick={() => setTab('list')}>
                      去挑选商品
                    </button>
                  </Empty>
                ) : small ? (
                  <div className="cards">{selectedList.map((line) => renderNarrowCard(line, true))}</div>
                ) : (
                  <div className="table-box">
                    <table className="dense restock-table">
                      <thead>
                        <tr>
                          <th>商品</th>
                          <th className="r">当前库存</th>
                          <th className="r">建议补足</th>
                          <th className="r">补货数量</th>
                          <th className="r">单价</th>
                          <th className="r">预估金额</th>
                          <th style={{ width: 44 }} />
                        </tr>
                      </thead>
                      <tbody>{selectedList.map((line) => renderDesktopRow(line, true))}</tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </Sheet>
  )
}
