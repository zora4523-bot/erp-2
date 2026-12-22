/** 单元测试共用：假的服务器、假的加密、临时文件夹。被测的是编译后的主进程代码，先 npm run build。 */
import { createRequire } from 'node:module'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const require = createRequire(import.meta.url)
export const load = (name) => require(`../dist/app/${name}.js`)
const { Http } = load('http'), { Session } = load('session'), { Ledger } = load('ledger')

export const TOKEN = 'secret-token-0123456789'
export const KEY = '0d8f3c1e-7a55-4a40-9a53-3c1f0f1d2e3f'
export const crypto = { encrypt: (t) => Buffer.from('x' + Buffer.from(t).toString('base64')), decrypt: (b) => { const s = b.toString(); if (s[0] !== 'x') throw new Error('坏了'); return Buffer.from(s.slice(1), 'base64').toString() } }
export const json = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } })
/** 服务器按编号查到了。reply 是同一份内容再交一次会得到的答复 */
export const found = (reply, id = reply.id) => json({ state: 'found', id, no: reply.no ?? 'XS-1', status: 'draft', reply })
export const offline = () => { throw new TypeError('fetch failed') }
export function folder(t) {
  const dir = mkdtempSync(join(tmpdir(), 'erp2-test-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  return dir
}
export const meOf = (company = 7, more = {}, member = {}) => ({
  account: { id: 1, phone: '13800000000' }, session_epoch: 1, session_company: company,
  company: company && { id: company, name: '甲店', generation: 3, warehouses: [2, 1], settings: { print_title: '抬头' }, member: { role: 'owner', perms: ['b', 'a'], see_cost: true, own_only: false, scopes: {}, ...member } }, ...more,
})

/** routes：'方法 路径' → 答复或函数。没写的当断网 */
export async function world(t, routes = {}, { signIn = true } = {}) {
  const log = [], events = []
  const table = { 'POST /api/login': json({ token: TOKEN, session_epoch: 1, session_company: 7 }), 'POST /api/logout': json({ ok: true }), 'GET /api/me': json(meOf()), ...routes }
  const http = new Http('https://erp.example', async (url, init) => {
    const u = new URL(url), what = `${init.method} ${u.pathname}`
    log.push({ what, search: u.search, headers: init.headers, init, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body })
    const r = table[what]
    const out = typeof r === 'function' ? await r(log.at(-1)) : r
    if (!out) offline()
    return out.clone()
  })
  const session = new Session(http, '1.0.0', (e) => events.push(e))
  const dir = folder(t), ledger = new Ledger(join(dir, 'records'), crypto)
  if (signIn) {
    await session.login('13800000000', 'pw')
    await session.me()
  }
  const sent = (what) => log.filter((l) => l.what === what)
  return { log, events, table, http, session, ledger, dir, sent }
}
