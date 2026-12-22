import { util } from '@kit.ArkTS'
import { webview } from '@kit.ArkWeb'
import { Answer, BLOCK, PAGE, Frame, Receiver, RequestData, fail, scopePath } from './Policy'
import { Session } from './Session'

export interface Bar {
  items: string[]
  selected: string
}

export const TABS: string[] = ['home', 'docs', 'create', 'products', 'stock', 'cash', 'more']
export function emptyBar(): Bar {
  return { items: [], selected: '' }
}

export class Port {
  private web: webview.WebviewController
  private session: Session
  private receiver: Receiver = new Receiver()
  private toolbar: (bar: Bar) => void
  private loaded: () => void
  private fault: () => void
  private surface?: () => Promise<boolean>
  private alive: boolean = true
  private sending: number = 0
  private cleanup: number = -1
  private epoch: number = 0

  constructor(web: webview.WebviewController, session: Session, toolbar: (bar: Bar) => void, loaded: () => void, fault: () => void,
    surface?: () => Promise<boolean>) {
    this.web = web
    this.session = session
    this.toolbar = toolbar
    this.loaded = loaded
    this.fault = fault
    this.surface = surface
  }

  private trusted(): boolean {
    try { return this.alive && this.web.getUrl() === PAGE }
    catch { return false }
  }

  close(): void {
    this.alive = false
    this.receiver.reset()
    clearTimeout(this.cleanup)
    this.session.close()
    try { this.web.deleteJavaScriptRegister('ErpHost') } catch {}
  }

  event(name: string): void {
    if (this.trusted() && (TABS.includes(name) || ['back','resume'].includes(name))) {
      this.web.runJavaScript("window.erpEvent?.('" + name + "')").catch(() => {})
    }
  }

  // Only this synchronous method is registered. No network or disk I/O on its call stack.
  deliver(message: string): boolean {
    if (typeof message !== 'string' || message.length > BLOCK * 6 + 200 || !this.trusted()) return false
    try {
      const frame = JSON.parse(message) as Frame
      const text = this.receiver.read(frame, this.epoch, Date.now())
      clearTimeout(this.cleanup)
      if (text === undefined) {
        this.cleanup = setTimeout(() => this.receiver.reset(), 10000)
        return true
      }
      const req = JSON.parse(text) as RequestData
      if (this.sending >= 32) return false
      this.sending++
      setTimeout(() => {
        this.route(frame.id, frame.epoch, req).catch(() => {}).finally(() => { this.sending-- })
      }, 0)
      return true
    } catch { return false }
  }

  private updateBar(body: string): Answer {
    const bar = JSON.parse(body) as Bar
    if (!bar || !Array.isArray(bar.items) || bar.items.length > 5 || typeof bar.selected !== 'string' ||
      bar.items.some((name: string) => !TABS.includes(name)) ||
      (bar.items.length > 0 && !this.session.company)) return fail(400, '导航状态错误')
    this.toolbar(bar)
    return new Answer(200)
  }

  private async route(id: number, epoch: number, req: RequestData): Promise<void> {
    if (!this.trusted() || epoch !== this.epoch) return
    let answer: Answer
    try {
      if (req.op === 'hello') this.loaded()
      if (this.surface && req.op === 'options' && !this.session.token && epoch === 0) {
        if (!(await this.surface()) || !this.trusted() || epoch !== this.epoch) return
      }
      if (req.op === 'bar' && req.path === '' && req.method === '' && req.body.length <= 300) {
        answer = this.updateBar(req.body)
      } else {
        answer = await this.session.run(req, epoch)
      }
    } catch { answer = fail(400, '请求处理失败') }
    if (!this.trusted() || epoch !== this.epoch) return
    const next = this.session.epoch
    if (next !== epoch) {
      if (answer.next !== next) return
      this.epoch = next
      this.receiver.reset()
      this.toolbar(emptyBar())
    }
    const bytes = util.TextEncoder.create().encodeInto(answer.payload)
    const coder = new util.Base64Helper()
    for (let offset = 0; offset < bytes.length; offset += BLOCK) {
      if (!this.trusted() || next !== this.epoch) return
      const data = coder.encodeToStringSync(bytes.slice(offset, offset + BLOCK))
      const last = offset + BLOCK >= bytes.length
      try {
        await this.web.runJavaScript("window.erpReply(" + id + "," + next + "," + answer.status + "," +
          (offset / BLOCK) + "," + last + ",'" + data + "')")
      } catch {
        if (this.trusted() && next === this.epoch) this.fault()
        return
      }
    }
  }

  resource(url: string): WebResourceResponse | null {
    if ([PAGE, 'resource://rawfile/app.js', 'resource://rawfile/app.css', 'resource://rawfile/icon.svg'].includes(url)) return null
    const response = new WebResourceResponse()
    const epoch = this.session.epoch
    const path = scopePath(epoch, url)
    response.setResponseCode(403)
    response.setReasonMessage('Forbidden')
    response.setResponseHeader([{ headerKey: 'Cache-Control', headerValue: 'no-store' }])
    response.setResponseData('')
    if (!path || !this.session.company || !this.trusted()) return response
    response.setResponseIsReady(false)
    this.session.net.send('GET', path, this.session.token, this.session.company, undefined, 2 * 1024 * 1024)
      .then((result) => {
        if (this.trusted() && epoch === this.session.epoch && result.status === 200 &&
          ['image/jpeg','image/png','image/webp'].includes(result.mime)) {
          response.setResponseCode(200)
          response.setReasonMessage('OK')
          response.setResponseMimeType(result.mime)
          response.setResponseData(result.bytes)
        }
      }).catch(() => {}).finally(() => response.setResponseIsReady(true))
    return response
  }
}
