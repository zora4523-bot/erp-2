import { FlaskConical, Plus, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { refresh, useGet } from '../../api'
import { iso, time } from '../../format'
import { Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Search, Sheet, Text, Toggle, toast } from '../../ui'
import {
  COMPANY_ACTION_LABELS,
  COMPANY_PURPOSE_LABELS,
  COMPANY_SUB_KIND_LABELS,
  createCompany,
  DEFAULT_PAGE_SIZE,
  maskPhone,
  matchesCompanyScope,
  resolveCompanyPurpose,
  resolveCompanySubKind,
  runCompanyAction,
  validateCompanyAction,
  vendorCompaniesPath,
  vendorCompanyLedgerPath,
  vendorCompanyPath,
} from '../api'
import type {
  CompanyActionKind,
  CompanyFilterScope,
  CompanyPurpose,
  CompanySubKind,
  VendorCompany,
  VendorCompanyActionPayload,
  VendorCompanyDetail,
  VendorLedgerEntry,
  VendorPaged,
} from '../types'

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

export function CompaniesPage({ mode }: { mode: 'customer' | 'sandbox' }) {
  // 敏感搜索词和筛选仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [scope, setScope] = useState<CompanyFilterScope>(mode === 'customer' ? 'customer' : 'sandbox')
  const [selected, setSelected] = useState<VendorCompany | null>(null)
  const [createMode, setCreateMode] = useState<'customer' | 'test' | null>(null)

  const path = vendorCompaniesPath({ q, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorCompany>>(path)
  const today = data.data?.today ?? iso(new Date())
  const allRows = data.data?.rows ?? []
  const filteredRows = allRows.filter((r) => matchesCompanyScope(r, scope))

  const title = mode === 'customer' ? '企业管理' : '测试与试用'
  const scopes: { value: CompanyFilterScope; label: string }[] =
    mode === 'customer'
      ? [
          { value: 'customer', label: '正式客户' },
          { value: 'all', label: '全部企业' },
        ]
      : [
          { value: 'sandbox', label: '全部测试/试用' },
          { value: 'test', label: '测试企业' },
          { value: 'demo', label: '演示企业' },
          { value: 'trial', label: '试用订阅' },
        ]

  return (
    <Page
      title={title}
      sub={<Badge>{mode === 'customer' ? '默认正式客户视图' : '隔离测试与演示视图'}</Badge>}
      actions={
        <>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
          </button>
          {mode === 'sandbox' ? (
            <button type="button" className="btn main" onClick={() => setCreateMode('test')}>
              <FlaskConical size={15} />
              <span>新建测试企业</span>
            </button>
          ) : (
            <button type="button" className="btn main" onClick={() => setCreateMode('customer')}>
              <Plus size={15} />
              <span>开通企业</span>
            </button>
          )}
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
                onClick={() => setScope(s.value)}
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
        ) : !filteredRows.length ? (
          <Empty
            text={
              allRows.length > 0
                ? '当前页没有符合筛选条件的企业，可切换筛选视图或翻页查看'
                : mode === 'sandbox'
                  ? '暂无测试或试用企业'
                  : '还没有企业'
            }
          />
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
                  {filteredRows.map((r) => (
                    <tr key={r.id} className="tap" onClick={() => setSelected(r)}>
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

      {createMode && (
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
          onClose={() => setSelected(null)}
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
        await createCompany({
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
        })
        toast(isTest ? '测试企业已创建' : '已开通，把手机号和初始密码告诉老板即可登录')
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
          onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))}
        />
      </Field>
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
            ['internal', '内部'],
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
  onClose,
}: {
  company: VendorCompany
  today: string
  onClose: () => void
}) {
  const [tab, setTab] = useState<'detail' | 'ledger'>('detail')
  const [activeAction, setActiveAction] = useState<CompanyActionKind | null>(null)
  const detailQuery = useGet<VendorCompanyDetail>(vendorCompanyPath(company.id), undefined, { keep: false })
  const ledgerQuery = useGet<{ rows: VendorLedgerEntry[] } | VendorLedgerEntry[]>(
    tab === 'ledger' ? vendorCompanyLedgerPath(company.id) : null,
    undefined,
    { keep: false },
  )
  const d = detailQuery.data ?? company
  const version = detailQuery.data?.version ?? company.version ?? 0
  const ledgerRows = Array.isArray(ledgerQuery.data)
    ? ledgerQuery.data
    : (ledgerQuery.data?.rows ?? [])

  return (
    <>
      <Sheet
        title={
          <span className="row">
            <span>{d.name}</span>
            {stateBadge(d, today)}
          </span>
        }
        wide
        onClose={onClose}
        foot={
          <>
            <span className="soft" style={{ fontSize: 12 }}>
              编号 {d.id} · 版本 v{version}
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
            {detailQuery.error && (
              <div className="v-banner-warn">详情加载失败：{detailQuery.error.message}</div>
            )}
            <dl className="facts" style={{ padding: 0 }}>
              <div>
                <dt>老板</dt>
                <dd>{d.owner_name}（{maskPhone(d.phone)}）</dd>
              </div>
              <div>
                <dt>套餐</dt>
                <dd>{d.plan || '—'}</dd>
              </div>
              <div>
                <dt>用途</dt>
                <dd>{purposeBadge(d)}</dd>
              </div>
              <div>
                <dt>订阅类型</dt>
                <dd>{subKindBadge(d)}</dd>
              </div>
              <div>
                <dt>账号席位</dt>
                <dd>{d.seats}</dd>
              </div>
              <div>
                <dt>到期日</dt>
                <dd>{d.expires}</dd>
              </div>
              {detailQuery.data && (
                <>
                  <div>
                    <dt>成员 / 仓库</dt>
                    <dd>{detailQuery.data.members} 人 / {detailQuery.data.warehouses} 仓</dd>
                  </div>
                  <div>
                    <dt>商品 / 单据</dt>
                    <dd>{detailQuery.data.products} 件 / {detailQuery.data.docs} 单</dd>
                  </div>
                  <div>
                    <dt>最近使用</dt>
                    <dd>{detailQuery.data.last_used ? time(detailQuery.data.last_used) : '还没用过'}</dd>
                  </div>
                </>
              )}
              <div>
                <dt>开通时间</dt>
                <dd>{d.created_at.slice(0, 10)}</dd>
              </div>
            </dl>

            <div className="v-detail-note">
              <b>备注：</b>{d.note || '无'}
            </div>

            <div className="v-section-title">独立变更动作（均需填写变更原因并写入台账）</div>
            <div className="v-action-grid">
              <button type="button" className="btn main" onClick={() => setActiveAction('renew')}>
                续期
              </button>
              <button type="button" className="btn" onClick={() => setActiveAction('seats')}>
                改席位
              </button>
              <button type="button" className="btn" onClick={() => setActiveAction('purpose')}>
                改用途
              </button>
              <button type="button" className="btn" onClick={() => setActiveAction('sub_kind')}>
                改订阅
              </button>
              <button type="button" className="btn" onClick={() => setActiveAction('note')}>
                改备注
              </button>
              {d.frozen ? (
                <button type="button" className="btn" onClick={() => setActiveAction('unfreeze')}>
                  恢复使用
                </button>
              ) : (
                <button type="button" className="btn warn-line" onClick={() => setActiveAction('freeze')}>
                  暂停使用
                </button>
              )}
            </div>
          </>
        ) : ledgerQuery.error ? (
          <Empty text={ledgerQuery.error.message}>
            <button type="button" className="btn" onClick={() => ledgerQuery.refetch()}>
              重试
            </button>
          </Empty>
        ) : !ledgerQuery.data ? (
          <Loading />
        ) : !ledgerRows.length ? (
          <Empty text="暂无变更台账记录" />
        ) : (
          <div className="v-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>时间</th>
                  <th>动作</th>
                  <th>变更前 → 变更后</th>
                  <th>金额 / 参考号</th>
                  <th>操作人</th>
                  <th>原因</th>
                </tr>
              </thead>
              <tbody>
                {ledgerRows.map((entry) => (
                  <tr key={entry.id}>
                    <td className="soft">{time(entry.created_at)}</td>
                    <td>
                      <Badge>
                        {COMPANY_ACTION_LABELS[entry.action as CompanyActionKind] ?? entry.action}
                      </Badge>
                    </td>
                    <td className="soft">
                      {entry.before ?? '—'} → {entry.after ?? '—'}
                    </td>
                    <td className="soft">
                      {entry.amount || entry.ref_no ? `${entry.amount ?? ''} ${entry.ref_no ?? ''}`.trim() : '—'}
                    </td>
                    <td>{entry.actor_name ?? '—'}</td>
                    <td>{entry.reason || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Sheet>

      {activeAction && (
        <CompanyActionSheet
          company={d}
          version={version}
          action={activeAction}
          onClose={() => setActiveAction(null)}
          onDone={async () => {
            setActiveAction(null)
            await refresh()
            await detailQuery.refetch()
          }}
        />
      )}
    </>
  )
}

function CompanyActionSheet({
  company,
  version,
  action,
  onClose,
  onDone,
}: {
  company: VendorCompany
  version: number
  action: CompanyActionKind
  onClose: () => void
  onDone: () => Promise<void>
}) {
  const [expires, setExpires] = useState(company.expires)
  const [seats, setSeats] = useState(String(company.seats))
  const [note, setNote] = useState(company.note)
  const [purpose, setPurpose] = useState<CompanyPurpose>(resolveCompanyPurpose(company))
  const [subKind, setSubKind] = useState<CompanySubKind>(resolveCompanySubKind(company))
  const [amount, setAmount] = useState('')
  const [refNo, setRefNo] = useState('')
  const [reason, setReason] = useState('')

  return (
    <FormSheet
      title={`${COMPANY_ACTION_LABELS[action]} — ${company.name}`}
      save="确认提交"
      onClose={onClose}
      onSave={async () => {
        const payload: VendorCompanyActionPayload = {
          action,
          version,
          reason: reason.trim(),
          ...(action === 'renew' ? { expires, ...(amount.trim() ? { amount: amount.trim() } : {}), ...(refNo.trim() ? { ref_no: refNo.trim() } : {}) } : {}),
          ...(action === 'seats' ? { seats: Number(seats), ...(amount.trim() ? { amount: amount.trim() } : {}), ...(refNo.trim() ? { ref_no: refNo.trim() } : {}) } : {}),
          ...(action === 'note' ? { note: note.trim() } : {}),
          ...(action === 'purpose' ? { purpose } : {}),
          ...(action === 'sub_kind' ? { sub_kind: subKind } : {}),
        }
        const err = validateCompanyAction(payload)
        if (err) throw new Error(err)
        await runCompanyAction(company.id, payload)
        toast(`已完成：${COMPANY_ACTION_LABELS[action]}`)
        await onDone()
      }}
    >
      {action === 'renew' && (
        <>
          <Field label="新到期日期" must wide>
            <Text type="date" value={expires} onChange={setExpires} />
          </Field>
          <Field label="金额（选填）">
            <Text value={amount} placeholder="例如 1980.00" onChange={setAmount} />
          </Field>
          <Field label="参考单号（选填）">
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
          <Field label="金额（选填）">
            <Text value={amount} placeholder="增购费用" onChange={setAmount} />
          </Field>
          <Field label="参考单号（选填）">
            <Text value={refNo} placeholder="合同/收款单号" onChange={setRefNo} />
          </Field>
        </>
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
              ['internal', '内部'],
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
