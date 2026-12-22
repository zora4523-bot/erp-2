import assert from 'node:assert/strict'
import test from 'node:test'

import { fieldsOf } from '../src/fields.ts'

test('没设过就用原名，全部显示', () => {
  for (const rules of [undefined, {}, { note: {} }, { note: { label: '', hidden: false } }]) {
    const { label, visible } = fieldsOf(rules, 'sale')
    assert.equal(label('note', '备注'), '备注')
    assert.equal(visible('note'), true)
  }
})

test('这类单据单独设过的优先，没设过的沿用通用设置', () => {
  const rules = { note: { label: '说明', hidden: true }, 'sale.note': { label: '交货说明' }, spec: { hidden: true } }
  assert.equal(fieldsOf(rules, 'sale').label('note', '备注'), '交货说明')
  assert.equal(fieldsOf(rules, 'sale').visible('note'), true)
  assert.equal(fieldsOf(rules, 'purchase').label('note', '备注'), '说明')
  assert.equal(fieldsOf(rules, 'purchase').visible('note'), false)
  assert.equal(fieldsOf(rules, 'sale').visible('spec'), false)
})

test('必须有的字段只能改名，存了隐藏也照样显示', () => {
  const rules = Object.fromEntries(['product', 'qty', 'warehouse', 'party', 'date', 'secondary', 'unit'].map((k) => [k, { label: '改名', hidden: true }]))
  for (const key of ['product', 'qty', 'warehouse', 'party', 'date', 'secondary']) {
    assert.equal(fieldsOf(rules, 'sale').visible(key), true, key)
    assert.equal(fieldsOf(rules, 'sale').label(key, '原名'), '改名')
  }
  assert.equal(fieldsOf(rules, 'goods').visible('unit'), true)
  assert.equal(fieldsOf(rules, 'sale').visible('unit'), false)
})
