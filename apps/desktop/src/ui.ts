/** 随包页面怎么送进窗口：只有清单里的文件，每个窗口各用一块不落盘的存储，外面的地址一律不通。 */
import { app, BrowserWindow, session, type Session as Partition } from 'electron'
import { readdirSync, readFileSync } from 'node:fs'
import { extname, join } from 'node:path'

export const HOME = 'erpapp://ui/'
export const PAPER = 'erpapp://paper/paper.html'
const TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8',
}
/** 样式里有行内的宽度和纸张规则，所以样式放开行内；脚本、连接、框架都只许包里的 */
const CSP = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' blob: data:; connect-src 'self' data: blob:; base-uri 'none'; form-action 'none'; frame-src 'none'; frame-ancestors 'none'; object-src 'none'"

function files(dir: string, at = ''): string[] {
  return readdirSync(join(dir, at), { withFileTypes: true }).flatMap((f) => (f.isDirectory() ? files(dir, at + f.name + '/') : [at + f.name]))
}

export const preferences = {
  contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true, webviewTag: false, spellcheck: false, autoplayPolicy: 'user-gesture-required', devTools: !app.isPackaged,
} as const

export function partition(host: 'ui' | 'paper'): Partition {
  const root = join(__dirname, 'ui'), list = new Set(files(root))
  const ses = session.fromPartition('erp-' + host, { cache: false })          // 不带 persist:，只在内存里
  // 只有收银台的全屏放行，摄像头、位置、通知、剪贴板读取一律不给
  const allowed = (name: string) => host === 'ui' && name === 'fullscreen'
  ses.setPermissionRequestHandler((_w, name, done) => done(allowed(name)))
  ses.setPermissionCheckHandler((_w, name) => allowed(name))
  ses.setDevicePermissionHandler(() => false)
  ses.on('will-download', (e) => e.preventDefault())
  const mine = `erpapp://${host}/`
  ses.webRequest.onBeforeRequest((r, done) => done({ cancel: !(r.url.startsWith(mine) || r.url.startsWith('data:') || r.url.startsWith('blob:' + mine)) }))
  ses.protocol.handle('erpapp', (request) => {
    const url = new URL(request.url)
    if (request.method !== 'GET' || url.host !== host) return new Response('', { status: 404 })
    let path = ''
    try { path = decodeURIComponent(url.pathname).slice(1) } catch { return new Response('', { status: 404 }) }
    if (host === 'ui' && !extname(path)) path = 'desktop.html'          // 页面里的路由都回到入口
    if (!list.has(path)) return new Response('', { status: 404 })
    return new Response(new Uint8Array(readFileSync(join(root, path))), {
      headers: { 'Content-Type': TYPES[extname(path)] ?? 'application/octet-stream', 'Content-Security-Policy': CSP, 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store' },
    })
  })
  return ses
}

/** 不能开新窗口、不能跳到别处、不能刷新成开发者页面 */
export function protect(win: BrowserWindow, home: string) {
  win.removeMenu()
  const page = win.webContents
  page.setWindowOpenHandler(() => ({ action: 'deny' }))
  page.on('will-navigate', (e) => { if (!e.url.startsWith(home)) e.preventDefault() })
  page.on('will-redirect', (e) => e.preventDefault())
  page.on('will-attach-webview', (e) => e.preventDefault())
  page.on('before-input-event', (e, key) => {
    const k = key.key.toLowerCase()
    if (((key.control || key.meta) && ['r', 'u', 'w'].includes(k)) || ((key.control || key.meta) && key.shift && ['i', 'j', 'c'].includes(k)) || ['f5', 'f12'].includes(k)) e.preventDefault()
  })
  if (app.isPackaged) page.on('devtools-opened', () => page.closeDevTools())
}
