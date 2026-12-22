import { QueryClient, useQuery, type UseQueryResult } from '@tanstack/react-query'

export class ApiError extends Error {
  status: number
  code?: string
  constructor(status: number, message: string, code?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export type Params = Record<string, string | number | boolean | null | undefined>

export const MAX_QUERY_RETRIES = 2

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** 仅允许在网络错误（status=0）或 503 上做有限次数重试 */
export function isRetryableError(err: unknown): boolean {
  if (!(err instanceof ApiError)) return false
  return err.status === 0 || err.status === 503
}

export function query(params?: Params): string {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== undefined && v !== null && v !== '' && v !== false) s.set(k, String(v))
  }
  const out = s.toString()
  return out ? '?' + out : ''
}

let unauthorizedHandler: (() => void) | null = null

export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler
}

function buildHeaders(json: boolean): Record<string, string> {
  return {
    'X-ERP': '1',
    ...(json ? { 'Content-Type': 'application/json' } : {}),
  }
}

async function send(method: string, path: string, body?: BodyInit, json = false): Promise<Response> {
  const r = await fetch('/api' + path, {
    method,
    credentials: 'same-origin',
    headers: buildHeaders(json),
    body,
  })
  const cleanPath = path.split('?')[0]
  if (r.status === 401 && cleanPath !== '/ops/login' && cleanPath !== '/ops/logout') {
    unauthorizedHandler?.()
  }
  return r
}

/**
 * 统一请求函数。同源 Cookie 鉴权，绝不发送 Bearer 令牌，绝不写入浏览器本地存储。
 * 查询（GET/HEAD）仅在网络异常或 503 时重试最多 MAX_QUERY_RETRIES 次；写操作绝不自动重试。
 */
export async function api<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
  const upper = method.toUpperCase()
  const isRead = upper === 'GET' || upper === 'HEAD'
  const raw = body instanceof Blob
  const maxRetries = isRead ? MAX_QUERY_RETRIES : 0

  for (let attempt = 0; ; attempt++) {
    let r: Response
    try {
      r = await send(
        upper,
        path,
        body === undefined ? undefined : raw ? (body as Blob) : JSON.stringify(body),
        body !== undefined && !raw,
      )
    } catch (e) {
      if (e instanceof ApiError) throw e
      if (attempt < maxRetries) {
        await wait(400 * 2 ** attempt)
        continue
      }
      throw new ApiError(0, '网络不通，请检查网络后再试')
    }

    const isJson = r.headers.get('content-type')?.includes('json') ?? false
    const data = isJson ? ((await r.json().catch(() => ({}))) as Record<string, unknown>) : {}

    if (r.status === 503 && attempt < maxRetries) {
      await wait(400 * 2 ** attempt)
      continue
    }

    if (r.ok) return data as T

    const message = typeof data.error === 'string' && data.error.trim() ? data.error : '出错了，请稍后再试'
    const code = typeof data.code === 'string' ? data.code : undefined
    throw new ApiError(r.status, message, code)
  }
}

export const post = <T = unknown>(path: string, body: unknown = {}) => api<T>('POST', path, body)
export const put = <T = unknown>(path: string, body: unknown) => api<T>('PUT', path, body)

export const client = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchOnWindowFocus: true,
      placeholderData: (old: unknown) => old,
      retry: (failureCount, error) => failureCount < MAX_QUERY_RETRIES && isRetryableError(error),
    },
    mutations: {
      retry: false,
    },
  },
})

export function useGet<T = unknown>(
  path: string | null,
  params?: Params,
  opts: { keep?: boolean; stale?: number } = {},
) {
  const q: UseQueryResult<T, ApiError> = useQuery<T, ApiError>({
    queryKey: [path, params ?? null],
    queryFn: () => api<T>('GET', path + query(params)),
    enabled: path !== null,
    staleTime: opts.stale,
    retry: false, // 重试已在 api() 内受控完成（最多 MAX_QUERY_RETRIES 次）
    ...(opts.keep === false ? { placeholderData: undefined } : {}),
  })
  const soft = !!q.error && (q.error.status === 0 || q.error.status >= 500) && q.data !== undefined
  return soft ? ({ ...q, error: null } as unknown as UseQueryResult<T, ApiError>) : q
}

export const refresh = () =>
  client.invalidateQueries({
    predicate: (q) => q.queryKey[0] !== '/ops/me',
  })
