/**
 * 网页、iOS、安卓、Windows 共用一套页面，和平台有关的事都在这里：在哪个平台、连哪台服务器、登录凭证放哪、
 * 文件怎么存、怎么打印、要不要升级、返回交给谁、手机的原生导航栏和标签栏显示什么。页面里别的地方不判断平台，只调这里。
 * 手机 App 用 Capacitor 打包；Windows 客户端用 Electron 打包，它的预加载脚本会放一个 window.erpDesktop。
 */
import { device, printer, saveDocument, validServer } from './android'
import { Capacitor, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { useEffect, useRef, useSyncExternalStore } from 'react'

/** Windows 客户端提供的本机能力，见 apps/desktop */
interface DesktopBridge {
  save?(data: ArrayBuffer, name: string): Promise<boolean>
  print?(): Promise<boolean>
}

declare global {
  interface Window {
    erpDesktop?: DesktopBridge
  }
}

export type Platform = 'web' | 'ios' | 'android' | 'desktop'

export const platform: Platform = window.erpDesktop ? 'desktop' : Capacitor.isNativePlatform() ? (Capacitor.getPlatform() === 'ios' ? 'ios' : 'android') : 'web'

/** 在 App 里：页面和服务器不在同一个地址，登录不靠 Cookie，靠自己保管的凭证 */
export const inApp = platform !== 'web'

export const appVersion = __APP_VERSION__

// ---------- 服务器 ----------

const SERVER = 'erp.server'
const TOKEN = 'erp.token'

/**
 * 能不能在 App 里改服务器地址。正式包打包时写死服务器（VITE_SERVER），客户改不了，也就不会被人指到假服务器上；
 * 测试包（VITE_SERVER_EDITABLE=1）或者没写服务器时，登录页可以改，给开发和实施人员连测试服务器用。
 */
export const serverEditable = inApp && (import.meta.env.VITE_SERVER_EDITABLE === '1' || !import.meta.env.VITE_SERVER)

/** 连哪台服务器。网页就是自己所在的那台 */
export function server(): string {
  if (!inApp) return ''
  return (serverEditable ? localStorage.getItem(SERVER) : null) ?? import.meta.env.VITE_SERVER ?? ''
}

/** 填的地址末尾不要斜杠，也不要 /api；没写 http 的按 https 算 */
export function setServer(address: string) {
  if (!serverEditable) return
  let v = address.trim().replace(/\/+$/, '').replace(/\/api$/, '')
  if (v && !/^https?:\/\//i.test(v)) v = 'https://' + v
  if (device && v) {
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

let token = inApp && !device ? localStorage.getItem(TOKEN) : null
let tokenServer = server()
let debug = false

/** 在发出第一个 /me 前完成。安卓读不到系统密钥时禁止回落到明文存储。 */
export async function restoreSession() {
  if (!device) return
  localStorage.removeItem(TOKEN)
  const state = await device.restore({ server: tokenServer })
  debug = state.debug
  if (!debug && (serverEditable || !validServer(tokenServer, false))) throw new Error('正式版未配置 HTTPS 服务器，请联系管理员')
  token = state.token ?? null
}

export function serverError() {
  if (device && !validServer(server(), debug)) return debug
    ? '请填 HTTPS 服务器地址，本机调试可用 http://127.0.0.1:8000'
    : '请检查 HTTPS 服务器地址'
  return ''
}

export const credential = {
  get: () => server() === tokenServer ? token : null,
  async set(value: string | null) {
    if (!inApp) return
    const address = server()
    token = null
    if (device) await device.store({ server: address, token: value })
    else if (value) localStorage.setItem(TOKEN, value)
    else localStorage.removeItem(TOKEN)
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

/** 保存导出的文件。网页交给浏览器下载；Windows 客户端弹出“另存为”；安卓用系统文件选择器 */
export async function save(blob: Blob, name: string) {
  if (device) return saveDocument(blob, name)
  if (window.erpDesktop?.save) {
    await window.erpDesktop.save(await blob.arrayBuffer(), name)
    return
  }
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/**
 * 打印当前页面，返回是不是真的交给了打印，交给了才记一次打印。
 * 网页用浏览器的打印；Windows 客户端直接打到选好的打印机；安卓等待系统接单或小票写入，取消不计数。
 */
export async function print(receipt?: { lines: string[]; width: number }): Promise<boolean> {
  if (printer) return (await printer.print(receipt ?? {})).submitted
  if (window.erpDesktop?.print) return window.erpDesktop.print()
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
    const systemBack = bar.back || (bar.nav && path !== '/' && path !== '/vendor')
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

/** App 的浏览历史还可能包含登录页或上一家企业，只退当前路由栈。 */
export const canGoBack = () => inApp ? (history.state?.idx ?? 0) > 0 : history.length > 1
