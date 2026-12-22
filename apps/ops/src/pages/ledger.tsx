import { Download, RefreshCw, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { download, useGet } from '../api'
import { iso, money, stamp } from '../format'
import type { CompanyPurpose, LedgerKind, VendorLedgerEntry, VendorLedgerResponse } from '../types'
import { Badge, DateRange, Empty, Loading, Page, Pager, Pick, Search, Stat, toast, useSubmit } from '../ui'
import {
  COMPANY_PURPOSE_LABELS,
  DEFAULT_PAGE_SIZE,
  LEDGER_KIND_LABELS,
  vendorLedgerExportPath,
  vendorLedgerPath,
} from '../vendorApi'

function formatLedgerDelta(entry: VendorLedgerEntry): string {
  const parts: string[] = []
  if (entry.delta_seats) parts.push(`席位 ${entry.delta_seats > 0 ? '+' : ''}${entry.delta_seats}`)
  if (entry.old_expires || entry.new_expires) parts.push(`${entry.old_expires ?? '—'} → ${entry.new_expires ?? '—'}`)
  return parts.length ? parts.join('；') : '—'
}

/** 企业详情和跨企业台账共用 */
export function LedgerTable({
  rows,
}: {
  rows: (VendorLedgerEntry & { company?: number; company_name?: string })[]
}) {
  const showCompany = rows.some((r) => r.company_name !== undefined)
  return (
    <div className="v-table-wrap">
      <table>
        <thead>
          <tr>
            <th>时间</th>
            {showCompany && <th>企业</th>}
            <th>类型</th>
            <th>席位 / 到期日变更</th>
            <th className="r">登记金额</th>
            <th>参考单号</th>
            <th>备注</th>
            <th>操作人</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((entry) => (
            <tr key={entry.id}>
              <td className="soft" style={{ whiteSpace: 'nowrap' }}>{stamp(entry.at)}</td>
              {showCompany && (
                <td>
                  <b>{entry.company_name}</b>
                  <span className="v-sub">编号 {entry.company}</span>
                </td>
              )}
              <td>
                <Badge>{LEDGER_KIND_LABELS[entry.kind as LedgerKind] ?? entry.kind}</Badge>
              </td>
              <td className="soft">{formatLedgerDelta(entry)}</td>
              <td className="r">{entry.amount === null ? '—' : money(entry.amount)}</td>
              <td className="soft">{entry.ref_no || '—'}</td>
              <td className="v-long">{entry.note || '—'}</td>
              <td className="soft">{entry.actor_name || '系统'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const monthStart = () => iso(new Date()).slice(0, 8) + '01'

export function LedgerPage() {
  // 筛选条件只留在内存里，不写进浏览器网址
  const [q, setQ] = useState('')
  const [kind, setKind] = useState<LedgerKind | ''>('')
  const [purpose, setPurpose] = useState<CompanyPurpose | ''>('customer')
  const [since, setSince] = useState(monthStart)
  const [until, setUntil] = useState('')
  const [paid, setPaid] = useState(false)
  const [page, setPage] = useState(1)

  const filter = { q, kind, purpose, since, until, paid }
  const data = useGet<VendorLedgerResponse>(vendorLedgerPath({ ...filter, page, size: DEFAULT_PAGE_SIZE }), undefined, { keep: false }) // 换了条件不留旧合计，免得对错数
  const d = data.data
  const [save, saving] = useSubmit(async () => {
    await download(vendorLedgerExportPath(filter))
    toast('已导出')
  })

  return (
    <Page
      title="变更台账"
      sub={<Badge>金额为人工登记</Badge>}
      actions={
        <>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setQ('')
              setKind('')
              setPurpose('')
              setSince('')
              setUntil('')
              setPaid(false)
              setPage(1)
            }}
          >
            <RotateCcw size={15} />
            <span>清空筛选</span>
          </button>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
          </button>
          <button type="button" className="btn main" onClick={() => save()} disabled={saving || !d?.count}>
            <Download size={15} />
            <span>{saving ? '导出中…' : '导出 Excel'}</span>
          </button>
        </>
      }
    >
      <div className="card">
        <div className="v-toolbar">
          <Search
            value={q}
            placeholder="搜企业名、编号、参考单号、备注"
            onChange={(next) => {
              setQ(next)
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
          <Pick
            aria-label="变更类型"
            value={kind}
            empty="全部类型"
            options={Object.entries(LEDGER_KIND_LABELS)}
            onChange={(v) => {
              setKind(v as LedgerKind | '')
              setPage(1)
            }}
          />
          <Pick
            aria-label="企业用途"
            value={purpose}
            empty="全部用途"
            options={Object.entries(COMPANY_PURPOSE_LABELS)}
            onChange={(v) => {
              setPurpose(v as CompanyPurpose | '')
              setPage(1)
            }}
          />
          <button
            type="button"
            className={`chip ${paid ? 'on' : ''}`}
            aria-pressed={paid}
            onClick={() => {
              setPaid(!paid)
              setPage(1)
            }}
          >
            只看有金额
          </button>
        </div>

        {data.error ? (
          <Empty text={data.error.message}>
            <button type="button" className="btn" onClick={() => data.refetch()}>
              重试
            </button>
          </Empty>
        ) : !d ? (
          <Loading />
        ) : !d.rows.length ? (
          <Empty text="没有符合条件的台账记录" />
        ) : (
          <>
            <div className="v-kpi-grid" style={{ marginBottom: 12 }}>
              <Stat
                label="登记金额合计（元）"
                value={money(d.summary.amount)}
                sub={`${d.summary.paid_count} 笔有金额，不代表已经到账`}
              />
              {d.summary.kinds
                .filter((k) => k.paid_count > 0)
                .map((k) => (
                  <Stat
                    key={k.kind}
                    label={LEDGER_KIND_LABELS[k.kind] ?? k.kind}
                    value={money(k.amount)}
                    sub={`${k.paid_count} 笔`}
                  />
                ))}
            </div>
            <LedgerTable rows={d.rows} />
            <Pager page={d.page} size={d.size} count={d.count} onPage={setPage} />
          </>
        )}
      </div>
    </Page>
  )
}
