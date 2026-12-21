import { Download, Filter, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { download, useGet, type Row } from '../api'
import { day, money, qty } from '../format'
import { KINDS, REASONS, STATUS } from '../kinds'
import { useMe } from '../session'
import { Badge, Combo, Empty, List, Page, Pick, Range, Search, useFilters, useNarrow, useSubmit, type Column } from '../ui'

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
  const [f, set, page] = useFilters({ q: '', status: '', pay: '', progress: '', since: '', until: '', party: '', party_name: '', warehouse: '', salesman: '' })
  const [more, setMore] = useState(!!(f.warehouse || f.salesman || f.party))
  const { party_name, ...params } = f
  const data = useGet('/docs', { type, ...params, page, size: 20 })
  const homes = useGet(more ? '/warehouses' : null), people = useGet(more && k.module === 'sale' && !company.member.own_only ? '/members' : null)
  const [save, saving] = useSubmit(() => download('/export/docs', { type, ...params }))
  const priced = !!k.priced && !(k.module !== 'sale' && !cost), order = type.endsWith('_order'), d = data.data
  const state = f.status || (f.pay ? 'pay' : f.progress ? 'progress' : '')
  const choose = (v: string) => set({ status: ['draft', 'done', 'void'].includes(v) ? v : '', pay: v === 'pay' ? 'open' : '', progress: v === 'progress' ? 'open' : '' })
  const states: [string, string][] = [['', '全部'], ['draft', '未审核'], ...(k.owe && priced ? [['pay', '未结清'] as [string, string]] : []), ...(order ? [['progress', type === 'sale_order' ? '待发货' : '待到货'] as [string, string]] : []), ['void', '已作废']]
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
          <button className={`btn tiny ${more ? 'on' : ''}`} onClick={() => (setMore(!more), more && set({ party: '', party_name: '', warehouse: '', salesman: '' }))}><Filter size={14} />{more ? '收起' : '更多'}</button>
          {more && <>
            {k.party && <Combo text={party_name} placeholder={k.party === 'customer' ? '全部客户' : '全部供应商'} load={(q, more) => ['/parties', { kind: k.party, q, size: more.size }]} show={(r) => r.name} onPick={(r) => set({ party: String(r.id), party_name: r.name })} onClear={() => set({ party: '', party_name: '' })} />}
            <Pick aria-label="仓库" value={f.warehouse} onChange={(warehouse) => set({ warehouse })} empty="全部仓库" options={(homes.data?.rows ?? []).map((w: Row) => [w.id, w.name])} />
            {k.module === 'sale' && !company.member.own_only && <Pick aria-label="业务员" value={f.salesman} onChange={(salesman) => set({ salesman })} empty="全部业务员" options={(people.data?.rows ?? []).map((m: Row) => [m.account, m.name])} />}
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
