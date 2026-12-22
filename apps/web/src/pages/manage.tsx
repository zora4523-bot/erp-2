import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { post, put, refresh, useGet, type Row } from '../api'
import { StoreField } from '../directory'
import { Parameters, Scopes } from './parameters'
import { time } from '../format'
import { useMe } from '../session'
import { ask, Badge, Empty, Field, FormSheet, List, Loading, Page, Pick, Range, Search, Text, toast, Toggle, useFilters, useSubmit } from '../ui'

// ---------- 员工 ----------

export function Members() {
  const [q,find] = useState('')
  const { data: d, error } = useGet('/members'), me = useMe(), [form, setForm] = useState<Row | 'new' | null>(null)
  if (!me.can('member.edit')) return <Empty text="没有管理员工的权限" />
  if (error) return <Empty text={error.message} />
  if (!d?.roles) return <Loading />
  const can = (m:Row) => m.editable ?? (m.role !== 'owner' && m.account !== me.account.id && (me.company.member.role === 'owner' || m.role !== 'admin'))
  const rows = d.rows.filter((m:Row) => {
    const text = [m.name,m.account,m.phone,m.note,m.pinyin,m.role_name].join(' ').toLowerCase()
    return q.trim().toLowerCase().split(/\s+/).every((word) => text.includes(word))
  })
  return (
    <Page title="员工和权限" sub={<span className="soft">已用 {d.used} / {d.seats} 个账号</span>} actions={!me.company.member.scopes?.employees && <button className="btn main" onClick={() => setForm('new')}><Plus size={16} />添加员工</button>}>
      <div className="card"><div className="filters"><Search value={q} onChange={find} placeholder="搜账号、姓名、简拼、岗位或备注" /></div>
        {!rows.length && <Empty text="没有匹配的员工" />}
        <div className="cards">
        {rows.map((m: Row) => (
          <div key={m.account} className={`card-row ${can(m) ? 'tap' : ''}`} onClick={() => can(m) && setForm(m)}>
            <div className="line"><span className="row"><span className="face">{m.name.slice(0, 1)}</span><span><b>{m.name}</b> {!m.active && <Badge>已停用</Badge>}{m.active && m.code && <Badge tone="warn">等他填加入码 {m.code}</Badge>}<span className="sub">{[m.phone,m.note].filter(Boolean).join(' · ')}</span></span></span><span className="row"><Badge tone={m.role === 'owner' || m.role === 'admin' ? 'main' : ''}>{m.role_name}</Badge>{can(m) && <button className="icon-btn" aria-label={`修改 ${m.name}`}><Pencil size={16} /></button>}</span></div>
          </div>
        ))}
      </div></div>
      <p className="mute" style={{ marginTop: 12 }}>员工用手机号和初始密码登录，电脑和手机都能用。离职的员工停用后马上进不来，开过的单都还在。</p>
      {form && <MemberForm d={d} m={form === 'new' ? undefined : form} onClose={() => setForm(null)} />}
    </Page>
  )
}

const PARTS: [string, string[]][] = [['销售', ['sale.view', 'sale.edit', 'sale.approve', 'price.edit', 'price.low', 'credit.over', 'customer.edit']], ['进货', ['buy.view', 'buy.edit', 'buy.approve', 'supplier.edit']], ['库存和商品', ['stock.view', 'stock.edit', 'stock.approve', 'product.edit']], ['资金和报表', ['cash.view', 'cash.edit', 'cash.approve', 'report.view']], ['管理', ['setting.edit', 'member.edit', 'log.view','print.cloud','doc.assign']]]

function MemberForm({ d, m, onClose }: { d: Row; m?: Row; onClose: () => void }) {
  const { data: warehouses } = useGet('/warehouses'), me = useMe()
  const roles: Row[] = d.roles.filter((r: Row) => r.id !== 'admin' || me.company.member.role === 'owner'), preset = (id: string) => roles.find((r) => r.id === id) ?? roles[0]
  const [f, setF] = useState({ note: m?.note ?? '', store:m?.store ?? null, phone: m?.phone ?? '', name: m?.name ?? '', password: '', role: m?.role ?? 'sales', active: m?.active ?? true }), start = m ?? preset('sales')
  const grantable = Object.keys(d.perms).filter(me.can)
  const [perms, setPerms] = useState<string[]>(start.perms.filter(me.can)), [cost, setCost] = useState(start.see_cost && me.cost), [own, setOwn] = useState(start.own_only || me.own), [all, setAll] = useState(!m?.warehouses), [some, setSome] = useState<number[]>(m?.warehouses ?? [])
  const [scopes, setScopes] = useState<Record<string,number[]>>(m?.scopes ?? {})
  const homes: Row[] = warehouses?.rows?.filter((h: Row) => h.active) ?? []
  const activeWarehouses = new Set(homes.map(h => h.id))
  const unavailable = warehouses ? some.filter(id => !activeWarehouses.has(id)) : []
  const [reset, setReset] = useState(''), full = f.role === 'admin'
  const role = (id: string) => (setF({ ...f, role: id }), setPerms(preset(id).perms.filter(me.can)), setCost(preset(id).see_cost && me.cost), setOwn(preset(id).own_only || me.own))
  const save = async () => {
    if (!f.name.trim()) throw new Error('请填姓名')
    if (f.active && !full && !all && !some.length) throw new Error('至少选一个能用的仓库')
    const body = { name:f.name.trim(), note:f.note, store:f.store, role:f.role, perms, scopes:full ? {} : scopes, see_cost:cost, own_only:own, warehouses:full || all ? null : some }
    if (m) {
      await put(`/members/${m.account}`, { ...body, active: f.active })
      if (reset) await post(`/members/${m.account}/password`, { password: reset })
      toast(reset ? '已保存，新密码马上生效' : '已保存')
    } else {
      const r = await post('/members', { ...body, phone: f.phone, password: f.password || null })
      if (!r.code) return toast('已添加，把手机号和初始密码告诉他就能登录')
      await ask({ title: `加入码 ${r.code}`, body: `${f.phone} 以前注册过，要他本人确认才能进来。\n把这个加入码告诉他：他用自己原来的密码登录，填上加入码就行。\n员工名单里随时能再看到它。`, ok: '知道了', tell: true })
    }
  }
  return (
    <FormSheet title={m ? m.name : '添加员工'} wide onClose={onClose} onSave={save} more={m && <label className="check"><input type="checkbox" checked={!f.active} onChange={(e) => setF({ ...f, active: !e.target.checked })} />停用这个账号</label>}>
      <div className="wide grid three">
        <Field label="姓名" must><Text value={f.name} maxLength={40} autoFocus={!m} onChange={(name) => setF({ ...f, name })} /></Field>
        <Field label="手机号" must><Text value={f.phone} disabled={!!m} inputMode="numeric" onChange={(v) => setF({ ...f, phone: v.replace(/\D/g, '').slice(0, 11) })} /></Field>
        {m ? <Field label="重设密码" hint="不改就空着，至少 8 位"><Text type="password" value={reset} autoComplete="new-password" onChange={setReset} /></Field> : <Field label="初始密码" hint="至少 8 位，他登录后可以自己改。注册过的手机号不用填"><Text type="password" value={f.password} autoComplete="new-password" onChange={(password) => setF({ ...f, password })} /></Field>}
        <Field label="员工备注"><Text value={f.note} maxLength={300} onChange={(note) => setF({ ...f,note })} /></Field>
        <StoreField value={f.store} onChange={(store) => setF({ ...f,store })} />
        <Field label="岗位" hint="选好岗位会带出常用权限，下面可以再改"><Pick value={f.role} onChange={role} options={roles.map((r) => [r.id, r.name])} /></Field>
      </div>
      {full ? <p className="wide soft">管理员可以使用全部功能。</p> : <>
        <div className="wide"><Toggle label="能看进价、成本和利润" hint="关闭后也看不到欠供应商多少、付给供应商多少" on={cost} disabled={!me.cost} onChange={setCost} /><Toggle label="只看自己经手的单和客户" hint="打开后看不到别的业务员的客户和销售单" on={own} disabled={me.own} onChange={setOwn} />
          <Toggle label="能用全部仓库" hint={me.company.warehouses ? '仅限可授权的门店与仓库' : undefined} on={all} onChange={setAll} />
          {!all && <>
            <div className="perm-grid" style={{ paddingTop: 8 }}>
              {homes.map((h) => <label className="check" key={h.id}>
                <input type="checkbox" checked={some.includes(h.id)} onChange={(e) => setSome(e.target.checked ? [...some, h.id] : some.filter((x) => x !== h.id))} />{h.name}
              </label>)}
            </div>
            {!!unavailable.length && <p className="soft">另有 {unavailable.length} 个授权仓库已停用或不在当前账套，保存时仍保留。
              <button className="link" type="button" onClick={() => setSome(some.filter(id => activeWarehouses.has(id)))}>移除这些授权</button>
            </p>}
          </>}
        </div>
        <Scopes scopes={scopes} update={setScopes} />
        <div className="line wide"><h3>功能权限 · {perms.length}/{grantable.length}</h3>
          <button type="button" className="link" onClick={() => setPerms(grantable)}>全选可授权限</button>
          <button type="button" className="link" onClick={() => setPerms([])}>取消全选</button>
        </div>
        {PARTS.map(([t, list]) => <div className="wide" key={t}><div className="line"><h3 style={{ marginBottom: 4 }}>{t}</h3>
          <button type="button" className="link" onClick={() => setPerms(list.filter(me.can).every((p) => perms.includes(p)) ? perms.filter((p) => !list.includes(p)) : [...new Set([...perms,...list.filter(me.can)])])}>{list.filter(me.can).every((p) => perms.includes(p)) ? '取消整组' : '选择整组'}</button></div><div className="perm-grid">{list.map((p) => <label className="check" key={p}><input type="checkbox" checked={perms.includes(p)} disabled={!me.can(p)} onChange={(e) => setPerms(e.target.checked ? [...perms, p] : perms.filter((x) => x !== p))} />{d.perms[p]}</label>)}</div></div>)}
      </>}
    </FormSheet>
  )
}

// ---------- 设置 ----------

export function Settings() {
  const { settings, company, today, can } = useMe(), homes = useGet(can('setting.edit') ? '/warehouses' : null), [form, setForm] = useState<Row | 'new' | null>(null)
  const [draft, setDraft] = useState<Row>({}), [lock, setLock] = useState(settings.lock_date ?? '')
  const f = { name: company.name, print_title: settings.print_title ?? '', print_phone: settings.print_phone ?? '', print_address: settings.print_address ?? '', print_foot: settings.print_foot ?? '', ...draft }
  const [save, busy] = useSubmit(async (x: Row) => {
    await put('/settings', x)
    await refresh()
    setDraft(current => current === x ? {} : current)
    toast('已保存')
  })
  if (!can('setting.edit')) return <Empty text="没有修改系统设置的权限" />
  return (
    <Page title="系统设置">
      <section className="card pad"><h2>开单规则</h2>
        <Toggle label="保存就生效" hint="打开：保存时直接审核，库存和欠款马上变。关闭：要有审核权限的人审核后才生效。" on={settings.auto_approve} disabled={busy} onChange={(auto_approve) => save({ auto_approve })} />
        <Toggle label="允许卖成负库存" hint="打开后库存不够也能出库，适合先卖后补进货单。" on={settings.allow_negative} disabled={busy} onChange={(allow_negative) => save({ allow_negative })} />
        <Toggle label="记住每个客户的上次成交价" hint="下次给同一个客户开单时自动填上次的价。" on={settings.price_memory} disabled={busy} onChange={(price_memory) => save({ price_memory })} />
        <div className="sum-line" style={{ marginTop: 12 }}><span style={{ color: 'inherit' }}><b style={{ fontWeight: 500 }}>结账日期</b><small className="sub">这一天和以前的单不能再改、不能再补。</small></span><span className="row" style={{ flexWrap: 'nowrap' }}><Text type="date" value={lock} max={today} onChange={setLock} aria-label="结账日期" style={{ width: 150 }} /><button className="btn" disabled={busy || lock === (settings.lock_date ?? '')} onClick={() => save({ lock_date: lock })}>保存</button></span></div>
      </section>
      <Parameters />
      <section className="card pad"><div className="line"><h2>仓库</h2>{!company.member.warehouse_limit && <button className="btn tiny" onClick={() => setForm('new')}><Plus size={14} />添加仓库</button>}</div>
        {(homes.data?.rows ?? []).map((w: Row) => <div className="sum-line" key={w.id}><span style={{ color: 'inherit' }}>{w.name} {w.is_default && <Badge tone="main">默认</Badge>}{!w.active && <Badge>已停用</Badge>}<small className="sub">{[w.phone, w.address].filter(Boolean).join('　')}</small></span><button className="icon-btn" aria-label={`修改 ${w.name}`} onClick={() => setForm(w)}><Pencil size={15} /></button></div>)}
      </section>
      <section className="card pad"><h2 style={{ marginBottom: 12 }}>企业和打印</h2>
        <form className="grid" onSubmit={(e) => (e.preventDefault(), save(draft))}>
          <Field label="企业名称"><Text value={f.name} maxLength={80} required onChange={(name) => setDraft({ ...draft, name })} /></Field><Field label="单据抬头" hint="不填就用企业名称"><Text value={f.print_title} maxLength={80} onChange={(print_title) => setDraft({ ...draft, print_title })} /></Field>
          <Field label="电话"><Text value={f.print_phone} maxLength={80} onChange={(print_phone) => setDraft({ ...draft, print_phone })} /></Field><Field label="地址"><Text value={f.print_address} maxLength={200} onChange={(print_address) => setDraft({ ...draft, print_address })} /></Field>
          <Field label="单据底部的话" wide><Text value={f.print_foot} maxLength={300} placeholder="例如：货物当面点清，如有质量问题请在 3 天内联系" onChange={(print_foot) => setDraft({ ...draft, print_foot })} /></Field>
          <div><button className="btn main" disabled={busy}>保存</button></div>
        </form>
      </section>
      <p className="mute" style={{ marginTop: 12 }}>使用期到 {company.expires}，一共 {company.seats} 个账号。</p>
      {form && <WarehouseForm w={form === 'new' ? undefined : form} onClose={() => setForm(null)} />}
    </Page>
  )
}

export function WarehouseForm({ w, onClose }: { w?: Row; onClose: () => void }) {
  const { company } = useMe()
  const [f, setF] = useState({ code:w?.code ?? '', contact:w?.contact ?? '', store: w?.store ?? null, name: w?.name ?? '', phone: w?.phone ?? '', address: w?.address ?? '', is_default: w?.is_default ?? false, active: w?.active ?? true })
  return (
    <FormSheet title={w ? '修改仓库' : '添加仓库'} onClose={onClose} onSave={() => (w ? put(`/warehouses/${w.id}`, f) : post('/warehouses', f))}>
      <Field label="仓库编号"><Text value={f.code} maxLength={40} onChange={(code) => setF({ ...f,code })} /></Field>
      <Field label="联系人"><Text value={f.contact} maxLength={60} onChange={(contact) => setF({ ...f,contact })} /></Field>
      <Field label="名称" must><Text value={f.name} autoFocus maxLength={40} placeholder="例如：二号仓、送货车" onChange={(name) => setF({ ...f, name })} /></Field><Field label="电话"><Text value={f.phone} maxLength={40} onChange={(phone) => setF({ ...f, phone })} /></Field>
      <StoreField value={f.store} onChange={(store) => setF({ ...f,store })} />
      <Field label="地址" wide><Text value={f.address} maxLength={200} onChange={(address) => setF({ ...f, address })} /></Field>
      <div className="wide"><Toggle label="默认仓库" on={f.is_default} disabled={w?.is_default || !!company.warehouses} onChange={(is_default) => setF({ ...f, is_default })} />{w && <Toggle label="在用" on={f.active} disabled={w.is_default} onChange={(active) => setF({ ...f, active })} />}</div>
    </FormSheet>
  )
}

// ---------- 日志 ----------

export function Logs() {
  const { today } = useMe(), [f, set, page] = useFilters({ q: '', since: '', until: '', account: '' }), data = useGet('/logs', { ...f, page, size: 50 }), people = useGet('/members')
  return (
    <Page title="操作日志"><div className="card">
      <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、操作、内容" /><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /><Pick aria-label="员工" value={f.account} empty="全部员工" onChange={(account) => set({ account })} options={(people.data?.rows ?? []).map((m: Row) => [m.account, m.name])} /></div>
      <List data={data} dense onPage={(n) => set({ page: String(n) })} empty="没有记录" columns={[{ title: '时间', show: (r) => time(r.at), width: 130 }, { title: '谁', show: (r) => r.name, width: 120 }, { title: '做了什么', show: (r) => r.action, width: 160 }, { title: '对象', show: (r) => r.target, width: 180 }, { title: '说明', show: (r) => r.detail }]}
        card={(r) => <><div className="line"><b>{r.action}</b><small className="mute">{time(r.at)}</small></div><div className="line soft"><small>{[r.target, r.detail].filter(Boolean).join('　')}</small><small>{r.name}</small></div></>} />
    </div></Page>
  )
}
