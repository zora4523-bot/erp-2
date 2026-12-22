/** 只会连一台服务器的 HTTP 客户端。不带 Cookie，不跟随跳转，按实际收到的字节限制大小。 */

export type Fetcher = (url: string, init: RequestInit) => Promise<Response>
export type Raw = { status: number; type: string; name: string; bytes: Uint8Array<ArrayBuffer> }
export type Failure = 'network' | 'timeout' | 'aborted' | 'too_large' | 'redirect'

const SAY: Record<Failure, string> = {
  network: '网络不通，请检查网络后再试',
  timeout: '服务器很久没有答复，请稍后再试',
  aborted: '操作已取消',
  too_large: '内容太大，请缩小范围后再试',
  redirect: '服务器地址不对，请联系管理员',
}

export class Broken extends Error {
  constructor(readonly why: Failure) { super(SAY[why]) }
}

export type Send = {
  method: string
  path: string
  headers: Record<string, string>
  body?: string | Uint8Array<ArrayBuffer>
  signal?: AbortSignal
  timeout?: number
  limit?: number
}

/** 正式包只认 https 的根地址；测试包另外允许本机回环 */
export function checkOrigin(address: string, loopback: boolean): string {
  let u: URL
  try { u = new URL(address) } catch { throw new Error('服务器地址不对') }
  const local = loopback && u.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(u.hostname)
  if (u.origin !== address || (u.protocol !== 'https:' && !local)) throw new Error('服务器必须是不含路径的 HTTPS 根地址')
  return address
}

export class Http {
  constructor(readonly origin: string, private readonly fetcher: Fetcher) {}

  async send({ method, path, headers, body, signal, timeout = 30_000, limit = 32 * 1024 * 1024 }: Send): Promise<Raw> {
    if (!path.startsWith('/api/')) throw new Error('路径不对')
    const clock = AbortSignal.timeout(timeout)
    const stop = signal ? AbortSignal.any([signal, clock]) : clock
    const why = (): Failure => (signal?.aborted ? 'aborted' : clock.aborted ? 'timeout' : 'network')
    try {
      const r = await this.fetcher(this.origin + path, { method, headers, body, signal: stop, redirect: 'manual', credentials: 'omit', cache: 'no-store' })
      if (r.status === 0 || r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400)) {
        await r.body?.cancel().catch(() => {})
        throw new Broken('redirect')
      }
      const parts: Uint8Array[] = []
      let size = 0
      if (r.body) {
        const reader = r.body.getReader()
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          size += value.byteLength
          if (size > limit) {
            await reader.cancel().catch(() => {})
            throw new Broken('too_large')
          }
          parts.push(value)
        }
      }
      if (stop.aborted) throw new Broken(why())
      const bytes = new Uint8Array(size)
      let at = 0
      for (const p of parts) (bytes.set(p, at), at += p.byteLength)
      return { status: r.status, type: r.headers.get('content-type') ?? '', name: decodeName(r.headers.get('content-disposition')), bytes }
    } catch (e) {
      if (e instanceof Broken) throw e
      // Electron 遇到跳转时直接报错，说清楚，别让人去查网络
      if (/redirect/i.test(String((e as Error)?.message))) throw new Broken('redirect')
      throw new Broken(why())
    }
  }
}

function decodeName(value: string | null): string {
  const raw = value?.split("UTF-8''")[1]
  try { return raw ? decodeURIComponent(raw) : '' } catch { return '' }
}

/** 回复不是 JSON（被代理换成了网页之类）就当没收到，不能当成功 */
export function jsonOf(raw: Raw): any {
  if (!raw.type.includes('json')) return undefined
  try { return JSON.parse(Buffer.from(raw.bytes).toString('utf8')) } catch { return undefined }
}
