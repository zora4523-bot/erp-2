import assert from 'node:assert/strict'
import test from 'node:test'

import {
  applyBlockReason,
  buildExchangePreviewParams,
  clampRemaining,
  computePointsSummary,
  createPreviewGuard,
  findBatchIssues,
  findExistingDuplicates,
  hasManualPointOverride,
  hasValidContext,
  MAX_EXCHANGE_IMPORT_BYTES,
  MAX_EXCHANGE_IMPORT_LINES,
  mergeImportedLines,
  sameImportContext,
  validateImportFile,
} from '../src/features/exchange/import-model.ts'

const rowCola = {
  row: 2,
  product: {
    id: 101,
    code: '00018',
    barcode: '006900001',
    name: '赠品可乐',
    spec: '500ml',
    unit: '瓶',
    stock: '20',
    active: true,
  },
  unit: '瓶',
  qty: '2.5',
  unit_points: '12.3456',
  points: '30.86',
  note: '前导零测试',
}

const rowBiscuit = {
  row: 3,
  product: {
    id: 102,
    code: '00029',
    barcode: '006900002',
    name: '赠品饼干',
    spec: '100g',
    unit: '袋',
    stock: '15',
    active: true,
  },
  unit: '袋',
  qty: '3',
  unit_points: '10',
  points: '30',
  note: '',
}

const okPreview = (overrides = {}) => ({
  ok: true,
  party: 501,
  party_name: '会员张三',
  warehouse: 1,
  warehouse_name: '主仓库',
  available_points: '100',
  doc_points: '60.86',
  insufficient_points: false,
  shortfall_points: '0',
  total: 2,
  valid_count: 2,
  error_count: 0,
  limit: 500,
  rows: [rowCola, rowBiscuit],
  errors: [],
  ...overrides,
})

test('基础参数校验：必须先选已建档客户与仓库，校验文件类型体积与剩余行数上限', () => {
  assert.equal(hasValidContext({ partyId: null, warehouseId: 1 }), false)
  assert.equal(hasValidContext({ partyId: 0, warehouseId: 1 }), false)
  assert.equal(hasValidContext({ partyId: 501, warehouseId: 0 }), false)
  assert.equal(hasValidContext({ partyId: 501, warehouseId: 1 }), true)

  assert.equal(clampRemaining(500), 500)
  assert.equal(clampRemaining(520), MAX_EXCHANGE_IMPORT_LINES)
  assert.equal(clampRemaining(-5), 0)
  assert.equal(clampRemaining(Number.NaN), 0)

  assert.deepEqual(buildExchangePreviewParams({ partyId: 501, warehouseId: 2 }, 498.7), {
    party: 501,
    warehouse: 2,
    remaining: 498,
  })

  assert.match(validateImportFile({ name: 'empty.xlsx', size: 0 }), /空的/)
  assert.match(validateImportFile({ name: 'big.xlsx', size: MAX_EXCHANGE_IMPORT_BYTES + 1 }), /8 MB/)
  assert.match(validateImportFile({ name: 'bad.csv', size: 120 }), /\.xlsx/)
  assert.equal(validateImportFile({ name: 'ok.XLSX', size: 1024 }), null)
})

test('积分合计核对：精确四舍五入并合并已有行计算预计总积分与积分差额', () => {
  const existing = [
    { uid: 'e1', product: 201, name: '已有礼盒', spec: '', unit: '盒', stock: '5', qty: '1', unit_points: '50', note: '' },
  ]
  const sumOver = computePointsSummary(existing, [rowCola, rowBiscuit], '100')
  assert.equal(sumOver.existingDocPoints, '50.00')
  assert.equal(sumOver.importedDocPoints, '60.86')
  assert.equal(sumOver.projectedDocPoints, '110.86')
  assert.equal(sumOver.availablePoints, '100.00')
  assert.equal(sumOver.insufficientPoints, true)
  assert.equal(sumOver.shortfallPoints, '10.86')
  assert.equal(sumOver.remainingPoints, null)

  const sumOk = computePointsSummary([], [rowCola, rowBiscuit], '100')
  assert.equal(sumOk.projectedDocPoints, '60.86')
  assert.equal(sumOk.insufficientPoints, false)
  assert.equal(sumOk.shortfallPoints, '0.00')
  assert.equal(sumOk.remainingPoints, '39.14')

  const sumNoAvail = computePointsSummary([], [rowCola], null)
  assert.equal(sumNoAvail.availablePoints, null)
  assert.equal(sumNoAvail.insufficientPoints, false)
})

test('整批拒绝规则：客户仓库变化失效、已有行重复、非基本单位、非正数、超上限与手工实收/实际积分防静默沿用', () => {
  const ctx = { partyId: 501, warehouseId: 1 }
  const base = {
    disabled: false,
    busy: false,
    ctx,
    previewCtx: ctx,
    preview: okPreview(),
    uploadError: null,
    remaining: 500,
    existingLines: [],
    hasManualPoints: false,
    ackResetManualPoints: false,
  }

  // 正常核对通过可带入
  assert.equal(applyBlockReason(base), null)

  // 未选客户或仓库阻断
  assert.equal(applyBlockReason({ ...base, ctx: { partyId: null, warehouseId: 1 } }), 'missing_context')
  assert.equal(applyBlockReason({ ...base, ctx: { partyId: 501, warehouseId: 0 } }), 'missing_context')

  // 客户或仓库切换 -> 立即失效，要求重新预览
  assert.equal(sameImportContext(ctx, { partyId: 502, warehouseId: 1 }), false)
  assert.equal(applyBlockReason({ ...base, ctx: { partyId: 502, warehouseId: 1 } }), 'stale')
  assert.equal(applyBlockReason({ ...base, ctx: { partyId: 501, warehouseId: 2 } }), 'stale')
  assert.equal(applyBlockReason({ ...base, preview: okPreview({ party: 999 }) }), 'stale')

  // 与表单已有行重复 -> 整批阻断并列出精确行号
  const existing = [{ product: 101 }]
  const dups = findExistingDuplicates([rowCola, rowBiscuit], existing)
  assert.deepEqual(dups, [{ row: 2, productId: 101, name: '赠品可乐', code: '00018' }])
  assert.equal(applyBlockReason({ ...base, existingLines: existing }), 'existing_duplicate')

  // 超过剩余行数或服务端 limit -> 整批阻断
  assert.equal(applyBlockReason({ ...base, remaining: 1 }), 'over_limit')
  assert.equal(applyBlockReason({ ...base, preview: okPreview({ limit: 1 }) }), 'over_limit')

  // 批次内非基本单位、停用商品、非正数、重复商品均兜底阻断
  assert.equal(findBatchIssues([{ ...rowCola, unit: '箱' }]).length, 1)
  assert.equal(applyBlockReason({ ...base, preview: okPreview({ rows: [{ ...rowCola, unit: '箱' }] }) }), 'batch_invalid')
  assert.equal(findBatchIssues([{ ...rowCola, product: { ...rowCola.product, active: false } }]).length, 1)
  assert.equal(findBatchIssues([{ ...rowCola, qty: '0' }]).length, 1)
  assert.equal(findBatchIssues([{ ...rowCola, unit_points: '-5' }]).length, 1)
  assert.equal(findBatchIssues([rowCola, { ...rowCola, row: 4 }]).length, 1)

  // 存在手工填写的实际积分或实收积分：未显式确认清空前阻断，防止静默沿用
  assert.equal(hasManualPointOverride('', ''), false)
  assert.equal(hasManualPointOverride('45', ''), true)
  assert.equal(hasManualPointOverride('', '40'), true)
  assert.equal(applyBlockReason({ ...base, hasManualPoints: true, ackResetManualPoints: false }), 'manual_points_ack')
  assert.equal(applyBlockReason({ ...base, hasManualPoints: true, ackResetManualPoints: true }), null)
})

test('整批原子回填 mergeImportedLines：仅回填表单行，不修改原数组，任一冲突整批拒绝', () => {
  const existing = [
    { uid: 'old1', product: 201, name: '旧商品', spec: '', unit: '个', stock: '9', qty: '1', unit_points: '10', note: '' },
  ]
  let seq = 0
  const ok = mergeImportedLines(existing, [rowCola, rowBiscuit], () => `n${++seq}`)
  assert.equal(ok.ok, true)
  assert.equal(ok.addedCount, 2)
  assert.equal(ok.addedDocPoints, '60.86')
  assert.equal(ok.lines.length, 3)
  assert.equal(existing.length, 1) // 不原地修改
  assert.deepEqual(
    ok.lines.slice(1).map((l) => [l.uid, l.product, l.unit, l.qty, l.unit_points, l.note]),
    [
      ['n1', 101, '瓶', '2.5', '12.3456', '前导零测试'],
      ['n2', 102, '袋', '3', '10', ''],
    ],
  )

  // 与已有行重复 -> 整批拒绝，不带入非重复的 rowBiscuit
  const dupRes = mergeImportedLines(
    [{ uid: 'dup1', product: 101, name: '赠品可乐', spec: '', unit: '瓶', stock: '20', qty: '1', unit_points: '15', note: '' }],
    [rowCola, rowBiscuit],
  )
  assert.equal(dupRes.ok, false)
  assert.match(dupRes.error, /已经在当前兑换单中/)

  // 超过 500 行上限 -> 整批拒绝
  const full = Array.from({ length: 499 }, (_, i) => ({
    uid: `x${i}`,
    product: 1000 + i,
    name: `货${i}`,
    spec: '',
    unit: '个',
    stock: '1',
    qty: '1',
    unit_points: '1',
    note: '',
  }))
  const overRes = mergeImportedLines(full, [rowCola, rowBiscuit])
  assert.equal(overRes.ok, false)
  assert.match(overRes.error, /500/)

  // 非基本单位 -> 整批拒绝
  const unitRes = mergeImportedLines([], [{ ...rowCola, unit: '箱' }])
  assert.equal(unitRes.ok, false)
  assert.match(unitRes.error, /基本单位/)
})

test('前端并发代际与防重控制：旧请求晚到不得覆盖新预览，切换客户/仓库作废在途请求，双击确认只带入一次', async () => {
  const guard = createPreviewGuard()

  // 1) 发起慢请求 t1，紧接着发起快请求 t2：t1 晚到不得覆盖 t2
  const t1 = guard.begin()
  const t2 = guard.begin()
  assert.equal(guard.isCurrent(t1), false)
  assert.equal(guard.isCurrent(t2), true)

  // 2) 对当前预览 t2 双击确认带入：仅第一次放行，第二次拦截；若失败回滚后可重试
  assert.equal(guard.tryApply(t1), false) // 旧代际绝不可带入
  assert.equal(guard.tryApply(t2), true)
  assert.equal(guard.tryApply(t2), false)
  guard.rollbackApply(t2)
  assert.equal(guard.tryApply(t2), true)
  assert.equal(guard.tryApply(t2), false)

  // 3) 切换客户或仓库触发 invalidate()：此前在途的 t3 晚到被彻底丢弃且不可带入
  const t3 = guard.begin()
  assert.equal(guard.isCurrent(t3), true)
  guard.invalidate()
  assert.equal(guard.isCurrent(t3), false)
  assert.equal(guard.tryApply(t3), false)
})
