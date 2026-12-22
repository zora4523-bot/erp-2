import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

const STUBS = {
  './android': `export const device = null`,
  './desktop': `export const desktop = null, callDesktop = null, exportDesktop = null`,
  './ios': `export const iosVault = null`,
  './native': `
    export const credential = { get: () => null, async set() {} }
    export const inApp = false
    export async function save() {}
    export const server = () => ''
    export const serverError = () => ''
  `,
  './update': `
    export const clientHeaders = () => ({})
    export function seen() {}
    export async function refused() {}
  `,
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.endsWith('/apps/web/src/api.ts') && specifier in STUBS) {
      return { url: `stub:${specifier}`, shortCircuit: true }
    }
    return nextResolve(specifier, context)
  },
  load(url, context, nextLoad) {
    if (url.startsWith('stub:')) {
      const key = url.slice(5)
      return { format: 'module', source: STUBS[key], shortCircuit: true }
    }
    return nextLoad(url, context)
  },
})

const { api, canRetryRequest, isIdempotencyKey, isRetryableResponse, newKey, post, put } = await import('../src/api.ts')

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

async function withMockFetch(responses, fn) {
  const originalFetch = globalThis.fetch
  const originalSetTimeout = globalThis.setTimeout
  let calls = 0
  globalThis.setTimeout = (cb, ...args) => originalSetTimeout(cb, 0, ...args)
  globalThis.fetch = async () => {
    const idx = Math.min(calls, responses.length - 1)
    calls++
    return responses[idx]()
  }
  try {
    await fn(() => calls)
  } finally {
    globalThis.fetch = originalFetch
    globalThis.setTimeout = originalSetTimeout
  }
}

test('canRetryRequest: GET / HEAD 默认可重试', () => {
  assert.equal(canRetryRequest('GET'), true)
  assert.equal(canRetryRequest('get'), true)
  assert.equal(canRetryRequest('HEAD'), true)
  assert.equal(canRetryRequest('POST', {}), false)
  assert.equal(canRetryRequest('PUT', { name: 'foo' }), false)
})

test('canRetryRequest: 配置类 { key: "app_name", value: "x" } 不会误触发重试', () => {
  assert.equal(canRetryRequest('PUT', { key: 'app_name', value: 'x' }), false)
  assert.equal(canRetryRequest('POST', { key: 'feature.flag', value: true }), false)
  assert.equal(canRetryRequest('POST', { key: '' }), false)
  assert.equal(canRetryRequest('POST', { key: 123 }), false)
})

test('canRetryRequest: 合法幂等键和审核 do 动作保留兼容，printed 不重试', () => {
  const uuid = '550e8400-e29b-41d4-a716-446655440000'
  const hex32 = '0123456789abcdef0123456789abcdef'
  assert.equal(isIdempotencyKey(uuid), true)
  assert.equal(isIdempotencyKey(hex32), true)
  assert.equal(isIdempotencyKey(newKey()), true)
  assert.equal(isIdempotencyKey('app_name'), false)

  assert.equal(canRetryRequest('POST', { key: uuid }), true)
  assert.equal(canRetryRequest('POST', { key: hex32 }), true)
  assert.equal(canRetryRequest('POST', {}, { idempotencyKey: uuid }), true)
  assert.equal(canRetryRequest('POST', {}, { idempotencyKey: 'not-a-key' }), false)

  assert.equal(canRetryRequest('POST', { do: 'void' }), true)
  assert.equal(canRetryRequest('POST', { do: 'printed' }), false)
  assert.equal(canRetryRequest('POST', { do: '' }), false)
})

test('canRetryRequest: 显式 retryable 优先级最高', () => {
  const uuid = '550e8400-e29b-41d4-a716-446655440000'
  assert.equal(canRetryRequest('POST', { key: uuid }, { retryable: false }), false)
  assert.equal(canRetryRequest('GET', undefined, { retryable: false }), false)
  assert.equal(canRetryRequest('PUT', { key: 'app_name', value: 'x' }, { retryable: true }), true)
  assert.equal(canRetryRequest('POST', { do: 'printed' }, { retryable: true }), true)
})

test('isRetryableResponse: 只有 503 且 code === "retry" 才重试', () => {
  assert.equal(isRetryableResponse(503, { code: 'retry', error: '服务器正忙' }), true)
  assert.equal(isRetryableResponse(503, { error: '数据库还没接上' }), false)
  assert.equal(isRetryableResponse(503, { code: 'maintenance' }), false)
  assert.equal(isRetryableResponse(500, { code: 'retry' }), false)
  assert.equal(isRetryableResponse(400, { code: 'retry' }), false)
  assert.equal(isRetryableResponse(429, { code: 'retry' }), false)
})

test('api: GET 收到 503 code=retry 会自动重试并成功', async () => {
  await withMockFetch([
    () => jsonResponse(503, { code: 'retry', error: '服务器正忙' }),
    () => jsonResponse(200, { ok: true }),
  ], async (getCalls) => {
    const res = await api('GET', '/ping')
    assert.deepEqual(res, { ok: true })
    assert.equal(getCalls(), 2)
  })
})

test('put: 配置类 PUT { key: "app_name", value: "x" } 收到 503 code=retry 不会自动重试', async () => {
  await withMockFetch([
    () => jsonResponse(503, { code: 'retry', error: '服务器正忙' }),
    () => jsonResponse(200, { ok: true }),
  ], async (getCalls) => {
    await assert.rejects(
      () => put('/settings', { key: 'app_name', value: 'x' }),
      (err) => err.status === 503,
    )
    assert.equal(getCalls(), 1)
  })
})

test('post: 显式 retryable: false 即使带合法幂等 key 也不重试', async () => {
  await withMockFetch([
    () => jsonResponse(503, { code: 'retry', error: '服务器正忙' }),
    () => jsonResponse(200, { ok: true }),
  ], async (getCalls) => {
    await assert.rejects(
      () => post('/docs', { key: '550e8400-e29b-41d4-a716-446655440000' }, { retryable: false }),
      (err) => err.status === 503,
    )
    assert.equal(getCalls(), 1)
  })
})

test('put: 显式 retryable: true 收到 503 code=retry 会重试并成功', async () => {
  await withMockFetch([
    () => jsonResponse(503, { code: 'retry', error: '服务器正忙' }),
    () => jsonResponse(200, { saved: true }),
  ], async (getCalls) => {
    const res = await put('/settings', { key: 'app_name', value: 'x' }, { retryable: true })
    assert.deepEqual(res, { saved: true })
    assert.equal(getCalls(), 2)
  })
})

test('api: 非 code=retry 的 503 和 4xx 即使 GET 也不重试', async () => {
  await withMockFetch([
    () => jsonResponse(503, { error: '数据库还没接上' }),
  ], async (getCalls) => {
    await assert.rejects(
      () => api('GET', '/ping'),
      (err) => err.status === 503,
    )
    assert.equal(getCalls(), 1)
  })

  await withMockFetch([
    () => jsonResponse(400, { error: '参数错误', code: 'retry' }),
  ], async (getCalls) => {
    await assert.rejects(
      () => api('GET', '/ping'),
      (err) => err.status === 400,
    )
    assert.equal(getCalls(), 1)
  })
})
