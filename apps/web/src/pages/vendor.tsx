import { KeyRound, LogOut, Plus, Upload } from 'lucide-react'
import { useState } from 'react'
import { api, post, put, query, refresh, useGet, type Row } from '../api'
import { iso, time } from '../format'
import type { Me } from '../session'
import { leave } from '../shell'
import { ask, Badge, Field, FormSheet, List, Page, Search, Sheet, Text, toast, Toggle, useFilters, useSubmit } from '../ui'

/** 厂商后台：我们自己用，给买家开通企业、续费、加账号；也在这里发布远程下发的页面 */
export function Vendor({ me }: { me: Me }) {
  const [f, set, page] = useFilters({ q: '', tab: '' }), pages = f.tab === 'pages', data = useGet(pages ? null : '/vendor/companies', { q: f.q, page }), [form, setForm] = useState<Row | 'new' | 'reset' | null>(null), today: string = data.data?.today ?? iso(new Date())
  const state = (r: Row) => (r.frozen ? <Badge tone="bad">已暂停</Badge> : r.expires < today ? <Badge tone="warn">已到期</Badge> : <Badge tone="ok">使用中</Badge>)
  const tabs = <div className="chips"><button className={`chip ${pages ? '' : 'on'}`} onClick={() => set({ tab: '' })}>企业</button><button className={`chip ${pages ? 'on' : ''}`} onClick={() => set({ tab: 'pages' })}>页面版本</button></div>
  return (
    <Page title="厂商后台" sub={tabs} actions={<>{(me.companies.length > 0 || me.invites.length > 0) && <a className="btn" href={me.company ? '/' : '/choose'}>进入我的企业</a>}<button className="btn" onClick={leave}><LogOut size={16} />退出</button><button className="btn" onClick={() => setForm('reset')}><KeyRound size={16} />重设密码</button>{!pages && <button className="btn main" onClick={() => setForm('new')}><Plus size={16} />开通企业</button>}</>}>
      {pages ? <Bundles /> : <div className="card"><div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜企业、老板、手机号、备注" /></div>
        <List data={data} onRow={setForm} onPage={(n) => set({ page: String(n) })} empty="还没有企业" columns={[{ title: '企业', show: (r) => <>{r.name}<span className="sub">编号 {r.id}</span></> }, { title: '老板', show: (r) => <>{r.owner_name}<span className="sub">{r.phone}</span></> }, { title: '账号数', num: true, show: (r) => r.seats }, { title: '到期', show: (r) => r.expires }, { title: '状态', show: state }, { title: '备注', show: (r) => r.note }, { title: '开通时间', show: (r) => r.created_at.slice(0, 10) }]}
          card={(r) => <><div className="line"><b className="ell">{r.name}</b>{state(r)}</div><div className="line soft"><small>{r.owner_name} {r.phone}</small><small>{r.seats} 个账号，到 {r.expires}</small></div></>} /></div>}
      {form === 'new' ? <NewCompany today={today} onClose={() => setForm(null)} /> : form === 'reset' ? <Reset onClose={() => setForm(null)} /> : form && <EditCompany c={form} onClose={() => setForm(null)} />}
    </Page>
  )
}

const STATES: Record<string, [string, string]> = { draft: ['草稿', ''], pilot: ['试点', 'warn'], live: ['全部发布', 'ok'], withdrawn: ['已撤回', 'bad'] }
const PLATFORMS: Record<string, string> = { web: '网页', ios: 'iOS', android: '安卓', desktop: 'Windows' }

/**
 * 远程下发的页面：传上打好、签好名的包（草稿），先发给几家企业试点，看着在用的人数和失败次数没问题再全部发布。
 * 撤回以后，正在用它的网页和 App 下一次调接口就退回别的版本。
 */
function Bundles() {
  const data = useGet('/vendor/bundles'), d = data.data, [form, setForm] = useState<Row | 'new' | null>(null)
  const using = (v: string) => (d?.usage ?? []).filter((u: Row) => u.version === v).map((u: Row) => `${PLATFORMS[u.platform] ?? u.platform} ${u.count}`).join('，')
  const state = (r: Row) => <Badge tone={STATES[r.state]?.[1]}>{STATES[r.state]?.[0] ?? r.state}</Badge>
  return (
    <div className="card">
      <div className="filters"><span className="soft">{d ? `网页自带 ${d.dist}，服务器接口 ${d.api} 级，App 最低 ${d.min || '不限'}` : '\u00a0'}</span><span className="push" /><button className="btn main" onClick={() => setForm('new')}><Upload size={16} />上传页面</button></div>
      <List data={data} onRow={setForm} empty="还没有上传过页面" columns={[
        { title: '版本', show: (r) => <>{r.version}<span className="sub">{r.note}</span></> },
        { title: '状态', show: (r) => <>{state(r)}{r.state === 'pilot' && <span className="sub">企业 {r.companies.join('、')}</span>}</> },
        { title: '签名', show: (r) => (r.signed ? '有' : <Badge tone="warn">没签名</Badge>) },
        { title: '服务器', show: (r) => r.server || <span className="mute">测试包</span> },
        { title: '要求', show: (r) => `外壳 ${r.min_native} · 接口 ${r.api}` },
        { title: '在用', show: (r) => using(r.version) || <span className="mute">无</span> },
        { title: '失败', num: true, show: (r) => (r.failures ? <Badge tone="bad">{r.failures}</Badge> : 0) },
        { title: '上传', show: (r) => <>{time(r.created_at)}<span className="sub">{r.created_by}</span></> },
      ]} card={(r) => <><div className="line"><b>{r.version}</b>{state(r)}</div><div className="line soft"><small className="ell">{using(r.version) || '没人在用'}{r.failures > 0 && `，失败 ${r.failures} 次`}</small><small>{time(r.created_at)}</small></div></>} />
      {form === 'new' ? <UploadBundle onClose={() => setForm(null)} /> : form && <Bundle r={form} using={using(form.version)} onClose={() => setForm(null)} />}
    </div>
  )
}

function UploadBundle({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null), [note, setNote] = useState('')
  return (
    <FormSheet title="上传页面" save="上传" onClose={onClose} onSave={async () => {
      if (!file) throw new Error('请选择打好的页面包（.zip）')
      const r = await api('POST', '/vendor/bundles' + query({ note }), new Blob([file], { type: 'application/zip' }))      // 整个包原样传上去
      toast(`已上传 ${r.version}，现在是草稿，试点或发布后才有人用`)
    }}>
      <p className="wide soft">用 make bundle 打包、离线签名后，选 .lab 里的 bundle-版本号.zip。</p>
      <Field label="页面包" must wide><input className="input" type="file" accept=".zip,application/zip" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
      <Field label="备注" wide><Text value={note} maxLength={200} placeholder="这一版改了什么" onChange={setNote} /></Field>
    </FormSheet>
  )
}

/** 一个版本：看详情，改状态。全部发布和撤回先问一句 */
function Bundle({ r, using, onClose }: { r: Row; using: string; onClose: () => void }) {
  const [ids, setIds] = useState<string>((r.companies ?? []).join(', ')), [note, setNote] = useState(r.note ?? '')
  const [move, busy] = useSubmit(async (to: string) => {
    // 只有试点看企业编号：撤回、全部发布、改回草稿不管这一栏填了什么，急着撤回时不能被它挡住
    const pilot = to === 'pilot', companies = pilot ? ids.split(/[,，、\s]+/).filter(Boolean).map(Number) : []
    if (companies.some((n) => !Number.isInteger(n) || n <= 0)) throw new Error('企业编号填数字，用逗号隔开')
    if (pilot && !companies.length) throw new Error('试点要填至少一家企业的编号')
    if (to === 'live' && !(await ask({ title: `把 ${r.version} 发布给所有企业？`, body: '网页在换页时、App 在下次打开时换上这一版。', ok: '全部发布' }))) return
    if (to === 'withdrawn' && !(await ask({ title: `撤回 ${r.version}？`, body: '正在用这一版的网页和 App 会马上退回别的版本。', ok: '撤回', danger: true }))) return
    await put(`/vendor/bundles/${r.version}`, pilot ? { state: to, companies, note } : { state: to, note })
    await refresh()
    toast(to === 'pilot' ? `已发给 ${companies.length} 家企业试点` : to === 'live' ? '已全部发布' : to === 'withdrawn' ? '已撤回' : '已改回草稿')
    onClose()
  })
  const act = (to: string, name: string, tone = '') => r.state !== to && <button className={`btn ${tone}`} disabled={busy} onClick={() => move(to)}>{name}</button>
  return (
    <Sheet title={`页面 ${r.version}`} wide onClose={onClose} foot={<>{act('draft', '改回草稿')}{act('withdrawn', '撤回', 'danger')}<span className="push" /><button className="btn" disabled={busy} onClick={() => move('pilot')}>{r.state === 'pilot' ? '改试点企业' : '试点'}</button>{act('live', '全部发布', 'main')}</>}>
      <dl className="facts" style={{ padding: 0 }}>
        <div><dt>状态</dt><dd>{STATES[r.state]?.[0] ?? r.state}</dd></div><div><dt>签名</dt><dd>{r.signed ? '有' : '没签名'}</dd></div>
        <div><dt>服务器</dt><dd>{r.server || '测试包，不限'}</dd></div><div><dt>要求</dt><dd>外壳 {r.min_native} 级、接口 {r.api} 级</dd></div>
        <div><dt>大小</dt><dd>{Math.ceil(r.size / 1024)} KB</dd></div><div><dt>失败</dt><dd>{r.failures} 次</dd></div>
        <div><dt>在用</dt><dd>{using || '没人在用'}</dd></div><div><dt>上传</dt><dd>{time(r.created_at)} {r.created_by}</dd></div>
        <div><dt>最后改动</dt><dd>{time(r.changed_at)}</dd></div>
      </dl>
      <div className="grid" style={{ marginTop: 12 }}>
        <Field label="试点企业编号" wide hint="企业列表里的编号，多家用逗号隔开"><Text value={ids} onChange={setIds} /></Field>
        <Field label="备注" wide><Text value={note} maxLength={200} onChange={setNote} /></Field>
      </div>
    </Sheet>
  )
}

const inYear = (today: string) => {
  const [y, m, d] = today.split('-').map(Number)
  return iso(new Date(y + 1, m - 1, d))
}

function NewCompany({ today, onClose }: { today: string; onClose: () => void }) {
  const [f, setF] = useState({ name: '', owner: '', phone: '', password: '', seats: '5', expires: inYear(today), note: '', trial: false, plan: '标准版' }), set = (k: keyof typeof f) => (v: string) => setF({ ...f, [k]: v })
  return (
    <FormSheet title="开通企业" save="开通" onClose={onClose} onSave={async () => (await post('/vendor/companies', { ...f, seats: Number(f.seats), password: f.password }), toast('已开通，把手机号和初始密码告诉老板就能登录'))}>
      <Field label="企业名称" must wide><Text value={f.name} autoFocus maxLength={80} onChange={set('name')} /></Field><Field label="老板姓名" must><Text value={f.owner} maxLength={40} onChange={set('owner')} /></Field><Field label="手机号" must><Text value={f.phone} inputMode="numeric" onChange={(v) => set('phone')(v.replace(/\D/g, '').slice(0, 11))} /></Field>
      <Field label="初始密码" must hint={f.trial ? '至少 8 位。试用企业须使用未注册的手机号' : '至少 8 位。注册过的手机号也会换成这个密码'}><Text type="password" value={f.password} autoComplete="new-password" onChange={set('password')} /></Field><Field label="套餐"><Text value={f.plan} maxLength={50} onChange={(plan) => setF({ ...f, plan })} /></Field>
      <Toggle label="隔离试用企业" hint="独立企业、到期停用，不共享账号" on={f.trial} onChange={(trial) => setF({ ...f, trial })} />
      <Field label="账号数"><Text value={f.seats} inputMode="numeric" onChange={(v) => set('seats')(v.replace(/\D/g, ''))} /></Field><Field label="到期日"><Text type="date" value={f.expires} onChange={set('expires')} /></Field><Field label="备注"><Text value={f.note} maxLength={500} onChange={set('note')} /></Field>
    </FormSheet>
  )
}

/** 客户忘了密码。先打电话核实是本人，再替他设一个新的 */
function Reset({ onClose }: { onClose: () => void }) {
  const [phone, setPhone] = useState(''), [password, setPassword] = useState('')
  return (
    <FormSheet title="重设登录密码" save="重设" onClose={onClose} onSave={async () => toast(`${(await post('/vendor/password', { phone, password })).name} 的密码已经换好，原来登录的设备都要重新登录`)}>
      <p className="wide soft">先打这个手机号核实是本人。老板和员工的账号都能重设。</p>
      <Field label="手机号" must><Text value={phone} inputMode="numeric" autoFocus onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))} /></Field><Field label="新密码" must hint="至少 8 位"><Text type="password" value={password} autoComplete="new-password" onChange={setPassword} /></Field>
    </FormSheet>
  )
}

function EditCompany({ c, onClose }: { c: Row; onClose: () => void }) {
  const [f, setF] = useState({ seats: String(c.seats), expires: c.expires, frozen: c.frozen, note: c.note, trial: c.trial, plan: c.plan }), u = useGet<Row>(`/vendor/companies/${c.id}`, undefined, { keep: false }).data
  return (
    <FormSheet title={c.name} onClose={onClose} onSave={async () => (await put(`/vendor/companies/${c.id}`, { ...f, seats: Number(f.seats) }), toast('已保存'))}>
      {u && <p className="wide soft">员工 {u.members}，仓库 {u.warehouses}，商品 {u.products}，单据 {u.docs}，{u.last_used ? `最近使用 ${time(u.last_used)}` : '还没用过'}</p>}
      <Field label="套餐"><Text value={f.plan} maxLength={50} onChange={(plan) => setF({ ...f, plan })} /></Field>
      <Toggle label="隔离试用企业" hint="独立企业、到期停用，不共享账号" on={f.trial} onChange={(trial) => setF({ ...f, trial })} />
      <Field label="账号数"><Text value={f.seats} inputMode="numeric" onChange={(v) => setF({ ...f, seats: v.replace(/\D/g, '') })} /></Field><Field label="到期日"><Text type="date" value={f.expires} onChange={(expires) => setF({ ...f, expires })} /></Field><Field label="备注" wide><Text value={f.note} maxLength={500} onChange={(note) => setF({ ...f, note })} /></Field>
      <div className="wide"><Toggle label="暂停使用" hint="暂停后整家企业都进不来，数据保留" on={f.frozen} onChange={(frozen) => setF({ ...f, frozen })} /></div>
    </FormSheet>
  )
}
