import { FlaskConical, Plus, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { ApiError, refresh, useGet } from '../api'
import { useOpsAuth } from '../auth'
import { iso, time } from '../format'
import type {
  CompanyActionKind,
  CompanyFilterScope,
  CompanyPurpose,
  CompanySubKind,
  ExistingAccountChoice,
  VendorCompany,
  VendorCompanyActionPayload,
  VendorCompanyCreatePayload,
  VendorCompanyUsage,
  VendorLedgerEntry,
  VendorPaged,
} from '../types'
import { Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Search, Sheet, Text, Toggle, toast } from '../ui'
import {
  COMPANY_ACTION_LABELS,
  COMPANY_ACTION_PERMISSIONS,
  COMPANY_PURPOSE_LABELS,
  COMPANY_SUB_KIND_LABELS,
  companyScopeToParams,
  conflictMessage,
  createCompany,
  DEFAULT_PAGE_SIZE,
  maskPhone,
  resolveCompanyPurpose,
  resolveCompanySubKind,
  runCompanyAction,
  validateCompanyAction,
  vendorCompaniesPath,
  vendorCompanyLedgerPath,
  vendorCompanyPath,
} from '../vendorApi'

function addOneYear(today: string): string {
  const [y, m, d] = today.split('-').map(Number)
  if (!y || !m || !d) return iso(new Date(Date.now() + 365 * 86400_000))
  return iso(new Date(y + 1, m - 1, d))
}

function addDays(today: string, days: number): string {
  const [y, m, d] = today.split('-').map(Number)
  if (!y || !m || !d) return iso(new Date(Date.now() + days * 86400_000))
  return iso(new Date(y, m - 1, d + days))
}

function purposeBadge(company: VendorCompany) {
  const p = resolveCompanyPurpose(company)
  const tone = p === 'customer' ? 'ok' : p === 'demo' ? 'warn' : ''
  return <Badge tone={tone}>{COMPANY_PURPOSE_LABELS[p]}</Badge>
}

function subKindBadge(company: VendorCompany) {
  const s = resolveCompanySubKind(company)
  const tone = s === 'paid' ? 'ok' : s === 'trial' ? 'warn' : ''
  return <Badge tone={tone}>{COMPANY_SUB_KIND_LABELS[s]}</Badge>
}

function stateBadge(company: VendorCompany, today: string) {
  if (company.opening_stuck) return <Badge tone="bad">开通卡住</Badge>
  if (company.frozen) return <Badge tone="bad">已暂停</Badge>
  if (company.expires < today) return <Badge tone="warn">已到期</Badge>
  return <Badge tone="ok">使用中</Badge>
}

function formatLedgerDelta(entry: VendorLedgerEntry): string {
  const parts: string[] = []
  if (entry.delta_seats !== null && entry.delta_seats !== 0) {
    parts.push(`席位 ${entry.delta_seats > 0 ? '+' : ''}${entry.delta_seats}`)
  }
  if (entry.old_expires || entry.new_expires) {
    parts.push(`${entry.old_expires ?? '—'} → ${entry.new_expires ?? '—'}`)
  }
  return parts.length ? parts.join('；') : '—'
}

export function CompaniesPage({ mode }: { mode: 'customer' | 'sandbox' }) {
  const { can } = useOpsAuth()
  const canCreate = can('company.create')
  // 敏感搜索词和筛选仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [scope, setScope] = useState<CompanyFilterScope>(mode === 'customer' ? 'customer' : 'test')
  const [selectedSnapshot, setSelectedSnapshot] = useState<VendorCompany | null>(null)
  const [createMode, setCreateMode] = useState<'customer' | 'test' | null>(null)

  const filterParams = companyScopeToParams(scope)
  const path = vendorCompaniesPath({ q, ...filterParams, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorCompany>>(path)
  const today = data.data?.today ?? iso(new Date())
  const rows = data.data?.rows ?? []

  // 始终从最新列表数据读取正在查看的企业，确保 409 刷新后 version 与字段同步更新
  const selected = selectedSnapshot
    ? (rows.find((r) => r.id === selectedSnapshot.id) ?? selectedSnapshot)
    : null

  const title = mode === 'customer' ? '企业管理' : '测试与试用'
  const scopes: { value: CompanyFilterScope; label: string }[] =
    mode === 'customer'
      ? [
          { value: 'customer', label: '正式客户' },
          { value: 'all', label: '全部企业' },
        ]
      : [
          { value: 'test', label: '测试企业' },
          { value: 'demo', label: '演示企业' },
          { value: 'trial', label: '试用订阅' },
          { value: 'all', label: '全部企业' },
        ]

  return (
    <Page
      title={title}
      sub={<Badge>{mode === 'customer' ? '服务端筛选 · 正式客户视图' : '服务端筛选 · 测试与演示视图'}</Badge>}
      actions={
        <>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
          </button>
          {canCreate &&
            (mode === 'sandbox' ? (
              <button type="button" className="btn main" onClick={() => setCreateMode('test')}>
                <FlaskConical size={15} />
                <span>新建测试企业</span>
              </button>
            ) : (
              <button type="button" className="btn main" onClick={() => setCreateMode('customer')}>
                <Plus size={15} />
                <span>开通企业</span>
              </button>
            ))}
        </>
      }
    >
      <div className="card">
        <div className="v-toolbar">
          <Search
            value={q}
            onChange={(next) => {
              setQ(next)
              setPage(1)
            }}
            placeholder="搜企业名、老板、手机号、备注"
          />
          <div className="v-chips" role="tablist" aria-label="企业视图筛选">
            {scopes.map((s) => (
              <button
                key={s.value}
                type="button"
                className={`chip ${scope === s.value ? 'on' : ''}`}
                onClick={() => {
                  setScope(s.value)
                  setPage(1)
                }}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>

        {data.error ? (
          <Empty text={data.error.message}>
            <button type="button" className="btn" onClick={() => data.refetch()}>
              重试
            </button>
          </Empty>
        ) : !data.data ? (
          <Loading />
        ) : !rows.length ? (
          <Empty text={mode === 'sandbox' ? '暂无符合条件的测试或试用企业' : '没有符合条件的企业'} />
        ) : (
          <>
            <div className="v-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>企业</th>
                    <th>老板</th>
                    <th>用途 / 订阅</th>
                    <th className="r">席位</th>
                    <th>到期日</th>
                    <th>状态</th>
                    <th>备注</th>
                    <th>开通时间</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="tap" onClick={() => setSelectedSnapshot(r)}>
                      <td>
                        <b>{r.name}</b>
                        <span className="v-sub">编号 {r.id} · {r.plan || '未设套餐'}</span>
                      </td>
                      <td>
                        {r.owner_name}
                        <span className="v-sub">{maskPhone(r.phone)}</span>
                      </td>
                      <td>
                        <div className="row" style={{ gap: 4 }}>
                          {purposeBadge(r)}
                          {subKindBadge(r)}
                        </div>
                      </td>
                      <td className="r">{r.seats}</td>
                      <td>{r.expires}</td>
                      <td>{stateBadge(r, today)}</td>
                      <td className="soft">{r.note || '—'}</td>
                      <td className="soft">{r.created_at.slice(0, 10)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={data.data.page} size={data.data.size} count={data.data.count} onPage={setPage} />
          </>
        )}
      </div>

      {createMode && canCreate && (
        <NewCompanySheet
          today={today}
          preset={createMode}
          onClose={() => setCreateMode(null)}
        />
      )}

      {selected && (
        <CompanyDetailSheet
          company={selected}
          today={today}
          onRefreshList={async () => {
            await data.refetch()
          }}
          onClose={() => setSelectedSnapshot(null)}
        />
      )}
    </Page>
  )
}

function NewCompanySheet({
  today,
  preset,
  onClose,
}: {
  today: string
  preset: 'customer' | 'test'
  onClose: () => void
}) {
  const isTest = preset === 'test'
  const [name, setName] = useState('')
  const [owner, setOwner] = useState('')
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [plan, setPlan] = useState(isTest ? '测试版' : '标准版')
  const [seats, setSeats] = useState(isTest ? '3' : '5')
  const [expires, setExpires] = useState(isTest ? addDays(today, 30) : addOneYear(today))
  const [note, setNote] = useState(isTest ? '运营后台一键创建测试企业' : '')
  const [trial, setTrial] = useState(isTest)
  const [purpose, setPurpose] = useState<CompanyPurpose>(isTest ? 'test' : 'customer')
  const [subKind, setSubKind] = useState<CompanySubKind>(isTest ? 'trial' : 'paid')
  // 服务端说这个手机号已有账号后才出现，换手机号就重新来
  const [taken, setTaken] = useState(false)
  const [existing, setExisting] = useState<ExistingAccountChoice | ''>('')
  const [reason, setReason] = useState('')

  return (
    <FormSheet
      title={isTest ? '新建测试企业' : '开通企业'}
      save={isTest ? '创建测试企业' : '开通'}
      onClose={onClose}
      onSave={async () => {
        if (!name.trim()) throw new Error('请填写企业名称')
        if (!owner.trim()) throw new Error('请填写老板姓名')
        if (!/^\d{11}$/.test(phone)) throw new Error('请输入 11 位手机号')
        if (password.length < 8) throw new Error('初始密码至少 8 位')
        const seatNum = Number(seats)
        if (!Number.isInteger(seatNum) || seatNum < 1) throw new Error('席位数需为正整数')
        if (taken && !existing) throw new Error('请选择已有账号的密码怎么处理')
        if (existing === 'reset' && !reason.trim()) throw new Error('请填写重设密码的原因')
        const payload: VendorCompanyCreatePayload = {
          name: name.trim(),
          owner: owner.trim(),
          phone,
          password,
          seats: seatNum,
          expires,
          note: note.trim(),
          trial,
          plan: plan.trim() || '标准版',
          purpose,
          sub_kind: subKind,
          ...(existing ? { existing } : {}),
          ...(existing === 'reset' ? { reason: reason.trim() } : {}),
        }
        try {
          await createCompany(payload)
        } catch (e) {
          if (e instanceof ApiError && e.code === 'account_exists') {
            setTaken(true)
            toast(e.message)
            return false
          }
          throw e
        }
        toast(
          existing === 'keep'
            ? '已开通，老板用原来的密码登录'
            : isTest
              ? '测试企业已创建'
              : '已开通，把手机号和初始密码告诉老板即可登录',
        )
      }}
    >
      <Field label="企业名称" must wide>
        <Text value={name} autoFocus maxLength={80} onChange={setName} />
      </Field>
      <Field label="老板姓名" must>
        <Text value={owner} maxLength={40} onChange={setOwner} />
      </Field>
      <Field label="手机号" must>
        <Text
          value={phone}
          inputMode="numeric"
          onChange={(v) => {
            setPhone(v.replace(/\D/g, '').slice(0, 11))
            setTaken(false)
            setExisting('')
          }}
        />
      </Field>
      {taken && (
        <>
          <div className="wide v-banner-bad" role="alert">
            <span>这个手机号已经有账号。请先和老板本人核实，再选择密码怎么处理。</span>
          </div>
          <Field label="已有账号的密码" must wide hint="重设后，该账号在所有企业的登录都会退出，绑定的设备也会作废">
            <Pick
              value={existing}
              options={[
                ['', '请选择'],
                ['keep', '保留原密码（老客户再开一家）'],
                ['reset', '重设为下面的初始密码（手机号被别人抢先注册）'],
              ]}
              onChange={(v) => setExisting(v as ExistingAccountChoice | '')}
            />
          </Field>
          {existing === 'reset' && (
            <Field label="重设原因" must wide hint="将记入操作审计">
              <Text value={reason} maxLength={200} placeholder="例如 已电话核实是本人" onChange={setReason} />
            </Field>
          )}
        </>
      )}
      <Field
        label="初始密码"
        must
        hint={trial ? '至少 8 位，试用企业须使用未注册手机号' : '至少 8 位'}
      >
        <Text type="password" value={password} autoComplete="new-password" onChange={setPassword} />
      </Field>
      <Field label="套餐">
        <Text value={plan} maxLength={50} onChange={setPlan} />
      </Field>
      <Field label="企业用途">
        <Pick
          value={purpose}
          options={[
            ['customer', '正式客户'],
            ['test', '测试企业'],
            ['demo', '演示企业'],
          ]}
          onChange={(v) => setPurpose(v as CompanyPurpose)}
        />
      </Field>
      <Field label="订阅类型">
        <Pick
          value={subKind}
          options={[
            ['paid', '付费订阅'],
            ['trial', '试用'],
            ['gift', '赠送'],
          ]}
          onChange={(v) => setSubKind(v as CompanySubKind)}
        />
      </Field>
      <Field label="账号席位">
        <Text value={seats} inputMode="numeric" onChange={(v) => setSeats(v.replace(/\D/g, ''))} />
      </Field>
      <Field label="到期日">
        <Text type="date" value={expires} onChange={setExpires} />
      </Field>
      <Field label="备注" wide>
        <Text value={note} maxLength={500} onChange={setNote} />
      </Field>
      <div className="wide">
        <Toggle
          label="隔离试用企业"
          hint="独立企业、到期停用，不共享账号"
          on={trial}
          onChange={setTrial}
        />
      </div>
    </FormSheet>
  )
}

function CompanyDetailSheet({
  company,
  today,
  onRefreshList,
  onClose,
}: {
  company: VendorCompany
  today: string
  onRefreshList: () => Promise<void>
  onClose: () => void
}) {
  const { can } = useOpsAuth()
  const [tab, setTab] = useState<'detail' | 'ledger'>('detail')
  const [activeAction, setActiveAction] = useState<CompanyActionKind | null>(null)
  // GET /vendor/companies/{ref} 仅返回使用量统计，不覆盖 company 的基础元数据
  const usageQuery = useGet<VendorCompanyUsage>(vendorCompanyPath(company.id), undefined, { keep: false })
  const ledgerQuery = useGet<{ rows: VendorLedgerEntry[] } | VendorLedgerEntry[]>(
    tab === 'ledger' ? vendorCompanyLedgerPath(company.id) : null,
    undefined,
    { keep: false },
  )
  const usage = usageQuery.data
  const ledgerRows = Array.isArray(ledgerQuery.data)
    ? ledgerQuery.data
    : (ledgerQuery.data?.rows ?? [])

  const canBilling = can(COMPANY_ACTION_PERMISSIONS.renew)
  const canNote = can(COMPANY_ACTION_PERMISSIONS.note)
  const canFreeze = can(COMPANY_ACTION_PERMISSIONS.freeze)
  const hasAnyAction = canBilling || canNote || canFreeze

  return (
    <>
      <Sheet
        title={
          <span className="row">
            <span>{company.name}</span>
            {stateBadge(company, today)}
          </span>
        }
        wide
        onClose={onClose}
        foot={
          <>
            <span className="soft" style={{ fontSize: 12 }}>
              编号 {company.id} · 版本 v{company.version}
            </span>
            <span className="push" />
            <button type="button" className="btn" onClick={onClose}>
              关闭
            </button>
          </>
        }
      >
        <div className="v-chips" style={{ marginBottom: 12 }}>
          <button
            type="button"
            className={`chip ${tab === 'detail' ? 'on' : ''}`}
            onClick={() => setTab('detail')}
          >
            详情与操作
          </button>
          <button
            type="button"
            className={`chip ${tab === 'ledger' ? 'on' : ''}`}
            onClick={() => setTab('ledger')}
          >
            变更台账
          </button>
        </div>

        {tab === 'detail' ? (
          <>
            {usageQuery.error && (
              <div className="v-banner-warn">使用量加载失败：{usageQuery.error.message}</div>
            )}
            <dl className="facts" style={{ padding: 0 }}>
              <div>
                <dt>老板</dt>
                <dd>{company.owner_name}（{maskPhone(company.phone)}）</dd>
              </div>
              <div>
                <dt>套餐</dt>
                <dd>{company.plan || '—'}</dd>
              </div>
              <div>
                <dt>用途</dt>
                <dd>{purposeBadge(company)}</dd>
              </div>
              <div>
                <dt>订阅类型</dt>
                <dd>{subKindBadge(company)}</dd>
              </div>
              <div>
                <dt>账号席位</dt>
                <dd>{company.seats}</dd>
              </div>
              <div>
                <dt>到期日</dt>
                <dd>{company.expires}</dd>
              </div>
              {usage && (
                <>
                  <div>
                    <dt>成员 / 仓库</dt>
                    <dd>{usage.members} 人 / {usage.warehouses} 仓</dd>
                  </div>
                  <div>
                    <dt>商品 / 单据</dt>
                    <dd>{usage.products} 件 / {usage.docs} 单</dd>
                  </div>
                  <div>
                    <dt>最近使用</dt>
                    <dd>{usage.last_used ? time(usage.last_used) : '还没用过'}</dd>
                  </div>
                </>
              )}
              <div>
                <dt>开通时间</dt>
                <dd>{company.created_at.slice(0, 10)}</dd>
              </div>
            </dl>

            <div className="v-detail-note">
              <b>备注：</b>{company.note || '无'}
            </div>

            {hasAnyAction ? (
              <>
                <div className="v-section-title">独立变更动作（均需填写变更原因并写入台账）</div>
                <div className="v-action-grid">
                  {canBilling && (
                    <>
                      <button type="button" className="btn main" onClick={() => setActiveAction('renew')}>
                        续期
                      </button>
                      <button type="button" className="btn" onClick={() => setActiveAction('seats')}>
                        改席位
                      </button>
                      <button type="button" className="btn" onClick={() => setActiveAction('plan')}>
                        改套餐
                      </button>
                      <button type="button" className="btn" onClick={() => setActiveAction('purpose')}>
                        改用途
                      </button>
                      <button type="button" className="btn" onClick={() => setActiveAction('sub_kind')}>
                        改订阅
                      </button>
                    </>
                  )}
                  {canNote && (
                    <button type="button" className="btn" onClick={() => setActiveAction('note')}>
                      改备注
                    </button>
                  )}
                  {canFreeze &&
                    (company.frozen ? (
                      <button type="button" className="btn" onClick={() => setActiveAction('unfreeze')}>
                        恢复使用
                      </button>
                    ) : (
                      <button type="button" className="btn warn-line" onClick={() => setActiveAction('freeze')}>
                        暂停使用
                      </button>
                    ))}
                </div>
              </>
            ) : (
              <p className="soft" style={{ marginTop: 14, fontSize: 13 }}>
                当前角色仅具有只读权限，无法修改企业信息。
              </p>
            )}
          </>
        ) : ledgerQuery.error ? (
          <Empty text={ledgerQuery.error.message}>
            <button type="button" className="btn" onClick={() => ledgerQuery.refetch()}>
              重试
            </button>
          </Empty>
        ) : !ledgerQuery.data ? (
          <Loading />
        ) : (
          <>
            <div className="v-banner-warn" style={{ marginBottom: 10 }}>
              金额与参考号仅作人工登记记录，不代表线上支付确认或自动对账。
            </div>
            {!ledgerRows.length ? (
              <Empty text="暂无变更台账记录" />
            ) : (
              <div className="v-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>类型</th>
                      <th>席位 / 到期日变更</th>
                      <th>金额 / 参考号（人工登记）</th>
                      <th>备注</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ledgerRows.map((entry) => (
                      <tr key={entry.id}>
                        <td className="soft" style={{ whiteSpace: 'nowrap' }}>{time(entry.at)}</td>
                        <td>
                          <Badge>
                            {COMPANY_ACTION_LABELS[entry.kind as CompanyActionKind] ?? entry.kind}
                          </Badge>
                        </td>
                        <td className="soft">{formatLedgerDelta(entry)}</td>
                        <td className="soft">
                          {entry.amount || entry.ref_no ? `${entry.amount ?? ''} ${entry.ref_no ?? ''}`.trim() : '—'}
                        </td>
                        <td>{entry.note || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Sheet>

      {activeAction && (
        <CompanyActionSheet
          company={company}
          today={today}
          action={activeAction}
          onClose={() => setActiveAction(null)}
          onConflict={async () => {
            await Promise.all([onRefreshList(), usageQuery.refetch()])
          }}
          onDone={async () => {
            setActiveAction(null)
            await refresh()
            await Promise.all([onRefreshList(), usageQuery.refetch()])
          }}
        />
      )}
    </>
  )
}

function CompanyActionSheet({
  company,
  today,
  action,
  onClose,
  onConflict,
  onDone,
}: {
  company: VendorCompany
  today: string
  action: CompanyActionKind
  onClose: () => void
  onConflict: () => Promise<void>
  onDone: () => Promise<void>
}) {
  const [expires, setExpires] = useState(company.expires)
  const [seats, setSeats] = useState(String(company.seats))
  const [plan, setPlan] = useState(company.plan)
  const [note, setNote] = useState(company.note)
  const [purpose, setPurpose] = useState<CompanyPurpose>(resolveCompanyPurpose(company))
  const [subKind, setSubKind] = useState<CompanySubKind>(resolveCompanySubKind(company))
  const [amount, setAmount] = useState('')
  const [refNo, setRefNo] = useState('')
  const [reason, setReason] = useState('')
  const [conflict, setConflict] = useState<string | null>(null)

  return (
    <FormSheet
      title={`${COMPANY_ACTION_LABELS[action]} — ${company.name}`}
      save="确认提交"
      onClose={onClose}
      onSave={async () => {
        const payload: VendorCompanyActionPayload = {
          action,
          version: company.version,
          reason: reason.trim(),
          ...(action === 'renew' ? { expires, ...(amount.trim() ? { amount: amount.trim() } : {}), ...(refNo.trim() ? { ref_no: refNo.trim() } : {}) } : {}),
          ...(action === 'seats' ? { seats: Number(seats), ...(amount.trim() ? { amount: amount.trim() } : {}), ...(refNo.trim() ? { ref_no: refNo.trim() } : {}) } : {}),
          ...(action === 'plan' ? { plan: plan.trim() } : {}),
          ...(action === 'note' ? { note: note.trim() } : {}),
          ...(action === 'purpose' ? { purpose } : {}),
          ...(action === 'sub_kind' ? { sub_kind: subKind } : {}),
        }
        const err = validateCompanyAction(payload, today)
        if (err) throw new Error(err)
        try {
          await runCompanyAction(company.id, payload)
          setConflict(null)
          toast(`已完成：${COMPANY_ACTION_LABELS[action]}`)
          await onDone()
        } catch (e) {
          if (e instanceof ApiError && e.status === 409) {
            const msg = conflictMessage(e.message)
            setConflict(msg)
            toast(msg)
            await onConflict()
            return false
          }
          throw e
        }
      }}
    >
      {conflict && (
        <div className="wide v-banner-bad" role="alert">
          <span>{conflict}（当前最新版本：v{company.version}）</span>
        </div>
      )}

      <p className="wide soft">当前数据版本：v{company.version}</p>

      {action === 'renew' && (
        <>
          <Field label="新到期日期" must wide>
            <Text type="date" value={expires} onChange={setExpires} />
          </Field>
          <Field label="金额（人工登记，选填）" hint="仅作人工记录，非线上支付确认">
            <Text value={amount} placeholder="例如 1980.00" onChange={setAmount} />
          </Field>
          <Field label="参考单号（人工登记，选填）" hint="仅作人工记录，非线上支付确认">
            <Text value={refNo} placeholder="合同/收款单号" onChange={setRefNo} />
          </Field>
        </>
      )}

      {action === 'seats' && (
        <>
          <Field label="新席位数" must wide>
            <Text
              value={seats}
              inputMode="numeric"
              onChange={(v) => setSeats(v.replace(/\D/g, ''))}
            />
          </Field>
          <Field label="金额（人工登记，选填）" hint="仅作人工记录，非线上支付确认">
            <Text value={amount} placeholder="增购费用" onChange={setAmount} />
          </Field>
          <Field label="参考单号（人工登记，选填）" hint="仅作人工记录，非线上支付确认">
            <Text value={refNo} placeholder="合同/收款单号" onChange={setRefNo} />
          </Field>
        </>
      )}

      {action === 'plan' && (
        <Field label="新套餐" must wide>
          <Text value={plan} maxLength={50} placeholder="例如 标准版 / 专业版" onChange={setPlan} />
        </Field>
      )}

      {action === 'purpose' && (
        <Field label="企业用途" must wide>
          <Pick
            value={purpose}
            options={[
              ['customer', '正式客户'],
              ['test', '测试企业'],
              ['demo', '演示企业'],
            ]}
            onChange={(v) => setPurpose(v as CompanyPurpose)}
          />
        </Field>
      )}

      {action === 'sub_kind' && (
        <Field label="订阅类型" must wide>
          <Pick
            value={subKind}
            options={[
              ['paid', '付费订阅'],
              ['trial', '试用'],
              ['gift', '赠送'],
            ]}
            onChange={(v) => setSubKind(v as CompanySubKind)}
          />
        </Field>
      )}

      {action === 'note' && (
        <Field label="备注内容" wide>
          <textarea
            className="input"
            maxLength={500}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="填写运营备注"
          />
        </Field>
      )}

      {action === 'freeze' && (
        <p className="wide soft">暂停后该企业所有账号将无法进入，业务数据完整保留。</p>
      )}

      {action === 'unfreeze' && (
        <p className="wide soft">恢复后该企业账号将可重新登录使用。</p>
      )}

      <Field label="变更原因" must wide hint="将记入企业变更台账与操作审计">
        <Text value={reason} maxLength={200} placeholder="请简述本次变更原因" onChange={setReason} />
      </Field>
    </FormSheet>
  )
}
