import { Package, RotateCcw } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { download, useFile, useGet, type Row } from '../../api'
import { big, day, money, price, qty } from '../../format'
import { STATUS } from '../../kinds'
import { useMe } from '../../session'
import { Badge, List, useSubmit, type Column } from '../../ui'
import { canApproveSale } from './model'
import { TicketDetail } from './TicketDetail'
import { EMPTY_TICKET_FILTERS, TicketFilters, type TicketFilterState } from './TicketFilters'
import './ticket-list.css'

type Props = {
  kind: 'sale' | 'sale_return'
  onReturn?: (docId: number) => void
  pickMode?: boolean
}

function TicketThumbImage({ id, alt }: { id: number; alt: string }) {
  const src = useFile(id)
  const [broken, setBroken] = useState(false)

  useEffect(() => {
    setBroken(false)
  }, [src])

  if (src && !broken) {
    return <img className="thumb" src={src} alt={alt} loading="lazy" onError={() => setBroken(true)} />
  }
  return <span className="thumb" aria-hidden="true"><Package size={18} /></span>
}

function TicketThumb({ id, alt = '' }: { id: unknown; alt?: string }) {
  const validId = typeof id === 'number' && Number.isInteger(id) && id > 0 ? id : null
  if (validId === null) {
    return <span className="thumb" aria-hidden="true"><Package size={18} /></span>
  }
  return <TicketThumbImage id={validId} alt={alt} />
}

export function TicketList({ kind, onReturn, pickMode }: Props) {
  const me = useMe()
  const [detail, setDetail] = useState(false)
  const [filters, setFilters] = useState<TicketFilterState>(EMPTY_TICKET_FILTERS)
  const [filterPending, setFilterPending] = useState(false)
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<{ id: number; points?: string } | null>(null)

  const isSale = kind === 'sale'
  const showDetail = !pickMode && detail
  const showCost = me.cost && !pickMode

  const baseParams = {
    kind,
    detail: showDetail ? 'true' : 'false',
    q: filters.q || undefined,
    warehouse: filters.warehouse || undefined,
    party: filters.party || undefined,
    maker: !me.own && filters.maker ? filters.maker : undefined,
    fund: filters.fund || undefined,
    category: filters.category || undefined,
    brand: filters.brand || undefined,
    note: filters.note || undefined,
    doc_note: filters.doc_note || undefined,
    line_note: filters.line_note || undefined,
    product_note: filters.product_note || undefined,
    since: filters.since || undefined,
    until: filters.until || undefined,
    status: pickMode ? undefined : filters.status || undefined,
  }

  const data = useGet('/retail/tickets', { ...baseParams, page, size: 20 }, { keep: false })
  const [exportBook, exporting] = useSubmit(() => download('/retail/export', baseParams))

  const d = data.data
  const canRet = isSale && !!onReturn && canApproveSale(me, 'sale_return')
  const exportDisabled = exporting || filterPending || data.isPending || data.isFetching || !!data.error || !d?.count

  const updateFilters = useCallback((patch: Partial<TicketFilterState>) => {
    setFilters((old) => ({ ...old, ...patch }))
    setPage(1)
  }, [])

  const resetFilters = useCallback(() => {
    setFilters(EMPTY_TICKET_FILTERS)
    setPage(1)
  }, [])

  const switchDetail = useCallback((next: boolean) => {
    setDetail(next)
    setPage(1)
  }, [])

  const ptsText = (v: string) => (big(v).gt(0) ? `+${qty(v)}` : qty(v))
  const ptsClass = (v: string) => (big(v).lt(0) ? 'bad-text' : big(v).gt(0) ? 'ok-text' : 'mute')
  const signedClass = (v: string) => (big(v).lt(0) ? 'bad-text' : big(v).gt(0) ? 'ok-text' : 'mute')
  const shareText = (r: Row) => {
    if (r.status !== 'done') return <span className="mute">—</span>
    const v = big(r.discount_share)
    if (v.eq(0)) return <span className="mute">—</span>
    return <span className={v.gt(0) ? 'soft' : 'bad-text'}>{v.gt(0) ? `-${money(r.discount_share)}` : `+${money(v.abs().toString())}`}</span>
  }

  const hasFilter = Boolean(
    filters.q || filters.since || filters.until || filters.status
    || filters.warehouse || filters.party || filters.maker || filters.fund
    || filters.category || filters.brand || filters.note
    || filters.doc_note || filters.line_note || filters.product_note,
  )

  const ticketCols: Column[] = [
    { title: '小票号', show: (r) => <><span className="strong">{r.no}</span><span className="sub">{r.date}{r.src_no ? ` · 原单 ${r.src_no}` : ''}</span></> },
    { title: '客户', show: (r) => <>{r.party_name ?? '散客'}{r.walkin && <span className="sub">散客</span>}</> },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '商品', show: (r) => <><span>{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>{r.note && <span className="sub ticket-note-line" title={r.note}>{r.note}</span>}</> },
    { title: '数量', num: true, show: (r) => <>{qty(r.qty)}{isSale && r.status === 'done' && big(r.returned_qty).gt(0) && <span className="sub">剩 {qty(r.left_qty)}</span>}</> },
    {
      title: isSale ? '实收' : '实退',
      num: true,
      show: (r) => (
        <>
          <span className="strong">{money(r.paid)}</span>
          {(r.paid_fund_name || big(r.discount).gt(0)) && (
            <span className="sub">{[r.paid_fund_name, big(r.discount).gt(0) ? `惠 ${money(r.discount)}` : ''].filter(Boolean).join(' · ')}</span>
          )}
        </>
      ),
    },
    {
      title: isSale ? '成本' : '冲回成本',
      num: true,
      hide: !showCost,
      show: (r) => (r.status === 'done' && r.cost !== undefined ? money(r.cost) : <span className="mute">—</span>),
    },
    {
      title: isSale ? '毛利' : '毛利影响',
      num: true,
      hide: !showCost,
      show: (r) => (r.status === 'done' && r.profit !== undefined ? <span className={signedClass(r.profit)}>{money(r.profit)}</span> : <span className="mute">—</span>),
    },
    { title: '积分', num: true, show: (r) => <span className={ptsClass(r.points)}>{ptsText(r.points)}</span> },
    { title: '制单人', show: (r) => r.maker_name },
    {
      title: '操作',
      hide: !canRet && filters.status !== 'void',
      show: (r) => (
        <span className="row">
          {r.status !== 'done' && <Badge tone={STATUS[r.status]?.[1]}>{STATUS[r.status]?.[0]}</Badge>}
          {canRet && r.refundable && (
            <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.id))}>
              <RotateCcw size={13} />退货
            </button>
          )}
          {isSale && r.status === 'done' && !r.refundable && <Badge tone="mute">已退完</Badge>}
        </span>
      ),
    },
  ]

  const detailCols: Column[] = [
    {
      title: '小票号',
      show: (r) => (
        <>
          <span className="strong">{r.no}</span>
          <span className="sub">{[r.date, r.src_no ? `原单 ${r.src_no}` : '', r.maker_name].filter(Boolean).join(' · ')}</span>
        </>
      ),
    },
    {
      title: '商品',
      show: (r) => {
        const lineNotes = [
          r.note ? `行：${r.note}` : '',
          r.doc_note ? `单据：${r.doc_note}` : '',
        ].filter(Boolean)
        return (
          <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
            <TicketThumb id={r.image} alt={String(r.name ?? '')} />
            <div style={{ minWidth: 0 }}>
              <div>{r.name}{r.gift && <> <Badge tone="main">赠</Badge></>}</div>
              {(r.spec || r.code || r.category_name || r.brand) && (
                <span className="sub">{[r.spec, r.code, r.category_name, r.brand].filter(Boolean).join(' · ')}</span>
              )}
              {lineNotes.length > 0 && (
                <span className="sub ticket-note-line" title={lineNotes.join(' / ')}>
                  {lineNotes.join(' · ')}
                </span>
              )}
              {r.product_note && (
                <span className="sub ticket-note-line" title={`商品档案备注：${r.product_note}`}>
                  档案：{r.product_note}
                </span>
              )}
            </div>
          </div>
        )
      },
    },
    {
      title: '客户 / 仓库',
      show: (r) => (
        <>
          {r.party_name ?? '散客'}
          <span className="sub">{[r.warehouse_name, r.paid_fund_name].filter(Boolean).join(' · ')}</span>
        </>
      ),
    },
    { title: '数量', num: true, show: (r) => <>{qty(r.qty)} {r.unit}{isSale && r.status === 'done' && big(r.done).gt(0) && <span className="sub">剩 {qty(r.left_qty)} {r.base_unit}</span>}</> },
    {
      title: '单价',
      num: true,
      show: (r) => (
        <>
          {r.gift ? '0.00' : price(r.price)}
          {!r.gift && !big(r.rate ?? 100).eq(100) && <span className="sub">{qty(r.rate)}%</span>}
        </>
      ),
    },
    { title: '原金额', num: true, show: (r) => money(r.amount) },
    { title: '优惠分摊', num: true, show: shareText },
    { title: isSale ? '实收额' : '实退额', num: true, show: (r) => (r.status === 'done' ? <span className="strong">{money(r.net)}</span> : <span className="mute">—</span>) },
    {
      title: isSale ? '成本' : '冲回成本',
      num: true,
      hide: !showCost,
      show: (r) => (r.status === 'done' && r.cost !== undefined ? money(r.cost) : <span className="mute">—</span>),
    },
    {
      title: isSale ? '毛利' : '毛利影响',
      num: true,
      hide: !showCost,
      show: (r) => (r.status === 'done' && r.profit !== undefined ? <span className={signedClass(r.profit)}>{money(r.profit)}</span> : <span className="mute">—</span>),
    },
    { title: '积分', num: true, show: (r) => <span className={ptsClass(r.points)}>{ptsText(r.points)}</span> },
    {
      title: '操作',
      hide: !canRet && filters.status !== 'void',
      show: (r) => (r.refundable ? (
        <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.doc))}>
          <RotateCcw size={13} />退货
        </button>
      ) : <Badge tone="mute">{r.status === 'void' ? '已作废' : '已退完'}</Badge>),
    },
  ]

  const isDoneView = filters.status !== 'void'

  return (
    <div className="card">
      <TicketFilters
        value={filters}
        onChange={updateFilters}
        onReset={resetFilters}
        detail={showDetail}
        onDetail={switchDetail}
        pickMode={pickMode}
        onExport={!pickMode ? () => exportBook() : undefined}
        exporting={exporting}
        exportDisabled={exportDisabled}
        onPendingChange={setFilterPending}
      />

      {d && d.count > 0 && (
        <div className="sums">
          <span>共 <b>{d.tickets}</b> 张{showDetail && <>（<b>{d.count}</b> 条明细）</>}</span>
          <span>数量 <b>{qty(d.qty)}</b></span>
          {showDetail && d.goods !== undefined && <span>原金额 <b>¥{money(d.goods)}</b></span>}
          {showDetail && isDoneView && d.discount_share !== undefined && !big(d.discount_share).eq(0) && (
            <span>整单优惠分摊 <b>{big(d.discount_share).gt(0) ? `-¥${money(d.discount_share)}` : `+¥${money(big(d.discount_share).abs().toString())}`}</b></span>
          )}
          {!showDetail && d.discount !== undefined && big(d.discount).gt(0) && (
            <span>整单优惠 <b>-¥{money(d.discount)}</b></span>
          )}
          <span>{isSale ? '实收' : '实退'} <b>¥{money(d.amount)}</b></span>
          {showCost && isDoneView && d.cost !== undefined && (
            <span>{isSale ? '成本' : '冲回成本'} <b>¥{money(d.cost)}</b></span>
          )}
          {showCost && isDoneView && d.profit !== undefined && (
            <span>{isSale ? '毛利' : '毛利影响'} <b className={signedClass(d.profit)}>¥{money(d.profit)}</b></span>
          )}
          <span>积分 <b className={ptsClass(d.points)}>{ptsText(d.points)}</b></span>
          {!isSale && showCost && isDoneView && (
            <span className="ticket-sums-hint">退货方向：实退为退还客户金额，冲回成本、毛利影响与扣回积分均以负值表示</span>
          )}
        </div>
      )}

      <List
        data={data}
        columns={showDetail ? detailCols : ticketCols}
        onRow={(r) => (pickMode && canRet && r.refundable ? onReturn!(r.id) : setOpen({ id: showDetail ? r.doc : r.id, points: showDetail ? undefined : r.points }))}
        onPage={setPage}
        empty={hasFilter ? '没有符合条件的零售记录' : isSale ? '还没有零售小票' : '还没有零售退货记录'}
        card={(r) => showDetail ? (
          <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
            <TicketThumb id={r.image} alt={String(r.name ?? '')} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="line">
                <b className="ell">{r.name}{r.gift && <> <Badge tone="main">赠</Badge></>}</b>
                <span className="amount">{r.status === 'done' ? `¥${money(r.net)}` : '已作废'}</span>
              </div>
              {(r.spec || r.code || r.category_name || r.brand) && (
                <div className="sub ell" style={{ marginTop: 2 }}>{[r.spec, r.code, r.category_name, r.brand].filter(Boolean).join(' · ')}</div>
              )}
              <div className="line soft">
                <span>
                  {qty(r.qty)} {r.unit} × {r.gift ? '0.00' : price(r.price)}
                  {r.status === 'done' && !big(r.discount_share).eq(0) && ` · 惠 ${money(r.discount_share)}`}
                </span>
                <span className={ptsClass(r.points)}>积分 {ptsText(r.points)}</span>
              </div>
              {showCost && r.status === 'done' && r.cost !== undefined && (
                <div className="line soft">
                  <small>{isSale ? '成本' : '冲回成本'} ¥{money(r.cost)}</small>
                  <small className={signedClass(r.profit)}>{isSale ? '毛利' : '毛利影响'} ¥{money(r.profit)}</small>
                </div>
              )}
              {(r.note || r.doc_note) && (
                <div className="sub" style={{ marginTop: 3, overflowWrap: 'anywhere' }}>
                  {[r.note ? `行：${r.note}` : '', r.doc_note ? `单据：${r.doc_note}` : ''].filter(Boolean).join(' · ')}
                </div>
              )}
              {r.product_note && (
                <div className="sub" style={{ marginTop: 2, overflowWrap: 'anywhere' }}>
                  档案：{r.product_note}
                </div>
              )}
              <div className="line mute" style={{ marginTop: 3 }}>
                <small className="ell">{r.no} · {r.party_name ?? '散客'} · {r.maker_name}</small>
                <span className="row">
                  <small>{day(r.date)}</small>
                  {canRet && r.refundable && <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.doc))}>退货</button>}
                </span>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="line"><b className="ell">{r.party_name ?? '散客'}</b><span className="amount">¥{money(r.paid)}</span></div>
            <div className="line soft">
              <span className="ell">{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>
              <span className="row">
                {r.paid_fund_name && <Badge>{r.paid_fund_name}</Badge>}
                {!big(r.points).eq(0) && <Badge tone={big(r.points).lt(0) ? 'bad' : 'ok'}>{ptsText(r.points)}分</Badge>}
              </span>
            </div>
            {showCost && r.status === 'done' && r.cost !== undefined && (
              <div className="line soft">
                <small>{isSale ? '成本' : '冲回成本'} ¥{money(r.cost)}</small>
                <small className={signedClass(r.profit)}>{isSale ? '毛利' : '毛利影响'} ¥{money(r.profit)}</small>
              </div>
            )}
            {r.note && <div className="line mute"><small className="ell">{r.note}</small></div>}
            <div className="line mute">
              <small>{r.no} · {day(r.date)} {r.warehouse_name} · {r.maker_name}</small>
              <span className="row">
                {canRet && r.refundable && <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.id))}>退货</button>}
                {isSale && r.status === 'done' && !r.refundable && <Badge tone="mute">已退完</Badge>}
              </span>
            </div>
          </>
        )}
      />

      {open && <TicketDetail id={open.id} points={open.points} onClose={() => setOpen(null)} onReturn={canRet ? onReturn : undefined} />}
    </div>
  )
}
