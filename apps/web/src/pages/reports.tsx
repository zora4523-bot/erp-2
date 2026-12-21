import { ChevronRight, Download } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { download, useGet, type Row } from '../api'
import { SalesAnalysis, SalesViewSwitch } from '../features/sales-analysis'
import SalesActivity from '../features/sales-activity'
import './reports.css'
import { big, money, qty } from '../format'
import { useMe } from '../session'
import { Combo, Empty, List, Loading, Page, Pick, Range, Search, useFilters, useNarrow, useSubmit, type Column } from '../ui'

const GROUPS: [string, string][] = [['product', '按商品'], ['party', '按客户'], ['salesman', '按业务员'], ['day', '按天'], ['month', '按月'], ['category', '按分类'], ['brand', '按品牌'], ['warehouse', '按仓库']]

const Rate = ({ r }: { r: Row }) => <>{big(r.amount).gt(0) ? `${big(r.profit).div(r.amount).times(100).toFixed(1)}%` : ''}</>

export function Trade({ side }: { side: 'sales' | 'purchases' }) {
  const sale = side === 'sales', { today, cost } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({ group: 'product', since: today.slice(0, 8) + '01', until: today, q: '', party: '', party_name: '', warehouse: '', category: '', sort: 'amount', view: 'table' }), { party_name, view, ...params } = f
  const chart = sale && view === 'chart'
  const ask = { ...params, since: f.since || '2000-01-01', until: f.until || today }
  const data = useGet(chart ? null : `/reports/${side}`, { ...ask, page, size: 50 }, { keep: !sale })
  const homes = useGet('/warehouses'), groups = useGet('/categories'), d = data.data
  const [save, busy] = useSubmit(() => download('/export/sales', chart ? { ...ask, group: 'day' } : ask))
  const switchView = (next: 'chart' | 'table') => {
    if ((next === 'chart') !== chart) set({ view: next, group: 'day', sort: 'amount' })
  }
  const list = GROUPS.filter(([g]) => sale || g !== 'salesman').map(([g, t]) => [g, g === 'party' && !sale ? '按供应商' : t] as [string, string]), what = list.find(([g]) => g === f.group)?.[1].slice(1) ?? '商品'
  const profit = sale && cost, item = f.group === 'product'
  const columns: Column[] = [
    { title: what === '天' ? '日期' : what === '月' ? '月份' : what, show: (r) => <>{r.name}{r.spec && <span className="sub">{r.spec}</span>}</> }, { title: '单数', num: true, show: (r) => r.docs }, { title: '数量', num: true, show: (r) => `${qty(r.qty)}${r.unit}` },
    { title: sale ? '销售额' : '进货额', num: true, show: (r) => <span className="strong">{money(r.amount)}</span> }, { title: '其中退货', num: true, show: (r) => (big(r.returned).gt(0) ? money(r.returned) : '') },
    { title: '成本', num: true, hide: !profit, show: (r) => money(r.cost) },
    { title: '其中单据支出', num: true, hide: !profit || d?.expense == null, show: (r) => r.expense == null ? '—' : money(r.expense) }, { title: '毛利', num: true, hide: !profit, show: (r) => <span className={big(r.profit).lt(0) ? 'bad-text' : ''}>{money(r.profit)}</span> }, { title: '毛利率', num: true, hide: !profit, show: (r) => <Rate r={r} /> }]
  return (
    <Page title={sale ? '销售统计' : '进货统计'} actions={sale && <>
      <SalesViewSwitch view={chart ? 'chart' : 'table'} onChange={switchView} />
      <button className="btn" aria-label="导出" disabled={busy} onClick={() => save()}><Download size={16} />{!small && '导出'}</button>
    </>}>
      <div className={sale ? 'filters card report-period' : 'filters card'} style={{ marginBottom: 16 }}>
        <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
        <Pick aria-label="怎么汇总" value={chart ? 'day' : f.group} onChange={(group) => set({ group, ...(chart && group !== 'day' ? { view: 'table' } : {}) })} options={list} />
        <Combo text={party_name} placeholder={sale ? '全部客户' : '全部供应商'} load={(q, more) => ['/parties', { kind: sale ? 'customer' : 'supplier', q, size: more.size }]} show={(r) => r.name} onPick={(r) => set({ party: String(r.id), party_name: r.name })} onClear={() => set({ party: '', party_name: '' })} />
        {(homes.data?.rows.length ?? 0) > 1 && <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />}
        {(groups.data?.rows.length ?? 0) > 0 && <Pick aria-label="分类" value={f.category} empty="全部分类" onChange={(category) => set({ category })} options={groups.data.rows.map((c: Row) => [c.id, c.name])} />}
        <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜商品或往来单位" />
      </div>
      {chart ? (
        <SalesAnalysis
          filters={{ since: ask.since, until: ask.until, q: ask.q, party: ask.party, warehouse: ask.warehouse, category: ask.category }}
          onSwitchToTable={() => switchView('table')}
        />
      ) : (
        <>
          {d && d.count > 0 && <div className="stats" style={{ marginBottom: 16 }}>
            <div className="stat"><span>{sale ? '销售额' : '进货额'}</span><b>{money(d.amount)}</b>{big(d.returned).gt(0) && <small>已减去退货 {money(d.returned)}</small>}</div><div className="stat"><span>数量</span><b>{qty(d.qty)}</b></div>
            {profit && <><div className="stat"><span>成本</span><b>{money(d.cost)}</b>{d.expense != null && <small>其中单据支出 {money(d.expense)}</small>}</div><div className="stat"><span>毛利</span><b className={big(d.profit).lt(0) ? 'bad-text' : ''}>{money(d.profit)}</b><small>毛利率 <Rate r={d} /></small></div></>}</div>}
          <div className="card">
            {!['day', 'month'].includes(f.group) && d?.count > 1 && <div className="filters"><div className="chips">{[['amount', sale ? '按销售额排' : '按进货额排'], ['qty', '按数量排'], ...(profit ? [['profit', '按毛利排']] : [])].map(([v, t]) => <button key={v} className={`chip ${f.sort === v ? 'on' : ''}`} onClick={() => set({ sort: v })}>{t}</button>)}</div></div>}
            <List data={data} columns={columns} dense onPage={(n) => set({ page: String(n) })} empty="这段时间没有数据"
              card={(r) => <><div className="line"><b className="ell">{r.name}</b><span className="amount">{money(r.amount)}</span></div><div className="line soft"><small>{item ? r.spec : `${r.docs} 张单`}　{qty(r.qty)}{r.unit}</small>{profit && <small>毛利 {money(r.profit)}</small>}</div>
                {sale && <div className="line soft"><small>退货 {money(r.returned)}</small>{profit && <small>成本 {money(r.cost)}　毛利率 <Rate r={r} /></small>}</div>}
                {profit && r.expense != null && <small className="sub">其中单据支出 {money(r.expense)}</small>}</>} />
          </div>
        </>
      )}
      {sale && (chart || f.group === 'day') && <SalesActivity params={ask} />}
    </Page>
  )
}

const ProfitSources = lazy(() => import('../features/profit-sources'))

const SOURCE_PERMISSIONS = {
  sale: ['sale.view'], sale_return: ['sale.view'], cost: ['sale.view'],
  income: ['cash.view'], expense: ['cash.view'], receive_discount: ['cash.view'], pay_discount: ['cash.view'],
  purchase_difference: ['buy.view'], counted: ['stock.view'], stock_out: ['stock.view'], stock_in: ['stock.view'],
  fix: ['stock.view', 'sale.view', 'buy.view'],
}
type SourcePart = keyof typeof SOURCE_PERMISSIONS
type SelectedSource = { part: SourcePart; title: string; amount: string; item?: string; since: string; until: string; company: number }

/** 经营利润：一步一步算给老板看 */
export function Profit() {
  const { today, company, cost, own, can } = useMe(), small = useNarrow(), [f, set] = useFilters({ since: today.slice(0, 8) + '01', until: today })
  const ask = { since: f.since || '2000-01-01', until: f.until || today }
  const { data: d, error } = useGet<Row>('/reports/profit', ask, { keep: false })
  const [save, busy] = useSubmit(() => download('/export/profit', ask))
  const [all, setAll] = useState(false)
  const [source, select] = useState<SelectedSource | null>(null)
  const allowed = (part: SourcePart) =>
    cost && !own && company.warehouses === null && can('report.view') && SOURCE_PERMISSIONS[part].every(can)
  if (error) return <Empty text={error.message} />
  const current = source && d
    ? source.item
      ? d.items.find((i: Row) => i.type === source.part && i.name === source.item)?.amount ?? '0'
      : d[source.part]
    : undefined
  const line = (part: SourcePart, title: string, amount: string, subtract = false, sub = false, item?: string) => {
    if (sub && big(amount).eq(0) && !all) return null
    const value = money(subtract ? big(amount).times(-1).toString() : amount)
    return <div className={sub ? 'sum-line sub-line' : 'sum-line'} key={part + ':' + (item ?? '')}>
      {allowed(part)
        ? <button type="button" className="link profit-source-link" aria-label={'查看' + title + '来源'}
            onClick={() => select({ part, title, amount, item, ...ask, company: company.id })}>
            {title}<ChevronRight aria-hidden="true" size={14} />
          </button>
        : <span>{title}</span>}
      <span className="n">{value}</span>
    </div>
  }
  return (
    <Page title="经营利润" actions={<button className="btn" aria-label="导出" disabled={busy || !d} onClick={() => save()}><Download size={16} />{!small && '导出'}</button>}>
      <div className="filters card report-period" style={{ marginBottom: 16 }}><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /></div>
      {!d ? <Loading /> : <div className="card pl">
        {line('sale', '销售额', d.sale)}
        {line('sale_return', '销售退货', d.sale_return, true)}
        {line('cost', '卖出商品的成本', d.cost, true)}
        <div className="sum-line total"><span>毛利</span><span className="n">{money(d.gross)}</span></div>
        {line('income', '其他收入', d.income)}
        {d.items.filter((i: Row) => i.type === 'income').map((i: Row) => line('income', i.name, i.amount, false, true, i.name))}
        {line('expense', '费用支出', d.expense, true)}
        {d.items.filter((i: Row) => i.type === 'expense').map((i: Row) => line('expense', i.name, i.amount, true, true, i.name))}
        {d.purchase_difference != null && line('purchase_difference', '进货退货差额', d.purchase_difference, true, true)}
        {line('receive_discount', '收款时少收的优惠', d.receive_discount, true, true)}
        {line('pay_discount', '付款时供应商给的优惠', d.pay_discount, false, true)}
        {line('counted', '盘点盈亏', d.counted, false, true)}
        {line('stock_out', '报损、赠送、自用等出库', d.stock_out, true, true)}
        {line('stock_in', '其他入库', d.stock_in, false, true)}
        {line('fix', '成本尾差', d.fix, false, true)}
        <div className="sum-line total"><span>利润</span><b className={`n ${big(d.net).lt(0) ? 'bad-text' : ''}`} style={{ fontSize: 22 }}>{money(d.net)}</b></div>
        <p className="mute" style={{ marginTop: 12 }}>按单据日期算，货款收没收到都算进来。{!all && <button className="link" onClick={() => setAll(true)}>显示金额为 0 的项目</button>}</p>
      </div>}
      {source && source.company === company.id && allowed(source.part) && source.since === ask.since && source.until === ask.until && (
        <Suspense fallback={<Loading />}>
          <ProfitSources {...source} amount={current ?? source.amount} onClose={() => select(null)} />
        </Suspense>
      )}
    </Page>
  )
}

export function Flow() {
  const { today } = useMe(), [f, set, page] = useFilters({ since: today.slice(0, 8) + '01', until: today, q: '', warehouse: '' }), homes = useGet('/warehouses')
  const data = useGet('/reports/flow', { ...f, since: f.since || '2000-01-01', until: f.until || today, page, size: 50 })
  return (
    <Page title="收发存">
      <div className="card">
        <div className="filters"><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />{(homes.data?.rows.length ?? 0) > 1 && <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />}<Search value={f.q} onChange={(q) => set({ q })} placeholder="搜商品" /></div>
        <List data={data} dense onPage={(n) => set({ page: String(n) })} empty="这段时间没有出入库" to={(r) => `/stock/moves?product=${r.id}&name=${encodeURIComponent(r.name)}&since=${f.since}&until=${f.until}`}
          columns={[{ title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> }, { title: '单位', show: (r) => r.unit }, { title: '期初', num: true, show: (r) => qty(r.start) }, { title: '进货', num: true, show: (r) => qty(r.bought) }, { title: '销售', num: true, show: (r) => qty(r.sold) }, { title: '其他进出', num: true, show: (r) => qty(r.other) }, { title: '期末', num: true, show: (r) => <span className="strong">{qty(r.left)}</span> }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b><span className="n strong">剩 {qty(r.left)}{r.unit}</span></div><div className="line soft"><small>期初 {qty(r.start)}　进 {qty(r.bought)}　销 {qty(r.sold)}</small><small>其他 {qty(r.other)}</small></div></>} />
      </div>
    </Page>
  )
}
