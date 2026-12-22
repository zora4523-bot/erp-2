/**
 * 网页、iOS、安卓、Windows 共用一套页面，和平台有关的事都在这里：在哪个平台、连哪台服务器、登录凭证放哪、
 * 文件怎么存、怎么打印、要不要升级、返回交给谁、手机的原生导航栏和标签栏显示什么。页面里别的地方不判断平台，只调这里。
 * 手机 App 用 Capacitor 打包；Windows 客户端用 Electron 打包，请求、登录和文件都在主进程，见 desktop.ts。
 */
import { device, printer, saveDocument, validServer } from './android'
import { airPrint, iosFiles, iosVault } from './ios'
import { writeDocument } from './native-file'
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { useEffect, useRef, useSyncExternalStore } from 'react'
import { desktop } from './desktop'

export type Platform = 'web' | 'ios' | 'android' | 'desktop'

export const platform: Platform = desktop ? 'desktop' : Capacitor.isNativePlatform() ? (Capacitor.getPlatform() === 'ios' ? 'ios' : 'android') : 'web'

/** 在 App 里：页面和服务器不在同一个地址，登录不靠 Cookie，靠自己保管的凭证 */
export const inApp = platform !== 'web'
/** 在手机 App 里 */
export const mobile = platform === 'ios' || platform === 'android'
const sessionStore = device ?? iosVault

export const appVersion = __APP_VERSION__

// ---------- 服务器 ----------

const SERVER = 'erp.server'
const TOKEN = 'erp.token'

/**
 * 能不能在 App 里改服务器地址。正式包打包时写死服务器（VITE_SERVER），客户改不了，也就不会被人指到假服务器上；
 * 测试包（VITE_SERVER_EDITABLE=1）或者没写服务器时，登录页可以改，给开发和实施人员连测试服务器用。
 */
export const serverEditable = mobile && (import.meta.env.VITE_SERVER_EDITABLE === '1' || !import.meta.env.VITE_SERVER)

/** 连哪台服务器。网页就是自己所在的那台；Windows 客户端的地址在主进程里，页面只拿到一个代号 */
export function server(): string {
  if (!inApp) return ''
  if (desktop) return 'windows'
  return (serverEditable ? localStorage.getItem(SERVER) : null) ?? import.meta.env.VITE_SERVER ?? ''
}

/** 填的地址末尾不要斜杠，也不要 /api；没写 http 的按 https 算 */
export function setServer(address: string) {
  if (!serverEditable) return
  let v = address.trim().replace(/\/+$/, '').replace(/\/api$/, '')
  if (v && !/^https?:\/\//i.test(v)) v = 'https://' + v
  if (sessionStore && v) {
    try {
      const u = new URL(v)
      if (u.href === u.origin + '/') v = u.origin
    } catch { /* 在提交时统一给出格式提示 */ }
  }
  localStorage.setItem(SERVER, v)
}

/**
 * 存在手机上的业务数据（比如没写完的单）按服务器分开放。网页由浏览器按网址分开；
 * App 不管连哪台服务器都用同一块存储，两台服务器的企业、账号编号又可能一样，不分开就会串。
 */
export const scope = () => (inApp ? server() + '|' : '')

// ---------- 凭证 ----------

/** iOS 和安卓的凭证交给原生存储，按服务器隔离。Windows 客户端的凭证只在主进程的内存里，页面这边永远是空的。 */
let token: string | null = null
let tokenServer = server()
let debug = false

/** 在发出第一个 /me 前完成。移动端不再读取旧版本的页面明文凭证。 */
export async function restoreSession() {
  if (platform === 'ios') localStorage.removeItem(TOKEN)
  if (!sessionStore) return
  if (device) localStorage.removeItem(TOKEN)
  // 旧调试包可能保留了 HTTP 局域网地址。让用户在登录页重填，避免每次启动都卡在初始化。
  if (iosVault && serverEditable && tokenServer && !validServer(tokenServer, true)) {
    setServer('')
    tokenServer = ''
  }
  const state = await sessionStore.restore({ server: tokenServer })
  debug = state.debug
  if (!debug && (serverEditable || !validServer(tokenServer, false))) throw new Error('正式版未配置 HTTPS 服务器，请联系管理员')
  token = state.token ?? null
}

export function serverError() {
  if (platform === 'ios' && !iosVault) return '请更新 iOS App 后再登录'
  if (sessionStore && !validServer(server(), debug)) return debug
    ? '请填 HTTPS 服务器地址，本机调试可用 http://127.0.0.1:8000'
    : '请检查 HTTPS 服务器地址'
  return ''
}

export const credential = {
  get: () => server() === tokenServer ? token : null,
  async set(value: string | null) {
    if (!mobile) return
    const address = server()
    token = null
    if (sessionStore) await sessionStore.store({ server: address, token: value })
    else if (value) throw new Error(platform === 'ios' ? '请更新 iOS App 后再登录' : '请更新 App 后再登录')
    tokenServer = address
    token = value
  },
}

export async function changeServer() {
  await credential.set(null)
  // 空值显式覆盖测试包的默认地址，避免 /open 再次触发同一台服务器的升级要求。
  setServer('')
  location.replace('/')
}

// ---------- 文件和打印 ----------

/** 保存导出的文件。网页交给浏览器，客户端交给系统选择器。 */
export async function save(blob: Blob, name: string) {
  if (device) return saveDocument(blob, name)
  if (iosFiles) return writeDocument(iosFiles, blob, name)
  if (platform === 'ios') throw new Error('请更新 iOS App 后再保存文件')
  if (desktop) {
    const r = await desktop.output.saveImage(name, await blob.arrayBuffer())
    if (r.status !== 200) throw new Error(r.body.error)
    return
  }
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/**
 * 打印当前页面，返回是不是真的交给了打印，交给了才记一次打印。
 * 网页用浏览器打印，Windows 客户端走 pages/desktop-print.tsx，不经过这里。安卓和 iOS 等待系统接单或小票写入，取消不计数。
 */
export async function print(receipt?: { lines: string[]; width: number }): Promise<boolean> {
  if (printer) return (await printer.print(receipt ?? {})).submitted
  if (airPrint) return (await airPrint.print()).submitted
  if (platform === 'ios') throw new Error('请更新 iOS App 后再打印')
  if (inApp) return false
  window.print()
  return true
}

// ---------- 升级 ----------

/** App 版本太旧时服务器回复 426，整个 App 停下来请用户升级 */
let upgrade: string | null = null
const watchers = new Set<() => void>()

export function needUpgrade(version: string) {
  upgrade = version
  watchers.forEach((f) => f())
}

export function useUpgrade() {
  return useSyncExternalStore(
    (f) => (watchers.add(f), () => watchers.delete(f)),
    () => upgrade,
  )
}

// ---------- 返回 ----------

/**
 * 用户要返回时交给谁：一层一层排，层数大的先处理，同一层后登记的先处理。
 * 弹出的面板和确认框先关；开单页问要不要存草稿；页面按自己的规则退；最底下是路由兜底，页面没加载出来也退得了。
 * 原生的返回按钮、从左边缘右滑、页面上的返回按钮都走这里。
 */
export const BACK = { route: 1, page: 2, guard: 3, panel: 4 } as const

type Back = { level: number; order: number; run: () => boolean }      // run 处理了返回 true，不管就返回 false 交给下一层
const backs: Back[] = []
let order = 0

/** 返回。below 给了就从它下面一层问起 */
export function goBack(below?: Back) {
  const list = [...backs].sort((a, b) => b.level - a.level || b.order - a.order)
  for (const b of list.slice(below ? list.indexOf(below) + 1 : 0)) if (b.run()) return
}

/** 登记一层返回处理，组件卸载时撤掉。得到的函数把返回交给下一层，比如开单页确认“不要了”以后接着退 */
export function useBack(level: number, run: () => boolean) {
  const latest = useRef(run), self = useRef<Back | undefined>(undefined)
  useEffect(() => {
    latest.current = run
  })
  useEffect(() => {
    const b: Back = { level, order: ++order, run: () => latest.current() }
    self.current = b
    backs.push(b)
    return () => void backs.splice(backs.indexOf(b), 1)
  }, [level])
  return () => goBack(self.current)
}

// ---------- 离开 ----------

/**
 * Windows 客户端关窗口、退出登录、换企业之前，主进程会问页面能不能走。填了一半的页面在这里登记要怎么问：
 * 返回 true 可以走，false 留下。网页和手机没有人来问，登记了也不起作用。
 */
type Leave = () => boolean | Promise<boolean>
const leaves: { ask: Leave }[] = []

export function useLeave(ask: Leave) {
  const latest = useRef(ask)
  useEffect(() => {
    latest.current = ask
  })
  useEffect(() => {
    const one = { ask: () => latest.current() }
    leaves.push(one)
    return () => void leaves.splice(leaves.indexOf(one), 1)
  }, [])
}

/** 从最上面一层问起，有一层要留下就不走 */
export async function mayLeave() {
  for (const { ask } of [...leaves].reverse()) if (!(await ask())) return false
  return true
}

/**
 * Windows 客户端的快捷键。正在打拼音、按住不放、开着弹窗、别处已经处理过，都不响应；Esc 还要先让给展开的下拉列表和菜单。
 * Ctrl 组合键在不能用的时候也拦下来，免得落到浏览器自己的动作上。
 */
export function useKey(key: 'F2' | 'Escape' | 'Ctrl+S' | 'Ctrl+P', run: () => void) {
  const latest = useRef(run)
  useEffect(() => {
    latest.current = run
  })
  useEffect(() => {
    if (!desktop) return
    const ctrl = key.startsWith('Ctrl+'), name = key.replace('Ctrl+', '').toLowerCase()
    const press = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== name || e.ctrlKey !== ctrl || e.altKey || e.shiftKey || e.metaKey) return
      if (e.isComposing || e.keyCode === 229 || e.defaultPrevented) return
      if (key !== 'Escape') e.preventDefault()
      if (key === 'Escape' && e.target instanceof HTMLInputElement && e.target.type === 'search' && e.target.value) return      // 先清空搜索框
      if (e.repeat || document.querySelector('dialog[open]')) return
      if (key === 'Escape' && document.querySelector('[role=combobox][aria-expanded="true"], .menu > [aria-expanded="true"]')) return      // 先收起下拉列表
      latest.current()
    }
    document.addEventListener('keydown', press)
    return () => document.removeEventListener('keydown', press)
  }, [key])
}

// ---------- 手机的原生导航栏和标签栏 ----------

/**
 * 手机 App 的导航栏和标签栏是原生的，页面只告诉它显示什么：
 * 要不要导航栏、标题、要不要返回按钮、要不要标签栏、选中哪个标签、是不是正弹着面板。用户点了标签或返回，原生发回 tab、back 事件。
 * 原生外壳登记了 Bars 插件才用原生栏，没有就退回页面自己画的，不会两边都没有。安卓和 iOS 使用同一份状态。
 */
export const nativeBars = (platform === 'ios' || platform === 'android') && Capacitor.isPluginAvailable('Bars')

type Bar = { nav: boolean; title: string; back: boolean; tabs: boolean; tab: string | null; modal: boolean }
export type Tab = { id: string; title: string; icon: string }      // icon 是苹果的 SF Symbols 名字

interface BarsPlugin {
  setTabs(o: { items: Tab[] }): Promise<void>
  setPage(o: Bar & { systemBack: boolean }): Promise<void>
  addListener(event: 'tab' | 'back', f: (data: { id?: string }) => void): Promise<PluginListenerHandle>
}

const Bars = nativeBars ? registerPlugin<BarsPlugin>('Bars') : null
const bar: Bar = { nav: false, title: '', back: false, tabs: false, tab: null, modal: false }
let queued = false

if (Bars) {
  document.documentElement.classList.add('native-bars')
  Bars.addListener('back', () => goBack()).catch(() => {})
}

/** 改一部分，同一轮里的改动合在一起发给原生，发的总是完整的状态 */
export function bars(change: Partial<Bar>) {
  if (!Bars) return
  Object.assign(bar, change)
  if (queued) return
  queued = true
  queueMicrotask(() => {
    queued = false
    const path = location.pathname
    const systemBack = bar.back || (bar.nav && path !== '/')
    Bars.setPage({ ...bar, systemBack }).catch(() => {})
  })
}

/** 不要导航栏和标签栏的页面：登录、选企业、停用、请升级 */
export const noBars = () => bars({ nav: false, tabs: false, back: false, title: '' })

export const setTabs = (items: Tab[]) => void Bars?.setTabs({ items }).catch(() => {})

let modals = 0

/** 页面弹出面板或对话框时调用：原生标签栏先收起来，不然会压住面板的底部 */
export function useModal(open = true) {
  useEffect(() => {
    if (!open) return
    bars({ modal: ++modals > 0 })
    return () => bars({ modal: --modals > 0 })
  }, [open])
}

/** 听原生标签栏的点击，组件卸载时自动停听 */
export function useTabClick(f: (id: string) => void) {
  const latest = useRef(f)
  useEffect(() => {
    latest.current = f
  })
  useEffect(() => {
    if (!Bars) return
    const handle = Bars.addListener('tab', (d) => latest.current(d.id ?? '')).catch(() => null)
    return () => void handle.then((h) => h?.remove())
  }, [])
}

// ---------- 面容 ID 登录和记住密码（iOS） ----------

/**
 * 面容 ID 登录：服务器给这台手机发一把设备钥匙（/api/devices），存进钥匙串，设成刷脸才能取。
 * 下次在登录页刷一下脸，取出钥匙去 /api/login/device 换登录，不用再输密码。
 * 钥匙在服务器上可以作废：本人在“更多”里关掉、改了密码、别人替他重设了密码。
 * 哪台服务器上开了、设备编号、是谁的手机号，记在 localStorage 里，按服务器分开；钥匙本身只在钥匙串里。
 * 开启、关闭这些要调接口的步骤在 face.ts。
 */
type Loaded = { value?: string; canceled?: boolean; missing?: boolean; failed?: number }
interface FaceLoginPlugin {
  check(): Promise<{ ok: boolean; kind: 'face' | 'touch' | 'none' }>
  save(o: { key: string; value: string }): Promise<void>
  load(o: { key: string; reason: string }): Promise<Loaded>
  remove(o: { key: string }): Promise<void>
  savePassword(o: { host: string; user: string; password: string }): Promise<{ saved: boolean }>
}

const Face = platform === 'ios' && Capacitor.isPluginAvailable('FaceLogin') ? registerPlugin<FaceLoginPlugin>('FaceLogin') : null
const DEVICES = 'erp.devices'
export type FaceKind = 'face' | 'touch'
type Device = { id: number; phone: string }

const devices = (): Record<string, Device> => {
  try {
    return JSON.parse(localStorage.getItem(DEVICES) ?? '{}')
  } catch {
    return {}
  }
}
const keyOf = (d: Device) => `${server()}|${d.id}`

export const face = {
  /** 这台手机能用什么：face（面容 ID）、touch（触控 ID），用不了是 null */
  async kind(): Promise<FaceKind | null> {
    const r = Face && (await Face.check().catch(() => null))
    return r?.ok && r.kind !== 'none' ? r.kind : null
  },
  /** 在当前服务器上开了没有，开给了哪个手机号 */
  get: (): Device | null => (Face && devices()[server()]) || null,
  /** 钥匙存进钥匙串，设备编号记下来。存的时候不用刷脸 */
  async turnOn(d: Device, secret: string) {
    if (!Face) throw new Error('这台手机不能用面容 ID')
    await Face.save({ key: keyOf(d), value: secret })
    localStorage.setItem(DEVICES, JSON.stringify({ ...devices(), [server()]: d }))
  },
  /**
   * 刷脸取钥匙。拿到了给出设备编号和钥匙；用户取消或没认出来给 'canceled'；
   * 钥匙已经没了（重新录过面容、关掉过锁屏密码）给 'missing'；别的原因取不出来给 'failed'
   */
  async unlock(reason: string): Promise<{ id: number; secret: string } | 'canceled' | 'missing' | 'failed'> {
    const d = face.get()
    if (!Face || !d) return 'missing'
    const r: Loaded = await Face.load({ key: keyOf(d), reason }).catch(() => ({ failed: -1 }))
    if (r.value) return { id: d.id, secret: r.value }
    return r.canceled ? 'canceled' : r.missing ? 'missing' : 'failed'
  },
  /** 本机这边忘掉：钥匙串里的钥匙和记下的设备都删掉。服务器那边由 face.ts 去作废 */
  async forget() {
    const d = face.get()
    if (!d) return
    await Face?.remove({ key: keyOf(d) }).catch(() => {})
    const all = devices()
    delete all[server()]
    localStorage.setItem(DEVICES, JSON.stringify(all))
  },
}

export const faceName = (k: FaceKind) => (k === 'face' ? '面容 ID' : '触控 ID')

/**
 * 登录成功后请 iPhone 记住账号密码（系统弹出“存储密码”），以后在这台手机和同一个 Apple 账号的设备上一键填入。
 * 只在正式包里做：要用正式 https 域名，App 也要和这个域名绑定好，否则系统什么也不做。
 * 最多等半分钟，系统那边没回音也接着往下走。
 */
export async function rememberPassword(user: string, password: string) {
  if (!Face || serverEditable || !server().startsWith('https://')) return
  const saving = Face.savePassword({ host: new URL(server()).host, user, password }).catch(() => {})
  await Promise.race([saving, new Promise((r) => setTimeout(r, 30000))])
}
/** App 的浏览历史还可能包含登录页或上一家企业，只退当前路由栈。 */
export const canGoBack = () => inApp ? (history.state?.idx ?? 0) > 0 : history.length > 1
