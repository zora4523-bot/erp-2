import { Link } from 'react-router'
import { useGet, type Row } from '../api'
import { big, money, qty } from '../format'
import { useMe } from '../session'
import { Badge, Combo, Empty, List, Page, Pick, Range, Search, useFilters, type Column } from '../ui'
import './reports.css'

type Side = 'sales' | 'purchases'
type Group = 'product' | 'party' | 'detail'

function StatusBadge({ r, sale }: { r: Row; sale: boolean }) {
  if (r.closed) return <Badge>已终止</Badge>
  if (big(r.open_qty).eq(0)) return <Badge tone="ok">已完成</Badge>
  if (big(r.done_qty).gt(0)) return <Badge tone="warn">部分完成</Badge>
  return <Badge tone="main">{sale ? '待交' : '待收'}</Badge>
}

function QtyMoney({ q, amt, unit = '', strong = false, muteZero = false }: { q: string; amt: string; unit?: string; strong?: boolean; muteZero?: boolean }) {
  const zero = big(q).eq(0) && big(amt).eq(0)
  if (muteZero && zero) return <span className="mute">—</span>
  return (
    <>
      <span className={strong && big(q).gt(0) ? 'strong' : zero ? 'mute' : ''}>{qty(q)}{unit ? ` ${unit}` : ''}</span>
      <span className="sub">{money(amt)}</span>
    </>
  )
}

export default function OrderReport() {
  const { today, cost, can } = useMe()
  const canReport = can('report.view')
  const canSales = canReport && can('sale.view')
  const canPurchases = canReport && can('buy.view') && cost
  const canStock = can('stock.view')
  const allowed = canSales || canPurchases
  const defaultSide: Side = canSales ? 'sales' : 'purchases'

  const [f, set, page] = useFilters({
    side: defaultSide,
    group: 'product',
    since: today.slice(0, 8) + '01',
    until: today,
    warehouse: '',
    party: '',
    party_name: '',
    product: '',
    product_name: '',
    q: '',
    open_only: '',
  })

  const side: Side = f.side === 'purchases' && canPurchases ? 'purchases' : f.side === 'sales' && canSales ? 'sales' : defaultSide
  const group: Group = f.group === 'party' || f.group === 'detail' ? f.group : 'product'
  const sale = side === 'sales'
  const openOnly = f.open_only === 'true'
  const doneLabel = sale ? '已交' : '已收'
  const openLabel = sale ? '待交' : '待收'
  const partyLabel = sale ? '客户' : '供应商'

  const data = useGet(
    allowed ? '/reports/orders' : null,
    {
      side,
      group,
      since: f.since || undefined,
      until: f.until || undefined,
      warehouse: f.warehouse || undefined,
      party: f.party || undefined,
      product: f.product || undefined,
      q: f.q || undefined,
      open_only: openOnly ? 'true' : undefined,
      page,
      size: 50,
    },
    { keep: false },
  )
  const homes = useGet(allowed ? '/warehouses' : null)
  const d = data.data
  const showStock = canStock && (!d || d.stock !== undefined)
  const hasClosed = !!d && (big(d.closed_qty).gt(0) || big(d.closed_amount).gt(0))

  if (!allowed) {
    return (
      <Page title="订单履约统计">
        <Empty text="你没有查看销售或进货订单报表的权限" />
      </Page>
    )
  }

  const switchSide = (next: Side) => {
    if (next !== side) set({ side: next, party: '', party_name: '' })
  }

  const groups: [Group, string][] = [
    ['product', '按商品'],
    ['party', `按${partyLabel}`],
    ['detail', '按单行明细'],
  ]

  const stockCell = (r: Row, withUnit: boolean) => {
    const short = sale && group !== 'party' && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
    return <span className={short ? 'strong bad-text' : ''}>{qty(r.stock)}{withUnit ? ` ${r.unit}` : ''}</span>
  }

  const columns: Column[] = group === 'product'
    ? [
        { title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> },
        { title: '单数', num: true, show: (r) => r.docs },
        { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} unit={r.unit} /> },
        { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} unit={r.unit} /> },
        { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} unit={r.unit} strong /> },
        { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} unit={r.unit} muteZero /> },
        { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, true) },
      ]
    : group === 'party'
      ? [
          { title: partyLabel, show: (r) => <>{r.name}<span className="sub">{r.docs} 张单 · {r.products} 种商品</span></> },
          { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} /> },
          { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} /> },
          { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} strong /> },
          { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} muteZero /> },
          { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, false) },
        ]
      : [
          { title: '订单', show: (r) => <><Link to={`/doc/${r.doc}`}>{r.no}</Link><span className="sub">{r.date} · {r.warehouse_name}</span></> },
          { title: partyLabel, show: (r) => r.party_name },
          { title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> },
          { title: '状态', show: (r) => <StatusBadge r={r} sale={sale} /> },
          { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} unit={r.unit} /> },
          { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} unit={r.unit} /> },
          { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} unit={r.unit} strong /> },
          { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} unit={r.unit} muteZero /> },
          { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, true) },
        ]

  const renderCard = (r: Row) => {
    if (group === 'product') {
      const short = sale && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
      return (
        <>
          <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {qty(r.open_qty)}{r.unit}</span></div>
          <div className="line soft">
            <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
            <small>{money(r.open_amount)}</small>
          </div>
          <div className="line mute">
            <small className="ell">{[r.spec, `${r.docs} 张单`, `原订 ${money(r.order_amount)}`].filter(Boolean).join(' · ')}</small>
            {showStock && <small className={short ? 'bad-text' : ''}>现存 {qty(r.stock)}{r.unit}</small>}
          </div>
        </>
      )
    }
    if (group === 'party') {
      return (
        <>
          <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {money(r.open_amount)}</span></div>
          <div className="line soft">
            <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)} · {openLabel} {qty(r.open_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
            {showStock && <small>现存 {qty(r.stock)}</small>}
          </div>
          <div className="line mute">
            <small>{r.docs} 张单 · {r.products} 种商品</small>
            <small>原订 {money(r.order_amount)}</small>
          </div>
        </>
      )
    }
    const short = sale && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
    return (
      <>
        <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {qty(r.open_qty)}{r.unit}</span></div>
        <div className="line soft">
          <small className="ell">{r.party_name} · {r.no}</small>
          <StatusBadge r={r} sale={sale} />
        </div>
        <div className="line soft">
          <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
          <small>{money(r.open_amount)}</small>
        </div>
        <div className="line mute">
          <small>{r.date} · {r.warehouse_name}</small>
          {showStock && <small className={short ? 'bad-text' : ''}>现存 {qty(r.stock)}{r.unit}</small>}
        </div>
      </>
    )
  }

  const title = canSales && canPurchases ? '订单履约统计' : sale ? '销售订单履约' : '进货订单履约'

  return (
    <Page
      title={title}
      actions={canSales && canPurchases && (
        <div className="chips" role="tablist" aria-label="订单方向">
          <button type="button" role="tab" aria-selected={sale} className={`chip ${sale ? 'on' : ''}`} onClick={() => switchSide('sales')}>销售待交</button>
          <button type="button" role="tab" aria-selected={!sale} className={`chip ${!sale ? 'on' : ''}`} onClick={() => switchSide('purchases')}>进货待收</button>
        </div>
      )}
    >
      <div className="filters card report-period" style={{ marginBottom: 16 }}>
        <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
        <Pick aria-label="汇总方式" value={group} onChange={(next) => set({ group: next })} options={groups} />
        <div className="chips">
          <button type="button" className={`chip ${!openOnly ? 'on' : ''}`} onClick={() => set({ open_only: '' })}>全部订单</button>
          <button type="button" className={`chip ${openOnly ? 'on' : ''}`} onClick={() => set({ open_only: 'true' })}>仅{openLabel}</button>
        </div>
        {(homes.data?.rows.length ?? 0) > 1 && (
          <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />
        )}
        <Combo
          text={f.party_name}
          placeholder={`全部${partyLabel}`}
          load={(q, more) => ['/parties', { kind: sale ? 'customer' : 'supplier', q, size: more.size }]}
          show={(r) => r.name}
          onPick={(r) => set({ party: String(r.id), party_name: r.name })}
          onClear={() => set({ party: '', party_name: '' })}
        />
        <Combo
          text={f.product_name}
          placeholder="全部商品"
          load={(q, more) => ['/products', { q, size: more.size }]}
          show={(r) => <span>{r.name} <small className="mute">{r.spec}</small></span>}
          onPick={(r) => set({ product: String(r.id), product_name: r.name })}
          onClear={() => set({ product: '', product_name: '' })}
        />
        <Search value={f.q} onChange={(q) => set({ q })} placeholder={`搜单号、商品、${partyLabel}、备注`} />
      </div>

      {d && d.count > 0 && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <div className="stat">
            <span>原订金额</span>
            <b>{money(d.order_amount)}</b>
            <small>原订 {qty(d.order_qty)} · {d.docs} 张单</small>
          </div>
          <div className="stat">
            <span>{doneLabel}金额</span>
            <b>{money(d.done_amount)}</b>
            <small>{doneLabel} {qty(d.done_qty)}</small>
          </div>
          <div className="stat">
            <span>{openLabel}金额</span>
            <b className={big(d.open_amount).gt(0) ? '' : 'mute'}>{money(d.open_amount)}</b>
            <small>{openLabel} {qty(d.open_qty)}</small>
          </div>
          {!openOnly && hasClosed && (
            <div className="stat">
              <span>终止金额</span>
              <b>{money(d.closed_amount)}</b>
              <small>终止 {qty(d.closed_qty)}</small>
            </div>
          )}
          {showStock && (
            <div className="stat">
              <span>当前库存</span>
              <b>{qty(d.stock)}</b>
              <small>当前授权库存 · 去重汇总</small>
            </div>
          )}
        </div>
      )}

      <div className="card">
        {d && d.count > 0 && (
          <div className="sums">
            <span>共 <b>{d.count}</b> 条</span>
            <span>按订单日期统计（基本单位），不含草稿和作废</span>
            {showStock && <span>当前库存按授权仓库统计，总计按商品去重</span>}
          </div>
        )}
        <List
          data={data}
          columns={columns}
          dense
          onPage={(n) => set({ page: String(n) })}
          to={group === 'detail' ? (r) => `/doc/${r.doc}` : undefined}
          onRow={
            group === 'product'
              ? (r) => set({ group: 'detail', product: String(r.product), product_name: r.name })
              : group === 'party'
                ? (r) => set({ group: 'detail', party: String(r.party), party_name: r.name })
                : undefined
          }
          empty={openOnly ? `这段时间没有${openLabel}订单` : '这段时间没有已审核订单'}
          card={renderCard}
        />
      </div>
    </Page>
  )
}
