import { Ban, Download, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { download, newKey, post, useGet, type Row } from '../api'
import { big, day, money, qty, time } from '../format'
import { useMe } from '../session'
import { useStaff } from '../directory'
import { Badge, Empty, Field, FormSheet, List, Num, Page, Pick, Range, Search, Text, toast, useFilters, useNarrow, useSame, useSubmit, type Column } from '../ui'
import './reports.css'

const BASIS: Record<string, string> = { sales: '净销售额', profit: '毛利' }
const BY_OPTIONS: [string, string][] = [['salesman', '按销售业务员'], ['maker', '按制单人']]
const TABS: [string, string][] = [['summary', '提成汇总'], ['detail', '单据明细'], ['plans', '提成方案']]
const PLAN_SCOPES: [string, string][] = [['', '全部范围'], ['default', '默认方案'], ['member', '个人方案']]
const PLAN_STATUS: [string, string][] = [['', '全部状态'], ['active', '生效中'], ['inactive', '已停用']]

function planLabel(r: Row) {
  if (!r.plan_id) return <Badge>未设方案</Badge>
  const scope = r.plan_scope === 'member' ? '个人' : '默认'
  return <>{scope} v{r.plan_version} · {BASIS[r.plan_basis] ?? r.plan_basis} {r.plan_rate}%<span className="sub">生效 {r.plan_effective_from}</span></>
}

function planState(r: Row, today: string) {
  if (!r.active) return <Badge>已停用</Badge>
  if (r.effective_to && r.effective_to < today) return <Badge tone="warn">已到期</Badge>
  return <Badge tone="ok">生效中</Badge>
}

function CommissionCell({ r }: { r: Row }) {
  if (r.commission_masked) return <Badge>需成本权限</Badge>
  return <span className={`strong ${big(r.commission).lt(0) ? 'bad-text' : ''}`}>{money(r.commission)}</span>
}

export default function Commission() {
  const { today, cost, own, can, whole } = useMe()
  const small = useNarrow()
  const canEdit = can('setting.edit') && whole && cost
  const [f, set, page] = useFilters({
    tab: 'summary',
    since: today.slice(0, 8) + '01',
    until: today,
    by: 'salesman',
    warehouse: '',
    account: '',
    q: '',
    sort: 'commission',
    scope: '',
    status: '',
  })
  const [creating, setCreating] = useState(false)
  const [disabling, setDisabling] = useState<Row | null>(null)

  const tab = f.tab === 'detail' || f.tab === 'plans' ? f.tab : 'summary'
  const since = f.since || '2000-01-01'
  const until = f.until || today
  const validSorts = cost ? ['commission', 'net_sales', 'net_qty', 'profit', 'docs'] : ['commission', 'net_sales', 'net_qty', 'docs']
  const summarySort = validSorts.includes(f.sort) ? f.sort : 'commission'
  const reportBase = {
    since,
    until,
    by: f.by === 'maker' ? 'maker' : 'salesman',
    view: tab === 'detail' ? 'detail' : 'summary',
    warehouse: f.warehouse,
    account: f.account,
    q: f.q,
    sort: tab === 'detail' ? '' : summarySort,
  }
  const reportAsk = {
    ...reportBase,
    page,
    size: 50,
  }
  const planAsk = {
    account: f.account,
    scope: f.scope,
    status: f.status,
    page,
    size: 50,
  }

  const report = useGet(tab === 'plans' ? null : '/reports/commission', reportAsk, { keep: false })
  const plans = useGet(tab === 'plans' ? '/commission/plans' : null, planAsk, { keep: false })
  const homes = useGet('/warehouses')
  const people = useStaff(!own, tab === 'plans' || creating || reportBase.by === 'salesman')
  const [exportReport, exporting] = useSubmit(() => download('/export/commission', reportBase))

  const memberRows = tab === 'plans' || reportBase.by === 'salesman' ? people : people.filter(m => m.account > 0)
  const warehouseRows: Row[] = homes.data?.rows ?? []
  const d = report.data
  const activeErr = tab === 'plans' ? plans.error : report.error
  const exportDisabled = exporting || report.isFetching || !d || !!report.error

  if (activeErr && activeErr.status === 403 && !canEdit) {
    return <Page title="员工提成"><Empty text={activeErr.message} /></Page>
  }

  const summaryCols: Column[] = [
    { title: f.by === 'maker' ? '制单人' : '销售业务员', show: (r) => <span className="row"><b>{r.name}</b>{r.active === false && <Badge>已停用</Badge>}</span> },
    { title: '单据数', num: true, show: (r) => <>{r.docs}<span className="sub">销 {r.sale_docs} / 退 {r.return_docs}</span></> },
    { title: '销售量', num: true, show: (r) => qty(r.sale_qty) },
    { title: '退货量', num: true, show: (r) => (big(r.return_qty).gt(0) ? qty(r.return_qty) : <span className="mute">0</span>) },
    { title: '净销量', num: true, show: (r) => <span className={`strong ${big(r.net_qty).lt(0) ? 'bad-text' : ''}`}>{qty(r.net_qty)}</span> },
    { title: '净销售额', num: true, show: (r) => <><span className={`strong ${big(r.net_sales).lt(0) ? 'bad-text' : ''}`}>{money(r.net_sales)}</span>{big(r.return_amount).gt(0) && <span className="sub">含退 -{money(r.return_amount)}</span>}</> },
    { title: '成本', num: true, hide: !cost, show: (r) => money(r.cost) },
    { title: '毛利', num: true, hide: !cost, show: (r) => <span className={big(r.profit).lt(0) ? 'bad-text' : ''}>{money(r.profit)}</span> },
    { title: '应计提成', num: true, show: (r) => <><CommissionCell r={r} />{r.unconfigured_docs > 0 && <span className="sub">{r.unconfigured_docs} 单未设方案</span>}</> },
  ]

  const detailCols: Column[] = [
    {
      title: '单号',
      show: (r) => <>
        <span className="row"><Link to={`/doc/${r.id}`}>{r.no}</Link><Badge tone={r.type === 'sale' ? 'main' : 'warn'}>{r.type === 'sale' ? '销售' : '退货'}</Badge></span>
        <span className="sub">{r.date}{r.src_no && ` · 原单 ${r.src_no} (${r.src_date})`}</span>
      </>,
    },
    { title: '客户', show: (r) => r.party_name || '-' },
    { title: '仓库', show: (r) => r.warehouse_name || '-' },
    { title: f.by === 'maker' ? '原制单人' : '业绩业务员', show: (r) => r.account_name },
    { title: '适用方案', show: (r) => planLabel(r) },
    {
      title: '净销量',
      num: true,
      show: (r) => <>
        <span className={big(r.net_qty).lt(0) ? 'bad-text' : ''}>{qty(r.net_qty)}</span>
        <span className="sub">销 {qty(r.sale_qty)} / 退 {qty(r.return_qty)}</span>
      </>,
    },
    { title: '净销售额', num: true, show: (r) => <span className={big(r.net_sales).lt(0) ? 'bad-text' : ''}>{money(r.net_sales)}</span> },
    { title: '成本', num: true, hide: !cost, show: (r) => money(r.cost) },
    { title: '毛利', num: true, hide: !cost, show: (r) => <span className={big(r.profit).lt(0) ? 'bad-text' : ''}>{money(r.profit)}</span> },
    { title: '提成', num: true, show: (r) => <CommissionCell r={r} /> },
  ]

  const planCols: Column[] = [
    { title: '适用范围', show: (r) => <span className="row"><b>{r.account ? r.account_name : '全公司默认'}</b><Badge tone="main">v{r.version}</Badge>{r.account && r.account_active === false && <Badge>已停用</Badge>}</span> },
    { title: '计提口径', show: (r) => `按${BASIS[r.basis] ?? r.basis}` },
    { title: '比例', num: true, show: (r) => <span className="strong">{r.rate}%</span> },
    { title: '生效期间', show: (r) => <>{r.effective_from} {r.effective_to ? `至 ${r.effective_to}` : '起长期有效'}</> },
    { title: '状态', show: (r) => planState(r, today) },
    { title: '说明', show: (r) => <>{r.note || '-'}<span className="sub">{r.maker_name} · {time(r.created_at)}</span></> },
    {
      title: '操作',
      num: true,
      hide: !canEdit,
      show: (r) => (r.active ? <button className="btn tiny warn-line" onClick={() => setDisabling(r)}><Ban size={13} />停用</button> : <span className="mute">{r.disabled_by_name ? `${r.disabled_by_name}停用` : '已停用'}</span>),
    },
  ]

  const sorts: [string, string][] = [
    ['commission', '按提成排'],
    ['net_sales', '按净销售额排'],
    ['net_qty', '按净销量排'],
    ...(cost ? [['profit', '按毛利排'] as [string, string]] : []),
    ['docs', '按单数排'],
  ]
  const showExport = tab !== 'plans'
  const pageActions = (showExport || canEdit) ? (
    <>
      {showExport && (
        <button className="btn" aria-label="导出" disabled={exportDisabled} onClick={() => exportReport()}>
          <Download size={16} />{!small && (exporting ? '导出中…' : '导出')}
        </button>
      )}
      {canEdit && (
        <button className="btn main" onClick={() => setCreating(true)}>
          <Plus size={16} />{small ? '新方案' : '新增提成方案'}
        </button>
      )}
    </>
  ) : undefined

  return (
    <Page title="员工提成" actions={pageActions}>
      <div className="chips" style={{ marginBottom: 12 }}>
        {TABS.map(([v, label]) => (
          <button key={v} className={`chip ${tab === v ? 'on' : ''}`} onClick={() => set({ tab: v })}>
            {label}
          </button>
        ))}
      </div>

      {tab !== 'plans' ? (
        <>
          <div className="filters card report-period" style={{ marginBottom: 16 }}>
            <Range since={f.since} until={f.until} today={today} onChange={(s, u) => set({ since: s, until: u })} />
            <Pick aria-label="统计口径" value={f.by} onChange={(by) => set({ by, account: by === 'maker' && Number(f.account) < 0 ? '' : f.account })} options={BY_OPTIONS} />
            {warehouseRows.length > 1 && (
              <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={warehouseRows.map((w) => [w.id, w.name])} />
            )}
            {!own && memberRows.length > 0 && (
              <Pick aria-label="员工" value={f.account} empty="全部员工" onChange={(account) => set({ account })} options={memberRows.map((m) => [m.account, m.name])} />
            )}
            <Search value={f.q} onChange={(q) => set({ q })} placeholder={tab === 'detail' ? '搜单号、客户、员工' : '搜员工姓名'} />
          </div>

          {d && (
            <div className="stats" style={{ marginBottom: 16 }}>
              <div className="stat">
                <span>净销售额</span>
                <b className={big(d.net_sales).lt(0) ? 'bad-text' : ''}>{money(d.net_sales)}</b>
                {big(d.return_amount).gt(0) && <small>已减退货 {money(d.return_amount)}</small>}
              </div>
              <div className="stat">
                <span>净销量（基本单位）</span>
                <b className={big(d.net_qty).lt(0) ? 'bad-text' : ''}>{qty(d.net_qty)}</b>
                <small>销 {qty(d.sale_qty)} / 退 {qty(d.return_qty)}</small>
              </div>
              <div className="stat">
                <span>有效单据</span>
                <b>{d.docs}</b>
                <small>销售 {d.sale_docs} / 退货 {d.return_docs}</small>
              </div>
              {cost && (
                <>
                  <div className="stat"><span>销售成本</span><b>{money(d.cost)}</b></div>
                  <div className="stat"><span>毛利</span><b className={big(d.profit).lt(0) ? 'bad-text' : ''}>{money(d.profit)}</b></div>
                </>
              )}
              <div className="stat">
                <span>应计提成</span>
                {d.commission_masked ? <b className="soft">需成本权限</b> : <b className={big(d.commission).lt(0) ? 'bad-text' : ''}>{money(d.commission)}</b>}
                <small>{d.commission_masked ? '含毛利计提方案，已隐藏' : d.unconfigured_docs > 0 ? `${d.unconfigured_docs} 张未设方案，按 0 计提` : '全期间数据库累计'}</small>
              </div>
            </div>
          )}

          <div className="card">
            {tab === 'summary' && d && d.count > 1 && (
              <div className="filters">
                <div className="chips">
                  {sorts.map(([v, t]) => (
                    <button key={v} className={`chip ${summarySort === v ? 'on' : ''}`} onClick={() => set({ sort: v })}>{t}</button>
                  ))}
                </div>
              </div>
            )}
            {tab === 'summary' ? (
              <List
                data={report}
                columns={summaryCols}
                dense
                onPage={(n) => set({ page: String(n) })}
                onRow={(r) => set({ tab: 'detail', account: r.account != null ? String(r.account) : '' })}
                empty="这段时间没有已审核的销售或退货单"
                card={(r) => <>
                  <div className="line"><b className="ell">{r.name}</b><span className="amount"><CommissionCell r={r} /></span></div>
                  <div className="line soft"><small>净销 {money(r.net_sales)} · 净量 {qty(r.net_qty)}（销 {qty(r.sale_qty)} / 退 {qty(r.return_qty)}）</small></div>
                  <div className="line soft"><small>{r.docs} 单（销 {r.sale_docs} / 退 {r.return_docs}）</small>{cost && <small>毛利 {money(r.profit)}</small>}</div>
                  {r.unconfigured_docs > 0 && <div className="line mute"><small>{r.unconfigured_docs} 单未设方案</small></div>}
                </>}
              />
            ) : (
              <List
                data={report}
                columns={detailCols}
                dense
                to={(r) => `/doc/${r.id}`}
                onPage={(n) => set({ page: String(n) })}
                empty="这段时间没有符合条件的单据明细"
                card={(r) => <>
                  <div className="line">
                    <span className="row"><b className="ell">{r.no}</b><Badge tone={r.type === 'sale' ? 'main' : 'warn'}>{r.type === 'sale' ? '销售' : '退货'}</Badge></span>
                    <span className="amount"><CommissionCell r={r} /></span>
                  </div>
                  <div className="line soft">
                    <small className="ell">{[r.party_name, r.warehouse_name, r.account_name].filter(Boolean).join(' · ')}</small>
                    <small>净销 {money(r.net_sales)}{cost ? ` · 毛利 ${money(r.profit)}` : ''}</small>
                  </div>
                  <div className="line mute">
                    <small>{day(r.date)}{r.src_no ? ` · 原单 ${r.src_no}` : ''} · 净量 {qty(r.net_qty)}（销 {qty(r.sale_qty)} / 退 {qty(r.return_qty)}）</small>
                    <small>{r.plan_id ? `${r.plan_scope === 'member' ? '个人' : '默认'} v${r.plan_version} ${BASIS[r.plan_basis]} ${r.plan_rate}%` : '未设方案'}</small>
                  </div>
                </>}
              />
            )}
          </div>
          <p className="mute" style={{ marginTop: 12 }}>
            只统计已审核单据，数量按商品基本单位汇总，每单提成四舍五入到分。退货按原单归属人和方案冲回。未设方案的单据按 0 计算。此表仅供核对。
          </p>
        </>
      ) : (
        <>
          <div className="filters card" style={{ marginBottom: 16 }}>
            <Pick aria-label="方案范围" value={f.scope} onChange={(scope) => set({ scope })} options={PLAN_SCOPES} />
            <Pick aria-label="方案状态" value={f.status} onChange={(status) => set({ status })} options={PLAN_STATUS} />
            {!own && memberRows.length > 0 && (
              <Pick aria-label="员工" value={f.account} empty="全部员工" onChange={(account) => set({ account })} options={memberRows.map((m) => [m.account, m.name])} />
            )}
          </div>
          <div className="card">
            <List
              data={plans}
              columns={planCols}
              dense
              onPage={(n) => set({ page: String(n) })}
              empty="还没有设置提成方案（未设置时不自动计提）"
              emptyAction={canEdit && <button className="btn main" onClick={() => setCreating(true)}>设置第一套方案</button>}
              card={(r) => <>
                <div className="line">
                  <span className="row"><b>{r.account ? r.account_name : '全公司默认'}</b><Badge tone="main">v{r.version}</Badge>{planState(r, today)}</span>
                  <span className="amount">{r.rate}%</span>
                </div>
                <div className="line soft">
                  <small>按{BASIS[r.basis] ?? r.basis} · {r.effective_from} {r.effective_to ? `至 ${r.effective_to}` : '起'}</small>
                  {canEdit && r.active && <button className="btn tiny warn-line" onClick={() => setDisabling(r)}>停用</button>}
                </div>
                {r.note && <div className="line mute"><small>{r.note}</small></div>}
              </>}
            />
          </div>
          <p className="mute" style={{ marginTop: 12 }}>
            职员或业务员的个人方案优先于公司默认方案。新版本的生效日须晚于上一版本。
          </p>
        </>
      )}

      {creating && <PlanForm today={today} members={people.filter((m) => m.active)} onClose={() => setCreating(false)} />}
      {disabling && <DisablePlanForm plan={disabling} today={today} onClose={() => setDisabling(null)} />}
    </Page>
  )
}

function PlanForm({ today, members, onClose }: { today: string; members: Row[]; onClose: () => void }) {
  const [account, setAccount] = useState('')
  const [basis, setBasis] = useState('sales')
  const [rate, setRate] = useState('')
  const [effectiveFrom, setEffectiveFrom] = useState(today)
  const [effectiveTo, setEffectiveTo] = useState('')
  const [note, setNote] = useState('')
  const same = useSame<{ key: string }>()

  const save = async () => {
    if (!rate.trim()) throw new Error('请填写提成比例')
    const r = big(rate)
    if (r.lt(0) || r.gt(100)) throw new Error('提成比例需在 0 到 100 之间')
    if (!effectiveFrom) throw new Error('请选择生效日期')
    if (effectiveTo && effectiveTo < effectiveFrom) throw new Error('止期不能早于生效日期')
    const { key } = same([account, basis, rate, effectiveFrom, effectiveTo, note.trim()], () => ({ key: newKey() }))
    await post('/commission/plans', {
      key,
      account: account ? Number(account) : null,
      basis,
      rate,
      effective_from: effectiveFrom,
      effective_to: effectiveTo || null,
      note: note.trim(),
    })
    toast('方案已保存')
  }

  return (
    <FormSheet title="新增提成方案" onClose={onClose} onSave={save}>
      <Field label="适用对象" hint="不选职员或业务员即为全公司默认方案">
        <Pick value={account} onChange={setAccount} empty="全公司默认" options={members.map((m) => [m.account, m.name])} />
      </Field>
      <Field label="计提口径" must>
        <Pick value={basis} onChange={setBasis} options={[['sales', '按净销售额'], ['profit', '按毛利']]} />
      </Field>
      <Field label="提成比例（%）" must hint="0 到 100，最多 4 位小数">
        <Num value={rate} places={4} placeholder="例如 5 或 12.5" onChange={setRate} />
      </Field>
      <Field label="生效日期" must hint="需晚于同范围现有生效版本">
        <input className="input" type="date" value={effectiveFrom} onChange={(e) => setEffectiveFrom(e.target.value)} />
      </Field>
      <Field label="止期（可选）" hint="留空表示长期有效直到新版本生效">
        <input className="input" type="date" min={effectiveFrom || undefined} value={effectiveTo} onChange={(e) => setEffectiveTo(e.target.value)} />
      </Field>
      <Field label="备注">
        <Text value={note} maxLength={200} placeholder="例如：二季度起调整提成" onChange={setNote} />
      </Field>
    </FormSheet>
  )
}

function DisablePlanForm({ plan, today, onClose }: { plan: Row; today: string; onClose: () => void }) {
  const minDay = String(plan.effective_from)
  const defaultEnd = today >= minDay ? today : minDay
  const [mode, setMode] = useState<'until' | 'now'>('until')
  const [effectiveTo, setEffectiveTo] = useState<string>(plan.effective_to ?? defaultEnd)

  const save = async () => {
    if (mode === 'until' && (!effectiveTo || effectiveTo < minDay)) {
      throw new Error('止期不能早于生效日期')
    }
    await post(`/commission/plans/${plan.id}/disable`, {
      rev: plan.rev,
      ...(mode === 'until' ? { effective_to: effectiveTo } : {}),
    })
    toast(mode === 'until' ? '已设置方案止期' : '方案已停用')
  }

  return (
    <FormSheet title={`停用方案（${plan.account ? plan.account_name : '全公司默认'} v${plan.version}）`} onClose={onClose} onSave={save} save={mode === 'until' ? '保存止期' : '确认停用'}>
      <div className="wide chips">
        <button type="button" className={`chip ${mode === 'until' ? 'on' : ''}`} onClick={() => setMode('until')}>设置止期（保留历史）</button>
        <button type="button" className={`chip ${mode === 'now' ? 'on' : ''}`} onClick={() => setMode('now')}>立即停用该版本</button>
      </div>
      {mode === 'until' ? (
        <Field label="有效截止日期（含当日）" wide must hint={`含截止日，日期须在以下日期当天或之后  ${minDay}`}>
          <input className="input" type="date" min={minDay} value={effectiveTo} onChange={(e) => setEffectiveTo(e.target.value)} />
        </Field>
      ) : (
        <p className="wide soft">立即停用会重算历史提成。原先按 {minDay} 生效的 {plan.rate}% 方案计算的单据，将改用当时有效的其他方案。</p>
      )}
    </FormSheet>
  )
}
