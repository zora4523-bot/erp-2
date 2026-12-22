import assert from 'node:assert/strict'
import test from 'node:test'
import { badCode, codeText, imeScan } from '../src/scan-text.ts'

test('全角的编码换成半角，前导零和中间的符号不动', () => {
  assert.equal(codeText('　０６９０１－ａＢ　'), '06901-aB')
  assert.equal(codeText(' 0012 '), '0012')
  assert.equal(codeText('矿泉水'), '矿泉水')
})

test('超过 40 个字或夹着控制符的不是编码', () => {
  assert.equal(badCode('1'.repeat(40)), false)
  assert.equal(badCode('1'.repeat(41)), true)
  assert.equal(badCode('690\u001d123'), true)
})

const type = (see, keys, gap, more = {}) => keys.map((code, i) => see({ code, repeat: false, timeStamp: 1000 + i * gap, isComposing: true, keyCode: 229, ...more })).at(-1)
const scan = [...'ABC123'].map((c) => 'Key' + c).concat('Enter')

test('输入法开着扫码认得出来，慢慢打拼音不算', () => {
  assert.equal(type(imeScan(), scan, 15), true)
  assert.equal(type(imeScan(), scan, 120), false)
  assert.equal(type(imeScan(), ['KeyK', 'KeyS', 'Enter'], 15), false)
})

test('没开输入法、按住不放都不算', () => {
  assert.equal(type(imeScan(), scan, 15, { isComposing: false, keyCode: 65 }), false)
  assert.equal(type(imeScan(), scan, 15, { repeat: true }), false)
})
