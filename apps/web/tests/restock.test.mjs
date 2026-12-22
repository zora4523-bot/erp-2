import assert from 'node:assert/strict'
import test from 'node:test'

import {
  MAX_DRAFT_LINES,
  buildPricingScopeKey,
  buildProductsPriceParams,
  buildRestockDraftPayload,
  buildStockQueryParams,
  calcLineAmount,
  calcSuggestedQty,
  canEditRestockPrice,
  canLoadSuppliers,
  canUseRestock,
  chunkIds,
  createDraftSubmitter,
  createRequestGate,
  createRestockLine,
  getDraftTargetRoute,
  getPermittedWarehouses,
  matchesCondition,
  matchesStockState,
  pickInitialWarehouse,
  reconcileSelectionOnConditionChange,
  reconcileSelectionWithProducts,
  resetUntouchedSupplierPrices,
  resolveRestockPrice,
  summarizeRestockLines,
} from '../src/features/restock/model.ts'

const accessOf = ({ perms = ['stock.view', 'buy.edit', 'buy.view'], cost = true, warehouses = null } = {}) => ({
  cost,
  warehouses,
  can: (p) => perms.includes(p),
})

const warehouses = [
  { id: 1, name: '总仓', is_default: true, active: true },
  { id: 2, name: '分仓', is_default: false, active: true },
  { id: 3, name: '停用仓', is_default: false, active: false },
]

// ---------- 1. 建议补足差量 ----------

test('建议补货量：按库存下限补足差量，负库存兼顾补平与下限，非不足返回 0 且无浮点误差', () => {
  // 正常低于下限
  assert.equal(calcSuggestedQty({ qty: '3', low_stock: '10' }), '7')
  assert.equal(calcSuggestedQty({ qty: '0', low_stock: '10' }), '10')
  // 负库存且设置了下限：补足负库存并达到下限
  assert.equal(calcSuggestedQty({ qty: '-4', low_stock: '10' }), '14')
  // 仅负库存（未设置下限）：补平到 0
  assert.equal(calcSuggestedQty({ qty: '-4', low_stock: '0' }), '4')
  assert.equal(calcSuggestedQty({ qty: '-2.5', low_stock: '0' }), '2.5')
  // 小数精确运算（6 位小数，避免 IEEE754 误差）
  assert.equal(calcSuggestedQty({ qty: '0.1', low_stock: '0.3' }), '0.2')
  assert.equal(calcSuggestedQty({ qty: '-0.333333', low_stock: '1' }), '1.333333')
  // 达到或超过下限、或零库存无下限，均无需补货
  assert.equal(calcSuggestedQty({ qty: '10', low_stock: '10' }), '0')
  assert.equal(calcSuggestedQty({ qty: '15', low_stock: '10' }), '0')
  assert.equal(calcSuggestedQty({ qty: '0', low_stock: '0' }), '0')
  assert.equal(calcSuggestedQty({ qty: '5', low_stock: '0' }), '0')

  // 与 /stock 的不足/负数口径一致
  assert.equal(matchesStockState({ qty: '3', low_stock: '10' }, 'low'), true)
  assert.equal(matchesStockState({ qty: '3', low_stock: '10' }, 'minus'), false)
  assert.equal(matchesStockState({ qty: '-4', low_stock: '10' }, 'low'), true)
  assert.equal(matchesStockState({ qty: '-4', low_stock: '10' }, 'minus'), true)
  assert.equal(matchesStockState({ qty: '-4', low_stock: '0' }, 'low'), false)
  assert.equal(matchesStockState({ qty: '-4', low_stock: '0' }, 'minus'), true)
  assert.equal(matchesStockState({ qty: '10', low_stock: '10' }, 'low'), false)
})

// ---------- 2. 资格、权限与有权仓库 ----------

test('使用资格：无成本、无 stock.view、无 buy.edit 或无可用仓库范围均不显示，价格手填受成本与开进货单权限限制', () => {
  // 老板/采购员：具备成本、stock.view、buy.edit
  assert.equal(canUseRestock(accessOf()), true)
  assert.equal(canUseRestock(accessOf({ warehouses: [2] })), true)
  // 店长：有 buy.edit 与 stock.view，但无成本权限
  assert.equal(canUseRestock(accessOf({ cost: false })), false)
  // 财务：有成本与 stock.view，但无 buy.edit
  assert.equal(canUseRestock(accessOf({ perms: ['stock.view', 'buy.view', 'cash.view'] })), false)
  // 仅有 buy.edit 与成本，但无 stock.view
  assert.equal(canUseRestock(accessOf({ perms: ['buy.edit', 'buy.view'] })), false)
  // 显式空仓库白名单
  assert.equal(canUseRestock(accessOf({ warehouses: [] })), false)

  // 价格手填受权限及服务端未屏蔽限制
  assert.equal(canEditRestockPrice(accessOf(), true), true)
  assert.equal(canEditRestockPrice(accessOf({ cost: false }), true), false)
  assert.equal(canEditRestockPrice(accessOf({ perms: ['stock.view'] }), true), false)
  assert.equal(canEditRestockPrice(accessOf(), false), false)

  // 供应商列表查询权限与后端 /parties?kind=supplier 一致
  assert.equal(canLoadSuppliers(accessOf({ perms: ['stock.view', 'buy.edit', 'buy.view'] })), true)
  assert.equal(canLoadSuppliers(accessOf({ perms: ['stock.view', 'buy.edit', 'supplier.edit'] })), true)
  assert.equal(canLoadSuppliers(accessOf({ perms: ['stock.view', 'buy.edit', 'cash.view'] })), true)
  assert.equal(canLoadSuppliers(accessOf({ perms: ['stock.view', 'buy.edit'] })), false)
})

test('仓库选择：仅保留有权且在用仓库，越权或停用初始仓自动回退默认有权仓', () => {
  assert.deepEqual(
    getPermittedWarehouses(warehouses, null).map((w) => w.id),
    [1, 2],
  )
  assert.deepEqual(
    getPermittedWarehouses(warehouses, [2, 3]).map((w) => w.id),
    [2],
  )
  assert.equal(pickInitialWarehouse(warehouses, null, 2), 2)
  assert.equal(pickInitialWarehouse(warehouses, null, undefined), 1)
  // 传入无权仓库或停用仓库时，必须回退到有权在用仓
  assert.equal(pickInitialWarehouse(warehouses, [2], 1), 2)
  assert.equal(pickInitialWarehouse(warehouses, null, 3), 1)
  assert.equal(pickInitialWarehouse(warehouses, [3], 3), null)
})

// ---------- 3. 价格口径、基本单位、未填价与总额 ----------

test('价格口径与总额：按基本单位优先上次进价再参考进价，未填价不补假价，逐行四舍五入到分汇总', () => {
  const cola = {
    id: 10,
    unit: '瓶',
    buy_price: '3.20',
    last_price: { 瓶: '3.50', 箱: '80.00' },
    units: [{ name: '箱', factor: '24', buy_price: '76.80' }],
    active: true,
    stock: '5',
    low_stock: '20',
  }
  const milk = {
    id: 11,
    unit: '盒',
    buy_price: '0.335',
    last_price: {},
    units: [],
    active: true,
    stock: '0',
    low_stock: '3',
  }
  const snack = {
    id: 12,
    unit: '袋',
    buy_price: '0',
    last_price: {},
    units: [],
    active: true,
    stock: '-2',
    low_stock: '0',
  }
  const maskedProduct = {
    id: 13,
    unit: '个',
    // 服务端已剥离 buy_price / last_price
    units: [],
    active: true,
    stock: '1',
    low_stock: '5',
  }

  assert.deepEqual(resolveRestockPrice(cola, true), { price: '3.5', source: 'last', masked: false })
  assert.deepEqual(resolveRestockPrice(milk, true), { price: '0.335', source: 'catalog', masked: false })
  assert.deepEqual(resolveRestockPrice(snack, true), { price: '', source: 'empty', masked: false })
  // 即使客户端误传 canSeeCost=true，若服务端未返回 buy_price 仍视为受限屏蔽
  assert.deepEqual(resolveRestockPrice(maskedProduct, true), { price: '', source: 'restricted', masked: true })
  assert.deepEqual(resolveRestockPrice(cola, false), { price: '', source: 'restricted', masked: true })

  // 逐行按分四舍五入：3 * 0.335 = 1.005 -> 1.01，两行合计 2.02（非 2.01）
  assert.equal(calcLineAmount('3', '0.335'), '1.01')
  const lineA = createRestockLine({ id: 10, name: '可乐', spec: '500ml', code: 'C1', unit: '瓶', category: 1, qty: '5', low_stock: '20' }, cola, true)
  const lineB = createRestockLine({ id: 11, name: '牛奶', spec: '', code: 'M1', unit: '盒', category: 1, qty: '0', low_stock: '3' }, milk, true)
  const lineB2 = { ...lineB, product: 14, name: '牛奶2' }
  const lineC = createRestockLine({ id: 12, name: '零食', spec: '', code: 'S1', unit: '袋', category: 2, qty: '-2', low_stock: '0' }, snack, true)

  assert.equal(lineA.unit, '瓶')
  assert.equal(lineA.qty, '15')
  assert.equal(lineA.price, '3.5')
  assert.equal(lineC.qty, '2')
  assert.equal(lineC.price, '')

  const sum = summarizeRestockLines([lineA, lineB, lineB2, lineC])
  assert.equal(sum.count, 4)
  assert.equal(sum.validQtyCount, 4)
  assert.equal(sum.invalidQtyCount, 0)
  assert.equal(sum.unpricedCount, 1)
  assert.equal(sum.totalQty, '23')
  // 15*3.5=52.50 + 1.01 + 1.01 + 0.00 = 54.52
  assert.equal(sum.totalAmount, '54.52')

  // 手填未填价商品后，未填价数归零、总额重算
  const sumFilled = summarizeRestockLines([lineA, lineB, lineB2, { ...lineC, price: '4.25', priceSource: 'manual', priceTouched: true }])
  assert.equal(sumFilled.unpricedCount, 0)
  assert.equal(sumFilled.totalAmount, '63.02')
})

// ---------- 4. 关键条件切换与旧请求过期 ----------

test('条件过期：切换仓库或企业清空已选，切换状态/分类仅清除不再适用的商品，并拒收旧请求结果', () => {
  const lineLowOnly = createRestockLine({ id: 1, name: '水', spec: '', code: 'A', unit: '瓶', category: 10, qty: '3', low_stock: '10' })
  const lineBoth = createRestockLine({ id: 2, name: '茶', spec: '', code: 'B', unit: '瓶', category: 10, qty: '-2', low_stock: '10' })
  const lineCat20 = createRestockLine({ id: 3, name: '豆', spec: '', code: 'C', unit: '袋', category: 20, qty: '-5', low_stock: '0' })

  const baseCond = { companyId: 1, warehouseId: 1, state: 'low', categoryId: null }
  const picked = { 1: lineLowOnly, 2: lineBoth }

  // 切换仓库：全部清空
  const switchedWh = reconcileSelectionOnConditionChange(picked, baseCond, { ...baseCond, warehouseId: 2 })
  assert.equal(switchedWh.clearedAll, true)
  assert.equal(switchedWh.removedCount, 2)
  assert.deepEqual(Object.keys(switchedWh.lines), [])

  // 切换企业：全部清空
  const switchedCompany = reconcileSelectionOnConditionChange(picked, baseCond, { ...baseCond, companyId: 2 })
  assert.equal(switchedCompany.clearedAll, true)
  assert.deepEqual(Object.keys(switchedCompany.lines), [])

  // 状态从 low -> minus：仅 qty < 0 的商品保留，qty=3 的被清除
  const toMinus = reconcileSelectionOnConditionChange(picked, baseCond, { ...baseCond, state: 'minus' })
  assert.equal(toMinus.clearedAll, false)
  assert.equal(toMinus.removedCount, 1)
  assert.deepEqual(Object.keys(toMinus.lines), ['2'])

  // 状态从 minus -> low：仅 low_stock > 0 && qty < low_stock 的商品保留
  const toLow = reconcileSelectionOnConditionChange(
    { 2: lineBoth, 3: lineCat20 },
    { ...baseCond, state: 'minus' },
    { ...baseCond, state: 'low' },
  )
  assert.equal(toLow.removedCount, 1)
  assert.deepEqual(Object.keys(toLow.lines), ['2'])

  // 分类从全部 -> 分类 10：移出分类 20 的商品
  const toCat10 = reconcileSelectionOnConditionChange(
    { 2: lineBoth, 3: lineCat20 },
    { ...baseCond, state: 'minus', categoryId: null },
    { ...baseCond, state: 'minus', categoryId: 10 },
  )
  assert.equal(toCat10.removedCount, 1)
  assert.deepEqual(Object.keys(toCat10.lines), ['2'])
  assert.equal(matchesCondition(lineBoth, { state: 'minus', categoryId: 10 }), true)
  assert.equal(matchesCondition(lineCat20, { state: 'minus', categoryId: 10 }), false)

  // 刷新商品信息：停用或库存已恢复的商品自动剔除，切换供应商时仅刷新未手改价格的行
  const editedLine = { ...lineLowOnly, price: '9.99', priceSource: 'manual', priceTouched: true }
  const autoLine = { ...lineBoth, price: '5', priceSource: 'last', priceTouched: false }
  const recoveredLine = createRestockLine({ id: 4, name: '纸', spec: '', code: 'D', unit: '包', category: 10, qty: '1', low_stock: '10' })
  const disabledLine = createRestockLine({ id: 5, name: '旧货', spec: '', code: 'E', unit: '个', category: 10, qty: '1', low_stock: '10' })

  const synced = reconcileSelectionWithProducts(
    { 1: editedLine, 2: autoLine, 4: recoveredLine, 5: disabledLine },
    [
      { id: 1, unit: '瓶', buy_price: '4', last_price: { 瓶: '4.5' }, active: true, stock: '3', low_stock: '10' },
      { id: 2, unit: '瓶', buy_price: '6', last_price: { 瓶: '6.2' }, active: true, stock: '-2', low_stock: '10' },
      { id: 4, unit: '包', buy_price: '2', last_price: {}, active: true, stock: '12', low_stock: '10' },
      { id: 5, unit: '个', buy_price: '2', last_price: {}, active: false, stock: '1', low_stock: '10' },
    ],
    baseCond,
    true,
  )
  assert.deepEqual(synced.droppedIds.sort((a, b) => a - b), [4, 5])
  assert.equal(synced.lines[1].price, '9.99')
  assert.equal(synced.lines[2].price, '6.2')
  assert.equal(synced.lines[2].priceSource, 'last')
  assert.equal(synced.priceUpdatedCount, 1)

  // 切换供应商时立即清空旧供应商的“上次进价”，但保留用户手填价与商品参考价
  const clearedSupplierPrices = resetUntouchedSupplierPrices({
    1: editedLine,
    2: autoLine,
    3: { ...lineCat20, price: '2.5', priceSource: 'catalog', priceTouched: false },
  })
  assert.equal(clearedSupplierPrices[1].price, '9.99')
  assert.equal(clearedSupplierPrices[2].price, '')
  assert.equal(clearedSupplierPrices[2].priceSource, 'empty')
  assert.equal(clearedSupplierPrices[3].price, '2.5')

  // requireAllPresent：接口不再返回某商品时自动移除
  const missingDropped = reconcileSelectionWithProducts(
    { 1: editedLine, 2: autoLine },
    [{ id: 1, unit: '瓶', buy_price: '4', last_price: {}, active: true, stock: '3', low_stock: '10' }],
    baseCond,
    true,
    { requireAllPresent: true },
  )
  assert.deepEqual(missingDropped.droppedIds, [2])
  assert.deepEqual(Object.keys(missingDropped.lines), ['1'])

  // 超过 500 个商品 ID 时自动分片请求 /products，避免被单页 500 上限截断
  const chunks = chunkIds(Array.from({ length: 505 }, (_, i) => i + 1))
  assert.equal(chunks.length, 2)
  assert.equal(chunks[0].length, 500)
  assert.equal(chunks[1].length, 5)

  // 旧请求门控：旧仓库/旧供应商迟到的响应必须判为过期
  const gate = createRequestGate()
  const scopeA = buildPricingScopeKey(1, 1, 100, [1, 2])
  const scopeB = buildPricingScopeKey(1, 1, 200, [1, 2])
  const tokA = gate.next(scopeA)
  assert.equal(gate.isCurrent(tokA), true)
  const tokB = gate.next(scopeB)
  assert.equal(gate.isCurrent(tokA), false)
  assert.equal(gate.isCurrent(tokB), true)
  gate.invalidate()
  assert.equal(gate.isCurrent(tokB), false)

  // 查询参数复用 /stock 与 /products 接口约定
  assert.deepEqual(
    buildStockQueryParams({ warehouseId: 2, state: 'low', categoryId: 7, q: '可乐', page: 2, size: 50 }),
    { warehouse: 2, state: 'low', category: 7, q: '可乐', page: 2, size: 50 },
  )
  assert.deepEqual(
    buildProductsPriceParams({ ids: [9, 3, 9], warehouseId: 2, partyId: 88 }),
    { ids: '3,9', warehouse: 2, party: 88, kind: 'purchase', size: 500 },
  )
})

// ---------- 5. 草稿载荷（强制 approve=false）、防重复点击与同请求重试 ----------

test('生成草稿载荷：强制 approve=false、按基本单位、仅允许进货预订单或进货单、拒绝无效与超限行', () => {
  const line = createRestockLine({ id: 10, name: '可乐', spec: '500ml', code: 'C1', unit: '瓶', category: 1, qty: '5', low_stock: '20' })
  line.price = '3.50'
  line.priceSource = 'last'

  const orderPayload = buildRestockDraftPayload({
    access: accessOf(),
    permittedWarehouseIds: [1, 2],
    type: 'purchase_order',
    warehouseId: 1,
    partyId: 50,
    note: '周五补货',
    key: '12345678-restock-order',
    lines: [line],
  })
  assert.equal(orderPayload.type, 'purchase_order')
  assert.equal(orderPayload.approve, false)
  assert.equal(orderPayload.warehouse, 1)
  assert.equal(orderPayload.party, 50)
  assert.equal(orderPayload.paid, '0')
  assert.equal(orderPayload.paid_fund, null)
  assert.equal(orderPayload.discount, '0')
  assert.equal(orderPayload.fee, '0')
  assert.equal(orderPayload.date, null)
  assert.deepEqual(orderPayload.lines, [
    { product: 10, unit: '瓶', qty: '15', price: '3.5', rate: '100', gift: false, note: '', src_line: null, ago: 0 },
  ])

  // 进货单草稿同样强制 approve=false，未填价以 '0' 落草稿待确认
  const unpriced = createRestockLine({ id: 11, name: '新货', spec: '', code: 'N1', unit: '个', category: 1, qty: '0', low_stock: '5' })
  const buyPayload = buildRestockDraftPayload({
    access: accessOf(),
    permittedWarehouseIds: [1],
    type: 'purchase',
    warehouseId: 1,
    partyId: 50,
    note: '',
    key: '12345678-restock-buy',
    lines: [unpriced],
  })
  assert.equal(buyPayload.type, 'purchase')
  assert.equal(buyPayload.approve, false)
  assert.equal(buyPayload.lines[0].price, '0')
  assert.equal(buyPayload.lines[0].unit, '个')

  // 拒绝越权、无供应商、越权仓、非法单据类型、数量<=0、超 500 行、受限价格行
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf({ cost: false }), permittedWarehouseIds: [1], type: 'purchase', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: [line] }),
    /权限/,
  )
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [2], type: 'purchase', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: [line] }),
    /仓库/,
  )
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [1], type: 'purchase', warehouseId: 1, partyId: null, note: '', key: '12345678-x', lines: [line] }),
    /供应商/,
  )
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [1], type: 'sale', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: [line] }),
    /单据类型/,
  )
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [1], type: 'purchase', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: [{ ...line, qty: '0' }] }),
    /数量/,
  )
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [1], type: 'purchase', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: [{ ...line, priceSource: 'restricted', priceMasked: true }] }),
    /成本|价格/,
  )
  const tooMany = Array.from({ length: MAX_DRAFT_LINES + 1 }, (_, i) => ({ ...line, product: i + 1 }))
  assert.throws(
    () => buildRestockDraftPayload({ access: accessOf(), permittedWarehouseIds: [1], type: 'purchase', warehouseId: 1, partyId: 50, note: '', key: '12345678-x', lines: tooMany }),
    /500/,
  )

  // 完成后进入原草稿开单页
  assert.equal(getDraftTargetRoute({ id: 321, status: 'draft' }), '/doc/321/edit')
  assert.equal(getDraftTargetRoute({ id: 321, status: 'done' }), '/doc/321')
})

test('重复点击与同请求复试不新增：并发点击跳过、失败后重试复用同 key、改条件或单据类型换新 key', async () => {
  let seq = 0
  const submitter = createDraftSubmitter(() => `restock-key-${++seq}`)
  const line = createRestockLine({ id: 10, name: '可乐', spec: '', code: 'C1', unit: '瓶', category: 1, qty: '5', low_stock: '20' })
  line.price = '3.5'
  line.priceSource = 'last'

  const baseReq = {
    companyId: 1,
    access: accessOf(),
    permittedWarehouseIds: [1],
    type: 'purchase_order',
    warehouseId: 1,
    partyId: 50,
    note: '',
    lines: [line],
  }

  // 1) 并发双点：第二次立即跳过，仅发一次请求；若首次断网失败，同内容重试沿用同一个 key
  let releaseFirst
  const sentKeys = []
  let attempt = 0
  const flakyPost = (payload) => {
    sentKeys.push(payload.key)
    attempt++
    if (attempt === 1) {
      return new Promise((_, reject) => {
        releaseFirst = () => reject(new Error('网络不通'))
      })
    }
    return Promise.resolve({ id: 901, no: 'JD20261221001', status: 'draft', repeated: true })
  }

  const p1 = submitter.submit(baseReq, flakyPost)
  const p2 = await submitter.submit(baseReq, flakyPost)
  assert.equal(p2.status, 'skipped')
  assert.equal(sentKeys.length, 1)

  releaseFirst()
  await assert.rejects(() => p1, /网络不通/)

  // 同请求重试：必须复用 restock-key-1
  const retried = await submitter.submit(baseReq, flakyPost)
  assert.equal(retried.status, 'ok')
  assert.equal(retried.doc.id, 901)
  assert.equal(retried.doc.repeated, true)
  assert.deepEqual(sentKeys, ['restock-key-1', 'restock-key-1'])

  // 成功后未重置前再次误点不会重复新建
  const afterDone = await submitter.submit(baseReq, flakyPost)
  assert.equal(afterDone.status, 'skipped')
  assert.equal(sentKeys.length, 2)

  // 2) 新一轮提交中改换单据类型（进货预订单 -> 进货单），必须换新 key
  submitter.reset()
  const keys2 = []
  await assert.rejects(
    () =>
      submitter.submit(baseReq, async (payload) => {
        keys2.push(payload.key)
        throw new Error('临时失败')
      }),
    /临时失败/,
  )
  const switched = await submitter.submit({ ...baseReq, type: 'purchase' }, async (payload) => {
    keys2.push(payload.key)
    return { id: 902, no: 'JH20261221001', status: 'draft' }
  })
  assert.equal(switched.status, 'ok')
  assert.equal(switched.doc.id, 902)
  assert.equal(keys2.length, 2)
  assert.notEqual(keys2[0], keys2[1])

  // 3) 409 repeated 冲突（服务端已存好）：直接返回原单 ID 跳转，不新增
  submitter.reset()
  const conflict = await submitter.submit(baseReq, async () => {
    const err = new Error('刚才那次已经保存成 JD009')
    err.status = 409
    err.body = { code: 'repeated', id: 909, no: 'JD009' }
    throw err
  })
  assert.equal(conflict.status, 'ok')
  assert.equal(conflict.doc.id, 909)
  assert.equal(conflict.doc.repeated, true)
  assert.match(conflict.repeatedMessage, /JD009/)
})
