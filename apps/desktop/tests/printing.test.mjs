import assert from 'node:assert/strict'
import test, { mock } from 'node:test'
import { json, load, meOf, offline, world } from './fake.mjs'

const { dispatch, Printing, sheetData } = load('printing'), { Reminders } = load('reminders')
const VIEW = { size: 'a4', template: 'standard', title: '', terms: '', footer: '', prices: true, debt: false, attributes: false, sizes: false, large: false, since: '', until: '', returns: false }
const SRC = { kind: 'doc', ref: '9', view: VIEW }
const DOC = { id: 9, type: 'sale', no: 'XS-9', status: 'done', total: '14.00', party_balance: '88.00', profit: '5', lines: [{ n: 1, name: '水', qty: '3', price: '2', amount: '6', cost: '1', batches: [{ batch: 'B1', cost: '1' }] }] }
const flush = () => new Promise((r) => setTimeout(r))

async function shop(t, { answer = [true, ''], routes = {}, paired } = {}) {
  const w = await world(t, { 'GET /api/docs/9': json(DOC), 'POST /api/docs/9/act': json({ id: 9, printed: 1 }), ...routes }), papers = []
  let done
  const printing = new Printing({
    session: w.session, ledger: w.ledger, changed: () => {}, confirm: async () => true,
    paired: paired ?? (async () => ({ name: 'HP', key: 'HP' })),
    paint: async (sheet) => ({ send: (mode, queue, cb) => (papers.push({ sheet, mode, queue, open: () => w.ledger.unsettled(w.session.scope).length }), (done = cb), answer && cb(...answer)), close: () => {} }),
  })
  const print = async (job = { mode: 'system' }, src = SRC) => { const p = await printing.preview(src); return p.status === 200 ? printing.submit(p.body.id, job) : p }
  return { ...w, printing, papers, print, call: (...a) => done(...a), counted: () => w.sent('POST /api/docs/9/act'), open: () => w.ledger.unsettled(w.session.scope) }
}

test('打印机的回音：只认第一次；直接打 30 秒没有回音转人工，第 40 秒再来不算', async () => {
  const stop = new AbortController(), cb = []
  let fire
  const later = (fn, ms) => (assert.equal(ms, 30_000), (fire = fn), () => {})
  const p = dispatch('direct', (d) => cb.push(d), stop.signal, later)
  fire()
  cb[0](true, '')
  assert.equal(await p, 'unknown')
  const system = await dispatch('system', (d) => (d(false, 'Print job canceled'), d(true, '')), stop.signal, () => assert.fail('系统对话框不计时'))
  assert.equal(system, 'cancelled')
  assert.equal(await dispatch('system', (d) => d(false, 'Failed'), stop.signal), 'unknown')
  assert.equal(await dispatch('system', () => { throw new Error('驱动崩了') }, stop.signal), 'unknown')
  const locked = dispatch('system', (d) => cb.push(d), stop.signal)
  stop.abort()
  cb[1](true, '')
  assert.equal(await locked, 'unknown')
})

test('不打印价格、没有看价权限：金额、单价、欠款在主进程就去掉；成本和毛利任何时候都不带', () => {
  const full = sheetData('doc', DOC, { ...VIEW, debt: true })
  assert.deepEqual([full.total, full.party_balance, full.lines[0].price], ['14.00', '88.00', '2'])
  assert.ok(!/cost|profit/.test(JSON.stringify(full)))
  for (const bare of [sheetData('doc', DOC, { ...VIEW, prices: false, debt: true }), sheetData('doc', { ...DOC, masked: true }, { ...VIEW, debt: true })]) assert.ok(!/14\.00|88\.00|price|amount|cost/.test(JSON.stringify(bare)))
  assert.equal(sheetData('doc', DOC, VIEW).party_balance, undefined)
})

test('接了单记一次打印次数；交给打印机之前已经登记', async (t) => {
  const w = await shop(t), r = await w.print()
  assert.equal(r.body.result, 'accepted')
  assert.equal(w.counted().length, 1)
  assert.deepEqual(w.counted()[0].body, { do: 'printed' })
  assert.equal(w.papers[0].sheet.data.no, 'XS-9')
  assert.equal(w.open().length, 0)
  let during
  const w2 = await shop(t, { answer: null }), p = w2.print()
  while (!w2.papers.length) await flush()
  during = w2.papers[0].open()
  w2.call(true, '')
  await p
  assert.equal(during, 1)
})

test('取消不记次数也不用核对；说不清的不记次数、要核对，核对前不能再打', async (t) => {
  const a = await shop(t, { answer: [false, 'cancelled'] })
  assert.equal((await a.print()).body.result, 'cancelled')
  assert.deepEqual([a.counted().length, a.open().length], [0, 0])
  const b = await shop(t, { answer: [false, 'Failed to print'] })
  const r = await b.print()
  assert.equal(r.body.result, 'unknown')
  assert.equal(b.counted().length, 0)
  assert.equal((await b.print()).body.code, 'unsettled')
  // 换成“补打”来绕也不行：这一次有没有出纸还不知道，再打就可能多一张、多记一次
  assert.equal((await b.print({ mode: 'system', again: r.body.task, reason: 'jam' })).body.code, 'unsettled')
  assert.equal(b.papers.length, 1)
  // 人看过没出纸：结案后按“补打”再来，两次任务连着
  b.ledger.resolve(r.body.task, 'not_done')
  await b.print({ mode: 'system', again: r.body.task, reason: 'jam' })
  const again = b.open()[0]
  assert.deepEqual([again.again, again.reason], [r.body.task, 'jam'])
})

test('这张单的审核没有结果时不打，也不当成打印任务去问有没有出纸', async (t) => {
  const w = await shop(t)
  const id = w.ledger.open({ scope: w.session.scope, book: '3', op: 'POST /docs/{ref}/act', title: '审核', target: '/docs/9/act' })
  w.ledger.close(id, 'unknown')
  const r = await w.print()
  assert.deepEqual([r.status, r.body.code, r.body.pending, w.papers.length], [409, 'unsettled', undefined, 0])
})

test('打出来了但记次数没有回音：不重发，转人工', async (t) => {
  for (const reply of [offline, json({ error: '忙', code: 'retry' }, 503), new Response('<html>')]) {
    const w = await shop(t, { routes: { 'POST /api/docs/9/act': reply } }), r = await w.print()
    assert.equal(r.body.result, 'accepted')
    assert.match(r.body.error, /没有确认打印次数/)
    assert.deepEqual([w.counted().length, w.open().length], [1, 1])
  }
})

test('预览以后单据、抬头变了：不打，先让人看新的', async (t) => {
  const w = await shop(t)
  for (const change of [() => (w.table['GET /api/docs/9'] = json({ ...DOC, total: '15.00' })), () => { const me = meOf(); me.company.settings = { print_title: '新抬头' }; w.table['GET /api/me'] = json(me) }]) {
    const p = await w.printing.preview(SRC)
    change()
    assert.equal((await w.printing.submit(p.body.id, { mode: 'system' })).body.code, 'changed')
  }
  assert.equal(w.papers.length, 0)
  // 只是打印次数、更新时间变了，不影响纸面
  const p = await w.printing.preview(SRC)
  w.table['GET /api/docs/9'] = json({ ...DOC, total: '15.00', printed: 3, version: 8 })
  assert.equal((await w.printing.submit(p.body.id, { mode: 'system' })).body.result, 'accepted')
})

test('预览只有最新的那个能打；打的时候锁屏转人工，迟到的回调不记次数', async (t) => {
  const w = await shop(t, { answer: null })
  const first = await w.printing.preview(SRC), second = await w.printing.preview(SRC)
  assert.equal((await w.printing.submit(first.body.id, { mode: 'system' })).body.code, 'changed')
  const p = w.printing.submit(second.body.id, { mode: 'system' })
  while (!w.papers.length) await flush()
  assert.equal(w.printing.active, true)
  assert.equal((await w.printing.preview(SRC)).status, 409)
  w.printing.abort()
  w.session.logout()
  w.call(true, '')
  assert.equal((await p).body.result, 'unknown')
  assert.equal(w.counted().length, 0)
})

test('直接打：配对失效就不打；对账单不记次数', async (t) => {
  const w = await shop(t, { paired: async () => { throw new Error('打印机换过') } })
  await assert.rejects(w.print({ mode: 'direct', pair: 'x' }), /换过/)
  assert.deepEqual([w.papers.length, w.open().length], [0, 0])
  const st = { title: '对账单', start: '0', end: '1', rows: [], party: { name: '张', phone: '1', credit: '9' }, settings: {} }
  const s = await shop(t, { routes: { 'GET /api/parties/3/statement': json(st) } })
  const r = await s.print({ mode: 'direct', pair: 'x' }, { kind: 'statement', ref: '3', view: { ...VIEW, since: '2026-12-01', until: '2026-12-31' } })
  assert.equal(r.body.result, 'accepted')
  assert.equal(s.papers[0].queue, 'HP')
  assert.equal(s.papers[0].sheet.data.party.credit, undefined)
  assert.equal(s.log.filter((l) => l.what.endsWith('/act')).length, 0)
})

test('页面不能带内容进来，只能说打哪张怎么排', async (t) => {
  const { printing } = await shop(t)
  for (const bad of [{ ...SRC, html: '<b>' }, { ...SRC, ref: '../1' }, { ...SRC, kind: 'x' }, { ...SRC, view: { ...VIEW, css: 'x' } }, { ...SRC, view: { ...VIEW, size: 'a3' } }, { ...SRC, view: { ...VIEW, prices: 1 } }, { ...SRC, kind: 'statement', view: { ...VIEW, size: 'r80' } }, { ...SRC, kind: 'statement', view: { ...VIEW, since: 'x', until: '2026-01-01' } }]) await assert.rejects(printing.preview(bad), JSON.stringify(bad))
  const p = await printing.preview(SRC)
  for (const bad of [{ mode: 'direct' }, { mode: 'system', pair: 'x' }, { mode: 'system', again: 'x' }, { mode: 'system', copies: 9 }, { mode: 'system', again: 'x', reason: 'jam' }]) await assert.rejects(printing.submit(p.body.id, bad), JSON.stringify(bad))
})

test('提醒：默认不开；多了才提醒；换企业、没权限就停；关掉后迟到的答复不算', async (t) => {
  mock.timers.enable({ apis: ['setInterval'] })
  t.after(() => mock.timers.reset())
  let counts = { due: 1 }, release
  const w = await world(t, { 'GET /api/home/reminders': () => json({ scope: '1:7', counts }) })
  let shown = 0, hidden = 0
  const r = new Reminders(w.session, () => shown++, () => hidden++, 1000)
  const tick = async () => { mock.timers.tick(1000); await flush() }
  assert.equal(r.on, false)
  r.start()
  await flush()
  assert.equal(shown, 1)
  await tick()
  assert.equal(shown, 1)
  counts = { due: 2 }
  await tick()
  assert.equal(shown, 2)
  hidden = 0
  counts = { due: 0 }
  await tick()
  assert.deepEqual([shown, hidden], [2, 1])
  w.table['GET /api/home/reminders'] = () => new Promise((ok) => (release = () => ok(json({ scope: '1:7', counts: { due: 9 } }))))
  await tick()
  r.stop()
  release()
  await flush()
  assert.deepEqual([shown, r.on], [2, false])
  w.table['GET /api/home/reminders'] = json({ scope: '1:8', counts: { due: 9 } })
  r.start()
  await flush()
  assert.deepEqual([shown, r.on], [2, false])
})

test('打印机：驱动、版本、端口连在一起是身份；暂停、离线、缺纸、读不全都不算能用', () => {
  const { parse, SCRIPT } = load('queues'), one = { name: 'HP', driver: 'HP LaserJet', version: '281474976710656', port: 'USB001', state: 0, offline: false }
  const get = (more) => parse(JSON.stringify([{ ...one, ...more }])).get('HP')
  assert.equal(get().ready, true)
  for (const more of [{ port: 'IP_1' }, { driver: 'HP v2' }, { version: '2' }]) assert.notEqual(get(more).driver, get().driver, JSON.stringify(more))
  for (const more of [{ state: 1 }, { state: 0x10 }, { state: 0x80 }, { state: 0x400000 }, { state: null }, { offline: true }]) assert.equal(get(more).ready, false, JSON.stringify(more))
  assert.equal(get({ state: 0x400 }).ready, true)           // 正在打印
  // 有的新驱动这个状态一直是 0，错误写在另外两个里；报“未知”的不算坏
  for (const more of [{ error: 4 }, { error: 7 }, { error: 8 }, { error: 9 }, { status: 7 }, { status: 8 }, { status: 9 }]) assert.equal(get(more).ready, false, JSON.stringify(more))
  for (const more of [{ error: 0, status: 2 }, { error: 2, status: 3 }, { error: null, status: null }, { error: 3 }]) assert.equal(get(more).ready, true, JSON.stringify(more))
  for (const more of [{ port: null }, { driver: null }, { version: null }, { version: '' }]) assert.equal(get(more), undefined, JSON.stringify(more))
  // 一台坏的不影响别的
  assert.equal(parse(JSON.stringify([{ name: '残留', driver: null, version: null, port: null, state: null }, one])).get('HP').ready, true)
  assert.throws(() => parse('{}'))
  assert.throws(() => parse('拒绝访问'))
  assert.ok(!SCRIPT.includes('"'))          // 走命令行参数，不能带双引号
})
