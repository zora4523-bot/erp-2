import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { createMemoryRouter, RouterProvider, useBlocker, useLocation, useNavigate } from 'react-router'
import { ScanLine, Fingerprint, Bell, RotateCw, ShieldCheck, Info } from 'lucide-react'
import { api, client, device, refresh } from './api'
import { drafts, epoch, send, signedIn } from './host'
import { ask, clearOverlays, Sheet, toast, useSubmit } from './ui'
import { about } from './about'
import './harmony.css'

const live = (key: string, fn: (s: string) => void) => {
  const f = (e: Event) => fn((e as CustomEvent<string>).detail)
  window.addEventListener('erp:' + key, f)
  return () => window.removeEventListener('erp:' + key, f)
}
const current = (notify: () => void) => live('reset', notify)
let router: ReturnType<typeof createMemoryRouter>
let trail: string[] = []
export const currentLocation = () => router.state.location

export function back() {
  const modal = Array.from(document.querySelectorAll('dialog[open]')).at(-1)
  if (modal) { modal.dispatchEvent(new Event('cancel', { cancelable: true })); return }
  if (document.activeElement instanceof HTMLElement && document.activeElement.matches('input,textarea,[contenteditable]')) {
    document.activeElement.blur()
    return
  }
  if (document.querySelector('.menu-list')) { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })); return }
  const { pathname } = router.state.location
  if (trail.length > 1) void router.navigate(-1)
  else if (pathname !== '/') void router.navigate('/', { replace: true })
  else void send('minimize').catch(() => {})
}

function Frame({ children }: { children: ReactNode }) {
  const { key, pathname } = useLocation()
  // MemoryRouter keeps the same ArkWeb document. A new screen must not inherit
  // the previous menu's offset. Keep the position on in-page filter changes.
  useLayoutEffect(() => { window.scrollTo(0, 0) }, [pathname])
  useEffect(() => {
    if (trail.at(-1) === key) return
    const how = router.state.historyAction
    const pos = trail.indexOf(key)
    if (how === 'POP' && pos >= 0) trail = trail.slice(0, pos + 1)
    else {
      if (how === 'REPLACE') trail.pop()
      trail.push(key)
    }
  }, [key])
  return children
}

function AppRouter({ children }: { children: ReactNode }) {
  const [memory] = useState(() => {
    trail = []
    router = createMemoryRouter([{ path: '*', element: <Frame>{children}</Frame> }], { initialEntries: ['/'] })
    return router
  })
  useEffect(() => () => memory.dispose(), [memory])
  return <RouterProvider router={memory} />
}

export function Harmony({ children }: { children: ReactNode }) {
  const id = useSyncExternalStore(current, epoch)
  const [ready, setReady] = useState(false), [error, setError] = useState(''), [upgrade, setUpgrade] = useState('')
  const [exitMessage, setExitMessage] = useState(''), [leaving, setLeaving] = useState(false), [cleared, setCleared] = useState(false)
  const leave = async () => {
    setLeaving(true)
    try {
      const reply = await send('api', 'POST', '/logout', '{}')
      setCleared(reply.status === 200)
      setExitMessage(reply.status === 200 ? '已在本机退出登录' : reply.data?.error || '请稍后再试')
    } catch { setExitMessage('退出未完成，请重试') }
    finally { setLeaving(false) }
  }
  const [offline, setOffline] = useState(false), [pending, setPending] = useState('')
  const first = useRef(false)
  const boot = async () => {
    setError('')
    try {
      await device('hello')
      setReady(true)
    } catch (e) { setError((e as Error).message) }
  }
  useEffect(() => {
    const hooks = [
      live('reset', msg => { void client.cancelQueries(); client.clear(); clearOverlays(); setPending(''); setOffline(false); if (msg) toast(msg, 'bad') }),
      live('upgrade', need => { client.clear(); clearOverlays(); setUpgrade(need || '最新版本'); void send('bar', '', '', '{"items":[],"selected":""}').catch(() => {}) }),
      live('saved', () => toast('工作簿已保存')),
      live('loggedOut', () => toast('已在本机退出，网络异常时远端会话将自动到期')),
      live('network', s => setOffline(s === 'down')),
      live('uncertain', setPending),
      live('event', s => {
        if (s === 'back') {
          if (router && document.querySelector('.erp-app')) back()
          else void send('minimize').catch(() => {})
        }
        if (s === 'resume') void client.invalidateQueries({ queryKey: ['/me'] })
      }),
    ]
    if (!first.current) { first.current = true; void boot() }
    return () => hooks.forEach(fn => fn())
  }, [])
  if (!ready || upgrade) return <div className="center-page h-start">
    <img src="./icon.svg" width={54} alt="" />
    <h2>{upgrade ? '请升级 ERP 2' : error ? '暂时无法连接' : '正在连接 ERP 2'}</h2>
    <p>{upgrade ? '请安装 ' + upgrade + ' 或更新版本后再登录。' : error}</p>
    {upgrade && !cleared && <p>清除登录也会移除已识别账号在当前企业的本机单据草稿。</p>}
    {exitMessage && <p role="status">{exitMessage}</p>}
    {upgrade ? !cleared && <button className="btn" disabled={leaving} onClick={leave}>{ready && signedIn() ? '退出登录' : '清除登录和待办提醒'}</button> :
      error && <button className="btn main" onClick={boot}>重新连接</button>}
  </div>
  return <div className="erp-app">
    {offline && <button className="h-offline" onClick={async () => {
      try { await api('GET', '/me'); await refresh() } catch (e) { toast((e as Error).message, 'bad') }
    }}><RotateCw size={15} /> 网络异常，数据可能过期。点击重试</button>}
    <AppRouter key={id}>{children}</AppRouter>
    {pending && <Sheet title="提交结果待核对" onClose={() => setPending('')} small
      foot={<button className="btn main" onClick={() => setPending('')}>知道了，先去核对</button>}>
      <p>{pending}。请查原单、流水或操作日志，确认未生效再操作。系统不会排队补交。</p>
    </Sheet>}
  </div>
}

export function NativeTabs({ docs, products, create, stock, cash, onCreate }: {
  docs: string; products: boolean; create: boolean; stock: boolean; cash: boolean; onCreate: () => void
}) {
  const { pathname } = useLocation(), go = useNavigate()
  const items = ['home', ...(docs ? ['docs'] : []), ...(create ? ['create'] : products ? ['products'] : []),
    ...(stock ? ['stock'] : cash ? ['cash'] : create && products ? ['products'] : []), 'more']
  const selected = pathname === '/' ? 'home' : pathname.startsWith('/doc') ? 'docs' : pathname.split('/')[1]
  const shape = JSON.stringify({ items, selected })
  useEffect(() => {
    let was = ''
    const update = () => {
      const state = document.querySelector('dialog[open]') ? '{"items":[],"selected":""}' : shape
      if (state !== was) { was = state; void send('bar', '', '', state).catch(() => {}) }
    }
    const observer = new MutationObserver(update)
    observer.observe(document.body, { childList: true, attributes: true, attributeFilter: ['open'], subtree: true })
    update()
    return () => observer.disconnect()
  }, [shape])
  useEffect(() => () => { void send('bar', '', '', '{"items":[],"selected":""}').catch(() => {}) }, [])
  useEffect(() => live('event', s => {
    if (!items.includes(s) || document.querySelector('dialog[open]')) return
    if (s === 'create') onCreate()
    else void go(s === 'home' ? '/' : s === 'docs' ? '/docs/' + docs : '/' + s)
  }))
  return null
}

export function useRecovery(key: string) {
  const [settledKey, setSettledKey] = useState('')
  useEffect(() => {
    if (!key || drafts.has(key)) { setSettledKey(key); return }
    const scope = epoch()
    let live = true
    const kind = key.split(':').at(-1)
    void device('recall', JSON.stringify({ kind, value: '' })).then(value => {
      if (live && scope === epoch() && value && !drafts.has(key)) drafts.set(key, value)
    }).catch(() => {
      if (live && scope === epoch()) toast('无法读取本机草稿，请先核对已存单据', 'bad')
    }).finally(() => { if (live && scope === epoch()) setSettledKey(key) })
    return () => { live = false }
  }, [key])
  return !key || drafts.has(key) || settledKey === key
}

/** 开单草稿的键。换了账套就是另一份，最后一段是原生侧认的类别。 */
export const draftKey = (me: { company: { id: number; generation?: number }; account: { id: number } }, type: string, opening = false) =>
  `draft:${me.company.generation ?? 0}|${me.company.id}:${me.account.id}:${opening ? 'opening' : type}`

export function remember(key: string, value = '') {
  const kind = key.split(':').at(-1), scope = epoch()
  if (value) drafts.set(key, value)
  else drafts.delete(key)
  return device('remember', JSON.stringify({ kind, value })).catch(() => {
    if (scope === epoch()) toast('无法更新本机草稿、收银设置或纸型，请核对服务器记录', 'bad')
  })
}

export function LeaveGuard({ dirty, done, busy, save, discard }: {
  dirty: boolean; done: React.RefObject<boolean>; busy: boolean; save: () => void; discard: () => void
}) {
  const block = useBlocker(({ currentLocation, nextLocation }) => !done.current && (busy || dirty) && currentLocation.pathname !== nextLocation.pathname)
  if (block.state !== 'blocked') return null
  return <Sheet small title={busy ? '正在保存' : '单据还没保存'} onClose={block.reset}
    foot={<><button className="btn" onClick={block.reset}>继续编辑</button>
      {!busy && <><button className="btn danger" onClick={() => { discard(); block.proceed() }}>放弃</button>
      <button className="btn main" onClick={() => { block.reset(); save() }}>存草稿</button></>}</>}>
    <p>{busy ? '请稍候并核对保存结果。' : '可以存为服务器草稿，不会审核或动账。'}</p>
  </Sheet>
}

/** 扫一次码。离开这一页或换了登录以后，迟到的结果不要。登录码和串码比商品条码长，由调用的地方放宽 */
export async function readCode(most = 40): Promise<string> {
  const here = router.state.location.key, id = epoch()
  const code: string = await device('scan')
  if (here !== router.state.location.key || id !== epoch() || !code) return ''
  if (code.length > most) throw new Error('未识别到有效条码，请手工输入')
  return code
}

export function Scan({ accept, compact = false, disabled = false }: {
  accept: (value: string) => unknown; compact?: boolean; disabled?: boolean
}) {
  const [run, busy] = useSubmit(async () => {
    const code = await readCode()
    if (code) await accept(code)
  })
  return <button type="button" className="btn h-scan" aria-label="扫码" disabled={busy || disabled} onClick={() => run()}><ScanLine size={19} />{!compact && '扫码'}</button>
}

// In the test build block interaction with the initial form until the emulator has composed it.
export function useFirstFrame() {
  const [active, show] = useState(!about.lab || epoch() !== 0)
  useEffect(() => {
    if (!active) void device('options').catch(() => {}).finally(() => show(true))
  }, [active])
  return active
}

export function About() {
  const [open, setOpen] = useState(false)
  return <>
    <button type="button" aria-label="关于与数据使用" className="icon-btn h-about" onClick={() => setOpen(true)}><Info size={20} /></button>
    {open && <Sheet title="关于与数据使用" onClose={() => setOpen(false)}>
      <div className="h-notices">
        <h3>ERP 2 进销存 · 鸿蒙版 {about.version}</h3>
        {about.lab && <p className="bad-text">隔离测试版，仅供模拟数据联调。</p>}
        <p>登录后，应用向所属企业的 ERP 服务提交单据和资料。库存、金额与权限以服务器记录为准。请联系企业管理员核对、更正或申请删除业务资料。</p>
        <p>选图和拍照用于上传商品图和单据附件，扫码只填入条码，或核对你自己的电脑登录码。导入、导出使用你选定的文件。拨号进入系统电话。蓝牙仅在选择蓝牙小票时连接已配对的设备。</p>
        <p>系统认证结果用于快捷登录。保持登录需锁屏密码，最长 7 天。开启待办提醒后，后台只检查待办数量。系统决定检查时间，紧急事项请打开首页查看。共用设备请勿开启这些功能。</p>
        <p>未保存的新单在本机加密保留最多 7 天。退出会清理当前草稿、保持登录和提醒。快捷登录可在更多中单独关闭。导出的文件请自行保管。</p>
        <p>收银偏好按账号和企业在本机加密保存，退出后仍保留，可在收银台恢复默认。挂单仅在本次登录期间保留。</p>
        <h3>开源组件</h3>
        {about.notices.map(item => <details key={item.name}><summary>{item.name}</summary><pre>{item.text}</pre></details>)}
      </div>
    </Sheet>}
  </>
}

type Options = { available: boolean; quick: boolean; reminders: boolean; retain: boolean }
export function Access({ login = false, allow }: { login?: boolean; allow?: () => Promise<boolean> }) {
  const [state, set] = useState<Options | null>(null)
  const load = () => device('options').then(set).catch(() => {})
  useEffect(() => { void load(); return live('preferences', () => { void load() }) }, [])
  const [toggle, busy] = useSubmit(async (type: string, enable: boolean) => {
    if (enable && type === 'biometric' && !await ask({ title: '开启快捷登录？', body: '将替换本机之前的快捷账号。设备上已登记的指纹或面容可用于登录，公用设备请勿开启。' })) return
    if (enable && type === 'retain' && !await ask({ title: '在这台设备保持登录？', body: '解锁设备即可继续登录，最多保留 7 天。切换企业、改密或退出会关闭。共用设备请勿开启。' })) return
    await device(type, String(enable))
    await load()
    toast(enable ? '已开启' : '已关闭')
  })
  const [unlock, unlocking] = useSubmit(async () => {
    if (allow && !(await allow())) return
    try { await device('quickLogin') } catch (err) { await load(); throw err }
  })
  if (!state) return null
  if (login) return state.quick && state.available ? <button className="btn block" type="button" disabled={unlocking} onClick={() => unlock()}><Fingerprint size={19}/>指纹或面容登录</button> : null
  return <>
    <button disabled={busy} onClick={() => toggle('retain', !state.retain)}><ShieldCheck size={23} />{state.retain ? '取消保持登录' : '保持登录'}</button>
    {(state.available || state.quick) && <button disabled={busy} onClick={() => toggle('biometric', !state.quick)}><Fingerprint size={23} />{state.quick ? '关闭' : '开启'}快捷登录</button>}
    <button disabled={busy} onClick={() => toggle('reminders', !state.reminders)}><Bell size={23} />{state.reminders ? '关闭' : '开启'}待办提醒</button>
  </>
}

// Only the visible slip is sent. Keep adjacent flex columns separate on paper.
function slipText(paper: string) {
  const sheet = document.querySelector<HTMLElement>('.paper.slip')
  if (!sheet) throw new Error('请先选择小票纸型')
  const chunks: string[] = []
  for (const node of Array.from(sheet.children) as HTMLElement[]) {
    if (node.tagName === 'HR') chunks.push('-'.repeat(paper === 'r58' ? 30 : 46))
    else if (node.tagName !== 'STYLE' && node.getClientRects().length) {
      const pieces = node.matches('.slip-line,.slip-sum') ? Array.from(node.children) as HTMLElement[] : [node]
      for (const el of pieces) {
        if (!el.getClientRects().length) continue
        if (el.matches('.row-between')) {
          const cells = Array.from(el.children) as HTMLElement[]
          chunks.push(cells.filter(cell => cell.getClientRects().length).map(cell => cell.innerText).join('   '))
        } else chunks.push(el.innerText.trim())
      }
    }
  }
  const text = chunks.filter(Boolean).join('\n')
  if (text.length > 24000) throw new Error('小票太长，请使用系统打印')
  return text
}

export function PrintButtons({ paper, doc }: { paper: string; doc: number }) {
  const waiting = useRef(false)
  const stop = () => { if (waiting.current) void send('stopPrint').catch(() => {}) }
  useEffect(() => stop, [])
  const [run, busy] = useSubmit(async (mode: string) => {
    const text = mode === 'spp' ? slipText(paper) : ''
    waiting.current = true
    try {
      const printed = await device('print', JSON.stringify({ ref: doc, paper, mode, text }))
      if (doc && printed?.id === doc) client.setQueryData(['/docs/' + doc, null], printed)
    } finally { waiting.current = false }
    await refresh()
    toast(doc ? '打印完成，已记次' : '打印完成')
  })
  const blocked = useBlocker(busy)
  useEffect(() => {
    if (blocked.state === 'blocked') {
      blocked.reset()
      toast('请先核对打印任务或停止等待')
    }
  }, [blocked])
  return <>
    {busy && waiting.current ? <button className="btn" onClick={stop}>停止等待</button> :
      <button className="btn" disabled={busy} onClick={back}>关闭</button>}
    <button className="btn main" disabled={busy} onClick={() => run('system')}>系统打印</button>
    {doc > 0 && paper.startsWith('r') && <button className="btn" disabled={busy} onClick={() => run('spp')}>蓝牙小票</button>}
  </>
}
