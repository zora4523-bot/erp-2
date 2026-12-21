import assert from 'node:assert/strict'
import test from 'node:test'

import {
  canApproveSale, holdTotal, holdsKey, lineAmount, loadHolds, MAX_HOLDS, maxReturnQty,
  resolveRetailPrice, roundDownDiscount, saveHolds, unitFactor,
} from '../src/features/retail/model.ts'

const drink = {
  unit: '瓶', retail_price: '12.00', trade_price: '10.00',
  units: [{ name: '箱', factor: '6', retail_price: '0', trade_price: '57.50' }],
}
const context = { partyId: 1, warehouseId: 3 }
const line = { product: 11, qty: '1', unit: '瓶', price: '12', rate: '75', gift: false }
const ticket = {
  id: 'a', savedAt: '15:03:02', companyId: 1, accountId: 2, warehouseId: 3, partyId: 4,
  discount: '0.50', paidFundId: 5, note: '', lines: [line],
}
const book = '0:0'

function fakeStorage(t, overrides = {}) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  const map = new Map()
  const store = {
    getItem: k => map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: k => map.delete(k),
    ...overrides,
  }
  Object.defineProperty(globalThis, 'sessionStorage', { value: store, configurable: true })
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'sessionStorage', original)
    else delete globalThis.sessionStorage
  })
  return store
}

test('优先取对应单位等级价，其余单位沿用零售价或换算后的批发价', () => {
  const p = { ...drink, tier_price: { 瓶: { price: '12.00', rate: '75.00' } } }
  assert.deepEqual(resolveRetailPrice(p, '瓶', context), { price: '12', rate: '75', source: 'level' })
  assert.deepEqual(resolveRetailPrice(p, '箱', context), { price: '72', source: 'retail' })
  assert.deepEqual(resolveRetailPrice({ ...drink, retail_price: '0' }, '箱', context), { price: '57.5', source: 'trade' })
  assert.equal(unitFactor(drink, '箱').toString(), '6')
  assert.equal(unitFactor(drink, '瓶').toString(), '1')
})

test('逐行四舍五入到分，赠品不收费，抹零不抹去整数部分', () => {
  assert.equal(lineAmount(line).toString(), '9')
  assert.equal(lineAmount({ ...line, gift: true }).toString(), '0')
  assert.equal(lineAmount({ ...line, price: '2.345', rate: '100' }).toString(), '2.35')
  const goods = lineAmount(line).plus('17.50')
  assert.equal(roundDownDiscount(goods).toString(), '0.5')
  assert.equal(roundDownDiscount(goods.minus('0.5')).toString(), '0')
  assert.equal(holdTotal({ ...ticket, discount: '100' }).toString(), '0')
})

test('原单退货按基本数量减已退量，换回原单位不向上多退', () => {
  assert.equal(maxReturnQty('12', '3', '6').toString(), '1.5')
  assert.equal(maxReturnQty('1', '0', '3').toString(), '0.333333')
  assert.equal(maxReturnQty('2', '2', '1').toString(), '0')
  assert.equal(maxReturnQty('0.1', '0.2', '1').toString(), '0')
})

test('收银和原单退货分别核对审核方式，只读员工不能借自动审核结账', () => {
  const cashier = { settings: { auto_approve: true }, can: p => ['sale.view', 'sale.edit'].includes(p) }
  assert.equal(canApproveSale(cashier), true)
  assert.equal(canApproveSale({ ...cashier, can: p => p === 'sale.view' }), false)
  const manual = { ...cashier, settings: { auto_approve: true, sale_review: 'manual' } }
  assert.equal(canApproveSale(manual), false)
  assert.equal(canApproveSale(manual, 'sale_return'), true)
  assert.equal(canApproveSale({ ...manual, can: () => true }), true)
  const auto = { ...cashier, settings: { auto_approve: false, sale_review: 'auto' } }
  assert.equal(canApproveSale(auto), true)
  assert.equal(canApproveSale(auto, 'sale_return'), false)
})

test('取回挂单时保留套餐、折扣和收款账户，企业、账号、账套和版本分别隔离', t => {
  fakeStorage(t)
  const kit = { kit: 9, version: 2, price_type: 'retail', sets: '1', batch: 'k1', label: '饮料套餐' }
  const lines = [line, ...['10.50', '7'].map((price, i) => ({ ...line, product: 11+i, price, rate: '100', kit }))]
  assert.equal(saveHolds(1, 2, book, [{ ...ticket, lines }, { ...ticket, accountId: 4 }]), true)
  const held = loadHolds(1, 2, book)
  assert.equal(held.length, 1)
  assert.deepEqual(held[0].lines[2].kit, kit)
  assert.equal(held[0].paidFundId, 5)
  assert.equal(holdTotal(held[0]).toString(), '26')
  for (const args of [[2, 2, book], [1, 3, book], [1, 2, '1:0'], [1, 2, '0:2']]) {
    assert.deepEqual(loadHolds(...args), [])
  }
  assert.equal(saveHolds(1, 2, book, []), true)
  assert.deepEqual(loadHolds(1, 2, book), [])
})

test('挂单只读入当前账号的有效条目，存储异常不误报保存成功', t => {
  const storage = fakeStorage(t)
  const key = holdsKey(1, 2, book)
  storage.setItem(key, '{')
  assert.deepEqual(loadHolds(1, 2, book), [])
  storage.setItem(key, JSON.stringify([null, { ...ticket, companyId: 2 }, { ...ticket, lines: [] }, ticket]))
  assert.equal(loadHolds(1, 2, book).length, 1)
  saveHolds(1, 2, book, Array.from({ length: MAX_HOLDS + 1 }, (_, i) => ({ ...ticket, id: String(i) })))
  assert.equal(loadHolds(1, 2, book).length, MAX_HOLDS)
  storage.setItem = () => { throw new Error('浏览器存储空间不足') }
  assert.equal(saveHolds(1, 2, book, [ticket]), false)
  assert.equal(loadHolds(1, 2, book).length, MAX_HOLDS)
})
