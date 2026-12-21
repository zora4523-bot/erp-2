import { app, BrowserWindow, ipcMain, powerMonitor, protocol, session, type IpcMainInvokeEvent } from 'electron'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { dispatch, parseSample, type PrintMode, type Sample } from './domain'
import { pageRule, renderPaper } from './paper'
import { checkOptions, runChecks } from './proof'

const home = 'erpapp://ui/index.html'
const partition = 'erp2-lab'
const check = checkOptions(process.argv.slice(1))
const started = performance.now()
let second = 0
let busy = false
let generation = 0
let printing: AbortController | undefined
type View = {
  win: BrowserWindow; id: string; html: string; sample: Sample; width: number; height: number
}
let current: View | undefined
let root: BrowserWindow | undefined

app.setName('ERP2 Windows Lab')
app.setPath('userData', join(app.getPath('appData'), 'ERP2.Windows.Stage1'))
app.enableSandbox()
protocol.registerSchemesAsPrivileged([{scheme:'erpapp', privileges:{ standard:true, secure:true }}])

const resources = new Map([
  [home, ['index.html', 'text/html; charset=utf-8']],
  ['erpapp://ui/screen.js', ['screen.js', 'application/javascript; charset=utf-8']],
  ['erpapp://ui/screen.css', ['screen.css', 'text/css; charset=utf-8']]
])
const prefs = {
  partition, contextIsolation: true, sandbox: true, nodeIntegration: false,
  webSecurity: true, webviewTag: false, devTools: false, spellcheck: false
}

function revoke() {
  generation++
  printing?.abort()
  const old = current
  current = undefined
  if (old && !old.win.isDestroyed()) old.win.destroy()
  if (old && root && !root.isDestroyed() && !root.webContents.isDestroyed()) root.webContents.send('sample:closed', old.id)
}

function protect(win: BrowserWindow) {
  win.removeMenu()
  win.webContents.setWindowOpenHandler(() => ({action:'deny'}))
  win.webContents.on('will-navigate', e => e.preventDefault())
  win.webContents.on('will-attach-webview', e => e.preventDefault())
  win.webContents.on('before-input-event', (e, key) => {
    if (key.control && ['r','u'].includes(key.key.toLowerCase()) || key.key === 'F5') e.preventDefault()
  })
}

async function preview(input: unknown, show = true) {
  if (busy || printing) throw new Error('请等待当前操作完成')
  const sample = parseSample(input)
  revoke()
  const revision = generation
  busy = true
  try {
    const win = new BrowserWindow({
      title: '打印预览', width: sample.paper === 'triple' ? 980 : 880, height: 760,
      show:false, backgroundColor:'#ffffff', webPreferences:prefs
    })
    protect(win)
    const view: View = { win, id:randomUUID(), sample, html:renderPaper(sample), width:0, height:0 }
    current = view
    win.on('closed', () => { if (current === view) revoke() })
    await win.loadURL('erpapp://ui/print/' + view.id)
    const measured: number = await win.webContents.executeJavaScript(
      "document.fonts.ready.then(() => document.querySelector('main').getBoundingClientRect().height)")
    if (!Number.isFinite(measured) || measured <= 0) throw new Error('纸高无效')
    const rule = pageRule(sample, measured)
    // Chromium 的页面规则优先于 insertCSS。在原始样张样式表内替换，确保 PDF 和驱动看到同一页高。
    await win.webContents.executeJavaScript(
      `document.styleSheets[0].deleteRule(0); document.styleSheets[0].insertRule(${JSON.stringify(rule.css)},0); document.body.offsetHeight`)
    const overflow = await win.webContents.executeJavaScript(
      "document.querySelector('table').getBoundingClientRect().width > parseFloat(getComputedStyle(document.querySelector('main')).width) - parseFloat(getComputedStyle(document.querySelector('main')).paddingLeft)*2 + 1")
    if (overflow) throw new Error('内容不适合当前纸宽，请改用宽纸')
    if (generation !== revision || current !== view) throw new Error('预览已失效')
    Object.assign(view, {width:rule.width, height:rule.height})
    if (show) win.showInactive()
    return view
  } catch (err) {
    if (generation === revision) revoke()
    throw err
  } finally { busy = false }
}

async function submit(id: string, mode: PrintMode, testQueue?: string) {
  const v = current
  if (!v || !v.width || v.id !== id || busy || printing) throw new Error('请重新预览')
  if (mode === 'direct' && (!check || !['direct','directmany','directhidden','directstatement'].includes(check.mode) ||
      testQueue !== 'ERP2-Lab-' + check.run ||
      v.sample.paper !== (check.mode === 'directstatement' ? 'statement' : 'a4'))) throw new Error('未配对的测试队列')
  const abort = new AbortController()
  printing = abort
  try {
    const result = await dispatch(mode, done => {
      v.win.webContents.print({
        silent: mode === 'direct', ...(mode === 'direct' ? { deviceName:testQueue } : {}),
        copies: 1, printBackground:false, pageSize: v.sample.paper === 'a4' || v.sample.paper === 'statement' ?
          'A4' : {width:v.width * 1000, height:v.height * 1000}
      }, done)
    }, abort.signal)
    return result
  } finally {
    printing = undefined
    if (current === v) revoke()
  }
}

function allowed(e: IpcMainInvokeEvent) {
  if (!root || root.isDestroyed() || e.sender !== root.webContents ||
      !e.senderFrame || e.senderFrame !== e.sender.mainFrame || e.senderFrame.url !== home) {
    throw new Error('来源不符')
  }
}

async function launch() {
  const ses = session.fromPartition(partition, { cache:false })
  ses.setPermissionRequestHandler((_w, _name, cb) => cb(false))
  ses.setPermissionCheckHandler(() => false)
  ses.on('will-download', e => e.preventDefault())
  ses.webRequest.onBeforeRequest((req, cb) => cb({cancel: !req.url.startsWith('erpapp://ui/')}))
  ses.protocol.handle('erpapp', request => {
    const item = resources.get(request.url)
    const paper = current && request.url === 'erpapp://ui/print/' + current.id ? current.html : null
    if (request.method !== 'GET' || (!item && !paper)) return new Response('', { status:404 })
    const csp = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; " +
      (paper ? "style-src 'unsafe-inline'" : "script-src 'self'; style-src 'self'")
    return new Response(item ? readFileSync(join(__dirname, 'ui', item[0]), 'utf8') : paper, {
      headers: { 'Content-Type':item?.[1] ?? 'text/html; charset=utf-8', 'Content-Security-Policy':csp,
        'X-Content-Type-Options':'nosniff', 'Cache-Control':'no-store' }
    })
  })
  ipcMain.handle('sample:preview', async (e, data) => {
    allowed(e)
    try {
      const v = await preview(data)
      return {id:v.id, message:'请保留预览窗口，在开单窗口选择“系统打印”。'}
    } catch { return null }
  })
  ipcMain.handle('sample:dismiss', e => { allowed(e); if (!printing) revoke() })
  ipcMain.handle('sample:system', async (e, id) => {
    allowed(e)
    const result = await submit(id, 'system')
    return result === 'accepted' ? '系统已接单，请核对出纸。' :
      result === 'cancelled' ? '已取消打印。' : '结果不明，请核实队列和出纸后再操作。'
  })
  const win = new BrowserWindow({
    width:1200, height:820, minWidth:720, minHeight:560, show:false, backgroundColor:'#f4f7f7',
    webPreferences:check?.mode === 'missing' ? prefs : { ...prefs, preload:join(__dirname, 'preload.js') }
  })
  root = win
  protect(win)
  win.on('closed', () => { root = undefined; revoke(); app.quit() })
  win.webContents.on('render-process-gone', () => { revoke(); app.quit() })
  powerMonitor.on('lock-screen', revoke)
  powerMonitor.on('suspend', revoke)
  await win.loadURL(home)
  win.show()
  if (check) {
    await runChecks(check, {win, preview, submit, revoke, started, second:() => second})
    app.quit()
  }
}

if (!app.requestSingleInstanceLock() || app.commandLine.hasSwitch('remote-debugging-port') ||
  app.commandLine.hasSwitch('remote-debugging-pipe')) app.quit()
else {
  app.on('second-instance', () => {
    second++
    if (!root) return
    if (root.isMinimized()) root.restore()
    if (!root.isVisible()) root.show()
    root.focus()
  })
  app.whenReady().then(launch).catch(err => {
    console.error(err)
    app.exit(1)
  })
}
