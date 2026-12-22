/**
 * 远程下发的页面，网页和 App 共用。服务器在每个接口回复的 X-ERP-Bundle 里说这家企业该用哪一版页面，
 * 比现在跑的新就准备好：网页记下来，换页时整页重新打开；App 让原生外壳下载、验签，存成一个文件夹，
 * 下次打开、或者在后台放久了再回来时换过去。换过去以后真正的页面画出来、2 秒内没报错、接口也通，才算数（记住这个文件夹）；
 * 没跑起来就被关掉，或者报了错，下次打开还是原来的页面。同一版连着两次不行就不再试，并告诉服务器。
 * 不另外轮询，也没有定时器：目标版本搭着平常的接口回复回来。
 */
import { Capacitor, registerPlugin, WebView } from '@capacitor/core'
import { useEffect } from 'react'
import { useLocation } from 'react-router'
import { appVersion, credential, inApp, mobile, needUpgrade, platform, server } from './native'

interface UpdaterPlugin {
  info(): Promise<{ native: number; path: string }>
  download(o: { version: string; server: string }): Promise<{ path: string }>
  reset(): Promise<void>
  prune(o: { keep: string[] }): Promise<void>
}

/** 下载好、还没试的版本。不存文件夹路径：App 升级后沙盒路径会变，换之前现问外壳（旧版存的 path 不看） */
type Next = { version: string }

const Updater = mobile && Capacitor.isPluginAvailable('Updater') ? registerPlugin<UpdaterPlugin>('Updater') : null
const running = appVersion
/** 原生外壳的级别，页面靠它知道外壳能做什么。没有下发功能的外壳算 0，服务器就不给它新页面 */
export let native = 0
let base = ''      // 现在的页面从哪个文件夹打开的

// 都放在 localStorage：App 换文件夹打开页面，存储还是同一块
const NEXT = 'erp.next', TRYING = 'erp.trying', TRIES = 'erp.tries', FAILED = 'erp.failed', RELOADED = 'erp.reloaded', RELOAD_AT = 'erp.reload-at'
function read<T>(key: string, empty: T): T {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null') ?? empty
  } catch {
    return empty
  }
}
const write = (key: string, v: unknown) => (v === null ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(v)))

const parts = (v: string) => (/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(v) ? v.split('.').map(Number) : null)
/** a 比 b 新。认不出的版本号都不算新 */
function newer(a: string, b: string) {
  const x = parts(a), y = parts(b)
  if (!x || !y) return false
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i]
  return false
}
const failed = (v: string) => read<string[]>(FAILED, []).includes(v)
const usable = (v: string) => newer(v, running) && !failed(v)

/** 开着单、弹着面板时不换：这些页面上没有没存的东西 */
const SAFE = /^\/(?:|docs\/[^/]+|doc\/[^/]+|products|parties\/[^/]+|party\/[^/]+|stock|stock\/moves|funds|reports\/.+|members|logs|more)$/
const quiet = () => SAFE.test(location.pathname) && !document.querySelector('dialog[open]')

/** 每个请求都带上现在跑的页面版本；App 再带上平台和外壳级别，服务器据此挑页面、数在用的人 */
export const clientHeaders = (): Record<string, string> => ({ 'X-ERP-Version': running, ...(inApp ? { 'X-ERP-App': platform, 'X-ERP-Native': String(native) } : {}) })

/** 告诉服务器这一版在这台设备上跑不起来。登录了服务器才记到这一版头上 */
function report(version: string, reason: string) {
  const token = credential.get()
  fetch(server() + '/api/app/report', {
    method: 'POST', credentials: inApp ? 'omit' : 'same-origin', body: JSON.stringify({ version, reason }),
    headers: { 'X-ERP': '1', ...clientHeaders(), 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
  }).catch(() => {})
}

/** 让外壳下载这一版，返回文件夹；已经下好的外壳马上返回。同一版同时只下一份，几个地方同时要就等同一次。失败的记下时间 */
const loading = new Map<string, Promise<string | null>>(), lost = new Map<string, number>()
function download(v: string) {
  let p = loading.get(v)
  if (!p) {
    p = Updater!.download({ version: v, server: server() }).then((r) => r.path, () => (lost.set(v, Date.now()), null))
    loading.set(v, p)
    void p.then(() => loading.delete(v))
  }
  return p
}

/** 从新文件夹重新打开页面。先不记住，新页面跑起来了才记住，所以闪退后再打开还是原来的 */
async function switchTo(version: string) {
  const path = await download(version)
  if (!path) {
    write(NEXT, null)      // 文件夹没了也下不下来：不换，也别再拿它试
    return false
  }
  write(TRYING, version)
  try {
    await WebView.setServerBasePath({ path })
    return true
  } catch {
    write(TRYING, null)
    return false
  }
}

/** 回到 App 自带的页面 */
async function reset() {
  write(TRYING, null)
  write(NEXT, null)
  await Updater!.reset()
}

/**
 * 画页面之前跑一次。返回 false 表示正在换到新页面，这次不用画了。网页什么也不做。
 */
export async function boot(): Promise<boolean> {
  if (!Updater) return true
  const i = await Updater.info().catch(() => null)
  native = i?.native ?? 0
  base = i?.path ?? ''
  const trying = read<string | null>(TRYING, null), next = read<Next | null>(NEXT, null)
  if (trying && trying !== running) {
    // 上次换上的新页面没跑起来就被关掉了，现在开的还是原来的
    const tries = read<Record<string, number>>(TRIES, {})
    tries[trying] = (tries[trying] ?? 0) + 1
    if (tries[trying] >= 2) {
      write(FAILED, [...read<string[]>(FAILED, []), trying])
      report(trying, 'rolled back')
    }
    write(TRIES, tries)
    write(TRYING, null)
  } else if (!trying && next && usable(next.version) && (await switchTo(next.version))) return false
  return true      // trying 就是现在这一版：正在试，等它画出来、接口通了再记住
}

let shown = false, answered = false, settling = false, broken = false
// 打开以后报过错（脚本出错、没接住的 Promise）就不记住正在试的新页面，下次打开退回原来的。
// 不带 error 的是浏览器自己报的（比如 ResizeObserver 一帧里没量完），不算
if (Updater) {
  addEventListener('error', (e) => {
    if (e.error) broken = true
  })
  addEventListener('unhandledrejection', () => {
    broken = true
  })
}

/** 正在试的新页面画出来了、没报错，接口也通了：记住它，删掉用不着的旧文件夹 */
async function settle() {
  if (!Updater || !shown || !answered || broken || settling || read(TRYING, null) !== running) return
  settling = true
  try {
    await WebView.persistServerBasePath()
  } catch {
    settling = false
    return
  }
  write(TRYING, null)
  const next = read<Next | null>(NEXT, null), keep = next && usable(next.version) ? next : null
  write(NEXT, keep)
  const tries = read<Record<string, number>>(TRIES, {})
  delete tries[running]
  write(TRIES, tries)
  Updater.prune({ keep: keep ? [running, keep.version] : [running] }).catch(() => {})
}

let pending = ''      // 网页：服务器上有更新的页面了
let latest = ''       // App：服务器最近说的目标版本

/** 每个接口回复都看一眼。旧服务器不带 X-ERP-Bundle，就什么也不做；出错的回复（没登录、被拒）里的不算数，别因为它丢了下载好的 */
export function seen(r: Response) {
  const t = r.headers.get('X-ERP-Bundle')
  if (t === null || !r.ok) return
  answered = true
  void settle()
  const fresh = !!t && usable(t)
  if (!inApp) {
    // 为这一版整页重新打开过还是旧的（服务器还没准备好），这次打开就不再为它刷新
    if (fresh && sessionStorage.getItem(RELOADED) !== t && newer(t, pending || running)) pending = t
    return
  }
  if (!Updater) return
  // 跟着服务器最近说的走：下载好的那一版可能已经被撤回了，就别再换过去
  latest = fresh ? t : ''
  if (!fresh) return write(NEXT, null)
  // 下好了就不用再要；下载失败的过 5 分钟再试，别每个接口都去下（被 426 拒了就马上再试，见 refused）
  if (read<Next | null>(NEXT, null)?.version === t || Date.now() - (lost.get(t) ?? 0) < 5 * 60_000) return
  void download(t).then((path) => path && t === latest && write(NEXT, { version: t }))
}

/** 网页整页重新打开，半分钟内只开一次：开了还不行，说明服务器那边没准备好，别一直刷 */
function reloadOnce() {
  if (Date.now() - Number(sessionStorage.getItem(RELOAD_AT) ?? 0) < 30_000) return false
  sessionStorage.setItem(RELOAD_AT, String(Date.now()))
  location.reload()
  return true
}

let refusing = false

/**
 * 服务器回了 426。code 是 reload：现在这一版被撤回了；upgrade：太旧了，最低要 need。
 * target 是服务器说该用的那一版，能换就当场换过去，换不了才整页请他升级。
 */
export async function refused(code: string, need: string, target: string) {
  if (refusing) return
  refusing = true
  const fits = !!target && target !== running && !failed(target) && (code === 'reload' || !newer(need, target))
  if (!inApp) {
    if ((code === 'reload' || fits) && reloadOnce()) return
  } else if (Updater) {
    if (fits && (await switchTo(target))) return
    // 被撤回的是下发来的页面：退回 App 自带的
    if (code === 'reload' && base.replace(/\/+$/, '').endsWith('/' + running) && (await reset().then(() => true, () => false))) return
  }
  needUpgrade(need)
}

let hiddenAt = 0
// App 在后台放了 10 分钟以上再回来，多半是新的一段工作，这时换上下载好的页面不打断人
if (Updater) document.addEventListener('visibilitychange', () => {
  if (document.hidden) return void (hiddenAt = Date.now())
  const next = read<Next | null>(NEXT, null), long = hiddenAt && Date.now() - hiddenAt >= 10 * 60_000
  hiddenAt = 0
  if (long && next && usable(next.version) && !read(TRYING, null) && quiet()) void switchTo(next.version)
})

/**
 * 和登录状态定下来以后真正的那一页（登录页、选企业、厂商后台、主界面）一起画：那一页一画就崩，它也挂不上。
 * 挂上以后再等 2 秒，没报错才算新页面画出来了。只挂在“正在加载”上不算
 */
export function Shown() {
  useEffect(() => {
    const t = setTimeout(() => {
      shown = true
      void settle()
    }, 2000)
    return () => clearTimeout(t)
  }, [])
  return null
}

/** 放在路由里面：网页换页时，有新页面就趁这时整页重新打开 */
export function Updates() {
  const { pathname } = useLocation()
  useEffect(() => {
    if (!pending) return
    // 等新的一页把面板之类的弹出来再看
    const t = setTimeout(() => {
      if (!pending || !quiet()) return
      sessionStorage.setItem(RELOADED, pending)
      location.reload()
    }, 0)
    return () => clearTimeout(t)
  }, [pathname])
  return null
}
