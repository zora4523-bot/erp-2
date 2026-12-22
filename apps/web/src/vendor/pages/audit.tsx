import { RefreshCw, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { useGet } from '../../api'
import { time } from '../../format'
import { Badge, Empty, Loading, Page, Pager, Search, Text } from '../../ui'
import { DEFAULT_PAGE_SIZE, vendorAuditPath } from '../api'
import type { VendorAuditRow, VendorPaged } from '../types'

export function AuditPage() {
  // 审计筛选条件仅保留在组件内存中，禁止写入浏览器 URL。
  const [q, setQ] = useState('')
  const [action, setAction] = useState('')
  const [company, setCompany] = useState('')
  const [account, setAccount] = useState('')
  const [page, setPage] = useState(1)

  const path = vendorAuditPath({ q, action, company, account, page, size: DEFAULT_PAGE_SIZE })
  const data = useGet<VendorPaged<VendorAuditRow>>(path)

  const clearFilters = () => {
    setQ('')
    setAction('')
    setCompany('')
    setAccount('')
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
            placeholder="搜关键词、原因或目标"
          />
          <div style={{ width: 150 }}>
            <Text
              value={action}
              placeholder="动作标识 (action)"
              onChange={(next) => {
                setAction(next)
                setPage(1)
              }}
            />
          </div>
          <div style={{ width: 140 }}>
            <Text
              value={company}
              placeholder="企业编号/名称"
              onChange={(next) => {
                setCompany(next)
                setPage(1)
              }}
            />
          </div>
          <div style={{ width: 140 }}>
            <Text
              value={account}
              placeholder="账号编号/姓名"
              onChange={(next) => {
                setAccount(next)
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
                    <th>原因 / 详情</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.rows.map((r) => (
                    <tr key={r.id}>
                      <td className="soft" style={{ whiteSpace: 'nowrap' }}>
                        {time(r.created_at)}
                      </td>
                      <td>
                        {r.actor_name || '系统'}
                        {r.actor_id != null && <span className="v-sub">ID {r.actor_id}</span>}
                      </td>
                      <td>
                        <Badge>{r.action}</Badge>
                      </td>
                      <td>
                        {r.company_name ?? (r.company_id != null ? `企业 #${r.company_id}` : '—')}
                      </td>
                      <td>
                        {r.account_name ?? (r.account_id != null ? `账号 #${r.account_id}` : '—')}
                      </td>
                      <td className="soft">
                        {r.reason || r.detail || r.target || '—'}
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
