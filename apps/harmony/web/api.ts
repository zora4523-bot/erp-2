import { QueryClient, useQuery, type UseQueryResult } from '@tanstack/react-query'
import { workbookFields } from './workbooks'
import { epoch, retryable, send, signal, stale } from './host'
import { photoURL } from './host'

export const useFile = (id: number | null) => id ? photoURL(id) : undefined

export class ApiError extends Error {
  constructor(public status: number, message: string, public body: Record<string, any> = {}) {
    super(message)
  }
}
export type Params = Record<string, string | number | boolean | null | undefined>
export type Row = Record<string, any>
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))

export function query(params?: Params) {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params ?? {})) if (v !== undefined && v !== null && v !== '' && v !== false) s.set(k, String(v))
  return s.toString() ? '?' + s.toString() : ''
}

export async function device(op: string, body = '', path = '', method = '') {
  const r = await send(op, method, path, body)
  if (r.status >= 200 && r.status < 300) return r.data
  if ((op === 'import' || op === 'photo') && (r.status === 0 || r.status >= 500)) signal('uncertain', '文件处理结果未知')
  throw new ApiError(r.status, r.data.error ?? '操作失败', r.data)
}

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const scope = epoch(), retry = retryable(method, path, body)
  for (let turn = 0; ; turn++) {
    if (scope !== epoch()) throw stale()
    let r: Awaited<ReturnType<typeof send>>
    try {
      r = await send('api', method, path, body === undefined ? '' : JSON.stringify(body))
    } catch (e) {
      if (method !== 'GET' && scope === epoch()) signal('uncertain', '未收到操作回执')
      throw e
    }
    if (r.status >= 200 && r.status < 300) {
      signal('network', 'up')
      // 跨过零点以后，首页和“更多”的汇总都要重取
      if (path === '/me') {
        const before = client.getQueryData<Row>(['/me', null])?.company?.today
        if (before && before !== r.data?.company?.today) void client.invalidateQueries({ queryKey: ['/home'] })
      }
      if (path === '/logout') signal('loggedOut')
      if (path === '/password') signal('preferences')
      return r.data as T
    }
    const network = (r.status === 0 && r.data.code === 'network') || r.status === 503
    if (network) signal('network', 'down')
    if (network && retry && turn < 2 && scope === epoch()) {
      await wait(500 * 2 ** turn)
      continue
    }
    if (method !== 'GET' && scope === epoch() && (network || r.status >= 500) &&
        !['/login', '/choose', '/join', '/logout'].includes(path)) signal('uncertain', '未收到可靠的保存结果')
    if (r.status === 402 || r.status === 403) {
      if (path !== '/me' && path !== '/choose' && path !== '/join') void client.invalidateQueries({ queryKey: ['/me'] })
    }
    throw new ApiError(r.status, r.data.error ?? '出错了，请稍后再试', r.data)
  }
}

export const post = <T = any>(path: string, body: unknown = {}) => api<T>('POST', path, body)
export const put = <T = any>(path: string, body: unknown) => api<T>('PUT', path, body)

export const client = new QueryClient({
  defaultOptions: { queries: { networkMode: 'always', staleTime: 5_000, gcTime: 90_000, retry: false, refetchOnWindowFocus: true } },
})

export function useGet<T = any>(path: string | null, params?: Params, opts: { keep?: boolean; stale?: number; every?: number | ((data?: T) => number | false); fresh?: boolean } = {}) {
  const q: UseQueryResult<T, ApiError> = useQuery<T, ApiError>({
    queryKey: [path, params ?? null],
    queryFn: () => api<T>('GET', path + query(params)),
    enabled: path !== null,
    staleTime: opts.stale,
    refetchInterval: typeof opts.every === 'function' ? (q) => (opts.every as (data?: T) => number | false)(q.state.data) : opts.every,
    ...(opts.fresh ? { refetchOnMount: 'always' } : {}),
    ...(opts.keep === false || opts.fresh ? { placeholderData: undefined } : { placeholderData: (old, prev) => prev?.queryKey[0] === path ? old : undefined }),
  })
  const soft = !!q.error && (q.error.status === 0 || q.error.status >= 500) && q.data !== undefined
  return soft ? ({ ...q, error: null } as unknown as UseQueryResult<T, ApiError>) : q
}

export const refresh = () => client.invalidateQueries({ predicate: (q) => !String(q.queryKey[0]).endsWith('/turn') })

export async function download(path: string, params?: Params) {
  // 搜索框还没把刚输入的条件交给页面时先不导出。只看最上面的弹窗
  const dialogs = document.querySelectorAll('dialog[open]')
  const scope = dialogs.item(dialogs.length - 1) ?? document
  if (Array.from(scope.querySelectorAll('[data-filter-pending="true"]')).some(el => el.getClientRects().length)) {
    throw new Error('筛选条件正在更新，请稍后再导出')
  }
  const fields = workbookFields[path.replace(/\/\d+/g, '/{ref}')]
  if (!fields) throw new Error('此页面没有工作簿')
  const filters = Object.fromEntries(Object.entries(params ?? {}).filter(([key]) => fields.includes(key)))
  await device('save', '', path + query(filters), 'GET')
  signal('saved')
}

export const newKey = () => crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
