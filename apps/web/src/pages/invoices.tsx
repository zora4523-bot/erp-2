import { CheckSquare, FileText, RotateCcw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { ApiError, newKey, post, refresh, useGet, type Row } from '../api'
import { big, day, money, plain, time } from '../format'
import { useMe } from '../session'
import {
  Badge,
  Combo,
  Empty,
  Field,
  FormSheet,
  List,
  Loading,
  Num,
  Page,
  Pick,
  Range,
  Search,
  Sheet,
  Stat,
  Text,
  toast,
  useFilters,
  useNarrow,
  useSame,
  useSubmit,
  type Column,
} from '../ui'

type Side = 'sales' | 'purchases'
type Tab = 'summary' | 'docs' | 'history'

const DOC_STATES: [string, string][] = [
  ['', '全部'],
  ['pending', '待开票'],
  ['part', '部分已开'],
  ['done', '已开齐'],
  ['over', '退货超额'],
]

const SUMMARY_STATES: [string, string][] = [
  ['', '全部'],
  ['pending', '待开票'],
  ['done', '已开齐'],
  ['over', '需冲减'],
]

const HISTORY_STATUSES: [string, string][] = [
  ['', '全部'],
  ['done', '有效'],
  ['void', '已撤销'],
]

function docStateBadge(r: Row) {
  if (r.invoice_state === 'over' || big(r.over_invoiced).gt(0)) {
    return <Badge tone="bad">超额 {money(r.over_invoiced)}，需冲减</Badge>
  }
  if (r.invoice_state === 'done') return <Badge tone="ok">已开齐</Badge>
  if (r.invoice_state === 'zero') return <Badge>已全退</Badge>
  if (r.invoice_state === 'part') return <Badge tone="warn">部分开票</Badge>
  return <Badge tone="main">待开票</Badge>
}

export function Invoices() {
  const { can, cost, today } = useMe()
  const small = useNarrow()
  const canSales = can('cash.view') && can('sale.view')
  const canPurchases = can('cash.view') && can('buy.view') && cost
  const canEdit = can('cash.edit')
  const defaultSide: Side = canSales ? 'sales' : 'purchases'

  const [f, set, page] = useFilters({
    side: defaultSide,
    tab: 'summary',
    since: '',
    until: '',
    party: '',
    party_name: '',
    warehouse: '',
    q: '',
    state: '',
    status: '',
    open: '',
  })

  const side: Side = f.side === 'purchases' && canPurchases ? 'purchases' : canSales ? 'sales' : 'purchases'
  const tab: Tab = f.tab === 'docs' || f.tab === 'history' ? f.tab : 'summary'
  const isSales = side === 'sales'
  const partyLabel = isSales ? '客户' : '供应商'
  const invLabel = isSales ? '销售发票' : '进货发票'
  const canView = isSales ? canSales : canPurchases

  const [pickedDocs, setPickedDocs] = useState<Record<number, Row>>({})
  const [pickedInvs, setPickedInvs] = useState<Record<number, Row>>({})
  const [registerOpen, setRegisterOpen] = useState(false)
  const [voidTarget, setVoidTarget] = useState<Row[] | null>(null)

  useEffect(() => {
    setPickedDocs({})
    setPickedInvs({})
  }, [side, tab])

  const homes = useGet(canView ? '/warehouses' : null)
  const commonParams = {
    side,
    q: f.q,
    party: f.party,
    warehouse: f.warehouse,
    since: f.since,
    until: f.until,
    page,
  }
  const summaryQ = useGet(canView && tab === 'summary' ? '/invoices/summary' : null, { ...commonParams, state: f.state, size: 50 }, { keep: false })
  const docsQ = useGet(canView && tab === 'docs' ? '/invoices/docs' : null, { ...commonParams, state: f.state, size: 50 }, { keep: false })
  const historyQ = useGet(canView && tab === 'history' ? '/invoices' : null, { ...commonParams, status: f.status, size: 20 }, { keep: false })

  if (!canSales && !canPurchases) {
    return (
      <Page title="发票台账">
        <Empty text="你没有查看发票台账的权限，需要资金与相应购销查看权限（进货另需成本权限）" />
      </Page>
    )
  }

  const switchSide = (next: Side) => {
    if (next === side) return
    set({ side: next, party: '', party_name: '', q: '', state: '', status: '', open: '' })
  }

  const switchTab = (next: Tab) => {
    if (next === tab) return
    set({ tab: next, state: '', status: '', open: '' })
  }

  const pickedDocList = Object.values(pickedDocs)
  const pickedPartyId: number | null = pickedDocList.length ? pickedDocList[0].party : null
  const pickedPartyName: string = pickedDocList.length ? pickedDocList[0].party_name : ''
  const pickedPendingSum = pickedDocList.reduce((acc, r) => acc.plus(big(r.pending)), big(0))

  const toggleDoc = (r: Row) => {
    setPickedDocs((old) => {
      if (old[r.id]) {
        const next = { ...old }
        delete next[r.id]
        return next
      }
      const first = Object.values(old)[0]
      if (first && first.party !== r.party) {
        toast(`只能勾选同一${partyLabel}的单据合并登记`, 'bad')
        return old
      }
      return { ...old, [r.id]: r }
    })
  }

  const docRows: Row[] = docsQ.data?.rows ?? []
  const selectableDocRows = canEdit
    ? docRows.filter((r) => big(r.pending).gt(0) && (pickedPartyId === null || r.party === pickedPartyId))
    : []
  const uniqueSelectableParties = new Set(selectableDocRows.map((r) => r.party))
  const canSelectAllPageDocs = canEdit && selectableDocRows.length > 0 && uniqueSelectableParties.size === 1
  const allPageDocsChecked = canSelectAllPageDocs && selectableDocRows.every((r) => !!pickedDocs[r.id])

  const toggleAllPageDocs = () => {
    if (!canSelectAllPageDocs) return
    setPickedDocs((old) => {
      const next = { ...old }
      if (allPageDocsChecked) {
        for (const r of selectableDocRows) delete next[r.id]
      } else {
        for (const r of selectableDocRows) next[r.id] = r
      }
      return next
    })
  }

  const invRows: Row[] = historyQ.data?.rows ?? []
  const voidableInvRows = invRows.filter((r) => r.can_void)
  const pickedInvList = Object.values(pickedInvs)
  const pickedInvSum = pickedInvList.reduce((acc, r) => acc.plus(big(r.amount)), big(0))
  const allPageInvsChecked = voidableInvRows.length > 0 && voidableInvRows.every((r) => !!pickedInvs[r.id])

  const toggleInv = (r: Row) => {
    if (!r.can_void) return
    setPickedInvs((old) => {
      if (old[r.id]) {
        const next = { ...old }
        delete next[r.id]
        return next
      }
      return { ...old, [r.id]: r }
    })
  }

  const toggleAllPageInvs = () => {
    if (!voidableInvRows.length) return
    setPickedInvs((old) => {
      const next = { ...old }
      if (allPageInvsChecked) {
        for (const r of voidableInvRows) delete next[r.id]
      } else {
        for (const r of voidableInvRows) next[r.id] = r
      }
      return next
    })
  }

  const sm = summaryQ.data
  const dd = docsQ.data
  const hd = historyQ.data

  const summaryColumns: Column[] = [
    {
      title: partyLabel,
      show: (r) => (
        <>
          <span className="strong">{r.party_name}</span>
          {(r.contact || r.phone) && <span className="sub">{[r.contact, r.phone].filter(Boolean).join(' · ')}</span>}
        </>
      ),
    },
    {
      title: '单据数',
      num: true,
      show: (r) => (
        <>
          {r.docs}
          {r.pending_docs > 0 && <span className="sub">待开 {r.pending_docs}</span>}
        </>
      ),
    },
    { title: '单据总额', num: true, show: (r) => money(r.doc_total) },
    { title: '原单退货', num: true, show: (r) => (big(r.returned).gt(0) ? money(r.returned) : '') },
    { title: '可开票额', num: true, show: (r) => money(r.invoiceable) },
    { title: '已开票', num: true, show: (r) => money(r.invoiced) },
    { title: '待开票', num: true, show: (r) => <span className="strong">{money(r.pending)}</span> },
    {
      title: '冲减提示 / 状态',
      show: (r) => (
        <span className="row" style={{ gap: 4 }}>
          {big(r.over_invoiced).gt(0) && <Badge tone="bad">超额 {money(r.over_invoiced)}，需冲减</Badge>}
          {big(r.unlinked_returned).gt(0) && <Badge tone="warn">无原单退货 {money(r.unlinked_returned)}</Badge>}
          {!r.needs_offset && (big(r.pending).gt(0) ? <Badge tone="main">待开票</Badge> : <Badge tone="ok">已开齐</Badge>)}
        </span>
      ),
    },
    {
      title: '操作',
      num: true,
      show: (r) => (
        <button
          type="button"
          className="link"
          onClick={(e) => {
            e.stopPropagation()
            set({ tab: 'docs', party: String(r.party), party_name: r.party_name, state: big(r.pending).gt(0) ? 'pending' : '' })
          }}
        >
          查看单据
        </button>
      ),
    },
  ]

  const docColumns: Column[] = [
    {
      title: '选择',
      hide: !canEdit,
      width: 44,
      show: (r) => {
        const selectable = big(r.pending).gt(0)
        const wrongParty = pickedPartyId !== null && r.party !== pickedPartyId
        return (
          <label className="check" style={{ minHeight: 24 }} title={wrongParty ? `只能勾选同一${partyLabel}的单据` : undefined}>
            <input
              type="checkbox"
              disabled={!selectable || wrongParty}
              checked={!!pickedDocs[r.id]}
              aria-label={`选择单据 ${r.no}`}
              onChange={() => toggleDoc(r)}
            />
          </label>
        )
      },
    },
    {
      title: '单号',
      show: (r) => (
        <>
          <Link to={`/doc/${r.id}`}>{r.no}</Link>
          <span className="sub">
            {r.date}
            {r.warehouse_name ? ` · ${r.warehouse_name}` : ''}
          </span>
        </>
      ),
    },
    { title: partyLabel, show: (r) => r.party_name },
    { title: '单据金额', num: true, show: (r) => money(r.total) },
    { title: '原单退货', num: true, show: (r) => (big(r.returned).gt(0) ? money(r.returned) : '') },
    { title: '可开票额', num: true, show: (r) => money(r.invoiceable) },
    { title: '已开票', num: true, show: (r) => (big(r.invoiced).gt(0) ? money(r.invoiced) : '') },
    { title: '待开票', num: true, show: (r) => <span className="strong">{money(r.pending)}</span> },
    { title: '状态', show: (r) => docStateBadge(r) },
  ]

  const historyColumns: Column[] = [
    {
      title: '选择',
      hide: !canEdit,
      width: 44,
      show: (r) => (
        <label className="check" style={{ minHeight: 24 }}>
          <input
            type="checkbox"
            disabled={!r.can_void}
            checked={!!pickedInvs[r.id]}
            aria-label={`选择发票 ${r.no}`}
            onChange={() => toggleInv(r)}
          />
        </label>
      ),
    },
    {
      title: '发票号',
      show: (r) => (
        <>
          <span className="strong">{r.no}</span>
          <span className="sub">{r.date}</span>
        </>
      ),
    },
    { title: partyLabel, show: (r) => r.party_name },
    {
      title: '关联单据',
      show: (r) => (
        <>
          <span>{r.doc_count} 张</span>
          {r.doc_nos && <span className="sub ell" style={{ maxWidth: 220 }}>{r.doc_nos}</span>}
        </>
      ),
    },
    { title: '登记金额', num: true, show: (r) => <span className="strong">{money(r.amount)}</span> },
    {
      title: '状态',
      show: (r) => (
        <span className="row" style={{ gap: 4 }}>
          {r.status === 'void' ? <Badge>已撤销</Badge> : <Badge tone="ok">有效</Badge>}
          {r.over_invoiced && <Badge tone="bad">原单退货超额</Badge>}
        </span>
      ),
    },
    {
      title: '操作人',
      show: (r) => (
        <>
          <span>{r.maker_name}</span>
          <span className="sub">{r.status === 'void' && r.void_by_name ? `撤销：${r.void_by_name}` : time(r.created_at)}</span>
        </>
      ),
    },
    { title: '备注', show: (r) => r.status === 'void' && r.void_reason ? `撤销原因：${r.void_reason}` : r.note },
  ]

  return (
    <Page
      title="发票登记台账"
      sub={<span className="mute" style={{ fontSize: 12.5 }}>仅作内部业务台账，不接税务服务、不出具法定发票</span>}
      actions={
        <div className="chips">
          {canSales && (
            <button type="button" className={`chip ${isSales ? 'on' : ''}`} onClick={() => switchSide('sales')}>
              销售发票
            </button>
          )}
          {canPurchases && (
            <button type="button" className={`chip ${!isSales ? 'on' : ''}`} onClick={() => switchSide('purchases')}>
              进货发票
            </button>
          )}
        </div>
      }
    >
      <div className="chips" style={{ marginBottom: 12 }}>
        <button type="button" className={`chip ${tab === 'summary' ? 'on' : ''}`} onClick={() => switchTab('summary')}>
          按{partyLabel}汇总
        </button>
        <button type="button" className={`chip ${tab === 'docs' ? 'on' : ''}`} onClick={() => switchTab('docs')}>
          {isSales ? '销售单开票' : '进货单开票'}
        </button>
        <button type="button" className={`chip ${tab === 'history' ? 'on' : ''}`} onClick={() => switchTab('history')}>
          登记历史
        </button>
      </div>

      {tab === 'summary' && sm && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <Stat
            label="可开票额"
            value={money(sm.invoiceable)}
            sub={big(sm.returned).gt(0) ? `已扣原单退货 ${money(sm.returned)}` : `单据合计 ${money(sm.doc_total)}`}
          />
          <Stat label="已开票" value={money(sm.invoiced)} tone="ok-text" />
          <Stat label="待开票" value={money(sm.pending)} />
          <Stat
            label="冲减提示"
            value={money(sm.over_invoiced)}
            tone={big(sm.over_invoiced).gt(0) ? 'bad-text' : undefined}
            sub={
              big(sm.over_invoiced).gt(0) || big(sm.unlinked_returned).gt(0)
                ? [
                    big(sm.over_invoiced).gt(0) ? `先开后退超额 ${money(sm.over_invoiced)}` : '',
                    big(sm.unlinked_returned).gt(0) ? `无原单退货 ${money(sm.unlinked_returned)}` : '',
                  ]
                    .filter(Boolean)
                    .join('；')
                : '当前无超额或退货冲减'
            }
          />
        </div>
      )}

      <div className="card">
        <div className="filters">
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <Combo
            text={f.party_name}
            placeholder={`全部${partyLabel}`}
            load={(q, more) => ['/parties', { kind: isSales ? 'customer' : 'supplier', q, size: more.size }]}
            show={(r) => r.name}
            onPick={(r) => set({ party: String(r.id), party_name: r.name })}
            onClear={() => set({ party: '', party_name: '' })}
          />
          {(homes.data?.rows.length ?? 0) > 1 && (
            <Pick
              aria-label="仓库"
              value={f.warehouse}
              empty="全部仓库"
              onChange={(warehouse) => set({ warehouse })}
              options={homes.data.rows.map((w: Row) => [w.id, w.name])}
            />
          )}
          <Search
            value={f.q}
            onChange={(q) => set({ q })}
            placeholder={tab === 'summary' ? `搜${partyLabel}名称、拼音或电话` : tab === 'docs' ? `搜单号、${partyLabel}、备注` : `搜发票号、单号、${partyLabel}、备注`}
          />
          {tab === 'summary' && (
            <div className="chips">
              {SUMMARY_STATES.map(([v, t]) => (
                <button key={v} type="button" className={`chip ${f.state === v ? 'on' : ''}`} onClick={() => set({ state: v })}>
                  {t}
                </button>
              ))}
            </div>
          )}
          {tab === 'docs' && (
            <div className="chips">
              {DOC_STATES.map(([v, t]) => (
                <button key={v} type="button" className={`chip ${f.state === v ? 'on' : ''}`} onClick={() => set({ state: v })}>
                  {t}
                </button>
              ))}
            </div>
          )}
          {tab === 'history' && (
            <div className="chips">
              {HISTORY_STATUSES.map(([v, t]) => (
                <button key={v} type="button" className={`chip ${f.status === v ? 'on' : ''}`} onClick={() => set({ status: v })}>
                  {t}
                </button>
              ))}
            </div>
          )}
        </div>

        {tab === 'docs' && dd && (
          <div className="sums">
            <span>共 <b>{dd.count}</b> 张</span>
            <span>可开票 <b>{money(dd.invoiceable)}</b></span>
            <span>已开票 <b>{money(dd.invoiced)}</b></span>
            <span>待开票 <b>{money(dd.pending)}</b></span>
            {big(dd.over_invoiced).gt(0) && (
              <span className="bad-text">超额需冲减 <b>{money(dd.over_invoiced)}</b></span>
            )}
            {canSelectAllPageDocs && (
              <button type="button" className="link" style={{ marginLeft: 'auto' }} onClick={toggleAllPageDocs}>
                <CheckSquare size={14} style={{ verticalAlign: -2, marginRight: 3 }} />
                {allPageDocsChecked ? '取消全选本页' : `全选本页待开（${selectableDocRows.length}）`}
              </button>
            )}
          </div>
        )}

        {tab === 'docs' && canEdit && pickedDocList.length > 0 && (
          <div className="filters" style={{ background: 'var(--main-l)' }}>
            <span className="strong">
              已勾选 {pickedDocList.length} 张（{pickedPartyName}），待开合计 {money(pickedPendingSum.toString())}
            </span>
            <span className="push" />
            <button type="button" className="btn tiny" onClick={() => setPickedDocs({})}>
              清空
            </button>
            <button type="button" className="btn main tiny" onClick={() => setRegisterOpen(true)}>
              <FileText size={14} />
              批量登记{invLabel}
            </button>
          </div>
        )}

        {tab === 'history' && hd && (
          <div className="sums">
            <span>有效 <b>{hd.active_count}</b> 笔 合计 <b>{money(hd.active_amount)}</b></span>
            <span>已撤销 <b>{hd.void_count}</b> 笔 合计 <b>{money(hd.void_amount)}</b></span>
            {canEdit && voidableInvRows.length > 0 && (
              <button type="button" className="link" style={{ marginLeft: 'auto' }} onClick={toggleAllPageInvs}>
                <CheckSquare size={14} style={{ verticalAlign: -2, marginRight: 3 }} />
                {allPageInvsChecked ? '取消全选本页' : `全选本页有效（${voidableInvRows.length}）`}
              </button>
            )}
          </div>
        )}

        {tab === 'history' && canEdit && pickedInvList.length > 0 && (
          <div className="filters" style={{ background: 'var(--bad-l)' }}>
            <span className="strong bad-text">
              已选 {pickedInvList.length} 条有效记录，合计 {money(pickedInvSum.toString())}
            </span>
            <span className="push" />
            <button type="button" className="btn tiny" onClick={() => setPickedInvs({})}>
              清空
            </button>
            <button type="button" className="btn danger tiny" onClick={() => setVoidTarget(pickedInvList)}>
              <RotateCcw size={14} />
              批量撤销
            </button>
          </div>
        )}

        {tab === 'summary' && (
          <List
            data={summaryQ}
            columns={summaryColumns}
            dense
            onPage={(n) => set({ page: String(n) })}
            onRow={(r) => set({ tab: 'docs', party: String(r.party), party_name: r.party_name, state: big(r.pending).gt(0) ? 'pending' : '' })}
            empty={`没有符合条件的${partyLabel}发票汇总`}
            card={(r) => (
              <>
                <div className="line">
                  <b className="ell">{r.party_name}</b>
                  <span className="amount">待开 {money(r.pending)}</span>
                </div>
                <div className="line soft">
                  <small>可开 {money(r.invoiceable)} · 已开 {money(r.invoiced)}</small>
                  <small>{r.docs} 张单</small>
                </div>
                {r.needs_offset && (
                  <div className="row" style={{ marginTop: 6 }}>
                    {big(r.over_invoiced).gt(0) && <Badge tone="bad">超额 {money(r.over_invoiced)}，需冲减</Badge>}
                    {big(r.unlinked_returned).gt(0) && <Badge tone="warn">无原单退货 {money(r.unlinked_returned)}</Badge>}
                  </div>
                )}
              </>
            )}
          />
        )}

        {tab === 'docs' && (
          <List
            data={docsQ}
            columns={docColumns}
            dense
            onPage={(n) => set({ page: String(n) })}
            empty={`没有符合条件的已审核${isSales ? '销售单' : '进货单'}`}
            card={(r) => {
              const selectable = canEdit && big(r.pending).gt(0)
              const wrongParty = pickedPartyId !== null && r.party !== pickedPartyId
              return (
                <>
                  <div className="line">
                    <span className="row" style={{ gap: 6, flexWrap: 'nowrap', minWidth: 0 }}>
                      {canEdit && (
                        <label className="check" style={{ minHeight: 24 }} onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            disabled={!selectable || wrongParty}
                            checked={!!pickedDocs[r.id]}
                            aria-label={`选择单据 ${r.no}`}
                            onChange={() => toggleDoc(r)}
                          />
                        </label>
                      )}
                      <Link to={`/doc/${r.id}`} className="strong ell" onClick={(e) => e.stopPropagation()}>
                        {r.no}
                      </Link>
                    </span>
                    <span className="amount">待开 {money(r.pending)}</span>
                  </div>
                  <div className="line soft">
                    <small className="ell">{r.party_name}{r.warehouse_name ? ` · ${r.warehouse_name}` : ''}</small>
                    <small>{day(r.date)}</small>
                  </div>
                  <div className="line soft" style={{ marginTop: 4 }}>
                    <small>
                      单额 {money(r.total)}
                      {big(r.returned).gt(0) ? ` · 退 ${money(r.returned)}` : ''}
                      {big(r.invoiced).gt(0) ? ` · 已开 ${money(r.invoiced)}` : ''}
                    </small>
                    {docStateBadge(r)}
                  </div>
                </>
              )
            }}
          />
        )}

        {tab === 'history' && (
          <List
            data={historyQ}
            columns={historyColumns}
            dense
            onPage={(n) => set({ page: String(n) })}
            onRow={(r) => set({ open: String(r.id) })}
            empty={`还没有${invLabel}登记记录`}
            card={(r) => (
              <>
                <div className="line">
                  <span className="row" style={{ gap: 6, flexWrap: 'nowrap', minWidth: 0 }}>
                    {canEdit && (
                      <label className="check" style={{ minHeight: 24 }} onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          disabled={!r.can_void}
                          checked={!!pickedInvs[r.id]}
                          aria-label={`选择发票 ${r.no}`}
                          onChange={() => toggleInv(r)}
                        />
                      </label>
                    )}
                    <b className="ell">{r.no}</b>
                  </span>
                  <span className="amount">{money(r.amount)}</span>
                </div>
                <div className="line soft">
                  <small className="ell">{r.party_name} · {r.doc_count} 张单</small>
                  <small>{day(r.date)} {r.maker_name}</small>
                </div>
                <div className="row" style={{ marginTop: 6 }}>
                  {r.status === 'void' ? <Badge>已撤销{r.void_by_name ? ` · ${r.void_by_name}` : ''}</Badge> : <Badge tone="ok">有效</Badge>}
                  {r.over_invoiced && <Badge tone="bad">原单退货超额</Badge>}
                  {r.note && <small className="mute ell">{r.note}</small>}
                </div>
              </>
            )}
          />
        )}
      </div>

      {registerOpen && pickedDocList.length > 0 && (
        <RegisterSheet
          side={side}
          partyId={pickedPartyId!}
          partyName={pickedPartyName}
          docs={pickedDocList}
          today={today}
          small={small}
          onClose={() => setRegisterOpen(false)}
          onCleared={() => setPickedDocs({})}
        />
      )}

      {voidTarget && voidTarget.length > 0 && (
        <VoidSheet
          side={side}
          rows={voidTarget}
          onClose={() => setVoidTarget(null)}
          onDone={() => {
            setPickedInvs({})
            setVoidTarget(null)
            if (f.open && voidTarget.some((x) => String(x.id) === f.open)) set({ open: '' })
          }}
        />
      )}

      {f.open && (
        <InvoiceDetailSheet
          id={Number(f.open)}
          onClose={() => set({ open: '' })}
          onVoid={(r) => setVoidTarget([r])}
        />
      )}
    </Page>
  )
}

function RegisterSheet({
  side,
  partyId,
  partyName,
  docs,
  today,
  small,
  onClose,
  onCleared,
}: {
  side: Side
  partyId: number
  partyName: string
  docs: Row[]
  today: string
  small: boolean
  onClose: () => void
  onCleared: () => void
}) {
  const isSales = side === 'sales'
  const [no, setNo] = useState('')
  const [date, setDate] = useState(today)
  const [note, setNote] = useState('')
  const [parts, setParts] = useState<Record<number, string>>(() =>
    Object.fromEntries(docs.map((d) => [d.id, plain(d.pending)])),
  )
  const [key] = useState(newKey)
  const same = useSame<Row>()

  const total = docs.reduce((acc, d) => acc.plus(big(parts[d.id])), big(0))
  const overDocs = docs.filter((d) => big(parts[d.id]).gt(big(d.pending)))

  const save = async () => {
    const trimmed = no.trim()
    if (!trimmed) throw new Error('请填写发票号')
    if (overDocs.length) throw new Error(`${overDocs[0].no} 本次填写超过待开票金额`)
    const items = docs
      .map((d) => ({ doc: d.id, amount: plain(parts[d.id]) }))
      .filter((x) => big(x.amount).gt(0))
    if (!items.length) throw new Error('请至少为一张单据填写大于 0 的开票金额')
    const sum = items.reduce((acc, x) => acc.plus(big(x.amount)), big(0))
    const body = same([trimmed, date, note.trim(), JSON.stringify(items)], () => ({
      key,
      side,
      party: partyId,
      no: trimmed,
      date: date || today,
      amount: sum.toFixed(2),
      note: note.trim(),
      items,
    }))
    try {
      const res = await post('/invoices', body)
      toast(`已登记发票 ${res.no}`)
      onCleared()
    } catch (e) {
      if (e instanceof ApiError && e.body.code === 'repeated') {
        toast(e.message, 'bad')
        onCleared()
        return
      }
      throw e
    }
  }

  return (
    <FormSheet
      title={`批量登记${isSales ? '销售发票' : '进货发票'}`}
      wide
      save="确认登记"
      onClose={onClose}
      onSave={save}
    >
      <p className="wide soft">
        {isSales ? '客户' : '供应商'}：<b style={{ color: 'var(--ink)' }}>{partyName}</b>，共选 {docs.length} 张单据（允许修改为部分开票金额）
      </p>
      <Field label="发票号" must>
        <Text value={no} autoFocus={!small} maxLength={64} placeholder="例如：FP20260001" onChange={setNo} />
      </Field>
      <Field label="开票日期" must>
        <Text type="date" value={date} max={today} onChange={setDate} />
      </Field>
      <Field label="备注" wide>
        <Text value={note} maxLength={500} placeholder="可选，如票种或说明" onChange={setNote} />
      </Field>
      <div className="wide">
        <div className="table-box alloc">
          <table className="dense">
            <thead>
              <tr>
                <th>单据</th>
                <th className="r">待开票</th>
                <th className="r">本次开票金额</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => {
                const v = parts[d.id] ?? ''
                const over = big(v).gt(big(d.pending))
                return (
                  <tr key={d.id} className={over ? 'short' : big(v).gt(0) ? 'on' : ''}>
                    <td>
                      {d.no}
                      <span className="sub">
                        {d.date} · 可开 {money(d.invoiceable)}
                      </span>
                    </td>
                    <td className="r">{money(d.pending)}</td>
                    <td className="r">
                      <Num
                        value={v}
                        placeholder="0.00"
                        aria-label={`${d.no} 本次开票金额`}
                        onChange={(x) => setParts((old) => ({ ...old, [d.id]: x }))}
                      />
                      {over && <span className="sub bad-text">超过待开额</span>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <div className="sum-line total" style={{ marginTop: 10 }}>
          <span>本次登记发票合计</span>
          <b className="n">{money(total.toString())}</b>
        </div>
      </div>
    </FormSheet>
  )
}

function VoidSheet({ side, rows, onClose, onDone }: { side: Side; rows: Row[]; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState('')
  const total = rows.reduce((acc, r) => acc.plus(big(r.amount)), big(0))
  const [run, busy] = useSubmit(async () => {
    const res = await post('/invoices/void', {
      ids: rows.map((r) => r.id),
      side,
      reason: reason.trim(),
      do: 'void',
    })
    await refresh()
    toast(res.count > 0 ? `已撤销 ${res.count} 条发票登记` : '所选发票已处于撤销状态')
    onDone()
  })

  return (
    <Sheet
      title={`撤销 ${rows.length} 条发票登记？`}
      small
      onClose={onClose}
      foot={
        <>
          <button type="button" className="btn" onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn danger" disabled={busy} onClick={() => run()}>
            {busy ? '撤销中…' : '确认撤销'}
          </button>
        </>
      }
    >
      <div className="grid">
        <p className="wide soft">
          涉及发票：{rows.slice(0, 5).map((r) => r.no).join('、')}
          {rows.length > 5 ? ` 等 ${rows.length} 条` : ''}，合计 <b className="n">{money(total.toString())}</b>。
          撤销后会保留原发票记录、关联单据、操作人与操作日志，对应单据将恢复可开票额度。
        </p>
        <Field label="撤销原因" wide>
          <Text value={reason} maxLength={200} placeholder="可选，如抬头或金额填写有误" onChange={setReason} />
        </Field>
      </div>
    </Sheet>
  )
}

function InvoiceDetailSheet({ id, onClose, onVoid }: { id: number; onClose: () => void; onVoid: (r: Row) => void }) {
  const small = useNarrow()
  const { data: d, error, refetch } = useGet<Row>(`/invoices/${id}`, undefined, { keep: false })
  if (error) {
    return (
      <Sheet title="发票详情" onClose={onClose}>
        <Empty text={error.message}>
          <button type="button" className="btn" onClick={() => refetch()}>重试</button>
        </Empty>
      </Sheet>
    )
  }
  if (!d) return <Sheet title="发票详情" onClose={onClose}><Loading /></Sheet>
  const isSales = d.side === 'sales'

  return (
    <Sheet
      title={`${isSales ? '销售发票' : '进货发票'} ${d.no}`}
      wide
      onClose={onClose}
      foot={
        d.can_void && (
          <>
            <button type="button" className="btn warn-line" onClick={() => onVoid(d)}>
              <RotateCcw size={15} />
              撤销这条登记
            </button>
            <span className="push" />
            <button type="button" className="btn" onClick={onClose}>关闭</button>
          </>
        )
      }
    >
      <dl className="facts" style={{ padding: '0 0 14px' }}>
        <div>
          <dt>状态</dt>
          <dd>{d.status === 'void' ? <Badge>已撤销</Badge> : <Badge tone="ok">有效</Badge>}</dd>
        </div>
        <div>
          <dt>开票日期</dt>
          <dd>{d.date}</dd>
        </div>
        <div>
          <dt>{isSales ? '客户' : '供应商'}</dt>
          <dd><Link to={`/party/${d.party}`}>{d.party_name}</Link></dd>
        </div>
        <div>
          <dt>登记金额</dt>
          <dd className="strong">{money(d.amount)}</dd>
        </div>
        <div>
          <dt>登记操作人</dt>
          <dd>{d.maker_name} {time(d.created_at)}</dd>
        </div>
        {d.status === 'void' && (
          <div>
            <dt>撤销操作人</dt>
            <dd>{d.void_by_name} {d.void_at ? time(d.void_at) : ''}</dd>
          </div>
        )}
        {d.note && (
          <div className="wide">
            <dt>备注</dt>
            <dd>{d.note}</dd>
          </div>
        )}
        {d.status === 'void' && d.void_reason && (
          <div className="wide">
            <dt>撤销原因</dt>
            <dd>{d.void_reason}</dd>
          </div>
        )}
      </dl>

      <h3 style={{ margin: '6px 0 8px' }}>关联单据（{d.items.length} 张）</h3>
      {small ? (
        <div className="cards">
          {d.items.map((x: Row) => (
            <div className="card-row" key={x.doc} style={{ paddingInline: 0 }}>
              <div className="line">
                <Link to={`/doc/${x.doc}`} className="strong ell">{x.doc_no}</Link>
                <span className="amount">{money(x.amount)}</span>
              </div>
              <div className="line soft">
                <small>{x.doc_date}{x.warehouse_name ? ` · ${x.warehouse_name}` : ''}</small>
                <small>可开 {money(x.invoiceable)}</small>
              </div>
              <div className="row" style={{ marginTop: 4 }}>
                {big(x.returned).gt(0) && <small className="mute">退 {money(x.returned)}</small>}
                {big(x.doc_over_invoiced).gt(0) ? (
                  <Badge tone="bad">超额 {money(x.doc_over_invoiced)}，需冲减</Badge>
                ) : big(x.doc_pending).gt(0) ? (
                  <Badge tone="warn">单据仍待开 {money(x.doc_pending)}</Badge>
                ) : (
                  <Badge tone="ok">已开齐</Badge>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="table-box">
          <table className="dense">
            <thead>
              <tr>
                <th>单号</th>
                <th className="r">单据总额</th>
                <th className="r">原单退货</th>
                <th className="r">可开票额</th>
                <th className="r">本票分摊</th>
                <th>状态提示</th>
              </tr>
            </thead>
            <tbody>
              {d.items.map((x: Row) => (
                <tr key={x.doc}>
                  <td>
                    <Link to={`/doc/${x.doc}`}>{x.doc_no}</Link>
                    <span className="sub">{x.doc_date}{x.warehouse_name ? ` · ${x.warehouse_name}` : ''}</span>
                  </td>
                  <td className="r">{money(x.doc_total)}</td>
                  <td className="r">{big(x.returned).gt(0) ? money(x.returned) : ''}</td>
                  <td className="r">{money(x.invoiceable)}</td>
                  <td className="r strong">{money(x.amount)}</td>
                  <td>
                    {big(x.doc_over_invoiced).gt(0) ? (
                      <Badge tone="bad">超额 {money(x.doc_over_invoiced)}，需冲减</Badge>
                    ) : big(x.doc_pending).gt(0) ? (
                      <Badge tone="warn">单据仍待开 {money(x.doc_pending)}</Badge>
                    ) : (
                      <Badge tone="ok">已开齐</Badge>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Sheet>
  )
}

export default Invoices
