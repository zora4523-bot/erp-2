import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildCopyPlan,
  createScanController,
  createSubmitGuard,
  linePts,
  mergeScannedProduct,
  resolveExactBarcode,
  shouldTriggerDraftShortcut,
} from '../src/features/exchange/model.ts'

const cola = {
  id: 101,
  name: '赠品可乐',
  spec: '500ml',
  code: '00018',
  barcode: '006900001',
  unit: '瓶',
  stock: '20',
  active: true,
  units: [{ name: '箱', factor: '12', barcode: '007900001' }],
}

const biscuit = {
  id: 102,
  name: '赠品饼干',
  spec: '100g',
  code: '00029',
  barcode: '006900002',
  unit: '袋',
  stock: '15',
  active: true,
  units: [],
}

const disabledItem = {
  id: 103,
  name: '停用杯子',
  spec: '白',
  code: '00030',
  barcode: '006900003',
  unit: '个',
  stock: '0',
  active: false,
  units: [],
}

function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

test('条码精确匹配：仅基本单位启用商品命中，拒绝大单位条码、编号冒充、停用商品与前导零丢失', () => {
  // 基本单位条码精确匹配（保留前导零）
  const hit = resolveExactBarcode([cola, biscuit], ' 006900001 ')
  assert.equal(hit.ok, true)
  assert.equal(hit.product.id, 101)
  assert.equal(hit.product.unit, '瓶')

  // 前导零不一致不能匹配
  const noLeadingZero = resolveExactBarcode([cola], '6900001')
  assert.equal(noLeadingZero.ok, false)
  assert.equal(noLeadingZero.reason, 'not_found')

  // 仅命中商品编号 code 不能当成条码精确匹配
  const codeOnly = resolveExactBarcode([cola], '00018')
  assert.equal(codeOnly.ok, false)
  assert.equal(codeOnly.reason, 'not_found')

  // 大单位条码必须明确提示仅支持基本单位，不猜单位也不换算
  const aux = resolveExactBarcode([cola], '007900001')
  assert.equal(aux.ok, false)
  assert.equal(aux.reason, 'non_base_unit')
  assert.match(aux.message, /大单位（箱）/)
  assert.match(aux.message, /基本单位（瓶）/)

  // 停用商品条码不可加入
  const off = resolveExactBarcode([disabledItem], '006900003')
  assert.equal(off.ok, false)
  assert.equal(off.reason, 'not_found')
})

test('一个条码对应几种在用的商品时不挑，大单位条码也算在内', () => {
  const box = { ...biscuit, id: 900, name: '礼盒', barcode: '', units: [{ name: '箱', factor: '12', barcode: cola.barcode }] }
  for (const rows of [[cola, box], [box, cola], [box, { ...box, id: 901, name: '礼盒二' }]]) {
    assert.equal(resolveExactBarcode(rows, cola.barcode).reason, 'ambiguous')
  }
  // 只剩一种在用就认它；它是大单位条码，仍按“只能用基本单位”拒绝
  assert.equal(resolveExactBarcode([cola, { ...box, active: false }], cola.barcode).product.id, cola.id)
  assert.equal(resolveExactBarcode([{ ...cola, active: false }, box], cola.barcode).reason, 'non_base_unit')
})

test('同码连续扫不掉单且不猜测积分，已填积分在累加数量时保留', () => {
  let lines = []
  let seq = 0
  const nextUid = () => `u${++seq}`

  let r = mergeScannedProduct(lines, cola, nextUid)
  assert.equal(r.merged, false)
  lines = r.lines
  assert.equal(lines.length, 1)
  assert.equal(lines[0].unit, '瓶')
  assert.equal(lines[0].qty, '1')
  assert.equal(lines[0].unit_points, '') // 绝不猜测积分

  // 人工填上每单位积分 15 后，再连扫 2 次，数量变为 3 且保留积分 15
  lines[0] = { ...lines[0], unit_points: '15' }
  r = mergeScannedProduct(lines, cola, nextUid)
  assert.equal(r.merged, true)
  lines = r.lines
  r = mergeScannedProduct(lines, cola, nextUid)
  assert.equal(r.merged, true)
  lines = r.lines
  assert.equal(lines.length, 1)
  assert.equal(lines[0].qty, '3')
  assert.equal(lines[0].unit_points, '15')
  assert.equal(linePts(lines[0]).toString(), '45')
})

test('顺序扫码队列：未查完保持 scanning，同码连续异步扫不掉单，切换客户或仓库时旧扫码彻底丢弃不串单', async () => {
  const pendingLog = []
  const ctrl = createScanController((n) => pendingLog.push(n))
  let lines = []
  let seq = 0
  const nextUid = () => `s${++seq}`

  // 场景 A：同码连扫两次，第二次很快返回，队列仍按顺序逐个 apply，不掉单
  const d1 = deferred()
  const d2 = deferred()
  const p1 = ctrl.enqueue(
    () => d1.promise,
    (prod) => { lines = mergeScannedProduct(lines, prod, nextUid).lines },
  )
  const p2 = ctrl.enqueue(
    () => d2.promise,
    (prod) => { lines = mergeScannedProduct(lines, prod, nextUid).lines },
  )
  assert.equal(ctrl.isScanning(), true)
  assert.equal(ctrl.pending(), 2)

  d2.resolve(cola)
  d1.resolve(cola)
  assert.deepEqual(await Promise.all([p1, p2]), [true, true])
  assert.equal(ctrl.isScanning(), false)
  assert.equal(lines.length, 1)
  assert.equal(lines[0].qty, '2')

  // 场景 B：扫了旧条码还没返回、后面又排了一个旧条码，此时切换仓库或客户（invalidate）
  const stale1 = deferred()
  let stale2LookupCalled = false
  let staleErrorCalled = false
  const sp1 = ctrl.enqueue(
    () => stale1.promise,
    (prod) => { lines = mergeScannedProduct(lines, prod, nextUid).lines },
    () => { staleErrorCalled = true },
  )
  const sp2 = ctrl.enqueue(
    async () => {
      stale2LookupCalled = true
      return biscuit
    },
    (prod) => { lines = mergeScannedProduct(lines, prod, nextUid).lines },
  )
  assert.equal(ctrl.isScanning(), true)

  // 切换客户或仓库 -> invalidate()
  ctrl.invalidate()
  assert.equal(ctrl.isScanning(), false)

  // 新上下文立刻扫码饼干，不受旧扫码阻塞
  const fresh = deferred()
  const fp = ctrl.enqueue(
    () => fresh.promise,
    (prod) => { lines = mergeScannedProduct(lines, prod, nextUid).lines },
  )
  assert.equal(ctrl.isScanning(), true)

  // 旧请求晚到（甚至报错）不得串单、不得改 pending、不得触发报错提示
  stale1.resolve(cola)
  assert.deepEqual(await Promise.all([sp1, sp2]), [false, false])
  assert.equal(stale2LookupCalled, false)
  assert.equal(staleErrorCalled, false)
  assert.equal(ctrl.isScanning(), true) // 新上下文的 fresh 仍在查询中

  fresh.resolve(biscuit)
  assert.equal(await fp, true)
  assert.equal(ctrl.isScanning(), false)
  // 旧上下文的 cola 没有多加，只有原来的 2 瓶 + 新上下文的 1 袋饼干
  assert.deepEqual(
    lines.map((l) => [l.product, l.qty]),
    [[101, '2'], [102, '1']],
  )
})

test('从历史兑换单复制明细：提示作废单、跳过停用商品、按新单重算积分与余额/权限提示', () => {
  const homes = [
    { id: 1, name: '主仓库', active: true, is_default: true },
    { id: 2, name: '分仓', active: true, is_default: false },
  ]
  const source = {
    id: 88,
    no: 'QC261221-008',
    status: 'void',
    party: 501,
    party_name: '张三',
    party_active: true,
    warehouse: 9, // 原仓库已不在当前可用授权仓库中
    warehouse_name: '旧三仓',
    available_points: '25.00',
    doc_points: '50.00',
    actual_points: '45.00',
    paid_points: '40.00',
    lines: [
      { n: 1, product: 101, code: '00018', name: '赠品可乐', unit: '瓶', qty: '2', unit_points: '15', points: '30', note: '活动赠' },
      { n: 2, product: 103, code: '00030', product_active: false, name: '停用杯子', unit: '个', qty: '1', unit_points: '20', points: '20', note: '' },
    ],
  }

  const plan = buildCopyPlan({
    source,
    liveProducts: { 101: cola, 103: disabledItem },
    allowedWarehouses: homes,
    canDiscount: false,
    makeUid: () => 'c1',
    nonce: 'n1',
  })

  assert.equal(plan.ok, true)
  assert.equal(plan.isVoidSource, true)
  assert.equal(plan.skippedInactive.length, 1)
  assert.equal(plan.skippedInactive[0].name, '停用杯子')
  assert.equal(plan.warehouseChanged, true)
  assert.equal(plan.sourceHadDiscount, true)
  assert.equal(plan.insufficientPoints, true)
  assert.equal(plan.copiedDocPoints, '30.00')
  assert.equal(plan.shortfallPoints, '5.00')
  assert.equal(plan.seed.warehouseId, 1) // 切回默认可用仓
  assert.equal(plan.seed.lines.length, 1)
  assert.equal(plan.seed.lines[0].product, 101)
  assert.equal(plan.seed.lines[0].qty, '2')
  assert.equal(plan.seed.lines[0].unit_points, '15')
  assert.equal(plan.seed.lines[0].note, '活动赠')
  assert.ok(plan.warnings.some((w) => w.includes('已作废')))
  assert.ok(plan.warnings.some((w) => w.includes('停用杯子')))
  assert.ok(plan.warnings.some((w) => w.includes('无改价权限')))
  assert.ok(plan.warnings.some((w) => w.includes('还差 5.00')))

  // 全部商品已停用时阻止复制，不开空单
  const allOff = buildCopyPlan({
    source: { ...source, lines: [source.lines[1]] },
    liveProducts: { 103: disabledItem },
    allowedWarehouses: homes,
    canDiscount: true,
  })
  assert.equal(allOff.ok, false)
  assert.equal(allOff.seed, null)
  assert.match(allOff.error, /停用杯子/)

  // 停用客户不自动带入客户，提示重新选择
  const offParty = buildCopyPlan({
    source: { ...source, status: 'done', party_active: false, available_points: null, warehouse: 2, lines: [source.lines[0]] },
    liveProducts: { 101: cola },
    allowedWarehouses: homes,
    canDiscount: true,
  })
  assert.equal(offParty.ok, true)
  assert.equal(offParty.partyUnavailable, true)
  assert.equal(offParty.seed.party, null)
  assert.equal(offParty.seed.warehouseId, 2)
  assert.ok(offParty.warnings.some((w) => w.includes('重新选择客户')))
})

test('Ctrl+Q 仅在新建表单顶层触发存草稿，扫码中阻断，拒绝双提交', () => {
  const baseKey = { key: 'q', code: 'KeyQ', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false }
  const openState = { isCreateFormOpen: true, isTopModal: true, isBusy: false, isScanning: false, hasSubmitted: false }

  assert.equal(shouldTriggerDraftShortcut(baseKey, openState), 'trigger')
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, key: 'Q' }, openState), 'trigger')

  // 列表页/详情页（非新建表单）或上方有确认框时，绝不触发
  assert.equal(shouldTriggerDraftShortcut(baseKey, { ...openState, isCreateFormOpen: false }), 'ignore')
  assert.equal(shouldTriggerDraftShortcut(baseKey, { ...openState, isTopModal: false }), 'ignore')

  // 非纯 Ctrl+Q、连发 repeat、输入法合成中均忽略
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, metaKey: true }, openState), 'ignore')
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, shiftKey: true }, openState), 'ignore')
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, altKey: true }, openState), 'ignore')
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, repeat: true }, openState), 'ignore')
  assert.equal(shouldTriggerDraftShortcut({ ...baseKey, isComposing: true }, openState), 'ignore')

  // 扫码未查完时阻断提交
  assert.equal(shouldTriggerDraftShortcut(baseKey, { ...openState, isScanning: true }), 'block_scanning')

  // 提交中或已提交完成时拒绝双提交
  assert.equal(shouldTriggerDraftShortcut(baseKey, { ...openState, isBusy: true }), 'ignore')
  assert.equal(shouldTriggerDraftShortcut(baseKey, { ...openState, hasSubmitted: true }), 'ignore')

  // 双提交防护锁：并发进不来；失败可重试；成功后永久锁死直到关闭表单
  const guard = createSubmitGuard()
  assert.equal(guard.tryEnter(), true)
  assert.equal(guard.tryEnter(), false)
  guard.markFailed()
  assert.equal(guard.tryEnter(), true)
  guard.markSucceeded()
  assert.equal(guard.tryEnter(), false)
  assert.equal(guard.hasSucceeded(), true)
})
