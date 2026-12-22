import { rcp } from '@kit.RemoteCommunicationKit'
import { util } from '@kit.ArkTS'
import { DEBUG, VERSION_NAME, BUNDLE_NAME } from 'BuildProfile'
import { ORIGIN, LAB, APP_ID, LAB_ORIGIN } from './Target'
import { Answer, fail, LIMIT } from './Policy'

const MB = 1024 * 1024
// Retain one bounded copy until the picker returns. The RCP callback's buffer can be
// reused by the system. A fixed number of pages also bounds overhead for tiny chunks.
const BLOCK = 256 * 1024
export class Download {
  private blocks: ArrayBuffer[] = []
  size: number = 0

  append(data: ArrayBuffer): void {
    const source = new Uint8Array(data)
    let start = 0
    while (start < source.length) {
      const offset = this.size % BLOCK
      if (offset === 0) this.blocks.push(new ArrayBuffer(BLOCK))
      const count = Math.min(BLOCK - offset, source.length - start)
      new Uint8Array(this.blocks[this.blocks.length - 1], offset, count).set(source.subarray(start, start + count))
      this.size += count
      start += count
    }
  }

  read(start: number, limit: number = BLOCK): ArrayBuffer {
    if (start < 0 || start >= this.size) return new ArrayBuffer(0)
    const offset = start % BLOCK
    const block = this.blocks[Math.floor(start / BLOCK)]
    const count = Math.min(BLOCK - offset, this.size - start, limit)
    if (count === BLOCK) return block
    return block.slice(offset, offset + count)
  }

  // Only a failed service call may need a contiguous JSON body.
  errorBody(): ArrayBuffer {
    if (this.size > 8 * MB) return new ArrayBuffer(0)
    const body = new Uint8Array(this.size)
    for (let i = 0; i < this.size; i += BLOCK) {
      body.set(new Uint8Array(this.read(i)), i)
    }
    return body.buffer as ArrayBuffer
  }
}

export class Data {
  status: number
  bytes: ArrayBuffer
  mime: string
  constructor(status: number, bytes: ArrayBuffer, mime: string) {
    this.status = status
    this.bytes = bytes
    this.mime = mime
  }
  json(): Answer {
    if (this.status === 0) return fail(0, '网络未连接或请求超时，请检查网络', 'network')
    if (this.status === 413 && this.bytes.byteLength === 0) return fail(413, '数据过大，请缩小查询范围')
    if (this.status >= 300 && this.status < 400) return fail(502, '服务地址发生跳转，已阻止')
    if (this.status === 204) return new Answer(204)
    if (!this.mime.includes('json') || this.bytes.byteLength > 8 * MB) return fail(502, '服务器响应异常，请核对结果')
    const value = util.TextDecoder.create('utf-8').decodeToString(new Uint8Array(this.bytes))
    try {
      JSON.parse(value)
      return new Answer(this.status, value)
    } catch { return fail(502, '服务器响应不完整，请核对结果') }
  }
}

export function configured(): boolean {
  if (BUNDLE_NAME !== APP_ID) return false
  if (LAB) return DEBUG && BUNDLE_NAME.endsWith('.lab') && ORIGIN === LAB_ORIGIN && LAB_ORIGIN.length > 0
  // The compilation rehearsal is usable for offline rendering checks only.
  if (/[.](verify|lab|test|example|debug)($|[.])/i.test(BUNDLE_NAME) || /[/.]example([.:]|$)/i.test(ORIGIN)) return false
  return !DEBUG && !LAB_ORIGIN && /^https:\/\/[a-z0-9.-]+\.[a-z]{2,}(:\d{1,5})?$/.test(ORIGIN)
}

export class Transport {
  // Generation of the ledger shown on screen. The service refuses a write from an earlier ledger.
  book: string = ''
  private session: rcp.Session = rcp.createSession({
    requestConfiguration: { transfer: {
      autoRedirect: false, timeout: { connectMs: 6000, transferMs: 25000, inactivityMs: 12000 }
    } }
  })

  close(): void {
    try { this.session.cancel() } catch {}
    try { this.session.close() } catch {}
  }

  async send(method: string, path: string, token: string = '', company: number = 0,
    content?: string | ArrayBuffer, max: number = 8 * MB, reminder: boolean = false, download?: Download): Promise<Data> {
    if (!configured() || (reminder && !((path === '/home/reminders' && method === 'GET') || (path === '/reminders' && method === 'DELETE')))) throw new Error('未配置服务器')
    const headers: rcp.RequestHeaders = {
      'x-erp': '1', 'x-erp-app': '1', 'x-erp-platform': 'harmony', 'x-erp-version': VERSION_NAME
    }
    if (token) headers['authorization'] = (reminder ? 'Reminder ' : 'Bearer ') + token
    const accountPath = ['/me', '/choose', '/join', '/password', '/logout', '/devices'].includes(path) ||
      path.startsWith('/devices/')
    if (!accountPath && company > 0) {
      headers['x-erp-company'] = company.toString()
      if (this.book && !reminder) headers['x-erp-book'] = this.book
    }
    if (typeof content === 'string') {
      if (util.TextEncoder.create().encodeInto(content).length > LIMIT) return new Data(413, new ArrayBuffer(0), '')
      headers['content-type'] = 'application/json'
    } else if (content) {
      headers['content-type'] = 'application/octet-stream'
    }
    const request = new rcp.Request(ORIGIN + '/api' + path, method, headers, content)
    const route = path.split('?')[0]
    if (route.endsWith('/export') || route.includes('-import/') ||
      route.includes('/import') || route.includes('/template') || route.startsWith('/export/') || route === '/files') {
      request.configuration = { transfer: {
        autoRedirect: false, timeout: { connectMs: 6000, transferMs: 90000, inactivityMs: 60000 }
      } }
    }
    let size = 0
    const parts: Uint8Array[] = []
    request.destination = (part: ArrayBuffer): void => {
      size += part.byteLength
      if (size > max) { this.session.cancel(request); return }
      if (download) download.append(part)
      else parts.push(new Uint8Array(part.slice(0)))
    }
    try {
      const response = await this.session.fetch(request)
      if (size > max) return new Data(413, new ArrayBuffer(0), '')
      const mime = (response.headers['content-type'] ?? response.headers['Content-Type'] ?? '').toString().split(';')[0].toLowerCase()
      if (download) {
        const body = response.statusCode !== 200 && mime.includes('json') ? download.errorBody() : new ArrayBuffer(0)
        return new Data(response.statusCode, body, mime)
      }
      const bytes = new Uint8Array(size)
      let offset = 0
      for (const part of parts) {
        bytes.set(part, offset)
        offset += part.length
      }
      return new Data(response.statusCode, bytes.buffer as ArrayBuffer, mime)
    } catch { return new Data(size > max ? 413 : 0, new ArrayBuffer(0), '') }
  }

  async api(method: string, path: string, token: string = '', company: number = 0,
    content?: string | ArrayBuffer): Promise<Answer> {
    return (await this.send(method, path, token, company, content)).json()
  }
}
