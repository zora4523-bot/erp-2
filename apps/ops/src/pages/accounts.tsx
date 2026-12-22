import { KeyRound, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { refresh, useGet } from '../api'
import { useOpsAuth } from '../auth'
import { time } from '../format'
import type { VendorAccount, VendorAccountDetail, VendorPaged } from '../types'
import { ask, Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Search, Sheet, Text, toast, useLastPage, useSubmit } from '../ui'
import {
  accountCompanyRole,
  activeDeviceCount,
  DEFAULT_PAGE_SIZE,
  isAccountLocked,
  maskPhone,
  resetAccountPassword,
  revokeAccountSessions,
  setAccountDisabled,
  unlockAccount,
  updateAccountName,
  updateAccountPhone,
  vendorAccountPath,
  vendorAccountsPath,
} from '../vendorApi'
import { stateBadge } from './companies'

export function AccountsPage() {
  const { can } = useOpsAuth()
  const canManage = can('account.manage')
  // 手机号/姓名搜索词仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [disabled, setDisabled] = useState<'' | '0' | '1'>('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<VendorAccount | null>(null)
  const [resetOpen, setResetOpen] = useState(false)

  const path = vendorAccountsPath({ q, disabled, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorAccount>>(path)
  const goingBack = useLastPage(data.data, setPage)

  return (
    <Page
      title="用户管理"
      sub={<Badge>脱敏展示</Badge>}
      actions={
        <>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
          </button>
          {canManage && (
            <button type="button" className="btn main" onClick={() => setResetOpen(true)}>
              <KeyRound size={15} />
              <span>重设密码</span>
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
            placeholder="搜姓名或手机号"
          />
          <Pick
            aria-label="账号状态"
            value={disabled}
            options={[
              ['', '全部状态'],
              ['0', '仅正常账号'],
              ['1', '仅已封禁账号'],
            ]}
            onChange={(v) => {
              setDisabled(v as '' | '0' | '1')
              setPage(1)
            }}
          />
        </div>

        {data.error ? (
          <Empty text={data.error.message}>
            <button type="button" className="btn" onClick={() => data.refetch()}>
              重试
            </button>
          </Empty>
        ) : !data.data || goingBack ? (
          <Loading />
        ) : !data.data.rows.length ? (
          <Empty text="没有找到符合条件的账号" />
        ) : (
          <>
            <div className="v-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>账号</th>
                    <th>手机号（脱敏）</th>
                    <th>身份</th>
                    <th>状态</th>
                    <th className="r">关联企业</th>
                    <th className="r">会话</th>
                    <th>创建时间</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.rows.map((r) => {
                    const locked = isAccountLocked(r.locked_until)
                    return (
                      <tr key={r.id} className="tap" onClick={() => setSelected(r)}>
                        <td>
                          <b>{r.name}</b>
                          <span className="v-sub">ID {r.id}{r.temp ? ' · 临时密码' : ''}</span>
                        </td>
                        <td className="v-mono">{maskPhone(r.phone)}</td>
                        <td>{r.vendor ? <Badge tone="warn">运营管理员</Badge> : <Badge>业务账号</Badge>}</td>
                        <td>
                          <div className="row" style={{ gap: 4 }}>
                            {r.disabled ? <Badge tone="bad">已封禁</Badge> : <Badge tone="ok">正常</Badge>}
                            {locked && <Badge tone="warn">已锁定</Badge>}
                          </div>
                        </td>
                        <td className="r">{r.company_count}</td>
                        <td className="r">{r.session_count}</td>
                        <td className="soft">{r.created_at.slice(0, 10)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <Pager page={data.data.page} size={data.data.size} count={data.data.count} onPage={setPage} />
          </>
        )}
      </div>

      {resetOpen && canManage && <ResetPasswordSheet onClose={() => setResetOpen(false)} />}
      {selected && <AccountDetailSheet account={selected} onClose={() => setSelected(null)} />}
    </Page>
  )
}

function AccountDetailSheet({ account, onClose }: { account: VendorAccount; onClose: () => void }) {
  const { can, me } = useOpsAuth()
  const isSelf = me?.account.id === account.id
  // 员工账号在这里只能停用；改名、撤销会话、解锁和解封服务端一律拒绝，不显示按钮
  const canManage = can('account.manage') && !account.vendor
  const detail = useGet<VendorAccountDetail>(vendorAccountPath(account.id), undefined, { keep: false })
  const acc = detail.data?.account ?? account
  const canDisable = can('account.disable') && !isSelf && !(account.vendor && acc.disabled)
  const lockedUntil = detail.data ? detail.data.locked_until : account.locked_until
  const locked = isAccountLocked(lockedUntil)
  const sessionCount = detail.data ? detail.data.session_count : account.session_count
  const [nameDraft, setNameDraft] = useState(account.name)
  const [reason, setReason] = useState('')
  const [phoneOpen, setPhoneOpen] = useState(false)

  const [saveName, savingName] = useSubmit(async () => {
    const next = nameDraft.trim()
    if (!next) throw new Error('请输入姓名')
    await updateAccountName(acc.id, next, reason.trim() || '运营后台修改姓名')
    toast('姓名已更新')
    await refresh()
    await detail.refetch()
  })

  const [toggleDisable, togglingDisable] = useSubmit(async () => {
    const trimmedReason = reason.trim()
    if (!trimmedReason) throw new Error('请填写操作原因')
    const toDisabled = !acc.disabled
    if (
      toDisabled &&
      !(await ask({
        title: acc.vendor ? `停用员工账号「${acc.name}」？` : `封禁账号「${acc.name}」？`,
        body: acc.vendor
          ? '运营后台和客户主站都会立刻退出，之后不能再登录。后台不能解封员工账号，要恢复需由运维用命令重新开通。'
          : '封禁后该账号无法登录所有关联企业。',
        ok: acc.vendor ? '确认停用' : '确认封禁',
        danger: true,
      }))
    ) {
      return
    }
    await setAccountDisabled(acc.id, toDisabled, trimmedReason)
    toast(!toDisabled ? '账号已解封' : acc.vendor ? '员工账号已停用' : '账号已封禁')
    setReason('')
    await refresh()
    await detail.refetch()
  })

  const [revokeAll, revoking] = useSubmit(async () => {
    const trimmedReason = reason.trim()
    if (!trimmedReason) throw new Error('请填写操作原因')
    if (
      !(await ask({
        title: `撤销「${acc.name}」的所有会话与设备？`,
        body: '所有已登录网页与 App 将被强制退出，需要重新登录。',
        ok: '确认撤销',
        danger: true,
      }))
    ) {
      return
    }
    await revokeAccountSessions(acc.id, trimmedReason)
    toast('会话与设备已撤销')
    setReason('')
    await refresh()
    await detail.refetch()
  })

  const [unlock, unlocking] = useSubmit(async () => {
    await unlockAccount(acc.id, reason.trim() || '运营后台解锁登录锁定')
    toast('已解除登录锁定')
    await refresh()
    await detail.refetch()
  })

  const busy = savingName || togglingDisable || revoking || unlocking

  return (
    <Sheet
      title={`账号详情 — ${acc.name}`}
      wide
      onClose={onClose}
      foot={
        <>
          <span className="soft" style={{ fontSize: 12 }}>
            ID {acc.id} · {maskPhone(acc.phone)}
          </span>
          <span className="push" />
          <button type="button" className="btn" onClick={onClose}>
            关闭
          </button>
        </>
      }
    >
      {detail.error && (
        <div className="v-banner-warn">详情加载失败：{detail.error.message}</div>
      )}

      <dl className="facts" style={{ padding: 0 }}>
        <div>
          <dt>手机号</dt>
          <dd className="v-mono">{maskPhone(acc.phone)}</dd>
        </div>
        <div>
          <dt>状态</dt>
          <dd>
            {acc.disabled ? <Badge tone="bad">已封禁</Badge> : <Badge tone="ok">正常</Badge>}
            {locked && <Badge tone="warn"> 已锁定</Badge>}
            {acc.temp && <Badge tone="warn"> 临时密码</Badge>}
          </dd>
        </div>
        <div>
          <dt>身份</dt>
          <dd>{acc.vendor ? '运营管理员' : '业务账号'}</dd>
        </div>
        <div>
          <dt>创建时间</dt>
          <dd>{time(acc.created_at)}</dd>
        </div>
        <div>
          <dt>活跃会话</dt>
          <dd>{sessionCount}</dd>
        </div>
        {detail.data && (
          <div>
            <dt>绑定设备</dt>
            <dd>{activeDeviceCount(detail.data.devices)}</dd>
          </div>
        )}
        {lockedUntil && (
          <div>
            <dt>锁定至</dt>
            <dd>{time(lockedUntil)}</dd>
          </div>
        )}
        {acc.disabled && (acc.disabled_reason || acc.disabled_at) && (
          <div>
            <dt>封禁记录</dt>
            <dd>
              {acc.disabled_reason || '—'}
              {acc.disabled_at ? `（${time(acc.disabled_at)}）` : ''}
            </dd>
          </div>
        )}
      </dl>

      {detail.data?.companies && detail.data.companies.length > 0 && (
        <>
          <div className="v-section-title">关联企业（{detail.data.companies.length}）</div>
          <div className="v-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>企业</th>
                  <th>角色</th>
                  <th>到期日</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {detail.data.companies.map((c) => (
                  <tr key={c.id}>
                    <td>
                      {c.name}
                      <span className="v-sub">编号 {c.id}</span>
                    </td>
                    <td>{accountCompanyRole(c)}</td>
                    <td>{c.expires}</td>
                    <td>{stateBadge({ ...c, opening_stuck: c.state === 'opening' }, detail.data!.today)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {(canManage || canDisable) && (
        <>
          <div className="v-section-title">账号治理操作</div>
          <div className="grid">
            {canManage && (
              <Field label="修改姓名">
                <div className="row" style={{ flexWrap: 'nowrap' }}>
                  <Text value={nameDraft} maxLength={40} onChange={setNameDraft} />
                  <button type="button" className="btn" disabled={busy} onClick={() => saveName()}>
                    保存
                  </button>
                </div>
              </Field>
            )}
            <Field
              label={
                acc.vendor
                  ? '操作原因（停用必填）'
                  : canDisable
                    ? '操作原因（封禁/解封/撤销会话必填）'
                    : '操作原因（撤销会话必填）'
              }
              must
            >
              <Text value={reason} maxLength={200} placeholder={acc.vendor ? '例如 已离职' : '例如 客户来电核实'} onChange={setReason} />
            </Field>
          </div>

          <div className="v-action-grid">
            {canDisable && (
              <button
                type="button"
                className={`btn ${acc.disabled ? 'main' : 'warn-line'}`}
                disabled={busy}
                onClick={() => toggleDisable()}
              >
                {acc.disabled ? '解封账号' : acc.vendor ? '停用员工账号' : '封禁账号'}
              </button>
            )}
            {canManage && (
              <>
                <button type="button" className="btn" disabled={busy} onClick={() => revokeAll()}>
                  撤销会话与设备
                </button>
                <button type="button" className="btn" disabled={busy} onClick={() => unlock()}>
                  解锁登录锁定
                </button>
                {can('account.disable') && (
                  <button type="button" className="btn" disabled={busy} onClick={() => setPhoneOpen(true)}>
                    更换手机号
                  </button>
                )}
              </>
            )}
          </div>
        </>
      )}
      {phoneOpen && <ChangePhoneSheet account={acc} onClose={() => setPhoneOpen(false)} />}
    </Sheet>
  )
}

function ChangePhoneSheet({
  account,
  onClose,
}: {
  account: Pick<VendorAccount, 'id' | 'name' | 'phone'>
  onClose: () => void
}) {
  const [phone, setPhone] = useState('')
  const [reason, setReason] = useState('')
  return (
    <FormSheet
      title={`更换手机号 — ${account.name}`}
      save="更换"
      onClose={onClose}
      onSave={async () => {
        if (!/^1\d{10}$/.test(phone)) throw new Error('请输入 11 位手机号')
        if (!reason.trim()) throw new Error('请填写更换原因')
        if (
          !(await ask({
            title: `把登录手机号改成 ${phone}？`,
            body: `「${account.name}」原来的手机号（${maskPhone(account.phone)}）不能再登录，已登录的网页、App 和设备全部退出。密码不变，新手机号要用原来的密码登录。`,
            ok: '确认更换',
            danger: true,
          }))
        ) {
          return false
        }
        await updateAccountPhone(account.id, phone, reason.trim())
        toast('手机号已更换，请告诉客户用新手机号和原来的密码登录')
      }}
    >
      <p className="wide soft">开通时填错号码，或客户换了号码时使用。请先核实是本人；新号码不能已经有账号。</p>
      <Field label="新手机号" must>
        <Text value={phone} inputMode="numeric" autoFocus onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))} />
      </Field>
      <Field label="更换原因" must wide hint="将写入操作审计日志">
        <Text value={reason} maxLength={200} placeholder="例如 开通时输错一位，已电话核实" onChange={setReason} />
      </Field>
    </FormSheet>
  )
}

function ResetPasswordSheet({ onClose }: { onClose: () => void }) {
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [reason, setReason] = useState('')

  return (
    <FormSheet
      title="重设登录密码"
      save="重设"
      onClose={onClose}
      onSave={async () => {
        if (!/^\d{11}$/.test(phone)) throw new Error('请输入 11 位手机号')
        if (password.length < 8) throw new Error('新密码至少 8 位')
        if (!reason.trim()) throw new Error('请填写重设原因')
        const res = await resetAccountPassword({ phone, password, reason: reason.trim() })
        toast(`${res.name} 的密码已重设，原登录设备需重新登录`)
      }}
    >
      <p className="wide soft">先通过电话核实为本人，老板和员工账号均支持重设。</p>
      <Field label="手机号" must>
        <Text
          value={phone}
          inputMode="numeric"
          autoFocus
          onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))}
        />
      </Field>
      <Field label="新密码" must hint="至少 8 位">
        <Text type="password" value={password} autoComplete="new-password" onChange={setPassword} />
      </Field>
      <Field label="重设原因" must wide hint="将写入操作审计日志">
        <Text value={reason} maxLength={200} placeholder="例如 客户来电核实本人身份后申请重置" onChange={setReason} />
      </Field>
    </FormSheet>
  )
}
