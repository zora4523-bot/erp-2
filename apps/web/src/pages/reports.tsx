import { ChevronRight, Download } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { Link } from 'react-router'
import { download, useGet, type Params, type Row } from '../api'
import { SalesAnalysis, SalesViewSwitch } from '../features/sales-analysis'
import SalesActivity from '../features/sales-activity'
import './reports.css'
import { usePeople } from '../directory'
import { big, money, qty } from '../format'
import { useMe } from '../session'
import { Combo, Empty, List, Loading, Page, Pick, Range, Search, Sheet, useFilters, useNarrow, useSubmit, type Column } from '../ui'

const GROUPS: [string, string][] = [
  ['product', '按商品'], ['doc','按单据'], ['party','按客户'], ['party_group','按客户分类'], ['business','按业务类型'],
  ['salesman', '按业务员'], ['employee','按职员'], ['day', '按天'], ['month', '按月'], ['category', '按分类'],
  ['brand', '按品牌'], ['attribute','按属性'], ['warehouse', '按仓库'], ['bundle','按套餐'],
]
type Side = 'sales' | 'purchases'
const rate = (r: Row, key: string) => big(r[key === 'return_rate' ? 'original_qty' : 'amount']).eq(0) ? '—' : qty(r[key]) + '%'
function attrs(v?: string) {
  if (!v) return ''
  return Object.entries(JSON.parse(v)).map(([name, value]) => name + ' ' + value).join(' · ')
}
function heading(r: Row, group: string) {
  if (group === 'attribute') return attrs(r.key) || '无属性'
  return r.name
}
function subtitle(r: Row) {
  const type = r.date && (r.doc_type?.endsWith('return') ? '退货' : r.price_level === 'retail' ? '零售' : '')
  return [r.spec, r.brand, attrs(r.attributes), r.location && '货位 ' + r.location, r.code, r.date, type].filter(Boolean).join(' · ')
}
function figures(r: Row, sale: boolean) {
  const fields = [
    ['数量',qty(r.qty) + (r.unit || '')], ['副数量',qty(r.secondary) + (r.secondary_unit || '')],
    ['正单数量',qty(r.original_qty)], ['退货数量',qty(r.return_qty)], ['退货率',rate(r,'return_rate')],
    ['赠品净数量',qty(r.gift_qty)], ['正单均价',big(r.original_qty).eq(0) ? '—' : qty(r.avg_price)],
    [sale ? '净销售额' : '进货额（不含支出）',money(r.amount)], ['已减退货',money(r.returned)],
    ['优惠减附加费',money(r.adjustment)], ['其中税额',money(r.tax)], ['未税金额',money(r.untaxed)],
    [sale ? '随单实收' : '随单实付',money(r.paid)], ['已结金额',money(r.settled)], ['未结金额',money(r.outstanding)],
  ]
  if (r.cost != null) fields.push(['单据支出',money(r.expense)], [sale ? '含支出成本' : '含支出进货成本',money(r.cost)])
  if (r.profit != null) fields.push(['分摊前成本',money(r.inventory_cost)], ['分摊前毛利',money(r.before_expense)],
    ['分摊前毛利率',rate(r,'before_margin')], ['分摊后毛利',money(r.profit)], ['毛利率',rate(r,'margin')])
  if (r.net_profit != null) fields.push(['已核销收款优惠',money(r.receipt_discount)], ['单据净利润',money(r.net_profit)])
  if (r.transactions != null) fields.unshift(['正单 / 总笔数',r.docs + ' / ' + r.transactions])
  return fields
}

function ReportDetail({ r, side, params, close }: { r: Row; side: Side; params: Params; close: () => void }) {
  const { can } = useMe(), sale = side === 'sales', within = String(params.group)
  const [by, show] = useState(within === 'product' ? 'warehouse' : within === 'doc' ? 'product' : 'doc')
  const [page, go] = useState(1), [detail, expand] = useState<Row>()
  const data = useGet('/reports/' + side, { ...params, within, bucket:r.key, group:by, page, size:20 }, { keep:false })
  const link = (row: Row) => can(sale ? 'sale.view' : 'buy.view') && <Link className="link" to={'/doc/' + row.key}>查看原单</Link>
  const info = (row: Row) => <dl className="facts">
    {subtitle(row) && <div className="wide"><dt>明细</dt><dd>{subtitle(row)}</dd></div>}
    {figures(row,sale).map(([k, value]) => <div key={k}><dt>{k}</dt><dd className="n">{value}</dd></div>)}
  </dl>
  return <Sheet title={heading(r,within)} wide onClose={close}>
    {within === 'doc' && link(r)}
    {info(r)}
    {r.net_profit != null && <p className="soft">单据净利润已从分摊后毛利扣除本单分得的收款优惠。未核销的优惠和经营杂项请到经营利润表核对。</p>}
    <div className="chips" style={{ marginBlock:16 }}>
      {[['warehouse','仓库分布'],['doc','单据明细'],['product','单品明细'],['bundle','套餐明细']].filter(([k]) => k !== within && (sale || k !== 'bundle')).map(([k,text]) =>
        <button key={k} className={'chip ' + (by === k ? 'on' : '')} onClick={() => { show(k); go(1) }}>{text}</button>)}
    </div>
    <List data={data} empty="没有符合条件的明细" onRow={expand} dense onPage={go}
      columns={[{ title:'明细', show:(x) => <>{x.name}<small className="sub">{subtitle(x)}</small></> },
        { title:'净数量',num:true, show:(x) => qty(x.qty) + x.unit }, { title:'均价',num:true,show:(x) => big(x.original_qty).eq(0) ? '—' : qty(x.avg_price) },
        { title:'金额',num:true,show:(x) => money(x.amount) },{ title:'税额',num:true,show:(x) => money(x.tax) },
        { title:'毛利',num:true,hide:r.profit == null,show:(x) => money(x.profit) }]}
      card={(x) => <><div className="line"><b className="ell">{x.name}</b><span className="amount">{money(x.amount)}</span></div>
        <small className="sub">{subtitle(x)}</small>
        <div className="line soft"><span>数量 {qty(x.qty)}{x.unit}　均价 {big(x.original_qty).eq(0) ? '—' : qty(x.avg_price)}</span><span>税额 {money(x.tax)}</span></div></>} />
    {detail && <Sheet title={detail.name} onClose={() => expand(undefined)}>{by === 'doc' && link(detail)}{info(detail)}</Sheet>}
  </Sheet>
}

export function Trade({ side }: { side: Side }) {
  const sale = side === 'sales', { today, cost } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({ group:'product', since:today.slice(0, 8) + '01', until:today, q:'', party:'', party_name:'', warehouse:'', category:'', sort:'amount',
    brand:'', attribute:'', gift:'', employee:'', salesman:'', business:'', store:'', view:'' })
  const { party_name, view, group, sort, ...filters } = f
  const chart = sale && view === 'chart'
  const selection = { ...filters, since:f.since || '2000-01-01', until:f.until || today }
  const params = { ...selection, group: chart ? 'day' : group, sort: chart ? 'amount' : sort }
  const switchView = (next: 'chart' | 'table') => {
    if ((next === 'chart') !== chart) set({ view: next, group: 'day', sort: 'amount' })
  }
  const data = useGet(chart ? null : '/reports/' + side, { ...params,page,size:50 }, { keep:false }), d = data.data
  const homes = useGet('/warehouses'), groups = useGet('/categories'), stores = useGet('/stores'), people = usePeople()
  const [row, open] = useState<Row>(), [save,busy] = useSubmit(() => download('/export/' + side, params))
  const list = GROUPS.filter(([g]) => sale || !['salesman','bundle'].includes(g)).map(([g,t]) => [g, sale ? t : t.replace('客户','供应商')] as [string,string])
  const what = list.find(([g]) => g === f.group)?.[1].slice(1) ?? '商品', profit = sale && cost
  const columns: Column[] = [
    { title:what === '天' ? '日期' : what === '月' ? '月份' : what, show:(r) => <>{heading(r,f.group)}<span className="sub">{subtitle(r)}</span></> },
    { title:'笔数',num:true,show:(r) => r.transactions }, { title:'数量',num:true,show:(r) => qty(r.qty) + r.unit },
    { title:'副数量',num:true,show:(r) => qty(r.secondary) + (r.secondary_unit ?? '') },
    { title:sale ? '销售额' : '进货额',num:true,show:(r) => <span className="strong">{money(r.amount)}</span> },
    { title:'其中退货',num:true,show:(r) => money(r.returned) }, { title:'退货率',num:true,show:(r) => rate(r,'return_rate') },
    { title:sale ? '随单实收' : '随单实付', num:true, show:(r) => money(r.paid) }, { title:'未结',num:true,show:(r) => money(r.outstanding) },
    { title:'成本',num:true,hide:!cost,show:(r) => money(r.cost) },{ title:'支出',num:true,hide:!cost,show:(r) => money(r.expense) },
    { title:'毛利',num:true,hide:!profit,show:(r) => <span className={big(r.profit).lt(0) ? 'bad-text' : ''}>{money(r.profit)}</span> },
    { title:'毛利率',num:true,hide:!profit,show:(r) => rate(r,'margin') },
    { title:'单据净利润',num:true,hide:d?.net_profit == null,show:(r) => money(r.net_profit) },
  ]
  return <Page title={sale ? '销售统计' : '进货统计'} actions={<button className="btn" aria-label="导出报表" disabled={busy} onClick={() => save()}><Download size={16} />{!small && '导出'}</button>}>
    {sale && <SalesViewSwitch view={chart ? 'chart' : 'table'} onChange={switchView} />}
    <div className="filters card" style={{ marginBottom:16 }}>
      <Range since={f.since} until={f.until} today={today} onChange={(since,until) => set({ since,until })} />
      <Pick aria-label="怎么汇总" value={params.group} onChange={(group) => set({ group, ...(chart && group !== 'day' ? { view: 'table' } : {}) })} options={list} />
      <Combo text={party_name} placeholder={sale ? '全部客户' : '全部供应商'} load={(q,{size}) => ['/parties',{kind:sale ? 'customer' : 'supplier',q,size}]} show={(r) => r.name}
        onPick={(r) => set({party:String(r.id),party_name:r.name})} onClear={() => set({party:'',party_name:''})} />
      <Search value={f.q} onChange={(q) => set({q})} placeholder="商品、单号或往来单位" />
      <details className="wide" style={{ width:'100%' }}>
        <summary>更多筛选　{[f.brand,f.gift,f.attribute,f.warehouse,f.category,f.employee,f.store,f.business,f.salesman].some(Boolean) && '已启用'}</summary>
        <div className="filters">
          <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({warehouse})} options={(homes.data?.rows ?? []).map((r:Row) => [r.id,r.name])} />
          <Pick aria-label="分类" value={f.category} empty="商品分类" onChange={(category) => set({category})} options={(groups.data?.rows ?? []).map((r:Row) => [r.id,r.name])} />
          <Pick aria-label="业务类型" value={f.business} empty="全部业务" onChange={(business) => set({business})} options={sale ? [['trade','普通销售'],['retail','零售'],['normal','销售及零售'],['return','退货']] : [['normal','进货'],['return','退货']]} />
          <Pick aria-label="赠品" value={f.gift} empty="包含赠品" onChange={(gift) => set({gift})} options={[['exclude','排除赠品'],['only','只看赠品']]} />
          <Pick aria-label="门店" value={f.store} empty="全部门店" onChange={(store) => set({store})} options={(stores.data?.rows ?? []).map((r:Row) => [r.id,r.name])} />
          <Pick aria-label="职员" value={f.employee} empty="全部职员" onChange={(employee) => set({employee})} options={people.filter(([id]) => id > 0)} />
          {sale && <Pick aria-label="业务员" value={f.salesman} empty="全部业务员" onChange={(salesman) => set({salesman})} options={people} />}
          <Search value={f.brand} onChange={(brand) => set({brand})} placeholder="品牌" />
          <Search value={f.attribute} onChange={(attribute) => set({attribute})} placeholder="属性" />
          <button className="link" onClick={() => set({brand:'',attribute:'',gift:'',warehouse:'',category:'',employee:'',store:'',business:'',salesman:''})}>清除更多筛选</button>
        </div>
      </details>
    </div>
    {chart ? <SalesAnalysis filters={selection} onSwitchToTable={() => switchView('table')} /> : <>
    {d && d.count > 0 && <>
      <div className="stats" style={{marginBottom:12}}>
        <div className="stat"><span>{sale ? '销售额' : '进货额（不含支出）'}</span><b>{money(d.amount)}</b><small>已减退货 {money(d.returned)}</small></div>
        <div className="stat"><span>数量</span><b>{qty(d.qty)}</b><small>副数量 {qty(d.secondary)}</small></div>
        {cost && <div className="stat"><span>成本</span><b>{money(d.cost)}</b><small>其中单据支出 {money(d.expense)}</small></div>}
        {profit && <div className="stat"><span>毛利</span><b className={big(d.profit).lt(0) ? 'bad-text' : ''}>{money(d.profit)}</b><small>毛利率 {rate(d,'margin')}{d.net_profit != null && ' · 单据净利 '+money(d.net_profit)}</small></div>}
      </div>
      <details className="group" style={{marginBottom:12}}><summary>查看全部合计</summary>
        <dl className="facts">{figures(d,sale).map(([k,value]) => <div key={k}><dt>{k}</dt><dd>{value}</dd></div>)}</dl>
      </details>
    </>}
    <div className="card">
      {!['day','month','doc'].includes(f.group) && d?.count > 1 && <div className="filters"><div className="chips">
        {[['amount', sale ? '按销售额排' : '按进货额排'],['qty','按数量排'],['secondary','按副数量排'],['paid', sale ? '按实收排' : '按实付排'],...(profit ? [['profit','按毛利排']] : [])].map(([v,t]) =>
          <button key={v} className={'chip ' + (f.sort === v ? 'on' : '')} onClick={() => set({sort:v})}>{t}</button>)}
      </div></div>}
      <List data={data} columns={columns} dense onPage={(n) => set({page:String(n)})} onRow={open} empty="这段时间没有数据"
        card={(r) => <><div className="line"><b className="ell">{heading(r,f.group)}</b><span className="amount">{money(r.amount)}</span></div>
          <small className="sub">{subtitle(r)}</small>
          <div className="line soft"><small>{r.transactions} 笔 · {qty(r.qty)}{r.unit}　副数 {qty(r.secondary)}</small>
            {profit && <small>毛利 {money(r.profit)}</small>}</div></>} />
    </div>
    {row && <ReportDetail r={row} side={side} params={params} close={() => open(undefined)} />}
    </>}
    {sale && (chart || group === 'day') && <SalesActivity params={selection} />}
  </Page>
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
  const { today, company, cost, whole, can } = useMe(), small = useNarrow(), [f, set] = useFilters({ since: today.slice(0, 8) + '01', until: today })
  const ask = { since: f.since || '2000-01-01', until: f.until || today }
  const { data: d, error } = useGet<Row>('/reports/profit', ask, { keep: false })
  const [save, busy] = useSubmit(() => download('/export/profit', ask))
  const [all, setAll] = useState(false)
  const [source, select] = useState<SelectedSource | null>(null)
  const allowed = (part: SourcePart) =>
    cost && whole && can('report.view') && can('cash.view') && SOURCE_PERMISSIONS[part].every(can)
  if (error) return <Empty text={error.message} />
  const current = source && d
    ? source.item
      ? d.items.find((i: Row) => i.type === source.part && i.name === source.item)?.amount ?? '0'
      : d[source.part]
    : undefined
  const line = (part: SourcePart, title: string, amount: string, subtract = false, sub = false, item?: string) => {
    if (sub && big(amount).eq(0) && !all) return null
    const value = money(subtract ? big(amount).neg().toString() : amount)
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
      <div className="filters card" style={{ marginBottom: 16 }}><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /></div>
      {!d ? <Loading /> : <div className="card pl">
        {line('sale', '销售额', d.sale)}
        {line('sale_return', '销售退货', d.sale_return, true)}
        {line('cost', '卖出商品的成本', d.cost, true)}
        <div className="sum-line total"><span>毛利</span><span className="n">{money(d.gross)}</span></div>
        {line('income', '其他收入', d.income)}
        {d.items.filter((i: Row) => i.type === 'income').map((i: Row) => line('income', i.name, i.amount, false, true, i.name))}
        {line('expense', '费用支出', d.expense, true)}
        {d.items.filter((i: Row) => i.type === 'expense').map((i: Row) => line('expense', i.name, i.amount, true, true, i.name))}
        {line('purchase_difference', '进货退货差价', d.purchase_difference, true, true)}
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
  const { today } = useMe(), [f, set, page] = useFilters({ since: today.slice(0, 8) + '01', until: today, q: '', warehouse: '' }), homes = useGet('/warehouses', { purpose: 'stock' })
  const data = useGet('/reports/flow', { ...f, since: f.since || '2000-01-01', until: f.until || today, page, size: 50 })
  return (
    <Page title="收发存">
      <div className="card">
        <div className="filters"><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />{(homes.data?.rows.length ?? 0) > 1 && <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />}<Search value={f.q} onChange={(q) => set({ q })} placeholder="搜商品" /></div>
        <List data={data} dense onPage={(n) => set({ page: String(n) })} empty="这段时间没有出入库" to={(r) => `/stock/moves?product=${r.id}&name=${encodeURIComponent(r.name)}&since=${f.since}&until=${f.until}${f.warehouse ? '&warehouse=' + f.warehouse : ''}`}
          columns={[{ title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> }, { title: '单位', show: (r) => r.unit }, { title: '期初', num: true, show: (r) => qty(r.start) }, { title: '进货', num: true, show: (r) => qty(r.bought) }, { title: '销售', num: true, show: (r) => qty(r.sold) }, { title: '其他进出', num: true, show: (r) => qty(r.other) }, { title: '期末', num: true, show: (r) => <span className="strong">{qty(r.left)}</span> }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b><span className="n strong">剩 {qty(r.left)}{r.unit}</span></div><div className="line soft"><small>期初 {qty(r.start)}　进 {qty(r.bought)}　销 {qty(r.sold)}</small><small>其他 {qty(r.other)}</small></div></>} />
      </div>
    </Page>
  )
}
