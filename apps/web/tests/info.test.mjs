import assert from 'node:assert/strict'
import test from 'node:test'

import { agreement, dialable, isInfo, readInfo, safeLink } from '../src/info.ts'

test('公开信息读不到或没填时用默认名称，其余为空', () => {
  const empty = { name: '进销存', phone: '', note: '', notice: '', help: '', terms: '', privacy: '' }
  for (const data of [undefined, null, {}, { app_name: '  ' }, { app_name: 1, notice: null }]) assert.deepEqual(readInfo(data), empty)
  assert.deepEqual(readInfo({ app_name: '星云', support_phone: ' 400 ', support_note: '9 点到 18 点', notice: '今晚维护', help_url: 'https://help.example.com/a', terms_url: 'https://example.com/terms', privacy_url: 'http://example.com/privacy' }),
    { name: '星云', phone: '400', note: '9 点到 18 点', notice: '今晚维护', help: 'https://help.example.com/a', terms: 'https://example.com/terms', privacy: '' })
})

test('帮助链接只认不带账号的 https 网址', () => {
  for (const bad of ['', 'http://a.com', 'javascript:alert(1)', 'https://u:p@a.com', 'https://a.com/ b', 'https://', 'https:\\\\a.com']) assert.equal(safeLink(bad), '', bad)
})

test('协议没填就不用同意，换了网址算新的一版', () => {
  assert.equal(agreement({ terms: '', privacy: '' }), '')
  const first = agreement({ terms: 'https://a.com/t', privacy: 'https://a.com/p' })
  assert.notEqual(first, '')
  assert.notEqual(agreement({ terms: 'https://a.com/t', privacy: 'https://a.com/p?v=2' }), first)
})

test('不是服务器的答复，不能当成没填协议；旧服务器只少协议两项，可以', () => {
  for (const ok of [{ app_name: '', terms_url: '', privacy_url: '' }, { app_name: '星云', help_url: '' }]) assert.equal(isInfo(ok), true, JSON.stringify(ok))
  for (const bad of [undefined, null, '', '<html></html>', [], {}, { app_name: null }, { error: '出错了' }]) assert.equal(isInfo(bad), false, JSON.stringify(bad))
})

test('能直接拨的号码才给出号码', () => {
  assert.equal(dialable('400-800-1234'), '4008001234')
  assert.equal(dialable('+86 (10) 1234 5678'), '+861012345678')
  for (const text of ['', '400-800-1234 转 2', '微信 abc', '0571-88886666 400-800-1234', '13800138000 13900139000']) assert.equal(dialable(text), '')
})
