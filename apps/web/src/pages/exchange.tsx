import { OutboundTrace } from '../features/OutboundTrace'
import { Ban, Barcode, Check, Copy, Download, Plus, Trash2, Undo2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { Scan } from '../mobile'
import { api, ApiError, download, newKey, post, query, refresh, useGet, type Row } from '../api'
import ExchangeImport from '../features/exchange/ExchangeImport'
import { mergeImportedLines, type ExchangePreviewRow } from '../features/exchange/import-model'
import {
  buildCopyPlan,
  createScanController,
  createSubmitGuard,
  isCtrlQ,
  linePts,
  mergeScannedProduct,
  resolveExactBarcode,
  shouldTriggerDraftShortcut,
  type DraftLine,
  type ExchangeDraftSeed,
  type ProductCandidate,
  type SourceExchangeDetail,
} from '../features/exchange/model'
import { big, day, money, plain, qty, time } from '../format'
import { STATUS } from '../kinds'
import { useMe } from '../session'
import { ask, Badge, Combo, Empty, Field, List, Loading, Num, Page, Pick, Range, Search, Sheet, Text, toast, useFilters, useNarrow, useSame, useSubmit, type Column } from '../ui'

const STATES: [string, string][] = [['', '全部'], ['draft', '未审核'], ['done', '已审核'], ['void', '已作废']]

export default function Exchange() {
  const { can, today, company, own } = useMe(), small = useNarrow()
  const [f, set, page] = useFilters({
    q: '',
    status: '',
    since: '',
    until: '',
    warehouse: '',
    party: '',
    party_name: '',
    product: '',
    product_name: '',
    maker: '',
    open: '',
    create: '',
  })
  const [copySeed, setCopySeed] = useState<ExchangeDraftSeed | null>(null)
  const { party_name, product_name, open, create, ...params } = f
  const data = useGet('/exchanges', { ...params, page, size: 20 }, { keep: false }), d = data.data
  const homes = useGet('/warehouses')
  const people = useGet(!own ? '/members' : null)
  const visibleHomes: Row[] = (homes.data?.rows ?? []).filter((w: Row) => !company.warehouses || company.warehouses.includes(w.id))
  const canUse = can('sale.view') && can('sale.edit') && can('stock.view') && can('stock.edit')
  const [runExport, exporting] = useSubmit(async () => {
    await download('/exchanges/export', params)
  })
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
  const filtered = !!(f.q || f.status || f.since || f.until || f.warehouse || f.party || f.product || f.maker)
  const columns: Column[] = [
    { title: '单号', show: (r) => <><span className="link">{r.no}</span><span className="sub">{r.date}</span></> },
    { title: '客户', show: (r) => <>{r.party_name}{r.available_points != null && <span className="sub">可用 {money(r.available_points)}</span>}</> },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '商品', show: (r) => <><span>{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span>{r.note && <span className="sub">{r.note}</span>}</> },
    { title: '数量', num: true, show: (r) => qty(r.qty) },
    { title: '单据积分', num: true, show: (r) => money(r.doc_points) },
    { title: '实际积分', num: true, show: (r) => money(r.actual_points) },
    { title: '实收积分', num: true, show: (r) => <><span className="strong">{money(r.paid_points)}</span>{big(r.doc_points).gt(r.paid_points) && <span className="sub">优惠 -{money(big(r.doc_points).minus(r.paid_points).toString())}</span>}</> },
    { title: '制单', show: (r) => r.maker_name },
    { title: '状态', show: (r) => <Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge> },
    { title: '操作', show: (r) => <span className="row" onClick={(e) => e.stopPropagation()}>
      {r.can?.approve && <button className="btn tiny main" disabled={busy} onClick={() => runAct(r, 'approve')}>审核</button>}
      {r.can?.unapprove && <button className="btn tiny" disabled={busy} onClick={() => runAct(r, 'unapprove')}>反审核</button>}
      {r.can?.void && <button className="btn tiny warn-line" disabled={busy} onClick={() => runAct(r, 'void')}>作废</button>}
    </span> },
  ]
  const openCreate = () => {
    setCopySeed(null)
    set({ open: '', create: '1' })
  }
  return (
    <Page
      title="积分兑换"
      actions={canUse && <>
        <button
          type="button"
          className="btn"
          aria-label="导出积分兑换"
          disabled={exporting || data.isFetching || !!data.error || !d?.count}
          onClick={() => runExport()}
        >
          <Download size={16} />
          {exporting ? (small ? '导出中' : '导出中…') : '导出'}
        </button>
        <button type="button" className="btn main" onClick={openCreate}><Plus size={16} />{small ? '新开' : '新开兑换单'}</button>
      </>}
    >
      <div className="card">
        <div className="filters">
          <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、客户、商品、制单、备注" />
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <div className="chips">{STATES.map(([v, t]) => <button key={v} className={`chip ${f.status === v ? 'on' : ''}`} onClick={() => set({ status: v })}>{t}</button>)}</div>
          <Pick aria-label="仓库" value={f.warehouse} onChange={(warehouse) => set({ warehouse })} empty="全部仓库" options={visibleHomes.map((w: Row) => [w.id, w.name])} />
          <Combo text={party_name} placeholder="全部客户" load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size }]} show={(r) => r.name}
            onPick={(r) => set({ party: String(r.id), party_name: r.name })} onClear={() => set({ party: '', party_name: '' })} />
          <Combo
            text={product_name}
            placeholder="全部商品"
            load={(q, more) => ['/products', { q, size: more.size }]}
            show={(r) => <span className="opt"><span>{r.name}{r.spec && <small>{r.spec}</small>}</span>{r.code && <span className="side-info">{r.code}</span>}</span>}
            onPick={(r) => set({ product: String(r.id), product_name: r.name })}
            onClear={() => set({ product: '', product_name: '' })}
          />
          {!own && (
            <Pick
              aria-label="制单人"
              value={f.maker}
              onChange={(maker) => set({ maker })}
              empty="全部制单人"
              options={(people.data?.rows ?? []).map((m: Row) => [m.account, m.active ? m.name : `${m.name}（停用）`])}
            />
          )}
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
          empty={filtered ? '没有符合条件的兑换单' : '还没有积分兑换单'}
          emptyAction={canUse && !filtered && <button className="btn main" onClick={openCreate}>开第一张兑换单</button>}
          card={(r) => <>
            <div className="line"><b className="ell">{r.party_name}</b><span className="amount">实收 {money(r.paid_points)}</span></div>
            <div className="line soft"><span className="ell">{r.brief}{r.lines > 3 && ` 等 ${r.lines} 种`}</span><Badge tone={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge></div>
            <div className="line soft"><small>单据 {money(r.doc_points)} · 实际 {money(r.actual_points)}</small><small>{r.available_points != null ? `可用 ${money(r.available_points)}` : ''}</small></div>
            <div className="line mute"><small>{r.no} · {r.warehouse_name}</small><small>{day(r.date)} {r.maker_name}</small></div>
          </>} />
      </div>
      {open && !create && (
        <ExchangeDetail
          id={Number(open)}
          canCreate={canUse}
          onClose={() => set({ open: '' })}
          onCopy={(seed) => {
            setCopySeed(seed)
            set({ open: '', create: '1' })
          }}
        />
      )}
      {create && (
        <ExchangeForm
          key={copySeed ? `copy:${copySeed.sourceId}:${copySeed.nonce}` : 'new'}
          initial={copySeed}
          onClose={() => {
            setCopySeed(null)
            set({ create: '' })
          }}
          onSaved={(id) => {
            setCopySeed(null)
            set({ create: '', open: String(id) })
          }}
        />
      )}
    </Page>
  )
}

function ExchangeDetail({ id, canCreate, onClose, onCopy }: { id: number; canCreate: boolean; onClose: () => void; onCopy: (seed: ExchangeDraftSeed) => void }) {
  const { can, company } = useMe(), small = useNarrow()
  const { data: d, error } = useGet<Row>(`/exchanges/${id}`, undefined, { keep: false })
  const homesQ = useGet('/warehouses')
  const allowedHomes: Row[] = (homesQ.data?.rows ?? []).filter((w: Row) => w.active && (!company.warehouses || company.warehouses.includes(w.id)))
  const [act, busy] = useSubmit(async (what: string, done: string) => {
    await post(`/exchanges/${id}/act`, { do: what })
    await refresh()
    toast(done)
  })
  const [copyToNew, copying] = useSubmit(async () => {
    if (!d || !d.lines?.length) throw new Error('这张兑换单没有可复制的商品明细')
    const sameHome = allowedHomes.find((w) => w.id === d.warehouse)
    const targetHome = sameHome ?? allowedHomes.find((w) => w.is_default) ?? allowedHomes[0]
    if (!targetHome) throw new Error('当前没有可用的授权仓库，无法新建兑换单')

    const pids = [...new Set((d.lines as Row[]).map((l) => Number(l.product)))].sort((a, b) => a - b)
    const prodRes = await api<{ rows: ProductCandidate[] }>('GET', '/products' + query({ ids: pids.join(','), warehouse: targetHome.id, size: 500 }))
    const liveProducts = Object.fromEntries((prodRes.rows ?? []).map((p) => [p.id, p]))

    let livePoints: string | null = d.available_points != null ? String(d.available_points) : null
    if (d.party_active !== false && d.available_points != null) {
      try {
        const ptsRes = await api<Row>('GET', `/retail/points/${d.party}`)
        livePoints = ptsRes.points != null ? String(ptsRes.points) : null
      } catch (e) {
        if (e instanceof ApiError && (e.status === 403 || e.status === 404 || e.status === 409)) {
          livePoints = null
        } else {
          throw e
        }
      }
    }

    const plan = buildCopyPlan({
      source: d as SourceExchangeDetail,
      liveProducts,
      allowedWarehouses: allowedHomes.map((w) => ({ id: w.id, name: w.name, active: w.active, is_default: w.is_default })),
      canDiscount: can('price.edit'),
      livePoints,
    })

    if (!plan.ok || !plan.seed) {
      await ask({
        title: '无法复制商品明细',
        body: plan.error ?? '原单商品不可用，无法复制到新单',
        ok: '知道了',
        tell: true,
      })
      return
    }

    const confirmed = await ask({
      title: `从 ${d.no} 复制明细到新单？`,
      body: (
        <div>
          <p style={{ marginBottom: 8 }}>
            将复制 <b>{plan.seed.lines.length}</b> 行商品及积分，合计单据积分 <b>{money(plan.copiedDocPoints)}</b>
            {plan.availablePoints != null ? <>（客户当前可用积分 <b>{money(plan.availablePoints)}</b>）</> : null}。
          </p>
          {plan.warnings.length > 0 && (
            <ul style={{ margin: '8px 0', paddingLeft: 18 }}>
              {plan.warnings.map((w, i) => (
                <li key={i} className={plan.isVoidSource || plan.skippedInactive.length > 0 || plan.insufficientPoints ? 'bad-text' : undefined} style={{ marginBottom: 4 }}>
                  {w}
                </li>
              ))}
            </ul>
          )}
          <p className="soft" style={{ marginTop: 8 }}>新单提交时将按新单重新校验库存、积分余额与当前权限。</p>
        </div>
      ),
      ok: '确认复制到新单',
      danger: plan.isVoidSource || plan.skippedInactive.length > 0,
    })
    if (!confirmed) return
    onCopy(plan.seed)
  })
  const risky = async (what: string, title: string, body: string, ok: string, done: string) =>
    (await ask({ title, body, ok, danger: true })) && act(what, done)
  if (error) return <Sheet title="积分兑换单" onClose={onClose}><Empty text={error.message} /></Sheet>
  if (!d) return <Sheet title="积分兑换单" onClose={onClose}><Loading /></Sheet>
  return (
    <Sheet title={`积分兑换 ${d.no}`} wide onClose={onClose} foot={<>
      {d.can.void && <button className="btn warn-line" disabled={busy || copying} onClick={() => risky('void', '作废这张兑换单？', d.status === 'done' ? '库存和实收积分都会退回，作废后不能恢复。' : '作废后不能恢复。', '作废', '已作废')}><Ban size={15} />作废</button>}
      {d.can.unapprove && <button className="btn" disabled={busy || copying} onClick={() => risky('unapprove', '反审核这张兑换单？', '库存和实收积分都会退回草稿状态。', '反审核', '已退回草稿')}><Undo2 size={15} />反审核</button>}
      {canCreate && d.lines?.length > 0 && (
        <button type="button" className="btn" disabled={busy || copying || !homesQ.data} onClick={() => copyToNew()}>
          <Copy size={15} />{copying ? '核对中…' : small ? '复制到新单' : '复制明细到新单'}
        </button>
      )}
      <span className="push" />
      {d.can.approve && <button className="btn main" disabled={busy || copying} onClick={() => act('approve', '已审核')}><Check size={16} />审核</button>}
      <button className="btn" onClick={onClose}>关闭</button>
    </>}>
      <dl className="facts" style={{ padding: '0 0 12px' }}>
        <div><dt>状态</dt><dd><Badge tone={STATUS[d.status][1]}>{STATUS[d.status][0]}</Badge></dd></div>
        <div><dt>日期</dt><dd>{d.date}</dd></div>
        <div><dt>客户</dt><dd><Link to={`/party/${d.party}`}>{d.party_name}</Link>{d.party_active === false && <> <Badge tone="warn">已停用</Badge></>}</dd></div>
        <div><dt>当前可用积分</dt><dd className="strong">{d.available_points != null ? money(d.available_points) : '—'}</dd></div>
        <div><dt>仓库</dt><dd>{d.warehouse_name}</dd></div>
        <div><dt>制单</dt><dd>{d.maker_name} {time(d.created_at)}</dd></div>
        {d.approver_name && <div><dt>审核</dt><dd>{d.approver_name} {time(d.approved_at)}</dd></div>}
        {d.note && <div className="wide"><dt>备注</dt><dd>{d.note}</dd></div>}
      </dl>
      {small ? <div className="cards">{d.lines.map((x: Row) => (
        <div className="card-row" key={x.n}>
          <div className="line"><b>{x.name}{x.product_active === false && <> <Badge tone="warn">已停用</Badge></>}</b><span className="amount">{money(x.points)}</span></div>
          <div className="line soft"><small>{qty(x.qty)} {x.unit} × {plain(x.unit_points)} 积分/{x.unit}</small>{x.spec && <small>{x.spec}</small>}</div>
          {x.note && <small className="mute">{x.note}</small>}
        </div>
      ))}</div> : <div className="table-box"><table className="dense">
        <thead><tr><th style={{ width: 38 }}>#</th><th>商品</th><th className="r">数量</th><th className="r">每单位积分</th><th className="r">行积分</th></tr></thead>
        <tbody>{d.lines.map((x: Row) => (
          <tr key={x.n}><td className="mute">{x.n}</td><td>{x.name}{x.product_active === false && <> <Badge tone="warn">已停用</Badge></>}<span className="sub">{[x.spec, x.code, x.note].filter(Boolean).join(' · ')}</span></td>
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

function LineRows({ lines, products, warehouse, small, onEdit, onDrop }: { lines: DraftLine[]; products: Record<number, Row>; warehouse: number; small: boolean; onEdit: (u: string, x: Partial<DraftLine>) => void; onDrop: (u: string) => void }) {
  const { settings } = useMe()
  const trace = (line: DraftLine) => <OutboundTrace line={line} product={products[line.product]} warehouse={warehouse}
    lines={lines} apply={onEdit} />
  if (!lines.length) return <p className="soft" style={{ padding: '10px 0' }}>请扫条码回车添加或搜索要兑换的商品（仅支持基本单位出库）。</p>
  if (small) return <div className="cards">{lines.map((l) => {
    const stock = products[l.product]?.stock
    return (
      <div className="m-line" key={l.uid}>
        <div className="line"><b>{l.name}</b><button type="button" className="icon-btn" aria-label="删除" onClick={() => onDrop(l.uid)}><Trash2 size={16} /></button></div>
        <div className="line soft"><small>{[l.spec, `基本单位：${l.unit}`, stock != null && `库存 ${qty(stock)}`].filter(Boolean).join(' · ')}</small><b className="n">{money(linePts(l).toString())}</b></div>
        <div className="row">
          <Field label={`数量(${l.unit})`}><Num places={settings.qty_decimals ?? 6} value={l.qty} onChange={(v) => onEdit(l.uid, { qty: v })} /></Field>
          <Field label="每单位积分"><Num places={4} value={l.unit_points} placeholder="0" onChange={(v) => onEdit(l.uid, { unit_points: v })} /></Field>
        </div>
        {trace(l)}
        <div style={{ marginTop: 8 }}><Text value={l.note} maxLength={200} placeholder="行备注（可选）" onChange={(note) => onEdit(l.uid, { note })} /></div>
      </div>
    )
  })}</div>
  return <div className="table-box"><table className="dense lines">
    <thead><tr><th>#</th><th className="c-name">商品</th><th className="r c-qty">数量</th><th className="r c-price">每单位积分</th><th className="r c-sum">行积分</th><th className="c-note">备注</th><th className="c-x" /></tr></thead>
    <tbody>{lines.map((l, i) => {
      const stock = products[l.product]?.stock
      return (
        <tr key={l.uid}>
          <td>{i + 1}</td>
          <td>{l.name}{trace(l)}<span className="sub">{[l.spec, `单位 ${l.unit}`, stock != null && `库存 ${qty(stock)}`].filter(Boolean).join(' · ')}</span></td>
          <td><Num places={settings.qty_decimals ?? 6} value={l.qty} aria-label={`${l.name}数量`} onChange={(v) => onEdit(l.uid, { qty: v })} /></td>
          <td><Num places={4} value={l.unit_points} placeholder="0" aria-label={`${l.name}每单位积分`} onChange={(v) => onEdit(l.uid, { unit_points: v })} /></td>
          <td className="r strong">{money(linePts(l).toString())}</td>
          <td><Text value={l.note} maxLength={200} placeholder="备注" onChange={(note) => onEdit(l.uid, { note })} /></td>
          <td><button type="button" className="icon-btn" aria-label="删除" onClick={() => onDrop(l.uid)}><Trash2 size={16} /></button></td>
        </tr>
      )
    })}</tbody>
  </table></div>
}

function ExchangeForm({ initial, onClose, onSaved }: { initial?: ExchangeDraftSeed | null; onClose: () => void; onSaved: (id: number) => void }) {
  const { can, settings, today, company } = useMe(), small = useNarrow(), same = useSame<Row>()
  const dirty = useRef(!!initial)
  const formRootRef = useRef<HTMLDivElement>(null)
  const scanInputRef = useRef<HTMLInputElement>(null)
  const homes: Row[] = (useGet('/warehouses').data?.rows ?? []).filter((w: Row) => w.active && (!company.warehouses || company.warehouses.includes(w.id)))
  const home = homes.find((w) => w.is_default) ?? homes[0]
  const [who, setWho] = useState<{ id: number; name: string } | null>(() => initial?.party ?? null)
  const [wh, setWh] = useState(() => (initial?.warehouseId ? String(initial.warehouseId) : ''))
  const [date, setDate] = useState('')
  const [note, setNote] = useState('')
  const [lines, showLines] = useState<DraftLine[]>(() => initial?.lines ?? [])
  const [actualIn, setActualIn] = useState('')
  const [paidIn, setPaidIn] = useState('')
  const [scanText, setScanText] = useState('')
  const [pendingScans, setPendingScans] = useState(0)
  const [key] = useState(newKey)
  const [scanCtrl] = useState(() => createScanController(setPendingScans))
  const [submitGuard] = useState(() => createSubmitGuard())
  const scanning = pendingScans > 0

  const live = useRef<DraftLine[]>(lines)
  const setLines = (x: DraftLine[] | ((all: DraftLine[]) => DraftLine[])) => {
    const next = typeof x === 'function' ? x(live.current) : x
    live.current = next
    showLines(next)
  }

  const whId = Number(wh || home?.id || 0)
  const selectedHome = homes.find((w) => w.id === whId) ?? null
  const ctxRef = useRef({ party: who?.id ?? 0, wh: whId })
  useEffect(() => {
    const nextParty = who?.id ?? 0
    if (ctxRef.current.party !== nextParty || ctxRef.current.wh !== whId) {
      ctxRef.current = { party: nextParty, wh: whId }
      scanCtrl.invalidate()
    }
  }, [who?.id, whId, scanCtrl])
  useEffect(() => () => scanCtrl.invalidate(), [scanCtrl])

  const ptsQ = useGet<Row>(who ? `/retail/points/${who.id}` : null, undefined, { keep: false, fresh: true })
  const avail = ptsQ.data ? big(ptsQ.data.points) : null
  const lineIds = [...new Set(lines.map((l) => l.product))].sort((a, b) => a - b).join(',')
  const stockQ = useGet(lineIds && whId ? '/products' : null, { ids: lineIds, warehouse: whId, size: 500 }, { keep: false })
  const products = useMemo(
    () => Object.fromEntries(((stockQ.data?.rows ?? []) as Row[]).map((p) => [p.id, p])),
    [stockQ.data],
  )

  const canDiscount = can('price.edit'), canApprove = can('stock.approve') || (!!settings.auto_approve && can('stock.edit'))
  const docPts = lines.reduce((a, l) => a.plus(linePts(l)), big(0))
  const actualPts = canDiscount && actualIn !== '' ? big(actualIn) : docPts
  const paidPts = canDiscount && paidIn !== '' ? big(paidIn) : actualPts
  const discPts = docPts.minus(actualPts), waivePts = actualPts.minus(paidPts)

  const applyProduct = (p: ProductCandidate) => {
    const merged = mergeScannedProduct(live.current, p)
    if (merged.error) {
      toast(merged.error, 'bad')
      return
    }
    dirty.current = true
    live.current = merged.lines
    showLines(merged.lines)
  }

  const addProduct = (r: Row) => {
    applyProduct({
      id: r.id,
      name: r.name,
      spec: r.spec ?? '',
      code: r.code ?? '',
      barcode: r.barcode ?? '',
      unit: r.unit,
      stock: r.stock ?? '0',
      active: r.active,
    })
  }

  const applyImportedRows = (rows: ExchangePreviewRow[], opts: { resetManualPoints: boolean }) => {
    const merged = mergeImportedLines(live.current, rows)
    if (!merged.ok) throw new Error(merged.error)
    dirty.current = true
    live.current = merged.lines
    showLines(merged.lines)
    const hadManual = actualIn.trim() !== '' || paidIn.trim() !== ''
    if (opts.resetManualPoints || hadManual) {
      setActualIn('')
      setPaidIn('')
    }
    toast(
      hadManual
        ? `已带入 ${merged.addedCount} 行商品，并已清空原手工实际/实收积分`
        : `已带入 ${merged.addedCount} 行商品`,
    )
  }

  const scanBarcode = (raw: string, opts: { silentNotFound?: boolean } = {}): Promise<boolean> => {
    const code = raw.trim()
    if (!code) return Promise.resolve(false)
    if (!whId) {
      toast('请先选择仓库', 'bad')
      return Promise.resolve(false)
    }
    const scanWh = whId
    let handled = false
    return scanCtrl
      .enqueue(
        () => api<{ rows: ProductCandidate[] }>('GET', '/products' + query({ code, warehouse: scanWh, size: 5 })),
        (res) => {
          const match = resolveExactBarcode(res.rows ?? [], code)
          if (!match.ok) {
            if (match.reason === 'not_found' && opts.silentNotFound) return
            handled = true
            if (match.message) toast(match.message, 'bad')
            return
          }
          handled = true
          applyProduct(match.product)
        },
        (err) => {
          handled = true
          toast(`条码 ${code} 查询失败：${err instanceof Error ? err.message : '请稍后重试'}`, 'bad')
        },
      )
      .then((ran) => ran && handled)
  }

  const [submit, busy] = useSubmit(async (approve: boolean) => {
    if (scanCtrl.isScanning()) throw new Error('请等条码查询完成后再提交')
    if (!submitGuard.tryEnter()) return
    try {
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
        lines: lines.map((l) => ({ product: l.product, unit: l.unit, qty: plain(l.qty), unit_points: plain(l.unit_points), note: l.note, batch: l.batch, serials: l.serials, secondary: l.secondary || undefined })),
      }))
      const r = await post('/exchanges', body)
      submitGuard.markSucceeded()
      dirty.current = false
      await refresh()
      toast(approve ? `已保存并审核 ${r.no}` : `已存草稿 ${r.no}`)
      onSaved(r.id)
    } catch (e) {
      submitGuard.markFailed()
      throw e
    }
  })

  const draftActionRef = useRef<() => void>(() => {})
  draftActionRef.current = () => {
    void submit(false)
  }
  const busyRef = useRef(busy)
  busyRef.current = busy

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const myDialog = formRootRef.current?.closest('dialog')
      const openDialogs = document.querySelectorAll('dialog[open]')
      const isTopModal = !!myDialog && openDialogs.length > 0 && openDialogs[openDialogs.length - 1] === myDialog
      const keyEvent = {
        key: e.key,
        code: e.code,
        ctrlKey: e.ctrlKey,
        metaKey: e.metaKey,
        altKey: e.altKey,
        shiftKey: e.shiftKey,
        repeat: e.repeat,
        isComposing: e.isComposing,
      }
      if (isTopModal && isCtrlQ(keyEvent)) {
        e.preventDefault()
        e.stopPropagation()
      }
      const action = shouldTriggerDraftShortcut(keyEvent, {
        isCreateFormOpen: true,
        isTopModal,
        isBusy: busyRef.current || submitGuard.isLocked(),
        isScanning: scanCtrl.isScanning(),
        hasSubmitted: submitGuard.hasSucceeded(),
      })
      if (action === 'block_scanning') {
        toast('请等条码查询完成后再保存草稿', 'bad')
      } else if (action === 'trigger') {
        draftActionRef.current()
      }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [scanCtrl, submitGuard])

  const leave = async () => (!dirty.current || (await ask({ title: '不保存就关掉吗？', body: '刚才填的内容会丢掉。', ok: '关掉', danger: true }))) && onClose()
  const submitDisabled = busy || scanning || submitGuard.hasSucceeded()

  return (
    <Sheet title="新开积分兑换单" wide onClose={onClose} onLeave={leave} foot={<>
      <button type="button" className="btn" onClick={leave}>取消</button>
      {scanning && <span className="soft" role="status">条码查询中…</span>}
      <span className="push" />
      <button type="button" className="btn" title="存草稿 (Ctrl+Q)" disabled={submitDisabled} onClick={() => submit(false)}>
        {busy ? '保存中…' : small ? '存草稿' : '存草稿 (Ctrl+Q)'}
      </button>
      {canApprove && (
        <button type="button" className="btn main" disabled={submitDisabled} onClick={() => submit(true)}>
          {busy ? '保存中…' : '保存并审核'}
        </button>
      )}
    </>}>
      <div ref={formRootRef}>
        {initial && (
          <div className="restored">
            <span>
              已从历史兑换单 <b>{initial.sourceNo}</b>
              {initial.sourceStatus === 'void' ? '（已作废）' : ''} 复制明细，请核对客户、仓库、数量与积分后再保存。
            </span>
          </div>
        )}
        <div className="grid" onInput={() => (dirty.current = true)}>
          <Field label="客户（仅已建档客户）" must>
            <Combo text={who?.name ?? ''} placeholder="选择客户" load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size, hot: true }]}
              show={(r) => <span className="opt"><span>{r.name}{r.walkin && <small>散客不可兑换</small>}</span>{r.phone && <span className="side-info">{r.phone}</span>}</span>}
              onPick={(r) => {
                if (r.walkin) return toast('散客不能兑换积分，请选择已建档客户', 'bad')
                dirty.current = true
                if (who?.id !== r.id) scanCtrl.invalidate()
                setWho({ id: r.id, name: r.name })
              }} />
          </Field>
          <Field label="仓库" must>
            <Pick
              value={whId || ''}
              empty={homes.length ? undefined : '无可用仓库'}
              onChange={(v) => {
                dirty.current = true
                if (Number(v) !== whId) scanCtrl.invalidate()
                setWh(v)
              }}
              options={homes.map((w) => [w.id, w.name])}
            />
          </Field>
          <Field label="日期"><Text type="date" value={date || today} max={today} onChange={(v) => (dirty.current = true, setDate(v))} /></Field>
          <Field label="备注"><Text value={note} maxLength={500} placeholder="可选" onChange={(v) => (dirty.current = true, setNote(v))} /></Field>
        </div>
        {who && <p className="soft" style={{ margin: '10px 0' }}>当前可用积分：<b className="n">{ptsQ.isPending ? '查询中…' : avail ? money(avail.toString()) : '—'}</b>（不能欠分）</p>}
        <div className="add-line" style={{ paddingInline: 0 }}>
          <span className="search" style={{ width: small ? '100%' : 240 }}>
            <Barcode size={16} />
            <input
              ref={scanInputRef}
              type="text"
              value={scanText}
              placeholder="扫基本单位条码回车添加"
              aria-label="扫条码回车添加商品"
              autoComplete="off"
              onChange={(e) => setScanText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
                e.preventDefault()
                const code = scanText.trim()
                if (!code) return
                setScanText('')
                void scanBarcode(code)
                scanInputRef.current?.focus()
              }}
            />
            {scanText && (
              <button type="button" aria-label="清空条码" onClick={() => (setScanText(''), scanInputRef.current?.focus())}>
                <X size={14} />
              </button>
            )}
          </span>
          <Scan disabled={busy || !whId || !!scanText.trim() || pendingScans > 0} onCode={code => scanBarcode(code)} />
          <Combo text="" keep placeholder="搜索商品添加（基本单位）" load={(q, more) => ['/products', { q, warehouse: whId || undefined, size: more.size, hot: true }]}
            show={(r) => <span className="opt"><span>{r.name}{r.spec && <small>{r.spec}</small>}</span>{r.stock != null && <span className="side-info">库存 {qty(r.stock)} {r.unit}</span>}</span>}
            onPick={addProduct}
            onEnter={(code) => scanBarcode(code, { silentNotFound: !/^\d{8,}$/.test(code) })} />
          <ExchangeImport
            party={who}
            warehouse={selectedHome ? { id: selectedHome.id, name: selectedHome.name } : null}
            existingLines={lines}
            availablePoints={avail ? avail.toString() : null}
            manualActualPoints={actualIn}
            manualPaidPoints={paidIn}
            disabled={submitDisabled}
            onApply={applyImportedRows}
          />
        </div>
        <LineRows lines={lines} products={products} warehouse={whId} small={small} onEdit={(u, x) => (dirty.current = true, setLines((all) => all.map((l) => (l.uid === u ? { ...l, ...x } : l))))}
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
      </div>
    </Sheet>
  )
}
