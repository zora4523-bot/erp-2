import assert from 'node:assert/strict'
import test from 'node:test'

import { phoneLink, readInfo, safeLink } from '../src/info.ts'

test('公开信息读不到或没填时用默认名称，其余为空', () => {
  const empty = { name: '进销存', phone: '', note: '', notice: '', help: '' }
  for (const data of [undefined, null, {}, { app_name: '  ' }, { app_name: 1, notice: null }]) assert.deepEqual(readInfo(data), empty)
  assert.deepEqual(readInfo({ app_name: '星云', support_phone: ' 400 ', support_note: '9 点到 18 点', notice: '今晚维护', help_url: 'https://help.example.com/a' }),
    { name: '星云', phone: '400', note: '9 点到 18 点', notice: '今晚维护', help: 'https://help.example.com/a' })
})

test('帮助链接只认不带账号的 https 网址', () => {
  for (const bad of ['', 'http://a.com', 'javascript:alert(1)', 'https://u:p@a.com', 'https://a.com/ b', 'https://', 'https:\\\\a.com']) assert.equal(safeLink(bad), '', bad)
})

test('能直接拨的号码才给拨号链接', () => {
  assert.equal(phoneLink('400-800-1234'), 'tel:4008001234')
  assert.equal(phoneLink('+86 (10) 1234 5678'), 'tel:+861012345678')
  for (const text of ['', '400-800-1234 转 2', '微信 abc', '0571-88886666 400-800-1234', '13800138000 13900139000']) assert.equal(phoneLink(text), '')
})
