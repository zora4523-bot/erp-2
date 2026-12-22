import { QueryClient, useQuery, type UseQueryResult } from '@tanstack/react-query'
import { device } from './android'
import { callDesktop, desktop, exportDesktop } from './desktop'
import { iosVault } from './ios'
import { credential, inApp, save, server, serverError } from './native'
import * as update from './update'

export class ApiError extends Error {
  status: number
  body: Record<string, any>
  constructor(status: number, message: string, body: Record<string, any> = {}) {
    super(message)
    this.status = status
    this.body = body
  }
}

export type Params = Record<string, string | number | boolean | null | undefined>
export type Row = Record<string, any>

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))

export function query(params?: Params) {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params ?? {})) if (v !== undefined && v !== null && v !== '' && v !== false) s.set(k, String(v))
  const out = s.toString()
  return out ? '?' + out : ''
}

/**
 * 都带上页面的版本号：服务器据此给新页面、要求升级。网页靠 Cookie 登录；
 * App 再带上平台和外壳级别（服务器只给外壳跑得动的页面）、自己保管的凭证，不带 Cookie
 */
function headers(json: boolean, scoped: boolean): Record<string, string> {
  const token = credential.get()
  const me = client.getQueryData<Row>(ME)
  return {
    ...(scoped && me?.company ? { 'X-ERP-Book': String(me.company.generation ?? 0), 'X-ERP-Context': me.account.id + '/' + me.company.id } : {}),
    'X-ERP': '1',
    ...update.clientHeaders(),
    ...(token ? { Authorization: 'Bearer ' + token } : {}),
    ...(json ? { 'Content-Type': 'application/json' } : {}),
  }
}

const credentials: RequestCredentials = inApp ? 'omit' : 'same-origin'

/** 不用登录就能调的接口 */
const OPEN = new Set(['/login', '/login/device', '/signup', '/open', '/public/info'])

/** 当前登录的人，Session 用 useGet('/me') 查，键就是这个 */
export const ME = ['/me', null] as const
export const REMINDERS = ['device-reminders'] as const

/**
 * 发一个请求。接口、导出、图片都从这里走：服务器地址、请求头、凭证在这里加，
 * “没登录”“App 太旧”“有新页面”也在这里统一处理。网络不通时抛出 fetch 自己的错误，由调用的地方决定要不要重试。
 */
async function send(method: string, path: string, body?: BodyInit, json = false, signal?: AbortSignal): Promise<Response> {
  const r = desktop ? await relay(method, path, body) : await direct(method, path, body, json, signal)
  update.seen(r)
  if (r.status === 426) {      // 这一版被撤回了，或者太旧了：能换新页面就换，换不了再请他升级
    const b = await r.clone().json().catch(() => ({}))
    void update.refused(b.code ?? 'upgrade', b.need ?? '', r.headers.get('X-ERP-Bundle') ?? '')
  }
  if (r.status === 401 && !OPEN.has(path.split('?')[0])) await signedOut()
  return r
}

/** Windows 客户端：交给主进程去发。没到服务器的（status 0）在这里报错；只有查询断了网才抛出普通错误，让外面重试 */
async function relay(method: string, path: string, body?: BodyInit): Promise<Response> {
  const r = await callDesktop(method, path, body)
  if (!r.status) {
    if (method === 'GET' && r.body.code === 'network') throw new Error(r.body.error)
    throw new ApiError(0, r.body.error, r.body)
  }
  if ('bytes' in r && r.bytes) return new Response(r.bytes, { status: r.status, headers: { 'content-type': r.type! } })
  return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'content-type': 'application/json' } })
}

async function direct(method: string, path: string, body?: BodyInit, json = false, signal?: AbortSignal): Promise<Response> {
  if (inApp && !server()) throw new ApiError(401, '请先填服务器地址')          // App 还没填地址，先去登录页
  if (inApp && !credential.get() && !OPEN.has(path.split('?')[0])) throw new ApiError(401, '请先登录')      // 没凭证不用问服务器，服务器连不上时也能直接进登录页
  if (serverError()) throw new ApiError(400, serverError())
  const address = server(), session = credential.get()
  const r = await fetch(address + '/api' + path, {
    method, credentials, headers: headers(json, path !== '/logout'), body, signal, redirect: inApp ? 'error' : 'follow',
    keepalive: !!(device || iosVault) && path === '/logout',
  })
  if (inApp && (address !== server() || session !== credential.get())) throw new ApiError(401, '登录状态已改变')
  return r
}

/**
 * 手机先发出注销请求，随即清除设备凭证。服务器无响应也能退回登录页。
 * Windows 客户端由主进程先问没保存的内容，再注销、换窗口；用户选了留下时 code 是 stay。
 */
export async function logout() {
  if (desktop) return void (await api('POST', '/logout'))
  const revoking = send('POST', '/logout')
  if (device || iosVault) {
    // 本机先退出，给跨域请求留一次往返。不让离线或弱网拖住返回登录页。
    const revoked = revoking.catch(() => {})
    await credential.set(null)
    await Promise.race([revoked, wait(800)])
    return
  }
  if (inApp) {
    await revoking.catch(() => {})
  } else {
    const response = await revoking
    if (!response.ok && response.status !== 401) throw new Error('未能退出登录')
  }
  await credential.set(null)
}

/** 登录失效：丢掉凭证，回到登录页 */
async function signedOut() {
  const clearing = credential.set(null)
  // /me 自己也可能正在返回 401。清掉旧身份的数据但保留它的观察者，避免反复重查。
  client.setQueryData(ME, null)
  client.removeQueries({ predicate: (q) => q.queryKey[0] !== '/me' && q.queryKey[0] !== '/open' && q.queryKey[0] !== '/public/info' })
  await clearing
}

export interface ApiOptions {
  /** 显式指定在网络中断或服务器返回 503 (`code: 'retry'`) 时是否允许自动重试 */
  retryable?: boolean
  /** 调用方显式传入的幂等键（UUID 或 32 位十六进制字符串） */
  idempotencyKey?: string
}

const IDEMPOTENCY_KEY_RE = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})$/i

export function isIdempotencyKey(value: unknown): boolean {
  return typeof value === 'string' && IDEMPOTENCY_KEY_RE.test(value)
}

/**
 * 判定请求在网络中断或 503 (`code: 'retry'`) 时是否允许自动重试：
 * 1. 若调用方显式传入 `options.retryable`，严格以显式值为准；
 * 2. `GET` / `HEAD` 默认安全可重试；
 * 3. 若显式传入合法 `options.idempotencyKey`，允许重试；
 * 4. 兼容现有单据/审核接口：仅当请求体含合法幂等键格式的 `key`
 *    （排除普通配置键如 `{ key: 'app_name', value: '...' }`），
 *    或含 `do` 动作且不为 `'printed'` 时允许重试。
 */
export function canRetryRequest(method: string, body?: unknown, options?: ApiOptions): boolean {
  if (typeof options?.retryable === 'boolean') return options.retryable
  const upper = method.toUpperCase()
  if (upper === 'GET' || upper === 'HEAD') return true
  if (options?.idempotencyKey && isIdempotencyKey(options.idempotencyKey)) return true
  if (typeof body !== 'object' || body === null || body instanceof Blob) return false
  const record = body as Record<string, unknown>
  if ('key' in record && isIdempotencyKey(record.key)) return true
  if ('do' in record && typeof record.do === 'string' && record.do.length > 0 && record.do !== 'printed') return true
  return false
}

/**
 * 判定响应是否属于可自动重试的临时错误。
 * 只有 HTTP 503 且响应体明确带有 `code: 'retry'` 才重试，
 * 避免数据库未连接、配置缺失等其他 503 误触发重试。
 */
export function isRetryableResponse(status: number, data: unknown): boolean {
  return status === 503 && typeof data === 'object' && data !== null && (data as Record<string, unknown>).code === 'retry'
}

/**
 * 调接口，收发 JSON。服务器正忙 (`503` + `code: 'retry'`) 或网络断了一下时，
 * 只有重复提交也不会出错的请求才自动重试：查询，以及显式标记或带合法幂等键/审核动作的请求。
 */
export async function api<T = any>(method: string, path: string, body?: unknown, options?: ApiOptions): Promise<T> {
  const raw = body instanceof Blob
  const safe = desktop ? method === 'GET' : canRetryRequest(method, body, options)
  const address = server(), session = credential.get()
  for (let turn = 0; ; turn++) {
    if (inApp && (address !== server() || session !== credential.get())) throw new ApiError(401, '登录状态已改变')
    let r: Response
    try {
      r = await send(method, path, body === undefined ? undefined : raw ? (body as Blob) : JSON.stringify(body), body !== undefined && !raw)
    } catch (e) {
      if (e instanceof ApiError) throw e
      if (safe && turn < (desktop ? 2 : 3)) {
        await wait(500 * 2 ** turn)
        continue
      }
      throw new ApiError(0, '网络不通，请检查网络后再试')
    }
    const data = r.headers.get('content-type')?.includes('json') ? await r.json() : {}
    if (safe && turn < (desktop ? 2 : 7) && isRetryableResponse(r.status, data)) {
      await wait(Math.min(300 * 2 ** turn, 8000))
      continue
    }
    if (r.ok) {
      // 加入码错误或切换失败时保留原企业的定时任务，成功后由新页面再次校验企业范围。
      if (device && (path === '/choose' || path === '/join')) {
        await device.reminders({ scope: '', enabled: false }).catch(() => {})
        client.setQueriesData<boolean>({ queryKey: REMINDERS }, () => false)
      }
      // 账套或企业已经切换。不能在旧表单下换掉代次，否则旧内容会写进新账。
      if (path === '/me') {
        const prev = client.getQueryData<Row>(ME)
        if (prev?.company && (prev.account.id !== data?.account?.id || prev.company.id !== data?.company?.id ||
            (prev.company.generation ?? 0) !== (data?.company?.generation ?? 0))) {
          location.replace('/')
          throw new ApiError(409, '企业或账套已切换，正在重新载入')
        }
        // 会话按服务器时区换日。首页和“更多”共享汇总，避免把昨天的数当成今天。
        if (prev?.company && prev.company.today !== data.company.today) {
          void client.invalidateQueries({ queryKey: ['/home'] })
        }
      }
      if (typeof data.token === 'string' && (path === '/login' || path === '/login/device' || path === '/signup')) await credential.set(data.token)          // App 登录或注册成功，收好凭证
      return data as T
    }
    if (data.code === 'book_changed' || data.code === 'context_changed') location.replace('/')
    throw new ApiError(r.status, data.error ?? '出错了，请稍后再试', data)
  }
}

/** 取文件，导出和图片用。网络不通也说成人话 */
async function file(path: string, what: string, signal?: AbortSignal): Promise<Response> {
  let r: Response
  try {
    r = await send('GET', path, undefined, false, signal)
  } catch (e) {
    if (e instanceof ApiError) throw e
    throw new ApiError(0, '网络不通，请检查网络后再试')
  }
  if (!r.ok) {
    const error = await r.json().catch(() => ({}))
    if (error.code === 'book_changed' || error.code === 'context_changed') location.replace('/')
    throw new ApiError(r.status, error.error ?? what, error)
  }
  return r
}

export const post = <T = any>(path: string, body: unknown = {}, options?: ApiOptions) => api<T>('POST', path, body, options)
export const put = <T = any>(path: string, body: unknown, options?: ApiOptions) => api<T>('PUT', path, body, options)

export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: false, refetchOnWindowFocus: true, placeholderData: (old: unknown) => old } },
})

// App 里的图片取回来以后在内存里有个本地地址，缓存丢掉它时（过期、退出登录）把地址也释放掉
client.getQueryCache().subscribe((e) => {
  if (e.type === 'removed' && e.query.queryKey[0] === 'file' && typeof e.query.state.data === 'string') URL.revokeObjectURL(e.query.state.data)
})

/**
 * 查询。path 传 null 时先不查。every 是每隔多少毫秒自动再查一次，也可以看着上次的结果来定。fresh 是每次打开都重新查，配合 isFetchedAfterMount 不用旧的。
 * 页面上已经有内容时，后台再查一次碰上断网或服务器忙，不算出错：内容照旧，不能把人正在填的页面换成一句报错。
 */
export function useGet<T = any>(path: string | null, params?: Params, opts: { keep?: boolean; stale?: number; every?: number | ((data?: T) => number | false); fresh?: boolean } = {}) {
  const q: UseQueryResult<T, ApiError> = useQuery<T, ApiError>({
    queryKey: [path, params ?? null],
    queryFn: () => api<T>('GET', path + query(params)),
    enabled: path !== null,
    staleTime: opts.stale,
    refetchInterval: typeof opts.every === 'function' ? (q) => (opts.every as (data?: T) => number | false)(q.state.data) : opts.every,
    ...(opts.fresh ? { refetchOnMount: 'always' } : {}),
    ...(opts.keep === false || opts.fresh ? { placeholderData: undefined } : {}),
  })
  const soft = !!q.error && (q.error.status === 0 || q.error.status >= 500) && q.data !== undefined
  return soft ? ({ ...q, error: null } as unknown as UseQueryResult<T, ApiError>) : q
}

/** 改完数据以后，页面上所有数字都重新取一遍。转单用的“原单还剩多少”只在打开那一刻看；图片内容不会变，都不用再取 */
export const refresh = () => client.invalidateQueries({ predicate: (q) => !String(q.queryKey[0]).endsWith('/turn') && q.queryKey[0] !== 'file' })

/** 下载文件：取回来交给 save，网页是浏览器下载，App 里是保存或分享 */
export async function download(path: string, params?: Params) {
  // 搜索框防抖期间，页面上填的条件可能尚未传入本次导出。忽略后台页、隐藏页和其他弹窗。
  const dialogs = document.querySelectorAll('dialog[open]')
  const scope = dialogs.item(dialogs.length - 1) ?? document
  if (Array.from(scope.querySelectorAll('[data-filter-pending="true"]')).some(el => el.getClientRects().length)) {
    throw new ApiError(400, '筛选条件正在更新，请稍后再导出')
  }
  if (desktop) {
    const r = await exportDesktop(path + query(params))
    if (r.status !== 200) throw new ApiError(r.status, r.body.error ?? '导出失败', r.body)
    return
  }
  const r = await file(path + query(params), '导出失败')
  const name = decodeURIComponent(r.headers.get('content-disposition')?.split("UTF-8''")[1] ?? '导出.xlsx')
  await save(await r.blob(), name)
}

/** 图片地址。网页直接用接口地址，靠 Cookie；App 里图片标签带不了凭证，先带着凭证取回来，再给它一个本地地址 */
export function useFile(id: number | null): string | undefined {
  const q = useQuery({
    queryKey: ['file', server(), id],
    placeholderData: undefined,
    enabled: inApp && id !== null,
    staleTime: Infinity,
    gcTime: 30 * 60_000,
    queryFn: async ({ signal }) => {
      const image = await (await file(`/files/${id}`, '图片取不到', signal)).blob()
      if (signal.aborted) throw new ApiError(0, '图片请求已取消')
      return URL.createObjectURL(image)
    },
  })
  if (id === null) return undefined
  return inApp ? q.data : `/api/files/${id}`
}

export const newKey = () => crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
