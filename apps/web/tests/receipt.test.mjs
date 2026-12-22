import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

const calls = (globalThis.calls = [])
const STUBS = {
  './android': `
    let state = { connected: false }
    export const radio = globalThis.noRadio ? null : {
      status: async () => state,
      connect: async (peer) => (calls.push(['connect', peer.address]), state = { connected: true, ...peer, channels: ['ff01'] }),
      send: async (o) => { if (globalThis.jam) throw new Error('打印机没有响应'); calls.push(['send', o.address, o.data]) },
    }
  `,
  './api': `
    export class ApiError extends Error { constructor(status, message) { super(message); this.status = status } }
    export const post = async (path, body) => {
      calls.push([path, body])
      if (globalThis.refuse === path) throw new ApiError(409, '打印盒子不在线，请检查接收程序')
      return path === '/print/render' ? { data: 'QUJD' } : { id: 1 }
    }
  `,
  './ui': `export const toast = (text, tone) => calls.push(['toast', tone, text])`,
}
registerHooks({
  resolve(specifier, context, next) {
    if (context.parentURL?.includes('/apps/web/src/receipt.ts') && specifier in STUBS) return { url: `stub:${specifier}${context.parentURL.endsWith('?plain') ? '?plain' : ''}`, shortCircuit: true }
    return next(specifier, context)
  },
  load(url, context, next) {
    return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5).replace('?plain', '')], shortCircuit: true } : next(url, context)
  },
})
const { autoReceipt, headingOf, printProblem } = await import('../src/receipt.ts')

const plan = { mode: 'cloud', box: 3, paper: 'r58', font: 2, title: '东门店', template: 'simple', sizes: false, attributes: true, footer: '', pacing: 10, protocol: 'escpos', layout: '' }
const peer = { address: 'AA:BB', name: '前台小票机', transport: 'classic' }
const sale = { doc: 12, title: '东门店', address: '一楼', footer: '谢谢惠顾' }
const take = () => calls.splice(0)

test('只有给销售单配好蓝牙或云打印才能自动出小票', () => {
  assert.equal(printProblem(plan, true), '')
  assert.match(printProblem(plan, false), /设好蓝牙小票机，/, '没有云打印权限')
  assert.match(printProblem({ ...plan, box: undefined }, true), /打印盒子/)
  assert.match(printProblem({ ...plan, mode: 'system' }, true), /小票机或云打印盒子/, '系统打印要人点，不能自动')
  assert.equal(printProblem({ ...plan, mode: 'bluetooth', peer }, false), '')
  assert.match(printProblem({ ...plan, mode: 'bluetooth' }, true), /小票机/)
  assert.match(printProblem({ ...plan, mode: 'bluetooth', peer: { ...peer, transport: 'ble' } }, true), /通道/)
})

test('电脑、苹果和鸿蒙连不了蓝牙小票机，提示里不让他去找', async () => {
  globalThis.noRadio = true
  const { printProblem } = await import('../src/receipt.ts?plain')
  delete globalThis.noRadio
  assert.equal(printProblem(plan, true), '')
  assert.match(printProblem({ ...plan, mode: 'system' }, true), /设好云打印盒子，请先到/)
  assert.match(printProblem({ ...plan, mode: 'bluetooth', peer }, true), /设好云打印盒子，请先到/)
  assert.match(printProblem(plan, false), /让管理员开通云打印权限$/)
})

test('抬头跟着这台机器的设置走，没选就用企业的', () => {
  const settings = { print_title: '总店', print_address: '二楼', print_foot: '七天内可退', headings: [{ title: '东门店', address: '一楼', note: '谢谢惠顾' }] }
  assert.deepEqual(headingOf(plan, settings, '王记'), { title: '东门店', address: '一楼', footer: '谢谢惠顾' })
  assert.deepEqual(headingOf({ ...plan, footer: '欢迎再来' }, settings, '王记').footer, '欢迎再来')
  assert.deepEqual(headingOf({ ...plan, footer: '欢迎再来' }, settings, '王记', ''), { title: '总店', address: '二楼', footer: '七天内可退' }, '临时换了抬头，不用原来的页脚')
  assert.equal(headingOf({ ...plan, title: '' }, { headings: [] }, '王记').title, '王记')
})

test('云打印只提交一次，编号就是结账的编号，断网重试也不会多出一张', async () => {
  await autoReceipt(plan, sale, 'checkout-key-1')
  const [[path, body], ...rest] = take()
  assert.equal(path, '/print/jobs')
  assert.deepEqual(rest, [])
  assert.deepEqual(body, { ...sale, width: 32, font: 2, protocol: 'escpos', template: 'simple', sizes: false, attributes: true, box: 3, key: 'checkout-key-1' })
})

test('蓝牙连上才发，发完记一次打印；连着同一台不重连', async () => {
  const blue = { ...plan, mode: 'bluetooth', peer, paper: 'r80' }
  await autoReceipt(blue, sale, 'k2')
  const first = take()
  assert.deepEqual(first.map((c) => c[0]), ['/print/render', 'connect', 'send', '/docs/12/act'])
  assert.equal(first[0][1].width, 48)
  assert.deepEqual(first[3][1], { do: 'printed' })
  await autoReceipt(blue, { ...sale, doc: 13 }, 'k3')
  assert.deepEqual(take().map((c) => c[0]), ['/print/render', 'send', '/docs/13/act'])
})

test('没打出来只提示，不记打印次数，也不挡下一单；一张一张按顺序来', async () => {
  const blue = { ...plan, mode: 'bluetooth', peer }
  globalThis.jam = true
  const bad = autoReceipt(blue, sale, 'k4')
  const next = autoReceipt(plan, { ...sale, doc: 14 }, 'k5')
  await bad
  globalThis.jam = false
  await next
  const all = take()
  assert.deepEqual(all.map((c) => c[0]), ['/print/render', 'toast', '/print/jobs'])
  assert.equal(all[1][1], 'bad')
  assert.match(all[1][2], /打印机没有响应/)
  assert.equal(all[2][1].doc, 14)

  globalThis.refuse = '/print/jobs'
  await autoReceipt(plan, sale, 'k6')
  delete globalThis.refuse
  assert.match(take().at(-1)[2], /打印盒子不在线/)
})
