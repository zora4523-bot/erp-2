import { QueryClient, useQuery, type UseQueryResult } from '@tanstack/react-query'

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
  const out = s.toString()
  return out ? '?' + out : ''
}

/**
 * 所有请求都走这里。服务器正忙或网络断了一下时，只有重复提交也不会出错的请求才自动重试：
 * 查询，以及带着编号的开单和收付款（服务器看到同一个编号只会记一次）。
 */
export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const raw = body instanceof Blob
  const safe = method === 'GET' || (typeof body === 'object' && body !== null && ('key' in body || 'do' in body))
  for (let turn = 0; ; turn++) {
    let r: Response
    try {
      r = await fetch('/api' + path, {
        method,
        credentials: 'same-origin',
        headers: { 'X-ERP': '1', ...(body !== undefined && !raw ? { 'Content-Type': 'application/json' } : {}) },
        body: body === undefined ? undefined : raw ? (body as Blob) : JSON.stringify(body),
      })
    } catch {
      if (safe && turn < 3) {
        await wait(500 * 2 ** turn)
        continue
      }
      throw new ApiError(0, '网络不通，请检查网络后再试')
    }
    if (r.status === 503 && safe && turn < 7) {
      await wait(Math.min(300 * 2 ** turn, 8000))
      continue
    }
    const data = r.headers.get('content-type')?.includes('json') ? await r.json() : {}
    if (r.ok) return data as T
    if (r.status === 401 && !path.startsWith('/login') && path !== '/me') client.setQueryData(['/me'], null)
    throw new ApiError(r.status, data.error ?? '出错了，请稍后再试', data)
  }
}

export const post = <T = any>(path: string, body: unknown = {}) => api<T>('POST', path, body)
export const put = <T = any>(path: string, body: unknown) => api<T>('PUT', path, body)

export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: false, refetchOnWindowFocus: true, placeholderData: (old: unknown) => old } },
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

/** 改完数据以后，页面上所有数字都重新取一遍。转单用的“原单还剩多少”只在打开那一刻看，不用再取 */
export const refresh = () => client.invalidateQueries({ predicate: (q) => !String(q.queryKey[0]).endsWith('/turn') })

/** 下载文件：让浏览器自己处理，登录凭证在 Cookie 里。 */
export async function download(path: string, params?: Params) {
  // 搜索框防抖期间，页面上填的条件可能尚未传入本次导出。忽略后台页、隐藏页和其他弹窗。
  const dialogs = document.querySelectorAll('dialog[open]')
  const scope = dialogs.item(dialogs.length - 1) ?? document
  if (Array.from(scope.querySelectorAll('[data-filter-pending="true"]')).some(el => el.getClientRects().length)) {
    throw new ApiError(400, '筛选条件正在更新，请稍后再导出')
  }
  const r = await fetch('/api' + path + query(params), { credentials: 'same-origin' })
  if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).error ?? '导出失败')
  const name = decodeURIComponent(r.headers.get('content-disposition')?.split("UTF-8''")[1] ?? '导出.xlsx')
  const url = URL.createObjectURL(await r.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export const newKey = () => crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
