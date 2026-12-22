import type { UseQueryResult } from '@tanstack/react-query'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { Fragment, useEffect, useState } from 'react'
import { Link } from 'react-router'
import type { ApiError, Row } from '../api'
import { big, money, qty } from '../format'
import { KINDS } from '../kinds'
import { Empty, Loading, Pager, useNarrow } from '../ui'
import { ProductThumb } from '../features/ProductThumb'
import './inventory-matrix.css'

export type MatrixSource = {
  kind: string
  name?: string
  docs?: number
  in_qty: string
  out_qty: string
  adjust_qty: string
  net_qty: string
  in_amount?: string
  out_amount?: string
  adjust_amount?: string
  net_amount?: string
}

export type MatrixRow = {
  id: number
  code: string
  barcode?: string
  name: string
  spec: string
  unit: string
  brand?: string
  image?: number | null
  category_name?: string
  open_qty: string
  in_qty: string
  out_qty: string
  adjust_qty: string
  close_qty: string
  open_amount?: string
  in_amount?: string
  out_amount?: string
  adjust_amount?: string
  close_amount?: string
  sources: MatrixSource[]
}

const EXTRA_LABELS: Record<string, string> = {
  fix: '成本尾差',
  opening: '期初入库',
  retail: '零售收银',
  retail_return: '零售退货',
  exchange: '积分兑换',
  assemble: '组装单',
  disassemble: '拆卸单',
}

const signedQty = (v: string | number | null | undefined) => (big(v).gt(0) ? `+${qty(v)}` : qty(v))
const toneOf = (v: string | number | null | undefined) => (big(v).gt(0) ? 'ok-text' : big(v).lt(0) ? 'bad-text' : '')
const sourceLabel = (s: MatrixSource | Row) => s.name || KINDS[s.kind]?.name || EXTRA_LABELS[s.kind] || s.kind

type Props = {
  data: UseQueryResult<any, ApiError>
  showCost: boolean
  showAll: boolean
  hasDocFilter?: boolean
  docFilterSummary?: string
  since: string
  until: string
  warehouse: string
  onPage: (n: number) => void
  movesUrl: (params: Record<string, string>) => string
}

export function InventoryMatrix({ data, showCost, showAll, hasDocFilter = false, docFilterSummary = '', since, until, warehouse, onPage, movesUrl }: Props) {
  const small = useNarrow()
  const [expanded, setExpanded] = useState<Set<number>>(() => new Set())

  const d = data.data
  const rows: MatrixRow[] = d?.rows ?? []
  const globalSources: MatrixSource[] = d?.sources ?? []
  const rowIds = rows.map((r) => r.id)
  const rowKey = rowIds.join(',')

  useEffect(() => {
    if (rowIds.length === 1) {
      setExpanded(new Set(rowIds))
    } else {
      setExpanded((old) => {
        const valid = new Set(rowIds)
        const next = new Set<number>()
        old.forEach((id) => {
          if (valid.has(id)) next.add(id)
        })
        return next.size === old.size ? old : next
      })
    }
  }, [rowKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const hasMoney = (v: unknown): v is string | number => showCost && v !== undefined && v !== null && v !== ''

  if (data.error) {
    return (
      <Empty text={data.error.message}>
        <button type="button" className="btn" onClick={() => data.refetch()}>重试</button>
      </Empty>
    )
  }
  if (!d) return <Loading />
  if (!rows.length) {
    return (
      <>
        {docFilterSummary && (
          <div className="sums im-sums">
            <span>{docFilterSummary}</span>
          </div>
        )}
        <Empty text={hasDocFilter ? '本期可见单据中没有命中符合条件的商品' : showAll ? '没有符合条件的商品' : '这段时间没有期初或出入库记录'} />
      </>
    )
  }

  const allExpanded = rows.length > 0 && rows.every((r) => expanded.has(r.id))
  const toggleOne = (id: number) => {
    setExpanded((old) => {
      const next = new Set(old)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const toggleAll = () => {
    setExpanded(allExpanded ? new Set() : new Set(rowIds))
  }

  const colCount = showCost ? 12 : 7

  const prodMovesOf = (r: MatrixRow) =>
    movesUrl({ product: String(r.id), name: r.name, since, until, warehouse })
  const srcMovesOf = (r: MatrixRow, s: MatrixSource) =>
    movesUrl({ product: String(r.id), name: r.name, source: s.kind, since, until, warehouse })

  return (
    <div className={data.isPlaceholderData ? 'stale' : ''}>
      <div className="sums im-sums">
        <span>共 <b>{d.count}</b> 种商品</span>
        {globalSources.length > 0 && <span>涉及 <b>{globalSources.length}</b> 种来源</span>}
        {showAll && <span>{hasDocFilter ? '全量仅限命中商品' : '已含零库存无发生在用商品'}</span>}
        {docFilterSummary && <span>{docFilterSummary}</span>}
        {showCost && d.includes_fix !== undefined && (
          <span>{d.includes_fix ? '全部仓库的金额含企业成本尾差' : '按仓口径：不含企业级成本尾差'}</span>
        )}
        <button type="button" className="link im-expand-all" onClick={toggleAll}>
          {allExpanded ? '全部收起' : '全部展开'}
        </button>
      </div>

      {small ? (
        <div className="im-cards">
          {rows.map((r) => {
            const open = expanded.has(r.id)
            const prodMoves = prodMovesOf(r)
            const subInfo = [r.spec, r.code, r.category_name, r.brand].filter(Boolean).join(' · ')
            return (
              <div className="im-card" key={r.id}>
                <button
                  type="button"
                  className="im-card-head"
                  aria-expanded={open}
                  onClick={() => toggleOne(r.id)}
                >
                  <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
                    <ProductThumb id={r.image} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div className="line">
                        <span className="im-card-title">
                          {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                          <b className="ell">{r.name}</b>
                        </span>
                        <span className={`n strong ${big(r.close_qty).lt(0) ? 'bad-text' : ''}`}>
                          期末 {qty(r.close_qty)}{r.unit}
                        </span>
                      </div>
                      <div className="line soft">
                        <small className="ell">{subInfo || r.unit}</small>
                        <small>{r.sources.length ? `${r.sources.length} 种来源` : '本期无发生'}</small>
                      </div>
                      <div className="soft" style={{ marginTop: 3 }}>
                        <small className="n">
                          期初 {qty(r.open_qty)} · 入 {qty(r.in_qty)} · 出 {qty(r.out_qty)}
                          {!big(r.adjust_qty).eq(0) ? ` · 调 ${signedQty(r.adjust_qty)}` : ''}
                        </small>
                      </div>
                      {hasMoney(r.close_amount) && (
                        <div className="mute" style={{ marginTop: 2 }}>
                          <small className="n">
                            期初额 {money(r.open_amount)} · 入额 {money(r.in_amount)} · 出额 {money(r.out_amount)}
                            {!big(r.adjust_amount).eq(0) ? ` · 调额 ${money(r.adjust_amount)}` : ''}
                            {' · '}期末额 <span className="soft strong">{money(r.close_amount)}</span>
                          </small>
                        </div>
                      )}
                    </div>
                  </div>
                </button>

                {open && (
                  <div className="im-card-body">
                    {r.sources.length === 0 ? (
                      <div className="im-src-card">
                        <div className="line">
                          <span className="mute">本期无业务发生（仅期初结存或零库存）</span>
                          <Link className="link im-src-link" to={prodMoves}>查流水</Link>
                        </div>
                      </div>
                    ) : (
                      r.sources.map((s) => {
                        const showIn = !big(s.in_qty).eq(0) || (hasMoney(s.in_amount) && !big(s.in_amount).eq(0))
                        const showOut = !big(s.out_qty).eq(0) || (hasMoney(s.out_amount) && !big(s.out_amount).eq(0))
                        const showAdj = !big(s.adjust_qty).eq(0) || (hasMoney(s.adjust_amount) && !big(s.adjust_amount).eq(0))
                        return (
                          <div className="im-src-card" key={s.kind}>
                            <div className="line">
                              <span>
                                <b>{sourceLabel(s)}</b>{' '}
                                <small className="mute">{s.kind === 'fix' ? '企业级成本调整' : `${s.docs ?? 0} 单`}</small>
                              </span>
                              <span className={`n strong ${toneOf(s.kind === 'fix' && hasMoney(s.net_amount) ? s.net_amount : s.net_qty)}`}>
                                {s.kind === 'fix' && hasMoney(s.net_amount) ? money(s.net_amount) : signedQty(s.net_qty)}
                              </span>
                            </div>
                            <div className="im-src-metrics n">
                              {showIn && (
                                <span className="ok-text">
                                  入 {qty(s.in_qty)}
                                  {hasMoney(s.in_amount) ? `（${money(s.in_amount)}）` : ''}
                                </span>
                              )}
                              {showOut && (
                                <span>
                                  出 {qty(s.out_qty)}
                                  {hasMoney(s.out_amount) ? `（${money(s.out_amount)}）` : ''}
                                </span>
                              )}
                              {showAdj && (
                                <span className={toneOf(s.kind === 'fix' && hasMoney(s.adjust_amount) ? s.adjust_amount : s.adjust_qty)}>
                                  {s.kind === 'fix' && hasMoney(s.adjust_amount)
                                    ? `调额 ${money(s.adjust_amount)}`
                                    : <>调 {signedQty(s.adjust_qty)}{hasMoney(s.adjust_amount) ? `（${money(s.adjust_amount)}）` : ''}</>}
                                </span>
                              )}
                            </div>
                            {s.kind !== 'fix' && (
                              <div className="im-src-foot">
                                <Link className="link im-src-link" to={srcMovesOf(r, s)}>联查原流水</Link>
                              </div>
                            )}
                          </div>
                        )
                      })
                    )}
                    <div className="im-card-foot">
                      <span className="mute">期末 {qty(r.close_qty)}{r.unit}</span>
                      <Link className="link" to={prodMoves}>查看该商品全部流水</Link>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      ) : (
        <div className="table-box">
          <table className="dense im-table">
            <thead>
              <tr>
                <th>商品与本期来源</th>
                <th className="r">期初数量</th>
                {showCost && <th className="r">期初金额</th>}
                <th className="r">入库合计</th>
                {showCost && <th className="r">入库金额</th>}
                <th className="r">出库合计</th>
                {showCost && <th className="r">出库金额</th>}
                <th className="r">调整合计</th>
                {showCost && <th className="r">调整金额</th>}
                <th className="r">期末数量</th>
                {showCost && <th className="r">期末金额</th>}
                <th className="r">原流水</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const open = expanded.has(r.id)
                const prodMoves = prodMovesOf(r)
                const prodNetQty = big(r.close_qty).minus(r.open_qty).toString()
                const prodNetAmt = hasMoney(r.close_amount) && hasMoney(r.open_amount)
                  ? big(r.close_amount).minus(r.open_amount).toString()
                  : undefined
                return (
                  <Fragment key={r.id}>
                    <tr
                      className={`tap ${open ? 'im-row-open' : ''}`}
                      onClick={(e) => {
                        if (!(e.target as HTMLElement).closest('a,button') && !getSelection()?.toString()) {
                          toggleOne(r.id)
                        }
                      }}
                    >
                      <td>
                        <div className="im-prod-cell">
                          <button
                            type="button"
                            className="im-chevron"
                            aria-expanded={open}
                            aria-label={`${open ? '收起' : '展开'}${r.name}来源明细`}
                            onClick={() => toggleOne(r.id)}
                          >
                            {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                          </button>
                          <ProductThumb id={r.image} />
                          <div className="im-prod-main">
                            <div className="strong">{r.name}</div>
                            <span className="sub">
                              {[r.spec, r.code, r.category_name, r.brand, r.unit].filter(Boolean).join(' · ')}
                            </span>
                            <div className="im-tags">
                              {r.sources.length > 0 ? (
                                r.sources.map((s) => (
                                  <span className="im-tag" key={s.kind}>{sourceLabel(s)}</span>
                                ))
                              ) : (
                                <span className="im-tag">本期无发生</span>
                              )}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="r">{qty(r.open_qty)}</td>
                      {showCost && <td className="r">{hasMoney(r.open_amount) ? money(r.open_amount) : ''}</td>}
                      <td className="r">
                        {big(r.in_qty).eq(0) ? '0' : <span className="ok-text">{qty(r.in_qty)}</span>}
                      </td>
                      {showCost && <td className="r">{hasMoney(r.in_amount) ? money(r.in_amount) : ''}</td>}
                      <td className="r">{qty(r.out_qty)}</td>
                      {showCost && <td className="r">{hasMoney(r.out_amount) ? money(r.out_amount) : ''}</td>}
                      <td className="r">
                        {big(r.adjust_qty).eq(0) ? '0' : <span className={toneOf(r.adjust_qty)}>{signedQty(r.adjust_qty)}</span>}
                      </td>
                      {showCost && (
                        <td className="r">
                          {hasMoney(r.adjust_amount) ? <span className={toneOf(r.adjust_amount)}>{money(r.adjust_amount)}</span> : ''}
                        </td>
                      )}
                      <td className="r">
                        <span className={`strong ${big(r.close_qty).lt(0) ? 'bad-text' : ''}`}>{qty(r.close_qty)}</span>
                      </td>
                      {showCost && (
                        <td className="r">
                          {hasMoney(r.close_amount) ? (
                            <span className={`strong ${big(r.close_amount).lt(0) ? 'bad-text' : ''}`}>{money(r.close_amount)}</span>
                          ) : ''}
                        </td>
                      )}
                      <td className="r">
                        <Link className="link nw" to={prodMoves}>流水</Link>
                      </td>
                    </tr>

                    {open && (
                      <tr className="im-detail-row">
                        <td colSpan={colCount}>
                          <div className="im-detail">
                            {r.sources.length === 0 ? (
                              <div className="im-empty-src">
                                <span className="mute">本期无业务发生（仅期初结存或零库存）</span>
                                <Link className="link" to={prodMoves}>查看该商品全部流水</Link>
                              </div>
                            ) : (
                              <div className="im-subtable-box">
                                <table className="im-subtable">
                                  <thead>
                                    <tr>
                                      <th>业务来源</th>
                                      <th className="r">单数</th>
                                      <th className="r">入库数量</th>
                                      {showCost && <th className="r">入库金额</th>}
                                      <th className="r">出库数量</th>
                                      {showCost && <th className="r">出库金额</th>}
                                      <th className="r">调整数量</th>
                                      {showCost && <th className="r">调整金额</th>}
                                      <th className="r">净变动数</th>
                                      {showCost && <th className="r">净变动额</th>}
                                      <th className="r">联查</th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {r.sources.map((s) => (
                                      <tr key={s.kind}>
                                        <td>
                                          {sourceLabel(s)}
                                          {s.kind === 'fix' && <span className="sub">企业级成本调整，不归属单仓</span>}
                                        </td>
                                        <td className="r">{s.kind === 'fix' ? '—' : s.docs ?? 0}</td>
                                        <td className="r">
                                          {big(s.in_qty).eq(0) ? '' : <span className="ok-text">{qty(s.in_qty)}</span>}
                                        </td>
                                        {showCost && (
                                          <td className="r">
                                            {hasMoney(s.in_amount) && !big(s.in_amount).eq(0) ? money(s.in_amount) : ''}
                                          </td>
                                        )}
                                        <td className="r">{big(s.out_qty).eq(0) ? '' : qty(s.out_qty)}</td>
                                        {showCost && (
                                          <td className="r">
                                            {hasMoney(s.out_amount) && !big(s.out_amount).eq(0) ? money(s.out_amount) : ''}
                                          </td>
                                        )}
                                        <td className="r">
                                          {big(s.adjust_qty).eq(0) ? '' : <span className={toneOf(s.adjust_qty)}>{signedQty(s.adjust_qty)}</span>}
                                        </td>
                                        {showCost && (
                                          <td className="r">
                                            {hasMoney(s.adjust_amount) && !big(s.adjust_amount).eq(0) ? (
                                              <span className={toneOf(s.adjust_amount)}>{money(s.adjust_amount)}</span>
                                            ) : ''}
                                          </td>
                                        )}
                                        <td className="r">
                                          <span className={`strong ${toneOf(s.net_qty)}`}>{signedQty(s.net_qty)}</span>
                                        </td>
                                        {showCost && (
                                          <td className="r">
                                            {hasMoney(s.net_amount) ? (
                                              <span className={`strong ${toneOf(s.net_amount)}`}>{money(s.net_amount)}</span>
                                            ) : ''}
                                          </td>
                                        )}
                                        <td className="r">
                                          {s.kind === 'fix' ? (
                                            <span className="mute">—</span>
                                          ) : (
                                            <Link className="link nw" to={srcMovesOf(r, s)}>查流水</Link>
                                          )}
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                  <tfoot>
                                    <tr>
                                      <td>本期来源合计</td>
                                      <td className="r" />
                                      <td className="r">{qty(r.in_qty)}</td>
                                      {showCost && <td className="r">{hasMoney(r.in_amount) ? money(r.in_amount) : ''}</td>}
                                      <td className="r">{qty(r.out_qty)}</td>
                                      {showCost && <td className="r">{hasMoney(r.out_amount) ? money(r.out_amount) : ''}</td>}
                                      <td className="r">{signedQty(r.adjust_qty)}</td>
                                      {showCost && <td className="r">{hasMoney(r.adjust_amount) ? money(r.adjust_amount) : ''}</td>}
                                      <td className="r">{signedQty(prodNetQty)}</td>
                                      {showCost && <td className="r">{hasMoney(prodNetAmt) ? money(prodNetAmt) : ''}</td>}
                                      <td className="r" />
                                    </tr>
                                  </tfoot>
                                </table>
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
            <tfoot>
              <tr>
                <td>全期合计</td>
                <td className="r">{qty(d.open_qty)}</td>
                {showCost && <td className="r">{hasMoney(d.open_amount) ? money(d.open_amount) : ''}</td>}
                <td className="r">{qty(d.in_qty)}</td>
                {showCost && <td className="r">{hasMoney(d.in_amount) ? money(d.in_amount) : ''}</td>}
                <td className="r">{qty(d.out_qty)}</td>
                {showCost && <td className="r">{hasMoney(d.out_amount) ? money(d.out_amount) : ''}</td>}
                <td className="r">{signedQty(d.adjust_qty)}</td>
                {showCost && <td className="r">{hasMoney(d.adjust_amount) ? money(d.adjust_amount) : ''}</td>}
                <td className="r">{qty(d.close_qty)}</td>
                {showCost && <td className="r">{hasMoney(d.close_amount) ? money(d.close_amount) : ''}</td>}
                <td className="r" />
              </tr>
            </tfoot>
          </table>
        </div>
      )}

      <Pager page={d.page} size={d.size} count={d.count} onPage={onPage} />
    </div>
  )
}
