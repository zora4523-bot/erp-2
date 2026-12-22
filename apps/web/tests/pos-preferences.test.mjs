import assert from 'node:assert/strict'
import test from 'node:test'

import {
  clearPreferences,
  createSubmitGuard,
  DEFAULT_POS_PREFERENCES,
  defaultPreferences,
  isDefaultPreferences,
  isPreferredFundAvailable,
  MAX_TITLE_LENGTH,
  POS_PREFERENCES_VERSION,
  preferencesKey,
  readPreferences,
  resolveFund,
  resolveTitle,
  sanitizePreferences,
  sanitizeTitle,
  savePreferences,
  systemDefaultFund,
  usableFunds,
  validatePreferences,
} from '../src/features/retail/pos-preferences.ts'

const scopeA = { server: 'https://pos-a.example.com', companyId: 1, accountId: 10 }
const funds = [
  { id: 1, name: '现金', is_default: true, active: true },
  { id: 2, name: '微信收款', is_default: false, active: true },
  { id: 3, name: '支付宝', is_default: false, active: true },
]

function fakeStorage(t, overrides = {}) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  const map = new Map()
  const store = {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)) },
    removeItem: (k) => { map.delete(k) },
    ...overrides,
  }
  Object.defineProperty(globalThis, 'localStorage', { value: store, configurable: true })
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'localStorage', original)
    else delete globalThis.localStorage
  })
  return { store, map }
}

function fakeLocation(t, origin) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'location')
  Object.defineProperty(globalThis, 'location', { value: { origin }, configurable: true })
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'location', original)
    else delete globalThis.location
  })
}

test('默认本机偏好与标题规范化、长度限制（T49）', (t) => {
  fakeStorage(t)
  const fresh = readPreferences(scopeA)
  assert.deepEqual(fresh, {
    title: '',
    defaultFundId: null,
    promptPrint: false,
    autoPrint: false,
    autoFocusScan: true,
  })
  assert.equal(isDefaultPreferences(fresh), true)

  fresh.title = '被改动的对象'
  assert.deepEqual(defaultPreferences(), DEFAULT_POS_PREFERENCES)

  assert.equal(resolveTitle(DEFAULT_POS_PREFERENCES), '零售收银')
  assert.equal(resolveTitle({ title: '   ' }, '前台收银'), '前台收银')
  assert.equal(resolveTitle({ title: '  一楼 1 号收银台  ' }), '一楼 1 号收银台')

  assert.equal(sanitizeTitle('一楼\n1号\t收银\x00台'), '一楼 1号 收银台')
  const exactMax = '店'.repeat(MAX_TITLE_LENGTH)
  const overMax = `${exactMax}超`
  assert.equal(sanitizeTitle(exactMax), exactMax)
  assert.equal(sanitizeTitle(overMax), exactMax)

  // 多字节字符（如 emoji）截断不拆散代理对
  const emojis = '🛒'.repeat(MAX_TITLE_LENGTH + 5)
  assert.equal(Array.from(sanitizeTitle(emojis)).length, MAX_TITLE_LENGTH)

  const ok = validatePreferences(
    { title: `  ${exactMax}  `, defaultFundId: null, promptPrint: false, autoPrint: false, autoFocusScan: true },
    funds,
  )
  assert.equal(ok.ok, true)
  if (ok.ok) assert.equal(ok.value.title, exactMax)

  const tooLong = validatePreferences(
    { title: overMax, defaultFundId: null, promptPrint: false, autoPrint: false, autoFocusScan: true },
    funds,
  )
  assert.equal(tooLong.ok, false)
  if (!tooLong.ok) assert.match(tooLong.error, /最多/)
})

test('按服务器、企业、账号三者隔离存储，不同租户与伪造作用域互不串读', (t) => {
  const { map } = fakeStorage(t)

  const prefsA = { title: '东门收银台', defaultFundId: 2, promptPrint: true, autoPrint: true, autoFocusScan: false }
  assert.equal(savePreferences(scopeA, prefsA), true)

  // 同服务器规范化写法（大小写、默认端口、末尾斜杠）命中同一份偏好
  assert.deepEqual(
    readPreferences({ server: 'HTTPS://POS-A.EXAMPLE.COM:443/', companyId: 1, accountId: 10 }),
    prefsA,
  )

  // 不同服务器、不同端口、不同路径、不同企业、不同账号均完全隔离
  const isolatedScopes = [
    { server: 'https://pos-b.example.com', companyId: 1, accountId: 10 },
    { server: 'https://pos-a.example.com:8443', companyId: 1, accountId: 10 },
    { server: 'https://pos-a.example.com/shop2', companyId: 1, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 2, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 1, accountId: 11 },
  ]
  for (const other of isolatedScopes) {
    assert.deepEqual(readPreferences(other), DEFAULT_POS_PREFERENCES)
  }

  // 另一企业保存后，两家企业各自保留独立配置
  const scopeB = { server: 'https://pos-a.example.com', companyId: 2, accountId: 10 }
  const prefsB = { title: '分店二号机', defaultFundId: 3, promptPrint: false, autoPrint: false, autoFocusScan: true }
  assert.equal(savePreferences(scopeB, prefsB), true)
  assert.deepEqual(readPreferences(scopeA), prefsA)
  assert.deepEqual(readPreferences(scopeB), prefsB)

  // 若有人把企业 1 的数据复制到其他服务器、企业或账号键下，作用域核对必须拒绝读取
  const keyA = preferencesKey(scopeA)
  assert.ok(keyA)
  for (const spoofed of [
    { server: 'https://pos-b.example.com', companyId: 1, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 3, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 1, accountId: 12 },
  ]) {
    const keyOther = preferencesKey(spoofed)
    assert.ok(keyOther)
    map.set(keyOther, map.get(keyA))
    assert.deepEqual(readPreferences(spoofed), DEFAULT_POS_PREFERENCES)
  }

  // 省略 server 时自动从 location.origin 读取；URL 凭据、查询串、哈希不入键也不入值
  fakeLocation(t, 'http://127.0.0.1:8000')
  assert.equal(savePreferences({ companyId: 1, accountId: 10 }, { title: '本机窗' }), true)
  assert.equal(readPreferences({ companyId: 1, accountId: 10 }).title, '本机窗')
  assert.equal(
    preferencesKey({ server: 'https://user:pass@pos-a.example.com/path?token=abc#hash', companyId: 1, accountId: 10 }),
    preferencesKey({ server: 'https://pos-a.example.com/path', companyId: 1, accountId: 10 }),
  )

  // 非法作用域拒绝读写
  for (const bad of [
    { server: '', companyId: 1, accountId: 10 },
    { server: '   ', companyId: 1, accountId: 10 },
    { server: 'null', companyId: 1, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 0, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: -2, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 1.5, accountId: 10 },
    { server: 'https://pos-a.example.com', companyId: 1, accountId: 0 },
    { server: 'https://pos-a.example.com', companyId: 1, accountId: Number.NaN },
  ]) {
    assert.equal(preferencesKey(bad), null)
    assert.equal(savePreferences(bad, prefsA), false)
    assert.deepEqual(readPreferences(bad), DEFAULT_POS_PREFERENCES)
  }
})

test('仅存白名单偏好字段，不存商品、金额、客户或敏感信息，恢复默认时清理存储键', (t) => {
  const { map } = fakeStorage(t)
  const key = preferencesKey(scopeA)
  assert.ok(key)

  const dirtyInput = {
    title: '收银 1 号',
    defaultFundId: 2,
    promptPrint: true,
    autoPrint: false,
    autoFocusScan: true,
    products: [{ id: 101, name: '矿泉水', barcode: '6901234567890' }],
    lines: [{ qty: '3', price: '12.50' }],
    amount: '37.50',
    total: '37.50',
    paid: '37.50',
    customer: { id: 9, name: '张三', phone: '13800000001' },
    partyName: '张三',
    fundName: '微信收款',
    balance: '9980.00',
    token: 'secret-token-xyz',
    password: 'hidden-password',
  }

  assert.equal(savePreferences(scopeA, dirtyInput), true)
  const raw = map.get(key)
  assert.ok(raw)
  const parsed = JSON.parse(raw)
  assert.deepEqual(
    Object.keys(parsed).sort(),
    ['autoFocusScan', 'autoPrint', 'defaultFundId', 'promptPrint', 'scope', 'title', 'v'],
  )
  assert.equal(parsed.v, POS_PREFERENCES_VERSION)
  assert.deepEqual(parsed.scope, { server: 'https://pos-a.example.com', companyId: 1, accountId: 10 })

  for (const forbidden of [
    '矿泉水', '6901234567890', '37.50', '张三', '13800000001',
    '微信收款', '9980.00', 'secret-token-xyz', 'hidden-password',
    'products', 'lines', 'customer', 'partyName', 'balance', 'token',
  ]) {
    assert.equal(raw.includes(forbidden), false, `存储内容不应包含 ${forbidden}`)
  }

  // 恢复默认偏好时移除存储键，不留冗余记录
  assert.equal(savePreferences(scopeA, DEFAULT_POS_PREFERENCES), true)
  assert.equal(map.has(key), false)
  assert.deepEqual(readPreferences(scopeA), DEFAULT_POS_PREFERENCES)

  // clearPreferences 只清理目标作用域
  const scopeB = { server: 'https://pos-a.example.com', companyId: 1, accountId: 20 }
  assert.equal(savePreferences(scopeA, { title: 'A' }), true)
  assert.equal(savePreferences(scopeB, { title: 'B' }), true)
  assert.equal(clearPreferences(scopeA), true)
  assert.deepEqual(readPreferences(scopeA), DEFAULT_POS_PREFERENCES)
  assert.equal(readPreferences(scopeB).title, 'B')
})

test('新空单收款账户偏好（T54）：优先可用偏好，可恢复系统默认，账户停用或失效不沿用', () => {
  // 正常命中偏好账户
  assert.equal(resolveFund(funds, { defaultFundId: 2 }), 2)
  assert.equal(resolveFund(funds, 3), 3)
  assert.equal(isPreferredFundAvailable(funds, { defaultFundId: 2 }), true)

  // 恢复系统默认（null / undefined）
  assert.equal(resolveFund(funds, { defaultFundId: null }), 1)
  assert.equal(resolveFund(funds, null), 1)
  assert.equal(resolveFund(funds), 1)
  assert.equal(isPreferredFundAvailable(funds, { defaultFundId: null }), true)

  // 偏好账户已停用（active: false）：不沿用，回退系统默认
  const withDisabledPref = [
    { id: 1, name: '现金', is_default: true, active: true },
    { id: 2, name: '微信收款', is_default: false, active: false },
    { id: 3, name: '支付宝', is_default: false, active: true },
  ]
  assert.equal(resolveFund(withDisabledPref, { defaultFundId: 2 }), 1)
  assert.equal(isPreferredFundAvailable(withDisabledPref, { defaultFundId: 2 }), false)

  // 偏好账户不存在（如删除或跨企业 ID）：不沿用，回退系统默认
  assert.equal(resolveFund(funds, { defaultFundId: 999 }), 1)
  assert.equal(isPreferredFundAvailable(funds, { defaultFundId: 999 }), false)

  // 系统默认账户自身停用时，回退到第一个可用账户
  const defaultDisabled = [
    { id: 1, name: '现金', is_default: true, active: false },
    { id: 2, name: '微信收款', is_default: false, active: true },
    { id: 3, name: '支付宝', is_default: false, active: true },
  ]
  assert.equal(resolveFund(defaultDisabled, null), 2)
  assert.equal(resolveFund(defaultDisabled, 1), 2)
  assert.equal(systemDefaultFund(defaultDisabled)?.id, 2)

  // 全部账户停用或列表为空：返回 null
  assert.equal(resolveFund([{ id: 1, name: '现金', is_default: true, active: false }], 1), null)
  assert.equal(resolveFund([], 1), null)

  // 重复行去重与分库大 ID 支持（N * 10^12 + 1001）
  const shardId = 1_000_000_001_001
  const dupFunds = [
    { id: shardId, name: '分库微信', is_default: false, active: true },
    { id: shardId, name: '分库微信重复', is_default: false, active: true },
    { id: 1, name: '现金', is_default: true, active: true },
  ]
  assert.equal(usableFunds(dupFunds).length, 2)
  assert.equal(resolveFund(dupFunds, { defaultFundId: shardId }), shardId)

  // 表单校验阻止提交已停用或不存在的账户
  const rejected = validatePreferences(
    { title: '1号机', defaultFundId: 2, promptPrint: false, autoPrint: false, autoFocusScan: true },
    withDisabledPref,
  )
  assert.equal(rejected.ok, false)
  if (!rejected.ok) assert.match(rejected.error, /停用|不可用/)

  const restored = validatePreferences(
    { title: '1号机', defaultFundId: null, promptPrint: true, autoPrint: false, autoFocusScan: false },
    withDisabledPref,
  )
  assert.equal(restored.ok, true)
  if (restored.ok) {
    assert.deepEqual(restored.value, {
      title: '1号机',
      defaultFundId: null,
      promptPrint: true,
      autoPrint: false,
      autoFocusScan: false,
    })
  }
})

test('隐私模式与存储异常：不抛出未捕获异常，写入失败如实返回 false', (t) => {
  // 场景 1：访问 localStorage 属性本身即抛出 SecurityError
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    get() {
      throw new Error('SecurityError: storage denied in private mode')
    },
    configurable: true,
  })
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'localStorage', original)
    else delete globalThis.localStorage
  })

  assert.deepEqual(readPreferences(scopeA), DEFAULT_POS_PREFERENCES)
  assert.equal(savePreferences(scopeA, { title: '前台' }), false)
  assert.equal(clearPreferences(scopeA), false)

  // 场景 2：显式传入 null 存储（无存储可用）
  assert.deepEqual(readPreferences(scopeA, null), DEFAULT_POS_PREFERENCES)
  assert.equal(savePreferences(scopeA, { title: '前台' }, null), false)

  // 场景 3：getItem / setItem / removeItem 分别抛错（如配额满）
  const throwingStore = {
    getItem() { throw new Error('blocked') },
    setItem() { throw new Error('QuotaExceededError') },
    removeItem() { throw new Error('blocked') },
  }
  assert.deepEqual(readPreferences(scopeA, throwingStore), DEFAULT_POS_PREFERENCES)
  assert.equal(savePreferences(scopeA, { title: '前台' }, throwingStore), false)
  assert.equal(savePreferences(scopeA, DEFAULT_POS_PREFERENCES, throwingStore), false)
  assert.equal(clearPreferences(scopeA, throwingStore), false)
})

test('损坏数据容错：非法 JSON、版本不符、字段类型错误和原型污染均安全回退', (t) => {
  const { map } = fakeStorage(t)
  const key = preferencesKey(scopeA)
  assert.ok(key)

  // 各类损坏字符串与非对象结构
  for (const broken of ['{', '', 'null', '[]', '123', '"hello"', '{"v":999}', '{"v":1,"scope":null}']) {
    map.set(key, broken)
    assert.deepEqual(readPreferences(scopeA), DEFAULT_POS_PREFERENCES)
  }

  // 合法版本与作用域下，个别字段类型损坏时严格回退默认值（不做字符串真值转换）
  map.set(key, JSON.stringify({
    v: POS_PREFERENCES_VERSION,
    scope: { server: 'https://pos-a.example.com', companyId: 1, accountId: 10 },
    title: '超长标题'.repeat(20) + '\n\r',
    defaultFundId: '2',
    promptPrint: 'true',
    autoPrint: 'true',
    autoFocusScan: 'false',
  }))
  const recovered = readPreferences(scopeA)
  assert.equal(Array.from(recovered.title).length, MAX_TITLE_LENGTH)
  assert.equal(recovered.defaultFundId, null)
  assert.equal(recovered.promptPrint, false)
  assert.equal(recovered.autoPrint, false, '没写清楚的不能当成要自动打印')
  assert.equal(recovered.autoFocusScan, true)

  // 非法数值 ID（负数、小数、0）被清洗为 null
  for (const badId of [0, -1, 1.5, Number.POSITIVE_INFINITY]) {
    assert.equal(sanitizePreferences({ defaultFundId: badId }).defaultFundId, null)
  }

  // 原型污染载荷不影响全局原型且不带出额外键
  map.set(
    key,
    '{"v":1,"scope":{"server":"https://pos-a.example.com","companyId":1,"accountId":10},"title":"收银","defaultFundId":2,"promptPrint":true,"autoFocusScan":false,"__proto__":{"polluted":true}}',
  )
  const safe = readPreferences(scopeA)
  assert.deepEqual(safe, { title: '收银', defaultFundId: 2, promptPrint: true, autoPrint: false, autoFocusScan: false })
  assert.equal(({}).polluted, undefined)
})

test('提交锁阻止重复保存，并在完成或失败后正确释放状态', async () => {
  const guard = createSubmitGuard()
  let calls = 0
  let release
  const gate = new Promise((r) => { release = r })

  const first = guard.run(async () => {
    calls += 1
    await gate
    return true
  })
  assert.equal(guard.busy, true)

  // 并发重复点击被阻止
  const duplicate = await guard.run(async () => {
    calls += 1
    return true
  })
  assert.deepEqual(duplicate, { ran: false })
  assert.equal(calls, 1)

  release()
  assert.deepEqual(await first, { ran: true, value: true })
  assert.equal(guard.busy, false)

  // 抛错后锁正常释放，允许重试
  await assert.rejects(() => guard.run(async () => { throw new Error('保存失败') }), /保存失败/)
  assert.equal(guard.busy, false)

  const retry = await guard.run(() => 'ok')
  assert.deepEqual(retry, { ran: true, value: 'ok' })
})
