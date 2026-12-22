import { ArrowLeftRight, ArrowRight, Copy, Download } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { download, post, refresh, useGet, type Row } from '../api'
import { planTransferCopy, type FundOption, type TransferDraftSeed } from '../features/transfer-tools/model'
import '../features/transfer-tools/transfer-tools.css'
import { big, day, money, time } from '../format'
import { useMe } from '../session'
import { ask, Badge, Empty, List, Loading, Page, Pick, Range, Search, Sheet, Stat, toast, useFilters, useNarrow, useSubmit, type Column } from '../ui'
import { CashForm } from './cash'
import './transfer-log.css'

const STATUSES: [string, string][] = [
  ['', '全部'],
  ['done', '有效'],
  ['void', '已作废'],
]

const DIRECTIONS: [string, string][] = [
  ['', '全部方向'],
  ['out', '仅调出'],
  ['in', '仅调入'],
]

export default function TransferLog() {
  const { can, own, today, company, account } = useMe()
  const small = useNarrow()
  const canView = can('cash.view')
  const { settings } = useMe()
  const canEdit = can('cash.edit') && (settings.auto_approve || can('cash.approve'))
  const [createState, setCreateState] = useState<{ seq: number; initial: TransferDraftSeed | null } | null>(null)
  const createSeqRef = useRef(0)

  const openCreate = (initial: TransferDraftSeed | null = null) => {
    if (!canEdit) return
    createSeqRef.current += 1
    setCreateState({ seq: createSeqRef.current, initial })
  }

  const [f, set, page] = useFilters({
    q: '',
    since: '',
    until: '',
    from_fund: '',
    to_fund: '',
    fund: '',
    direction: '',
    maker: '',
    status: '',
    open: '',
  })

  const badRange = Boolean(f.since && f.until && f.since > f.until)
  const sameFundFilter = Boolean(f.from_fund && f.to_fund && f.from_fund === f.to_fund)

  const filterParams = {
    q: f.q,
    since: f.since,
    until: f.until,
    from_fund: f.from_fund,
    to_fund: f.to_fund,
    fund: f.fund,
    direction: f.fund ? f.direction : '',
    maker: own ? '' : f.maker,
    status: f.status,
  }

  const fundsQ = useGet(canView ? '/funds' : null)
  const membersQ = useGet(canView && !own ? '/members' : null)
  const data = useGet(canView && !badRange ? '/transfers' : null, { ...filterParams, page, size: 20 }, { keep: false })
  const d = data.data

  const [doExport, exporting] = useSubmit(() => download('/export/transfers', filterParams))

  if (!canView) {
    return (
      <Page title="资金调拨记录">
        <Empty text="你没有查看资金调拨记录的权限" />
      </Page>
    )
  }

  const fundRows: Row[] = fundsQ.data?.rows ?? []
  const fundOptions: [number, string][] = fundRows.map((x) => [x.id, x.active ? x.name : `${x.name}（已停用）`])
  const fundNameOf = (id: string) => fundRows.find((x) => String(x.id) === id)?.name ?? '所选账户'

  const memberRows: Row[] = membersQ.data?.rows ?? []
  const memberOptions: [number, string][] = memberRows.map((x) => [x.account, x.active ? x.name : `${x.name}（已停用）`])

  const hasFilter = Boolean(f.q || f.since || f.until || f.from_fund || f.to_fund || f.fund || f.direction || (!own && f.maker) || f.status)
  const exportDisabled = exporting || !d || data.isPending || data.isFetching || !!data.error || badRange

  const columns: Column[] = [
    {
      title: '单号',
      show: (r) => (
        <>
          <span className="strong">{r.no}</span>
          <span className="sub">{r.date}</span>
        </>
      ),
    },
    {
      title: '调出账户',
      show: (r) => (
        <span className="transfer-acct">
          <span className="transfer-dir out">出</span>
          <span>{r.from_fund_name}</span>
        </span>
      ),
    },
    {
      title: '调入账户',
      show: (r) => (
        <span className="transfer-acct">
          <span className="transfer-dir in">入</span>
          <span>{r.to_fund_name}</span>
        </span>
      ),
    },
    {
      title: '金额',
      num: true,
      show: (r) => <span className={r.status === 'void' ? 'mute transfer-void-amt' : 'strong'}>{money(r.amount)}</span>,
    },
    {
      title: '冲回后有效金额',
      num: true,
      show: (r) => <span className={r.status === 'void' ? 'mute' : 'strong ok-text'}>{money(r.effective_amount)}</span>,
    },
    {
      title: '状态',
      show: (r) => (r.status === 'void' ? <Badge>已作废</Badge> : <Badge tone="ok">有效</Badge>),
    },
    {
      title: '制单人',
      show: (r) => (
        <>
          <span>{r.maker_name}</span>
          <span className="sub">{time(r.created_at)}</span>
        </>
      ),
    },
    {
      title: '备注',
      show: (r) => r.note,
    },
  ]

  const foot =
    d && d.count > 0
      ? ['全部合计', '', '', money(d.total_amount), money(d.effective_amount), `有效 ${d.done_count} / 作废 ${d.void_count}`, '', '']
      : undefined

  return (
    <Page
      title="资金调拨记录"
      sub={
        <Link className="link transfer-sub-link" to="/funds">
          资金账户
        </Link>
      }
      actions={
        <>
          <button type="button" className="btn" aria-label="导出资金调拨记录" disabled={exportDisabled} onClick={() => doExport()}>
            <Download size={16} />
            {exporting ? '导出中…' : '导出'}
          </button>
          {canEdit && (
            <button type="button" className="btn main" onClick={() => openCreate(null)}>
              <ArrowLeftRight size={16} />
              {small ? '互转' : '新增互转'}
            </button>
          )}
        </>
      }
    >
      {d && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <Stat
            label="冲回后有效总额"
            value={money(d.effective_amount)}
            tone={big(d.effective_amount).gt(0) ? 'ok-text' : undefined}
            sub={`有效 ${d.done_count} 笔`}
          />
          <Stat label="登记调拨总额" value={money(d.total_amount)} sub={`共 ${d.count} 笔`} />
          <Stat
            label="已作废冲回"
            value={money(d.void_amount)}
            tone={d.void_count > 0 ? 'bad-text' : undefined}
            sub={`已作废 ${d.void_count} 笔`}
          />
          {f.fund && d.fund_net_amount !== undefined && (
            <Stat
              label={`${fundNameOf(f.fund)}净变动`}
              value={`${big(d.fund_net_amount).gt(0) ? '+' : ''}${money(d.fund_net_amount)}`}
              tone={big(d.fund_net_amount).gt(0) ? 'ok-text' : big(d.fund_net_amount).lt(0) ? 'bad-text' : undefined}
              sub={`调入 ${money(d.fund_in_amount)} · 调出 ${money(d.fund_out_amount)}`}
            />
          )}
        </div>
      )}

      <div className="card">
        <div className="filters transfer-filters">
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <div className="transfer-pair">
            <Pick aria-label="调出账户" value={f.from_fund} empty="全部调出账户" onChange={(from_fund) => set({ from_fund })} options={fundOptions} />
            <button
              type="button"
              className="icon-btn transfer-swap"
              aria-label="互换调出和调入账户"
              title="互换调出和调入账户"
              disabled={!f.from_fund && !f.to_fund}
              onClick={() => set({ from_fund: f.to_fund, to_fund: f.from_fund })}
            >
              <ArrowLeftRight size={15} />
            </button>
            <Pick aria-label="调入账户" value={f.to_fund} empty="全部调入账户" onChange={(to_fund) => set({ to_fund })} options={fundOptions} />
          </div>
          <Pick
            aria-label="按账户查方向"
            value={f.fund}
            empty="单账户方向：不限"
            onChange={(fund) => set({ fund, ...(fund ? {} : { direction: '' }) })}
            options={fundOptions}
          />
          {f.fund && (
            <div className="chips" role="group" aria-label="调拨方向">
              {DIRECTIONS.map(([v, label]) => (
                <button key={v} type="button" className={`chip ${f.direction === v ? 'on' : ''}`} onClick={() => set({ direction: v })}>
                  {label}
                </button>
              ))}
            </div>
          )}
          {!own && memberOptions.length > 1 && (
            <Pick aria-label="制单人" value={f.maker} empty="全部制单人" onChange={(maker) => set({ maker })} options={memberOptions} />
          )}
          <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、账户、制单人、备注" />
          <div className="chips" role="group" aria-label="状态筛选">
            {STATUSES.map(([v, label]) => (
              <button key={v} type="button" className={`chip ${f.status === v ? 'on' : ''}`} onClick={() => set({ status: v })}>
                {label}
              </button>
            ))}
          </div>
          {hasFilter && (
            <button
              type="button"
              className="link transfer-reset"
              onClick={() => set({ q: '', since: '', until: '', from_fund: '', to_fund: '', fund: '', direction: '', maker: '', status: '' })}
            >
              重置筛选
            </button>
          )}
        </div>

        {sameFundFilter && <div className="transfer-hint">调出账户与调入账户相同，同账号不能互转，当前不会匹配任何记录。</div>}

        {d && !badRange && (
          <div className="sums">
            <span>
              共 <b>{d.count}</b> 笔
            </span>
            <span>
              有效 <b>{d.done_count}</b> 笔，有效额 <b>{money(d.effective_amount)}</b>
            </span>
            <span>
              已作废 <b>{d.void_count}</b> 笔，冲回 <b>{money(d.void_amount)}</b>
            </span>
            {f.fund && d.fund_net_amount !== undefined && (
              <span>
                {fundNameOf(f.fund)}：调入 <b>{money(d.fund_in_amount)}</b> · 调出 <b>{money(d.fund_out_amount)}</b>
              </span>
            )}
          </div>
        )}

        {badRange ? (
          <Empty text="开始日期不能晚于结束日期，请重新选择时间范围" />
        ) : (
          <List
            data={data}
            columns={columns}
            foot={foot}
            dense
            onRow={(r) => set({ open: String(r.id), page: page > 1 ? String(page) : '' })}
            onPage={(n) => set({ page: String(n) })}
            empty={hasFilter ? '没有符合条件的资金调拨记录' : '还没有资金调拨记录'}
            emptyAction={
              !hasFilter && canEdit ? (
                <button type="button" className="btn main" onClick={() => openCreate(null)}>
                  <ArrowLeftRight size={16} />
                  新增账户互转
                </button>
              ) : undefined
            }
            card={(r) => (
              <>
                <div className="line">
                  <span className="transfer-route">
                    <b className="ell">{r.from_fund_name}</b>
                    <ArrowRight size={14} className="transfer-arrow" />
                    <b className="ell">{r.to_fund_name}</b>
                  </span>
                  <span className={`amount ${r.status === 'void' ? 'mute transfer-void-amt' : ''}`}>{money(r.amount)}</span>
                </div>
                <div className="line soft">
                  <small className="ell">
                    {r.no} · {day(r.date)} {r.maker_name}
                  </small>
                  <span className="transfer-card-state">
                    {r.status === 'void' ? <Badge>已作废</Badge> : <Badge tone="ok">有效</Badge>}
                    <small className="n">有效 {money(r.effective_amount)}</small>
                  </span>
                </div>
                {r.note && <small className="mute">{r.note}</small>}
              </>
            )}
          />
        )}
      </div>

      {createState && canEdit && (
        <CashForm
          key={`${company.id}:${account.id}:${createState.seq}`}
          type="move"
          initialMove={createState.initial}
          onClose={() => setCreateState(null)}
        />
      )}
      {f.open && !createState && (
        <TransferDetailSheet
          id={Number(f.open)}
          canEdit={canEdit}
          onCopy={(draft) => {
            set({ open: '', page: page > 1 ? String(page) : '' })
            openCreate(draft)
          }}
          onClose={() => set({ open: '', page: page > 1 ? String(page) : '' })}
        />
      )}
    </Page>
  )
}

function TransferDetailSheet({
  id,
  canEdit,
  onCopy,
  onClose,
}: {
  id: number
  canEdit: boolean
  onCopy: (draft: TransferDraftSeed) => void
  onClose: () => void
}) {
  const small = useNarrow()
  const { data: c, error, refetch, isFetching: detailFetching } = useGet<Row>(`/transfers/${id}`, undefined, { keep: false })
  const fundsQ = useGet(canEdit ? '/funds' : null, undefined, { fresh: true })
  const copyLockRef = useRef(false)
  useEffect(() => {
    copyLockRef.current = false
  }, [id])
  const [doVoid, voiding] = useSubmit(async () => {
    await post(`/cash/${id}/void`)
    await refresh()
    toast('已作废并冲回账户余额')
  })

  if (error) {
    return (
      <Sheet title="资金调拨详情" onClose={onClose}>
        <Empty text={error.message}>
          <button type="button" className="btn" onClick={() => refetch()}>
            重试
          </button>
        </Empty>
      </Sheet>
    )
  }

  if (!c) {
    return (
      <Sheet title="资金调拨详情" onClose={onClose}>
        <Loading />
      </Sheet>
    )
  }

  const fundsReady = Boolean(fundsQ.data) && !fundsQ.error
  const fundsLoading = fundsQ.isPending || fundsQ.isFetching
  const copyPlan = canEdit && fundsReady ? planTransferCopy(c, (fundsQ.data?.rows ?? []) as FundOption[]) : null
  const copyDisabled = !canEdit || voiding || detailFetching || fundsLoading || !fundsReady || !copyPlan?.ok

  const handleCopy = () => {
    if (copyLockRef.current || copyDisabled || !copyPlan?.ok) return
    copyLockRef.current = true
    onCopy(copyPlan.draft)
  }

  const handleVoid = async () => {
    const yes = await ask({
      title: `作废资金调拨 ${c.no}？`,
      body: `确认后将按原金额 ${money(c.amount)} 冲回余额：${c.from_fund_name} 加回，${c.to_fund_name} 扣减。\n已入账流水不会删除，会留存冲回记录。`,
      ok: '确认作废',
      danger: true,
    })
    if (yes) await doVoid()
  }

  const moves: Row[] = c.moves ?? []

  return (
    <Sheet
      title={`资金调拨 ${c.no}`}
      onClose={onClose}
      foot={
        <div className="transfer-sheet-foot">
          {c.can_void && (
            <button type="button" className="btn warn-line" disabled={voiding} onClick={handleVoid}>
              {voiding ? '作废中…' : small ? '作废' : '作废冲回'}
            </button>
          )}
          <span className="push" />
          <Link className={`btn ${!c.can_void && !canEdit ? 'transfer-foot-primary' : ''}`} to={`/cash?open=${c.id}`} onClick={onClose}>
            {small ? '原单' : '查看收付款原单'}
          </Link>
          {canEdit && (
            <button
              type="button"
              className={`btn main ${c.can_void ? 'transfer-foot-primary' : ''}`}
              disabled={copyDisabled}
              title={copyPlan && !copyPlan.ok ? copyPlan.message : undefined}
              onClick={handleCopy}
            >
              <Copy size={15} />
              按此新建
            </button>
          )}
        </div>
      }
    >
      <dl className="facts" style={{ padding: '0 0 14px' }}>
        <div>
          <dt>状态</dt>
          <dd>{c.status === 'void' ? <Badge>已作废</Badge> : <Badge tone="ok">有效</Badge>}</dd>
        </div>
        <div>
          <dt>日期</dt>
          <dd>{c.date}</dd>
        </div>
        <div>
          <dt>调出账户</dt>
          <dd>
            {c.from_fund_name} {!c.from_fund_active && <Badge>已停用</Badge>}
          </dd>
        </div>
        <div>
          <dt>调入账户</dt>
          <dd>
            {c.to_fund_name} {!c.to_fund_active && <Badge>已停用</Badge>}
          </dd>
        </div>
        <div>
          <dt>调拨金额</dt>
          <dd className={c.status === 'void' ? 'mute transfer-void-amt' : 'strong'}>{money(c.amount)}</dd>
        </div>
        <div>
          <dt>冲回后有效金额</dt>
          <dd className={c.status === 'void' ? 'mute' : 'strong ok-text'}>{money(c.effective_amount)}</dd>
        </div>
        <div>
          <dt>制单人</dt>
          <dd>
            {c.maker_name} <span className="mute">{time(c.created_at)}</span>
          </dd>
        </div>
        {c.void_at && (
          <div>
            <dt>作废冲回时间</dt>
            <dd>{time(c.void_at)}</dd>
          </div>
        )}
        {c.note && (
          <div className="wide">
            <dt>备注</dt>
            <dd>{c.note}</dd>
          </div>
        )}
      </dl>

      <div className="transfer-detail-moves">
        <h3>资金流水明细（只增不改）</h3>
        {moves.map((m) => (
          <div className="transfer-move-row" key={m.id}>
            <div className="transfer-move-main">
              <div className="transfer-move-meta">
                <span className="strong">{m.fund_name}</span>
                {m.undo ? <Badge tone="warn">作废冲回</Badge> : big(m.amount).lt(0) ? <Badge>调出</Badge> : <Badge tone="ok">调入</Badge>}
              </div>
              <span className="sub">
                {m.date} · {time(m.at)}
              </span>
            </div>
            <div className="transfer-move-nums">
              <div className={`n strong ${big(m.amount).lt(0) ? 'bad-text' : 'ok-text'}`}>
                {big(m.amount).gt(0) ? '+' : ''}
                {money(m.amount)}
              </div>
              {m.after != null && <span className="sub n">余 {money(m.after)}</span>}
            </div>
          </div>
        ))}
        <p className="transfer-audit-note">已入账资金流水不支持删除；作废时按原金额记相反方向冲回流水，冲回后有效金额为 0.00。</p>
      </div>

      {canEdit && fundsQ.error && (
        <div className="transfer-warn-note transfer-detail-note">
          <span>资金账户加载失败，暂不能按此新建：{fundsQ.error.message}</span>
          <button type="button" className="btn tiny" onClick={() => void fundsQ.refetch()}>
            重试
          </button>
        </div>
      )}
      {canEdit && !fundsLoading && copyPlan && !copyPlan.ok && (
        <div className="transfer-warn-note transfer-detail-note">{copyPlan.message}</div>
      )}
    </Sheet>
  )
}
