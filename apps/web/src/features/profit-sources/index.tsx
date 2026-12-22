import { ChevronRight, RotateCcw } from 'lucide-react'
import { useEffect, useRef, useState, type MouseEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { refresh, useGet } from '../../api'
import { big, money, qty } from '../../format'
import { KINDS } from '../../kinds'
import { useMe } from '../../session'
import { Badge, Empty, Loading, Pager, Sheet, useNarrow } from '../../ui'
import './profit-sources.css'

export type ProfitSourcesProps = {
  since: string
  until: string
  part: string
  title: string
  amount: string
  item?: string
  onClose: () => void
}

type SourceItem = {
  id: number
  name: string
  count: number
  amount: string
  impact: string
}

type SourceRow = {
  id: number
  date: string
  source: 'doc' | 'cash' | 'stock_move'
  doc: number | null
  cash: number | null
  move_id: number | null
  no: string
  type: string
  type_name: string
  status: string
  party: number | null
  party_name: string | null
  item_id: number | null
  item_name: string | null
  warehouse: number | null
  warehouse_name: string | null
  product: number | null
  product_name: string | null
  product_code: string | null
  spec: string | null
  unit: string
  brief: string
  funds: string | null
  maker_name: string | null
  note: string
  qty: string | null
  base_amount: string | null
  extra_amount: string | null
  amount: string
  impact: string
  sign: -1 | 0 | 1
  direction: string
}

type SourcesData = {
  part: string
  title: string
  since: string
  until: string
  item: string | null
  item_id: number | null
  item_matched: boolean
  source_kind: 'doc' | 'cash' | 'stock_move'
  sign: -1 | 0 | 1
  direction: string
  note: string
  page: number
  size: number
  count: number
  qty: string | null
  amount: string
  impact: string
  page_qty: string | null
  page_amount: string
  page_impact: string
  items?: SourceItem[]
  rows: SourceRow[]
}

const PAGE_SIZE = 30
const SIGNED_QTY_PARTS = new Set(['revenue', 'cost', 'counted'])

function signedMoney(x: string): string {
  const v = big(x)
  return v.gt(0) ? `+${money(x)}` : money(x)
}

function showQty(x: string, signed: boolean, unit = ''): string {
  const v = big(x)
  const prefix = signed && v.gt(0) ? '+' : ''
  return `${prefix}${qty(x)}${unit}`
}

function impactClass(x: string): string {
  const v = big(x)
  if (v.gt(0)) return 'ok-text'
  if (v.lt(0)) return 'bad-text'
  return 'mute'
}

function dirTone(direction: string, sign: number): string {
  if (direction === '双向') return 'main'
  if (sign > 0 || direction === '加项' || direction === '盘盈' || direction === '冲回' || direction === '调增') return 'ok'
  if (sign < 0 || direction === '减项' || direction === '盘亏' || direction === '调减') return 'bad'
  return ''
}

function docPerm(type: string): string | null {
  if (type === 'exchange') return 'stock.view'
  const k = KINDS[type]
  return k ? `${k.module}.view` : null
}

function targetOf(r: SourceRow, can: (p: string) => boolean, cost: boolean): string | null {
  if (r.doc !== null) {
    const perm = docPerm(r.type)
    return perm && can(perm) ? `/doc/${r.doc}` : null
  }
  if (r.cash !== null) {
    if (!can('cash.view')) return null
    if (r.type === 'pay' && !cost) return null
    return `/cash?open=${r.cash}`
  }
  return null
}

export default function ProfitSources({ since, until, part, title, amount, item, onClose }: ProfitSourcesProps) {
  const { can, cost } = useMe()
  const small = useNarrow()
  const navigate = useNavigate()
  const topRef = useRef<HTMLDivElement>(null)

  const initialItem = item ?? ''
  const [pickedItem, setPickedItem] = useState(initialItem)
  const [page, setPage] = useState(1)

  useEffect(() => {
    setPickedItem(item ?? '')
    setPage(1)
  }, [since, until, part, item])

  useEffect(() => {
    topRef.current?.scrollIntoView({ block: 'nearest' })
  }, [page])

  const q = useGet<SourcesData>(
    '/reports/profit/sources',
    { since, until, part, item: pickedItem || undefined, page, size: PAGE_SIZE },
    { keep: false, fresh: true },
  )
  // 重新打开时先等本次结果，避免在刷新权限或金额期间看到上一次的来源。
  const d = q.isFetchedAfterMount ? q.data : undefined

  const isIE = part === 'income' || part === 'expense'
  const signedQty = SIGNED_QTY_PARTS.has(part)
  const sameScope = pickedItem === initialItem
  const changed = Boolean(d && sameScope && !big(d.amount).eq(big(amount)))
  const multiPage = Boolean(d && d.count > d.size)

  const openTarget = (to: string) => {
    onClose()
    navigate(to)
  }

  const onLinkClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return
    onClose()
  }

  const onRowClick = (e: MouseEvent, to: string | null) => {
    if (!to) return
    if ((e.target as HTMLElement).closest('a,button')) return
    if (window.getSelection()?.toString()) return
    openTarget(to)
  }

  const reloadAll = () => {
    void refresh()
  }

  const pickItem = (next: string) => {
    if (next === pickedItem) return
    setPickedItem(next)
    setPage(1)
  }

  const activeItemLabel = d?.item ?? pickedItem
  const mainTitle = part === 'expense' ? '费用支出' : part === 'income' ? '其他收入' : title
  const heading = isIE && activeItemLabel ? mainTitle + ' · ' + activeItemLabel : mainTitle + '来源'

  const cleanTypeName = (r: SourceRow) => (r.status === 'void' ? r.type_name.replace('（已作废）', '') : r.type_name)

  const renderNo = (r: SourceRow, to: string | null) => {
    const label = r.no || (r.move_id !== null ? `流水 #${r.move_id}` : '')
    return (
      <span className="ps-no">
        {label ? (
          to ? (
            <Link className="ps-link" to={to} onClick={onLinkClick}>
              {label}
            </Link>
          ) : (
            <span className="n">{label}</span>
          )
        ) : (
          <span className="mute">—</span>
        )}
        {r.status === 'void' && <Badge>已作废</Badge>}
      </span>
    )
  }

  const renderDesktopTable = (data: SourcesData) => {
    const rows = data.rows
    if (data.source_kind === 'cash') {
      const hasDiscountBase = part === 'receive_discount' || part === 'pay_discount'
      const colSpan = hasDiscountBase ? 5 : 4
      return (
        <div className="table-box">
          <table className="dense ps-table">
            <thead>
              <tr>
                <th>日期 / 单号</th>
                <th>{isIE ? '收支项目' : '往来单位'}</th>
                <th>账户 / 备注</th>
                {hasDiscountBase && <th className="r">{part === 'receive_discount' ? '实收' : '实付'}</th>}
                <th>方向</th>
                <th className="r">利润影响</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const to = targetOf(r, can, cost)
                return (
                  <tr key={r.id} className={to ? 'tap' : ''} onClick={(e) => onRowClick(e, to)}>
                    <td>
                      {renderNo(r, to)}
                      <span className="sub">{r.date}</span>
                    </td>
                    <td>
                      {isIE ? r.item_name || '—' : r.party_name || '—'}
                      <span className="sub">{r.type_name}</span>
                    </td>
                    <td>
                      {r.funds || '—'}
                      {(r.note || r.maker_name) && (
                        <span className="sub">{[r.note, r.maker_name].filter(Boolean).join(' · ')}</span>
                      )}
                    </td>
                    {hasDiscountBase && <td className="r">{r.base_amount !== null ? money(r.base_amount) : '—'}</td>}
                    <td>
                      <Badge tone={dirTone(r.direction, r.sign)}>{r.direction}</Badge>
                    </td>
                    <td className={`r strong ${impactClass(r.impact)}`}>{signedMoney(r.impact)}</td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              <tr>
                <td colSpan={colSpan}>本页小计（{rows.length} 笔）</td>
                <td className={`r ${impactClass(data.page_impact)}`}>{signedMoney(data.page_impact)}</td>
              </tr>
              {multiPage && (
                <tr>
                  <td colSpan={colSpan}>全范围合计（共 {data.count} 笔）</td>
                  <td className={`r ${impactClass(data.impact)}`}>{signedMoney(data.impact)}</td>
                </tr>
              )}
            </tfoot>
          </table>
        </div>
      )
    }

    if (data.source_kind === 'stock_move') {
      const showQtyCol = data.qty !== null
      return (
        <div className="table-box">
          <table className="dense ps-table">
            <thead>
              <tr>
                <th>日期 / 来源单</th>
                <th>商品</th>
                <th>{part === 'fix' ? '往来 / 备注' : '仓库 / 备注'}</th>
                {showQtyCol && <th className="r">数量</th>}
                <th>方向</th>
                <th className="r">利润影响</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const to = targetOf(r, can, cost)
                const subInfo = [r.spec, r.product_code].filter(Boolean).join(' · ')
                const whereText =
                  part === 'fix'
                    ? [r.party_name, r.warehouse_name].filter(Boolean).join(' · ') || '—'
                    : [r.warehouse_name, r.party_name].filter(Boolean).join(' · ') || '—'
                return (
                  <tr key={r.id} className={to ? 'tap' : ''} onClick={(e) => onRowClick(e, to)}>
                    <td>
                      {renderNo(r, to)}
                      <span className="sub">
                        {r.date} · {cleanTypeName(r)}
                      </span>
                    </td>
                    <td>
                      {r.product_name || '—'}
                      {subInfo && <span className="sub">{subInfo}</span>}
                    </td>
                    <td>
                      {whereText}
                      {(r.note || r.maker_name) && (
                        <span className="sub">{[r.note, r.maker_name].filter(Boolean).join(' · ')}</span>
                      )}
                    </td>
                    {showQtyCol && (
                      <td className="r">{r.qty !== null ? showQty(r.qty, signedQty, r.unit) : '—'}</td>
                    )}
                    <td>
                      <Badge tone={dirTone(r.direction, r.sign)}>{r.direction}</Badge>
                    </td>
                    <td className={`r strong ${impactClass(r.impact)}`}>{signedMoney(r.impact)}</td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              <tr>
                <td colSpan={3}>本页小计（{rows.length} 条）</td>
                {showQtyCol && (
                  <td className="r">{data.page_qty !== null ? showQty(data.page_qty, signedQty) : '—'}</td>
                )}
                <td />
                <td className={`r ${impactClass(data.page_impact)}`}>{signedMoney(data.page_impact)}</td>
              </tr>
              {multiPage && (
                <tr>
                  <td colSpan={3}>全范围合计（共 {data.count} 条）</td>
                  {showQtyCol && <td className="r">{data.qty !== null ? showQty(data.qty, signedQty) : '—'}</td>}
                  <td />
                  <td className={`r ${impactClass(data.impact)}`}>{signedMoney(data.impact)}</td>
                </tr>
              )}
            </tfoot>
          </table>
        </div>
      )
    }

    // doc: sale, sale_return, revenue, cost, purchase_difference
    const isCost = part === 'cost'
    const isDiff = part === 'purchase_difference'
    return (
      <div className="table-box">
        <table className="dense ps-table">
          <thead>
            <tr>
              <th>日期 / 单号</th>
              <th>往来 / 仓库</th>
              <th>商品摘要</th>
              <th className="r">数量</th>
              {isCost && <th className="r">单据额</th>}
              {isDiff && (
                <>
                  <th className="r">退货成本</th>
                  <th className="r">退款额</th>
                </>
              )}
              <th>方向</th>
              <th className="r">利润影响</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const to = targetOf(r, can, cost)
              return (
                <tr key={r.id} className={to ? 'tap' : ''} onClick={(e) => onRowClick(e, to)}>
                  <td>
                    {renderNo(r, to)}
                    <span className="sub">
                      {r.date} · {r.type_name}
                    </span>
                  </td>
                  <td>
                    {r.party_name || '—'}
                    {r.warehouse_name && <span className="sub">{r.warehouse_name}</span>}
                  </td>
                  <td>
                    {r.brief || '—'}
                    {(r.note || r.maker_name) && (
                      <span className="sub">{[r.note, r.maker_name].filter(Boolean).join(' · ')}</span>
                    )}
                  </td>
                  <td className="r">{r.qty !== null ? showQty(r.qty, signedQty, r.unit) : '—'}</td>
                  {isCost && <td className="r">{r.base_amount !== null ? money(r.base_amount) : '—'}</td>}
                  {isDiff && (
                    <>
                      <td className="r">{r.extra_amount !== null ? money(r.extra_amount) : '—'}</td>
                      <td className="r">{r.base_amount !== null ? money(r.base_amount) : '—'}</td>
                    </>
                  )}
                  <td>
                    <Badge tone={dirTone(r.direction, r.sign)}>{r.direction}</Badge>
                  </td>
                  <td className={`r strong ${impactClass(r.impact)}`}>{signedMoney(r.impact)}</td>
                </tr>
              )
            })}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={3}>本页小计（{rows.length} 单）</td>
              <td className="r">{data.page_qty !== null ? showQty(data.page_qty, signedQty) : '—'}</td>
              {isCost && <td />}
              {isDiff && (
                <>
                  <td />
                  <td />
                </>
              )}
              <td />
              <td className={`r ${impactClass(data.page_impact)}`}>{signedMoney(data.page_impact)}</td>
            </tr>
            {multiPage && (
              <tr>
                <td colSpan={3}>全范围合计（共 {data.count} 单）</td>
                <td className="r">{data.qty !== null ? showQty(data.qty, signedQty) : '—'}</td>
                {isCost && <td />}
                {isDiff && (
                  <>
                    <td />
                    <td />
                  </>
                )}
                <td />
                <td className={`r ${impactClass(data.impact)}`}>{signedMoney(data.impact)}</td>
              </tr>
            )}
          </tfoot>
        </table>
      </div>
    )
  }

  const renderMobileCards = (data: SourcesData) => (
    <div className="cards">
      {data.rows.map((r) => {
        const to = targetOf(r, can, cost)
        const subject =
          data.source_kind === 'cash'
            ? [isIE ? r.item_name : r.party_name, r.funds].filter(Boolean).join(' · ')
            : data.source_kind === 'stock_move'
              ? [r.product_name, r.spec, r.warehouse_name, r.party_name].filter(Boolean).join(' · ')
              : [r.party_name, r.warehouse_name, r.brief].filter(Boolean).join(' · ')
        const extraBits: string[] = [r.date, cleanTypeName(r)]
        if (r.qty !== null) extraBits.push(`数量 ${showQty(r.qty, signedQty, r.unit)}`)
        if (part === 'cost' && r.base_amount !== null) extraBits.push(`单据额 ${money(r.base_amount)}`)
        if (part === 'purchase_difference' && r.extra_amount !== null && r.base_amount !== null) {
          extraBits.push(`成本 ${money(r.extra_amount)} / 退 ${money(r.base_amount)}`)
        }
        if ((part === 'receive_discount' || part === 'pay_discount') && r.base_amount !== null) {
          extraBits.push(`${part === 'receive_discount' ? '实收' : '实付'} ${money(r.base_amount)}`)
        }
        if (r.note) extraBits.push(r.note)

        return (
          <div key={r.id} className={`ps-card ${to ? 'tap' : ''}`} onClick={(e) => onRowClick(e, to)}>
            <div className="ps-card-head">
              <div className="ps-card-title">
                {renderNo(r, to)}
                <Badge tone={dirTone(r.direction, r.sign)}>{r.direction}</Badge>
              </div>
              <span className={`ps-card-amount ${impactClass(r.impact)}`}>{signedMoney(r.impact)}</span>
            </div>
            {subject && (
              <div className="ps-card-row">
                <span className="ell">{subject}</span>
              </div>
            )}
            <div className="ps-card-foot">
              <span>{extraBits.join(' · ')}</span>
              {to && (
                <Link className="ps-card-go" to={to} onClick={onLinkClick}>
                  查看
                  <ChevronRight size={14} />
                </Link>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )

  const foot = (
    <div className="ps-foot">
      <div className="ps-foot-sum">
        {d && multiPage ? (
          <>
            本页 <b>{d.rows.length}</b> 条 · 小计{' '}
            <b className={impactClass(d.page_impact)}>{signedMoney(d.page_impact)}</b>
            {d.page_qty !== null && (
              <>
                {' '}
                · 数量 <b>{showQty(d.page_qty, signedQty)}</b>
              </>
            )}
          </>
        ) : (
          <span>{d?.count ? '点击单号可查看原始记录' : ''}</span>
        )}
      </div>
      <button type="button" className="btn" onClick={onClose}>
        关闭
      </button>
    </div>
  )

  return (
    <Sheet title={heading} wide tall onClose={onClose} foot={foot}>
      <div className="ps-body" ref={topRef}>
        <div className="ps-meta">
          <span className="ps-period">
            {since} 至 {until}
          </span>
          {d && <Badge tone={dirTone(d.direction, d.sign)}>{d.direction}</Badge>}
          {d?.note && <span>{d.note}</span>}
        </div>

        {changed && d && (
          <div className="ps-notice" role="status">
            <span>
              数据已变动（原 {money(amount)}，现 {money(d.amount)}），请以重新查询为准。
            </span>
            <button type="button" className="btn tiny" onClick={reloadAll}>
              <RotateCcw size={13} />
              刷新
            </button>
          </div>
        )}

        {q.error ? (
          <Empty text={q.error.message}>
            <button type="button" className="btn" onClick={() => q.refetch()}>
              重试
            </button>
          </Empty>
        ) : !d ? (
          <Loading />
        ) : (
          <>
            <div className="ps-summary">
              <div className="ps-stat">
                <span>利润影响</span>
                <b className={impactClass(d.impact)}>{signedMoney(d.impact)}</b>
                {!big(d.amount).eq(big(d.impact)) && <small>报表原值 {money(d.amount)}</small>}
              </div>
              <div className="ps-stat">
                <span>来源条数</span>
                <b>{d.count} 条</b>
                {multiPage && <small>本页 {d.rows.length} 条</small>}
              </div>
              {d.qty !== null && (
                <div className="ps-stat">
                  <span>合计数量</span>
                  <b>{showQty(d.qty, signedQty)}</b>
                  <small>基本单位</small>
                </div>
              )}
            </div>

            {isIE && d.items && d.items.length > 0 && (
              <div className="ps-chips" role="tablist" aria-label="按收支项目筛选">
                <button
                  type="button"
                  role="tab"
                  aria-selected={!pickedItem}
                  className={`chip ${!pickedItem ? 'on' : ''}`}
                  onClick={() => pickItem('')}
                >
                  全部
                </button>
                {d.items.map((it) => {
                  const selected = pickedItem === it.name || d.item === it.name
                  return (
                    <button
                      key={it.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      className={`chip ${selected ? 'on' : ''}`}
                      onClick={() => pickItem(it.name)}
                    >
                      <span>{it.name}</span>
                      <small>{money(it.amount)}</small>
                    </button>
                  )
                })}
              </div>
            )}

            {d.rows.length === 0 ? (
              <div className="ps-panel">
                <Empty text={!d.item_matched && pickedItem ? `未找到“${pickedItem}”的明细` : '这段时间没有来源明细'}>
                  {page > 1 && <button type="button" className="btn" onClick={() => setPage(1)}>返回第一页</button>}
                  {pickedItem && (
                    <button type="button" className="btn" onClick={() => pickItem('')}>
                      查看全部
                    </button>
                  )}
                </Empty>
              </div>
            ) : (
              <div className={`ps-panel ${q.isFetching ? 'stale' : ''}`}>
                {small ? renderMobileCards(d) : renderDesktopTable(d)}
                <Pager page={d.page} size={d.size} count={d.count} onPage={(n) => setPage(n)} />
              </div>
            )}
          </>
        )}
      </div>
    </Sheet>
  )
}
