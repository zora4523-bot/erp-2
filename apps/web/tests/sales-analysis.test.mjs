import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildSalesAnalysisQueryKey,
  buildSalesDayQueryParams,
  calcMarginPercent,
  computeChartLayout,
  fetchAllSalesDays,
  normalizeSalesDay,
  sumDailyPoints,
} from '../src/features/sales-analysis/model.ts'

test('一笔销售样例：净销售额 24.00、退货 12.00、成本 14.00、毛利 10.00、毛利率 41.7%', async () => {
  const calls = []
  const series = await fetchAllSalesDays(
    async (page, size) => {
      calls.push({ page, size })
      return {
        page,
        size,
        group: 'day',
        count: 1,
        qty: '2',
        amount: '24.00',
        returned: '12.00',
        cost: '14.00',
        profit: '10.00',
        rows: [
          {
            key: '2026-12-21',
            name: '2026-12-21',
            spec: '',
            unit: '',
            docs: 1,
            qty: '2',
            amount: '24.00',
            returned: '12.00',
            cost: '14.00',
            profit: '10.00',
          },
        ],
      }
    },
    true,
  )

  assert.deepEqual(calls, [{ page: 1, size: 500 }])
  assert.equal(series.hasCost, true)
  assert.equal(series.pagesFetched, 1)
  assert.equal(series.days.length, 1)

  const day = series.days[0]
  assert.equal(day.date, '2026-12-21')
  assert.equal(day.docs, 1)
  assert.equal(day.qty, '2')
  assert.equal(day.amount, '24.00')
  assert.equal(day.returned, '12.00')
  assert.equal(day.cost, '14.00')
  assert.equal(day.profit, '10.00')
  assert.equal(day.margin, '41.7%')
  assert.equal(day.returnOnly, false)

  assert.equal(series.totals.amount, '24.00')
  assert.equal(series.totals.returned, '12.00')
  assert.equal(series.totals.cost, '14.00')
  assert.equal(series.totals.profit, '10.00')
  assert.equal(series.totals.margin, '41.7%')
  assert.equal('expense' in series.totals, false)
  assert.equal('expense' in day, false)

  const summed = sumDailyPoints(series.days, true)
  assert.equal(summed.amount, '24.00')
  assert.equal(summed.returned, '12.00')
  assert.equal(summed.cost, '14.00')
  assert.equal(summed.profit, '10.00')

  const layout = computeChartLayout(series.days, {
    width: 720,
    height: 260,
    hasCost: true,
    visible: { amount: true, profit: true, returned: true },
  })
  assert.equal(layout.points.length, 1)
  assert.ok(Number.isFinite(layout.points[0].x))
  assert.ok(Number.isFinite(layout.points[0].amountY))
  assert.ok(layout.points[0].profitY !== null && Number.isFinite(layout.points[0].profitY))
  assert.ok(layout.points[0].amountY < layout.points[0].profitY)
  assert.ok(layout.ticks.includes(0))
})

test('受限员工无成本权限：不显示成本、毛利及毛利率，未返回字段绝不补零', async () => {
  const series = await fetchAllSalesDays(
    async (page, size) => ({
      page,
      size,
      group: 'day',
      count: 2,
      qty: '5',
      amount: '60.00',
      returned: '12.00',
      rows: [
        {
          key: '2026-12-21',
          name: '2026-12-21',
          docs: 1,
          qty: '2',
          amount: '24.00',
          returned: '12.00',
        },
        {
          key: '2026-12-20',
          name: '2026-12-20',
          docs: 1,
          qty: '3',
          amount: '36.00',
          returned: '0',
        },
      ],
    }),
    false,
  )

  assert.equal(series.hasCost, false)
  assert.equal(series.totals.cost, undefined)
  assert.equal(series.totals.profit, undefined)
  assert.equal(series.totals.margin, undefined)
  for (const d of series.days) {
    assert.equal(d.cost, undefined)
    assert.equal(d.profit, undefined)
    assert.equal(d.margin, undefined)
  }

  // 即使客户端标志误传为 true，若接口未返回成本或毛利，也不补零
  const serverStripped = await fetchAllSalesDays(
    async (page, size) => ({
      page,
      size,
      group: 'day',
      count: 1,
      qty: '2',
      amount: '24.00',
      returned: '0',
      rows: [{ key: '2026-12-21', name: '2026-12-21', docs: 1, qty: '2', amount: '24.00', returned: '0' }],
    }),
    true,
  )
  assert.equal(serverStripped.hasCost, false)
  assert.equal(serverStripped.totals.cost, undefined)
  assert.equal(serverStripped.totals.profit, undefined)
  assert.equal(serverStripped.days[0].cost, undefined)
  assert.equal(serverStripped.days[0].profit, undefined)

  // 图表布局在无成本权限时不生成毛利曲线坐标
  const layout = computeChartLayout(series.days, {
    width: 640,
    height: 260,
    hasCost: false,
    visible: { amount: true, profit: true, returned: true },
  })
  assert.equal(layout.profitPath, '')
  for (const pt of layout.points) {
    assert.equal(pt.profitY, null)
  }

  // 请求参数始终为 group=day 且不附带 sort=profit
  const params = buildSalesDayQueryParams(
    {
      since: '2026-12-01',
      until: '2026-12-21',
      q: '可乐',
      party: '8',
      warehouse: '2',
      category: '3',
    },
    1,
    50,
  )
  assert.equal(params.group, 'day')
  assert.equal(params.since, '2026-12-01')
  assert.equal(params.until, '2026-12-21')
  assert.equal(params.q, '可乐')
  assert.equal(params.party, '8')
  assert.equal(params.warehouse, '2')
  assert.equal(params.category, '3')
  assert.equal('sort' in params, false)
})

test('空日期段：正常返回空序列，图表几何无 NaN/Infinity', async () => {
  const series = await fetchAllSalesDays(
    async (page, size) => ({
      page,
      size,
      group: 'day',
      count: 0,
      qty: '0',
      amount: '0',
      returned: '0',
      cost: '0',
      profit: '0',
      rows: [],
    }),
    true,
  )

  assert.equal(series.days.length, 0)
  assert.equal(series.totals.count, 0)
  assert.equal(series.totals.amount, '0')
  assert.equal(series.pagesFetched, 1)

  const layout = computeChartLayout(series.days, {
    width: 640,
    height: 260,
    hasCost: true,
    visible: { amount: true, profit: true, returned: true },
  })
  assert.equal(layout.points.length, 0)
  assert.equal(layout.amountPath, '')
  assert.equal(layout.profitPath, '')
  assert.equal(layout.returnBars.length, 0)
})

test('只有退货的一天：净销售额与毛利为负、退货额为正、0 轴可见且毛利率为空', async () => {
  const series = await fetchAllSalesDays(
    async (page, size) => ({
      page,
      size,
      group: 'day',
      count: 2,
      qty: '1',
      amount: '12.00',
      returned: '24.00',
      cost: '7.00',
      profit: '5.00',
      rows: [
        {
          key: '2026-12-21',
          name: '2026-12-21',
          docs: 0,
          qty: '-2',
          amount: '-24.00',
          returned: '24.00',
          cost: '-14.00',
          profit: '-10.00',
        },
        {
          key: '2026-12-20',
          name: '2026-12-20',
          docs: 1,
          qty: '3',
          amount: '36.00',
          returned: '0.00',
          cost: '21.00',
          profit: '15.00',
        },
      ],
    }),
    true,
  )

  assert.deepEqual(
    series.days.map((d) => d.date),
    ['2026-12-20', '2026-12-21'],
  )

  const returnDay = series.days[1]
  assert.equal(returnDay.returnOnly, true)
  assert.equal(returnDay.docs, 0)
  assert.equal(returnDay.qty, '-2')
  assert.equal(returnDay.amount, '-24.00')
  assert.equal(returnDay.returned, '24.00')
  assert.equal(returnDay.cost, '-14.00')
  assert.equal(returnDay.profit, '-10.00')
  assert.equal(returnDay.margin, null)
  assert.equal(calcMarginPercent('-24.00', '-10.00'), null)
  assert.equal(calcMarginPercent('0.00', '0.00'), null)

  const summed = sumDailyPoints(series.days, true)
  assert.equal(summed.amount, '12.00')
  assert.equal(summed.returned, '24.00')
  assert.equal(summed.cost, '7.00')
  assert.equal(summed.profit, '5.00')

  const layout = computeChartLayout(series.days, {
    width: 640,
    height: 260,
    hasCost: true,
    visible: { amount: true, profit: true, returned: true },
  })
  assert.ok(layout.min < 0)
  assert.ok(layout.max > 0)
  assert.ok(layout.ticks.includes(0))

  const negPoint = layout.points[1]
  assert.ok(negPoint.amountY > layout.zeroY, '负净销售额应落在 0 基准线下方')
  assert.ok(negPoint.profitY !== null && negPoint.profitY > layout.zeroY, '负毛利应落在 0 基准线下方')
  assert.equal(layout.returnBars.length, 1)
  assert.ok(layout.returnBars[0].y < layout.zeroY, '退货柱应在 0 基准线上方')
})

test('跨页取齐与升序排序：多页倒序接口数据按日期升序合并，逐日值与合计一致', async () => {
  // 构造 125 个日期（跨 3 页，每页 50 条），模拟后端 ORDER BY key DESC 返回
  const start = new Date(Date.UTC(2026, 0, 1))
  const ascRows = []
  let sumQty = 0
  let sumAmountCents = 0
  let sumReturnedCents = 0
  let sumCostCents = 0
  let sumProfitCents = 0

  for (let i = 0; i < 125; i++) {
    const dt = new Date(start.getTime() + i * 86400000)
    const date = dt.toISOString().slice(0, 10)
    const isReturnOnly = i % 15 === 14
    const qtyVal = isReturnOnly ? -1 : 2 + (i % 4)
    const returnedCents = isReturnOnly ? 1200 : i % 5 === 0 ? 500 : 0
    const amountCents = isReturnOnly ? -1200 : qtyVal * 1200 - returnedCents
    const costCents = isReturnOnly ? -700 : qtyVal * 700 - (returnedCents ? 300 : 0)
    const profitCents = amountCents - costCents

    sumQty += qtyVal
    sumAmountCents += amountCents
    sumReturnedCents += returnedCents
    sumCostCents += costCents
    sumProfitCents += profitCents

    ascRows.push({
      key: date,
      name: date,
      docs: isReturnOnly ? 0 : 1,
      qty: String(qtyVal),
      amount: (amountCents / 100).toFixed(2),
      returned: (returnedCents / 100).toFixed(2),
      cost: (costCents / 100).toFixed(2),
      profit: (profitCents / 100).toFixed(2),
    })
  }

  const descRows = [...ascRows].reverse()
  const totalSummary = {
    count: descRows.length,
    qty: String(sumQty),
    amount: (sumAmountCents / 100).toFixed(2),
    returned: (sumReturnedCents / 100).toFixed(2),
    cost: (sumCostCents / 100).toFixed(2),
    profit: (sumProfitCents / 100).toFixed(2),
  }

  const requestedPages = []
  const series = await fetchAllSalesDays(
    async (page, size) => {
      requestedPages.push({ page, size })
      const offset = (page - 1) * size
      return {
        page,
        size,
        group: 'day',
        ...totalSummary,
        rows: descRows.slice(offset, offset + size),
      }
    },
    true,
    { pageSize: 50 },
  )

  assert.deepEqual(requestedPages, [
    { page: 1, size: 50 },
    { page: 2, size: 50 },
    { page: 3, size: 50 },
  ])
  assert.equal(series.pagesFetched, 3)
  assert.equal(series.days.length, 125)
  assert.equal(series.days[0].date, ascRows[0].key)
  assert.equal(series.days[124].date, ascRows[124].key)

  // 逐日值与原表（升序对齐）完全相同
  for (let i = 0; i < ascRows.length; i++) {
    assert.equal(series.days[i].date, ascRows[i].key)
    assert.equal(series.days[i].amount, ascRows[i].amount)
    assert.equal(series.days[i].returned, ascRows[i].returned)
    assert.equal(series.days[i].cost, ascRows[i].cost)
    assert.equal(series.days[i].profit, ascRows[i].profit)
  }

  // 合计与接口一致
  const summed = sumDailyPoints(series.days, true)
  assert.equal(summed.amount, series.totals.amount)
  assert.equal(summed.returned, series.totals.returned)
  assert.equal(summed.cost, series.totals.cost)
  assert.equal(summed.profit, series.totals.profit)
  assert.equal(summed.qty, series.totals.qty)

  // 电脑和手机宽度下横轴标签均合理稀疏且不越界
  const desktop = computeChartLayout(series.days, {
    width: 960,
    height: 280,
    hasCost: true,
    visible: { amount: true, profit: true, returned: true },
    narrow: false,
  })
  const mobile = computeChartLayout(series.days, {
    width: 340,
    height: 220,
    hasCost: true,
    visible: { amount: true, profit: true, returned: true },
    narrow: true,
  })
  assert.equal(desktop.points.length, 125)
  assert.equal(mobile.points.length, 125)
  assert.ok(desktop.xLabelIndices.length >= 2 && desktop.xLabelIndices.length <= 16)
  assert.ok(mobile.xLabelIndices.length >= 2 && mobile.xLabelIndices.length <= 7)
  assert.equal(desktop.xLabelIndices[0], 0)
  assert.equal(desktop.xLabelIndices[desktop.xLabelIndices.length - 1], 124)
  assert.equal(mobile.xLabelIndices[0], 0)
  assert.equal(mobile.xLabelIndices[mobile.xLabelIndices.length - 1], 124)
})

test('跨页并发插入导致重复日期时自动去重，并支持 AbortSignal 中断', async () => {
  const controller = new AbortController()
  let calls = 0

  await assert.rejects(
    () =>
      fetchAllSalesDays(
        async (page, size) => {
          calls++
          if (page === 1) controller.abort()
          return {
            page,
            size,
            group: 'day',
            count: 100,
            qty: '10',
            amount: '100.00',
            returned: '0.00',
            rows: [{ key: '2026-12-21', name: '2026-12-21', docs: 1, qty: '1', amount: '10.00', returned: '0.00' }],
          }
        },
        false,
        { pageSize: 1, signal: controller.signal },
      ),
    (err) => err instanceof Error && err.name === 'AbortError',
  )
  assert.equal(calls, 1)

  const deduped = await fetchAllSalesDays(
    async (page, size) => {
      if (page === 1) {
        return {
          page: 1,
          size,
          group: 'day',
          count: 3,
          qty: '3',
          amount: '30.00',
          returned: '0.00',
          rows: [
            { key: '2026-12-21', name: '2026-12-21', docs: 1, qty: '1', amount: '10.00', returned: '0.00' },
            { key: '2026-12-20', name: '2026-12-20', docs: 1, qty: '1', amount: '10.00', returned: '0.00' },
          ],
        }
      }
      return {
        page: 2,
        size,
        group: 'day',
        count: 3,
        qty: '3',
        amount: '30.00',
        returned: '0.00',
        rows: [
          { key: '2026-12-20', name: '2026-12-20', docs: 1, qty: '1', amount: '10.00', returned: '0.00' },
          { key: '2026-12-19', name: '2026-12-19', docs: 1, qty: '1', amount: '10.00', returned: '0.00' },
        ],
      }
    },
    false,
    { pageSize: 2 },
  )
  assert.deepEqual(
    deduped.days.map((d) => d.date),
    ['2026-12-19', '2026-12-20', '2026-12-21'],
  )
})

test('切换企业与权限变更：查询缓存键隔离，且单行标准化支持 key/name 兜底', () => {
  const filters = { since: '2026-12-01', until: '2026-12-21', q: '', party: '', warehouse: '', category: '' }
  const kCompany1 = buildSalesAnalysisQueryKey(101, true, filters)
  const kCompany2 = buildSalesAnalysisQueryKey(202, true, filters)
  const kNoCost = buildSalesAnalysisQueryKey(101, false, filters)
  const kFiltered = buildSalesAnalysisQueryKey(101, true, { ...filters, warehouse: '5' })

  assert.notDeepEqual(kCompany1, kCompany2)
  assert.notDeepEqual(kCompany1, kNoCost)
  assert.notDeepEqual(kCompany1, kFiltered)

  const point = normalizeSalesDay(
    { key: '2026-12-18', docs: 0, qty: '-1', amount: '-12.00', returned: '12.00' },
    true,
  )
  assert.equal(point.date, '2026-12-18')
  assert.equal(point.returnOnly, true)
  assert.equal(point.cost, undefined)
  assert.equal(point.profit, undefined)
  assert.equal(point.margin, undefined)
})

test('超过 200 页仍取齐区间，最后一页缺失时不画残缺的曲线', async () => {
  const fetch = async (page, size) => ({
    page, size, group: 'day', count: 201, qty: '201', amount: '201.00', returned: '0',
    rows: [{ name: new Date(Date.UTC(2025, 0, 202 - page)).toISOString().slice(0, 10),
             docs: 1, qty: '1', amount: '1', returned: '0' }],
  })
  const result = await fetchAllSalesDays(fetch, false, { pageSize: 1 })
  assert.equal(result.days.length, 201)
  assert.equal(result.days[0].date, '2025-01-01')
  await assert.rejects(fetchAllSalesDays(async (page, size) => {
    const batch = await fetch(page, size)
    if (page === 201) batch.rows = []
    return batch
  }, false, { pageSize: 1 }), /重试/)
})

test('分页过程中汇总变化时要求重试，成本字段不齐时隐藏整条毛利曲线', async () => {
  const fetch = async page => ({
    page, size: 1, count: 2, qty: '2', amount: '15.00', returned: '0', cost: '10', profit: '5',
    rows: [{ name: '2026-07-0' + (3 - page), docs: 1, qty: '1', returned: '0',
             ...(page === 1 ? {amount: '7', cost: '5', profit: '2'} : {amount: '8'}) }],
  })
  const result = await fetchAllSalesDays(fetch, true)
  assert.equal(result.hasCost, false)
  assert.equal(result.totals.profit, undefined)
  assert.ok(result.days.every(d => !('cost' in d) && !('margin' in d)))
  await assert.rejects(fetchAllSalesDays(async page => ({
    ...await fetch(page), amount: page === 1 ? '15' : '17',
  }), false), /重试/)
})

test('小额交易坐标刻度保持精确，分和角不会被舍为同一个标签', () => {
  const point = normalizeSalesDay({name:'2026-06-02',amount:'0.01',returned:'0'}, false)
  const layout = computeChartLayout([point], {
    width: 320, height: 200, hasCost: false, visible: {amount: true, profit: false, returned: true},
  })
  assert.equal(new Set(layout.ticks.map(v=>v.toFixed(2))).size,layout.ticks.length)
  assert.ok(layout.ticks.includes(0.01))
})

test('有分摊费用的企业显示原值，冲回为负，缺失或无权时不补零', async () => {
  const values = { amount: '30', qty: '2', returned: '0', cost: '20', profit: '10', expense: '1.05' }
  const day = { ...values, docs: 1, name: '2026-12-01' }
  const back = { name: '2026-12-02', docs: 0, amount: '-15', qty: '-1', returned: '15', cost: '-10', profit: '-5', expense: '-0.53' }
  const loader = async (page, size) => ({ page, size, count: 2, qty: '1', amount: '15', returned: '15', cost: '10', profit: '5',
    expense: '0.52', rows: [page === 1 ? back : day] })
  const result = await fetchAllSalesDays(loader, true, { pageSize: 1 })
  assert.equal(result.totals.expense, '0.52')
  assert.equal(result.days[1].expense, '-0.53')
  const blind = await fetchAllSalesDays(loader, false, { pageSize: 1 })
  assert(!('expense' in blind.totals))
  assert(!('expense' in blind.days[0]))
  back.expense = '-0.52'
  await assert.rejects(fetchAllSalesDays(loader, true, { pageSize: 1 }), /变化/)
  delete back.expense
  const incomplete = await fetchAllSalesDays(loader, true, { pageSize: 1 })
  assert(!('expense' in incomplete.totals))
  assert(incomplete.days.every(d => !('expense' in d)))
})
