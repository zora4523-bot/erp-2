import { ChevronDown, Download } from 'lucide-react'
import { useState } from 'react'
import { download, useGet, type Params } from '../../api'
import { big, money, qty } from '../../format'
import { useMe } from '../../session'
import { Badge, List, useNarrow, useSubmit, type Column } from '../../ui'
import { normalizeFilters, type ActivityResponse } from './model'
import './sales-activity.css'

export default function SalesActivity({ params }: { params: Params }) {
  const { today, cost, own, can, company } = useMe()
  const small = useNarrow()
  const { filters, unfiltered, key } = normalizeFilters(params, today)
  const [open, setOpen] = useState(true)
  const [pager, setPager] = useState({ key, page: 1 })
  const page = pager.key === key ? pager.page : 1
  const setPage = (next: number) => setPager({ key, page: next })

  const data = useGet<ActivityResponse>('/reports/sales-activity', { ...filters, page, size: 50 }, { keep: false })
  const d = data.data
  const [save, busy] = useSubmit(() => download('/export/sales-activity', filters))
  const noExport = busy || data.isPending || data.isFetching || !d || !!data.error

  const hasCost = cost && d?.cost != null && d?.profit != null
  const fullOverview = !own && company.warehouses === null && cost && can('report.view') && can('cash.view')
  const ov = fullOverview && unfiltered ? (d?.overview ?? null) : null

  const columns: Column[] = [
    { title: '日期', show: (r) => <span className="row" style={{ gap: 6 }}>{r.date}{r.sale_docs === 0 && r.return_docs > 0 && <Badge tone="bad">仅退货</Badge>}</span> },
    { title: '销售笔数', num: true, show: (r) => r.sale_docs },
    { title: '退货笔数', num: true, show: (r) => r.return_docs },
    { title: '数量', num: true, show: (r) => qty(r.qty) },
    { title: '销售开单金额', num: true, show: (r) => <span className="strong">{money(r.sale_amount)}</span> },
    { title: '退货金额', num: true, show: (r) => (big(r.return_amount).gt(0) ? <span className="bad-text">{money(r.return_amount)}</span> : <span className="mute">0.00</span>) },
    { title: '净销售额', num: true, show: (r) => <span className={big(r.net_amount).lt(0) ? 'bad-text strong' : 'strong'}>{money(r.net_amount)}</span> },
    { title: '实际优惠', num: true, show: (r) => <span className={big(r.discount).lt(0) ? 'bad-text' : ''}>{money(r.discount)}</span> },
    { title: '净其他费用', num: true, show: (r) => money(r.fee) },
    { title: '成本', num: true, hide: !hasCost, show: (r) => money(r.cost) },
    { title: '毛利', num: true, hide: !hasCost, show: (r) => <span className={big(r.profit).lt(0) ? 'bad-text' : ''}>{money(r.profit)}</span> },
  ]
  const foot = d && d.count > 0
    ? [`合计（${d.count} 天）`, d.sale_docs, d.return_docs, qty(d.qty), money(d.sale_amount), money(d.return_amount), money(d.net_amount), money(d.discount), money(d.fee), hasCost ? money(d.cost) : '', hasCost ? money(d.profit) : '']
    : undefined

  return (
    <section className="sact-wrap" aria-label="销售经营按天明细">
      <div className="card sact-card">
        <div className={`sact-head ${open ? '' : 'closed'}`}>
          <div className="sact-title">
            <h2>销售经营按天明细</h2>
            <small>{d ? `开单 ${d.sale_docs} 笔 · 退货 ${d.return_docs} 笔 · 实际优惠 ${money(d.discount)}` : `${filters.since} 至 ${filters.until}`}</small>
          </div>
          <div className="sact-actions">
            <button type="button" className="btn" aria-label="导出销售经营按天明细" disabled={noExport} onClick={() => save()}>
              <Download size={16} />{busy ? '导出中…' : small ? '导出' : '导出 Excel'}
            </button>
            <button type="button" className={`btn sact-toggle ${open ? 'open' : ''}`} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
              <ChevronDown size={16} />{open ? '收起' : '展开'}
            </button>
          </div>
        </div>
        {open && (
          <div className="sact-body">
            {d && (
              <div className="stats">
                <div className="stat"><span>销售开单金额</span><b>{money(d.sale_amount)}</b><small>开单 {d.sale_docs} 笔</small></div>
                <div className="stat"><span>退货金额</span><b className={big(d.return_amount).gt(0) ? 'bad-text' : ''}>{money(d.return_amount)}</b><small>退货 {d.return_docs} 笔</small></div>
                <div className="stat"><span>实际优惠</span><b className={big(d.discount).lt(0) ? 'bad-text' : ''}>{money(d.discount)}</b>
                  <small>{big(d.return_discount).gt(0) ? `销售 ${money(d.sale_discount)}，退货冲回 ${money(d.return_discount)}` : '含行折扣与整单优惠'}</small></div>
                <div className="stat"><span>其他费用（净额）</span><b>{money(d.fee)}</b>
                  <small>销售 {money(d.sale_fee)}，退货冲回 {money(d.return_fee)}，已计入净销售额</small></div>
                <div className="stat"><span>净销售额</span><b className={big(d.net_amount).lt(0) ? 'bad-text' : ''}>{money(d.net_amount)}</b><small>数量 {qty(d.qty)} · {d.count} 个交易日</small></div>
                {hasCost && <div className="stat"><span>销售毛利</span><b className={big(d.profit).lt(0) ? 'bad-text' : ''}>{money(d.profit)}</b><small>成本 {money(d.cost)}</small></div>}
              </div>
            )}
            {ov && (
              <div className="sact-overview">
                <div className="sact-overview-head">
                  <span className="sact-overview-title">期间经营概览<Badge tone="main">全公司</Badge></span>
                  <small className="mute">{filters.since} 至 {filters.until}</small>
                </div>
                <div className="sact-overview-grid">
                  <div className="sact-ov-item"><span>其他收入</span><b>{money(ov.income)}</b></div>
                  <div className="sact-ov-item"><span>费用支出</span><b className={big(ov.expense).gt(0) ? 'bad-text' : ''}>{money(ov.expense)}</b></div>
                  <div className="sact-ov-item"><span>利润</span><b className={big(ov.net).lt(0) ? 'bad-text' : big(ov.net).gt(0) ? 'ok-text' : ''}>{money(ov.net)}</b></div>
                </div>
                <p className="sact-note">同期间全公司经营利润口径（按单据日期，含收支与其他损益项）。</p>
              </div>
            )}
            {fullOverview && !unfiltered && d && (
              <p className="sact-note" style={{ marginTop: 0, marginBottom: 12 }}>已按条件筛选，期间经营概览仅在查看全公司未筛选数据时展示。</p>
            )}
            <div className="sact-list">
              <List
                data={data}
                columns={columns}
                foot={foot}
                dense
                onPage={setPage}
                empty="这段时间没有销售或退货单"
                card={(r) => (
                  <>
                    <div className="line">
                      <span className="row" style={{ gap: 6 }}><b>{r.date}</b>{r.sale_docs === 0 && r.return_docs > 0 && <Badge tone="bad">仅退货</Badge>}</span>
                      <span className={`amount ${big(r.net_amount).lt(0) ? 'bad-text' : ''}`}>{money(r.net_amount)}</span>
                    </div>
                    <div className="line soft"><small>开单 {r.sale_docs} 笔 {money(r.sale_amount)}</small><small>退货 {r.return_docs} 笔 {money(r.return_amount)}</small></div>
                    <div className="line soft"><small>数量 {qty(r.qty)} · 优惠 {money(r.discount)} · 费用 {money(r.fee)}</small>{hasCost && <small>成本 {money(r.cost)} · 毛利 {money(r.profit)}</small>}</div>
                  </>
                )}
              />
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
