import Big from 'big.js'

export type SalesFilterParams = {
  since: string
  until: string
  q?: string
  party?: string
  warehouse?: string
  category?: string
  employee?: string
  store?: string
  salesman?: string
  brand?: string
  attribute?: string
  business?: string
  gift?: string
}

type Numeric = string | number | null | undefined
type Values = {
  qty: Numeric
  amount: Numeric
  returned: Numeric
  cost?: Numeric
  expense?: Numeric
  profit?: Numeric
}

type SalesDayRaw = Values & {
  name?: string
  key?: string
  docs: number
}
export type SalesPageResponse = Values & {
  rows: SalesDayRaw[]
  page: number
  size: number
  count: number
}

type Totals = {
  count: number
  qty: string
  amount: string
  returned: string
  cost?: string
  expense?: string
  profit?: string
  margin?: string | null
}

export type SalesDayPoint = Omit<Totals, 'count'> & {
  date: string
  docs: number
  returnOnly: boolean
}
export type SalesAnalysisSeries = {
  days: SalesDayPoint[]
  totals: Totals
  hasCost: boolean
  pagesFetched: number
  totalCount: number
}

export type SeriesVisibility = {
  amount: boolean
  profit: boolean
  returned: boolean
}

export type ChartPointGeometry = {
  index: number
  date: string
  x: number
  amountY: number
  profitY: number | null
  amountNum: number
  profitNum: number | null
  returnedNum: number
  hitLeft: number
  hitWidth: number
  returnOnly: boolean
}

export type ChartReturnBar = {
  index: number
  date: string
  x: number
  y: number
  width: number
  height: number
}

export type ChartLayout = {
  width: number
  height: number
  padLeft: number
  padRight: number
  padTop: number
  padBottom: number
  min: number
  max: number
  maxAbs: number
  zeroY: number
  ticks: number[]
  tickY: number[]
  points: ChartPointGeometry[]
  amountPath: string
  profitPath: string
  returnBars: ChartReturnBar[]
  xLabelIndices: number[]
  multiYear: boolean
}

const PAGE_SIZE = 500
const hasValue = (v: Numeric): v is string | number => v !== null && v !== undefined && v !== ''
const hasBoth = (v: Values) => hasValue(v.cost) && hasValue(v.profit)
const toBig = (v: Numeric) => new Big(hasValue(v) ? v : 0)

export function buildSalesDayQueryParams(filters: SalesFilterParams, page: number, size = PAGE_SIZE) {
  const { since, until, q, party, warehouse, category, employee, store, salesman, brand, attribute, business, gift } = filters
  return { group: 'day', since, until, q, party, warehouse, category, employee, store, salesman, brand, attribute, business, gift, page, size }
}

export function buildSalesAnalysisQueryKey(companyId: number, canSeeCost: boolean, filters: SalesFilterParams) {
  return ['/reports/sales', 'analysis-day', companyId, canSeeCost, filters] as const
}

export function calcMarginPercent(amount: string, profit?: string) {
  if (profit === undefined) return undefined
  const net = toBig(amount)
  return net.gt(0) ? toBig(profit).div(net).times(100).toFixed(1) + '%' : null
}

function amounts(raw: Values, showCost: boolean) {
  const values = { qty: String(raw.qty), amount: String(raw.amount), returned: String(raw.returned) }
  if (!showCost || !hasBoth(raw)) return values
  const cost = String(raw.cost), profit = String(raw.profit)
  return { ...values, cost, profit, ...(hasValue(raw.expense) ? { expense: String(raw.expense) } : {}), margin: calcMarginPercent(values.amount, profit) }
}

export function normalizeSalesDay(raw: SalesDayRaw, canSeeCost: boolean): SalesDayPoint {
  return {
    ...amounts(raw, canSeeCost),
    date: String(raw.name || raw.key || '').slice(0, 10),
    docs: raw.docs,
    returnOnly: raw.docs === 0 && toBig(raw.returned).gt(0),
  }
}

/** 各页均带整个期间的合计。日期未取齐或查询期间有新单时，不把部分数据画成完整曲线。 */
export async function fetchAllSalesDays(
  fetchPage: (page: number, size: number) => Promise<SalesPageResponse>,
  canSeeCost: boolean,
  { pageSize = PAGE_SIZE, signal }: { pageSize?: number; signal?: AbortSignal } = {},
): Promise<SalesAnalysisSeries> {
  const changed = () => new Error('销售数据有变化或未取齐，请重试')
  const read = async (page: number, size: number) => {
    signal?.throwIfAborted()
    const result = await fetchPage(page, size)
    signal?.throwIfAborted()
    if (!Array.isArray(result.rows) || result.page !== page || result.size <= 0) throw changed()
    return result
  }
  const first = await read(1, Math.min(PAGE_SIZE, Math.max(1, pageSize)))
  const { count, size } = first
  if (!Number.isSafeInteger(count) || count < 0 || !Number.isSafeInteger(size)) throw changed()
  const pagesFetched = Math.max(1, Math.ceil(count / size))
  const rows = [...first.rows]
  let hasCost = canSeeCost && hasBoth(first)
  let hasExpense = hasCost && hasValue(first.expense)
  for (let page = 2; page <= pagesFetched; page++) {
    const next = await read(page, size)
    if (next.count !== count || next.size !== size || !next.rows.length) throw changed()
    hasCost = hasCost && hasBoth(next)
    hasExpense = hasExpense && hasCost && hasValue(next.expense)
    if (hasExpense && !toBig(next.expense).eq(toBig(first.expense))) throw changed()
    for (const field of ['qty', 'amount', 'returned', 'cost', 'profit'] as const) {
      if ((field === 'cost' || field === 'profit') && !hasCost) continue
      if (!toBig(next[field]).eq(toBig(first[field]))) throw changed()
    }
    rows.push(...next.rows)
  }

  hasCost = hasCost && rows.every(hasBoth)
  hasExpense = hasExpense && hasCost && rows.every(row => hasValue(row.expense))
  const byDate = new Map<string, SalesDayPoint>()
  for (const row of rows) {
    const point = normalizeSalesDay(row, hasCost)
    if (!hasExpense) delete point.expense
    if (!point.date || !hasValue(row.amount) || !hasValue(row.qty) || !hasValue(row.returned)) throw changed()
    byDate.set(point.date, point)
  }
  if (byDate.size !== count) throw changed()
  const days = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date))
  const totals: Totals = { count, ...amounts(first, hasCost) }
  if (!hasExpense) delete totals.expense
  if (days.length) {
    const sum = sumDailyPoints(days, hasCost)
    if (hasExpense && !toBig(sum.expense).eq(toBig(totals.expense))) throw changed()
    for (const field of ['qty', 'amount', 'returned', 'cost', 'profit'] as const) {
      if (sum[field] !== undefined && !toBig(sum[field]).eq(toBig(totals[field]))) throw changed()
    }
  }
  return { days, totals, hasCost, pagesFetched, totalCount: count }
}

export function sumDailyPoints(days: SalesDayPoint[], hasCost: boolean) {
  const sum = (field: keyof Values) => days.reduce((acc, day) => acc.plus(toBig(day[field])), new Big(0))
  return {
    qty: sum('qty').toString(),
    amount: sum('amount').toFixed(2),
    returned: sum('returned').toFixed(2),
    ...(hasCost && days.length && days.every(d => hasValue(d.expense)) ? { expense: sum('expense').toFixed(2) } : {}),
    ...(hasCost && days.length && days.every(hasBoth)
      ? { cost: sum('cost').toFixed(2), profit: sum('profit').toFixed(2) }
      : {}),
  }
}

export function formatAxisTick(value: number, maxAbs: number): string {
  if (value === 0) return '0'
  if (maxAbs >= 10000) {
    return `${Number((value / 10000).toFixed(2))}万`
  }
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

export function formatAxisDate(date: string, multiYear: boolean): string {
  if (multiYear) return date.slice(2).replace(/-/g, '/')
  return date.slice(5).replace('-', '/')
}

function buildLinePath(coords: Array<{ x: number; y: number } | null>): string {
  let d = ''
  let open = false
  for (const pt of coords) {
    if (!pt) {
      open = false
      continue
    }
    const cmd = open ? 'L' : 'M'
    d += `${d ? ' ' : ''}${cmd}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
    open = true
  }
  return d
}

/**
 * 计算按天 SVG 折线图与退货柱的几何布局（支持单日、多日、负值、全零、桌面与手机宽度）。
 */
export function computeChartLayout(
  days: SalesDayPoint[],
  opts: {
    width: number
    height: number
    hasCost: boolean
    visible: SeriesVisibility
    narrow?: boolean
  },
): ChartLayout {
  const width = Math.max(240, Math.round(opts.width || 600))
  const height = Math.max(180, Math.round(opts.height || 260))
  const narrow = Boolean(opts.narrow)
  const padTop = 16
  const padBottom = 26
  const padLeft = narrow ? 48 : 58
  const padRight = narrow ? 12 : 18
  const plotWidth = Math.max(1, width - padLeft - padRight)
  const plotHeight = Math.max(1, height - padTop - padBottom)

  if (days.length === 0) {
    return {
      width,
      height,
      padLeft,
      padRight,
      padTop,
      padBottom,
      min: 0,
      max: 0,
      maxAbs: 0,
      zeroY: padTop + plotHeight,
      ticks: [0],
      tickY: [padTop + plotHeight],
      points: [],
      amountPath: '',
      profitPath: '',
      returnBars: [],
      xLabelIndices: [],
      multiYear: false,
    }
  }

  const showAmount = opts.visible.amount
  const showProfit = opts.hasCost && opts.visible.profit
  const showReturned = opts.visible.returned

  const candidates: number[] = [0]
  for (const d of days) {
    if (showAmount) candidates.push(Number(d.amount))
    if (showProfit && d.profit !== undefined) candidates.push(Number(d.profit))
    if (showReturned) candidates.push(Math.max(0, Number(d.returned)))
  }
  // 兜底：若所有系列被关闭或无有效数字，仍以净销售额定标
  if (candidates.length === 1) {
    for (const d of days) candidates.push(Number(d.amount))
  }

  const peak = candidates.reduce((a, b) => Math.max(a, b))
  const low = candidates.reduce((a, b) => Math.min(a, b))
  const rawSpan = peak - low

  let min: number
  let max: number
  let ticks: number[]

  if (rawSpan === 0) {
    min = 0
    max = 20
    ticks = [0, 5, 10, 15, 20]
  } else {
    const unit = 10 ** Math.floor(Math.log10(rawSpan))
    const step = Math.max(0.01,
      [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10]
        .map((m) => m * unit)
        .find((s) => rawSpan / s <= 4.5) ?? unit)
    min = Math.floor(low / step) * step
    max = Math.ceil(peak / step) * step
    if (max === min) max = min + step * 4
    const decimals = 2
    const clean = (v: number) => {
      const r = Number(v.toFixed(decimals))
      return Object.is(r, -0) ? 0 : r
    }
    ticks = []
    const count = Math.min(12, Math.round((max - min) / step))
    for (let i = 0; i <= count; i++) {
      ticks.push(clean(min + i * step))
    }
    if (!ticks.includes(0) && min <= 0 && max >= 0) {
      ticks.push(0)
      ticks.sort((a, b) => a - b)
    }
  }

  const maxAbs = Math.max(Math.abs(min), Math.abs(max))
  const toY = (v: number) => padTop + ((max - v) / (max - min)) * plotHeight
  const zeroY = toY(0)
  const tickY = ticks.map((v) => toY(v))

  const xs: number[] = []
  let barWidth: number
  if (days.length === 1) {
    xs.push(padLeft + plotWidth / 2)
    barWidth = Math.min(28, Math.max(12, plotWidth * 0.12))
  } else {
    const innerPad = Math.min(18, plotWidth / (days.length * 2))
    const usable = Math.max(1, plotWidth - innerPad * 2)
    const dx = usable / (days.length - 1)
    for (let i = 0; i < days.length; i++) {
      xs.push(padLeft + innerPad + dx * i)
    }
    barWidth = Math.min(18, Math.max(3, dx * 0.48))
  }

  const points: ChartPointGeometry[] = days.map((d, i) => {
    const x = xs[i]
    const amountNum = Number(d.amount)
    const profitNum = opts.hasCost && d.profit !== undefined ? Number(d.profit) : null
    const returnedNum = Math.max(0, Number(d.returned))
    const hitLeft = i === 0 ? padLeft : (xs[i - 1] + x) / 2
    const hitRight = i === days.length - 1 ? width - padRight : (x + xs[i + 1]) / 2
    return {
      index: i,
      date: d.date,
      x,
      amountY: toY(amountNum),
      profitY: profitNum !== null ? toY(profitNum) : null,
      amountNum,
      profitNum,
      returnedNum,
      hitLeft,
      hitWidth: hitRight - hitLeft,
      returnOnly: d.returnOnly,
    }
  })

  const amountPath =
    showAmount && points.length >= 2
      ? buildLinePath(points.map((p) => ({ x: p.x, y: p.amountY })))
      : ''

  const profitPath =
    showProfit && points.length >= 2
      ? buildLinePath(points.map((p) => (p.profitY !== null ? { x: p.x, y: p.profitY } : null)))
      : ''

  const returnBars: ChartReturnBar[] = []
  if (showReturned) {
    for (const p of points) {
      if (p.returnedNum > 0) {
        const topY = toY(p.returnedNum)
        const barH = Math.max(2, zeroY - topY)
        returnBars.push({
          index: p.index,
          date: p.date,
          x: p.x - barWidth / 2,
          y: zeroY - barH,
          width: barWidth,
          height: barH,
        })
      }
    }
  }

  const xLabelIndices: number[] = []
  if (days.length === 1) {
    xLabelIndices.push(0)
  } else {
    const minGapPx = narrow ? 70 : 84
    const maxLabels = Math.max(2, Math.floor(plotWidth / minGapPx) + 1)
    if (days.length <= maxLabels) {
      for (let i = 0; i < days.length; i++) xLabelIndices.push(i)
    } else {
      const stride = Math.ceil((days.length - 1) / (maxLabels - 1))
      for (let i = 0; i < days.length - 1; i += stride) {
        xLabelIndices.push(i)
      }
      const lastIdx = days.length - 1
      const prevIdx = xLabelIndices[xLabelIndices.length - 1]
      if (xs[lastIdx] - xs[prevIdx] < minGapPx * 0.72 && xLabelIndices.length > 1) {
        xLabelIndices[xLabelIndices.length - 1] = lastIdx
      } else if (prevIdx !== lastIdx) {
        xLabelIndices.push(lastIdx)
      }
    }
  }

  const multiYear = days[0].date.slice(0, 4) !== days[days.length - 1].date.slice(0, 4)

  return {
    width,
    height,
    padLeft,
    padRight,
    padTop,
    padBottom,
    min,
    max,
    maxAbs,
    zeroY,
    ticks,
    tickY,
    points,
    amountPath,
    profitPath,
    returnBars,
    xLabelIndices,
    multiYear,
  }
}
