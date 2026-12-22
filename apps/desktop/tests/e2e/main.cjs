/** 端到端测试的主进程：和正式的 main.ts 走同一个 start()，只把网络、系统对话框、打印机换成可以控制的。 */
const { app, BrowserWindow, dialog, ipcMain, powerMonitor, protocol, safeStorage } = require('electron')
const { mkdtempSync, rmSync, writeFileSync, readFileSync, readdirSync, existsSync, mkdirSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join } = require('node:path')

const info = JSON.parse(process.env.ERP_E2E), only = process.env.ERP_ONLY, shots = process.env.ERP_SHOTS
const box = mkdtempSync(join(tmpdir(), 'erp2-e2e-'))
app.setPath('userData', join(box, 'data'))
protocol.registerSchemesAsPrivileged([{ scheme: 'erpapp', privileges: { standard: true, secure: true, supportFetchAPI: true } }])
app.enableSandbox()
const { prepare, transport } = require('../../dist/app/net.js')
prepare()
if (process.platform === 'darwin') {
  // 在开发用的 Mac 上不碰钥匙串，不抢焦点。Windows 上用真的
  safeStorage.isEncryptionAvailable = () => true
  safeStorage.encryptString = (v) => Buffer.from('test:' + Buffer.from(v).toString('base64'))
  safeStorage.decryptString = (b) => { const s = b.toString(); if (!s.startsWith('test:')) throw new Error('坏了'); return Buffer.from(s.slice(5), 'base64').toString() }
  app.dock?.hide()
  BrowserWindow.prototype.show = BrowserWindow.prototype.showInactive
}

// ---------- 可以控制的外部 ----------

const world = {
  log: [], replies: [], faults: [], boxes: [], saves: [], prints: [], tokens: new Set(),
  /** 接下来的系统对话框怎么答：每项是按钮序号，用完以后一律答取消 */
  answers: [], savePaths: [], printing: { ok: true, why: '', wait: 0 },
}
dialog.showMessageBox = async (_w, o) => {
  world.boxes.push(o)
  return { response: world.answers.length ? world.answers.shift() : o.cancelId ?? 0 }
}
dialog.showSaveDialog = async (_w, o) => {
  world.saves.push(o)
  const p = world.savePaths.shift()
  return p === undefined ? { canceled: true, filePath: '' } : { canceled: false, filePath: p === true ? join(box, o.defaultPath.split(/[\\/]/).at(-1)) : p }
}
dialog.showErrorBox = (title, text) => world.boxes.push({ title, message: text })
const handle = ipcMain.handle.bind(ipcMain)
ipcMain.handle = (name, run) => handle(name, async (...a) => {
  const out = await run(...a)
  if (out && typeof out === 'object' && 'status' in out) world.replies.push({ name: name.slice(4), what: typeof a[1] === 'string' ? a[1] : '', args: a[2], status: out.status, error: out.body?.error, code: out.body?.code })
  return out
})
/** 给了 ERP_PRINTER（队列名）和 ERP_PRINTED（队列端口指着的文件）就真的打，另跑 printer.cjs */
const real = process.env.ERP_PRINTER
app.on('web-contents-created', (_e, wc) => {
  if (real) return
  wc.print = (options, done) => {
    world.prints.push({ options, page: wc.getURL(), sheet: wc.executeJavaScript('document.querySelector(".paper")?.innerText') })
    if (world.printing.wait !== null) setTimeout(() => done(world.printing.ok, world.printing.why), world.printing.wait)
  }
})
let net
async function fetcher(url, init) {
  const u = new URL(url), what = init.method + ' ' + u.pathname
  world.log.push({ what, search: u.search, origin: u.origin, headers: init.headers })
  const token = init.headers.Authorization
  if (token) world.tokens.add(token.slice(7))
  const i = world.faults.findIndex((f) => what.startsWith(f.on)), f = i < 0 ? null : world.faults[i]
  if (f && --f.times <= 0) world.faults.splice(i, 1)
  if (f?.how === 'offline') throw new TypeError('fetch failed')
  if (f?.how === 'slow') await sleep(f.ms)
  const r = await (net ??= transport())(url, f?.how === 'late' ? { ...init, signal: undefined } : init)
  if (f?.how === 'late') await sleep(f.ms)          // 服务器办完了，答复晚到，取消也来不及
  if (f?.how === 'lost') {
    await r.arrayBuffer()
    throw new TypeError('fetch failed')
  }
  return r
}

// ---------- 点页面 ----------

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let client
const page = () => client.root()?.webContents
const js = (code) => { const p = page(); if (!p || p.isDestroyed()) return Promise.reject(new Error('窗口不在')); return p.executeJavaScript(code, true) }
const WAIT = Number(process.env.ERP_WAIT ?? 6000)
async function until(what, test, ms = WAIT) {
  const end = Date.now() + ms
  for (let last; ;) {
    try { const v = await test(); if (v) return v } catch (e) { last = e }
    if (Date.now() > end) throw new Error('等不到：' + what + (last ? '（' + last.message + '）' : ''))
    await sleep(40)
  }
}
const text = () => js('document.body.innerText')
const see = (t, ms) => until(`看到“${t}”`, async () => (await text()).includes(t), ms)
const gone = (t, ms) => until(`“${t}”消失`, async () => !(await text()).includes(t), ms)
/** 点最上面一层里、字对得上的按钮或链接 */
const click = (label, ms) => until(`能点“${label}”`, () => js(`(() => {
  const tops = document.querySelectorAll('dialog[open]'), top = tops.length ? tops[tops.length - 1] : document
  const all = [...top.querySelectorAll('button, a[href], [role=option], label.toggle')].filter((e) => e.getClientRects().length && !e.disabled)
  const name = (e) => (e.getAttribute('aria-label') || e.innerText).trim(), want = ${JSON.stringify(label)}
  const el = all.find((e) => name(e) === want || e.innerText.trim() === want) ?? all.find((e) => name(e).startsWith(want)) ?? all.find((e) => e.innerText.includes(want))
  if (el) el.click()
  return !!el
})()`), ms)
const fill = (selector, value) => until(`能填 ${selector}`, () => js(`(() => {
  const el = document.querySelector(${JSON.stringify(selector)})
  if (!el) return false
  const set = Object.getOwnPropertyDescriptor(el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype, 'value').set
  set.call(el, ${JSON.stringify(value)})
  el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }))
  return true
})()`))
const cdp = async (method, params) => {
  const d = page().debugger
  if (!d.isAttached()) { d.attach('1.3'); await d.sendCommand('Emulation.setFocusEmulationEnabled', { enabled: true }) }
  return d.sendCommand(method, params)
}
/** 让页面以为自己在最前面，不用真的抢焦点 */
const awake = () => cdp('Emulation.setFocusEmulationEnabled', { enabled: true })
const CODES = { Enter: 13, Escape: 27, F2: 113 }
async function press(key, { ctrl } = {}) {
  const base = { key, code: key.length === 1 ? 'Key' + key.toUpperCase() : key, windowsVirtualKeyCode: CODES[key] ?? key.toUpperCase().charCodeAt(0), modifiers: ctrl ? 2 : 0 }
  await cdp('Input.dispatchKeyEvent', { type: ctrl || CODES[key] ? 'rawKeyDown' : 'keyDown', ...base, ...(key === 'Enter' ? { type: 'keyDown', text: '\r' } : {}) })
  await cdp('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}
/** 扫码枪：一个字接一个字地敲，最后一个回车 */
async function scan(code) {
  for (const c of code) {
    const k = { key: c, code: 'Digit' + c, windowsVirtualKeyCode: c.charCodeAt(0) }
    await cdp('Input.dispatchKeyEvent', { type: 'keyDown', ...k, text: c })
    await cdp('Input.dispatchKeyEvent', { type: 'keyUp', ...k })
  }
  await press('Enter')
}
const go = async (path) => { await js(`(history.pushState({ idx: (history.state?.idx ?? 0) + 1 }, '', ${JSON.stringify(path)}), dispatchEvent(new PopStateEvent('popstate', { state: history.state })))`) }
const where = () => js('location.pathname + location.search')
async function shot(name) {
  if (!shots) return
  mkdirSync(shots, { recursive: true })
  const win = client.root()
  await sleep(250)
  if (win) writeFileSync(join(shots, name + '.png'), (await win.webContents.capturePage()).toPNG())
}

const ask = async (body) => (await fetch(info.control, { method: 'POST', body: JSON.stringify(body) })).json()
const rows = (sql, ...args) => ask({ do: 'rows', sql, args })
const api = (method, path, body) => ask({ do: 'api', method, path, body })

async function login(phone = info.phone, shop = '甲店') {
  await until('登录页', () => js('!!document.querySelector("input[name=username]")'))
  await fill('input[name=username]', phone)
  await fill('input[name=password]', info.password)
  await click('登录')
  await until('进到首页或选企业', async () => /进入哪家企业|首页/.test(await text()))
  if ((await text()).includes('进入哪家企业')) {
    const before = client.root().id
    await click(shop)
    await until('换了窗口', () => client.root() && client.root().id !== before)
  }
  await see('首页')
}
async function away(id) { await until('换了窗口', () => client.root() && client.root().id !== id) }

module.exports = { info, world, box, client: () => client, page, js, until, text, see, gone, click, fill, press, scan, go, where, shot, rows, api, ask, login, away, awake, sleep, cdp, transport, powerMonitor, BrowserWindow, existsSync, readFileSync, readdirSync, join }

const steps = []
let group = ''
const step = (name, run) => steps.push({ name, run, group })
step.group = (name) => (group = name)
app.on('window-all-closed', () => {})
app.whenReady().then(async () => {
  const { start } = require('../../dist/app/client.js')
  const config = { channel: 'test', server: info.server, update: '', version: JSON.parse(readFileSync(join(__dirname, '../../dist/app/config.json'), 'utf8')).version }
  if (!real && !process.env.ERP_PERF) {          // 从一份打不开的待核对记录开始，走一遍谁能处理它
    mkdirSync(join(box, 'data', 'records'), { recursive: true })
    writeFileSync(join(box, 'data', 'records', 'pending.bin'), 'garbage')
  }
  client = await start(config, fetcher)
  require(real ? './printer.cjs' : process.env.ERP_PERF ? './perf.cjs' : './flow.cjs')(step, module.exports)
  let bad = 0
  for (const { name, run, group } of steps) {
    if (!name.startsWith('登录') && ((only && !name.includes(only)) || (process.env.ERP_GROUP && group !== process.env.ERP_GROUP))) continue
    const at = Date.now()
    try {
      await run()
      console.log(`✓ ${name}（${Date.now() - at} 毫秒）`)
    } catch (e) {
      bad++
      console.log(`✗ ${name}\n  ${e.stack.split('\n').slice(0, 4).join('\n  ')}\n  在 ${await where().catch(() => '?')}：${(await text().catch(() => '')).replace(/\s+/g, ' ').slice(-400)}\n  最近的回复 ${JSON.stringify(world.replies.slice(-4))}`)
      await shot('出错-' + name).catch(() => {})
      if (name.startsWith('登录')) break
    }
  }
  console.log(bad ? `${bad} 项没过` : '全部通过')
  process.exitCode = bad ? 1 : 0
  try { rmSync(box, { recursive: true, force: true, maxRetries: 3 }) } catch { /* Windows 上文件还被自己占着，留给系统清临时文件夹 */ }
  app.exit(bad ? 1 : 0)
}).catch((e) => { console.error(e); app.exit(1) })
