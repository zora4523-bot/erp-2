// ArkWeb calls only these two fixed entry points. No URL, cookies, script or file handles cross the bridge.
type Reply = { status: number; data: any }
type Pending = {
  hello: boolean; signIn: boolean; signOut: boolean; epoch: number; chunks: string[]; size: number; timer: number
  resolve: (x: Reply) => void; reject: (x: Error) => void
}
declare global {
  interface Window {
    ErpHost?: { deliver(frame: string): boolean }
    erpReply(id: number, epoch: number, status: number, part: number, last: boolean, data: string): void
    erpEvent(name: string): void
  }
}
let sequence = 0, current = 0
const pending = new Map<number, Pending>()
let authenticated = false
export const signedIn = () => authenticated
export const epoch = () => current
export const drafts = new Map<string, string>()
export const stale = () => new Error('登录状态已变更')
export const signal = (name: string, detail = '') => window.dispatchEvent(new CustomEvent('erp:' + name, { detail }))
window.erpEvent = name => signal('event', name)

function drop(id: number, cause: Error) {
  const record = pending.get(id)
  if (record) {
    window.clearTimeout(record.timer)
    pending.delete(id)
    record.reject(cause)
  }
}

window.erpReply = (id, next, status, part, last, data) => {
  const record = pending.get(id)
  if (!record) return
  if (record.epoch !== current || !Number.isSafeInteger(next) || next < current || next > current + 1 ||
      part !== record.chunks.length || data.length > 65536 || (record.size += data.length) > 12 * 1024 * 1024) {
    drop(id, new Error('设备响应异常，请核对结果'))
    return
  }
  record.chunks.push(data)
  if (!last) return
  try {
    const binary = atob(record.chunks.join(''))
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i)
    const parsed = JSON.parse(new TextDecoder().decode(bytes))
    window.clearTimeout(record.timer)
    pending.delete(id)
    if (record.hello && status === 200 && parsed?.restored) authenticated = true
    if (next > current) {
      current = next
      if (record.signIn && status === 200) authenticated = true
      if (record.signOut || status === 401 || parsed.code === 'scope') authenticated = false
      drafts.clear()
      for (const other of pending.keys()) drop(other, stale())
      signal('reset', status >= 400 ? parsed.error : '')
    }
    if (status === 426) signal('upgrade', parsed.need)
    record.resolve({ status, data: parsed })
  } catch { drop(id, new Error('设备回复不完整，请核对结果')) }
}

export function send(op: string, method = '', path = '', body = ''): Promise<Reply> {
  const id = ++sequence
  return new Promise((resolve, reject) => {
    const bridge = window.ErpHost
    if (!bridge || typeof bridge.deliver !== 'function') return reject(new Error('未连接鸿蒙组件，请重新打开应用'))
    const raw = JSON.stringify({ op, method, path, body })
    if (raw.length > 2 * 1024 * 1024 + 65536) return reject(new Error('内容过大，请分批操作'))
    const timer = window.setTimeout(() => drop(id, new Error('设备响应超时，请核对结果后再试')),
      ['api', 'hello', 'options', 'bar'].includes(op) ? 45000 : 240000)
    const signIn = op === 'quickLogin' || path === '/login' || path === '/signup'
    pending.set(id, { hello: op === 'hello', signIn, signOut: path === '/logout', epoch: current, resolve, reject, chunks: [], timer, size: 0 })
    try {
      for (let i = 0, part = 0; i < raw.length; part++) {
        let end = Math.min(i + 48 * 1024, raw.length)
        if (/[\ud800-\udbff]/.test(raw[end - 1])) end--
        const frame = { v: 1, epoch: current, id, part, last: end === raw.length, data: raw.slice(i, end) }
        if (!bridge.deliver(JSON.stringify(frame))) throw new Error('设备拒绝此请求，请重新进入')
        i = end
      }
    } catch (e) { drop(id, e as Error) }
  })
}

export function retryable(method: string, path: string, body?: unknown): boolean {
  if (method === 'GET') return true
  return method === 'POST' && (path === '/docs' || path === '/cash') &&
    !!body && typeof body === 'object' && 'key' in body && typeof body.key === 'string' && body.key.length >= 16
}

export const photoURL = (ref: number) => './photo/' + current + '/' + ref
