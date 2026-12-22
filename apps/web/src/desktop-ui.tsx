/** 只有 Windows 客户端才有的界面：连不上或要升级时的整页提示、锁屏后接着写、断网遮挡、待核对的角标。 */
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { client } from './api'
import { desktop, repairDesktop, retryDesktop, useDesktop } from './desktop'
import { KINDS } from './kinds'
import { mayLeave } from './native'
import { imeScan } from './scan-text'
import { useMe } from './session'
import { ask, toast, useSubmit } from './ui'

const PENDING = ['desktop-pending'] as const

/** 还有几条不知道结果。保存、打印以后主进程会记，隔一会儿看一次就够 */
export function usePending(page = 1) {
  return useQuery({ queryKey: [...PENDING, page], enabled: !!desktop, refetchInterval: 15_000, staleTime: 0, queryFn: () => desktop!.pending.list(page) }).data
}
export const refreshPending = () => client.invalidateQueries({ queryKey: PENDING })

/** 主进程记的是标准时间，换成本机时间显示 */
export const local = (at: string) => new Date(at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })

/** 菜单里“待核对”后面的数字 */
export function PendingCount() {
  const n = usePending()?.total
  return n ? <span className="count" aria-label={`${n} 条待核对`}>{n}</span> : null
}

/** 主进程要关窗口、退出或换企业时来问。填到一半的页面各自问过以后，再看有没有收着没写完的单和挂单 */
export function answerLeave() {
  desktop!.window.onLeave(async (reply) => {
    reply('asking')
    const go = (await mayLeave().catch(() => false)) && (await kept())
    reply(go ? 'ready' : 'stay')
  })
}

async function kept() {
  const drafts = Object.keys(localStorage).filter((k) => k.startsWith('draft:')).length
  const holds = Object.keys(sessionStorage).filter((k) => k.startsWith('retail:holds:')).length
  if (!drafts && !holds) return true
  const what = [drafts && `${drafts} 张没写完的单`, holds && '收银台的挂单'].filter(Boolean).join('和')
  return (await ask({ title: `还有${what}`, body: '离开后就没有了。要留的话，请先打开存成草稿或结算。', ok: '不要了', no: '回去处理', danger: true })) === true
}

/** 能不能开始用：连不上服务器、版本太旧时停在这里；本机的待核对记录坏了，先处理 */
export function Gate({ children }: { children: ReactNode }) {
  const s = useDesktop()!
  const [retry, busy] = useSubmit(retryDesktop)
  const [repair, repairing] = useSubmit(repairDesktop)
  if (s.version !== __APP_VERSION__) return <Stop title="安装不完整" text="页面和程序的版本对不上，请退出后重新安装。" />
  if (s.phase === 'upgrade') return <Stop title="请升级客户端" text={`这个版本（${s.version}）太旧了，要升级到 ${s.need} 或更新的版本。数据都在服务器上，升级不会丢。`}>
    <button className="btn main" onClick={() => desktop!.app.update()}>去升级</button><button className="btn" onClick={() => desktop!.app.help()}>使用帮助</button>
  </Stop>
  if (s.phase === 'offline') return <Stop title="连不上服务器" text={s.problem || '请检查网络后重试。'}><button className="btn main" disabled={busy} onClick={() => retry()}>{busy ? '正在连接…' : '重试'}</button></Stop>
  return <>
    {s.damaged && <div className="note-bar bad">本机的待核对记录打不开，暂时不能保存和打印。<button className="link" disabled={repairing} onClick={() => repair()}>现在处理</button></div>}
    {children}
  </>
}

function Stop({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return <div className="login"><div className="box"><h1>{title}</h1><p>{text}</p>{children}<button className="btn" onClick={() => desktop!.app.exit()}>退出</button></div></div>
}

/** 登录页上方：为什么退回到这里 */
export function Returned() {
  const s = useDesktop()
  return s?.notice ? <p className="note-bar" role="status" style={{ borderRadius: 8, padding: '8px 12px' }}>{s.notice}</p> : null
}

/** 核对不了身份就把内容遮住，正在填的东西留在下面，连上以后接着写 */
export function Cover({ on, retry, children }: { on: boolean; retry: () => void; children: ReactNode }) {
  useEffect(() => {
    if (!on) return
    const t = setInterval(retry, 8000)
    return () => clearInterval(t)
  }, [on, retry])
  return <>
    {on && <Stop title="连不上服务器" text="内容先遮起来了，正在填的都还在。网络恢复后会自动回来。"><button className="btn main" onClick={retry}>重试</button></Stop>}
    <div style={{ display: on ? 'none' : 'contents' }}>{children}</div>
  </>
}

/** 进到企业以后：窗口回到前台就重新核对身份；权限变了就丢掉旧内容；锁屏前有没写完的单，问要不要接着写 */
export function Life() {
  const go = useNavigate(), { company } = useMe(), rights = JSON.stringify([company.member, company.warehouses]), had = useRef(rights)
  useEffect(() => {      // 收回了权限，以前查过的内容和图片不能还留在窗口里
    if (had.current === rights) return
    had.current = rights
    for (const q of client.getQueryCache().findAll({ type: 'inactive' })) {
      if (q.queryKey[0] === 'file' && typeof q.state.data === 'string') URL.revokeObjectURL(q.state.data)
      client.getQueryCache().remove(q)
    }
    void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== '/me' })
  }, [rights])
  useEffect(() => {
    let last = Date.now()
    const back = () => {
      if (Date.now() - last < 10_000) return
      last = Date.now()
      void client.invalidateQueries({ queryKey: ['/me'] })
    }
    addEventListener('focus', back)
    return () => removeEventListener('focus', back)
  }, [])
  useEffect(() => {
    // 输入法开着就扫码：拼音框会把编码吞掉，说清楚，并清掉落进扫码框里的半截字
    const seen = imeScan()
    const press = (e: KeyboardEvent) => {
      const el = e.target
      if (!seen(e) || !(el instanceof HTMLInputElement) || el.dataset.code === undefined) return
      toast('扫码时请把输入法切到英文，再扫一次', 'bad')
      setTimeout(() => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, '')
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }, 50)
    }
    document.addEventListener('keydown', press, true)
    return () => document.removeEventListener('keydown', press, true)
  }, [])
  useEffect(() => {
    void (async () => {
      const info = await desktop!.draft.info()
      if (!info) return
      const yes = await ask({
        title: '接着写上次的单吗？', body: `${KINDS[info.kind]?.name ?? '货单'}，${info.lines} 行，${local(info.at)} 写的，还没有提交。打开后请核对价格、库存和数量。`, ok: '接着写', no: '不要了',
      })
      if (yes !== true) return void desktop!.draft.discard()
      const d = await desktop!.draft.take()
      if (!d) return
      localStorage.setItem(d.store, d.content)
      go(`/docs/${d.kind}/new${d.store.endsWith(':opening') ? '?reason=opening' : ''}`)
    })()
  }, []) // eslint-disable-line
  return null
}
