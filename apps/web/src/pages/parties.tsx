import { Download, Pencil, Plus, Printer, Upload } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { download, post, put, useGet, type Row } from '../api'
import { big, day, money, plain } from '../format'
import { inApp } from '../native'
import { useMe } from '../session'
import { Badge, Empty, Field, FormSheet, List, Loading, Menu, Num, Page, Pick, Range, Search, Text, toast, useFilters, useNarrow, useSubmit } from '../ui'
import { CashForm } from './cash'
import { Import } from './products'

export function Parties() {
  const { kind = 'customer' } = useParams(), customer = kind === 'customer', what = customer ? '客户' : '供应商', { can } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({ q: '', owe: '', active: '1' })
  const data = useGet('/parties', { kind, q: f.q, owe: f.owe, active: f.active === '1' ? undefined : 'false', page, size: 30 })
  const [form, setForm] = useState(false), [load, setLoad] = useState(false), edit = can(`${kind}.edit`), d = data.data
  const [save] = useSubmit(() => download('/export/parties', { kind, q: f.q, owe: f.owe }))
  return (
    <Page title={what} actions={<>
      <Menu button={<><Download size={16} />{small ? '' : '导入导出'}</>} label="导入导出">{(close) => <>{edit && <button onClick={() => (close(), setLoad(true))}><Upload size={16} />从 Excel 导入</button>}<button onClick={() => (close(), save())}><Download size={16} />导出到 Excel</button></>}</Menu>
      {edit && <button className="btn main" onClick={() => setForm(true)}><Plus size={16} />新建{what}</button>}</>}>
      <div className="card">
        <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、拼音首字母、电话、联系人" /><div className="chips">
          <button className={`chip ${!f.owe && f.active === '1' ? 'on' : ''}`} onClick={() => set({ owe: '', active: '1' })}>全部</button>
          {(!d || d.owed !== undefined) && <button className={`chip ${f.owe ? 'on' : ''}`} onClick={() => set({ owe: 'true', active: '1' })}>有欠款</button>}
          <button className={`chip ${f.active === '1' ? '' : 'on'}`} onClick={() => set({ owe: '', active: '0' })}>已停用</button></div></div>
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 个</span>{d.owed !== undefined && <><span>{customer ? '欠我们' : '我们欠'} <b>{money(d.owed)}</b></span>{big(d.advance).gt(0) && <span>{customer ? '预收' : '预付'} <b>{money(d.advance)}</b></span>}</>}</div>}
        <List data={data} to={(r) => `/party/${r.id}`} onPage={(n) => set({ page: String(n) })} empty={f.q || f.owe ? `没有找到${what}` : `还没有${what}`} emptyAction={edit && !f.q && !f.owe && <button className="btn main" onClick={() => setForm(true)}>新建第一个{what}</button>}
          columns={[
            { title: '名称', show: (r) => <><Link to={`/party/${r.id}`}>{r.name}</Link>{r.is_default && <> <Badge>默认</Badge></>}<span className="sub">{r.address}</span></> }, { title: '联系人', show: (r) => <>{r.contact}<span className="sub">{r.phone}</span></> },
            { title: '价格', hide: !customer, show: (r) => (r.level === 'retail' ? '零售价' : '批发价') }, { title: '业务员', hide: !customer, show: (r) => r.salesman_name }, { title: '备注', show: (r) => r.note },
            { title: customer ? '欠我们' : '我们欠', num: true, hide: d && d.owed === undefined, show: (r) => <Owe x={r.balance} /> }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b>{r.balance !== undefined && <Owe x={r.balance} />}</div><div className="line soft"><small className="ell">{[r.contact, r.phone].filter(Boolean).join(' ') || r.address}</small>{r.salesman_name && <small>{r.salesman_name}</small>}</div></>} />
      </div>
      {form && <PartyForm kind={kind} onClose={() => setForm(false)} />}
      {load && <Import title={`从 Excel 导入${what}`} path="/parties" kind={kind} onClose={() => setLoad(false)} />}
    </Page>
  )
}

export const Owe = ({ x }: { x: string }) => (big(x).eq(0) ? <span className="mute">0.00</span> : <span className={`n strong ${big(x).gt(0) ? '' : 'ok-text'}`}>{big(x).gt(0) ? money(x) : `余 ${money(big(x).abs().toString())}`}</span>)

export function PartyForm({ kind, p, name, onClose, onDone }: { kind: string; p?: Row; name?: string; onClose: () => void; onDone?: (id: number) => void }) {
  const customer = kind === 'customer', { can, own, cost } = useMe(), money_ = can('cash.edit') && (customer || cost) && (!p || p.opening !== undefined), people = useGet(customer && !own ? '/members' : null)
  const [f, setF] = useState({ name: p?.name ?? name ?? '', contact: p?.contact ?? '', phone: p?.phone ?? '', address: p?.address ?? '', level: p?.level ?? 'trade', salesman: String(p?.salesman ?? ''), credit: p?.credit_limit ? plain(p.credit_limit) : '', note: p?.note ?? '', opening: big(p?.opening).eq(0) ? '' : plain(p!.opening), active: p?.active ?? true }), [version] = useState(p?.version)
  const set = (k: keyof typeof f) => (v: string) => setF({ ...f, [k]: v })
  const save = async () => {
    if (!f.name.trim()) throw new Error('请填名称')
    const body = { version, kind, name: f.name, contact: f.contact, phone: f.phone, address: f.address, level: f.level, salesman: Number(f.salesman) || null, credit_limit: f.credit === '' ? null : plain(f.credit), note: f.note, active: f.active, ...(money_ && !big(f.opening).eq(big(p?.opening)) ? { opening: plain(f.opening) } : {}) }
    const r = p ? await put(`/parties/${p.id}`, body) : await post('/parties', body)
    toast('已保存')
    onDone?.(r.id)
  }
  return (
    <FormSheet title={p ? `修改${customer ? '客户' : '供应商'}` : `新建${customer ? '客户' : '供应商'}`} onClose={onClose} onSave={save} more={p && !p.is_default && <label className="check"><input type="checkbox" checked={!f.active} onChange={(e) => setF({ ...f, active: !e.target.checked })} />停用</label>}>
      <Field label="名称" must wide><Text value={f.name} maxLength={80} autoFocus onChange={set('name')} /></Field>
      <Field label="联系人"><Text value={f.contact} maxLength={40} onChange={set('contact')} /></Field>
      <Field label="电话"><Text value={f.phone} maxLength={40} inputMode="tel" onChange={set('phone')} /></Field>
      <Field label={customer ? '送货地址' : '地址'} wide><Text value={f.address} maxLength={200} onChange={set('address')} /></Field>
      {customer && <><Field label="默认按什么价"><Pick value={f.level} onChange={set('level')} options={[['trade', '批发价'], ['retail', '零售价']]} /></Field>
        <Field label="最多欠多少" hint={can('credit.over') ? '不填表示不限' : '你没有改这个的权限'}><Num value={f.credit} placeholder="不限" disabled={!can('credit.over')} onChange={set('credit')} /></Field>
        {!own && <Field label="业务员"><Pick value={f.salesman} empty="不指定" onChange={set('salesman')} options={(people.data?.rows ?? []).filter((m: Row) => m.active).map((m: Row) => [m.account, m.name])} /></Field>}</>}
      {money_ && <Field label="期初欠款" hint={customer ? '启用系统前他欠我们多少，多付的填负数' : '启用系统前我们欠他多少，多付的填负数'}><Num minus value={f.opening} onChange={set('opening')} /></Field>}
      <Field label="备注" wide><Text value={f.note} maxLength={500} onChange={set('note')} /></Field>
    </FormSheet>
  )
}

/** 一个客户或供应商：欠多少、哪些单没结清、对账单 */
export function Party() {
  const { id } = useParams(), { today, can } = useMe(), small = useNarrow(), { data: p, error } = useGet<Row>(`/parties/${id}`, undefined, { keep: false }), debts = p?.balance !== undefined
  const [f, set] = useFilters({ since: today.slice(0, 8) + '01', until: today }), st = useGet<Row>(debts ? `/parties/${id}/statement` : null, { since: f.since || '2000-01-01', until: f.until || today })
  const [all, setAll] = useState(false), [form, setForm] = useState(''), [save] = useSubmit(() => download(`/export/statement/${id}`, { since: f.since || '2000-01-01', until: f.until || today }))
  if (error) return <Empty text={error.message} />
  if (!p) return <Loading />
  const customer = p.kind === 'customer', s = st.data, sale = customer ? 'sale' : 'purchase', open: Row[] = debts ? (all ? p.open : p.open.slice(0, 8)) : []
  const way = (r: Row) => <span className={`amount ${big(r.amount).lt(0) ? 'ok-text' : ''}`}>{big(r.amount).gt(0) && '+'}{money(r.amount)}</span>
  return (
    <Page back title={p.name} sub={!p.active && <Badge>已停用</Badge>} actions={<>
      {can('cash.edit') && debts && <button className="btn main" onClick={() => setForm(customer ? 'receive' : 'pay')}>{customer ? '收款' : '付款'}</button>}
      {can(customer ? 'sale.edit' : 'buy.edit') && p.active && <Link className="btn" to={`/docs/${sale}/new?party=${p.id}`}>{customer ? '开销售单' : '开进货单'}</Link>}
      {can(`${p.kind}.edit`) && <button className="btn" onClick={() => setForm('edit')}><Pencil size={15} />修改资料</button>}</>}>
      <div className="stats" style={{ marginBottom: 16 }}>
        {debts && <><div className="stat"><span>{big(p.balance).lt(0) ? (customer ? '他的余款' : '预付给他') : customer ? '欠我们' : '我们欠'}</span><b>{money(big(p.balance).abs().toString())}</b>{p.credit_limit && <small>额度 {money(p.credit_limit)}</small>}</div>
        <div className="stat"><span>未结清的单</span><b>{p.open.length}</b>{p.open[0] && <small>最早 {p.open[0].date}</small>}</div></>}
        <div className="stat"><span>联系方式</span><b style={{ fontSize: 16 }}>{p.phone ? <a href={`tel:${p.phone}`}>{p.phone}</a> : '没有填'}</b><small>{[p.contact, p.address].filter(Boolean).join('　')}</small></div>
      </div>
      {open.length > 0 && <div className="card"><h2>未结清的单</h2>{small ? <div className="cards">{open.map((d) => {
          const row = <><div className="line"><b>{d.type_name}</b><span className="amount">{d.owe < 0 && '-'}{money(d.open)}</span></div><div className="line soft"><small>{d.no ?? '同事经手的单'}</small><small>{big(d.settled).gt(0) ? `共 ${money(d.total)}，已结 ${money(d.settled)}` : d.date}</small></div></>
          return d.no ? <Link className="card-row" key={d.id} to={`/doc/${d.id}`}>{row}</Link> : <div className="card-row" key={d.id}>{row}</div>
        })}</div> : <div className="table-box" style={{ marginTop: 8 }}><table><thead><tr><th>单号</th><th className="r">金额</th><th className="r">已结</th><th className="r">未结</th></tr></thead>
        <tbody>{open.map((d) => <tr key={d.id}><td>{d.no ? <Link to={`/doc/${d.id}`}>{d.no}</Link> : '同事经手的单'}<span className="sub">{d.type_name} {d.date}</span></td><td className="r">{money(d.total)}</td><td className="r">{money(d.settled)}</td><td className="r strong">{d.owe < 0 && '-'}{money(d.open)}</td></tr>)}</tbody></table></div>}
        {open.length < p.open.length && <button className="show-all" onClick={() => setAll(true)}>显示全部 {p.open.length} 张</button>}</div>}
      {debts && <div className="card">
        <h2>对账单</h2>
        <div className="filters"><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /><span className="push" />{!st.error && <><button className="btn" onClick={() => save()}><Download size={16} />Excel</button><Link className="btn" target={inApp ? undefined : '_blank'} rel="noreferrer" to={`/print/statement/${id}?since=${f.since || '2000-01-01'}&until=${f.until || today}`}><Printer size={16} />打印</Link></>}</div>
        {st.error ? <Empty text={st.error.message} /> : !s ? <Loading /> : <><div className="sums"><span>期初 <b>{money(s.start)}</b></span>{Object.entries(s.sums as Record<string, string>).map(([k, v]) => <span key={k}>{k} <b>{money(v)}</b></span>)}<span>期末 <b>{money(s.end)}</b></span></div>
          {!s.rows.length ? <Empty text="这段时间没有往来" /> : small ? <div className="cards">{s.rows.map((r: Row, i: number) => {
            const row = <><div className="line"><b>{r.name}</b>{way(r)}</div><div className="line soft"><small className="ell">{day(r.date)} {r.brief || r.note}</small><small>余 {money(r.after)}</small></div></>
            return r.doc || (r.cash && can('cash.view')) ? <Link className="card-row" key={i} to={r.doc ? `/doc/${r.doc}` : `/cash?open=${r.cash}`}>{row}</Link> : <div className="card-row" key={i}>{row}</div>
          })}</div> : <div className="table-box"><table><thead><tr><th>日期</th><th>业务</th><th>内容</th><th className="r">增减</th><th className="r">余额</th></tr></thead>
            <tbody>{s.rows.map((r: Row, i: number) => <tr key={i}><td>{r.date}</td><td>{r.doc ? <Link to={`/doc/${r.doc}`}>{r.name}</Link> : r.cash && can('cash.view') ? <Link to={`/cash?open=${r.cash}`}>{r.name}</Link> : r.name}<span className="sub">{r.no}</span></td><td className="soft">{r.brief || r.note}</td><td className="r">{way(r)}</td><td className="r strong">{money(r.after)}</td></tr>)}</tbody></table></div>}</>}
      </div>}
      {form === 'edit' && <PartyForm kind={p.kind} p={p} onClose={() => setForm('')} />}
      {(form === 'receive' || form === 'pay') && <CashForm type={form} party={{ id: p.id, name: p.name }} onClose={() => setForm('')} />}
    </Page>
  )
}
