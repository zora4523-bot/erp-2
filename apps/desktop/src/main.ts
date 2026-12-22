import { app, BrowserWindow, ipcMain, powerMonitor, protocol, session, type IpcMainEvent, type IpcMainInvokeEvent } from 'electron'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { dispatch, parseSample, type PrintMode, type Sample } from './domain'
import { pageRule, renderPaper } from './paper'
import { checkOptions, runChecks, progress, observe } from './proof'

const home = 'erpapp://ui/index.html'
const partition = 'erp2-lab'
const check = checkOptions(process.argv.slice(1))
const started = performance.now()
progress(check, 'start')
let second = 0
let busy = false
let generation = 0
let printing: AbortController | undefined
type View = {
  win: BrowserWindow; id: string; sample: Sample; width: number; height: number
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

// 仅在本次合成样单会话内保留一个无桥、无脚本的只读窗口。每次预览都重新生成纸样与标识。
const paperHome = 'erpapp://sheet/view.html'
const paperPartition = 'erp2-lab-paper'
let viewer: BrowserWindow | undefined
let clearing: Promise<void> = Promise.resolve()
let expire: NodeJS.Timeout | undefined
let acknowledge: NodeJS.Timeout | undefined

function dispose(win: BrowserWindow) {
  if (viewer === win) {
    viewer = undefined
    clearTimeout(expire)
  }
  if (!win.isDestroyed()) win.destroy()
}

function revoke(hard = false) {
  generation++
  clearTimeout(acknowledge)
  const old = current
  current = undefined
  printing?.abort()
  if (old && root && !root.isDestroyed() && !root.webContents.isDestroyed()) {
    root.webContents.send('sample:closed', old.id)
  }
  const win = viewer
  if (!win) return
  if (hard || busy || printing || win.isDestroyed() || win.webContents.isDestroyed()) {
    dispose(win)
    return
  }
  if (!old) return
  win.hide()
  win.setTitle('打印预览')
  // 令牌已同步作废。复用必须等旧内容、纸型规则和标题清空。清空失败即销毁。
  const guard=setTimeout(() => { if (!current && viewer === win) dispose(win) }, 5000)
  clearing = win.webContents.executeJavaScript(`(() => {
    document.documentElement.replaceChildren(document.createElement('head'), document.createElement('body'))
    document.title = '打印预览'
    window.getSelection()?.removeAllRanges()
    return document.body.childElementCount === 0 && !document.styleSheets.length
  })()`).then(clean => {
    if (!clean) dispose(win)
  }).catch(() => dispose(win)).finally(() => clearTimeout(guard))
  clearTimeout(expire)
  expire = setTimeout(() => {
    if (!current && viewer === win) dispose(win)
  }, 300000)
}
function discard() { revoke(true) }

function reveal(v: View) {
  if (v !== current || v.win !== viewer || !v.width || v.win.isDestroyed()) return
  clearTimeout(acknowledge)
  if (v.win.isMinimized()) v.win.restore()
  v.win.showInactive()
}

async function prepareViewer(width: number, revision:number) {
  await clearing
  if (revision !== generation) throw new Error('预览已失效')
  clearTimeout(expire)
  if (viewer && !viewer.isDestroyed()) {
    if (viewer.isMinimized()) viewer.restore()
    if (viewer.isMaximized()) viewer.unmaximize()
    const [w,h]=viewer.getSize()
    if (w!==width || h!==760) viewer.setSize(width,760)
    if (viewer.webContents.getZoomLevel()!==0) viewer.webContents.setZoomLevel(0)
    return viewer
  }
  const win = new BrowserWindow({
    title:'打印预览', width, height:760, show:false, backgroundColor:'#ffffff',
    webPreferences:{...prefs, partition:paperPartition, backgroundThrottling:false}
  })
  viewer = win
  protect(win)
  win.on('page-title-updated', event => { event.preventDefault() })
  win.on('close', event => {
    if (viewer !== win) return
    event.preventDefault()
    revoke()
  })
  win.once('closed', () => {
    if (viewer === win) viewer = undefined
    if (current?.win === win) discard()
  })
  win.webContents.on('render-process-gone', () => { if (viewer === win) discard() })
  await win.loadURL(paperHome)
  return win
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
    const win = await prepareViewer(sample.paper === 'triple' ? 980 : 880, revision)
    if (revision !== generation || viewer !== win || win.isDestroyed()) throw new Error('预览已失效')
    const view: View = { win, id:randomUUID(), sample, width:0, height:0 }
    current = view
    // renderPaper 只使用 parseSample 验过的封闭样品号、数值和预置模板。仅导入样式与纸样节点。
    win.setTitle(sample.paper==='statement' ? 'ERP 2 · 客户对账单样张' : 'ERP 2 · 销售单样张')
    const markup = JSON.stringify(renderPaper(sample))
    await win.webContents.executeJavaScript(`(() => {
      const sheet = new DOMParser().parseFromString(${markup}, 'text/html')
      const title = sheet.title
      document.documentElement.replaceChildren(sheet.head, sheet.body)
      document.title = title
      scrollTo(0,0)
      document.body.offsetHeight
    })()`)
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
    // 下一帧先绘制新纸样，防止再次显示时闪现上一张内容。
    await win.webContents.executeJavaScript("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
    if (revision !== generation || current !== view) throw new Error('预览已失效')
    if (show) reveal(view)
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
    // 任何提交过驱动的宿主都退出复用池，含回调迟到、结果不明和用户取消。
    if (current === v) discard()
  }
}

function allowed(e: IpcMainInvokeEvent | IpcMainEvent) {
  if (!root || root.isDestroyed() || e.sender !== root.webContents ||
      !e.senderFrame || e.senderFrame !== e.sender.mainFrame || e.senderFrame.url !== home) {
    throw new Error('来源不符')
  }
}

function setupSession(forPaper: boolean) {
  const ses = session.fromPartition(forPaper ? paperPartition : partition, { cache:false })
  ses.setPermissionRequestHandler((_w, _name, cb) => cb(false))
  ses.setPermissionCheckHandler(() => false)
  ses.on('will-download', e => e.preventDefault())
  ses.webRequest.onBeforeRequest((req, cb) => cb({cancel:forPaper ? req.url!==paperHome : !resources.has(req.url)}))
  ses.protocol.handle('erpapp', request => {
    const item = forPaper ? undefined : resources.get(request.url)
    const paper = forPaper && request.url === paperHome ? '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>打印预览</title><body></body></html>' : null
    if (request.method !== 'GET' || (!item && !paper)) return new Response('', { status:404 })
    const csp = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; " +
      (paper ? "style-src 'unsafe-inline'" : "script-src 'self'; style-src 'self'")
    return new Response(item ? readFileSync(join(__dirname, 'ui', item[0]), 'utf8') : paper, {
      headers: { 'Content-Type':item?.[1] ?? 'text/html; charset=utf-8', 'Content-Security-Policy':csp,
        'X-Content-Type-Options':'nosniff', 'Cache-Control':'no-store' }
    })
  })
}

async function launch() {
  progress(check, 'app-ready')
  setupSession(false)
  setupSession(true)
  ipcMain.handle('sample:preview', async (e, data) => {
    allowed(e)
    try {
      const v = await preview(data, false)
      acknowledge=setTimeout(() => { if (current === v && !v.win.isVisible()) revoke() },5000)
      return {id:v.id, message:'请保留预览窗口，在开单窗口选择“系统打印”。'}
    } catch { return null }
  })
  ipcMain.on('sample:visible', (e, id) => {
    allowed(e)
    if (!busy && !printing && current && current.id === id) reveal(current)
  })
  ipcMain.handle('sample:dismiss', e => { allowed(e); if (!printing) revoke(); return clearing })
  ipcMain.handle('sample:system', async (e, id) => {
    allowed(e)
    if (!current || current.id !== id || !current.win.isVisible()) throw new Error('请重新预览')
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
  win.on('closed', () => { root = undefined; discard(); app.quit() })
  win.webContents.on('render-process-gone', () => { discard(); app.quit() })
  powerMonitor.on('lock-screen', discard)
  powerMonitor.on('suspend', discard)
  app.on('before-quit', discard)
  await win.loadURL(home)
  win.show()
  progress(check, 'window-shown')
  const state=() => ({id:current?.id ?? null, busy, printing:!!printing, generation,
    visible:!!viewer && !viewer.isDestroyed() && viewer.isVisible(),
    windows:BrowserWindow.getAllWindows().length, viewId:viewer?.id ?? null})
  if (check?.mode === 'observe') {
    observe(check,win,state)
    return
  }
  if (check) {
    await runChecks(check, {win, preview, submit, revoke, started, second:() => second, state, discard,
      cleared:() => clearing})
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
    progress(check, 'failed')
    console.error(err)
    app.exit(1)
  })
}
