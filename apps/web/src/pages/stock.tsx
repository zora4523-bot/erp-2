import { lazy, Suspense, useState } from 'react'
import { canUseRestock } from '../features/restock/model'
import { EMPTY_MOVE_FILTERS, MoveCard, MoveFilterBar, MoveSums, hasVal, moveColumns, moveQueryParams } from './move-tools'
import { useBarcode } from '../peripherals'
import { Scan } from '../mobile'
import { Download } from 'lucide-react'
import { Link } from 'react-router'
import { download, useGet, type Row } from '../api'
import { big, money, packed, price, qty } from '../format'
import { useMe } from '../session'
import { Badge, List, Page, Pick, Search, Text, Sheet, useFilters, useNarrow, useSubmit } from '../ui'

const Restock = lazy(() => import('../features/restock'))

export function Stock() {
  const { cost, can, company } = useMe(), small = useNarrow(), [f, set, page] = useFilters({ q: '', warehouse: '', category:'',state:'',brand:'',attribute:'',location:'',warehouses:'',family:'' })
  const [restock, setRestock] = useState(false)
  const [selected, select] = useState<Row>(), [showSecondary, toggle] = useState(true)
  useBarcode((q) => set({ q }))
  const multi = f.warehouses ? f.warehouses.split(',') : []
  const data = useGet('/stock', { ...f, page, size: 30 }), homes = useGet('/warehouses',{ purpose:'stock' }), groups = useGet('/categories'), d = data.data
  const noWarehouse = homes.data?.rows.length === 0
  const canRestock = !noWarehouse && canUseRestock({ cost, can, warehouses: company.warehouses })
  const [save] = useSubmit(() => download('/export/stock', f))
  return (
    <Page title="库存查询" actions={<>{canRestock && <button className="btn main" onClick={() => setRestock(true)} aria-label="低库存补货">{small ? '补货' : '低库存补货'}</button>}<Link className="btn" to="/stock/moves">出入流水</Link><button className="btn" onClick={() => save()}><Download size={16} />{!small && '导出'}</button></>}>
      {canRestock && restock && <Suspense fallback={<div role="status">正在载入补货单…</div>}>
        <Restock initialQuery={f.q} initialWarehouse={Number(f.warehouse) || undefined} initialCategory={Number(f.category) || undefined} onClose={() => setRestock(false)} />
      </Suspense>}
      <div className="card">
        <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、编号、条码、拼音首字母" /><Scan onCode={(q) => set({ q })} />
          {(homes.data?.rows.length ?? 0) > 1 && <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse,warehouses:'' })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />}
          {(groups.data?.rows.length ?? 0) > 0 && <Pick aria-label="分类" value={f.category} empty="全部分类" onChange={(category) => set({ category })} options={groups.data.rows.map((c: Row) => [c.id, c.name])} />}
          <div className="chips">{[['', '全部'], ['low', '不足'], ['have', '有货'], ['zero', '没货'], ['minus', '负数']].map(([v, t]) => <button key={v} className={`chip ${f.state === v ? 'on' : ''}`} onClick={() => set({ state: v })}>{t}</button>)}</div></div>
        <details className="group">
          <summary>品牌、属性、货位与仓库多选{multi.length ? ' · 已选 '+multi.length+' 个仓库' : ''}</summary>
          <div className="stack">
            <div className="row">{(['brand','attribute','location'] as const).map((k,i) => <Text key={k} style={{ width:140 }} placeholder={['品牌','属性','货位'][i]} value={f[k]} onChange={(v) => set({ [k]:v })} />)}</div>
            <div className="picks">{homes.data?.rows.map((r:Row) => <button key={r.id} aria-pressed={multi.includes(String(r.id))}
              onClick={() => set({ warehouse:'',warehouses:(multi.includes(String(r.id)) ? multi.filter((v) => v !== String(r.id)) : [...multi,String(r.id)]).join(',') })}>{r.name}</button>)}
              <button onClick={() => set({ warehouse:'',warehouses:'' })}>重置仓库</button>
            </div>
          </div>
        </details>
        <div className="filters">
          <label className="check"><input type="checkbox" checked={showSecondary} onChange={(e) => toggle(e.target.checked)} />显示副数量</label>
          {f.family && <button className="link" onClick={() => set({family:''})}>查看全部系列</button>}
          <Link to="/stock/lots">效期预警</Link><Link to="/stock/serials">串码跟踪</Link><Link to="/labels">商品标签</Link></div>
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 种</span><span>数量 <b>{qty(d.qty)}</b></span>{d.value !== undefined && <span>库存金额 <b>{money(d.value)}</b></span>}</div>}
        <List data={data} onRow={select} onPage={(n) => set({ page: String(n) })} empty={noWarehouse ? '没有获准查询的仓库，请联系管理员' : f.state === 'low' ? '没有库存不足的商品' : '没有找到商品'}
          columns={[
            { title: '商品', show: (r) => <>{r.name}<span className="sub">{[r.spec, r.code,r.brand,r.location].filter(Boolean).join(' · ')}</span></> },
            { title: '库存', num: true, show: (r) => <Amount r={r} /> },
            { title:'可用与在途',show:(r) => <StockDetail r={r} aux={showSecondary} /> },
            { title: '各仓库', show: (r) => (r.parts ?? []).length > 1 || (homes.data?.rows.length ?? 0) > 1 ? <span className="soft">{(r.parts ?? []).map((p: Row) => `${p.warehouse} ${qty(p.qty)}`).join('，')}</span> : null, hide: (homes.data?.rows.length ?? 0) < 2 },
            { title: '库存下限', num: true, show: (r) => (big(r.low_stock).gt(0) ? qty(r.low_stock) : '') }, { title: '平均成本', num: true, hide: !cost, show: (r) => (r.cost ? price(r.cost) : '') }, { title: '库存金额', num: true, hide: !cost, show: (r) => money(r.value) }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b><Amount r={r} /></div><div className="line soft"><small className="ell">{[r.spec, r.code].filter(Boolean).join(' · ')}</small><small>{(r.parts ?? []).length > 1 ? r.parts.map((p: Row) => `${p.warehouse} ${qty(p.qty)}`).join('，') : ''}</small></div><StockDetail r={r} aux={showSecondary} /></>} />
      </div>
      {selected && <StockSheet data={selected} onClose={() => select(undefined)} openFamily={() => {
        set({ family:selected.family,q:'',attribute:'',location:'',state:'' })
        select(undefined)
      }} />}
    </Page>
  )
}

function StockSheet({ data:r,onClose,openFamily }: { data:Row; onClose:()=>void; openFamily:()=>void }) {
  const { can,company } = useMe()
  const [unit,choose] = useState(r.unit)
  const factor = big(r.units?.find((v:Row) => v.name === unit)?.factor ?? 1)
  const count = (v:string) => qty(big(v).div(factor).round(8).toString()) + unit
  const product = '?product='+r.id+'&name='+encodeURIComponent(r.name)
  const show = (item:Row) => <>
    <div className="line"><b>{item.warehouse ?? '合计'}</b><b>{count(item.qty)}</b></div>
    <div className="wrap">可用 {count(item.available)} · 待进 {count(item.pending_in)} · 待出 {count(item.pending_out)}
      {r.secondary_unit && ' · 副数量 '+qty(item.secondary ?? '0')+r.secondary_unit}</div>
    {r.value !== undefined && <div>均价 {price(big(r.cost).times(factor).toString())} · 金额 {money(item.value)}</div>}
  </>
  return <Sheet wide title={r.name + ' · 库存分布'} onClose={onClose}>
    <div className="stack">
      <div className="line">
        <span>{[r.spec,r.code,r.brand,r.location,...Object.values(r.attributes ?? {})].filter(Boolean).join(' · ')}</span>
        {!!r.units?.length && <Pick aria-label="显示单位" value={unit} onChange={choose} options={[r.unit,...r.units.map((v:Row) => v.name)].map((u) => [u,u])} />}
      </div>
      {show(r)}
      <div className="row">
        <Link to={'/stock/moves'+product}>出入流水</Link>
        {r.batched && <Link to={'/stock/lots'+product+'&state=all'}>批次分布</Link>}
        {r.serialized && <Link to={'/stock/serials'+product}>查看串码</Link>}
        {r.family && <button className="link" onClick={openFamily}>同款全部属性</button>}
        <Link to={'/products?open='+r.id}>商品资料</Link>
      </div>
      {r.parts?.map((x:Row) => <div className="group stack" key={x.id}>
        {show(x)}
        <div className="row">
          <Link to={'/stock/moves'+product+'&warehouse='+x.id}>此仓流水</Link>
          {can('stock.edit') && (!company.warehouses || company.warehouses.includes(x.id)) &&
            <Link to={'/docs/count/new'+product+'&warehouse='+x.id}>盘点调整</Link>}
        </div>
      </div>)}
    </div>
  </Sheet>
}

function StockDetail({ r,aux }: { r:Row;aux:boolean }) {
  return <div className="soft wrap">可用 {qty(r.available)} · 待进 {qty(r.pending_in)} · 待出 {qty(r.pending_out)}
    {aux && r.secondary_unit && <> · 副数量 {qty(r.secondary)}{r.secondary_unit}</>}
    {r.value !== undefined && <> · 金额 {money(r.value)}</>}
    <small className="sub">{[r.brand,r.location,...Object.values(r.attributes ?? {})].filter(Boolean).join(' · ')}</small>
  </div>
}

const Amount = ({ r }: { r: Row }) => {
  const low = big(r.low_stock).gt(0) && big(r.qty).lt(r.low_stock)
  return <span className={`n strong ${low || big(r.qty).lt(0) ? 'bad-text' : ''}`}>{packed(r.qty, r.unit, r.units)}{low && <> <Badge tone="bad">不足</Badge></>}</span>
}

export const MOVES: [string, string][] = [['purchase', '进货'], ['sale', '销售'], ['sale_return', '销售退货'], ['purchase_return', '进货退货'], ['transfer', '调拨'], ['count', '盘点'], ['stock_in', '其他入库'], ['stock_out','其他出库'],['assemble','组装'],['disassemble','拆卸']]

export function Moves() {
  const { today, cost, can } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters(EMPTY_MOVE_FILTERS)
  const params = moveQueryParams(f)
  const data = useGet('/stock/moves', { ...params, page, size: 30 }, { keep: false }), homes = useGet('/warehouses', { purpose: 'stock' }), d = data.data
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
