/**
 * Windows 客户端的页面这一头。只有桌面版打包（VITE_DESKTOP=1）时才有，网页和手机 App 里 desktop 永远是空的。
 * 页面照常调 api()，到这里换成主进程认识的接口名；登录凭证、服务器地址、文件路径都在主进程，页面拿不到。
 * 会改数据的请求只发一次，结果不明时主进程会记进“待核对”，这里不重试。
 */
import { useSyncExternalStore } from 'react'
import type { AppState, DesktopBridge, FileReply, Reply } from '../../desktop/src/contract'
import { matcher } from './desktop-ops'

declare global {
  interface Window {
    erpDesktop?: DesktopBridge
  }
}

export const desktop: DesktopBridge | null = import.meta.env.VITE_DESKTOP === '1' ? window.erpDesktop ?? null : null

// ---------- 启动状态 ----------

let state: AppState | null = null
let find: ReturnType<typeof matcher> = () => null
const ears = new Set<() => void>()

function take(next: AppState) {
  state = next
  find = matcher(next.ops)
  ears.forEach((f) => f())
}

export async function bootDesktop() {
  take(await desktop!.app.state())
  return state!
}
export const retryDesktop = async () => take(await desktop!.app.retry())
export const repairDesktop = async () => {
  const r = await desktop!.app.repair()
  if (r.status !== 200) throw new Error(r.body.error)
  take(await desktop!.app.state())
}
export const useDesktop = () => useSyncExternalStore((f) => (ears.add(f), () => void ears.delete(f)), () => state)

// ---------- 接口 ----------

const refused = (error: string): Reply => ({ status: 0, body: { error } })

async function identity(path: string, body: any): Promise<Reply> {
  const s = desktop!.session
  if (path === '/me') {
    const r = await s.me()
    if (r.status === 200 && r.body.company && !saved) saved = new Map(Object.entries(await desktop!.prefs.get()))      // 这个人在这家店的偏好，要先知道是谁才取得到
    return r
  }
  if (path === '/login') return s.login(body.phone, body.password)
  if (path === '/choose') return s.choose(body.company)
  if (path === '/join') return s.join(body.company, body.code, body.password ?? null)
  if (path === '/password') return s.password(body.old, body.new)
  return s.logout()
}

const IDENTITY = new Set(['/me', '/login', '/choose', '/join', '/password', '/logout'])

export async function callDesktop(method: string, url: string, body?: BodyInit): Promise<Reply | FileReply> {
  const d = desktop!
  if (IDENTITY.has(url)) return identity(url, typeof body === 'string' ? JSON.parse(body) : undefined)
  const m = find(method, url)
  if (!m) return refused('Windows 客户端里没有这项功能，请到网页版操作')
  const args = { path: m.path, query: m.query, ...(typeof body === 'string' ? { body } : {}) }
  switch (m.kind) {
    case 'read': case 'query': case 'public': return d.business.invoke(m.op, args)
    case 'image': return d.media.image(Object.values(m.path)[0])
    case 'upload': case 'import': case 'check': {
      if (!(body instanceof Blob)) return refused('请先选择文件')
      return d.input.send(m.op, args, { name: body instanceof File ? body.name : '', bytes: await body.arrayBuffer() })
    }
    case 'write': case 'quiet': {
      const begun = await d.intent.begin(m.op)
      return begun.status === 200 ? d.intent.submit(begun.body.handle, args) : begun
    }
    default: return refused('这项操作不能这样调用')
  }
}

/** 导出：主进程弹出另存为，取好内容写进去。取消了不算错 */
export async function exportDesktop(url: string): Promise<Reply> {
  const m = find('GET', url)
  if (m?.kind !== 'export') return refused('Windows 客户端里没有这项导出')
  return desktop!.output.export(m.op, { path: m.path, query: m.query })
}

// ---------- 本机记住的显示偏好 ----------

let saved: Map<string, string> | null = null

/** 首页布局、纸张、打印设置这类偏好。网页和手机放 localStorage；桌面端的窗口什么都不落盘，交给主进程加密存 */
export const prefs: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> = desktop ? {
  getItem: (key) => saved?.get(key) ?? null,
  setItem: (key, value) => (saved?.set(key, value), void desktop.prefs.set(key, value)),
  removeItem: (key) => (saved?.delete(key), void desktop.prefs.set(key, null)),
} : {
  getItem: (key) => localStorage.getItem(key),
  setItem: (key, value) => localStorage.setItem(key, value),
  removeItem: (key) => localStorage.removeItem(key),
}

// ---------- 没写完的货单 ----------

let told = ''
/** 新开的货单同步一份给主进程，锁屏后重新登录能接着写。content 是空的表示这张单不要了 */
export async function mirrorDraft(kind: string, store: string, content: string | null, warn: (text: string) => void) {
  if (!desktop) return
  if (content === null) return void desktop.draft.clear()
  const r = await desktop.draft.update({ kind, store, content })
  const error = r.status === 200 ? '' : String(r.body.error ?? '')
  if (error && error !== told) warn(error)
  told = error
}
