import assert from 'node:assert/strict'
import test from 'node:test'
import { usualLine } from '../src/features/pricing.ts'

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

test('收银与销售单按行加税，挂单按当前税率试算，等级价保留服务器确定的精度', () => {
  const item = { ...line, qty: '3', price: '3.33', rate: '100' }
  assert.equal(lineAmount(item, '10').toString(), '10.99')
  assert.equal(lineAmount({ ...item, gift: true }, '10').toString(), '0')
  assert.equal(holdTotal({ ...ticket, lines: [item], discount: '0.01' }, '10').toString(), '10.98')
  const price = { ...drink, retail_price: '3.3456' }
  const settings = { ...context, priceDigits: 2 }
  assert.equal(resolveRetailPrice(price, '瓶', settings).price, '3.35')
  assert.equal(resolveRetailPrice(price, '箱', settings).price, '20.07')
  assert.equal(resolveRetailPrice({ ...price, tier_price: { 瓶: { price: '3.1234', rate: '100' } } }, '瓶', settings).price, '3.1234')
})

test('高精度原单退清时优先按旧单位数量，已退部分保留剩余基本数精度', () => {
  assert.equal(maxReturnQty('1.23456789', '0', '1', 2, '1.23456789').toString(), '1.23456789')
  assert.equal(maxReturnQty('1.23456789', '1.23456788', '1', 2).toFixed(), '0.00000001')
  assert.equal(maxReturnQty('1', '0', '3', 8).toString(), '0.33333333')
})

test('开单和收银保留核准的等级价与折扣，资料默认价才按当前精度换算', () => {
  const p = { ...drink, retail_price: '1.23456789', buy_price: '9.87', last_price: { 瓶: '4.23' },
    tier_price: { 瓶: { price: '2.3456', rate: '100' }, 箱: { price: '57.5', rate: '61.7283' } } }
  for (const unit of ['瓶', '箱']) {
    const q = usualLine(p, unit, false, 'retail', 2)
    assert.deepEqual(q, p.tier_price[unit])
    assert.deepEqual(resolveRetailPrice(p, unit, { ...context, priceDigits: 2 }), { ...q, source: 'level' })
  }
  assert.equal(usualLine({ ...p, tier_price: null }, '瓶', false, 'retail', 2).price, '4.23')
  assert.equal(usualLine({ ...p, tier_price: null }, '箱', false, 'retail', 8).price, '7.40740734')
  assert.equal(usualLine({ ...p, last_price: null }, '瓶', true, 'trade', 0).price, '10')
  assert.equal(usualLine({ ...drink, retail_price: '0.001' }, '瓶', false, 'retail', 2).price, '10')
})
