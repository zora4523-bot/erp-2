import { RefreshCw, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { useGet } from '../api'
import { stamp } from '../format'
import type { VendorAuditRow, VendorPaged } from '../types'
import { Badge, DateRange, Empty, Loading, Page, Pager, Pick, Search, Text } from '../ui'
import { AUDIT_ACTION_LABELS, DEFAULT_PAGE_SIZE, describeAuditChange, vendorAuditPath } from '../vendorApi'

function formatAuditDetail(row: VendorAuditRow): string {
  const parts: string[] = []
  if (row.reason) parts.push(row.reason)
  if (row.ref_no) parts.push(`单号 ${row.ref_no}`)
  parts.push(...describeAuditChange(row.before_data, row.after_data))
  return parts.length ? parts.join(' · ') : '—'
}

export function AuditPage() {
  // 审计筛选条件仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [action, setAction] = useState('')
  const [company, setCompany] = useState('')
  const [account, setAccount] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [page, setPage] = useState(1)

  const path = vendorAuditPath({ q, action, company, account, since, until, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorAuditRow>>(path)

  const clearFilters = () => {
    setQ('')
    setAction('')
    setCompany('')
    setAccount('')
    setSince('')
    setUntil('')
    setPage(1)
  }

  return (
    <Page
      title="操作审计"
      sub={<Badge>只读日志</Badge>}
      actions={
        <>
          <button type="button" className="btn" onClick={clearFilters}>
            <RotateCcw size={15} />
            <span>清空筛选</span>
          </button>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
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
            placeholder="搜原因、单号、操作人、企业、账号姓名"
          />
          <Pick
            aria-label="动作"
            value={action}
            empty="全部动作"
            options={Object.entries(AUDIT_ACTION_LABELS)}
            onChange={(next) => {
              setAction(next)
              setPage(1)
            }}
          />
          <DateRange
            since={since}
            until={until}
            onChange={(from, to) => {
              setSince(from)
              setUntil(to)
              setPage(1)
            }}
          />
          <div style={{ width: 130 }}>
            <Text
              value={company}
              inputMode="numeric"
              placeholder="企业编号"
              onChange={(next) => {
                setCompany(next.replace(/\D/g, ''))
                setPage(1)
              }}
            />
          </div>
          <div style={{ width: 130 }}>
            <Text
              value={account}
              inputMode="numeric"
              placeholder="账号编号"
              onChange={(next) => {
                setAccount(next.replace(/\D/g, ''))
                setPage(1)
              }}
            />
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
        ) : !data.data.rows.length ? (
          <Empty text="暂无符合条件的操作审计记录" />
        ) : (
          <>
            <div className="v-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>操作人</th>
                    <th>动作</th>
                    <th>企业</th>
                    <th>账号</th>
                    <th>原因 / 变更详情</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.rows.map((r) => (
                    <tr key={r.id}>
                      <td className="soft" style={{ whiteSpace: 'nowrap' }}>
                        {stamp(r.at)}
                      </td>
                      <td>
                        {r.actor_name || (r.action === 'staff.login_failed' ? '未登录' : '系统')}
                        {r.actor != null && <span className="v-sub">ID {r.actor}</span>}
                      </td>
                      <td>
                        <Badge>{AUDIT_ACTION_LABELS[r.action] ?? r.action}</Badge>
                      </td>
                      <td>
                        {r.target_company != null ? r.company_name || '—' : '—'}
                        {r.target_company != null && <span className="v-sub">编号 {r.target_company}</span>}
                      </td>
                      <td>
                        {r.target_account != null ? r.account_name || '—' : '—'}
                        {r.target_account != null && <span className="v-sub">ID {r.target_account}</span>}
                      </td>
                      <td className="soft v-long">
                        {formatAuditDetail(r)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={data.data.page} size={data.data.size} count={data.data.count} onPage={setPage} />
          </>
        )}
      </div>
    </Page>
  )
}
