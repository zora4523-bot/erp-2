import { ArrowLeftRight, ChevronDown, Pencil, Plus, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { ApiError, newKey, post, put, refresh, useGet, type Row } from '../api'
import { big, day, money, plain, time } from '../format'
import MoneyExport from '../features/money-export'
import { MoveTransferForm } from '../features/transfer-tools/MoveTransferForm'
import type { TransferDraftSeed } from '../features/transfer-tools/model'
import { CASH } from '../kinds'
import { useMe } from '../session'
import { ask, Badge, Combo, Field, FormSheet, List, Loading, Menu, Num, Page, Pick, Range, Search, Sheet, Text, toast, Toggle, useFilters, useNarrow, useSame, useSubmit } from '../ui'

const TABS: [string, string][] = [['', '全部'], ['receive,refund,pre_in', '客户'], ['pay,pay_back,pre_out', '供应商'], ['expense,income', '日常收支'], ['move', '互转']]

export function Cash() {
  const { can, cost, today } = useMe(), [f, set, page] = useFilters({ type: '', q: '', since: '', until: '', spare: '', status: '', open: '', new: '' })
  const { open, new: fresh, ...params } = f
  const data = useGet('/cash', { ...params, page, size: 20 }), d = data.data, [managing, setManaging] = useState(false)
  const sign = (r: Row) => CASH[r.type].sign
  return (
    <Page title="收付款和收支" actions={<>
      <MoneyExport kind="cash" params={params} disabled={!d || !!data.error} />
      {can('cash.edit') && <>
      <button className="btn main" onClick={() => set({ new: 'receive' })}>收款</button>{cost && <button className="btn" onClick={() => set({ new: 'pay' })}>付款</button>}<button className="btn" onClick={() => set({ new: 'expense' })}>记支出</button>
      <Menu button={<>更多<ChevronDown size={15} /></>}>{(close) => <>{(['income', 'move', 'refund', 'pay_back'] as const).filter((t) => cost || t !== 'pay_back').map((t) => <button key={t} onClick={() => (close(), set({ new: t }))}>{{ income: '记其他收入', move: '账户互转', refund: '退款给客户', pay_back: '供应商退款给我们' }[t]}</button>)}<hr /><button onClick={() => (close(), setManaging(true))}>管理收支项目</button></>}</Menu></>}</>}>
      <div className="card">
        <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、往来单位、项目、备注" /><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <div className="chips">{TABS.filter(([v]) => cost || !v.startsWith('pay')).map(([v, t]) => <button key={v} className={`chip ${f.type === v && !f.spare && !f.status ? 'on' : ''}`} onClick={() => set({ type: v, spare: '', status: '' })}>{t}</button>)}
            <button className={`chip ${f.spare ? 'on' : ''}`} onClick={() => set({ spare: 'true', type: '', status: '' })}>有余款</button><button className={`chip ${f.status ? 'on' : ''}`} onClick={() => set({ status: 'void', type: '', spare: '' })}>已作废</button></div></div>
        {d && d.count > 0 && <div className="sums"><span>共 <b>{d.count}</b> 笔</span>{d.by.map((x: Row) => <span key={x.type}>{CASH[x.type].name} <b>{money(x.amount)}</b></span>)}</div>}
        <List data={data} onRow={(r) => set({ open: String(r.id) })} onPage={(n) => set({ page: String(n) })} empty={f.q || f.type || f.since ? '没有符合条件的记录' : '还没有收付款记录'}
          columns={[
            { title: '单号', show: (r) => <>{r.no}<span className="sub">{r.date}</span></> }, { title: '业务', show: (r) => <>{r.type_name}{r.item_name && <span className="sub">{r.item_name}</span>}</> }, { title: '往来单位', show: (r) => r.party_name }, { title: '账户', show: (r) => r.funds },
            { title: '金额', num: true, show: (r) => <span className={`strong ${sign(r) > 0 ? 'ok-text' : sign(r) < 0 ? 'bad-text' : ''}`}>{sign(r) > 0 ? '+' : sign(r) < 0 ? '-' : ''}{money(r.amount)}</span> }, { title: '优惠', num: true, show: (r) => (big(r.discount).gt(0) ? money(r.discount) : '') },
            { title: '余款', num: true, show: (r) => r.party && big(r.amount).plus(r.discount).gt(r.used) && r.status === 'done' ? money(big(r.amount).plus(r.discount).minus(r.used).toString()) : '' }, { title: '备注', show: (r) => <>{r.note}{r.doc && <Badge>随单</Badge>}</> }, { title: '经手', show: (r) => r.maker_name }]}
          card={(r) => <><div className="line"><b className="ell">{r.party_name ?? r.item_name ?? r.funds}</b><span className={`amount ${sign(r) > 0 ? 'ok-text' : sign(r) < 0 ? 'bad-text' : ''}`}>{sign(r) > 0 ? '+' : sign(r) < 0 ? '-' : ''}{money(r.amount)}</span></div><div className="line soft"><small>{[r.type_name, r.funds].filter(Boolean).join(' · ')}</small><small>{day(r.date)} {r.maker_name}</small></div>{r.note && <small className="mute">{r.note}</small>}</>} />
      </div>
      {open && <CashCard id={Number(open)} onClose={() => set({ open: '' })} />}
      {fresh && CASH[fresh] && <CashForm type={fresh} onClose={() => set({ new: '' })} />}
      {managing && <Items onClose={() => setManaging(false)} />}
    </Page>
  )
}

function CashCard({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useMe(), { data: c } = useGet<Row>(`/cash/${id}`, undefined, { keep: false })
  const [act, busy] = useSubmit(async (path: string, done: string, body: unknown = {}) => (await post(`/cash/${id}/${path}`, body), await refresh(), toast(done)))
  if (!c) return <Sheet title="收付款" onClose={onClose}><Loading /></Sheet>
  const free = can('cash.edit') && c.status === 'done' && !c.doc, first = c.type.startsWith('pre_')
  return (
    <Sheet title={`${c.type_name} ${c.no}`} onClose={onClose} foot={free && <>
      {!first && <button className="btn warn-line" disabled={busy} onClick={async () => (await ask({ title: `作废这张${c.type_name}？`, body: '账户余额和欠款会退回去，核销过的单会重新变成未结清。', ok: '作废', danger: true })) && act('void', '已作废')}>作废</button>}<span className="push" />
      {c.allocs.length > 0 && <button className="btn" disabled={busy} onClick={() => act('release', '已取消核销')}>取消核销</button>}{c.party && big(c.spare).gt(0) && <button className="btn main" disabled={busy} onClick={() => act('settle', '已核销到最早的单', { auto: true })}>用余款核销</button>}</>}>
      <dl className="facts" style={{ padding: '0 0 14px' }}>
        <div><dt>状态</dt><dd>{c.status === 'void' ? <Badge>已作废</Badge> : <Badge tone="ok">有效</Badge>}</dd></div><div><dt>日期</dt><dd>{c.date}</dd></div>
        {c.party_name && <div><dt>{CASH[c.type].party === 'customer' ? '客户' : '供应商'}</dt><dd><Link to={`/party/${c.party}`}>{c.party_name}</Link></dd></div>}{c.item_name && <div><dt>项目</dt><dd>{c.item_name}</dd></div>}
        <div><dt>金额</dt><dd className="strong">{money(c.amount)}</dd></div>{big(c.discount).gt(0) && <div><dt>优惠</dt><dd>{money(c.discount)}</dd></div>}{c.party && <div><dt>余款</dt><dd>{money(c.spare)}</dd></div>}
        <div><dt>经手</dt><dd>{c.maker_name} {time(c.created_at)}</dd></div>{c.doc_no && <div><dt>随单收付</dt><dd><Link to={`/doc/${c.doc}`}>{c.doc_no}</Link></dd></div>}{c.note && <div className="wide"><dt>备注</dt><dd>{c.note}</dd></div>}
      </dl>
      {first && <p className="soft">启用系统前多付的钱，不影响账户余额。金额填错了，点上面的名字进去，在“修改资料”里改期初欠款。</p>}
      {c.funds.map((x: Row) => <div className="sum-line" key={x.id} style={{ minHeight: 28 }}><span>{x.name}</span><span className="n">{big(x.amount).gt(0) && '+'}{money(x.amount)}</span></div>)}
      {c.allocs.length > 0 && <><h3 style={{ margin: '14px 0 4px' }}>结清了这些单</h3>{c.allocs.map((x: Row) => <div className="sum-line" key={x.id} style={{ minHeight: 30 }}>{x.no ? <Link to={`/doc/${x.id}`}>{x.type_name} {x.no}<span className="mute"> {x.date}</span></Link> : <span>{x.type_name} 同事经手的<span className="mute"> {x.date}</span></span>}<span className="n">{x.type.endsWith('_return') && '抵 '}{money(x.amount)}</span></div>)}</>}
    </Sheet>
  )
}

export type CashFormProps = {
  type: string
  party?: { id: number; name: string }
  doc?: number
  initialMove?: TransferDraftSeed | null
  onClose: () => void
}

/** 收款、付款、退款、日常收支、互转，都用这一个入口；互转表单独立隔离。给了 doc 就只结清那一张单。 */
export function CashForm({ type, party, doc, initialMove, onClose }: CashFormProps) {
  if (type === 'move') return <MoveTransferForm initial={initialMove} onClose={onClose} />
  return <RegularCashForm type={type} party={party} doc={doc} onClose={onClose} />
}

function RegularCashForm({ type, party, doc, onClose }: { type: string; party?: { id: number; name: string }; doc?: number; onClose: () => void }) {
  const k = CASH[type], { today, can } = useMe(), small = useNarrow(), go = useNavigate(), same = useSame<Row>()
  const funds: Row[] = (useGet('/funds').data?.rows ?? []).filter((f: Row) => f.active), home = funds.find((f) => f.is_default) ?? funds[0]
  const [who, setWho] = useState(party ?? null), [pays, setPays] = useState<{ fund: string; amount: string }[]>([{ fund: '', amount: '' }])
  const [f, setF] = useState({ date: '', discount: '', note: '', item: '' }), [pick, setPick] = useState(false), [part, setPart] = useState<Record<number, string>>({}), [key] = useState(newKey), [adding, setAdding] = useState(false)
  const items = useGet(k.item ? '/cash-items' : null), about = useGet<Row>(who ? `/parties/${who.id}` : null, undefined, { fresh: true }), info = about.isFetchedAfterMount ? about.data : undefined, only = doc ? info?.open.find((d: Row) => d.id === doc) : null
  const filled = useRef(false)
  useEffect(() => {      // 对着一张单收款：金额先填好
    if (filled.current || !only) return
    filled.current = true
    setPays([{ fund: '', amount: plain(only.open) }])
    setTimeout(() => document.activeElement?.matches('[data-auto]') && (document.activeElement as HTMLInputElement).select())      // 收得不一样就直接打，盖掉填好的
  }, [only])
  const total = pays.reduce((a, p) => a.plus(big(p.amount)), big(0)), value = total.plus(big(f.discount)), cut = type === 'receive' || type === 'pay'
  const mark = k.party === 'customer' ? (type === 'receive' ? 1 : -1) : type === 'pay' ? 1 : -1      // 这笔钱结清的是欠款单（1）还是退货单（-1），另一种拿来抵减
  const used = ((info?.open ?? []) as Row[]).reduce<ReturnType<typeof big>>((a, d) => (d.owe === mark ? a.plus(big(part[d.id])) : a.minus(big(part[d.id]))), big(0))
  const after = info ? big(info.balance).minus(value.times(mark)) : null
  const save = async () => {
    if (k.party && !who) throw new Error(k.party === 'customer' ? '请选择客户' : '请选择供应商')
    if (k.item && !f.item) throw new Error('请选择收支项目')
    if (value.lte(0)) throw new Error('金额要大于 0')
    const rows = pays.filter((p) => big(p.amount).gt(0)).map((p) => ({ fund: Number(p.fund || home.id), amount: plain(p.amount) }))
    const body = same([who, pays, f, pick, part], () => {
      const allocs = only ? [{ doc, amount: (value.lt(only.open) ? value : big(only.open)).toString() }] : pick ? Object.entries(part).filter(([, a]) => big(a).gt(0)).map(([d, a]) => ({ doc: Number(d), amount: plain(a) })) : []
      return { key, type, date: f.date || null, party: who?.id ?? null, item: Number(f.item) || null, funds: rows, discount: plain(f.discount), allocs, auto: !!k.party && !only && !pick, note: f.note }
    })
    try {
      const r = await post('/cash', body)
      toast(`已保存 ${r.no}`)
    } catch (e) {
      if (!(e instanceof ApiError) || e.body.code !== 'repeated') throw e
      toast(e.message.replace('请在那张单上改', '请作废那张再重新记'), 'bad')      // 上次其实存好了，只是没收到回复，后来又改了内容
      go(`/cash?open=${e.body.id}`)
    }
  }
  return (
    <FormSheet title={{ receive: '收款', refund: '退款给客户', pay: '付款给供应商', pay_back: '供应商退款给我们', expense: '记一笔支出', income: '记一笔收入' }[type]!} wide={pick} onClose={onClose} onSave={save}>
      {k.party && <Field label={k.party === 'customer' ? '客户' : '供应商'} must wide><Combo text={who?.name ?? ''} disabled={!!party} autoFocus={!party && !small} placeholder={k.party === 'customer' ? '选择客户' : '选择供应商'} load={(q, more) => ['/parties', { kind: k.party, q, size: more.size, hot: true }]}
        show={(r) => <span className="opt"><span>{r.name}</span>{!big(r.balance).eq(0) && <span className="side-info">{big(r.balance).gt(0) ? `欠 ${money(r.balance)}` : `余 ${money(big(r.balance).abs().toString())}`}</span>}</span>} onPick={(r) => (setWho({ id: r.id, name: r.name }), setPart({}))} /></Field>}
      {info && <p className="wide soft">{only ? <>这张单还差 <b className="n">{money(only.open)}</b></> : <>{k.party === 'customer' ? '现在欠我们' : '现在我们欠'} <b className="n">{money(info.balance)}</b>{cut && big(info.balance).gt(0) && <button type="button" className="link" style={{ marginLeft: 10 }} onClick={() => setPays([{ ...pays[0], amount: big(info.balance).minus(big(f.discount)).toString() }])}>按全部欠款填</button>}</>}</p>}
      {k.item && <Field label="项目" must wide><span className="row" style={{ flexWrap: 'nowrap' }}><Pick value={f.item} empty="请选择" onChange={(item) => setF({ ...f, item })} options={(items.data?.rows ?? []).filter((i: Row) => i.kind === k.item).map((i: Row) => [i.id, i.name])} /><button type="button" className="icon-btn" aria-label="新建项目" onClick={() => setAdding(true)}><Plus size={17} /></button></span></Field>}
      {pays.map((p, i) => (
        <div className="wide grid" key={i} style={{ gridTemplateColumns: i ? '1fr 1fr 36px' : '1fr 1fr', alignItems: 'end' }}>
          <Field label={k.sign > 0 ? '收到哪个账户' : '从哪个账户付'}><Pick value={p.fund || home?.id} onChange={(fund) => setPays(pays.map((x, n) => (n === i ? { ...x, fund } : x)))} options={funds.map((x) => [x.id, x.balance !== undefined ? `${x.name}（${money(x.balance)}）` : x.name])} /></Field>
          <Field label="金额" must={!i}><Num value={p.amount} placeholder="0.00" data-auto={!i && !!party && !small ? '' : undefined} onChange={(a) => setPays(pays.map((x, n) => (n === i ? { ...x, amount: a } : x)))} /></Field>
          {i > 0 && <button type="button" className="icon-btn" aria-label="去掉这个账户" onClick={() => setPays(pays.filter((_, n) => n !== i))}><Trash2 size={16} /></button>}
        </div>
      ))}
      {pays.length < Math.min(funds.length, 4) && <div className="wide"><button type="button" className="btn tiny" onClick={() => setPays([...pays, { fund: String(funds.find((x) => !pays.some((p) => (p.fund || String(home.id)) === String(x.id)))?.id ?? ''), amount: '' }])}><Plus size={14} />分到几个账户</button></div>}
      {cut && <Field label={type === 'receive' ? '优惠（少收的零头）' : '优惠（供应商少收的）'}><Num value={f.discount} placeholder="0.00" onChange={(discount) => setF({ ...f, discount })} /></Field>}
      <Field label="日期"><Text type="date" value={f.date || today} max={today} onChange={(date) => setF({ ...f, date })} /></Field>
      <Field label="备注" wide={!cut}><Text value={f.note} maxLength={500} onChange={(note) => setF({ ...f, note })} /></Field>
      {after && value.gt(0) && <p className="wide soft">保存后{after.lt(0) ? <>有余款 <b className="n">{money(after.abs().toString())}</b>，下次开单自动抵</> : <>{k.party === 'customer' ? '还欠我们' : '我们还欠'} <b className="n">{money(after.toString())}</b></>}</p>}
      {k.party && !only && info && info.open.length > 0 && <div className="wide">
        <Toggle on={pick} onChange={(on) => (setPick(on), setPart({}))} label="自己选结清哪几张单" hint="不选就从最早的单开始结" />
        {pick && <p className={`tally ${used.gt(value) ? 'bad-text' : 'soft'}`}>已选 <b className="n">{money(used.toString())}</b>{used.gt(value) ? `，比这次的金额多了 ${money(used.minus(value).toString())}` : value.gt(used) ? `，剩下 ${money(value.minus(used).toString())} 存作余款` : '，正好'}</p>}
        {pick && <div className="table-box alloc"><table className="dense"><thead><tr><th>单号</th><th className="r">未结</th><th className="r">这次结多少</th></tr></thead><tbody>{info.open.map((d: Row) => {
          const back = d.owe !== mark, v = part[d.id] ?? ''
          return <tr key={d.id} className={big(v).gt(0) ? 'on' : ''}><td>{d.no ?? '同事经手的单'}<span className="sub">{d.type_name} <span className="nw">{d.date}</span>{back && '，可以抵减'}</span></td><td className="r">{back && '-'}{money(d.open)}</td><td className="r">{back ? <label className="check"><input type="checkbox" checked={big(v).gt(0)} onChange={(e) => setPart({ ...part, [d.id]: e.target.checked ? plain(d.open) : '' })} />抵减</label> : <Num value={v} placeholder="0.00" aria-label={`${d.no ?? d.date} 这次结多少`} onFocus={(e) => (v || setPart({ ...part, [d.id]: value.gt(used) ? (value.minus(used).lt(d.open) ? value.minus(used) : big(d.open)).toString() : '' }), setTimeout(() => e.target.select()))} onChange={(a) => setPart({ ...part, [d.id]: a })} />}</td></tr>
        })}</tbody></table></div>}
      </div>}
      {adding && <ItemForm kind={k.item!} onClose={() => setAdding(false)} onDone={(id) => setF({ ...f, item: String(id) })} />}
      {!can('cash.edit') && <p className="wide bad-text">你没有登记收付款的权限</p>}
    </FormSheet>
  )
}

function ItemForm({ kind, item, onClose, onDone }: { kind: string; item?: Row; onClose: () => void; onDone?: (id: number) => void }) {
  const [name, setName] = useState(item?.name ?? ''), [active, setActive] = useState(item?.active ?? true)
  return <FormSheet title={item ? '修改项目' : kind === 'expense' ? '新建支出项目' : '新建收入项目'} onClose={onClose} onSave={async () => {
    const r = item ? await put(`/cash-items/${item.id}`, { kind, name, active }) : await post('/cash-items', { kind, name })
    onDone?.(r.id)
  }}><Field label="名称" wide><Text value={name} autoFocus maxLength={40} onChange={setName} /></Field>{item && <div className="wide"><Toggle label="在用" on={active} onChange={setActive} /></div>}</FormSheet>
}

function Items({ onClose }: { onClose: () => void }) {
  const { data } = useGet('/cash-items', { active: 'false' }), [form, setForm] = useState<{ kind: string; item?: Row } | null>(null)
  return <Sheet title="收支项目" onClose={onClose}>{[['expense', '支出'], ['income', '收入']].map(([kind, t]) => <div key={kind} style={{ marginBottom: 16 }}><div className="line"><h3>{t}</h3><button className="btn tiny" onClick={() => setForm({ kind })}><Plus size={14} />添加</button></div>
    {(data?.rows ?? []).filter((i: Row) => i.kind === kind).map((i: Row) => <div className="sum-line" key={i.id}><span style={{ color: 'inherit' }}>{i.name} {!i.active && <Badge>停用</Badge>}</span><button className="icon-btn" aria-label={`修改 ${i.name}`} onClick={() => setForm({ kind, item: i })}><Pencil size={15} /></button></div>)}</div>)}
    {form && <ItemForm {...form} onClose={() => setForm(null)} />}</Sheet>
}

export function Funds() {
  const { can, today, own } = useMe(), [f, set, page] = useFilters({ fund: '', since: '', until: '' }), funds = useGet('/funds'), data = useGet('/funds/moves', { ...f, page, size: 30 }), d = data.data
  const [form, setForm] = useState<{ what: string; fund?: Row } | null>(null), rows: Row[] = funds.data?.rows ?? []
  return (
    <Page title="资金账户" actions={<><Link className="btn" to="/funds/transfers">调拨记录</Link><MoneyExport kind="funds" disabled={!funds.data || !!funds.error} />{can('cash.edit') && <button className="btn" onClick={() => setForm({ what: 'move' })}><ArrowLeftRight size={16} />互转</button>}{can('setting.edit') && <button className="btn main" onClick={() => setForm({ what: 'fund' })}><Plus size={16} />新建账户</button>}</>}>
      <div className="stats" style={{ marginBottom: 16 }}>
        <button className="stat" onClick={() => set({ fund: '' })} style={f.fund ? undefined : { borderColor: 'var(--main)' }}><span>全部账户</span><b>{own ? '本人经手范围' : money(rows.reduce((a, r) => a.plus(big(r.balance)), big(0)).toString())}</b></button>
        {rows.filter((r) => r.active).map((r) => <button className="stat" key={r.id} onClick={() => set({ fund: String(r.id) })} style={f.fund === String(r.id) ? { borderColor: 'var(--main)' } : undefined}><span>{r.name}{r.is_default && '（默认）'}</span>{!own && <b className={big(r.balance).lt(0) ? 'bad-text' : ''}>{money(r.balance)}</b>}</button>)}
      </div>
      <div className="card">
        <div className="filters"><MoneyExport kind="fund-moves" params={f} disabled={!d || !!data.error} /><h2>{rows.find((r) => String(r.id) === f.fund)?.name ?? '全部账户'}流水</h2><Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} /><span className="push" />
          {f.fund && can('setting.edit') && <>{!own && <button className="btn" onClick={() => setForm({ what: 'adjust', fund: rows.find((r) => String(r.id) === f.fund) })}>余额不对，调整</button>}<button className="btn" onClick={() => setForm({ what: 'fund', fund: rows.find((r) => String(r.id) === f.fund) })}><Pencil size={15} />修改</button></>}</div>
        {d && d.count > 0 && <div className="sums"><span>收入 <b>{money(d.income)}</b></span><span>支出 <b>{money(d.outgo)}</b></span></div>}
        <List data={data} to={(r) => (r.cash ? `/cash?open=${r.cash}` : null)} onPage={(n) => set({ page: String(n) })} empty="没有流水"
          columns={[{ title: '日期', show: (r) => <>{r.date}{r.at && <span className="sub">记于 {time(r.at)}</span>}</> }, { title: '账户', show: (r) => r.fund_name }, { title: '业务', show: (r) => <>{r.name}<span className="sub">{r.no}</span></> }, { title: '对方或项目', show: (r) => r.party_name ?? r.item_name }, { title: '备注', show: (r) => r.note },
            { title: '金额', num: true, show: (r) => <span className={`strong ${big(r.amount).lt(0) ? 'bad-text' : 'ok-text'}`}>{big(r.amount).gt(0) && '+'}{money(r.amount)}</span> }, ...(!own ? [{ title: '余额', num: true, show: (r: Row) => money(r.after) }] : [])]}
          card={(r) => <><div className="line"><b className="ell">{r.party_name ?? r.item_name ?? r.name}</b><span className={`amount ${big(r.amount).lt(0) ? 'bad-text' : 'ok-text'}`}>{big(r.amount).gt(0) && '+'}{money(r.amount)}</span></div><div className="line soft"><small>{r.fund_name} · {r.name}</small>{!own && <small>余 {money(r.after)}</small>}</div><small className="mute">{r.date} {r.note}</small></>} />
      </div>
      {form?.what === 'move' && <CashForm type="move" onClose={() => setForm(null)} />}
      {form?.what === 'fund' && <FundForm fund={form.fund} onClose={() => setForm(null)} />}
      {form?.what === 'adjust' && <Adjust fund={form.fund!} onClose={() => setForm(null)} />}
    </Page>
  )
}

function FundForm({ fund, onClose }: { fund?: Row; onClose: () => void }) {
  const [f, setF] = useState({ name: fund?.name ?? '', note: fund?.note ?? '', is_default: fund?.is_default ?? false, active: fund?.active ?? true, opening: '' })
  return (
    <FormSheet title={fund ? '修改账户' : '新建账户'} onClose={onClose} onSave={() => (fund ? put(`/funds/${fund.id}`, { ...f, opening: '0' }) : post('/funds', { ...f, opening: plain(f.opening) }))}>
      <Field label="名称" must><Text value={f.name} autoFocus maxLength={40} placeholder="例如：建行卡" onChange={(name) => setF({ ...f, name })} /></Field>
      {fund ? <Field label="备注"><Text value={f.note} maxLength={200} onChange={(note) => setF({ ...f, note })} /></Field> : <Field label="里面现在有多少钱"><Num minus value={f.opening} onChange={(opening) => setF({ ...f, opening })} /></Field>}
      <div className="wide"><Toggle label="默认账户" hint="开单收付款时先选它" on={f.is_default} disabled={fund?.is_default} onChange={(is_default) => setF({ ...f, is_default })} />{fund && <Toggle label="在用" on={f.active} disabled={fund.is_default} onChange={(active) => setF({ ...f, active })} />}</div>
    </FormSheet>
  )
}

function Adjust({ fund, onClose }: { fund: Row; onClose: () => void }) {
  const [x, setX] = useState(''), [note, setNote] = useState(''), diff = big(x).minus(fund.balance)
  return <FormSheet title={`调整${fund.name}余额`} onClose={onClose} onSave={async () => {
    if (x === '') throw new Error('请填实际余额')
    await post(`/funds/${fund.id}/adjust`, { balance: plain(x), note })
  }}><p className="wide soft">系统里是 <b className="n">{money(fund.balance)}</b>。填上实际有多少，差额会记一笔流水。</p><Field label="实际余额" must><Num minus value={x} autoFocus onChange={setX} /></Field><Field label="原因"><Text value={note} maxLength={200} placeholder="例如：银行手续费" onChange={setNote} /></Field>{x !== '' && <p className="wide">差额 <b className={`n ${diff.lt(0) ? 'bad-text' : 'ok-text'}`}>{diff.gt(0) && '+'}{money(diff.toString())}</b></p>}</FormSheet>
}
