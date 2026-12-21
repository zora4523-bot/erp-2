import { Scan } from '../mobile'
import { Download } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { canUseRestock } from '../features/restock/model'
import { Link } from 'react-router'
import { download, useGet, type Row } from '../api'
import { big, money, packed, price, qty } from '../format'
import { useMe } from '../session'
import { Badge, List, Page, Pick, Search, useFilters, useNarrow, useSubmit } from '../ui'
import { EMPTY_MOVE_FILTERS, MoveCard, MoveFilterBar, MoveSums, hasVal, moveColumns, moveQueryParams } from './move-tools'

const Restock = lazy(() => import('../features/restock'))

export function Stock() {
  const { cost, can, company } = useMe(), small = useNarrow(), [f, set, page] = useFilters({ q: '', warehouse: '', category: '', state: '' })
  const [restock, setRestock] = useState(false)
  const canRestock = canUseRestock({ cost, can, warehouses: company.warehouses })
  const data = useGet('/stock', { ...f, page, size: 30 }), homes = useGet('/warehouses'), groups = useGet('/categories'), d = data.data
  const [save] = useSubmit(() => download('/export/stock', f))
  return (
    <Page title="库存查询" actions={<>{canRestock && <button className="btn main" onClick={() => setRestock(true)} aria-label="低库存补货">{small ? '补货' : '低库存补货'}</button>}<Link className="btn" to="/stock/moves">出入流水</Link><button className="btn" onClick={() => save()}><Download size={16} />{!small && '导出'}</button></>}>
      {canRestock && restock && <Suspense fallback={<div role="status">正在载入补货单…</div>}>
        <Restock initialQuery={f.q} initialWarehouse={Number(f.warehouse) || undefined} initialCategory={Number(f.category) || undefined} onClose={() => setRestock(false)} />
      </Suspense>}
      <div className="card">
        <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、编号、条码、拼音首字母" /><Scan onCode={(q) => set({ q })} />
          {(homes.data?.rows.length ?? 0) > 1 && <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />}
          {(groups.data?.rows.length ?? 0) > 0 && <Pick aria-label="分类" value={f.category} empty="全部分类" onChange={(category) => set({ category })} options={groups.data.rows.map((c: Row) => [c.id, c.name])} />}
          <div className="chips">{[['', '全部'], ['low', '不足'], ['have', '有货'], ['zero', '没货'], ['minus', '负数']].map(([v, t]) => <button key={v} className={`chip ${f.state === v ? 'on' : ''}`} onClick={() => set({ state: v })}>{t}</button>)}</div></div>
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 种</span>{d.value !== undefined && <span>库存金额 <b>{money(d.value)}</b></span>}</div>}
        <List data={data} to={(r) => `/stock/moves?product=${r.id}&name=${encodeURIComponent(r.name)}`} onPage={(n) => set({ page: String(n) })} empty={f.state === 'low' ? '没有库存不足的商品' : '没有找到商品'}
          columns={[
            { title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ')}</span></> },
            { title: '库存', num: true, show: (r) => <Amount r={r} /> },
            { title: '各仓库', show: (r) => (r.parts ?? []).length > 1 || (homes.data?.rows.length ?? 0) > 1 ? <span className="soft">{(r.parts ?? []).map((p: Row) => `${p.warehouse} ${qty(p.qty)}`).join('，')}</span> : null, hide: (homes.data?.rows.length ?? 0) < 2 },
            { title: '库存下限', num: true, show: (r) => (big(r.low_stock).gt(0) ? qty(r.low_stock) : '') }, { title: '平均成本', num: true, hide: !cost, show: (r) => (r.cost ? price(r.cost) : '') }, { title: '库存金额', num: true, hide: !cost, show: (r) => money(r.value) }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b><Amount r={r} /></div><div className="line soft"><small className="ell">{[r.spec, r.code].filter(Boolean).join(' · ')}</small><small>{(r.parts ?? []).length > 1 ? r.parts.map((p: Row) => `${p.warehouse} ${qty(p.qty)}`).join('，') : ''}</small></div></>} />
      </div>
    </Page>
  )
}

const Amount = ({ r }: { r: Row }) => {
  const low = big(r.low_stock).gt(0) && big(r.qty).lt(r.low_stock)
  return <span className={`n strong ${low || big(r.qty).lt(0) ? 'bad-text' : ''}`}>{packed(r.qty, r.unit, r.units)}{low && <> <Badge tone="bad">不足</Badge></>}</span>
}

export const MOVES: [string, string][] = [['purchase', '进货'], ['sale', '销售'], ['sale_return', '销售退货'], ['purchase_return', '进货退货'], ['transfer', '调拨'], ['count', '盘点'], ['stock_in', '其他入库'], ['stock_out', '其他出库'],
  ['opening', '期初入库'], ['retail', '零售收银'], ['retail_return', '零售退货'], ['exchange', '积分兑换'], ['assemble', '组装'], ['disassemble', '拆卸']]

export function Moves() {
  const { today, cost, can } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters(EMPTY_MOVE_FILTERS)
  const params = moveQueryParams(f)
  const data = useGet('/stock/moves', { ...params, page, size: 30 }, { keep: false }), homes = useGet('/warehouses'), d = data.data
  const [save, saving] = useSubmit(() => download('/export/stock-moves', params))
  const showCost = cost && (!d?.rows?.length || d.rows.some((r: Row) => hasVal(r.cost)))
  return (
    <Page back="/stock" title="出入流水" actions={<button type="button" className="btn" aria-label={saving ? '导出中' : '导出'} disabled={saving || data.isPending || data.isFetching || !!data.error || !d?.count} onClick={() => save()}><Download size={16} />{!small && (saving ? '导出中…' : '导出')}</button>}>
      <div className="card">
        <MoveFilterBar f={f} set={set} today={today} moves={MOVES} warehouses={homes.data?.rows ?? []} can={can} />
        {f.match_products === '1' && (
          <div className="filters">
            <span className="soft">先按制单人和单据备注筛选商品，再看这些商品在所选来源中的流水。</span>
            <button type="button" className="btn tiny" onClick={() => set({ match_products: '' })}>改为逐笔匹配</button>
          </div>
        )}
        {d && <MoveSums d={d} hasProduct={!!f.product} showCost={showCost} />}
        <List data={data} dense to={(r) => (r.doc ? `/doc/${r.doc}` : null)} onPage={(n) => set({ page: String(n) })} empty="没有出入记录"
          columns={moveColumns(showCost, d?.after_cost_note)}
          card={(r) => <MoveCard r={r} showCost={showCost} />} />
      </div>
    </Page>
  )
}
