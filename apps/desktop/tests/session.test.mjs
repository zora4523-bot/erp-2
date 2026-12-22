import assert from 'node:assert/strict'
import test from 'node:test'
import { json, load, meOf, offline, TOKEN, world } from './fake.mjs'

const { checkOrigin, Http, Broken } = load('http')
const { OPS, resolve, Refused } = load('ops')

test('服务器地址：正式包只认 HTTPS 根地址，测试包才能连本机', () => {
  assert.equal(checkOrigin('https://erp.example', false), 'https://erp.example')
  assert.equal(checkOrigin('http://127.0.0.1:8000', true), 'http://127.0.0.1:8000')
  for (const bad of ['http://127.0.0.1:8000', 'http://erp.example', 'https://erp.example/', 'https://erp.example/a', 'https://u:p@erp.example', 'ftp://erp.example', 'x']) assert.throws(() => checkOrigin(bad, false), bad)
  for (const bad of ['http://localhost:8000', 'http://10.0.0.2:8000', 'http://erp.example']) assert.throws(() => checkOrigin(bad, true), bad)
})

test('请求：只走 /api/，不带 Cookie，不跟随跳转，超过大小就停', async () => {
  let init
  const http = (r) => new Http('https://erp.example', async (_u, i) => ((init = i), typeof r === 'function' ? r(i) : r))
  await http(json({})).send({ method: 'GET', path: '/api/x', headers: {} })
  assert.deepEqual([init.credentials, init.redirect, init.cache], ['omit', 'manual', 'no-store'])
  await assert.rejects(http(json({})).send({ method: 'GET', path: 'https://evil.example/api/', headers: {} }))
  const why = async (r, more = {}) => { try { await http(r).send({ method: 'GET', path: '/api/x', headers: {}, ...more }) } catch (e) { assert.ok(e instanceof Broken, String(e)); return e.why } }
  assert.equal(await why(new Response(null, { status: 302, headers: { location: 'https://evil.example' } })), 'redirect')
  assert.equal(await why(new Response('x'.repeat(100)), { limit: 50 }), 'too_large')
  assert.equal(await why(offline), 'network')
  const hang = (i) => new Promise((_, no) => i.signal.addEventListener('abort', () => no(i.signal.reason)))
  assert.equal(await why(hang, { timeout: 20 }), 'timeout')
  assert.equal(await why(hang, { signal: AbortSignal.timeout(10) }), 'aborted')
})

test('页面只能点清单里的操作，参数多一个都不收', () => {
  const no = (op, kinds, args) => assert.throws(() => resolve(op, kinds, args), Refused, JSON.stringify([op, args]))
  no('GET /nope', ['read'])
  no('__proto__', ['read'])
  no('constructor', ['read'])
  no('POST /docs', ['read'], { body: '{}' })
  no('GET /docs/{ref}', ['read'], { path: { ref: '../platform' } })
  no('GET /docs/{ref}', ['read'], { path: { ref: '1/act' } })
  no('GET /docs/{ref}', ['read'], {})
  no('GET /docs/{ref}', ['read'], { path: { ref: '1' }, headers: {} })
  no('GET /products', ['read'], { query: { evil: '1' } })
  no('GET /products', ['read'], { query: { q: 1 } })
  no('GET /products', ['read'], { body: '{}' })
  no('POST /docs', ['write'], { body: '[]' })
  no('POST /docs', ['write'], { body: '{"x":"' + 'x'.repeat(2 * 1024 * 1024) + '"}' })
  no('POST /docs', ['write'], { body: JSON.stringify({ lines: Array(501).fill({}) }) })
  assert.equal(resolve('GET /products', ['read'], { query: { q: '水&x=1' } }).path, '/api/products?q=%E6%B0%B4%26x%3D1')
  assert.equal(resolve('GET /docs/{ref}', ['read'], { path: { ref: '12' } }).path, '/api/docs/12')
})

test('登录类操作不能当业务接口点；平台管理、注册和云打印根本不在清单里', () => {
  const kinds = [...new Set(Object.values(OPS).map((o) => o.kind))].filter((k) => k !== 'identity')
  for (const [op, { kind }] of Object.entries(OPS)) {
    if (kind === 'identity') assert.throws(() => resolve(op, kinds, {}), Refused, op)
    else assert.doesNotMatch(op, / \/(login|logout|choose|join|password|me|session)$/, op)
    assert.doesNotMatch(op, / \/(signup|platform|ops|print|desktop|pair|client-error)\b/, op)
  }
  assert.ok(Object.keys(OPS).length > 100)
})

test('登录：凭证留在主进程，哪个答复里都没有；每个请求标明端、版本、企业和账套', async (t) => {
  const w = await world(t, { 'GET /api/home': json({ token: 'x', n: 1 }) }, { signIn: false })
  assert.deepEqual(await w.session.login('13800000000', 'pw'), { status: 200, body: { ok: true } })
  const me = await w.session.me()
  assert.ok(!JSON.stringify(me).includes(TOKEN) && !('session_epoch' in me.body))
  await w.session.call({ method: 'GET', path: '/api/home' })
  const { headers } = w.log.at(-1)
  assert.equal(headers.Authorization, 'Bearer ' + TOKEN)
  assert.equal(headers['X-ERP-App'], 'windows')
  assert.equal(headers['X-ERP-Context'], '1/7')
  assert.equal(headers['X-ERP-Book'], '3')
  assert.equal(headers['X-ERP-Epoch'], '1')
  assert.ok(!JSON.stringify(w.session.identity).includes(TOKEN))
})

test('没进企业不能查业务', async (t) => {
  const w = await world(t, {}, { signIn: false })
  await assert.rejects(w.session.call({ method: 'GET', path: '/api/home' }))
  assert.equal(w.log.length, 0)
})

test('切企业：要对上服务器给的代次和目标，旧企业迟到的答复作废', async (t) => {
  let release
  const w = await world(t, {
    'GET /api/home': () => new Promise((r) => (release = () => r(json({ shop: '甲店' })))),
    'POST /api/choose': json({ session_epoch: 2, session_company: 8 }),
  })
  const late = w.session.call({ method: 'GET', path: '/api/home' })
  const failed = assert.rejects(late, /登录状态已改变/)
  assert.equal((await w.session.choose(8)).status, 200)
  assert.equal(w.sent('POST /api/choose')[0].body.expected_company, 7)
  assert.equal(w.session.identity, null)
  release()
  await failed
  w.table['GET /api/me'] = json(meOf(8, { session_epoch: 2 }))
  await w.session.me()
  assert.equal(w.session.identity.company, 8)
  assert.equal(w.log.at(-1).headers['X-ERP-Epoch'], '2')
})

test('旧登录迟到的 401 不会把新登录踢掉', async (t) => {
  let release
  const w = await world(t, { 'GET /api/home': () => new Promise((r) => (release = () => r(json({ error: '请先登录' }, 401)))) })
  const late = assert.rejects(w.session.call({ method: 'GET', path: '/api/home' }))
  await w.session.login('13800000000', 'pw')
  await w.session.me()
  w.events.length = 0
  release()
  await late
  assert.ok(w.session.signedIn)
  assert.deepEqual(w.events, [])
})

test('切换没有收到答复：不猜停在哪家，丢掉登录', async (t) => {
  for (const reply of [undefined, json({ error: '忙' }, 503), new Response('<html>'), json({ session_epoch: 2, session_company: 9 }), json({ error: '变了', code: 'scope_changed' }, 409)]) {
    const w = await world(t, { 'POST /api/choose': reply })
    assert.equal((await w.session.choose(8)).status, 401)
    assert.equal(w.session.signedIn, false)
    assert.ok(w.events.includes('signed_out'))
    await new Promise((r) => setTimeout(r))
    assert.equal(w.sent('POST /api/logout').length, 1)
  }
})

test('切到一半锁屏：请求马上取消，再晚回来的答复也不能把登录和企业变回来', async (t) => {
  for (const reply of [json({ error: '你不在这家企业' }, 403), json({ session_epoch: 2, session_company: 8 }), new Response('<html>'), json({ error: '变了', code: 'scope_changed' }, 409)]) {
    let release
    const w = await world(t, { 'POST /api/choose': () => new Promise((r) => (release = () => r(reply.clone()))) })          // 假的网络不理会取消，模拟答复已经在路上
    const late = assert.rejects(w.session.choose(8), /登录状态已改变/)
    assert.equal(w.session.moving, true)
    void w.session.logout()
    assert.equal(w.sent('POST /api/choose')[0].init.signal.aborted, true)
    // 别人这时已经登录进来了
    await w.session.login('13900000000', 'pw')
    await w.session.me()
    const now = w.session.identity, events = w.events.length
    release()
    await late
    assert.deepEqual([w.session.signedIn, w.session.identity, w.session.moving, w.events.length], [true, now, false, events])
  }
})

test('登录到一半锁屏：不能锁着屏把登录做完', async (t) => {
  let release
  const w = await world(t, { 'POST /api/login': () => new Promise((r) => (release = () => r(json({ token: TOKEN, session_epoch: 1, session_company: 7 })))) }, { signIn: false })
  const late = assert.rejects(w.session.login('13800000000', 'pw'), /登录状态已改变/)
  assert.deepEqual([w.session.signedIn, w.session.moving], [false, true])
  await w.session.logout()
  release()
  await late
  assert.deepEqual([w.session.signedIn, w.session.moving, w.events], [false, false, ['signed_out']])
})

test('服务器明确不让切：留在原企业', async (t) => {
  const w = await world(t, { 'POST /api/choose': json({ error: '你不在这家企业' }, 403) })
  assert.equal((await w.session.choose(8)).body.error, '你不在这家企业')
  assert.equal(w.session.identity.company, 7)
})

test('账套恢复或企业变了，整个窗口重来；身份对不上就重新登录', async (t) => {
  const w = await world(t)
  const restored = meOf()
  restored.company.generation = 4
  w.table['GET /api/me'] = json(restored)
  await assert.rejects(w.session.me())
  assert.ok(w.events.includes('scope'))
  const w2 = await world(t)
  w2.table['GET /api/me'] = json(meOf(7, { session_epoch: 5 }))
  assert.equal((await w2.session.me()).status, 401)
  assert.equal(w2.session.signedIn, false)
})

test('退出：本机马上清空，注销没送到要如实说', async (t) => {
  const w = await world(t, { 'POST /api/logout': offline })
  const told = w.session.logout()
  assert.equal(w.session.signedIn, false)
  assert.equal(w.session.identity, null)
  assert.equal(await told, false)
})

test('版本太旧：记下要升到哪一版', async (t) => {
  const w = await world(t, { 'GET /api/home': json({ error: '请升级', need: '1.2.0' }, 426) })
  await w.session.call({ method: 'GET', path: '/api/home' })
  assert.deepEqual([w.events.at(-1), w.session.need], ['upgrade', '1.2.0'])
})
