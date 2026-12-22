import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { crypto, folder, json, KEY, load, meOf, offline, world } from './fake.mjs'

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
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': () => json(++n < 2 ? { state: 'unknown' } : { state: 'found', id: 5, no: 'XS-1', status: 'draft' }) })
  const r = await w.save()
  assert.deepEqual([r.status, r.body.id, r.body.repeated], [200, 5, true])
  assert.equal(w.sent('POST /api/docs').length, 1)
  assert.deepEqual(w.sent('POST /api/desktop/lookup')[0].body, { kind: 'doc', key: KEY })
  assert.equal(w.open().length, 0)
})

test('没有可信的答复都算不知道：断网、503、网页、408，一次都不自动重发', async (t) => {
  await Promise.all([undefined, json({ error: '忙', code: 'retry' }, 503), new Response('<html>ok</html>'), json({ error: '超时' }, 408), new Response('bad gateway', { status: 502 }), new Response('blocked', { status: 403 })].map(async (reply) => {
    const w = await desk(t, { 'POST /api/docs': reply, 'POST /api/desktop/lookup': json({ state: 'unknown' }) })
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
  const w = await desk(t, { 'POST /api/docs': offline, 'POST /api/desktop/lookup': json({ state: 'found', id: 5 }) })
  const entry = { id: 'x', scope: w.session.scope, book: '2', kind: 'doc', key: KEY, op: 'POST /docs' }
  assert.equal(await w.writes.lookup(entry), null)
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
    b.open(E)
    assert.equal(new Ledger(dir, crypto).unsettled('s').length, 1)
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
