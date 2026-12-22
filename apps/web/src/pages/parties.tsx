import { Download, Pencil, Plus, Printer, Upload } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { ApiError, download, newKey, post, put, refresh, useGet, type Row } from '../api'
import { big, day, money, plain } from '../format'
import { Billing, Choice, useOptions, usePeople } from '../directory'
import { inApp } from '../native'
import { useMe } from '../session'
import { ask, Pager, Sheet, Toggle, Badge, Empty, Field, FormSheet, List, Loading, Menu, Num, Page, Pick, Range, Search, Text, toast, useFilters, useNarrow, useSubmit } from '../ui'
import { CashForm } from './cash'
import { Import } from './products'

export function Parties() {
  const { kind = 'customer' } = useParams(), customer = kind === 'customer', what = customer ? '客户' : '供应商', { can, cost, company } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({ q: '', owe: '', active: '1', group:'' })
  const groups = useOptions()(kind)
  const filters = { kind, q:f.q, owe:f.owe, active:f.active === '1' ? undefined : 'false', group:f.group }
  const data = useGet('/parties', { ...filters, page, size:30 })
  const [form, setForm] = useState(false), [load, setLoad] = useState(false), edit = can(`${kind}.edit`) && !company.member.scopes?.[kind + 's'], d = data.data
  const [save] = useSubmit(() => download('/export/parties', filters))
  return (
    <Page title={what} actions={<>
      {can('cash.view') && (customer || cost) && <Link className="btn" to={'/balances?kind='+kind}>{customer?'应收':'应付'}</Link>}
      <Menu button={<><Download size={16} />{small ? '' : '导入导出'}</>} label="导入导出">{(close) => <>{edit && <button onClick={() => (close(), setLoad(true))}><Upload size={16} />从 Excel 导入</button>}<button onClick={() => (close(), save())}><Download size={16} />导出到 Excel</button></>}</Menu>
      {edit && <button className="btn main" onClick={() => setForm(true)}><Plus size={16} />新建{what}</button>}</>}>
      <div className="card">
        <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、拼音首字母、电话、联系人" />
          <Pick aria-label="分类" empty="全部分类" value={f.group} onChange={(group) => set({ group })} options={groups.map((r) => [r.name,r.name])} /><div className="chips">
          <button className={`chip ${!f.owe && f.active === '1' ? 'on' : ''}`} onClick={() => set({ owe: '', active: '1' })}>全部</button>
          {(!d || d.owed !== undefined) && <button className={`chip ${f.owe ? 'on' : ''}`} onClick={() => set({ owe: 'true', active: '1' })}>有欠款</button>}
          <button className={`chip ${f.active === '1' ? '' : 'on'}`} onClick={() => set({ owe: '', active: '0' })}>已停用</button></div></div>
        {d?.scoped && <p className="soft">欠款和余款仅汇总授权范围内的记录。</p>}
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 个</span>{d.owed !== undefined && <><span>{customer ? '欠我们' : '我们欠'} <b>{money(d.owed)}</b></span>{big(d.advance).gt(0) && <span>{customer ? '预收' : '预付'} <b>{money(d.advance)}</b></span>}</>}</div>}
        <List data={data} to={(r) => `/party/${r.id}`} onPage={(n) => set({ page: String(n) })} empty={f.q || f.owe ? `没有找到${what}` : `还没有${what}`} emptyAction={edit && !f.q && !f.owe && <button className="btn main" onClick={() => setForm(true)}>新建第一个{what}</button>}
          columns={[
            { title: '名称', show: (r) => <><Link to={`/party/${r.id}`}>{r.name}</Link>{r.is_default && <> <Badge>默认</Badge></>}<span className="sub">{[r.profile?.group,r.profile?.grade,r.address].filter(Boolean).join(' · ')}</span></> }, { title: '联系人', show: (r) => <>{r.contact}<span className="sub">{r.phone}</span></> },
            { title: '价格', hide: !customer, show: (r) => (r.level === 'retail' ? '零售价' : '批发价') }, { title: '业务员', hide: !customer, show: (r) => r.salesman_name }, { title: '备注', show: (r) => r.note },
            { title: customer ? '欠我们' : '我们欠', num: true, hide: d && d.owed === undefined, show: (r) => <Owe x={r.balance} /> }]}
          card={(r) => <><div className="line"><b className="ell">{r.name} {r.is_default && <Badge>默认</Badge>} {r.profile?.group && <Badge>{r.profile.group}</Badge>}</b>{r.balance !== undefined && <Owe x={r.balance} />}</div><div className="line soft"><small className="ell">{[r.contact, r.phone].filter(Boolean).join(' ') || r.address}</small>{r.salesman_name && <small>{r.salesman_name}</small>}</div></>} />
      </div>
      {form && <PartyForm kind={kind} onClose={() => setForm(false)} />}
      {load && <Import title={`从 Excel 导入${what}`} path="/parties" kind={kind} onClose={() => setLoad(false)} />}
    </Page>
  )
}

export const Owe = ({ x }: { x: string }) => (big(x).eq(0) ? <span className="mute">0.00</span> : <span className={`n strong ${big(x).gt(0) ? '' : 'ok-text'}`}>{big(x).gt(0) ? money(x) : `余 ${money(big(x).abs().toString())}`}</span>)

export function PartyForm({ kind, p, name, onClose, onDone }: { kind: string; p?: Row; name?: string; onClose: () => void; onDone?: (id: number) => void }) {
  const customer = kind === 'customer', { can, own, cost, company, settings } = useMe()
  const money_ = can('cash.edit') && (customer || cost) && !company.member.scopes?.employees &&
    (!p || p.opening !== undefined) && (can('cash.approve') || (settings.auto_approve && big(p?.opening).eq(0)))
  const people = usePeople(customer && !own, p?.salesman)
  const [profile, setProfile] = useState<Row>(p?.profile ?? {}), [primary, makeDefault] = useState(false)
  const addresses: Row[] = profile.addresses ?? []
  const change = (i:number,patch:Row) => setProfile({ ...profile, addresses:addresses.map((x,j) => j === i ? { ...x,...patch } : patch.default ? { ...x,default:false } : x) })
  const [f, setF] = useState({ name: p?.name ?? name ?? '', contact: p?.contact ?? '', phone: p?.phone ?? '', address: p?.address ?? '', level: p?.level ?? 'trade', salesman: String(p?.salesman ?? ''), credit: p?.credit_limit ? plain(p.credit_limit) : '', note: p?.note ?? '', opening: big(p?.opening).eq(0) ? '' : plain(p!.opening), active: p?.active ?? true }), [version] = useState(p?.version)
  const set = (k: keyof typeof f) => (v: string) => setF({ ...f, [k]: v })
  const save = async () => {
    if (!f.name.trim()) throw new Error('请填名称')
    const body = { version, kind, profile, is_default:primary, name: f.name, contact: f.contact, phone: f.phone, address: f.address, level: f.level, salesman: Number(f.salesman) || null, credit_limit: f.credit === '' ? null : plain(f.credit), note: f.note, active: f.active, ...(money_ && !big(f.opening).eq(big(p?.opening)) ? { opening: plain(f.opening) } : {}) }
    const r = p ? await put(`/parties/${p.id}`, body) : await post('/parties', body)
    toast('已保存')
    onDone?.(r.id)
  }
  return (
    <FormSheet wide title={p ? `修改${customer ? '客户' : '供应商'}` : `新建${customer ? '客户' : '供应商'}`} onClose={onClose} onSave={save} more={p && !p.is_default && <label className="check"><input type="checkbox" checked={!f.active} onChange={(e) => setF({ ...f, active: !e.target.checked })} />停用</label>}>
      <Field label="名称" must wide><Text value={f.name} maxLength={80} autoFocus onChange={set('name')} /></Field>
      <Field label="分类"><Choice kind={kind} value={profile.group ?? ''} onChange={(group) => setProfile({ ...profile,group })} /></Field>
      {customer && <Field label="等级"><Choice kind="grade" value={profile.grade ?? ''} onChange={(grade) => setProfile({ ...profile,grade })} /></Field>}
      <Field label="联系人"><Text value={f.contact} maxLength={40} onChange={set('contact')} /></Field>
      <Field label="电话"><Text value={f.phone} maxLength={40} inputMode="tel" onChange={set('phone')} /></Field>
      <Field label={customer ? '送货地址' : '地址'} wide><Text value={f.address} maxLength={200} onChange={set('address')} /></Field>
      {customer && <><Field label="默认按什么价"><Pick value={f.level} onChange={set('level')} options={[['trade', '批发价'], ['retail', '零售价']]} /></Field>
        <Field label="最多欠多少" hint={can('credit.over') ? '不填表示不限' : '你没有改这个的权限'}><Num value={f.credit} placeholder="不限" disabled={!can('credit.over')} onChange={set('credit')} /></Field>
        {!own && <Field label="业务员"><Pick value={f.salesman} empty="不指定" onChange={set('salesman')} options={people} /></Field>}</>}
      {!own && !company.member.scopes?.[kind+'s'] && <Toggle label={customer ? '默认客户' : '默认供应商'} disabled={p?.is_default} on={!!p?.is_default || primary} onChange={makeDefault} />}
      {customer && <div className="group wide stack">
        <div className="line"><h3>配送地址 · {addresses.length}</h3><button type="button" className="link" disabled={addresses.length >= 40}
          onClick={() => setProfile({ ...profile,addresses:[...addresses,{ contact:f.contact,phone:f.phone,address:'',default:!addresses.length }] })}>新增配送地址</button></div>
        {addresses.map((x,i) => <div className="grid" key={i}>
          <Field label="收货人"><Text value={x.contact} onChange={(contact) => change(i,{ contact })} maxLength={40} /></Field>
          <Field label="联系电话"><Text value={x.phone} onChange={(phone) => change(i,{ phone })} maxLength={40} /></Field>
          <Field label="详细地址" wide must><Text value={x.address} onChange={(address) => change(i,{ address })} maxLength={200} /></Field>
          <label className="check"><input type="checkbox" checked={x.default} onChange={(e) => change(i,{ default:e.target.checked })} />默认配送</label>
          <button type="button" className="link" onClick={() => setProfile({ ...profile,addresses:addresses.filter((_,j) => j !== i) })}>移除地址</button>
        </div>)}
      </div>}
      <Billing value={profile} update={setProfile} />
      {money_ && <Field label="期初欠款" hint={customer ? '启用系统前他欠我们多少，多付的填负数' : '启用系统前我们欠他多少，多付的填负数'}><Num minus value={f.opening} onChange={set('opening')} /></Field>}
      <Field label="备注" wide><Text value={f.note} maxLength={500} onChange={set('note')} /></Field>
    </FormSheet>
  )
}

/** 一个客户或供应商：欠多少、哪些单没结清、对账单 */
export function Party() {
  const { id } = useParams(), { today, can } = useMe(), small = useNarrow(), { data: p, error } = useGet<Row>(`/parties/${id}`, undefined, { keep: false }), debts = p?.balance !== undefined
  const [f, set] = useFilters({ since: today.slice(0, 8) + '01', until: today, returns:'true' }), st = useGet<Row>(debts ? `/parties/${id}/statement` : null, { since: f.since || '2000-01-01', until: f.until || today, returns:f.returns }, { keep:false })
  const [search, filter] = useState('')
  const [all, setAll] = useState(false), [form, setForm] = useState(''), [save] = useSubmit(() => download(`/export/statement/${id}`, { since: f.since || '2000-01-01', until: f.until || today, returns:f.returns }))
  if (error) return <Empty text={error.message} />
  if (!p) return <Loading />
  const customer = p.kind === 'customer', s = st.data, sale = customer ? 'sale' : 'purchase', open: Row[] = debts ? (all ? p.open : p.open.slice(0, 8)) : []
  const movements = (s?.rows ?? []).filter((r:Row) => [r.no,r.name,r.brief,r.note].join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  const way = (r: Row) => <span className={`amount ${big(r.amount).lt(0) ? 'ok-text' : ''}`}>{big(r.amount).gt(0) && '+'}{money(r.amount)}</span>
  return (
    <Page back title={p.name} sub={!p.active && <Badge>已停用</Badge>} actions={<>
      {can('cash.edit') && debts && <button className="btn main" onClick={() => setForm(customer ? 'receive' : 'pay')}>{customer ? '收款' : '付款'}</button>}
      {can(customer ? 'sale.edit' : 'buy.edit') && p.active && <Link className="btn" to={`/docs/${sale}/new?party=${p.id}`}>{customer ? '开销售单' : '开进货单'}</Link>}
      {can(`${p.kind}.edit`) && <button className="btn" onClick={() => setForm('edit')}><Pencil size={15} />修改资料</button>}</>}>
      {p.scoped && <p className="soft">欠款和余款仅汇总授权范围内的记录，请由财务核对完整余额。</p>}
      <div className="stats" style={{ marginBottom: 16 }}>
        {debts && <><div className="stat"><span>{big(p.balance).lt(0) ? (customer ? '他的余款' : '预付给他') : customer ? '欠我们' : '我们欠'}</span><b>{money(big(p.balance).abs().toString())}</b>{p.credit_limit && <small>额度 {money(p.credit_limit)}</small>}</div>
        <div className="stat"><span>未结清的单</span><b>{p.open.length}</b>{p.open[0] && <small>最早 {p.open[0].date}</small>}</div></>}
        {p.wallet !== undefined && <button className="stat full" onClick={() => setForm('wallet')}><span>储值余额 · 积分 {p.points}</span><b>{money(p.wallet)}</b><small>储值和积分流水 →</small></button>}
        <div className="stat"><span>联系方式</span><b style={{ fontSize: 16 }}>{p.phone ? <a href={`tel:${p.phone}`}>{p.phone}</a> : '没有填'}</b><small>{[p.contact, p.address].filter(Boolean).join('　')}</small></div>
      </div>
      {(p.profile?.group || p.profile?.grade || p.profile?.addresses?.length > 0 || p.salesman_name || Object.entries(p.profile ?? {}).some(([k,v]) => k !== 'addresses' && !!v)) && <section className="card pad stack">
        <p>{[p.profile?.group,p.profile?.grade,p.salesman_name && '业务员 ' + p.salesman_name,p.profile?.invoice_title,p.profile?.tax_id].filter(Boolean).join(' · ')}</p>
        {Object.entries({ bank:'开户行', account_name:'账户名称', bank_account:'银行账号', invoice_address:'开票地址', invoice_phone:'开票电话', email:'电子邮箱' }).map(([key, label]) =>
          p.profile?.[key] ? <p key={key} style={{ overflowWrap:'anywhere' }}>{label}　{p.profile[key]}</p> : null)}
        {p.profile?.addresses?.map((x:Row,i:number) => <p key={i}>{x.default && <Badge tone="main">默认配送</Badge>} {x.contact} {x.phone} {x.address}</p>)}
      </section>}
      {open.length > 0 && <div className="card"><h2>未结清的单</h2>{small ? <div className="cards">{open.map((d) => {
          const row = <><div className="line"><b>{d.type_name}</b><span className="amount">{d.owe < 0 && '-'}{money(d.open)}</span></div><div className="line soft"><small>{d.no ?? '同事经手的单'}</small><small>{big(d.settled).gt(0) ? `共 ${money(d.total)}，已结 ${money(d.settled)}` : d.date}</small></div></>
          return d.no ? <Link className="card-row" key={d.id} to={`/doc/${d.id}`}>{row}</Link> : <div className="card-row" key={d.id}>{row}</div>
        })}</div> : <div className="table-box" style={{ marginTop: 8 }}><table><thead><tr><th>单号</th><th className="r">金额</th><th className="r">已结</th><th className="r">未结</th></tr></thead>
        <tbody>{open.map((d) => <tr key={d.id}><td>{d.no ? <Link to={`/doc/${d.id}`}>{d.no}</Link> : '同事经手的单'}<span className="sub">{d.type_name} {d.date}</span></td><td className="r">{money(d.total)}</td><td className="r">{money(d.settled)}</td><td className="r strong">{d.owe < 0 && '-'}{money(d.open)}</td></tr>)}</tbody></table></div>}
        {open.length < p.open.length && <button className="show-all" onClick={() => setAll(true)}>显示全部 {p.open.length} 张</button>}</div>}
      {debts && <div className="card">
        <h2>对账单</h2>
        <div className="filters"><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /><label className="check"><input type="checkbox" checked={f.returns !== 'false'} onChange={(e) => set({ returns:String(e.target.checked) })} />列出退货</label>
          <span className="push" />{!st.error && <><button className="btn" onClick={() => save()}><Download size={16} />Excel</button><Link className="btn" target={inApp ? undefined : '_blank'} rel="noreferrer" to={`/print/statement/${id}?since=${f.since || '2000-01-01'}&until=${f.until || today}&returns=${f.returns}`}><Printer size={16} />打印与分享</Link></>}</div>
        {st.error ? <Empty text={st.error.message} /> : !s ? <Loading /> : <><div className="sums"><span>期初 <b>{money(s.start)}</b></span>{Object.entries(s.sums as Record<string, string>).map(([k, v]) => <span key={k}>{k} <b>{money(v)}</b></span>)}<span>期末 <b>{money(s.end)}</b></span></div>
          {s.scoped && <p className="soft card-row">仅含授权范围内的记录。</p>}
          <div className="filters">
            <Text style={{width:205}} value={search} onChange={filter} placeholder="按单号或内容筛选流水" />
            <span className="soft">全期{customer?'实收':'实付'}净额 {money(s.paid)} · 优惠 {money(s.discount)}</span>
            {search && <span>仅筛选流水，导出和发送仍用完整账期</span>}
          </div>
          {!big(s.hidden_returns ?? 0).eq(0) && <p className="card-row soft">已隐藏退货明细，退货合计 {money(s.hidden_returns)}，余额已含退货。</p>}
          {!movements.length ? <Empty text={search ? '没有相符的流水' : f.returns === 'false' ? '本期没有可显示的往来明细' : '这段时间没有往来'} /> : small ? <div className="cards">{movements.map((r: Row, i: number) => {
            const row = <><div className="line"><b>{r.name}</b>{way(r)}</div><div className="line soft"><small className="ell">{day(r.date)} {r.no} {r.brief || r.note}</small><small>余 {money(r.after)}</small></div></>
            return r.doc || (r.cash && can('cash.view')) ? <Link className="card-row" key={i} to={r.doc ? `/doc/${r.doc}` : `/cash?open=${r.cash}`}>{row}</Link> : <div className="card-row" key={i}>{row}</div>
          })}</div> : <div className="table-box"><table><thead><tr><th>日期</th><th>业务</th><th>内容</th><th className="r">增减</th><th className="r">余额</th></tr></thead>
            <tbody>{movements.map((r: Row, i: number) => <tr key={i}><td>{r.date}</td><td>{r.doc ? <Link to={`/doc/${r.doc}`}>{r.name}</Link> : r.cash && can('cash.view') ? <Link to={`/cash?open=${r.cash}`}>{r.name}</Link> : r.name}<span className="sub">{r.no}</span></td><td className="soft">{r.brief || r.note}</td><td className="r">{way(r)}</td><td className="r strong">{money(r.after)}</td></tr>)}</tbody></table></div>}</>}
      </div>}
      {form === 'wallet' && <Wallet p={p} onClose={() => setForm('')} />}
      {form === 'edit' && <PartyForm kind={p.kind} p={p} onClose={() => setForm('')} />}
      {(form === 'receive' || form === 'pay') && <CashForm type={form} party={{ id: p.id, name: p.name }} onClose={() => setForm('')} />}
    </Page>
  )
}

function Wallet({ p,onClose }: { p:Row; onClose:() => void }) {
  const { can,today,settings } = useMe()
  const [kind, select] = useState(''), [page, go] = useState(1), [adding, open] = useState(false)
  const [filters,filter]=useState({q:'',direction:'',employee:'',type:'',since:'',until:''})
  const change=(values: Partial<typeof filters>)=>{filter({...filters,...values});go(1)}
  const staff=useGet('/members')
  const { data,error } = useGet(`/wallet/${p.id}`,{ ...filters,kind,page },{ keep:false })
  const [cancel,busy] = useSubmit(async (r:Row) => {
    if (!await ask({ title:'撤销这笔充值？', body:`撤回储值 ${money(r.delta)}（含赠送 ${money(r.bonus)}），冲回实收 ${money(r.amount)}。`, ok:'撤销充值', danger:true })) return
    await post(`/wallet/${r.cash}/void`)
    await refresh()
    toast('充值已撤销')
  })
  return <Sheet title={p.name + ' · 会员流水'} wide onClose={onClose}
    foot={<>{can('cash.view') && <Link className="btn" to={'/vouchers?type=recharge&party='+p.id+'&party_name='+encodeURIComponent(p.name)}>储值单</Link>}
      {can('cash.edit') && p.active && (settings.auto_approve || can('cash.approve')) && <button className="btn main" onClick={() => open(true)}>登记储值</button>}</>}>
    <div className="stack">
      <div className="line"><b>余额 {money(data?.balance ?? p.wallet)}</b><b>积分 {data?.points ?? p.points}</b></div>
      {!settings.wallet_enabled && <p className="soft">当前未启用销售抵扣，启用后方可消费余额。</p>}
      <div className="picks">{[['','全部'],['balance','储值'],['points','积分']].map(([k,n]) => <button key={k} aria-pressed={kind === k} onClick={() => { select(k); go(1) }}>{n}</button>)}</div>
      <div className="filters">
        <Search value={filters.q} placeholder="来源单号" onChange={(q)=>change({q})}/>
        <Pick aria-label="来源单据" empty="全部来源" options={[['recharge','储值单'],['sale','销售单'],['sale_return','销售退货单'],['stock_out','积分兑换']]} value={filters.type} onChange={(type)=>change({type})}/>
        <Pick aria-label="增减方向" empty="全部方向" options={[['in','增加'],['out','减少']]} value={filters.direction} onChange={(direction)=>change({direction})}/>
        <Pick aria-label="制单人" empty="全部制单人" options={(staff.data?.rows ?? []).map((r:Row)=>[r.account,r.name])} value={filters.employee} onChange={(employee)=>change({employee})}/>
        <Range today={today} since={filters.since} until={filters.until} onChange={(since,until)=>change({since,until})}/>
      </div>
      {error ? <Empty text={error.message} /> : !data ? <Loading /> : <>
        {!data.count && <Empty text="暂无流水" />}
        {data.rows.map((r:Row) => <div className="card-row" key={r.id}>
          <div className="line"><b>{r.date} · {r.undo ? '冲销' : r.doc_no || '充值'} </b>
            <span>{!big(r.delta).eq(0) && '储值 ' + money(r.delta)} {!big(r.points).eq(0) && '积分 ' + r.points}</span></div>
          {r.voucher && can('cash.view') && <p className="soft wrap">储值单 <Link to={'/vouchers?open='+r.voucher}>{r.voucher_no}</Link></p>}
          {r.cash_no && <p className="soft wrap">资金单 {can('cash.view') ? <Link to={'/cash?open='+r.cash}>{r.cash_no}</Link> : r.cash_no}</p>}
          <p className="soft wrap">{r.maker_name} {!big(r.bonus).eq(0) && '赠送 ' + money(r.bonus)} {r.note}</p>
          <div className="row">{r.balance != null && <span className="soft">余额 {money(r.balance)} · 积分 {r.score}</span>}
            {r.cash && !r.doc && !r.undo && r.status === 'done' && can('cash.edit') && can('cash.approve') && <button className="link" disabled={busy} onClick={() => cancel(r)}>撤销充值</button>}</div>
        </div>)}
        <Pager page={page} count={data.count} size={data.size} onPage={go} />
      </>}
    </div>
    {adding && <Recharge party={p} today={today} onClose={() => { open(false); go(1); select('') }} />}
  </Sheet>
}

function Recharge({ party,today,onClose }: { party:Row; today:string; onClose:() => void }) {
  const funds = useGet('/funds'), go = useNavigate()
  const [key] = useState(newKey)
  const [f,set] = useState({ amount:'', bonus:'', date:today, note:'', fund:'' })
  const change = (k:keyof typeof f) => (v:string) => set({ ...f,[k]:v })
  return <FormSheet title={'充值 · ' + party.name} onClose={onClose} save="登记储值" onSave={async () => {
    if (!f.fund || !big(f.amount).gt(0)) throw new Error('请选择收款账户，填写实收金额')
    try {
      await post('/wallet', { ...f, party:party.id, key, fund:Number(f.fund), bonus:plain(f.bonus) })
      toast('已登记储值')
    } catch (e) {
      if (!(e instanceof ApiError) || e.body.code !== 'repeated') throw e
      toast(e.message, 'bad')
      go('/vouchers?open=' + e.body.id)
    }
  }}>
    <Field label="实收金额" must><Num value={f.amount} onChange={change('amount')} /></Field>
    <Field label="赠送金额"><Num value={f.bonus} onChange={change('bonus')} /></Field>
    <Field label="充值日期"><Text type="date" value={f.date} max={today} onChange={change('date')} /></Field>
    <Field label="收款账户" must><Pick value={f.fund} empty="请选择" options={(funds.data?.rows ?? []).filter((r:Row) => r.active).map((r:Row) => [r.id,r.name])} onChange={change('fund')} /></Field>
    <Field label="充值备注" wide><Text value={f.note} maxLength={300} onChange={change('note')} /></Field>
    <p className="wide">储值增加 <b>{money(big(f.amount).plus(big(f.bonus)).toString())}</b>，账户入账 {money(f.amount)}</p>
  </FormSheet>
}
