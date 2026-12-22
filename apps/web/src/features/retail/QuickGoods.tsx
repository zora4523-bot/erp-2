import { ChevronLeft, ChevronRight, Flame, LayoutGrid, Package, Plus, UserCheck } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useFile, useGet, type Row } from '../../api'
import { big, day, half, packed, plain, price as showPrice, qty as showQty } from '../../format'
import { Badge, Empty, Loading, Search, Sheet } from '../../ui'
import { resolveRetailPrice, type PricingContext } from './model'
import './quick-goods.css'

function Thumbnail({ id }: { id: number }) {
  const src = useFile(id)
  return src ? <img className="qg-thumb" src={src} alt="" loading="lazy" /> : <Package size={18} aria-hidden />
}

export type QuickGoodsParty = {
  id: number
  name: string
  walkin: boolean
  level: string
}

export type QuickGoodsProps = {
  warehouse: number
  party: QuickGoodsParty | null
  disabled: boolean
  onPick: (p: Row) => void
}

type PickMode = 'hot' | 'customer' | 'all'

type PickStats = {
  sold_qty: string
  tickets: number
  recent_qty: string
  recent_tickets: number
  last_date: string | null
}

type PicksResponse = {
  rows: (Row & { pick?: PickStats })[]
  page: number
  size: number
  count: number
  mode: PickMode
  recent_days: number
  walkin: boolean
  customer_ready: boolean
  basis: string
}

const PAGE_SIZE = 24

function QuickGoodsSheet({
  warehouse,
  party,
  disabled,
  onPick,
  onClose,
}: QuickGoodsProps & { onClose: () => void }) {
  const [mode, setMode] = useState<PickMode>('hot')
  const [category, setCategory] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [picked, setPicked] = useState<Record<number, number>>({})
  const topRef = useRef<HTMLDivElement>(null)

  const partyId = party?.id ?? null
  const isWalkin = !!party?.walkin
  const customerReady = !!party && !party.walkin
  const canQuery = warehouse > 0 && (mode !== 'customer' || customerReady)

  useEffect(() => {
    setPage(1)
  }, [warehouse, partyId])

  const catsQ = useGet<{ rows: Row[] }>('/categories', undefined, { stale: 60_000 })
  const picksQ = useGet<PicksResponse>(
    canQuery ? '/retail/picks' : null,
    {
      mode,
      warehouse,
      party: partyId ?? undefined,
      category: category || undefined,
      q: q.trim() || undefined,
      page,
      size: PAGE_SIZE,
    },
    { keep: false },
  )

  const cats = (catsQ.data?.rows ?? []).filter((c) => c.products > 0)
  const data = canQuery ? picksQ.data : undefined
  const rows = data?.rows ?? []
  const count = data?.count ?? 0
  const lastPage = Math.max(1, Math.ceil(count / PAGE_SIZE))
  const recentDays = data?.recent_days ?? 30
  const totalPicked = Object.values(picked).reduce((a, b) => a + b, 0)

  useEffect(() => {
    if (data && page > lastPage) setPage(lastPage)
  }, [data, page, lastPage])

  const pricingCtx: PricingContext = {
    partyId,
    partyLevel: party?.level,
    warehouseId: warehouse || null,
  }

  const jumpTop = () => topRef.current?.scrollIntoView({ block: 'nearest' })
  const switchMode = (next: PickMode) => {
    setMode(next)
    setPage(1)
    jumpTop()
  }
  const chooseCategory = (next: string) => {
    setCategory(next)
    setPage(1)
    jumpTop()
  }
  const changeQuery = (next: string) => {
    setQ(next)
    setPage(1)
  }
  const turnPage = (next: number) => {
    setPage(next)
    jumpTop()
  }

  const handlePick = (row: Row & { pick?: PickStats }) => {
    if (disabled || !warehouse) return
    const raw: Row = { ...row }
    delete raw.pick
    onPick(raw)
    setPicked((old) => ({ ...old, [row.id]: (old[row.id] ?? 0) + 1 }))
  }

  const basisText = !warehouse
    ? '请先在收银台选择仓库后再进行快捷选品'
    : !canQuery
      ? isWalkin
        ? '散客不统计客户常购，避免混入其他顾客记录；请在收银台选择已建档客户'
        : '请先在收银台选择已建档客户，再查看该客户的常购商品'
      : data?.basis
        ?? (mode === 'hot'
          ? '按有权可见的已审零售销售小票统计，已扣退货；优先近 30 天净销量与频次'
          : mode === 'customer'
            ? '按当前客户有权可见的已审零售销售小票统计，已扣退货；优先近 30 天常购频次与净销量'
            : '当前账套全部在售商品，显示当前客户零售价，库存按仓库授权显示')

  const statLabel = (r: Row & { pick?: PickStats }) => {
    const pk = r.pick
    if (!pk) return null
    if (mode === 'hot') {
      return big(pk.recent_qty).gt(0)
        ? `近${recentDays}天净售 ${showQty(pk.recent_qty)}${r.unit} · ${pk.recent_tickets}单`
        : `累计净售 ${showQty(pk.sold_qty)}${r.unit} · ${pk.tickets}单`
    }
    if (mode === 'customer') {
      const freq = pk.recent_tickets > 0
        ? `近${recentDays}天购 ${pk.recent_tickets}次 · 净 ${showQty(pk.recent_qty)}${r.unit}`
        : `历史购 ${pk.tickets}次 · 净 ${showQty(pk.sold_qty)}${r.unit}`
      return pk.last_date ? `${freq} · ${day(pk.last_date)}` : freq
    }
    return null
  }

  return (
    <Sheet
      wide
      tall
      onClose={onClose}
      title={(
        <span className="qg-title">
          <span>快捷选品</span>
          {party && (
            <Badge tone={party.walkin ? undefined : 'main'}>
              {party.name}{party.walkin ? '（散客）' : ''}
            </Badge>
          )}
        </span>
      )}
      foot={(
        <div className="qg-foot">
          {canQuery && count > 0 ? (
            <nav className="qg-pager" aria-label="选品翻页">
              <button
                type="button"
                className="icon-btn"
                aria-label="上一页"
                disabled={page <= 1 || picksQ.isFetching}
                onClick={() => turnPage(page - 1)}
              >
                <ChevronLeft size={18} />
              </button>
              <span>第 {page} / {lastPage} 页 · 共 {count} 种</span>
              <button
                type="button"
                className="icon-btn"
                aria-label="下一页"
                disabled={page >= lastPage || picksQ.isFetching}
                onClick={() => turnPage(page + 1)}
              >
                <ChevronRight size={18} />
              </button>
            </nav>
          ) : <span />}
          <div className="qg-foot-actions">
            {totalPicked > 0 && <span className="soft">本次已点选 {totalPicked} 次</span>}
            <button type="button" className="btn main" onClick={onClose}>完成</button>
          </div>
        </div>
      )}
    >
      <div className="qg-sheet" ref={topRef}>
        <div className="qg-bar">
          <div className="qg-modes" role="tablist" aria-label="选品模式">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'hot'}
              className={`chip ${mode === 'hot' ? 'on' : ''}`}
              onClick={() => switchMode('hot')}
            >
              <Flame size={14} />热销商品
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'customer'}
              className={`chip ${mode === 'customer' ? 'on' : ''}`}
              onClick={() => switchMode('customer')}
            >
              <UserCheck size={14} />客户常购
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'all'}
              className={`chip ${mode === 'all' ? 'on' : ''}`}
              onClick={() => switchMode('all')}
            >
              <LayoutGrid size={14} />全部商品
            </button>
          </div>
          <div className="qg-search">
            <Search value={q} onChange={changeQuery} placeholder="搜名称、拼音、编号或条码" />
          </div>
        </div>

        {cats.length > 0 && (
          <div className="qg-cats" aria-label="商品分类">
            <button
              type="button"
              className={`chip ${category === '' ? 'on' : ''}`}
              onClick={() => chooseCategory('')}
            >
              全部分类
            </button>
            {cats.map((c) => (
              <button
                type="button"
                key={c.id}
                className={`chip ${category === String(c.id) ? 'on' : ''}`}
                onClick={() => chooseCategory(String(c.id))}
              >
                {c.name}
              </button>
            ))}
          </div>
        )}

        <div className="qg-basis">{basisText}</div>

        {!canQuery ? (
          <Empty
            text={!warehouse
              ? '请先在收银台选择仓库后再进行快捷选品'
              : isWalkin
                ? '当前客户为散客，散客不统计客户常购（避免混入其他顾客记录）。请在收银台选择已建档客户后再查看。'
                : '请先在收银台选择已建档客户，再查看客户常购商品。'}
          >
            {warehouse > 0 && (
              <span className="row">
                <button type="button" className="btn main" onClick={() => switchMode('hot')}>查看热销商品</button>
                <button type="button" className="btn" onClick={() => switchMode('all')}>查看全部商品</button>
              </span>
            )}
          </Empty>
        ) : picksQ.error ? (
          <Empty text={picksQ.error.message}>
            <button type="button" className="btn" onClick={() => picksQ.refetch()}>重试</button>
          </Empty>
        ) : picksQ.isPending ? (
          <Loading />
        ) : !rows.length ? (
          <Empty
            text={q.trim() || category
              ? '当前筛选条件下没有找到商品'
              : mode === 'hot'
                ? '当前授权范围内暂无已审零售热销记录'
                : mode === 'customer'
                  ? `“${party?.name ?? '当前客户'}”在当前授权范围内暂无已审零售常购记录`
                  : '暂无在售商品'}
          >
            <span className="row">
              {(q.trim() || category) && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setQ('')
                    setCategory('')
                    setPage(1)
                  }}
                >
                  清除筛选
                </button>
              )}
              {mode !== 'all' && (
                <button type="button" className="btn main" onClick={() => switchMode('all')}>
                  查看全部商品
                </button>
              )}
            </span>
          </Empty>
        ) : (
          <div className={`qg-grid ${picksQ.isFetching ? 'stale' : ''}`}>
            {rows.map((r) => {
              const quote = resolveRetailPrice(r, r.unit, pricingCtx)
              const rate = quote.rate ?? '100'
              const discounted = big(rate).lt(100)
              const effectivePrice = discounted
                ? half(big(quote.price).times(rate).div(100), 4).toString()
                : quote.price
              const stockBig = r.stock == null ? null : big(r.stock)
              const outOfStock = stockBig?.lte(0)
              const lowStock = stockBig && !outOfStock && big(r.low_stock).gt(0) && stockBig.lt(r.low_stock)
              const stat = statLabel(r)
              const taps = picked[r.id] ?? 0
              const subText = [r.spec, r.code, !category ? r.category_name : ''].filter(Boolean).join(' · ')

              return (
                <button
                  type="button"
                  key={r.id}
                  className="qg-card"
                  disabled={disabled || !warehouse}
                  onClick={() => handlePick(r)}
                >
                  <div className="qg-card-head">
                    {r.image
                      ? <Thumbnail id={r.image} />
                      : <span className="qg-thumb"><Package size={16} /></span>}
                    <div className="qg-card-main">
                      <span className="qg-card-name">{r.name}</span>
                      {subText && <span className="qg-card-sub">{subText}</span>}
                    </div>
                    <span className="qg-card-plus">
                      {taps > 0 && <Badge tone="ok">+{taps}</Badge>}
                      <Plus size={16} />
                    </span>
                  </div>

                  {stat && <span className="qg-card-stat">{stat}</span>}

                  <div className="qg-card-foot">
                    <span className="qg-price">
                      <b>¥{showPrice(effectivePrice)}</b>
                      <small>/{r.unit}</small>
                      {quote.source === 'level' && (
                        <Badge tone="main">
                          {discounted ? `${plain(quote.rate)}%` : '客户价'}
                        </Badge>
                      )}
                      {quote.source === 'trade' && big(quote.price).gt(0) && (
                        <small>批发价</small>
                      )}
                    </span>
                    {stockBig && <span className={`qg-stock ${outOfStock ? 'bad-text' : lowStock ? 'qg-warn-text' : 'soft'}`}>
                      库存 {packed(r.stock, r.unit, r.units)}
                    </span>}
                  </div>
                </button>
              )
            })}
          </div>
        )}
      </div>
    </Sheet>
  )
}

export function QuickGoods({ warehouse, party, disabled, onPick }: QuickGoodsProps) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        className="btn qg-trigger"
        disabled={disabled || !warehouse}
        onClick={() => setOpen(true)}
      >
        <LayoutGrid size={15} />快捷选品
      </button>
      {open && (
        <QuickGoodsSheet
          warehouse={warehouse}
          party={party}
          disabled={disabled}
          onPick={onPick}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

export default QuickGoods
