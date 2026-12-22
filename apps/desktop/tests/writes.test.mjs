import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { crypto, folder, found, json, KEY, load, meOf, offline, world } from './fake.mjs'

const { Writes } = load('writes'), { Ledger, Damaged } = load('ledger'), { XLSX } = load('files')

async function desk(t, routes) {
  const w = await world(t, routes), drafts = []
  const writes = new Writes(w.session, w.ledger, { draft: { sent: () => drafts.push('sent'), back: () => drafts.push('back'), done: () => drafts.push('done') }, changed: () => {} })
  const save = (body = { key: KEY, approve: false, lines: [] }, op = 'POST /docs', path) => writes.submit(writes.begin(op).body.handle, { ...(path ? { path } : {}), body: JSON.stringify(body) })
  return { ...w, writes, drafts, save, open: () => w.ledger.unsettled(w.session.scope) }
}
const state = (w) => JSON.parse(crypto.decrypt(readFileSync(join(w.dir, 'records', 'pending.bin')))).entries.map((e) => e.state)

test('存成功：发一次，记成已完成，记录里没有单据内容', async (t) => {
  const w = await desk(t, { 'POST /api/docs': json({ id: 5, no: 'XS-1' }) })
  assert.equal((await w.save({ key: KEY, note: '机密备注', lines: [{ price: 12.34 }] })).body.id, 5)
  assert.equal(w.sent('POST /api/docs').length, 1)
  assert.deepEqual(state(w), ['done'])
  assert.deepEqual(w.drafts, ['sent', 'done'])
  const raw = crypto.decrypt(readFileSync(join(w.dir, 'records', 'pending.bin')))
  assert.ok(!raw.includes('机密备注') && !raw.includes('12.34'))
})

test('发出去之前已经登记在磁盘上；登记不了就不发', async (t) => {
  let seen
  const w = await desk(t, { 'POST /api/docs': () => ((seen = state(w)), json({ id: 5 })) })
  await w.save()
  assert.deepEqual(seen, ['sending'])
  w.ledger.damaged = true
  await assert.rejects(w.save({ key: KEY.replace('0', '1') }), Damaged)
  assert.equal(w.sent('POST /api/docs').length, 1)
})

test('服务器明确回绝：草稿放回来，不进待核对', async (t) => {
  const w = await desk(t, { 'POST /api/docs': json({ error: '库存不足' }, 422) })
  assert.equal((await w.save()).body.error, '库存不足')
  assert.deepEqual(w.drafts, ['sent', 'back'])
  assert.equal(w.open().length, 0)
})

test('断网但其实存上了：按原编号查到就算成功，不重发', async (t) => {
  let n = 0
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': () => (++n < 2 ? json({ state: 'not_found' }) : found({ id: 5, no: 'XS-1', status: 'draft' })) })
  const r = await w.save()
  assert.deepEqual([r.status, r.body.id, r.body.repeated], [200, 5, true])
  assert.equal(w.sent('POST /api/docs').length, 1)
  assert.deepEqual(w.sent('POST /api/desktop/lookup')[0].body, { kind: 'doc', key: KEY })
  assert.equal(w.open().length, 0)
})

test('没有可信的答复都算不知道：断网、503、网页、408，一次都不自动重发', async (t) => {
  await Promise.all([undefined, json({ error: '忙', code: 'retry' }, 503), new Response('<html>ok</html>'), json({ error: '超时' }, 408), new Response('bad gateway', { status: 502 }), new Response('blocked', { status: 403 })].map(async (reply) => {
    const w = await desk(t, { 'POST /api/docs': reply, 'POST /api/desktop/lookup': json({ state: 'not_found' }) })
    const r = await w.save()
    assert.deepEqual([r.status, r.body.code], [0, 'unsettled'])
    assert.equal(w.sent('POST /api/docs').length, 1)
    assert.deepEqual(w.open().map((e) => e.state), ['unknown'])
    // 同一张再点一次：只查，不发
    const again = await w.save()
    assert.deepEqual([again.status, again.body.code], [409, 'unsettled'])
    assert.equal(w.sent('POST /api/docs').length, 1)
  }))
})

test('没有编号的操作：同一个对象上次没弄清楚就停住，记下结论以后才能再来', async (t) => {
  const w = await desk(t, { 'POST /api/docs/9/act': offline, 'POST /api/docs/8/act': json({ id: 8 }) })
  assert.equal((await w.save({ do: 'approve' }, 'POST /docs/{ref}/act', { ref: '9' })).body.code, 'unsettled')
  assert.equal((await w.save({ do: 'approve' }, 'POST /docs/{ref}/act', { ref: '9' })).status, 409)
  assert.equal((await w.save({ do: 'approve' }, 'POST /docs/{ref}/act', { ref: '8' })).status, 200)
  assert.equal(w.sent('POST /api/docs/9/act').length, 1)
  assert.equal(w.sent('POST /api/desktop/lookup').length, 0)
  w.ledger.resolve(w.open()[0].id, 'not_done')
  await w.save({ do: 'approve' }, 'POST /docs/{ref}/act', { ref: '9' })
  assert.equal(w.sent('POST /api/docs/9/act').length, 2)
})

test('结果不明以后改了内容再提交：不能说存上了，请他去那张单上改', async (t) => {
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': json({ state: 'not_found' }) })
  await w.save({ key: KEY, approve: false, lines: [{ qty: '1', ago: 0 }] })
  w.table['POST /api/desktop/lookup'] = found({ id: 5, no: 'XS-1', status: 'draft' })
  const r = await w.save({ key: KEY, approve: true, lines: [{ qty: '10', ago: 0 }] })
  assert.deepEqual([r.status, r.body.code, r.body.id, r.body.no], [409, 'repeated', 5, 'XS-1'])
  assert.match(r.body.error, /没有存进去/)
  assert.equal(w.sent('POST /api/docs').length, 1)
  // 内容没变，只是“多久以前数的”往前走了：就是同一份
  const b = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': json({ state: 'not_found' }) })
  await b.save({ key: KEY, lines: [{ qty: '1', ago: 0 }] })
  b.table['POST /api/desktop/lookup'] = found({ id: 5, no: 'XS-1', status: 'draft' })
  assert.deepEqual((await b.save({ key: KEY, lines: [{ qty: '1', ago: 7.5 }] })).body, { id: 5, no: 'XS-1', status: 'draft', repeated: true })
})

test('第一份记成“没存上”以后改了再交，又断网：查到的可能是第一份，也不能说这次存上了', async (t) => {
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': json({ state: 'not_found' }) })
  await w.save({ key: KEY, lines: [{ qty: '1' }] })
  w.ledger.resolve(w.open()[0].id, 'not_done')
  w.table['POST /api/desktop/lookup'] = found({ id: 5, no: 'XS-1' })
  assert.equal((await w.save({ key: KEY, lines: [{ qty: '10' }] })).body.code, 'repeated')
  // 前一次是被服务器明确回绝的，就不可能是它
  const b = await desk(t, { 'POST /api/docs': json({ error: '库存不足' }, 422), 'POST /api/desktop/lookup': found({ id: 5, no: 'XS-1' }) })
  await b.save({ key: KEY, lines: [{ qty: '99' }] })
  b.table['POST /api/docs'] = offline
  assert.equal((await b.save({ key: KEY, lines: [{ qty: '10' }] })).status, 200)
})

test('查到以后给页面的就是服务器那份答复：收银有实收和积分，储值给的是收款编号', async (t) => {
  const w = await desk(t, { 'POST /api/retail/checkout': offline, 'POST /api/desktop/lookup': found({ id: 5, no: 'LS-1', status: 'done', paid: '4', points: '4' }) })
  assert.deepEqual((await w.save({ key: KEY }, 'POST /retail/checkout')).body, { id: 5, no: 'LS-1', status: 'done', paid: '4', points: '4', repeated: true })
  const b = await desk(t, { 'POST /api/wallet': offline, 'POST /api/desktop/lookup': found({ id: 9, voucher: 7 }, 7) })
  assert.deepEqual((await b.save({ key: KEY }, 'POST /wallet')).body, { id: 9, voucher: 7, repeated: true })
})

test('没查成、没权限、没查到是三回事', async (t) => {
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': json({ state: 'not_found' }) })
  await w.save()
  const look = (r) => { w.table['POST /api/desktop/lookup'] = r; return w.writes.lookup(w.open()[0]) }
  assert.deepEqual(await look(json({ state: 'not_found' })), { state: 'not_found' })
  assert.deepEqual(await look(json({ state: 'forbidden' })), { state: 'forbidden' })
  for (const bad of [offline, json({ error: '忙', code: 'retry' }, 503), new Response('<html>'), json({ state: '看不懂' })]) assert.equal((await look(bad)).state, 'failed')
  assert.equal((await look(offline)).error, '网络不通，请检查网络后再试')
  assert.equal(w.open().length, 1)
})

test('同一张单有一样没弄清楚，别的动作也停住：审核、修改、打印，收付款的核销和作废', async (t) => {
  const w = await desk(t, { 'POST /api/docs/9/act': offline, 'PUT /api/docs/9': json({ id: 9 }), 'PUT /api/docs/8': json({ id: 8 }), 'POST /api/exchanges/9/act': json({ id: 9 }), 'POST /api/cash/3/settle': offline, 'POST /api/cash/3/void': json({ ok: true }), 'POST /api/wallet/3/void': json({ ok: true }) })
  await w.save({ do: 'approve' }, 'POST /docs/{ref}/act', { ref: '9' })
  assert.equal((await w.save({ note: 'x' }, 'PUT /docs/{ref}', { ref: '9' })).body.code, 'unsettled')
  assert.equal((await w.save({ do: 'void' }, 'POST /exchanges/{ref}/act', { ref: '9' })).body.code, 'unsettled')
  assert.equal((await w.save({ note: 'x' }, 'PUT /docs/{ref}', { ref: '8' })).status, 200)
  await w.save({}, 'POST /cash/{ref}/settle', { ref: '3' })
  for (const op of ['POST /cash/{ref}/void', 'POST /wallet/{ref}/void']) assert.equal((await w.save({}, op, { ref: '3' })).body.code, 'unsettled')
  assert.deepEqual(['PUT /api/docs/9', 'POST /api/cash/3/void', 'POST /api/wallet/3/void'].map((x) => w.sent(x).length), [0, 0, 0])
  // 打印没弄清楚也一样
  const b = await desk(t, { 'PUT /api/docs/9': json({ id: 9 }) })
  const task = b.ledger.open({ scope: b.session.scope, book: '3', op: 'PRINT', title: '打印单据', target: '/docs/9' })
  assert.equal((await b.save({}, 'PUT /docs/{ref}', { ref: '9' })).body.code, 'sending')
  b.ledger.close(task, 'unknown')
  assert.match((await b.save({}, 'PUT /docs/{ref}', { ref: '9' })).body.error, /核实出纸/)
  b.ledger.resolve(task, 'done')
  assert.equal((await b.save({}, 'PUT /docs/{ref}', { ref: '9' })).status, 200)
})

test('连点两下：第二下不发；句柄用过就作废；换了登录不能用旧句柄', async (t) => {
  let release
  const w = await desk(t, { 'POST /api/docs': () => new Promise((r) => (release = () => r(json({ id: 5 })))) })
  const { handle } = w.writes.begin('POST /docs').body, body = { body: JSON.stringify({ key: KEY }) }
  const first = w.writes.submit(handle, body)
  await assert.rejects(w.writes.submit(handle, body), /已经提交过/)
  assert.equal((await w.save({ key: KEY })).body.code, 'sending')
  assert.equal(w.writes.active, 1)
  release()
  assert.equal((await first).status, 200)
  assert.equal(w.writes.active, 0)
  const old = w.writes.begin('POST /docs').body.handle
  w.session.logout()
  await assert.rejects(w.writes.submit(old, body), /登录状态已改变/)
})

test('缺编号、自己记打印次数、写操作当查询用，都不收', async (t) => {
  const w = await desk(t, {})
  await assert.rejects(w.save({ lines: [] }), /缺少单据编号/)
  await assert.rejects(w.save({ do: 'printed' }, 'POST /docs/{ref}/act', { ref: '9' }), /打印任务/)
  assert.throws(() => w.writes.begin('GET /home'))
  assert.throws(() => w.writes.begin('toString'))
  assert.equal(w.log.length, 2)
})

test('提交后锁屏：迟到的结果记在原企业名下，另一家看不到', async (t) => {
  let release
  const w = await desk(t, { 'POST /api/docs': () => new Promise((r) => (release = () => r(json({ id: 5 })))) })
  const scope = w.session.scope, sending = w.save()
  await new Promise((r) => setTimeout(r))
  assert.equal(w.ledger.unsettled(scope).length, 1)
  assert.equal(w.ledger.unsettled(scope.replace('|7', '|8')).length, 0)
  w.session.logout()
  release()
  await sending
  assert.equal(w.ledger.unsettled(scope).length, 0)
})

test('账套恢复过：按编号查不准，不查也不结案', async (t) => {
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': found({ id: 5 }) })
  const entry = { id: 'x', scope: w.session.scope, book: '2', kind: 'doc', key: KEY, op: 'POST /docs' }
  assert.equal((await w.writes.lookup(entry)).state, 'failed')
  assert.equal(w.sent('POST /api/desktop/lookup').length, 0)
})

test('导入文件要登记，图片不用', async (t) => {
  const w = await desk(t, { 'POST /api/products/import': json({ count: 3 }) })
  const op = 'POST /products/import'
  const r = await w.writes.upload(op, {}, { name: 'a.xlsx', bytes: new ArrayBuffer(8) }, () => XLSX)
  assert.equal(r.status, 200)
  assert.deepEqual(state(w), ['done'])
  await assert.rejects(w.writes.upload(op, {}, { name: 'a.xlsx', bytes: new ArrayBuffer(8) }, () => { throw new Error('不是工作簿') }))
})

// ---------- 记录文件 ----------

const E = { scope: 's', book: '3', op: 'POST /docs', title: '开单', target: '/docs' }
test('强杀以后再打开：还在路上的变成待核对，弄清楚的留 7 天', (t) => {
  const dir = folder(t)
  let now = Date.parse('2026-12-01')
  const a = new Ledger(dir, crypto, () => now), id = a.open({ ...E, key: KEY }), done = a.open(E)
  a.close(done, 'done')
  assert.deepEqual(new Ledger(dir, crypto, () => now).unsettled('s').map((e) => [e.id, e.state]), [[id, 'unknown']])
  now += 8 * 86_400_000
  const later = new Ledger(dir, crypto, () => now)
  assert.equal(later.get(done, 's'), undefined)
  assert.ok(later.blocking('s', E.op, E.target, KEY))
  later.resolve(id, 'done')
  assert.equal(later.unsettled('s').length, 0)
})

test('结果记不进磁盘：马上在内存里认下来，照样能查能结案；重启后只会更保守', (t) => {
  const dir = folder(t)
  let full = false
  const flaky = { decrypt: crypto.decrypt, encrypt: (x) => { if (full) throw new Error('磁盘满了'); return crypto.encrypt(x) } }
  const a = new Ledger(dir, flaky), one = a.open({ ...E, key: KEY }), two = a.open(E)
  full = true
  a.close(one, 'unknown'), a.close(two, 'done')
  assert.deepEqual(a.unsettled('s').map((e) => [e.id, e.state]), [[one, 'unknown']])
  assert.throws(() => a.resolve(one, 'done'), /磁盘满/)          // 人下的结论没存住要说
  assert.equal(a.unsettled('s').length, 1)
  const b = new Ledger(dir, flaky)          // 这时重启：不能因为写不进去就打不开
  assert.deepEqual([b.damaged, b.unsettled('s').map((e) => e.state)], [false, ['unknown', 'unknown']])
  full = false
  a.resolve(one, 'done')
  assert.equal(new Ledger(dir, flaky).unsettled('s').length, 0)
})

test('重新开始：前一代还打得开就把没弄清楚的接过来；加密用不了时一个文件都不动', (t) => {
  const dir = folder(t), a = new Ledger(dir, crypto), id = a.open({ ...E, key: KEY })
  a.close(a.open(E), 'done')
  writeFileSync(join(dir, 'pending.bin'), 'garbage')
  let broken = true
  const b = new Ledger(dir, { decrypt: crypto.decrypt, encrypt: (x) => { if (broken) throw new Error('凭证保护不可用'); return crypto.encrypt(x) } })
  const before = readdirSync(dir)
  assert.throws(() => b.reset(), /凭证保护/)
  assert.deepEqual([readdirSync(dir), b.damaged], [before, true])
  broken = false
  b.reset()
  assert.ok(b.unsettled('s').some((e) => e.id === id && e.state === 'unknown'))
})

test('记录打不开、版本更新、换文件时断电：都停住，不当成没有待核对', (t) => {
  for (const spoil of [(f) => writeFileSync(f, 'garbage'), (f) => writeFileSync(f, crypto.encrypt('{"schemaVersion":2,"entries":[]}')), (f) => writeFileSync(f, ''), (f) => rmSync(f)]) {
    const dir = folder(t), a = new Ledger(dir, crypto)
    a.open(E), a.open(E)
    spoil(join(dir, 'pending.bin'))
    const b = new Ledger(dir, crypto)
    assert.equal(b.damaged, true)
    assert.throws(() => b.open(E), Damaged)
    b.reset()
    assert.equal(b.damaged, false)
    assert.ok(readdirSync(dir).some((f) => f.startsWith('damaged-')))       // 坏文件留着
    const n = b.unsettled('s').length          // 从前一代接过来的
    b.open(E)
    assert.equal(new Ledger(dir, crypto).unsettled('s').length, n + 1)
  }
})

test('以后版本加的字段原样留着；临时文件不留下', (t) => {
  const dir = folder(t)
  writeFileSync(join(dir, 'pending.bin'), crypto.encrypt(JSON.stringify({ schemaVersion: 1, later: { a: 1 }, entries: [{ ...E, id: 'old', at: new Date().toISOString(), state: 'unknown', extra: 'keep' }] })))
  const a = new Ledger(dir, crypto)
  a.open(E)
  const saved = JSON.parse(crypto.decrypt(readFileSync(join(dir, 'pending.bin'))))
  assert.deepEqual([saved.later, saved.entries[0].extra], [{ a: 1 }, 'keep'])
  assert.ok(!existsSync(join(dir, 'pending.tmp')))
})
