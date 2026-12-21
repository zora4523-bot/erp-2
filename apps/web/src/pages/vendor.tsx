import { KeyRound, LogOut, Plus } from 'lucide-react'
import { useState } from 'react'
import { post, put, useGet, type Row } from '../api'
import { iso, time } from '../format'
import type { Me } from '../session'
import { leave } from '../shell'
import { Badge, Field, FormSheet, List, Page, Search, Text, toast, Toggle, useFilters } from '../ui'

/** 厂商后台：我们自己用，给买家开通企业、续费、加账号 */
export function Vendor({ me }: { me: Me }) {
  const [f, set, page] = useFilters({ q: '' }), data = useGet('/vendor/companies', { q: f.q, page }), [form, setForm] = useState<Row | 'new' | 'reset' | null>(null), today: string = data.data?.today ?? iso(new Date())
  const state = (r: Row) => (r.frozen ? <Badge tone="bad">已暂停</Badge> : r.expires < today ? <Badge tone="warn">已到期</Badge> : <Badge tone="ok">使用中</Badge>)
  return (
    <Page title="厂商后台" actions={<>{me.companies.length > 0 && <a className="btn" href="/">进入我的企业</a>}<button className="btn" onClick={leave}><LogOut size={16} />退出</button><button className="btn" onClick={() => setForm('reset')}><KeyRound size={16} />重设密码</button><button className="btn main" onClick={() => setForm('new')}><Plus size={16} />开通企业</button></>}>
      <div className="card"><div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜企业、老板、手机号、备注" /></div>
        <List data={data} onRow={setForm} onPage={(n) => set({ page: String(n) })} empty="还没有企业" columns={[{ title: '企业', show: (r) => <>{r.name}<span className="sub">编号 {r.id}</span></> }, { title: '老板', show: (r) => <>{r.owner_name}<span className="sub">{r.phone}</span></> }, { title: '账号数', num: true, show: (r) => r.seats }, { title: '到期', show: (r) => r.expires }, { title: '状态', show: state }, { title: '备注', show: (r) => r.note }, { title: '开通时间', show: (r) => r.created_at.slice(0, 10) }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b>{state(r)}</div><div className="line soft"><small>{r.owner_name} {r.phone}</small><small>{r.seats} 个账号，到 {r.expires}</small></div></>} /></div>
      {form === 'new' ? <NewCompany today={today} onClose={() => setForm(null)} /> : form === 'reset' ? <Reset onClose={() => setForm(null)} /> : form && <EditCompany c={form} onClose={() => setForm(null)} />}
    </Page>
  )
}

const inYear = (today: string) => {
  const [y, m, d] = today.split('-').map(Number)
  return iso(new Date(y + 1, m - 1, d))
}

function NewCompany({ today, onClose }: { today: string; onClose: () => void }) {
  const [f, setF] = useState({ name: '', owner: '', phone: '', password: '', seats: '5', expires: inYear(today), note: '' }), set = (k: keyof typeof f) => (v: string) => setF({ ...f, [k]: v })
  return (
    <FormSheet title="开通企业" save="开通" onClose={onClose} onSave={async () => (await post('/vendor/companies', { ...f, seats: Number(f.seats), password: f.password }), toast('已开通，把手机号和初始密码告诉老板就能登录'))}>
      <Field label="企业名称" must wide><Text value={f.name} autoFocus maxLength={80} onChange={set('name')} /></Field><Field label="老板姓名" must><Text value={f.owner} maxLength={40} onChange={set('owner')} /></Field><Field label="手机号" must><Text value={f.phone} inputMode="numeric" onChange={(v) => set('phone')(v.replace(/\D/g, '').slice(0, 11))} /></Field>
      <Field label="初始密码" must hint="至少 8 位。注册过的手机号也会换成这个密码"><Text value={f.password} autoComplete="off" onChange={set('password')} /></Field><Field label="账号数"><Text value={f.seats} inputMode="numeric" onChange={(v) => set('seats')(v.replace(/\D/g, ''))} /></Field><Field label="到期日"><Text type="date" value={f.expires} onChange={set('expires')} /></Field><Field label="备注"><Text value={f.note} maxLength={500} onChange={set('note')} /></Field>
    </FormSheet>
  )
}

/** 客户忘了密码。先打电话核实是本人，再替他设一个新的 */
function Reset({ onClose }: { onClose: () => void }) {
  const [phone, setPhone] = useState(''), [password, setPassword] = useState('')
  return (
    <FormSheet title="重设登录密码" save="重设" onClose={onClose} onSave={async () => toast(`${(await post('/vendor/password', { phone, password })).name} 的密码已经换好，原来登录的设备都要重新登录`)}>
      <p className="wide soft">先打这个手机号核实是本人。老板和员工的账号都能重设。</p>
      <Field label="手机号" must><Text value={phone} inputMode="numeric" autoFocus onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))} /></Field><Field label="新密码" must hint="至少 8 位"><Text value={password} autoComplete="off" onChange={setPassword} /></Field>
    </FormSheet>
  )
}

function EditCompany({ c, onClose }: { c: Row; onClose: () => void }) {
  const [f, setF] = useState({ seats: String(c.seats), expires: c.expires, frozen: c.frozen, note: c.note }), u = useGet<Row>(`/vendor/companies/${c.id}`, undefined, { keep: false }).data
  return (
    <FormSheet title={c.name} onClose={onClose} onSave={async () => (await put(`/vendor/companies/${c.id}`, { ...f, seats: Number(f.seats) }), toast('已保存'))}>
      {u && <p className="wide soft">员工 {u.members}，仓库 {u.warehouses}，商品 {u.products}，单据 {u.docs}，{u.last_used ? `最近使用 ${time(u.last_used)}` : '还没用过'}</p>}
      <Field label="账号数"><Text value={f.seats} inputMode="numeric" onChange={(v) => setF({ ...f, seats: v.replace(/\D/g, '') })} /></Field><Field label="到期日"><Text type="date" value={f.expires} onChange={(expires) => setF({ ...f, expires })} /></Field><Field label="备注" wide><Text value={f.note} maxLength={500} onChange={(note) => setF({ ...f, note })} /></Field>
      <div className="wide"><Toggle label="暂停使用" hint="暂停后整家企业都进不来，数据保留" on={f.frozen} onChange={(frozen) => setF({ ...f, frozen })} /></div>
    </FormSheet>
  )
}
