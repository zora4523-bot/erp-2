import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FolderInput,
  Lock,
  Percent,
  Power,
  PowerOff,
  RefreshCw,
  X,
} from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { ApiError, newKey, post, refresh, useGet, type Row } from '../../api'
import { big, price as fmtPrice, qty as fmtQty } from '../../format'
import { useMe } from '../../session'
import { ask, Badge, Empty, Field, Loading, Num, Pager, Pick, Search, Sheet, toast, useNarrow, useSubmit } from '../../ui'
import './product-batch.css'

export type ProductBatchProps = { onClose: () => void }

type BatchAction = 'category' | 'enable' | 'disable' | 'price'
type PriceField = 'trade_price' | 'retail_price'
type PriceMode = 'fixed' | 'percent'
type PriceScale = 2 | 4
type Step = 'select' | 'preview' | 'done'

type NonZeroWarehouse = { warehouse: number; name: string; qty: string }
type KitRef = { id: number; code: string; name: string }
type OpenDocRef = { id: number; type: string; type_name: string; no: string; status: string; label: string }

type BatchListItem = {
  id: number
  code: string
  name: string
  spec: string
  category: number | null
  category_name: string | null
  brand: string
  unit: string
  barcode: string
  trade_price: string
  retail_price: string
  min_price: string
  low_stock: string
  active: boolean
  version: number
  stock?: string
  nonzero_warehouses: NonZeroWarehouse[]
  all_warehouses_zero?: boolean
  active_kits: KitRef[]
  open_docs: OpenDocRef[]
  open_doc_count: number
  can_disable: boolean
  disable_reasons: string[]
}

type BatchListResponse = {
  rows: BatchListItem[]
  page: number
  size: number
  count: number
  can_price: boolean
  max_batch: number
}

type PreviewItem = {
  id: number
  code: string
  name: string
  spec: string
  unit: string
  active: boolean | null
  version: number | null
  requested_version: number
  status: 'ready' | 'unchanged' | 'blocked'
  changed: boolean
  old_value: unknown
  new_value: unknown
  old_label: string
  new_label: string
  min_price?: string
  stock?: string
  nonzero_warehouses?: NonZeroWarehouse[]
  active_kits?: KitRef[]
  open_docs?: OpenDocRef[]
  open_doc_count?: number
  reasons: string[]
  codes: string[]
}

type PreviewResponse = {
  action: BatchAction
  action_label: string
  can_apply: boolean
  summary: { total: number; ready: number; unchanged: number; blocked: number }
  target: {
    category: { id: number; name: string } | null
    price_field: PriceField | null
    price_mode: PriceMode | null
    price_value: string | null
    price_scale: PriceScale | null
  }
  items: PreviewItem[]
}

type ApplyResponse = {
  ok: boolean
  repeated: boolean
  action: BatchAction
  action_label: string
  updated: number
  skipped: number
  count: number
  items: { id: number; code: string; name: string; changed?: boolean; version: number; old_label?: string; new_label: string }[]
}

type SelectedSnap = { id: number; code: string; name: string; spec: string; unit: string; version: number }

const MAX_BATCH_FALLBACK = 200
const PERCENT_PRESETS = ['90', '95', '105', '110']

function stockHint(r: BatchListItem): { text: string; tone: string } {
  if (r.stock == null) return { text: '库存未授权', tone: '' }
  if (r.all_warehouses_zero) return { text: '逐仓为 0', tone: 'ok' }
  const parts = r.nonzero_warehouses.slice(0, 3).map((w) => `${w.name} ${fmtQty(w.qty)}`)
  if (r.nonzero_warehouses.length > 3) parts.push(`等 ${r.nonzero_warehouses.length} 仓`)
  if (big(r.stock).eq(0) && r.nonzero_warehouses.length > 0) {
    return { text: `合计 0，但各仓非零：${parts.join('、')}`, tone: 'bad' }
  }
  return { text: `合计 ${fmtQty(r.stock)}${parts.length ? `（${parts.join('、')}）` : ''}`, tone: big(r.stock).lt(0) ? 'bad' : '' }
}

export function ProductBatch({ onClose }: ProductBatchProps) {
  const { can, whole } = useMe()
  const small = useNarrow()
  const canManage = can('product.edit') && whole
  const canPrice = canManage && can('price.edit'), canStock = can('stock.view')

  // 独立筛选条件（不修改商品管理主页 URL）
  const [q, setQ] = useState('')
  const [catFilter, setCatFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState<'' | 'active' | 'inactive'>('')
  const [stockFilter, setStockFilter] = useState<'' | 'eligible' | 'zero' | 'nonzero' | 'minus'>('')
  const [page, setPage] = useState(1)
  const [showSelected, setShowSelected] = useState(false)

  // 独立多选容器（跨页、跨筛选持久保留）
  const [selected, setSelected] = useState<Map<number, SelectedSnap>>(() => new Map())

  // 批量动作配置
  const [action, setAction] = useState<BatchAction>('category')
  const [targetCategory, setTargetCategory] = useState('')
  const [priceField, setPriceField] = useState<PriceField>('trade_price')
  const [priceMode, setPriceMode] = useState<PriceMode>('fixed')
  const [priceValue, setPriceValue] = useState('')
  const [priceScale, setPriceScale] = useState<PriceScale>(2)

  // 步骤与预览/确认/结果状态
  const [step, setStep] = useState<Step>('select')
  const [preview, setPreview] = useState<PreviewResponse | null>(null)
  const [confirmed, setConfirmed] = useState<Set<number>>(() => new Set())
  const [applyError, setApplyError] = useState<string>('')
  const [result, setResult] = useState<ApplyResponse | null>(null)

  // 同一确认集合与参数复用同一个幂等 key，防止断网重试或重复点击重复调价
  const idemRef = useRef<{ sig: string; key: string } | null>(null)

  const catsQ = useGet(canManage ? '/categories' : null)
  const cats: Row[] = catsQ.data?.rows ?? []

  const listParams = useMemo(
    () => ({
      q: q || undefined,
      category: catFilter && catFilter !== 'none' ? catFilter : undefined,
      uncategorized: catFilter === 'none' ? 'true' : undefined,
      status: statusFilter || undefined,
      stock: stockFilter && stockFilter !== 'eligible' ? stockFilter : undefined,
      eligible_disable: stockFilter === 'eligible' ? 'true' : undefined,
      page,
      size: 20,
    }),
    [q, catFilter, statusFilter, stockFilter, page],
  )
  const listQ = useGet<BatchListResponse>(canManage && step === 'select' ? '/products/batch/items' : null, listParams, { fresh: true })
  const rows = listQ.data?.rows ?? []
  const maxBatch = listQ.data?.max_batch ?? MAX_BATCH_FALLBACK
  const serverCanPrice = listQ.data ? listQ.data.can_price : canPrice

  const resetFilter = (fn: () => void) => {
    fn()
    setPage(1)
  }

  const toggleOne = (r: BatchListItem) => {
    setSelected((prev) => {
      const next = new Map(prev)
      if (next.has(r.id)) {
        next.delete(r.id)
      } else {
        if (next.size >= maxBatch) {
          toast(`单次批量操作最多选择 ${maxBatch} 个商品`, 'bad')
          return prev
        }
        next.set(r.id, { id: r.id, code: r.code, name: r.name, spec: r.spec, unit: r.unit, version: r.version })
      }
      return next
    })
  }

  const allPageSelected = rows.length > 0 && rows.every((r) => selected.has(r.id))

  const togglePage = () => {
    setSelected((prev) => {
      const next = new Map(prev)
      if (allPageSelected) {
        for (const r of rows) next.delete(r.id)
      } else {
        let clipped = false
        for (const r of rows) {
          if (next.has(r.id)) {
            next.set(r.id, { id: r.id, code: r.code, name: r.name, spec: r.spec, unit: r.unit, version: r.version })
            continue
          }
          if (next.size >= maxBatch) {
            clipped = true
            break
          }
          next.set(r.id, { id: r.id, code: r.code, name: r.name, spec: r.spec, unit: r.unit, version: r.version })
        }
        if (clipped) toast(`已达到单次最多 ${maxBatch} 个商品上限`, 'bad')
      }
      return next
    })
  }

  const removeSelected = (id: number) => {
    setSelected((prev) => {
      const next = new Map(prev)
      next.delete(id)
      return next
    })
  }

  const buildPayload = (items: { id: number; version: number }[]) => {
    if (action === 'category') {
      return { action, category: targetCategory ? Number(targetCategory) : null, items }
    }
    if (action === 'price') {
      return {
        action,
        price_field: priceField,
        price_mode: priceMode,
        price_value: priceValue.trim(),
        price_scale: priceScale,
        items,
      }
    }
    return { action, items }
  }

  const validateBeforePreview = () => {
    if (selected.size === 0) throw new Error('请先选择至少一个商品')
    if (action === 'price') {
      if (!serverCanPrice) throw new Error('你没有改价权限，不能批量调整价格')
      const v = priceValue.trim()
      if (!v || big(v).lte(0)) throw new Error(priceMode === 'fixed' ? '请填写大于 0 的目标单价' : '请填写大于 0 的调价比例（%）')
      if (priceMode === 'percent' && big(v).gt(1000)) throw new Error('调价比例须在 0 到 1000% 之间')
    }
  }

  const [runPreview, previewing] = useSubmit(async (overrideItems?: { id: number; version: number }[]) => {
    if (!overrideItems) validateBeforePreview()
    const items = overrideItems ?? Array.from(selected.values()).map((x) => ({ id: x.id, version: x.version }))
    if (items.length === 0) throw new Error('请先选择至少一个商品')
    const data = await post<PreviewResponse>('/products/batch/preview', buildPayload(items))
    setPreview(data)
    setConfirmed(new Set())
    setApplyError('')
    idemRef.current = null
    setStep('preview')
  })

  const previewItems = preview?.items ?? []
  const readyItems = useMemo(() => previewItems.filter((x) => x.status === 'ready'), [previewItems])
  const blockedItems = useMemo(() => previewItems.filter((x) => x.status === 'blocked'), [previewItems])
  const hasStaleVersion = useMemo(() => blockedItems.some((x) => x.codes.includes('changed') && x.version !== null), [blockedItems])
  const confirmedItems = useMemo(() => readyItems.filter((x) => confirmed.has(x.id)), [readyItems, confirmed])
  const allReadyConfirmed = readyItems.length > 0 && confirmedItems.length === readyItems.length

  const toggleConfirm = (id: number) => {
    setConfirmed((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAllReady = () => {
    if (allReadyConfirmed) setConfirmed(new Set())
    else setConfirmed(new Set(readyItems.map((x) => x.id)))
  }

  const dropBlockedFromSelection = () => {
    const blockedIds = new Set(blockedItems.map((x) => x.id))
    const nextSelected = new Map<number, SelectedSnap>()
    for (const [id, snap] of selected) {
      if (!blockedIds.has(id)) nextSelected.set(id, snap)
    }
    setSelected(nextSelected)
    if (nextSelected.size === 0) {
      setStep('select')
      setPreview(null)
      return
    }
    runPreview(Array.from(nextSelected.values()).map((x) => ({ id: x.id, version: x.version })))
  }

  const [runReloadPreview, reloading] = useSubmit(async () => {
    const cur = Array.from(selected.values()).map((x) => ({ id: x.id, version: x.version }))
    if (cur.length === 0) {
      setStep('select')
      setPreview(null)
      return
    }
    let data = await post<PreviewResponse>('/products/batch/preview', buildPayload(cur))
    const latest = new Map(data.items.filter((x) => x.version !== null).map((x) => [x.id, x.version!]))
    const changedVer = data.items.some((x) => x.version !== null && x.version !== x.requested_version)
    if (changedVer) {
      const nextSelected = new Map<number, SelectedSnap>()
      const nextItems: { id: number; version: number }[] = []
      for (const [id, snap] of selected) {
        const ver = latest.get(id)
        if (ver !== undefined) {
          nextSelected.set(id, { ...snap, version: ver })
          nextItems.push({ id, version: ver })
        }
      }
      setSelected(nextSelected)
      if (nextItems.length === 0) {
        setStep('select')
        setPreview(null)
        return
      }
      data = await post<PreviewResponse>('/products/batch/preview', buildPayload(nextItems))
      toast('已同步最新商品版本，请重新核对旧值与新值')
    }
    setPreview(data)
    setConfirmed(new Set())
    setApplyError('')
    idemRef.current = null
    setStep('preview')
  })

  const refreshLatestVersions = () => {
    void runReloadPreview()
  }

  const [runApply, applying] = useSubmit(async () => {
    if (!preview) return
    if (confirmedItems.length === 0) throw new Error('请至少勾选确认一个要变更的商品')
    const items = confirmedItems.map((x) => ({ id: x.id, version: x.requested_version }))
    const payload = buildPayload(items)
    const sig = JSON.stringify(payload)
    if (!idemRef.current || idemRef.current.sig !== sig) {
      idemRef.current = { sig, key: newKey() }
    }
    setApplyError('')
    try {
      const res = await post<ApplyResponse>('/products/batch/apply', { ...payload, key: idemRef.current.key })
      await refresh()
      setResult(res)
      setStep('done')
      toast(res.repeated ? '该批操作已生效，未重复调整' : `已完成${res.action_label}（更新 ${res.updated} 项）`)
    } catch (e) {
      if (e instanceof ApiError) {
        setApplyError(e.message)
      }
      throw e
    }
  })

  const leave = async () => {
    if (step === 'done' || selected.size === 0) return onClose()
    if (await ask({ title: '退出商品批量操作吗？', body: '已勾选的商品和未提交的预览会清空。', ok: '退出', danger: true })) onClose()
  }

  const restart = () => {
    setSelected(new Map())
    setPreview(null)
    setConfirmed(new Set())
    setResult(null)
    setApplyError('')
    idemRef.current = null
    setStep('select')
  }

  if (!canManage) {
    return (
      <Sheet title="商品批量操作" onClose={onClose} foot={<button className="btn main" onClick={onClose}>关闭</button>}>
        <Empty text="仅具备商品管理权限且不限仓库、不限本人的全范围管理员可执行商品批量操作" />
      </Sheet>
    )
  }

  const actionDesc =
    action === 'category'
      ? `移至分类：${targetCategory ? (cats.find((c) => String(c.id) === targetCategory)?.name ?? '') : '未分类'}`
      : action === 'enable'
        ? '批量启用已停用商品'
        : action === 'disable'
          ? '逐仓零库存停用'
          : `${priceField === 'trade_price' ? '基本单位批发价' : '基本单位零售价'} · ${priceMode === 'fixed' ? `直接设价 ${priceValue || '?'}` : `按原价 ${priceValue || '?'}%（保留${priceScale}位）`}`

  const foot =
    step === 'select' ? (
      <>
        <span className="pb-foot-info">
          已选 <b>{selected.size}</b> 项 · {actionDesc}
        </span>
        <button type="button" className="btn" onClick={onClose}>
          取消
        </button>
        <button
          type="button"
          className="btn main"
          disabled={previewing || selected.size === 0 || (action === 'price' && !serverCanPrice)}
          onClick={() => runPreview()}
        >
          {previewing ? '预览核对中…' : `预览变更（${selected.size}）`}
        </button>
      </>
    ) : step === 'preview' ? (
      <>
        <span className="pb-foot-info">
          已逐项确认 <b>{confirmedItems.length}</b> / {readyItems.length} 项可变更商品
        </span>
        <button type="button" className="btn" disabled={applying} onClick={() => setStep('select')}>
          {small ? '返回' : '返回修改'}
        </button>
        <button type="button" className="btn" disabled={previewing || reloading || applying} onClick={refreshLatestVersions}>
          <RefreshCw size={15} />
          {small ? '刷新' : '重新预览'}
        </button>
        <button
          type="button"
          className={`btn ${action === 'disable' ? 'danger' : 'main'}`}
          disabled={applying || reloading || confirmedItems.length === 0}
          onClick={() => runApply()}
        >
          {applying ? '执行中…' : small ? `执行(${confirmedItems.length})` : `确认执行（${confirmedItems.length} 项）`}
        </button>
      </>
    ) : (
      <>
        <button type="button" className="btn" onClick={restart}>
          继续批量操作
        </button>
        <button type="button" className="btn main" onClick={onClose}>
          完成并关闭
        </button>
      </>
    )

  return (
    <Sheet title="商品批量操作" wide tall onClose={onClose} onLeave={leave} foot={foot}>
      <div className="pb-wrap">
        <div className="pb-steps" aria-label="批量操作步骤">
          <span className={`pb-step ${step === 'select' ? 'on' : 'done'}`}>1. 筛选多选与动作</span>
          <span className={`pb-step ${step === 'preview' ? 'on' : step === 'done' ? 'done' : ''}`}>2. 预览旧值新值并逐项确认</span>
          <span className={`pb-step ${step === 'done' ? 'on' : ''}`}>3. 执行完成</span>
        </div>

        {step === 'select' && (
          <>
            <div className="pb-action-box">
              <div className="pb-action-tabs" role="tablist" aria-label="选择批量动作">
                <button type="button" role="tab" aria-selected={action === 'category'} className={`pb-action-btn ${action === 'category' ? 'on' : ''}`} onClick={() => setAction('category')}>
                  <FolderInput size={15} />
                  移动分类
                </button>
                <button type="button" role="tab" aria-selected={action === 'enable'} className={`pb-action-btn ${action === 'enable' ? 'on' : ''}`} onClick={() => setAction('enable')}>
                  <Power size={15} />
                  批量启用
                </button>
                <button type="button" role="tab" aria-selected={action === 'disable'} className={`pb-action-btn ${action === 'disable' ? 'on' : ''}`} onClick={() => setAction('disable')}>
                  <PowerOff size={15} />
                  零库存停用
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={action === 'price'}
                  disabled={!serverCanPrice}
                  title={serverCanPrice ? '调整基本单位批发价或零售价' : '需要改价权限（price.edit）'}
                  className={`pb-action-btn ${action === 'price' ? 'on' : ''}`}
                  onClick={() => setAction('price')}
                >
                  {serverCanPrice ? <Percent size={15} /> : <Lock size={15} />}
                  基本单位调价
                </button>
              </div>

              {action === 'category' && (
                <div className="pb-config-grid">
                  <Field label="目标分类">
                    <Pick value={targetCategory} empty="未分类（清空分类）" onChange={setTargetCategory} options={cats.map((c) => [c.id, c.name])} />
                  </Field>
                  <div className="pb-config-note wide">仅更新商品分类，不影响库存、采购成本、价格、大单位或历史单据。</div>
                </div>
              )}

              {action === 'enable' && (
                <div className="pb-config-note">
                  批量将已停用商品恢复为在用状态。
                  {statusFilter !== 'inactive' && (
                    <>
                      {' '}
                      <button type="button" className="link" onClick={() => resetFilter(() => setStatusFilter('inactive'))}>
                        快捷筛选已停用商品
                      </button>
                    </>
                  )}
                </div>
              )}

              {action === 'disable' && (
                <div className="pb-config-note">
                  仅停用<b>逐仓库存均为 0</b>、未在启用套餐中且无草稿/未履约订单的商品；不删除商品或历史记录。
                  {canStock && stockFilter !== 'eligible' && (
                    <>
                      {' '}
                      <button
                        type="button"
                        className="link"
                        onClick={() =>
                          resetFilter(() => {
                            setStatusFilter('active')
                            setStockFilter('eligible')
                          })
                        }
                      >
                        快捷筛选可停用商品
                      </button>
                    </>
                  )}
                </div>
              )}

              {action === 'price' && (
                <>
                  <div className="pb-config-grid">
                    <Field label="调价对象（仅基本单位）">
                      <Pick
                        value={priceField}
                        onChange={(v) => setPriceField(v as PriceField)}
                        options={[
                          ['trade_price', '基本单位批发价'],
                          ['retail_price', '基本单位零售价'],
                        ]}
                      />
                    </Field>
                    <Field label="调价方式">
                      <Pick
                        value={priceMode}
                        onChange={(v) => {
                          setPriceMode(v as PriceMode)
                          setPriceValue('')
                        }}
                        options={[
                          ['fixed', '直接填价（元）'],
                          ['percent', '按原价比例（%）'],
                        ]}
                      />
                    </Field>
                    <Field label={priceMode === 'fixed' ? '目标单价（元）' : '调整比例（%）'}>
                      <Num
                        places={priceMode === 'fixed' ? 4 : 2}
                        value={priceValue}
                        placeholder={priceMode === 'fixed' ? '例如 12.50' : '例如 95 或 110'}
                        onChange={setPriceValue}
                      />
                    </Field>
                  </div>
                  {priceMode === 'percent' && (
                    <div className="row">
                      <span className="mute" style={{ fontSize: 12.5 }}>
                        常用比例：
                      </span>
                      <div className="chips">
                        {PERCENT_PRESETS.map((p) => (
                          <button type="button" key={p} className={`chip ${priceValue === p ? 'on' : ''}`} onClick={() => setPriceValue(p)}>
                            {p}%
                          </button>
                        ))}
                      </div>
                      <span className="push" />
                      <div className="chips">
                        <button type="button" className={`chip ${priceScale === 2 ? 'on' : ''}`} onClick={() => setPriceScale(2)}>
                          保留 2 位（到分）
                        </button>
                        <button type="button" className={`chip ${priceScale === 4 ? 'on' : ''}`} onClick={() => setPriceScale(4)}>
                          保留 4 位（精确）
                        </button>
                      </div>
                    </div>
                  )}
                  <div className="pb-config-note">
                    仅修改基本单位的批发价或零售价，绝不改动采购进价、库存成本、大单位单独定价或历史单据；任一商品低于最低售价时整批拦截。
                  </div>
                </>
              )}
            </div>

            <div className="card">
              <div className="pb-filters">
                <Search value={q} onChange={(v) => resetFilter(() => setQ(v))} placeholder="搜名称、编号、条码、拼音首字母" />
                <Pick
                  aria-label="按分类筛选"
                  value={catFilter}
                  empty="全部分类"
                  onChange={(v) => resetFilter(() => setCatFilter(v))}
                  options={[['none', '未分类'] as const, ...cats.map((c) => [String(c.id), c.name] as const)]}
                />
                <div className="chips" role="group" aria-label="状态筛选">
                  {(
                    [
                      ['', '全部状态'],
                      ['active', '在用'],
                      ['inactive', '已停用'],
                    ] as const
                  ).map(([v, label]) => (
                    <button type="button" key={v || 'all'} className={`chip ${statusFilter === v ? 'on' : ''}`} onClick={() => resetFilter(() => setStatusFilter(v))}>
                      {label}
                    </button>
                  ))}
                </div>
                {canStock && <div className="chips" role="group" aria-label="库存与停用条件筛选">
                  {(
                    [
                      ['', '不限库存'],
                      ['eligible', '可零库存停用'],
                      ['zero', '逐仓零库存'],
                      ['nonzero', '有库存/负库存'],
                      ['minus', '含负库存'],
                    ] as const
                  ).map(([v, label]) => (
                    <button type="button" key={v || 'any'} className={`chip ${stockFilter === v ? 'on' : ''}`} onClick={() => resetFilter(() => setStockFilter(v))}>
                      {label}
                    </button>
                  ))}
                </div>}
              </div>

              <div className="pb-sel-bar">
                <span>
                  已跨页独立选择 <b>{selected.size}</b> / {maxBatch} 个商品
                </span>
                <span className="row">
                  <button type="button" className="btn tiny" disabled={!rows.length} onClick={togglePage}>
                    {allPageSelected ? '取消本页' : '全选本页'}
                  </button>
                  {selected.size > 0 && (
                    <>
                      <button type="button" className="btn tiny" onClick={() => setShowSelected((v) => !v)}>
                        {showSelected ? '收起已选' : `查看已选（${selected.size}）`}
                      </button>
                      <button type="button" className="btn tiny" onClick={() => setSelected(new Map())}>
                        清空已选
                      </button>
                    </>
                  )}
                </span>
              </div>

              {showSelected && selected.size > 0 && (
                <div className="pb-sel-drawer" aria-label="已选商品列表">
                  {Array.from(selected.values()).map((x) => (
                    <span className="pb-sel-tag" key={x.id}>
                      <span className="ell">{x.name}</span>
                      <button type="button" aria-label={`移除 ${x.name}`} onClick={() => removeSelected(x.id)}>
                        <X size={13} />
                      </button>
                    </span>
                  ))}
                </div>
              )}

              {listQ.error ? (
                <Empty text={listQ.error.message}>
                  <button type="button" className="btn" onClick={() => listQ.refetch()}>
                    重试
                  </button>
                </Empty>
              ) : !listQ.data ? (
                <Loading />
              ) : rows.length === 0 ? (
                <Empty text="当前筛选条件下没有商品" />
              ) : small ? (
                <div className="pb-cards">
                  {rows.map((r) => {
                    const on = selected.has(r.id)
                    const stock = stockHint(r)
                    return (
                      <div key={r.id} className={`pb-card ${on ? 'on' : ''}`} onClick={() => toggleOne(r)}>
                        <input
                          type="checkbox"
                          checked={on}
                          aria-label={`选择 ${r.name}`}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => toggleOne(r)}
                        />
                        <div className="pb-card-body">
                          <div className="line">
                            <b className="ell">{r.name}</b>
                            <Badge tone={r.active ? 'ok' : ''}>{r.active ? '在用' : '已停用'}</Badge>
                          </div>
                          <div className="pb-card-meta">
                            <span>{[r.spec, r.code, r.category_name || '未分类'].filter(Boolean).join(' · ')}</span>
                            <span>单位 {r.unit}</span>
                          </div>
                          <div className="pb-card-meta">
                            <span>批发 {fmtPrice(r.trade_price)}</span>
                            <span>零售 {fmtPrice(r.retail_price)}</span>
                            <span>最低 {big(r.min_price).gt(0) ? fmtPrice(r.min_price) : '不限'}</span>
                          </div>
                          <div className="row" style={{ gap: 6 }}>
                            <Badge tone={stock.tone}>{stock.text}</Badge>
                            {r.active && r.active_kits.length > 0 && <Badge tone="warn">在用套餐 {r.active_kits.length}</Badge>}
                            {r.active && r.open_doc_count > 0 && <Badge tone="warn">未完成单据 {r.open_doc_count}</Badge>}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="table-box">
                  <table className="dense">
                    <thead>
                      <tr>
                        <th className="pb-check-cell">
                          <input type="checkbox" checked={allPageSelected} aria-label="全选本页" onChange={togglePage} />
                        </th>
                        <th>商品</th>
                        <th>分类</th>
                        <th>状态</th>
                        <th className="r">批发价</th>
                        <th className="r">零售价</th>
                        <th className="r">最低售价</th>
                        <th>逐仓库存与停用条件</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => {
                        const on = selected.has(r.id)
                        const stock = stockHint(r)
                        return (
                          <tr
                            key={r.id}
                            className={`tap ${on ? 'pb-row-on' : ''}`}
                            onClick={(e) => !(e.target as HTMLElement).closest('input,button') && toggleOne(r)}
                          >
                            <td className="pb-check-cell">
                              <input type="checkbox" checked={on} aria-label={`选择 ${r.name}`} onChange={() => toggleOne(r)} />
                            </td>
                            <td>
                              <b>{r.name}</b>
                              <span className="sub">{[r.spec, r.code, r.barcode, `基本单位:${r.unit}`].filter(Boolean).join(' · ')}</span>
                            </td>
                            <td>{r.category_name || <span className="mute">未分类</span>}</td>
                            <td>
                              <Badge tone={r.active ? 'ok' : ''}>{r.active ? '在用' : '已停用'}</Badge>
                            </td>
                            <td className="r">{fmtPrice(r.trade_price)}</td>
                            <td className="r">{fmtPrice(r.retail_price)}</td>
                            <td className="r">{big(r.min_price).gt(0) ? fmtPrice(r.min_price) : <span className="mute">不限</span>}</td>
                            <td>
                              <div className="row" style={{ gap: 5 }}>
                                <Badge tone={stock.tone}>{stock.text}</Badge>
                                {r.active && r.active_kits.length > 0 && <Badge tone="warn">在用套餐 {r.active_kits.length}</Badge>}
                                {r.active && r.open_doc_count > 0 && <Badge tone="warn">未完成单据 {r.open_doc_count}</Badge>}
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {listQ.data && <Pager page={listQ.data.page} size={listQ.data.size} count={listQ.data.count} onPage={setPage} />}
            </div>
          </>
        )}

        {step === 'preview' && preview && (
          <>
            <div className="card pad">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <div>
                  <b>{preview.action_label}</b>
                  <span className="sub">{actionDesc}</span>
                </div>
                <div className="row" style={{ gap: 6 }}>
                  <Badge tone="main">共 {preview.summary.total} 项</Badge>
                  <Badge tone="ok">待变更 {preview.summary.ready}</Badge>
                  {preview.summary.unchanged > 0 && <Badge>无变更 {preview.summary.unchanged}</Badge>}
                  {preview.summary.blocked > 0 && <Badge tone="bad">不可执行 {preview.summary.blocked}</Badge>}
                </div>
              </div>
            </div>

            {applyError && (
              <div className="pb-alert bad" role="alert">
                <div className="row">
                  <AlertTriangle size={16} />
                  <b>上次提交未执行：{applyError}</b>
                </div>
                <div className="row">
                  <button type="button" className="btn tiny" onClick={refreshLatestVersions}>
                    <RefreshCw size={14} />
                    重新预览最新状态
                  </button>
                </div>
              </div>
            )}

            {blockedItems.length > 0 && (
              <div className="pb-alert bad" role="alert">
                <div>
                  有 <b>{blockedItems.length}</b> 个商品不符合安全条件或版本已变化，已被锁定不可勾选。你可移除不可执行项后仅对已确认的合规项执行。
                </div>
                <div className="row">
                  <button type="button" className="btn tiny" onClick={dropBlockedFromSelection}>
                    移除 {blockedItems.length} 个不可执行项
                  </button>
                  {hasStaleVersion && (
                    <button type="button" className="btn tiny" onClick={refreshLatestVersions}>
                      按最新版本重新预览
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="card">
              <div className="pb-sel-bar">
                <span>
                  逐项核对旧值与新值：已确认 <b>{confirmedItems.length}</b> / {readyItems.length} 项将写入
                </span>
                {readyItems.length > 0 && (
                  <button type="button" className="btn tiny" onClick={toggleAllReady}>
                    {allReadyConfirmed ? '全部取消勾选' : '全选可变更项'}
                  </button>
                )}
              </div>

              {small ? (
                <div className="pb-cards">
                  {previewItems.map((x) => {
                    const isReady = x.status === 'ready'
                    const checked = isReady && confirmed.has(x.id)
                    return (
                      <div
                        key={x.id}
                        className={`pb-card ${x.status === 'blocked' ? 'blocked' : checked ? 'on' : ''}`}
                        onClick={() => isReady && toggleConfirm(x.id)}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={!isReady}
                          aria-label={`确认变更 ${x.name}`}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => isReady && toggleConfirm(x.id)}
                        />
                        <div className="pb-card-body">
                          <div className="line">
                            <b className="ell">{x.name}</b>
                            <Badge tone={x.status === 'ready' ? 'ok' : x.status === 'blocked' ? 'bad' : ''}>
                              {x.status === 'ready' ? '待变更' : x.status === 'blocked' ? '不可执行' : '无变更'}
                            </Badge>
                          </div>
                          <div className="pb-card-meta">
                            <span>{[x.spec, x.code, x.unit ? `单位:${x.unit}` : '', x.version ? `v${x.version}` : ''].filter(Boolean).join(' · ')}</span>
                          </div>
                          <div className="pb-diff">
                            <span className={x.changed ? 'pb-old' : 'soft'}>{x.old_label}</span>
                            <ArrowRight size={14} className="mute" />
                            <span className={x.status === 'blocked' ? 'bad-text strong' : x.changed ? 'pb-new' : 'soft'}>{x.new_label}</span>
                            {preview.action === 'price' && x.min_price !== undefined && big(x.min_price).gt(0) && (
                              <span className="mute" style={{ fontSize: 12 }}>
                                （最低 {fmtPrice(x.min_price)}）
                              </span>
                            )}
                          </div>
                          {x.reasons.length > 0 && (
                            <div className="pb-reasons">
                              {x.reasons.map((r) => (
                                <div key={r}>· {r}</div>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="table-box">
                  <table className="dense">
                    <thead>
                      <tr>
                        <th className="pb-check-cell">
                          <input
                            type="checkbox"
                            checked={allReadyConfirmed}
                            disabled={readyItems.length === 0}
                            aria-label="全选可变更项"
                            onChange={toggleAllReady}
                          />
                        </th>
                        <th>商品</th>
                        <th>旧值</th>
                        <th>新值</th>
                        <th>校验状态与说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {previewItems.map((x) => {
                        const isReady = x.status === 'ready'
                        const checked = isReady && confirmed.has(x.id)
                        return (
                          <tr
                            key={x.id}
                            className={`${isReady ? 'tap' : ''} ${x.status === 'blocked' ? 'pb-row-blocked' : checked ? 'pb-row-on' : ''}`}
                            onClick={(e) => isReady && !(e.target as HTMLElement).closest('input,button') && toggleConfirm(x.id)}
                          >
                            <td className="pb-check-cell">
                              <input type="checkbox" checked={checked} disabled={!isReady} aria-label={`确认变更 ${x.name}`} onChange={() => toggleConfirm(x.id)} />
                            </td>
                            <td>
                              <b>{x.name}</b>
                              <span className="sub">
                                {[x.spec, x.code, x.unit ? `基本单位:${x.unit}` : '', x.version ? `v${x.version}` : ''].filter(Boolean).join(' · ')}
                              </span>
                            </td>
                            <td className={x.changed ? 'pb-old' : 'soft'}>
                              {x.old_label}
                              {preview.action === 'price' && x.min_price !== undefined && big(x.min_price).gt(0) && (
                                <span className="sub">最低售价 {fmtPrice(x.min_price)}</span>
                              )}
                            </td>
                            <td className={x.status === 'blocked' ? 'bad-text strong' : x.changed ? 'pb-new' : 'soft'}>{x.new_label}</td>
                            <td>
                              <Badge tone={x.status === 'ready' ? 'ok' : x.status === 'blocked' ? 'bad' : ''}>
                                {x.status === 'ready' ? '已通过核验' : x.status === 'blocked' ? '不可执行' : '与原值一致，无需变更'}
                              </Badge>
                              {x.reasons.length > 0 && (
                                <div className="pb-reasons">
                                  {x.reasons.map((r) => (
                                    <div key={r}>· {r}</div>
                                  ))}
                                </div>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}

        {step === 'done' && result && (
          <>
            <div className="pb-alert ok" role="status">
              <div className="row">
                <CheckCircle2 size={18} />
                <b>
                  {result.action_label}已完成：更新 {result.updated} 项
                  {result.skipped > 0 ? `，跳过无变更 ${result.skipped} 项` : ''}
                  {result.repeated ? '（重复提交已幂等返回，未重复调整）' : ''}
                </b>
              </div>
            </div>
            <div className="card">
              {small ? (
                <div className="pb-cards">
                  {result.items.map((x) => (
                    <div className="pb-card" key={x.id} style={{ cursor: 'default' }}>
                      <div className="pb-card-body">
                        <div className="line">
                          <b className="ell">{x.name}</b>
                          <Badge tone="ok">v{x.version}</Badge>
                        </div>
                        {x.code && <div className="pb-card-meta">{x.code}</div>}
                        <div className="pb-diff">
                          {x.old_label ? (
                            <>
                              <span className="pb-old">{x.old_label}</span>
                              <ArrowRight size={14} className="mute" />
                              <span className="pb-new">{x.new_label}</span>
                            </>
                          ) : (
                            <span className="pb-new">{x.new_label}</span>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="table-box">
                  <table className="dense">
                    <thead>
                      <tr>
                        <th>商品</th>
                        <th>结果</th>
                        <th className="r">新版本</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.items.map((x) => (
                        <tr key={x.id}>
                          <td>
                            <b>{x.name}</b>
                            {x.code && <span className="sub">{x.code}</span>}
                          </td>
                          <td>
                            {x.old_label ? (
                              <span className="pb-diff">
                                <span className="pb-old">{x.old_label}</span>
                                <ArrowRight size={14} className="mute" />
                                <span className="pb-new">{x.new_label}</span>
                              </span>
                            ) : (
                              <span className="pb-new">{x.new_label}</span>
                            )}
                          </td>
                          <td className="r">v{x.version}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </Sheet>
  )
}

export default ProductBatch
