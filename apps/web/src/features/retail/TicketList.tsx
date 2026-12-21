import { RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { useGet, type Row } from '../../api'
import { big, day, money, price, qty } from '../../format'
import { STATUS } from '../../kinds'
import { useMe } from '../../session'
import { Badge, List, Pick, Range, Search, type Column } from '../../ui'
import { canApproveSale } from './model'
import { TicketDetail } from './TicketDetail'

type Props = {
  kind: 'sale' | 'sale_return'
  onReturn?: (docId: number) => void
  pickMode?: boolean
}

export function TicketList({ kind, onReturn, pickMode }: Props) {
  const me = useMe()
  const [detail, setDetail] = useState(false)
  const [q, setQ] = useState('')
  const [warehouse, setWarehouse] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [status, setStatus] = useState<'' | 'void'>('')
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<{ id: number; points?: string } | null>(null)

  const isSale = kind === 'sale'
  const showDetail = !pickMode && detail
  const homes = useGet('/warehouses')
  const whRows: Row[] = (homes.data?.rows ?? []).filter((w: Row) => w.active && (!me.company.warehouses || me.company.warehouses.includes(w.id)))

  const data = useGet('/retail/tickets', {
    kind,
    detail: showDetail ? 'true' : 'false',
    q,
    warehouse: warehouse || undefined,
    since: since || undefined,
    until: until || undefined,
    status: pickMode ? '' : status || undefined,
    page,
    size: 20,
  }, { keep: false })

  const d = data.data
  const canRet = isSale && !!onReturn && canApproveSale(me, 'sale_return')
  const reset = (fn: () => void) => { fn(); setPage(1) }

  const ptsText = (v: string) => (big(v).gt(0) ? `+${qty(v)}` : qty(v))
  const ptsClass = (v: string) => (big(v).lt(0) ? 'bad-text' : big(v).gt(0) ? 'ok-text' : 'mute')

  const ticketCols: Column[] = [
    { title: '小票号', show: (r) => <><span className="strong">{r.no}</span><span className="sub">{r.date}{r.src_no ? ` · 原单 ${r.src_no}` : ''}</span></> },
    { title: '客户', show: (r) => <>{r.party_name ?? '散客'}{r.walkin && <span className="sub">散客</span>}</> },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '商品', show: (r) => <><span>{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>{r.note && <span className="sub">{r.note}</span>}</> },
    { title: '数量', num: true, show: (r) => <>{qty(r.qty)}{isSale && r.status === 'done' && big(r.returned_qty).gt(0) && <span className="sub">剩 {qty(r.left_qty)}</span>}</> },
    { title: isSale ? '实收' : '实退', num: true, show: (r) => <><span className="strong">{money(r.paid)}</span>{r.paid_fund_name && <span className="sub">{r.paid_fund_name}</span>}</> },
    { title: '积分', num: true, show: (r) => <span className={ptsClass(r.points)}>{ptsText(r.points)}</span> },
    { title: '收银员', show: (r) => r.maker_name },
    {
      title: '操作',
      hide: !canRet && status !== 'void',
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
    { title: '小票号', show: (r) => <><span className="strong">{r.no}</span><span className="sub">{r.date}</span></> },
    { title: '商品', show: (r) => <>{r.name}{r.gift && <> <Badge tone="main">赠</Badge></>}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> },
    { title: '客户 / 仓库', show: (r) => <>{r.party_name ?? '散客'}<span className="sub">{r.warehouse_name}</span></> },
    { title: '数量', num: true, show: (r) => <>{qty(r.qty)} {r.unit}{isSale && r.status === 'done' && big(r.done).gt(0) && <span className="sub">剩 {qty(r.left_qty)} {r.base_unit}</span>}</> },
    { title: '单价', num: true, show: (r) => (r.gift ? '0.00' : price(r.price)) },
    { title: isSale ? '实收额' : '实退额', num: true, show: (r) => <span className="strong">{money(r.net)}</span> },
    { title: '积分', num: true, show: (r) => <span className={ptsClass(r.points)}>{ptsText(r.points)}</span> },
    {
      title: '操作',
      hide: !canRet,
      show: (r) => (r.refundable ? (
        <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.doc))}>
          <RotateCcw size={13} />退货
        </button>
      ) : <Badge tone="mute">{r.status === 'void' ? '已作废' : '已退完'}</Badge>),
    },
  ]

  return (
    <div className="card">
      <div className="filters retail-filters">
        {!pickMode && (
          <div className="chips">
            <button type="button" className={`chip ${!showDetail ? 'on' : ''}`} onClick={() => reset(() => setDetail(false))}>按小票</button>
            <button type="button" className={`chip ${showDetail ? 'on' : ''}`} onClick={() => reset(() => setDetail(true))}>按商品明细</button>
          </div>
        )}
        <Search value={q} onChange={(v) => reset(() => setQ(v))} placeholder="搜单号、客户、商品或条码" />
        <Range since={since} until={until} today={me.today} onChange={(s, u) => reset(() => (setSince(s), setUntil(u)))} />
        {whRows.length > 1 && (
          <Pick aria-label="仓库" value={warehouse} onChange={(v) => reset(() => setWarehouse(v))} empty="全部仓库" options={whRows.map((w) => [w.id, w.name])} />
        )}
        {!pickMode && (
          <div className="chips">
            <button type="button" className={`chip ${status === '' ? 'on' : ''}`} onClick={() => reset(() => setStatus(''))}>有效</button>
            <button type="button" className={`chip ${status === 'void' ? 'on' : ''}`} onClick={() => reset(() => setStatus('void'))}>已作废</button>
          </div>
        )}
      </div>

      {d && d.count > 0 && (
        <div className="sums">
          <span>共 <b>{d.tickets}</b> 张{showDetail && <>（<b>{d.count}</b> 条明细）</>}</span>
          <span>数量 <b>{qty(d.qty)}</b></span>
          <span>{isSale ? '实收' : '实退'} <b>¥{money(d.amount)}</b></span>
          <span>积分 <b className={ptsClass(d.points)}>{ptsText(d.points)}</b></span>
        </div>
      )}

      <List
        data={data}
        columns={showDetail ? detailCols : ticketCols}
        onRow={(r) => (pickMode && canRet && r.refundable ? onReturn!(r.id) : setOpen({ id: showDetail ? r.doc : r.id, points: showDetail ? undefined : r.points }))}
        onPage={setPage}
        empty={q || since || warehouse || status ? '没有符合条件的零售记录' : isSale ? '还没有零售小票' : '还没有零售退货记录'}
        card={(r) => showDetail ? (
          <>
            <div className="line"><b className="ell">{r.name}</b><span className="amount">¥{money(r.net)}</span></div>
            <div className="line soft">
              <span>{qty(r.qty)} {r.unit} × {r.gift ? '0.00' : price(r.price)}</span>
              <span className={ptsClass(r.points)}>积分 {ptsText(r.points)}</span>
            </div>
            <div className="line mute">
              <small>{r.no} · {r.party_name ?? '散客'}</small>
              <span className="row">
                <small>{day(r.date)}</small>
                {canRet && r.refundable && <button type="button" className="btn tiny" onClick={(e) => (e.stopPropagation(), onReturn!(r.doc))}>退货</button>}
              </span>
            </div>
          </>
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
            <div className="line mute">
              <small>{r.no} · {day(r.date)} {r.warehouse_name}</small>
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
