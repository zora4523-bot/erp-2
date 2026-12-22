import { Download, Filter, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { download, useGet, type Row } from '../api'
import { day, money, qty } from '../format'
import { KINDS, REASONS, STATUS } from '../kinds'
import { usePeople } from '../directory'
import { useMe } from '../session'
import { Badge, Combo, Empty, List, Page, Pick, Range, Search, Text, useFilters, useNarrow, useSubmit, type Column } from '../ui'

/** 收了多少、欠多少，一眼看出来 */
export function PayBadge({ r }: { r: Row }) {
  if (r.status !== 'done' || r.total === undefined || Number(r.total) === 0) return null
  const back = r.type.endsWith('_return')
  if (Number(r.settled) >= Number(r.total)) return <Badge tone="ok">{back ? '已抵清' : '已结清'}</Badge>
  return Number(r.settled) > 0 ? <Badge tone="warn">部分结清</Badge> : <Badge tone="bad">{back ? '未退款' : '未结清'}</Badge>
}

export function Docs() {
  const { type = '' } = useParams()
  const k = KINDS[type]
  if (!k || type === 'debt') return <Empty text="没有这种单据" />
  return <DocList type={type} key={type} />
}

function DocList({ type }: { type: string }) {
  const k = KINDS[type], { can, today, company, cost } = useMe(), small = useNarrow(), go = useNavigate()
  const conversion = type === 'assemble' || type === 'disassemble'
  const extra = { from_warehouse:'',product:'',product_name:'',employee:'',store:'',reason:'',to_warehouse:'',batch:'',serial:'' }
  const [f, set, page] = useFilters({ q: '', status: '', pay: '', progress: '', since: '', until: '', party: '', party_name: '', warehouse: '', salesman: '', ...extra })
  const [more, setMore] = useState(!!(f.warehouse || f.salesman || f.party || f.product || f.reason || f.batch || f.serial || f.employee || f.store || f.from_warehouse || f.to_warehouse))
  const { party_name, product_name, ...params } = f
  const data = useGet('/docs', { type, ...params, page, size: 20 })
  const homes = useGet(more ? '/warehouses' : null, { all:type === 'transfer' }), people = usePeople(more && k.module === 'sale' && !company.member.own_only)
  const employees = useGet(more ? '/members' : null), stores = useGet(more ? '/stores' : null)
  const [save, saving] = useSubmit(() => download('/export/docs', { type, ...params }))
  const priced = !!k.priced && !(k.module !== 'sale' && !cost), order = type.endsWith('_order'), d = data.data
  const state = f.status || (f.pay === 'open' ? 'pay' : f.pay || (f.progress ? 'progress' : ''))
  const choose = (v: string) => set({ status: ['draft', 'done', 'void'].includes(v) ? v : '', pay: v === 'pay' ? 'open' : '', progress: v === 'progress' ? 'open' : '' })
  const states: [string, string][] = [['', '全部'], ['draft', '未审核'], ['done','已审核'], ...(k.owe && priced ? [['pay', '未结清'] as [string, string]] : []), ...(order ? [['progress', type === 'sale_order' ? '待发货' : '待到货'] as [string, string]] : []), ['void', '已作废']]
  const columns: Column[] = [
    { title: '单号', show: (r) => <><Link to={`/doc/${r.id}`}>{r.no}</Link><span className="sub">{r.date}</span></> },
    { title: k.party === 'supplier' ? '供应商' : '客户', hide: !k.party, show: (r) => r.party_name },
    { title: '类型', hide: !REASONS[type], show: (r) => REASONS[type]?.[r.reason] },
    { title: type === 'transfer' ? '调出 → 调入' : '仓库', show: (r) => <>{r.warehouse_name}{r.to_warehouse_name && ` → ${r.to_warehouse_name}`}</> },
    { title: '商品', show: (r) => <><span>{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>{r.note && <span className="sub">{r.note}</span>}</> },
    { title: '数量', num: true, show: (r) => <>{qty(r.qty)}{order && r.status === 'done' && !r.closed && Number(r.left) > 0 && <span className="sub">剩 {qty(r.left)}</span>}</> },
    { title: '金额', num: true, hide: !priced, show: (r) => <span className="strong">{money(r.total)}</span> },
    { title: k.owe ? '已结' : '定金', num: true, hide: !priced || !k.party, show: (r) => (k.owe ? (r.status === 'done' ? money(r.settled) : '') : Number(r.paid) ? money(r.paid) : '') },
    { title: '经手', show: (r) => r.salesman_name ?? r.maker_name },
    { title: '状态', show: (r) => <span className="row">{order && r.status === 'done' ? <Badge tone={r.closed ? 'mute' : Number(r.left) > 0 ? 'main' : 'ok'}>{r.closed ? '已终止' : Number(r.left) > 0 ? (Number(r.left) < Number(r.qty) ? '部分完成' : '待处理') : '已完成'}</Badge> : <Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge>}{k.owe && <PayBadge r={r} />}</span> },
  ]
  const kinds = Object.entries(KINDS).filter(([t, x]) => t !== 'debt' && can(x.module + '.view'))
  return (
    <Page navTitle="单据" title={small ? <Pick className="title-pick" aria-label="单据种类" value={type} onChange={(v) => go(`/docs/${v}`)} options={kinds.map(([t, x]) => [t, x.name] as const)} /> : k.name}
      actions={<><button className="btn" onClick={() => save()} disabled={saving || !d?.count}><Download size={16} />{!small && '导出'}</button>{can(k.module + '.edit') && <Link className="btn main" to={`/docs/${type}/new`}><Plus size={16} />{small ? '新开' : `新开${k.name}`}</Link>}</>}>
      <div className="card">
        <div className="filters">
          <Search value={f.q} onChange={(q) => set({ q })} placeholder={k.party ? `搜单号、${k.party === 'customer' ? '客户' : '供应商'}、商品、备注` : '搜单号、商品、备注'} />
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <div className="chips">{states.map(([v, t]) => <button key={v} className={`chip ${state === v ? 'on' : ''}`} onClick={() => choose(v)}>{t}</button>)}</div>
          <button className={`btn tiny ${more ? 'on' : ''}`} onClick={() => (setMore(!more), more && set({ party:'',party_name:'',warehouse:'',salesman:'',...extra }))}><Filter size={14} />{more ? '收起' : '更多'}</button>
          {more && <>
            {k.party && <Combo text={party_name} placeholder={k.party === 'customer' ? '全部客户' : '全部供应商'} load={(q, more) => ['/parties', { kind: k.party, q, size: more.size }]} show={(r) => r.name} onPick={(r) => set({ party: String(r.id), party_name: r.name })} onClear={() => set({ party: '', party_name: '' })} />}
            <Pick aria-label="仓库" value={f.warehouse} onChange={(warehouse) => set({ warehouse })} empty="全部仓库" options={(homes.data?.rows ?? []).map((w: Row) => [w.id, w.name])} />
            {k.module === 'sale' && !company.member.own_only && <Pick aria-label="业务员" value={f.salesman} onChange={(salesman) => set({ salesman })} empty="全部业务员" options={people} />}
            <Combo text={product_name || (f.product ? '商品 #' + f.product : '')} placeholder="全部商品" load={(q,{ size }) => ['/products',{ q,size }]} show={(r) => r.name + ' ' + r.spec}
              onPick={(r) => set({ product:String(r.id),product_name:r.name })} onClear={() => set({ product:'',product_name:'' })} />
            <Pick aria-label="制单人" value={f.employee} empty="全部制单人" options={(employees.data?.rows ?? []).map((r:Row) => [r.account,r.name])} onChange={(employee) => set({ employee })} />
            <Pick aria-label="门店" value={f.store} empty="所有门店" options={(stores.data?.rows ?? []).map((r:Row) => [r.id,r.name])} onChange={(store) => set({ store })} />
            {REASONS[type] && <Pick aria-label="出入库原因" empty="全部原因" value={f.reason} options={Object.entries(REASONS[type])} onChange={(reason) => set({ reason })} />}
            {(type === 'transfer' || conversion) && <Pick aria-label={conversion ? '原商品仓库' : '调出仓库'} empty={conversion ? '全部原商品仓库' : '全部调出仓库'} value={f.from_warehouse} options={(homes.data?.rows ?? []).map((w:Row) => [w.id,w.name])} onChange={(from_warehouse) => set({ from_warehouse })} />}
            {(type === 'transfer' || conversion) && <Pick aria-label={conversion ? '新商品仓库' : '调入仓库'} empty={conversion ? '全部新商品仓库' : '全部调入仓库'} value={f.to_warehouse} options={(homes.data?.rows ?? []).map((w:Row) => [w.id,w.name])} onChange={(to_warehouse) => set({ to_warehouse })} />}
            {k.owe && priced && <Pick aria-label="结清状态" empty="全部结清状态" value={f.pay} options={[['open','未结清'],['part','部分结清'],['paid','已结清']]} onChange={(pay) => set({ pay,status:'' })} />}
            <Text value={f.batch} placeholder="精确批号" style={{ width:124 }} onChange={(batch) => set({ batch })} />
            <Text value={f.serial} placeholder="精确串码" style={{ width:124 }} onChange={(serial) => set({ serial })} />
          </>}
        </div>
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 张</span>{priced && d.total !== undefined && <span>合计 <b>{money(d.total)}</b></span>}{priced && k.owe && k.party && d.total !== undefined && f.status !== 'draft' && <span>已结 <b>{money(d.settled)}</b></span>}</div>}
        <List data={data} columns={columns} to={(r) => `/doc/${r.id}`} onPage={(n) => set({ page: String(n) })} empty={f.q || state || f.since ? '没有符合条件的单据' : `还没有${k.name}`}
          emptyAction={!f.q && !state && can(k.module + '.edit') && <Link className="btn main" to={`/docs/${type}/new`}>开第一张{k.name}</Link>}
          card={(r) => <>
            <div className="line"><b className="ell">{r.party_name ?? (r.to_warehouse_name ? `${r.warehouse_name} → ${r.to_warehouse_name}` : REASONS[type]?.[r.reason] ?? r.warehouse_name)}</b><span className="amount">{priced && r.total !== undefined ? money(r.total) : `${qty(r.qty)} 件`}</span></div>
            <div className="line soft"><span className="ell">{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span><span className="row">{r.status !== 'done' && <Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge>}{k.owe && <PayBadge r={r} />}{order && r.status === 'done' && !r.closed && Number(r.left) > 0 && <Badge tone="main">剩 {qty(r.left)}</Badge>}</span></div>
            <div className="line mute"><small>{r.no}</small><small>{day(r.date)} {r.salesman_name ?? r.maker_name}</small></div>
          </>} />
      </div>
    </Page>
  )
}
