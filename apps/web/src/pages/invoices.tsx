import { CheckSquare, FileText, Filter, RotateCcw } from 'lucide-react'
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
import './invoices.css'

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
    product_q: '',
    doc_no: '',
    note: '',
    maker: '',
    fund: '',
    invoice_no: '',
    title: '',
    seller: '',
    state: '',
    status: '',
    open: '',
  })

  const side: Side = f.side === 'purchases' && canPurchases ? 'purchases' : canSales ? 'sales' : 'purchases'
  const tab: Tab = f.tab === 'docs' || f.tab === 'history' ? f.tab : 'summary'
  const isSales = side === 'sales'
  const partyLabel = isSales ? '客户' : '供应商'
  const invLabel = isSales ? '销售发票' : '进货发票'
  const paidLabel = isSales ? '实收' : '实付'
  const canView = isSales ? canSales : canPurchases

  const docSubCount = [f.product_q, f.doc_no, f.note, f.maker, f.fund].filter(Boolean).length
  const historySubCount = [f.invoice_no, f.title, f.seller, f.doc_no, f.note, f.maker].filter(Boolean).length
  const activeSubCount = tab === 'history' ? historySubCount : docSubCount
  const hasAnyFilter = !!(
    f.since || f.until || f.party || f.warehouse || f.q ||
    f.state || f.status || activeSubCount > 0
  )

  const [moreOpen, setMoreOpen] = useState(activeSubCount > 0)
  const [pickedDocs, setPickedDocs] = useState<Record<number, Row>>({})
  const [pickedInvs, setPickedInvs] = useState<Record<number, Row>>({})
  const [registerOpen, setRegisterOpen] = useState(false)
  const [voidTarget, setVoidTarget] = useState<Row[] | null>(null)

  useEffect(() => {
    if (activeSubCount > 0) setMoreOpen(true)
  }, [activeSubCount])

  const docsScopeKey = JSON.stringify([
    side, tab, page, f.since, f.until, f.party, f.warehouse, f.q,
    f.product_q, f.doc_no, f.note, f.maker, f.fund, f.state,
  ])
  const historyScopeKey = JSON.stringify([
    side, tab, page, f.since, f.until, f.party, f.warehouse, f.q,
    f.invoice_no, f.title, f.seller, f.doc_no, f.note, f.maker, f.status,
  ])

  // 换筛选、翻页、切换进销侧或页签时立即清空勾选与弹窗，防止误登记或误撤销隐藏条目。
  useEffect(() => {
    setPickedDocs({})
    setRegisterOpen(false)
  }, [docsScopeKey])

  useEffect(() => {
    setPickedInvs({})
    setVoidTarget(null)
  }, [historyScopeKey])

  const homes = useGet(canView ? '/warehouses' : null)
  const people = useGet(canView ? '/members' : null)
  const accounts = useGet(canView ? '/funds' : null)

  const docQueryParams = {
    side,
    q: f.q,
    product_q: f.product_q,
    doc_no: f.doc_no,
    note: f.note,
    maker: f.maker,
    fund: f.fund,
    party: f.party,
    warehouse: f.warehouse,
    since: f.since,
    until: f.until,
    state: f.state,
    page,
    size: 50,
  }
  const historyQueryParams = {
    side,
    q: f.q,
    invoice_no: f.invoice_no,
    title: f.title,
    seller: f.seller,
    doc_no: f.doc_no,
    note: f.note,
    maker: f.maker,
    party: f.party,
    warehouse: f.warehouse,
    since: f.since,
    until: f.until,
    status: f.status,
    page,
    size: 20,
  }

  const summaryQ = useGet(canView && tab === 'summary' ? '/invoices/summary' : null, docQueryParams, { keep: false })
  const docsQ = useGet(canView && tab === 'docs' ? '/invoices/docs' : null, docQueryParams, { keep: false })
  const historyQ = useGet(canView && tab === 'history' ? '/invoices' : null, historyQueryParams, { keep: false })

  if (!canSales && !canPurchases) {
    return (
      <Page title="发票台账">
        <Empty text="你没有查看发票台账的权限，需要资金与相应购销查看权限（进货另需成本权限）" />
      </Page>
    )
  }

  const clearSelections = () => {
    setPickedDocs({})
    setPickedInvs({})
    setRegisterOpen(false)
    setVoidTarget(null)
  }

  const switchSide = (next: Side) => {
    if (next === side) return
    clearSelections()
    set({
      side: next,
      party: '',
      party_name: '',
      q: '',
      product_q: '',
      doc_no: '',
      note: '',
      maker: '',
      fund: '',
      invoice_no: '',
      title: '',
      seller: '',
      state: '',
      status: '',
      open: '',
    })
  }

  const switchTab = (next: Tab) => {
    if (next === tab) return
    clearSelections()
    if (next === 'history') {
      set({
        tab: next,
        q: '',
        product_q: '',
        doc_no: '',
        note: '',
        maker: '',
        fund: '',
        state: '',
        status: '',
        open: '',
      })
    } else if (tab === 'history') {
      set({
        tab: next,
        q: '',
        invoice_no: '',
        title: '',
        seller: '',
        doc_no: '',
        note: '',
        maker: '',
        state: '',
        status: '',
        open: '',
      })
    } else {
      set({ tab: next, state: '', status: '', open: '' })
    }
  }

  const clearFilters = () => {
    clearSelections()
    set({
      since: '',
      until: '',
      party: '',
      party_name: '',
      warehouse: '',
      q: '',
      product_q: '',
      doc_no: '',
      note: '',
      maker: '',
      fund: '',
      invoice_no: '',
      title: '',
      seller: '',
      state: '',
      status: '',
      open: '',
    })
  }

  const openDocHistory = (docNo: string) => {
    clearSelections()
    set({
      tab: 'history',
      since: '',
      until: '',
      party: '',
      party_name: '',
      warehouse: '',
      q: '',
      product_q: '',
      doc_no: docNo,
      note: '',
      maker: '',
      fund: '',
      invoice_no: '',
      title: '',
      seller: '',
      state: '',
      status: '',
      open: '',
    })
  }

  const docsLoaded = !!docsQ.data && docsQ.data.side === side
  const docsReady = docsLoaded && !docsQ.isFetching
  const docRows: Row[] = docsLoaded ? (docsQ.data?.rows ?? []) : []
  const visibleDocMap = new Map<number, Row>(docRows.map((r) => [r.id, r]))
  const pickedDocList: Row[] = docsLoaded
    ? Object.keys(pickedDocs)
        .map((id) => visibleDocMap.get(Number(id)))
        .filter((r): r is Row => !!r && big(r.pending).gt(0))
    : []
  const pickedDocSet = new Set(pickedDocList.map((r) => r.id))
  const pickedPartyId: number | null = pickedDocList.length ? pickedDocList[0].party : null
  const pickedPartyName: string = pickedDocList.length ? pickedDocList[0].party_name : ''
  const pickedPendingSum = pickedDocList.reduce((acc, r) => acc.plus(big(r.pending)), big(0))

  const toggleDoc = (r: Row) => {
    if (!docsReady || !big(r.pending).gt(0)) return
    setPickedDocs((old) => {
      const next: Record<number, Row> = {}
      for (const id of Object.keys(old)) {
        const cur = visibleDocMap.get(Number(id))
        if (cur && big(cur.pending).gt(0)) next[cur.id] = cur
      }
      if (next[r.id]) {
        delete next[r.id]
        return next
      }
      const first = Object.values(next)[0]
      if (first && first.party !== r.party) {
        toast(`只能勾选同一${partyLabel}的单据合并登记`, 'bad')
        return next
      }
      next[r.id] = r
      return next
    })
  }

  const selectableDocRows = canEdit
    ? docRows.filter((r) => big(r.pending).gt(0) && (pickedPartyId === null || r.party === pickedPartyId))
    : []
  const uniqueSelectableParties = new Set(selectableDocRows.map((r) => r.party))
  const canSelectAllPageDocs = canEdit && docsReady && selectableDocRows.length > 0 && uniqueSelectableParties.size === 1
  const allPageDocsChecked = canSelectAllPageDocs && selectableDocRows.every((r) => pickedDocSet.has(r.id))

  const toggleAllPageDocs = () => {
    if (!canSelectAllPageDocs) return
    setPickedDocs(() => {
      if (allPageDocsChecked) return {}
      const next: Record<number, Row> = {}
      for (const r of selectableDocRows) next[r.id] = r
      return next
    })
  }

  const historyLoaded = !!historyQ.data && historyQ.data.side === side
  const historyReady = historyLoaded && !historyQ.isFetching
  const invRows: Row[] = historyLoaded ? (historyQ.data?.rows ?? []) : []
  const visibleInvMap = new Map<number, Row>(invRows.map((r) => [r.id, r]))
  const pickedInvList: Row[] = historyLoaded
    ? Object.keys(pickedInvs)
        .map((id) => visibleInvMap.get(Number(id)))
        .filter((r): r is Row => !!r && !!r.can_void)
    : []
  const pickedInvSet = new Set(pickedInvList.map((r) => r.id))
  const voidableInvRows = invRows.filter((r) => r.can_void)
  const pickedInvSum = pickedInvList.reduce((acc, r) => acc.plus(big(r.amount)), big(0))
  const allPageInvsChecked = historyReady && voidableInvRows.length > 0 && voidableInvRows.every((r) => pickedInvSet.has(r.id))

  const toggleInv = (r: Row) => {
    if (!historyReady || !r.can_void) return
    setPickedInvs((old) => {
      const next: Record<number, Row> = {}
      for (const id of Object.keys(old)) {
        const cur = visibleInvMap.get(Number(id))
        if (cur && cur.can_void) next[cur.id] = cur
      }
      if (next[r.id]) {
        delete next[r.id]
      } else {
        next[r.id] = r
      }
      return next
    })
  }

  const toggleAllPageInvs = () => {
    if (!historyReady || !voidableInvRows.length) return
    setPickedInvs(() => {
      if (allPageInvsChecked) return {}
      const next: Record<number, Row> = {}
      for (const r of voidableInvRows) next[r.id] = r
      return next
    })
  }

  const memberOptions: [number, string][] = (people.data?.rows ?? []).map((m: Row): [number, string] => [
    m.account,
    m.active === false ? `${m.name}（停用）` : m.name,
  ])
  const fundOptions: [number, string][] = (accounts.data?.rows ?? []).map((x: Row): [number, string] => [
    x.id,
    x.active === false ? `${x.name}（停用）` : x.name,
  ])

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
    { title: paidLabel, num: true, show: (r) => (big(r.paid_amount).gt(0) ? money(r.paid_amount) : '') },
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
            clearSelections()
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
        const selectable = docsReady && big(r.pending).gt(0)
        const wrongParty = pickedPartyId !== null && r.party !== pickedPartyId
        return (
          <label className="check" style={{ minHeight: 24 }} title={wrongParty ? `只能勾选同一${partyLabel}的单据` : undefined}>
            <input
              type="checkbox"
              disabled={!selectable || wrongParty}
              checked={pickedDocSet.has(r.id)}
              aria-label={`选择单据 ${r.no}`}
              onChange={() => toggleDoc(r)}
            />
          </label>
        )
      },
    },
    {
      title: '原单',
      show: (r) => (
        <>
          <Link to={`/doc/${r.id}`} className="strong">{r.no}</Link>
          <span className="sub">
            {r.date}
            {r.warehouse_name ? ` · ${r.warehouse_name}` : ''}
          </span>
          {(r.brief || r.note) && (
            <span className="sub ell" style={{ maxWidth: 230 }}>
              {r.brief}{r.line_count > 3 ? ` 等${r.line_count}种` : ''}
              {r.brief && r.note ? ' · ' : ''}
              {r.note}
            </span>
          )}
        </>
      ),
    },
    { title: partyLabel, show: (r) => r.party_name },
    {
      title: '制单人',
      show: (r) => (
        <>
          <span>{r.maker_name || '-'}</span>
          {r.salesman_name && r.salesman_name !== r.maker_name && (
            <span className="sub">业务：{r.salesman_name}</span>
          )}
        </>
      ),
    },
    {
      title: paidLabel,
      num: true,
      show: (r) => (
        <>
          <span>{money(r.paid_amount)}</span>
          {r.fund_names && <span className="sub">{r.fund_names}</span>}
        </>
      ),
    },
    {
      title: '单据金额',
      num: true,
      show: (r) => (
        <>
          <span>{money(r.total)}</span>
          {big(r.returned).gt(0) && <span className="sub">退 {money(r.returned)}</span>}
        </>
      ),
    },
    { title: '可开票额', num: true, show: (r) => money(r.invoiceable) },
    { title: '已开票', num: true, show: (r) => (big(r.invoiced).gt(0) ? money(r.invoiced) : '') },
    { title: '待开票', num: true, show: (r) => <span className="strong">{money(r.pending)}</span> },
    { title: '状态', show: (r) => docStateBadge(r) },
    {
      title: '操作',
      num: true,
      show: (r) => (
        <span className="inv-actions">
          <Link to={`/doc/${r.id}`} className="link">查看原单</Link>
          {r.invoice_count > 0 && (
            <button
              type="button"
              className="link"
              onClick={(e) => {
                e.stopPropagation()
                openDocHistory(r.no)
              }}
            >
              已开 {r.invoice_count} 笔
            </button>
          )}
        </span>
      ),
    },
  ]

  const renderHistoryDocs = (r: Row) => {
    const linked: Row[] = Array.isArray(r.docs) ? r.docs : []
    if (!linked.length) {
      return (
        <>
          <span>{r.doc_count} 张</span>
          {r.doc_nos && <span className="sub ell" style={{ maxWidth: 220 }}>{r.doc_nos}</span>}
        </>
      )
    }
    return (
      <div className="inv-doc-links">
        {linked.slice(0, 2).map((d) => (
          <Link
            key={d.id}
            to={`/doc/${d.id}`}
            className="link nw"
            onClick={(e) => e.stopPropagation()}
          >
            {d.no}
          </Link>
        ))}
        {linked.length > 2 && <span className="mute nw">等 {r.doc_count} 张</span>}
      </div>
    )
  }

  const historyColumns: Column[] = [
    {
      title: '选择',
      hide: !canEdit,
      width: 44,
      show: (r) => (
        <label className="check" style={{ minHeight: 24 }}>
          <input
            type="checkbox"
            disabled={!historyReady || !r.can_void}
            checked={pickedInvSet.has(r.id)}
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
    {
      title: '抬头 / 销售方',
      show: (r) => (
        <>
          <span className="strong">抬头：{r.title ?? (isSales ? r.party_name : '')}</span>
          <span className="sub">销售方：{r.seller ?? (isSales ? '' : r.party_name)}</span>
        </>
      ),
    },
    {
      title: '关联原单',
      show: (r) => renderHistoryDocs(r),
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
      title: '经手人',
      show: (r) => (
        <>
          <span>{r.maker_name}</span>
          <span className="sub">{r.status === 'void' && r.void_by_name ? `撤销：${r.void_by_name}` : time(r.created_at)}</span>
        </>
      ),
    },
    { title: '备注', show: (r) => (r.status === 'void' && r.void_reason ? `撤销原因：${r.void_reason}` : r.note) },
    {
      title: '操作',
      num: true,
      show: (r) => (
        <button
          type="button"
          className="link nw"
          onClick={(e) => {
            e.stopPropagation()
            set({ open: String(r.id) })
          }}
        >
          详情
        </button>
      ),
    },
  ]

  const showSubFilters = !small || moreOpen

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
            label={`${paidLabel}合计`}
            value={money(sm.paid_amount)}
            sub={`单据合计 ${money(sm.doc_total)}`}
          />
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
          {((homes.data?.rows.length ?? 0) > 1 || !!f.warehouse) && (
            <Pick
              aria-label="仓库"
              value={f.warehouse}
              empty="全部仓库"
              onChange={(warehouse) => set({ warehouse })}
              options={(homes.data?.rows ?? []).map((w: Row): [number, string] => [w.id, w.name])}
            />
          )}
          <Search
            value={f.q}
            onChange={(q) => set({ q })}
            placeholder={
              tab === 'history'
                ? `快捷搜发票号、单号、${partyLabel}、经手人、备注`
                : `快捷搜单号、${partyLabel}、商品、备注`
            }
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
          {small && (
            <button
              type="button"
              className={`btn tiny ${moreOpen || activeSubCount > 0 ? 'on' : ''}`}
              onClick={() => setMoreOpen((v) => !v)}
            >
              <Filter size={14} />
              {moreOpen ? '收起条件' : `精确筛选${activeSubCount > 0 ? `(${activeSubCount})` : ''}`}
            </button>
          )}
          {hasAnyFilter && (
            <button type="button" className="link nw" onClick={clearFilters}>
              清空筛选
            </button>
          )}
        </div>

        {showSubFilters && tab !== 'history' && (
          <div className="inv-subfilters">
            <Search
              value={f.product_q}
              onChange={(product_q) => set({ product_q })}
              placeholder="商品名 / 编号 / 条码"
            />
            <Search
              value={f.doc_no}
              onChange={(doc_no) => set({ doc_no })}
              placeholder="原单号"
            />
            <Search
              value={f.note}
              onChange={(note) => set({ note })}
              placeholder="原单备注"
            />
            <Pick
              aria-label="制单人"
              value={f.maker}
              empty="全部制单人"
              onChange={(maker) => set({ maker })}
              options={memberOptions}
            />
            <Pick
              aria-label="实际结算账户"
              value={f.fund}
              empty="全部结算账户"
              onChange={(fund) => set({ fund })}
              options={fundOptions}
            />
          </div>
        )}

        {showSubFilters && tab === 'history' && (
          <div className="inv-subfilters">
            <Search
              value={f.invoice_no}
              onChange={(invoice_no) => set({ invoice_no })}
              placeholder="发票号"
            />
            <Search
              value={f.title}
              onChange={(title) => set({ title })}
              placeholder={`抬头（${isSales ? '客户' : '本企业'}）`}
            />
            <Search
              value={f.seller}
              onChange={(seller) => set({ seller })}
              placeholder={`销售方（${isSales ? '本企业' : '供应商'}）`}
            />
            <Search
              value={f.doc_no}
              onChange={(doc_no) => set({ doc_no })}
              placeholder="原单号"
            />
            <Search
              value={f.note}
              onChange={(note) => set({ note })}
              placeholder="发票备注 / 撤销原因"
            />
            <Pick
              aria-label="经手人"
              value={f.maker}
              empty="全部经手人"
              onChange={(maker) => set({ maker })}
              options={memberOptions}
            />
          </div>
        )}

        {tab === 'docs' && dd && (
          <div className="sums">
            <span>共 <b>{dd.count}</b> 张</span>
            <span>单据总额 <b>{money(dd.total)}</b></span>
            <span>{paidLabel} <b>{money(dd.paid_amount)}</b></span>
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

        {tab === 'docs' && canEdit && docsLoaded && pickedDocList.length > 0 && (
          <div className="filters" style={{ background: 'var(--main-l)' }}>
            <span className="strong">
              已勾选 {pickedDocList.length} 张（{pickedPartyName}），待开合计 {money(pickedPendingSum.toString())}
            </span>
            <span className="push" />
            <button type="button" className="btn tiny" onClick={() => setPickedDocs({})}>
              清空
            </button>
            <button type="button" className="btn main tiny" disabled={!docsReady} onClick={() => setRegisterOpen(true)}>
              <FileText size={14} />
              批量登记{invLabel}
            </button>
          </div>
        )}

        {tab === 'history' && hd && (
          <div className="sums">
            <span>有效 <b>{hd.active_count}</b> 笔 合计 <b>{money(hd.active_amount)}</b></span>
            <span>已撤销 <b>{hd.void_count}</b> 笔 合计 <b>{money(hd.void_amount)}</b></span>
            {canEdit && historyReady && voidableInvRows.length > 0 && (
              <button type="button" className="link" style={{ marginLeft: 'auto' }} onClick={toggleAllPageInvs}>
                <CheckSquare size={14} style={{ verticalAlign: -2, marginRight: 3 }} />
                {allPageInvsChecked ? '取消全选本页' : `全选本页有效（${voidableInvRows.length}）`}
              </button>
            )}
          </div>
        )}

        {tab === 'history' && canEdit && historyLoaded && pickedInvList.length > 0 && (
          <div className="filters" style={{ background: 'var(--bad-l)' }}>
            <span className="strong bad-text">
              已选 {pickedInvList.length} 条有效记录，合计 {money(pickedInvSum.toString())}
            </span>
            <span className="push" />
            <button type="button" className="btn tiny" onClick={() => setPickedInvs({})}>
              清空
            </button>
            <button type="button" className="btn danger tiny" disabled={!historyReady} onClick={() => setVoidTarget(pickedInvList)}>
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
            onRow={(r) => {
              clearSelections()
              set({ tab: 'docs', party: String(r.party), party_name: r.party_name, state: big(r.pending).gt(0) ? 'pending' : '' })
            }}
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
                <div className="line soft">
                  <small>{paidLabel} {money(r.paid_amount)}</small>
                  <small>单额 {money(r.doc_total)}</small>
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
            onPage={(n) => {
              clearSelections()
              set({ page: String(n) })
            }}
            empty={`没有符合条件的已审核${isSales ? '销售单' : '进货单'}`}
            card={(r) => {
              const selectable = canEdit && docsReady && big(r.pending).gt(0)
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
                            checked={pickedDocSet.has(r.id)}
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
                    <small>{day(r.date)} 制单：{r.maker_name || '-'}</small>
                  </div>
                  <div className="line soft">
                    <small className="ell">
                      {paidLabel} {money(r.paid_amount)}
                      {r.fund_names ? `（${r.fund_names}）` : ''}
                    </small>
                    <small>单额 {money(r.total)}</small>
                  </div>
                  {(r.brief || r.note) && (
                    <div className="line mute">
                      <small className="ell">
                        {r.brief}{r.line_count > 3 ? ` 等${r.line_count}种` : ''}
                        {r.brief && r.note ? ' · ' : ''}
                        {r.note}
                      </small>
                    </div>
                  )}
                  <div className="line soft" style={{ marginTop: 4 }}>
                    <small>
                      可开 {money(r.invoiceable)}
                      {big(r.returned).gt(0) ? ` · 退 ${money(r.returned)}` : ''}
                      {big(r.invoiced).gt(0) ? ` · 已开 ${money(r.invoiced)}` : ''}
                    </small>
                    {docStateBadge(r)}
                  </div>
                  <div className="inv-actions" style={{ marginTop: 6 }}>
                    <Link to={`/doc/${r.id}`} className="link" onClick={(e) => e.stopPropagation()}>
                      查看原单
                    </Link>
                    {r.invoice_count > 0 && (
                      <button
                        type="button"
                        className="link"
                        onClick={(e) => {
                          e.stopPropagation()
                          openDocHistory(r.no)
                        }}
                      >
                        关联发票（{r.invoice_count}）
                      </button>
                    )}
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
            onPage={(n) => {
              clearSelections()
              set({ page: String(n) })
            }}
            onRow={(r) => set({ open: String(r.id) })}
            empty={`还没有符合条件的${invLabel}登记记录`}
            card={(r) => (
              <>
                <div className="line">
                  <span className="row" style={{ gap: 6, flexWrap: 'nowrap', minWidth: 0 }}>
                    {canEdit && (
                      <label className="check" style={{ minHeight: 24 }} onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          disabled={!historyReady || !r.can_void}
                          checked={pickedInvSet.has(r.id)}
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
                  <small className="ell">抬头：{r.title ?? (isSales ? r.party_name : '')}</small>
                  <small>{day(r.date)}</small>
                </div>
                <div className="line soft">
                  <small className="ell">销售方：{r.seller ?? (isSales ? '' : r.party_name)}</small>
                  <small>经手：{r.maker_name}</small>
                </div>
                <div className="line soft" style={{ marginTop: 4 }}>
                  <small className="mute">原单：</small>
                  {renderHistoryDocs(r)}
                </div>
                <div className="row" style={{ marginTop: 6 }}>
                  {r.status === 'void' ? <Badge>已撤销{r.void_by_name ? ` · ${r.void_by_name}` : ''}</Badge> : <Badge tone="ok">有效</Badge>}
                  {r.over_invoiced && <Badge tone="bad">原单退货超额</Badge>}
                  {(r.status === 'void' && r.void_reason ? `撤销原因：${r.void_reason}` : r.note) && (
                    <small className="mute ell">{r.status === 'void' && r.void_reason ? `撤销原因：${r.void_reason}` : r.note}</small>
                  )}
                </div>
              </>
            )}
          />
        )}
      </div>

      {registerOpen && docsLoaded && pickedDocList.length > 0 && pickedPartyId !== null && (
        <RegisterSheet
          key={docsScopeKey}
          side={side}
          partyId={pickedPartyId}
          partyName={pickedPartyName}
          docs={pickedDocList}
          today={today}
          small={small}
          onClose={() => setRegisterOpen(false)}
          onCleared={() => setPickedDocs({})}
        />
      )}

      {voidTarget && voidTarget.length > 0 && voidTarget.every((x) => x.side === voidTarget[0].side) && (
        <VoidSheet
          key={`${historyScopeKey}:${voidTarget.map((x) => x.id).join(',')}`}
          side={voidTarget[0].side as Side}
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
  const paidLabel = isSales ? '实收' : '实付'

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
          <dt>抬头{isSales ? '（客户）' : '（本企业）'}</dt>
          <dd>{isSales ? <Link to={`/party/${d.party}`}>{d.title ?? d.party_name}</Link> : (d.title ?? '-')}</dd>
        </div>
        <div>
          <dt>销售方{isSales ? '（本企业）' : '（供应商）'}</dt>
          <dd>{isSales ? (d.seller ?? '-') : <Link to={`/party/${d.party}`}>{d.seller ?? d.party_name}</Link>}</dd>
        </div>
        <div>
          <dt>登记金额</dt>
          <dd className="strong">{money(d.amount)}</dd>
        </div>
        <div>
          <dt>经手人</dt>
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

      <h3 style={{ margin: '6px 0 8px' }}>关联原单（{d.items.length} 张）</h3>
      {small ? (
        <div className="cards">
          {d.items.map((x: Row) => (
            <div className="card-row" key={x.doc} style={{ paddingInline: 0 }}>
              <div className="line">
                <Link to={`/doc/${x.doc}`} className="strong ell">{x.doc_no}</Link>
                <span className="amount">{money(x.amount)}</span>
              </div>
              <div className="line soft">
                <small>{x.doc_date}{x.warehouse_name ? ` · ${x.warehouse_name}` : ''}{x.maker_name ? ` · 制单：${x.maker_name}` : ''}</small>
                <small>可开 {money(x.invoiceable)}</small>
              </div>
              <div className="line soft">
                <small>
                  {paidLabel} {money(x.doc_paid_amount)}
                  {x.doc_fund_names ? `（${x.doc_fund_names}）` : ''}
                </small>
                <small>单额 {money(x.doc_total)}</small>
              </div>
              {(x.doc_brief || x.doc_note) && (
                <div className="line mute">
                  <small className="ell">{[x.doc_brief, x.doc_note].filter(Boolean).join(' · ')}</small>
                </div>
              )}
              <div className="row" style={{ marginTop: 4 }}>
                {big(x.returned).gt(0) && <small className="mute">退 {money(x.returned)}</small>}
                {big(x.doc_over_invoiced).gt(0) ? (
                  <Badge tone="bad">超额 {money(x.doc_over_invoiced)}，需冲减</Badge>
                ) : big(x.doc_pending).gt(0) ? (
                  <Badge tone="warn">单据仍待开 {money(x.doc_pending)}</Badge>
                ) : (
                  <Badge tone="ok">已开齐</Badge>
                )}
                <span className="push" />
                <Link to={`/doc/${x.doc}`} className="link">查看原单</Link>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="table-box">
          <table className="dense">
            <thead>
              <tr>
                <th>原单号</th>
                <th>制单人</th>
                <th className="r">{paidLabel}</th>
                <th className="r">单据总额</th>
                <th className="r">原单退货</th>
                <th className="r">可开票额</th>
                <th className="r">本票分摊</th>
                <th>状态提示</th>
                <th className="r">操作</th>
              </tr>
            </thead>
            <tbody>
              {d.items.map((x: Row) => (
                <tr key={x.doc}>
                  <td>
                    <Link to={`/doc/${x.doc}`} className="strong">{x.doc_no}</Link>
                    <span className="sub">{x.doc_date}{x.warehouse_name ? ` · ${x.warehouse_name}` : ''}</span>
                    {(x.doc_brief || x.doc_note) && (
                      <span className="sub ell" style={{ maxWidth: 200 }}>
                        {[x.doc_brief, x.doc_note].filter(Boolean).join(' · ')}
                      </span>
                    )}
                  </td>
                  <td>{x.maker_name || '-'}</td>
                  <td className="r">
                    <span>{money(x.doc_paid_amount)}</span>
                    {x.doc_fund_names && <span className="sub">{x.doc_fund_names}</span>}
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
                  <td className="r">
                    <Link to={`/doc/${x.doc}`} className="link nw">查看原单</Link>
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
