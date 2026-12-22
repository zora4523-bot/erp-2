import { KeyRound, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { refresh, useGet } from '../../api'
import { time } from '../../format'
import { ask, Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Search, Sheet, Text, toast, useSubmit } from '../../ui'
import {
  DEFAULT_PAGE_SIZE,
  maskPhone,
  resetAccountPassword,
  revokeAccountSessions,
  setAccountDisabled,
  unlockAccount,
  updateAccountName,
  vendorAccountPath,
  vendorAccountsPath,
} from '../api'
import type { VendorAccount, VendorAccountDetail, VendorPaged } from '../types'

export function AccountsPage() {
  // 手机号/姓名搜索词仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [disabled, setDisabled] = useState<'' | '0' | '1'>('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<VendorAccount | null>(null)
  const [resetOpen, setResetOpen] = useState(false)

  const path = vendorAccountsPath({ q, disabled, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorAccount>>(path)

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
          <button type="button" className="btn main" onClick={() => setResetOpen(true)}>
            <KeyRound size={15} />
            <span>重设密码</span>
          </button>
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
        ) : !data.data ? (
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
                  {data.data.rows.map((r) => (
                    <tr key={r.id} className="tap" onClick={() => setSelected(r)}>
                      <td>
                        <b>{r.name}</b>
                        <span className="v-sub">ID {r.id}</span>
                      </td>
                      <td className="v-mono">{maskPhone(r.phone)}</td>
                      <td>{r.vendor ? <Badge tone="warn">运营管理员</Badge> : <Badge>业务账号</Badge>}</td>
                      <td>
                        <div className="row" style={{ gap: 4 }}>
                          {r.disabled ? <Badge tone="bad">已封禁</Badge> : <Badge tone="ok">正常</Badge>}
                          {r.locked && <Badge tone="warn">已锁定</Badge>}
                        </div>
                      </td>
                      <td className="r">{r.companies_count ?? '—'}</td>
                      <td className="r">{r.sessions_count ?? '—'}</td>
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

      {resetOpen && <ResetPasswordSheet onClose={() => setResetOpen(false)} />}
      {selected && <AccountDetailSheet account={selected} onClose={() => setSelected(null)} />}
    </Page>
  )
}

function AccountDetailSheet({ account, onClose }: { account: VendorAccount; onClose: () => void }) {
  const detail = useGet<VendorAccountDetail>(vendorAccountPath(account.id), undefined, { keep: false })
  const d = detail.data ?? account
  const [nameDraft, setNameDraft] = useState(account.name)
  const [reason, setReason] = useState('')

  const [saveName, savingName] = useSubmit(async () => {
    const next = nameDraft.trim()
    if (!next) throw new Error('请输入姓名')
    await updateAccountName(d.id, next, reason.trim() || '运营后台修改姓名')
    toast('姓名已更新')
    await refresh()
    await detail.refetch()
  })

  const [toggleDisable, togglingDisable] = useSubmit(async () => {
    const toDisabled = !d.disabled
    if (
      toDisabled &&
      !(await ask({
        title: `封禁账号「${d.name}」？`,
        body: '封禁后该账号无法登录所有关联企业。',
        ok: '确认封禁',
        danger: true,
      }))
    ) {
      return
    }
    await setAccountDisabled(
      d.id,
      toDisabled,
      reason.trim() || (toDisabled ? '运营后台封禁账号' : '运营后台解封账号'),
    )
    toast(toDisabled ? '账号已封禁' : '账号已解封')
    await refresh()
    await detail.refetch()
  })

  const [revokeAll, revoking] = useSubmit(async () => {
    if (
      !(await ask({
        title: `撤销「${d.name}」的所有会话与设备？`,
        body: '所有已登录网页与 App 将被强制退出，需要重新登录。',
        ok: '确认撤销',
        danger: true,
      }))
    ) {
      return
    }
    await revokeAccountSessions(d.id, reason.trim() || '运营后台撤销会话与设备')
    toast('会话与设备已撤销')
    await refresh()
    await detail.refetch()
  })

  const [unlock, unlocking] = useSubmit(async () => {
    await unlockAccount(d.id, reason.trim() || '运营后台解锁登录锁定')
    toast('已解除登录锁定')
    await refresh()
    await detail.refetch()
  })

  const busy = savingName || togglingDisable || revoking || unlocking

  return (
    <Sheet
      title={`账号详情 — ${d.name}`}
      wide
      onClose={onClose}
      foot={
        <>
          <span className="soft" style={{ fontSize: 12 }}>
            ID {d.id} · {maskPhone(d.phone)}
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
          <dd className="v-mono">{maskPhone(d.phone)}</dd>
        </div>
        <div>
          <dt>状态</dt>
          <dd>
            {d.disabled ? <Badge tone="bad">已封禁</Badge> : <Badge tone="ok">正常</Badge>}
            {d.locked && <Badge tone="warn"> 已锁定</Badge>}
          </dd>
        </div>
        <div>
          <dt>身份</dt>
          <dd>{d.vendor ? '运营管理员' : '业务账号'}</dd>
        </div>
        <div>
          <dt>创建时间</dt>
          <dd>{time(d.created_at)}</dd>
        </div>
        {detail.data && (
          <>
            <div>
              <dt>活跃会话</dt>
              <dd>{detail.data.active_sessions ?? d.sessions_count ?? '—'}</dd>
            </div>
            <div>
              <dt>绑定设备</dt>
              <dd>{detail.data.active_devices ?? '—'}</dd>
            </div>
          </>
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
                    <td>{c.role_name ?? c.role ?? '—'}</td>
                    <td>{c.frozen ? <Badge tone="bad">已暂停</Badge> : <Badge tone="ok">正常</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <div className="v-section-title">账号治理操作</div>
      <div className="grid">
        <Field label="修改姓名">
          <div className="row" style={{ flexWrap: 'nowrap' }}>
            <Text value={nameDraft} maxLength={40} onChange={setNameDraft} />
            <button type="button" className="btn" disabled={busy} onClick={() => saveName()}>
              保存
            </button>
          </div>
        </Field>
        <Field label="操作原因（选填，将写入审计）">
          <Text value={reason} maxLength={200} placeholder="例如 客户来电核实" onChange={setReason} />
        </Field>
      </div>

      <div className="v-action-grid">
        <button
          type="button"
          className={`btn ${d.disabled ? 'main' : 'warn-line'}`}
          disabled={busy}
          onClick={() => toggleDisable()}
        >
          {d.disabled ? '解封账号' : '封禁账号'}
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => revokeAll()}>
          撤销会话与设备
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => unlock()}>
          解锁登录锁定
        </button>
      </div>
    </Sheet>
  )
}

function ResetPasswordSheet({ onClose }: { onClose: () => void }) {
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')

  return (
    <FormSheet
      title="重设登录密码"
      save="重设"
      onClose={onClose}
      onSave={async () => {
        if (!/^\d{11}$/.test(phone)) throw new Error('请输入 11 位手机号')
        if (password.length < 8) throw new Error('新密码至少 8 位')
        const res = await resetAccountPassword({ phone, password })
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
    </FormSheet>
  )
}
