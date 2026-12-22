import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { api, ApiError, query } from '../../api'
import { big, money, qty } from '../../format'
import { useMe } from '../../session'
import { Badge, Empty, Loading, useNarrow } from '../../ui'
import {
  buildSalesAnalysisQueryKey,
  buildSalesDayQueryParams,
  computeChartLayout,
  fetchAllSalesDays,
  formatAxisDate,
  formatAxisTick,
  type SalesAnalysisSeries,
  type SalesDayPoint,
  type SalesFilterParams,
  type SalesPageResponse,
  type SeriesVisibility,
} from './model'
import './sales-analysis.css'

export default function SalesAnalysis({
  filters,
  onSwitchToTable,
}: {
  filters: SalesFilterParams
  onSwitchToTable: () => void
}) {
  const { company, cost } = useMe()
  const small = useNarrow()

  const queryKey = buildSalesAnalysisQueryKey(company.id, cost, filters)
  const { data, isPending, error, refetch } = useQuery<SalesAnalysisSeries, ApiError>({
    queryKey,
    queryFn: ({ signal }) =>
      fetchAllSalesDays(
        (page, size) =>
          api<SalesPageResponse>(
            'GET',
            '/reports/sales' + query(buildSalesDayQueryParams(filters, page, size)),
          ),
        cost,
        { signal },
      ),
    placeholderData: undefined,
  })

  const softError = !!error && (error.status === 0 || error.status >= 500) && data !== undefined
  const shownError = softError ? null : error

  if (shownError) {
    return (
      <div className="card">
        <Empty text={shownError.message}>
          <button type="button" className="btn" onClick={() => refetch()}>
            重试
          </button>
        </Empty>
      </div>
    )
  }

  if (isPending || !data) {
    return (
      <div className="card">
        <Loading />
      </div>
    )
  }

  if (data.days.length === 0) {
    return (
      <div className="card">
        <Empty text="这段时间没有数据">
          <button type="button" className="btn" onClick={onSwitchToTable}>
            查看表格
          </button>
        </Empty>
      </div>
    )
  }

  const { totals, hasCost, days } = data

  return (
    <>
      <div className="stats" style={{ marginBottom: 16 }}>
        <div className="stat">
          <span>净销售额</span>
          <b className={big(totals.amount).lt(0) ? 'bad-text' : ''}>{money(totals.amount)}</b>
          {big(totals.returned).gt(0) && <small>已减去退货 {money(totals.returned)}</small>}
        </div>
        <div className="stat">
          <span>数量</span>
          <b>{qty(totals.qty)}</b>
          <small>共 {days.length} 个交易日</small>
        </div>
        {hasCost && (
          <>
            <div className="stat">
              <span>成本</span>
              <b>{money(totals.cost)}</b>
              {totals.expense !== undefined && <small>其中单据支出 {money(totals.expense)}</small>}
            </div>
            <div className="stat">
              <span>毛利</span>
              <b className={big(totals.profit).lt(0) ? 'bad-text' : ''}>{money(totals.profit)}</b>
              {totals.margin ? <small>毛利率 {totals.margin}</small> : null}
            </div>
          </>
        )}
      </div>

      <SalesTrendCard
        key={JSON.stringify(queryKey)}
        days={days}
        hasCost={hasCost}
        small={small}
        onSwitchToTable={onSwitchToTable}
      />
    </>
  )
}

function SalesTrendCard({
  days,
  hasCost,
  small,
  onSwitchToTable,
}: {
  days: SalesDayPoint[]
  hasCost: boolean
  small: boolean
  onSwitchToTable: () => void
}) {
  const stageRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(small ? 340 : 760)
  const [selectedIndex, setSelectedIndex] = useState(days.length - 1)
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null)
  const [visible, setVisible] = useState<SeriesVisibility>({
    amount: true,
    profit: true,
    returned: true,
  })

  useEffect(() => {
    const el = stageRef.current
    if (!el) return
    const update = (nextWidth: number) => {
      if (nextWidth > 0) setWidth(Math.round(nextWidth))
    }
    update(el.clientWidth)
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => update(entry.contentRect.width))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const safeSelected = Math.min(Math.max(0, selectedIndex), days.length - 1)
  const activeIndex =
    hoveredIndex !== null && hoveredIndex >= 0 && hoveredIndex < days.length
      ? hoveredIndex
      : safeSelected
  const activeDay = days[activeIndex]

  const effectiveVisible: SeriesVisibility = {
    amount: visible.amount,
    profit: hasCost && visible.profit,
    returned: visible.returned,
  }

  const toggleSeries = (key: keyof SeriesVisibility) => {
    setVisible((prev) => {
      const next = { ...prev, [key]: !prev[key] }
      const anyOn = next.amount || (hasCost && next.profit) || next.returned
      return anyOn ? next : prev
    })
  }

  const chartHeight = small ? 220 : 276
  const layout = useMemo(
    () =>
      computeChartLayout(days, {
        width,
        height: chartHeight,
        hasCost,
        visible: effectiveVisible,
        narrow: small,
      }),
    [
      days,
      width,
      chartHeight,
      hasCost,
      effectiveVisible.amount,
      effectiveVisible.profit,
      effectiveVisible.returned,
      small,
    ],
  )

  const activePoint = layout.points[activeIndex]
  const hoveredPoint = hoveredIndex !== null ? layout.points[hoveredIndex] : null
  const hoveredDay = hoveredIndex !== null ? days[hoveredIndex] : null
  const showAllDots = days.length <= 45

  const handlePointKeyDown = (e: KeyboardEvent<SVGRectElement>, index: number) => {
    const last = days.length - 1
    let next = index
    switch (e.key) {
      case 'ArrowLeft': next = Math.max(0, index - 1); break
      case 'ArrowRight': next = Math.min(last, index + 1); break
      case 'Home': next = 0; break
      case 'End': next = last; break
      case 'Enter': case ' ': break
      default: return
    }
    e.preventDefault()
    setSelectedIndex(next)
    e.currentTarget.ownerSVGElement?.querySelectorAll<SVGRectElement>('.sa-hit')[next]?.focus()
  }

  const labels = useMemo(() => days.map(day => [
    day.date,
    `净销售额 ${money(day.amount)}`,
    ...(big(day.returned).gt(0) ? [`其中退货 ${money(day.returned)}`] : []),
    ...(hasCost && day.expense !== undefined ? [`其中单据支出 ${money(day.expense)}`] : []),
    ...(hasCost ? [`成本 ${money(day.cost)}`, `毛利 ${money(day.profit)}`] : []),
  ].join('，')), [days, hasCost])

  const tipLeft = hoveredPoint
    ? hoveredPoint.x > layout.width * 0.62
      ? Math.max(8, hoveredPoint.x - 196)
      : Math.min(layout.width - 190, hoveredPoint.x + 14)
    : 0
  const tipTop = hoveredPoint
    ? Math.max(12, Math.min(layout.height - 188, hoveredPoint.amountY - 24))
    : 12

  return (
    <section className="card sa-card" aria-label="销售按天趋势分析">
      <div className="sa-head">
        <div className="sa-title">
          <h2>按天销售走势</h2>
          <small>
            {days[0].date}{days.length > 1 && ` 至 ${days[days.length - 1].date}`}
          </small>
        </div>

        <div className="sa-legend" role="group" aria-label="图例筛选">
          <button
            type="button"
            className={`sa-series-btn ${effectiveVisible.amount ? 'on' : 'off'}`}
            aria-pressed={effectiveVisible.amount}
            onClick={() => toggleSeries('amount')}
          >
            <span className="sa-swatch sa-swatch-line amount" aria-hidden="true" />
            净销售额
          </button>
          {hasCost && (
            <button
              type="button"
              className={`sa-series-btn ${effectiveVisible.profit ? 'on' : 'off'}`}
              aria-pressed={effectiveVisible.profit}
              onClick={() => toggleSeries('profit')}
            >
              <span className="sa-swatch sa-swatch-line profit" aria-hidden="true" />
              毛利
            </button>
          )}
          <button
            type="button"
            className={`sa-series-btn ${effectiveVisible.returned ? 'on' : 'off'}`}
            aria-pressed={effectiveVisible.returned}
            onClick={() => toggleSeries('returned')}
          >
            <span className="sa-swatch sa-swatch-bar returned" aria-hidden="true" />
            其中退货
          </button>
        </div>
      </div>

      <div className="sa-stage">
        <div
          className="sa-canvas"
          ref={stageRef}
          onMouseLeave={() => setHoveredIndex(null)}
        >
          <svg
            height={layout.height}
            viewBox={`0 0 ${layout.width} ${layout.height}`}
            role="group"
            aria-label={`按天销售趋势图，共 ${days.length} 个交易日，当前选中 ${activeDay.date}，净销售额 ${money(activeDay.amount)}`}
          >
            {layout.ticks.map((tick, idx) => (
              <g key={tick}>
                <line
                  className={tick === 0 ? 'sa-base-line' : 'sa-grid-line'}
                  x1={layout.padLeft}
                  x2={layout.width - layout.padRight}
                  y1={layout.tickY[idx]}
                  y2={layout.tickY[idx]}
                />
                <text
                  className="sa-axis-text"
                  x={layout.padLeft - 8}
                  y={layout.tickY[idx] + 4}
                  textAnchor="end"
                >
                  {formatAxisTick(tick, layout.maxAbs)}
                </text>
              </g>
            ))}

            {activePoint && (
              <line
                className="sa-guide"
                x1={activePoint.x}
                x2={activePoint.x}
                y1={layout.padTop}
                y2={layout.height - layout.padBottom}
              />
            )}

            {effectiveVisible.returned &&
              layout.returnBars.map((bar) => (
                <rect
                  key={bar.date}
                  className={`sa-return-bar ${bar.index === activeIndex ? 'active' : ''}`}
                  x={bar.x}
                  y={bar.y}
                  width={bar.width}
                  height={bar.height}
                  rx={Math.min(2, bar.width / 2)}
                />
              ))}

            {layout.amountPath && (
              <path className="sa-line sa-line-amount" d={layout.amountPath} />
            )}

            {layout.profitPath && (
              <path className="sa-line sa-line-profit" d={layout.profitPath} />
            )}

            {layout.points.map((pt) => {
              const isActive = pt.index === activeIndex
              const drawDot = showAllDots || isActive || pt.returnOnly
              if (!drawDot) return null
              return (
                <g key={`dot-${pt.date}`}>
                  {effectiveVisible.amount && (
                    <circle
                      className={`sa-dot sa-dot-amount ${pt.returnOnly ? 'return-only' : ''} ${isActive ? 'sa-dot-active' : ''}`}
                      cx={pt.x}
                      cy={pt.amountY}
                      r={isActive ? 5 : pt.returnOnly ? 4 : 3.2}
                    />
                  )}
                  {effectiveVisible.profit && pt.profitY !== null && (
                    <circle
                      className={`sa-dot sa-dot-profit ${isActive ? 'sa-dot-active' : ''}`}
                      cx={pt.x}
                      cy={pt.profitY}
                      r={isActive ? 5 : 3.2}
                    />
                  )}
                </g>
              )
            })}

            {layout.xLabelIndices.map((idx) => {
              const pt = layout.points[idx]
              const isFirst = idx === 0 && days.length > 1
              const isLast = idx === days.length - 1 && days.length > 1
              return (
                <text
                  key={`x-${pt.date}`}
                  className="sa-axis-text"
                  x={pt.x}
                  y={layout.height - 6}
                  textAnchor={isFirst ? 'start' : isLast ? 'end' : 'middle'}
                >
                  {formatAxisDate(pt.date, layout.multiYear)}
                </text>
              )
            })}

            {layout.points.map((pt) => {
              return (
                <rect
                  key={`hit-${pt.date}`}
                  className="sa-hit"
                  x={pt.hitLeft}
                  y={layout.padTop}
                  width={pt.hitWidth}
                  height={layout.height - layout.padTop - layout.padBottom}
                  tabIndex={pt.index === safeSelected ? 0 : -1}
                  role="button"
                  aria-label={labels[pt.index]}
                  aria-pressed={pt.index === safeSelected}
                  onMouseEnter={() => {
                    if (!small) setHoveredIndex(pt.index)
                  }}
                  onFocus={() => setHoveredIndex(pt.index)}
                  onBlur={() => setHoveredIndex(null)}
                  onClick={() => {
                    setSelectedIndex(pt.index)
                    setHoveredIndex(small ? null : pt.index)
                  }}
                  onKeyDown={(e) => handlePointKeyDown(e, pt.index)}
                />
              )
            })}
          </svg>

          {!small && hoveredDay && hoveredPoint && (
            <div className="sa-tip" style={{ left: tipLeft, top: tipTop }}>
              <div className="sa-tip-date">
                <span>{hoveredDay.date}</span>
                {hoveredDay.returnOnly && <Badge tone="bad">仅退货</Badge>}
              </div>
              <div className="sa-tip-row">
                <span>净销售额</span>
                <b className={big(hoveredDay.amount).lt(0) ? 'bad-text' : ''}>
                  {money(hoveredDay.amount)}
                </b>
              </div>
              <div className="sa-tip-row">
                <span>其中退货</span>
                <b className={big(hoveredDay.returned).gt(0) ? 'bad-text' : ''}>
                  {money(hoveredDay.returned)}
                </b>
              </div>
              {hasCost && (
                <>
                  <div className="sa-tip-row">
                    <span>成本</span>
                    <b>{money(hoveredDay.cost)}</b>
                  </div>
                  {hoveredDay.expense !== undefined && (
                    <div className="sa-tip-row"><span>其中单据支出</span><b>{money(hoveredDay.expense)}</b></div>
                  )}
                  <div className="sa-tip-row">
                    <span>毛利</span>
                    <b className={big(hoveredDay.profit).lt(0) ? 'bad-text' : 'ok-text'}>
                      {money(hoveredDay.profit)}
                    </b>
                  </div>
                  <div className="sa-tip-row">
                    <span>毛利率</span>
                    <b>{hoveredDay.margin ?? '—'}</b>
                  </div>
                </>
              )}
              <div className="sa-tip-row">
                <span>单数 / 数量</span>
                <b>
                  {hoveredDay.docs} 张 / {qty(hoveredDay.qty)}
                </b>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="sa-detail" aria-live="polite">
        <div className="sa-detail-head">
          <div className="sa-detail-nav">
            <button
              type="button"
              className="icon-btn"
              aria-label="上一天"
              disabled={activeIndex <= 0}
              onClick={() => {
                const prev = Math.max(0, activeIndex - 1)
                setSelectedIndex(prev)
                setHoveredIndex(null)
              }}
            >
              <ChevronLeft size={16} />
            </button>
            <span className="sa-detail-date">{activeDay.date}</span>
            {activeDay.returnOnly && <Badge tone="bad">仅退货</Badge>}
            <button
              type="button"
              className="icon-btn"
              aria-label="下一天"
              disabled={activeIndex >= days.length - 1}
              onClick={() => {
                const next = Math.min(days.length - 1, activeIndex + 1)
                setSelectedIndex(next)
                setHoveredIndex(null)
              }}
            >
              <ChevronRight size={16} />
            </button>
          </div>
          <span className="sa-detail-pos">
            第 {activeIndex + 1} / {days.length} 天
          </span>
        </div>

        <div className="sa-detail-grid">
          <div className="sa-metric">
            <span>净销售额</span>
            <b className={big(activeDay.amount).lt(0) ? 'bad-text' : ''}>
              {money(activeDay.amount)}
            </b>
          </div>
          <div className="sa-metric">
            <span>其中退货</span>
            <b className={big(activeDay.returned).gt(0) ? 'bad-text' : ''}>
              {money(activeDay.returned)}
            </b>
          </div>
          <div className="sa-metric">
            <span>单数 / 数量</span>
            <b>
              {activeDay.docs} 张 / {qty(activeDay.qty)}
            </b>
          </div>
          {hasCost && (
            <>
              <div className="sa-metric">
                <span>成本</span>
                <b>{money(activeDay.cost)}</b>
                {activeDay.expense !== undefined && <small>其中单据支出 {money(activeDay.expense)}</small>}
              </div>
              <div className="sa-metric">
                <span>毛利</span>
                <b className={big(activeDay.profit).lt(0) ? 'bad-text' : 'ok-text'}>
                  {money(activeDay.profit)}
                </b>
              </div>
              <div className="sa-metric">
                <span>毛利率</span>
                <b>{activeDay.margin ?? '—'}</b>
              </div>
            </>
          )}
        </div>
      </div>

      <div className="sa-foot">
        <span>只显示有交易的日期。净销售额已扣除退货，红柱表示退货金额。</span>
        <button type="button" className="link" onClick={onSwitchToTable}>
          查看按天表格
        </button>
      </div>
    </section>
  )
}
