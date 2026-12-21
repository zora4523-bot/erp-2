import { Ban, Check, Plus, Trash2, Undo2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link } from 'react-router'
import { newKey, post, refresh, useGet, type Row } from '../api'
import { big, day, half, money, plain, qty, time } from '../format'
import { STATUS } from '../kinds'
import { useMe } from '../session'
import { ask, Badge, Combo, Empty, Field, List, Loading, Num, Page, Pick, Range, Search, Sheet, Text, toast, useFilters, useNarrow, useSame, useSubmit, type Column } from '../ui'

const STATES: [string, string][] = [['', '全部'], ['draft', '未审核'], ['done', '已审核'], ['void', '已作废']]

export default function Exchange() {
  const { can, today } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({ q: '', status: '', since: '', until: '', warehouse: '', party: '', party_name: '', open: '', create: '' })
  const { party_name, open, create, ...params } = f
  const data = useGet('/exchanges', { ...params, page, size: 20 }, { keep: false }), d = data.data
  const homes = useGet('/warehouses')
  const canUse = can('sale.view') && can('sale.edit') && can('stock.view') && can('stock.edit')
  const [act, busy] = useSubmit(async (id: number, what: string, done: string) => {
    await post(`/exchanges/${id}/act`, { do: what })
    await refresh()
    toast(done)
  })
  const runAct = async (r: Row, what: string) => {
    if (what === 'unapprove' && !(await ask({ title: `反审核 ${r.no}？`, body: '库存和实收积分将退回审核前，可重新审核或作废。', ok: '反审核', danger: true }))) return
    if (what === 'void' && !(await ask({ title: `作废 ${r.no}？`, body: r.status === 'done' ? '库存和实收积分将退回，作废后不能恢复。' : '作废后不能恢复。', ok: '作废', danger: true }))) return
    await act(r.id, what, { approve: '已审核', unapprove: '已退回草稿', void: '已作废' }[what]!)
  }
  const columns: Column[] = [
    { title: '单号', show: (r) => <><span className="link">{r.no}</span><span className="sub">{r.date}</span></> },
    { title: '客户', show: (r) => <>{r.party_name}{r.available_points != null && <span className="sub">可用 {money(r.available_points)}</span>}</> },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '商品', show: (r) => <><span>{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>{r.note && <span className="sub">{r.note}</span>}</> },
    { title: '数量', num: true, show: (r) => qty(r.qty) },
    { title: '单据积分', num: true, show: (r) => money(r.doc_points) },
    { title: '实际积分', num: true, show: (r) => money(r.actual_points) },
    { title: '实收积分', num: true, show: (r) => <><span className="strong">{money(r.paid_points)}</span>{big(r.doc_points).gt(r.paid_points) && <span className="sub">优惠 -{money(big(r.doc_points).minus(r.paid_points).toString())}</span>}</> },
    { title: '状态', show: (r) => <Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge> },
    { title: '操作', show: (r) => <span className="row" onClick={(e) => e.stopPropagation()}>
      {r.can?.approve && <button className="btn tiny main" disabled={busy} onClick={() => runAct(r, 'approve')}>审核</button>}
      {r.can?.unapprove && <button className="btn tiny" disabled={busy} onClick={() => runAct(r, 'unapprove')}>反审核</button>}
      {r.can?.void && <button className="btn tiny warn-line" disabled={busy} onClick={() => runAct(r, 'void')}>作废</button>}
    </span> },
  ]
  return (
    <Page title="积分兑换" actions={canUse && <button className="btn main" onClick={() => set({ create: '1' })}><Plus size={16} />{small ? '新开' : '新开兑换单'}</button>}>
      <div className="card">
        <div className="filters">
          <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、客户、商品、备注" />
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <div className="chips">{STATES.map(([v, t]) => <button key={v} className={`chip ${f.status === v ? 'on' : ''}`} onClick={() => set({ status: v })}>{t}</button>)}</div>
          <Pick aria-label="仓库" value={f.warehouse} onChange={(warehouse) => set({ warehouse })} empty="全部仓库" options={(homes.data?.rows ?? []).map((w: Row) => [w.id, w.name])} />
          <Combo text={party_name} placeholder="全部客户" load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size }]} show={(r) => r.name}
            onPick={(r) => set({ party: String(r.id), party_name: r.name })} onClear={() => set({ party: '', party_name: '' })} />
        </div>
        {d && (d.count > 0 || d.party_points != null) && (
          <div className="sums">
            <span>共 <b>{d.count}</b> 张（已审核 <b>{d.approved_count}</b>）</span>
            <span>已审核单据积分 <b>{money(d.doc_points)}</b></span>
            <span>已审核实际积分 <b>{money(d.actual_points)}</b></span>
            <span>已审核实收积分 <b>{money(d.paid_points)}</b></span>
            {d.party_points != null && <span>客户可用积分 <b>{money(d.party_points)}</b></span>}
          </div>
        )}
        <List data={data} columns={columns} onRow={(r) => set({ open: String(r.id) })} onPage={(n) => set({ page: String(n) })}
          empty={f.q || f.status || f.since || f.warehouse || f.party ? '没有符合条件的兑换单' : '还没有积分兑换单'}
          emptyAction={canUse && !f.q && !f.status && <button className="btn main" onClick={() => set({ create: '1' })}>开第一张兑换单</button>}
          card={(r) => <>
            <div className="line"><b className="ell">{r.party_name}</b><span className="amount">实收 {money(r.paid_points)}</span></div>
            <div className="line soft"><span className="ell">{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span><Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge></div>
            <div className="line soft"><small>单据 {money(r.doc_points)} · 实际 {money(r.actual_points)}</small><small>{r.available_points != null ? `可用 ${money(r.available_points)}` : ''}</small></div>
            <div className="line mute"><small>{r.no} · {r.warehouse_name}</small><small>{day(r.date)} {r.maker_name}</small></div>
          </>} />
      </div>
      {open && <ExchangeDetail id={Number(open)} onClose={() => set({ open: '' })} />}
      {create && <ExchangeForm onClose={() => set({ create: '' })} onSaved={(id) => set({ create: '', open: String(id) })} />}
    </Page>
  )
}

function ExchangeDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const small = useNarrow(), { data: d, error } = useGet<Row>(`/exchanges/${id}`, undefined, { keep: false })
  const [act, busy] = useSubmit(async (what: string, done: string) => {
    await post(`/exchanges/${id}/act`, { do: what })
    await refresh()
    toast(done)
  })
  const risky = async (what: string, title: string, body: string, ok: string, done: string) =>
    (await ask({ title, body, ok, danger: true })) && act(what, done)
  if (error) return <Sheet title="积分兑换单" onClose={onClose}><Empty text={error.message} /></Sheet>
  if (!d) return <Sheet title="积分兑换单" onClose={onClose}><Loading /></Sheet>
  return (
    <Sheet title={`积分兑换 ${d.no}`} wide onClose={onClose} foot={<>
      {d.can.void && <button className="btn warn-line" disabled={busy} onClick={() => risky('void', '作废这张兑换单？', d.status === 'done' ? '库存和实收积分都会退回，作废后不能恢复。' : '作废后不能恢复。', '作废', '已作废')}><Ban size={15} />作废</button>}
      {d.can.unapprove && <button className="btn" disabled={busy} onClick={() => risky('unapprove', '反审核这张兑换单？', '库存和实收积分都会退回草稿状态。', '反审核', '已退回草稿')}><Undo2 size={15} />反审核</button>}
      <span className="push" />
      {d.can.approve && <button className="btn main" disabled={busy} onClick={() => act('approve', '已审核')}><Check size={16} />审核</button>}
      <button className="btn" onClick={onClose}>关闭</button>
    </>}>
      <dl className="facts" style={{ padding: '0 0 12px' }}>
        <div><dt>状态</dt><dd><Badge tone={STATUS[d.status][1]}>{STATUS[d.status][0]}</Badge></dd></div>
        <div><dt>日期</dt><dd>{d.date}</dd></div>
        <div><dt>客户</dt><dd><Link to={`/party/${d.party}`}>{d.party_name}</Link></dd></div>
        <div><dt>当前可用积分</dt><dd className="strong">{d.available_points != null ? money(d.available_points) : '—'}</dd></div>
        <div><dt>仓库</dt><dd>{d.warehouse_name}</dd></div>
        <div><dt>制单</dt><dd>{d.maker_name} {time(d.created_at)}</dd></div>
        {d.approver_name && <div><dt>审核</dt><dd>{d.approver_name} {time(d.approved_at)}</dd></div>}
        {d.note && <div className="wide"><dt>备注</dt><dd>{d.note}</dd></div>}
      </dl>
      {small ? <div className="cards">{d.lines.map((x: Row) => (
        <div className="card-row" key={x.n}>
          <div className="line"><b>{x.name}</b><span className="amount">{money(x.points)}</span></div>
          <div className="line soft"><small>{qty(x.qty)} {x.unit} × {plain(x.unit_points)} 积分/{x.unit}</small>{x.spec && <small>{x.spec}</small>}</div>
          {x.note && <small className="mute">{x.note}</small>}
        </div>
      ))}</div> : <div className="table-box"><table className="dense">
        <thead><tr><th style={{ width: 38 }}>#</th><th>商品</th><th className="r">数量</th><th className="r">每单位积分</th><th className="r">行积分</th></tr></thead>
        <tbody>{d.lines.map((x: Row) => (
          <tr key={x.n}><td className="mute">{x.n}</td><td>{x.name}<span className="sub">{[x.spec, x.code, x.note].filter(Boolean).join(' · ')}</span></td>
            <td className="r">{qty(x.qty)} {x.unit}</td><td className="r">{plain(x.unit_points)}</td><td className="r strong">{money(x.points)}</td></tr>
        ))}</tbody>
      </table></div>}
      <div className="sum-box" style={{ paddingInline: 0 }}>
        <div className="sum-line"><span>单据积分</span><span className="n">{money(d.doc_points)}</span></div>
        {big(d.discount_points).gt(0) && <div className="sum-line"><span>整单优惠（一次性优惠，无应收）</span><span className="n ok-text">-{money(d.discount_points)}</span></div>}
        <div className="sum-line"><span>实际积分</span><span className="n">{money(d.actual_points)}</span></div>
        {big(d.waive_points).gt(0) && <div className="sum-line"><span>实收减免（一次性优惠，不欠分）</span><span className="n ok-text">-{money(d.waive_points)}</span></div>}
        <div className="sum-line total"><span>实收积分</span><b>{money(d.paid_points)}</b></div>
      </div>
    </Sheet>
  )
}

type DraftLine = { uid: string; product: number; name: string; spec: string; unit: string; stock: string; qty: string; unit_points: string; note: string }
const linePts = (l: DraftLine) => half(big(l.qty).times(big(l.unit_points)), 2)

function LineRows({ lines, small, onEdit, onDrop }: { lines: DraftLine[]; small: boolean; onEdit: (u: string, x: Partial<DraftLine>) => void; onDrop: (u: string) => void }) {
  if (!lines.length) return <p className="soft" style={{ padding: '10px 0' }}>请选择要兑换的商品（按基本单位出库）。</p>
  if (small) return <div className="cards">{lines.map((l) => (
    <div className="m-line" key={l.uid}>
      <div className="line"><b>{l.name}</b><button type="button" className="icon-btn" aria-label="删除" onClick={() => onDrop(l.uid)}><Trash2 size={16} /></button></div>
      <div className="line soft"><small>{[l.spec, `基本单位：${l.unit}`, `库存 ${qty(l.stock)}`].filter(Boolean).join(' · ')}</small><b className="n">{money(linePts(l).toString())}</b></div>
      <div className="row">
        <Field label={`数量(${l.unit})`}><Num places={6} value={l.qty} onChange={(v) => onEdit(l.uid, { qty: v })} /></Field>
        <Field label="每单位积分"><Num places={4} value={l.unit_points} placeholder="0" onChange={(v) => onEdit(l.uid, { unit_points: v })} /></Field>
      </div>
      <div style={{ marginTop: 8 }}><Text value={l.note} maxLength={200} placeholder="行备注（可选）" onChange={(note) => onEdit(l.uid, { note })} /></div>
    </div>
  ))}</div>
  return <div className="table-box"><table className="dense lines">
    <thead><tr><th>#</th><th className="c-name">商品</th><th className="r c-qty">数量</th><th className="r c-price">每单位积分</th><th className="r c-sum">行积分</th><th className="c-note">备注</th><th className="c-x" /></tr></thead>
    <tbody>{lines.map((l, i) => (
      <tr key={l.uid}>
        <td>{i + 1}</td>
        <td>{l.name}<span className="sub">{[l.spec, `单位 ${l.unit}`, `库存 ${qty(l.stock)}`].filter(Boolean).join(' · ')}</span></td>
        <td><Num places={6} value={l.qty} aria-label={`${l.name}数量`} onChange={(v) => onEdit(l.uid, { qty: v })} /></td>
        <td><Num places={4} value={l.unit_points} placeholder="0" aria-label={`${l.name}每单位积分`} onChange={(v) => onEdit(l.uid, { unit_points: v })} /></td>
        <td className="r strong">{money(linePts(l).toString())}</td>
        <td><Text value={l.note} maxLength={200} placeholder="备注" onChange={(note) => onEdit(l.uid, { note })} /></td>
        <td><button type="button" className="icon-btn" aria-label="删除" onClick={() => onDrop(l.uid)}><Trash2 size={16} /></button></td>
      </tr>
    ))}</tbody>
  </table></div>
}

function ExchangeForm({ onClose, onSaved }: { onClose: () => void; onSaved: (id: number) => void }) {
  const { can, settings, today, company } = useMe(), small = useNarrow(), same = useSame<Row>(), dirty = useRef(false)
  const homes: Row[] = (useGet('/warehouses').data?.rows ?? []).filter((w: Row) => w.active && (!company.warehouses || company.warehouses.includes(w.id)))
  const home = homes.find((w) => w.is_default) ?? homes[0]
  const [who, setWho] = useState<{ id: number; name: string } | null>(null)
  const [wh, setWh] = useState(''), [date, setDate] = useState(''), [note, setNote] = useState('')
  const [lines, setLines] = useState<DraftLine[]>([]), [actualIn, setActualIn] = useState(''), [paidIn, setPaidIn] = useState('')
  const [key] = useState(newKey)
  const whId = Number(wh || home?.id || 0)
  const ptsQ = useGet<Row>(who ? `/retail/points/${who.id}` : null, undefined, { keep: false, fresh: true })
  const avail = ptsQ.data ? big(ptsQ.data.points) : null
  const canDiscount = can('price.edit'), canApprove = can('stock.approve') || (!!settings.auto_approve && can('stock.edit'))
  const docPts = lines.reduce((a, l) => a.plus(linePts(l)), big(0))
  const actualPts = canDiscount && actualIn !== '' ? big(actualIn) : docPts
  const paidPts = canDiscount && paidIn !== '' ? big(paidIn) : actualPts
  const discPts = docPts.minus(actualPts), waivePts = actualPts.minus(paidPts)
  const addProduct = (r: Row) => {
    dirty.current = true
    setLines((all) => [...all, { uid: Math.random().toString(36).slice(2), product: r.id, name: r.name, spec: r.spec ?? '', unit: r.unit, stock: r.stock ?? '0', qty: '1', unit_points: '', note: '' }])
  }
  const [submit, busy] = useSubmit(async (approve: boolean) => {
    if (!who) throw new Error('请选择已建档客户')
    if (!whId) throw new Error('请选择仓库')
    if (!lines.length) throw new Error('请至少选择一个兑换商品')
    for (let i = 0; i < lines.length; i++) {
      if (big(lines[i].qty).lte(0)) throw new Error(`第 ${i + 1} 行数量要大于 0`)
      if (big(lines[i].unit_points).lte(0) || linePts(lines[i]).lte(0)) throw new Error(`第 ${i + 1} 行每单位积分要大于 0`)
    }
    if (actualPts.lte(0) || actualPts.gt(docPts)) throw new Error('实际积分须大于 0 且不能超过单据积分')
    if (paidPts.lte(0) || paidPts.gt(actualPts)) throw new Error('实收积分须大于 0 且不能超过实际积分')
    const body = same([who.id, whId, date, note, lines, actualIn, paidIn, approve], () => ({
      key, party: who.id, warehouse: whId, date: date || null, note, approve,
      actual_points: actualPts.toFixed(2), paid_points: paidPts.toFixed(2),
      lines: lines.map((l) => ({ product: l.product, unit: l.unit, qty: plain(l.qty), unit_points: plain(l.unit_points), note: l.note })),
    }))
    const r = await post('/exchanges', body)
    await refresh()
    toast(`已保存 ${r.no}`)
    onSaved(r.id)
  })
  const leave = async () => (!dirty.current || (await ask({ title: '不保存就关掉吗？', body: '刚才填的内容会丢掉。', ok: '关掉', danger: true }))) && onClose()
  return (
    <Sheet title="新开积分兑换单" wide onClose={onClose} onLeave={leave} foot={<>
      <button className="btn" onClick={leave}>取消</button><span className="push" />
      <button className="btn" disabled={busy} onClick={() => submit(false)}>{busy ? '保存中…' : '存草稿'}</button>
      {canApprove && <button className="btn main" disabled={busy} onClick={() => submit(true)}>{busy ? '保存中…' : '保存并审核'}</button>}
    </>}>
      <div className="grid" onInput={() => (dirty.current = true)}>
        <Field label="客户（仅已建档客户）" must>
          <Combo text={who?.name ?? ''} placeholder="选择客户" load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size, hot: true }]}
            show={(r) => <span className="opt"><span>{r.name}{r.is_default && <small>散客不可兑换</small>}</span>{r.phone && <span className="side-info">{r.phone}</span>}</span>}
            onPick={(r) => (r.is_default ? toast('散客不能兑换积分，请选择已建档客户', 'bad') : (dirty.current = true, setWho({ id: r.id, name: r.name })))} />
        </Field>
        <Field label="仓库" must><Pick value={whId || ''} empty={homes.length ? undefined : '无可用仓库'} onChange={(v) => (dirty.current = true, setWh(v))} options={homes.map((w) => [w.id, w.name])} /></Field>
        <Field label="日期"><Text type="date" value={date || today} max={today} onChange={(v) => (dirty.current = true, setDate(v))} /></Field>
        <Field label="备注"><Text value={note} maxLength={500} placeholder="可选" onChange={(v) => (dirty.current = true, setNote(v))} /></Field>
      </div>
      {who && <p className="soft" style={{ margin: '10px 0' }}>当前可用积分：<b className="n">{ptsQ.isPending ? '查询中…' : avail ? money(avail.toString()) : '—'}</b>（不能欠分）</p>}
      <div className="add-line" style={{ paddingInline: 0 }}>
        <Combo text="" keep placeholder="搜索商品添加（基本单位）" load={(q, more) => ['/products', { q, warehouse: whId || undefined, size: more.size, hot: true }]}
          show={(r) => <span className="opt"><span>{r.name}{r.spec && <small>{r.spec}</small>}</span><span className="side-info">库存 {qty(r.stock)} {r.unit}</span></span>}
          onPick={addProduct} />
      </div>
      <LineRows lines={lines} small={small} onEdit={(u, x) => (dirty.current = true, setLines((all) => all.map((l) => (l.uid === u ? { ...l, ...x } : l))))}
        onDrop={(u) => (dirty.current = true, setLines((all) => all.filter((l) => l.uid !== u)))} />
      <div className="sum-box" style={{ paddingInline: 0 }}>
        <div className="sum-line"><span>单据积分（自动合计）</span><span className="n strong">{money(docPts.toString())}</span></div>
        <div className="sum-line"><span>优惠后实际积分{!canDiscount && <small className="mute">（需改价权限）</small>}</span>
          <Num value={actualIn} disabled={!canDiscount} placeholder={docPts.toFixed(2)} onChange={(v) => (dirty.current = true, setActualIn(v))} /></div>
        <div className="sum-line"><span>实收积分（0&lt;实收≤实际≤单据）</span>
          <Num value={paidIn} disabled={!canDiscount} placeholder={actualPts.toFixed(2)} onChange={(v) => (dirty.current = true, setPaidIn(v))} /></div>
        {discPts.gt(0) && <div className="sum-line"><span>整单优惠（一次性优惠，无应收）</span><span className="n ok-text">-{money(discPts.toString())}</span></div>}
        {waivePts.gt(0) && <div className="sum-line"><span>实收减免（一次性优惠，不欠分）</span><span className="n ok-text">-{money(waivePts.toString())}</span></div>}
        {avail && paidPts.gt(0) && (paidPts.gt(avail)
          ? <p className="bad-text" style={{ marginTop: 6 }}>实收积分超出当前可用积分（还差 {money(paidPts.minus(avail).toString())}），不能欠分</p>
          : <p className="soft" style={{ marginTop: 6 }}>审核后预计剩余积分：<b className="n">{money(avail.minus(paidPts).toString())}</b></p>)}
      </div>
    </Sheet>
  )
}
