import type { UseQueryResult } from '@tanstack/react-query'
import { ChevronDown, ChevronLeft, ChevronRight, CircleAlert, CircleCheck, Search as SearchIcon, X } from 'lucide-react'
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type InputHTMLAttributes, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import { BACK, canGoBack, bars, goBack, nativeBars, useBack, useLeave, useModal } from './native'
import { ApiError, refresh, useGet, type Params, type Row } from './api'
import { range } from './format'
import { badCode, codeText } from './scan-text'

// ---------- 小工具 ----------

const narrow = window.matchMedia('(max-width: 899px)')
export const useNarrow = () => useSyncExternalStore((f) => (narrow.addEventListener('change', f), () => narrow.removeEventListener('change', f)), () => narrow.matches)

/** 停下来不打字了再去查 */
export function useLater<T>(value: T, ms = 250) {
  const [out, set] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => set(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return out
}

/** 筛选条件放在网址里：返回上一页时条件还在，也能把网址发给同事。 */
export function useFilters<T extends Record<string, string>>(defaults: T) {
  const [params, setParams] = useSearchParams()
  const { pathname } = useLocation()
  const now = Object.fromEntries(Object.entries(defaults).map(([k, v]) => [k, params.get(k) ?? v])) as T
  const set = useCallback((change: Partial<Record<keyof T | 'page', string>>) => {
    // BrowserRouter 已更新网址时，上一帧的筛选器可能仍在屏幕上。连续修改时只合并到最新条件。
    if (window.location.pathname !== pathname) return
    const next = new URLSearchParams(window.location.search)
    if (!('page' in change)) next.delete('page')
    for (const [k, v] of Object.entries(change)) (v as string) === (defaults[k] ?? '') ? next.delete(k) : next.set(k, v as string)
    setParams(next, { replace: true })
  }, [pathname, setParams]) // eslint-disable-line
  return [now, set, Number(params.get('page') ?? 1)] as const
}

/** 按一个按钮去做一件事：做的时候按钮转圈，失败了弹出原因。 */
export function useSubmit<A extends unknown[]>(fn: (...a: A) => Promise<unknown>) {
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const run = async (...a: A) => {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    hush()
    try {
      await fn(...a)
    } catch (e) {
      toast(e instanceof Error ? e.message : '出错了', 'bad')
      if (!(e instanceof ApiError)) console.error(e)
      else if (e.status === 409) refresh()      // 和别人撞上了，页面上的数字已经旧了
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return [run, busy] as const
}

/** 没改过任何内容又按了一次保存，就发和上次一模一样的内容：上次其实存好了的话，服务器才认得出是同一次。 */
export function useSame<T>() {
  const last = useRef<{ on: unknown[]; body: T }>(null)
  return (on: unknown[], make: () => T) => {
    if (!last.current?.on.every((x, i) => x === on[i])) last.current = { on, body: make() }
    return last.current!.body
  }
}

// ---------- 提示和确认 ----------

type Toast = { id: number; text: string; kind: 'ok' | 'bad' }
type Ask = { title: string; body?: ReactNode; ok?: string; no?: string; other?: string; danger?: boolean; tell?: boolean; done: (yes: boolean | 'other') => void }      // no 是“取消”按钮的字；other 给了就多一个按钮，点它得到 'other'
let toasts: Toast[] = []
let asking: Ask | null = null
// 模态窗外的元素会失去交互，旧版 WebView 也没有 Popover。提示跟随最后打开的窗口。
const sheets: HTMLDialogElement[] = []
const ears = new Set<() => void>()
const tell = () => ears.forEach((f) => f())
const listen = (f: () => void) => (ears.add(f), () => void ears.delete(f))

export function toast(text: string, kind: Toast['kind'] = 'ok') {
  if (!text) return      // 用户自己选了“留下”之类的，不算出错
  const t = { id: Math.random(), text, kind }
  toasts = [...toasts.filter((x) => x.text !== text), t].slice(-3)
  tell()
  setTimeout(() => ((toasts = toasts.filter((x) => x !== t)), tell()), kind === 'ok' ? 2500 : 6000)
}

/** 重新点一次按钮，上一次的报错就不用再挂着了 */
function hush() {
  if (!toasts.some((x) => x.kind === 'bad')) return
  toasts = toasts.filter((x) => x.kind !== 'bad')
  tell()
}

/** 问一句再做。tell 是只告诉他一件事，没有取消 */
export const ask = (a: Omit<Ask, 'done'>) =>
  new Promise<boolean | 'other'>((resolve) => {
    asking = { ...a, done: (yes) => ((asking = null), tell(), resolve(yes)) }
    tell()
  })

export function Overlays() {
  const list = useSyncExternalStore(listen, () => toasts)
  const a = useSyncExternalStore(listen, () => asking)
  const host = useSyncExternalStore(listen, () => sheets[sheets.length - 1] ?? document.body)
  return (
    <>
      {a && (
        <Sheet title={a.title} onClose={() => a.done(false)} small
          foot={<>{a.other && <button className="btn" onClick={() => a.done('other')}>{a.other}</button>}{!a.tell && <button className="btn" onClick={() => a.done(false)}>{a.no ?? '取消'}</button>}<button className={`btn ${a.danger ? 'danger' : 'main'}`} data-auto onClick={() => a.done(true)}>{a.ok ?? '确定'}</button></>}>
          {a.body && <div className="ask">{a.body}</div>}
        </Sheet>
      )}
      {createPortal(<div className="toasts" role="status" aria-live="polite">
        {list.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.kind === 'ok' ? <CircleCheck size={18} /> : <CircleAlert size={18} />}<span>{t.text}</span></div>)}
      </div>, host)}
    </>
  )
}

/** 弹窗。电脑上居中，手机上从底部升起来。 */
export function Sheet({ title, onClose, onLeave = onClose, children, foot, wide, small, tall }: { title: ReactNode; onClose: () => void; onLeave?: () => void; children?: ReactNode; foot?: ReactNode; wide?: boolean; small?: boolean; tall?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useModal()
  useBack(BACK.panel, () => (onLeave(), true))      // 面板开着时，返回就是关面板，和点空白处一样
  useEffect(() => {
    const el = ref.current!
    const from = document.activeElement as HTMLElement | null
    el.showModal()
    sheets.push(el)
    tell()
    const first = el.querySelector<HTMLElement>('[data-auto]') ?? (narrow.matches ? null : el.querySelector<HTMLElement>('.sheet-body :is(input, select, textarea):not([type=checkbox], [hidden], :disabled)'))
    ;(first ?? el).focus()
    return () => {
      sheets.splice(sheets.indexOf(el), 1)
      el.close()
      tell()
      from?.focus?.()
    }
  }, [])
  return createPortal(
    <dialog ref={ref} tabIndex={-1} className={`sheet ${wide ? 'wide' : ''} ${small ? 'small' : ''} ${tall ? 'tall' : ''}`} onCancel={(e) => (e.preventDefault(), e.stopPropagation(), onLeave())}
      onMouseDown={(e) => e.target === ref.current && onLeave()}>
      <div className="sheet-in">
        <header><h2>{title}</h2><button className="icon-btn" aria-label="关闭" onClick={onClose}><X size={20} /></button></header>
        {children && <div className="sheet-body">{children}</div>}
        {foot && <footer>{foot}</footer>}
      </div>
    </dialog>, document.body)
}

// ---------- 基本元素 ----------

export const Loading = ({ full }: { full?: boolean }) => <div className={full ? 'center-page' : 'loading'}><span className="spin" aria-label="加载中" /></div>
export const Badge = ({ tone, children }: { tone?: string; children: ReactNode }) => <span className={`badge ${tone ?? ''}`}>{children}</span>
export const Empty = ({ text, children }: { text: string; children?: ReactNode }) => <div className="empty"><p>{text}</p>{children}</div>

export function Page({ title, navTitle, back, actions, children, sub, flush }: { title: ReactNode; navTitle?: string; back?: boolean | string; actions?: ReactNode; children: ReactNode; sub?: ReactNode; flush?: boolean }) {
  const go = useNavigate(), { pathname } = useLocation()
  const named = typeof title === 'string'
  useBack(BACK.page, () => {
    if (!back) return false
    if (typeof back === 'string') go(back)
    else if (canGoBack()) go(-1)
    else go('/')
    return true
  })
  useEffect(() => {
    if (named) document.title = title
    bars({ nav: true, title: navTitle ?? (named ? title : ''), back: !!back })      // 手机 App 里标题和返回按钮显示在原生导航栏上
  }, [title, navTitle, named, back, pathname])      // 换了页外壳会先清空标题，这里再报一次
  return (
    <div className={`page ${flush ? 'flush' : ''}`}>
      <header className="page-head">
        {back && !nativeBars && <button className="icon-btn" aria-label="返回" onClick={() => goBack()}><ChevronLeft size={22} /></button>}
        <div className="page-title">{!(nativeBars && named) && <h1>{title}</h1>}{sub}</div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </div>
  )
}

export function Field({ label, children, hint, wide, must }: { label: ReactNode; children: ReactNode; hint?: ReactNode; wide?: boolean; must?: boolean }) {
  return <label className={`field ${wide ? 'wide' : ''}`}><span>{label}{must && <i className="must">*</i>}</span>{children}{hint && <small>{hint}</small>}</label>
}

type Plain = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'>
export const Text = ({ value, onChange, ...rest }: Plain & { value: string; onChange: (v: string) => void }) => <input className="input" value={value} onChange={(e) => onChange(e.target.value)} {...rest} />

/** 数字输入框：手机弹数字键盘，点进去自动全选，中文句号和全角数字自动转好。 */
export function Num({ value, onChange, places = 2, minus, className = '', ...rest }: Plain & { value: string; onChange: (v: string) => void; places?: number; minus?: boolean }) {
  const rule = new RegExp(`^${minus ? '-?' : ''}\\d{0,12}(\\.\\d{0,${places}})?$`)
  return <input className={`input num ${className}`} inputMode={minus ? 'text' : 'decimal'} autoComplete="off" value={value} onFocus={(e) => e.target.select()} {...rest}
    onChange={(e) => {
      const v = e.target.value.replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/[。．]/g, '.').replace(/[,，\s]/g, '').replace(/^\./, '0.')
      if (rule.test(v)) onChange(v)
    }} />
}

export function Pick({ value, onChange, options, empty, ...rest }: { value: string | number | null | undefined; onChange: (v: string) => void; options: (readonly [string | number, string])[]; empty?: string; disabled?: boolean; 'aria-label'?: string; className?: string }) {
  return (
    <span className={`select ${rest.className ?? ''}`}>
      <select value={value ?? ''} onChange={(e) => onChange(e.target.value)} disabled={rest.disabled} aria-label={rest['aria-label']}>
        {empty !== undefined && <option value="">{empty}</option>}
        {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
      <ChevronDown size={16} />
    </span>
  )
}

export function Toggle({ on, onChange, label, hint, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; hint?: string; disabled?: boolean }) {
  return <label className="toggle"><span><b>{label}</b>{hint && <small>{hint}</small>}</span><input type="checkbox" role="switch" checked={on} disabled={disabled} onChange={(e) => onChange(e.target.checked)} /></label>
}

export function Search({ value, onChange, placeholder, autoFocus }: { value: string; onChange: (v: string) => void; placeholder: string; autoFocus?: boolean }) {
  const [text, setText] = useState(value)
  const later = useLater(text)
  const sent = useRef(value)
  useEffect(() => {
    if (later !== sent.current) onChange((sent.current = later))
  }, [later]) // eslint-disable-line
  useEffect(() => {
    if (value !== sent.current) setText((sent.current = value))
  }, [value])
  return (
    <span className="search" data-filter-pending={text !== value || undefined}>
      <SearchIcon size={16} />
      <input type="search" value={text} autoFocus={autoFocus} placeholder={placeholder} aria-label={placeholder} onChange={(e) => setText(e.target.value)} />
      {text && <button type="button" aria-label="清空" onClick={() => setText('')}><X size={15} /></button>}
    </span>
  )
}

export const PRESETS: [string, string][] = [['today', '今天'], ['yesterday', '昨天'], ['week', '近 7 天'], ['month', '本月'], ['last', '上月'], ['year', '今年'], ['all', '全部']]

/** 选时间段。since 和 until 都空着表示全部。 */
export function Range({ since, until, today, onChange, all = true }: { since: string; until: string; today: string; onChange: (since: string, until: string) => void; all?: boolean }) {
  const now = PRESETS.find(([k]) => range(k, today).join() === [since, until].join())?.[0] ?? 'own'
  const [own, setOwn] = useState(now === 'own')
  return (
    <span className={`range ${own || now === 'own' ? 'own' : ''}`}>
      <Pick aria-label="时间" value={own ? 'own' : now} options={[...PRESETS.filter(([k]) => all || k !== 'all'), ['own', '自己选']]}
        onChange={(v) => {
          setOwn(v === 'own')
          if (v !== 'own') onChange(...range(v, today))
          else if (!since) onChange(...range('month', today))
        }} />
      {(own || now === 'own') && <><input className="input" type="date" aria-label="开始日期" value={since} max={until || undefined} onChange={(e) => onChange(e.target.value, until || e.target.value)} /><i>至</i>
        <input className="input" type="date" aria-label="结束日期" value={until} min={since || undefined} onChange={(e) => onChange(since || e.target.value, e.target.value)} /></>}
    </span>
  )
}

/** 按钮上挂一个小菜单 */
export function Menu({ button, children, className = 'btn', label }: { button: ReactNode; children: (close: () => void) => ReactNode; className?: string; label?: string }) {
  const [open, setOpen] = useState(false)
  useModal(open)
  useBack(BACK.panel, () => open && (setOpen(false), true))
  const box = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const out = (e: Event) => !box.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('pointerdown', out)
    document.addEventListener('keydown', esc)
    return () => (document.removeEventListener('pointerdown', out), document.removeEventListener('keydown', esc))
  }, [open])
  return <span className="menu" ref={box}><button type="button" className={className} aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>{button}</button>{open && <div className="menu-list">{children(() => setOpen(false))}</div>}</span>
}

// ---------- 边打字边找 ----------

type ComboProps = {
  text: string                                              // 已经选中的名字
  load: (q: string, more: { size: number; group: string }) => [string, Params?]      // 去哪里查。手机上往下滑会要更多，分类是 groups 里选的
  groups?: (readonly [number, string])[]                    // 手机上可以按分类翻
  show: (r: Row) => ReactNode
  onPick: (r: Row) => void
  placeholder: string
  title?: string
  onClear?: () => void
  onNew?: (name: string) => void                            // 找不到时新建
  onEnter?: (code: string) => Promise<boolean>              // 扫码枪扫到的条码走这里，没有这个商品就返回 false
  keep?: boolean                                            // 选完继续选下一个
  inputRef?: React.RefObject<HTMLInputElement | null>
  disabled?: boolean
  autoFocus?: boolean
}

export function Combo(p: ComboProps) {
  const small = useNarrow()
  const [open, setOpen] = useState(false)
  if (!small) return <ComboDesk {...p} />
  return (
    <>
      <button type="button" className={`input combo-face ${p.text ? '' : 'blank'}`} aria-label={p.text ? `${p.placeholder}：${p.text}` : p.placeholder} disabled={p.disabled} onClick={() => setOpen(true)}><span>{p.text || p.placeholder}</span><ChevronDown size={16} /></button>
      {open && <Sheet title={p.title ?? p.placeholder} tall onClose={() => setOpen(false)}><ComboList {...p} onPick={(r) => (p.onPick(r), p.keep || setOpen(false))} onNew={p.onNew && ((n) => (setOpen(false), p.onNew!(n)))} /></Sheet>}
    </>
  )
}

function ComboList(p: ComboProps) {
  const [q, setQ] = useState(''), [size, setSize] = useState(30), [group, setGroup] = useState(''), term = useLater(q, 200)
  const { data, isPending, isFetching } = useGet(...p.load(term, { size, group }))
  const rows: Row[] = data?.rows ?? [], more = !!data && data.count > rows.length && size < 500, end = useRef<HTMLParagraphElement>(null)
  useEffect(() => setSize(30), [term, group])
  useEffect(() => {      // 滑到底就再取一些
    const el = end.current
    if (!el || !more || isFetching) return
    const o = new IntersectionObserver(([e]) => e.isIntersecting && setSize((n) => Math.min(500, n + 50)))
    o.observe(el)
    return () => o.disconnect()
  }, [more, isFetching])
  return (
    <div className="combo-sheet">
      <Search value={q} onChange={setQ} placeholder="输入名称、拼音首字母或条码" />
      {p.groups && p.groups.length > 1 && <div className="chips combo-groups">{[[0, '全部'] as const, ...p.groups].map(([id, name]) => <button type="button" key={id} className={`chip ${String(id || '') === group ? 'on' : ''}`} onClick={() => setGroup(id ? String(id) : '')}>{name}</button>)}</div>}
      <div className="combo-rows">
        {p.text && p.onClear && <button type="button" onClick={p.onClear}>不选</button>}
        {rows.map((r) => <button type="button" key={r.id} onClick={() => p.onPick(r)}>{p.show(r)}</button>)}
        {isPending ? <Loading /> : !rows.length && <p className="none">没有找到</p>}
        {more ? <p className="none" ref={end}>正在取更多…</p> : data && data.count > rows.length && <p className="none">只列出 {rows.length} 个，其余的请输入名称查找</p>}
        {p.onNew && <button type="button" className="new" onClick={() => p.onNew!(q)}>＋ 新建{q && `“${q}”`}</button>}
      </div>
    </div>
  )
}

function ComboDesk({ text, load, show, onPick, placeholder, onClear, onNew, onEnter, keep, inputRef, disabled, autoFocus }: ComboProps) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [at, setAt] = useState(0)
  const [rush, setRush] = useState(false)                   // 打得快，列表还没出来就按了回车
  const own = useRef<HTMLInputElement>(null)
  const input = inputRef ?? own
  const list = useRef<HTMLDivElement>(null)
  const [spot, setSpot] = useState<React.CSSProperties>({})
  const id = useId()
  const term = useLater(q, 160)
  const [path, params] = load(term, { size: 20, group: '' })
  const { data, isFetching } = useGet(open ? path : null, params)
  const rows: Row[] = open ? data?.rows ?? [] : []
  useLayoutEffect(() => {      // 页面一动（滚动、弹窗长高、上面多了一行）列表就跟着输入框走；下面放不下就往上开
    if (!open) return
    let frame = 0, last = ''
    const follow = () => {
      const r = input.current?.getBoundingClientRect()
      if (r) {
        const below = innerHeight - r.bottom - 12, up = below < 260 && r.top > below, room = Math.min(340, (up ? r.top - 12 : below))
        const now = { left: r.left, minWidth: r.width, maxHeight: room, ...(up ? { bottom: innerHeight - r.top + 4 } : { top: r.bottom + 4 }) }
        if (JSON.stringify(now) !== last) (last = JSON.stringify(now)), setSpot(now)
      }
      frame = requestAnimationFrame(follow)
    }
    follow()
    return () => cancelAnimationFrame(frame)
  }, [open]) // eslint-disable-line
  useEffect(() => setAt(0), [term])
  useEffect(() => list.current?.children[at]?.scrollIntoView({ block: 'nearest' }), [at])
  const close = () => (setOpen(false), setQ(''), setRush(false))
  const pick = (r: Row) => {
    close()
    if (keep) input.current?.focus()      // 先回到框里再交给页面：页面想让光标去别处（比如数量格），以页面为准
    onPick(r)
  }
  useEffect(() => {
    if (!rush || q !== term || isFetching) return
    setRush(false)
    if (rows[0]) pick(rows[0])
  }, [rush, q, term, isFetching]) // eslint-disable-line
  const key = async (e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return          // 正在打拼音
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      setOpen(true)
      setAt((i) => Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1))))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const typed = onEnter ? codeText(q) : q.trim()
      if (onEnter && /^[!-~]+$/.test(typed) && badCode(typed)) return close(), toast('这条编码太长，没有查。请重扫，或者手工输入', 'bad')
      if (onEnter && /^\d{8,}$/.test(typed)) return close(), void onEnter(typed)      // 扫码枪：马上清空，紧接着扫下一个也不会混在一起
      if (onEnter && /^(?=.*\d)[\w-]{6,}$/.test(typed) && (await onEnter(typed))) return close()
      if (q !== term || isFetching) setRush(!!typed)
      else if (rows[at]) pick(rows[at])
    } else if (e.key === 'Escape' && open) {
      e.stopPropagation()
      close()
    } else if (e.key === 'Tab') close()
  }
  return (
    <span className="combo">
      <input ref={input} className="input" role="combobox" data-code={onEnter ? '' : undefined} aria-expanded={open} aria-controls={id} aria-label={placeholder} autoComplete="off" disabled={disabled} autoFocus={autoFocus} placeholder={text || placeholder} value={open ? q : text}
        onFocus={() => !keep && setOpen(true)} onClick={() => setOpen(true)} onBlur={() => setTimeout(() => document.activeElement !== input.current && !list.current?.contains(document.activeElement) && close(), 120)}
        onChange={(e) => (setQ(e.target.value), setOpen(true))} onKeyDown={key} />
      {text && onClear && !open ? <button type="button" className="combo-x" aria-label="清空" onClick={onClear}><X size={15} /></button> : <ChevronDown size={16} className="combo-v" />}
      {open && (
        <div className="combo-pop" id={id} role="listbox" ref={list} style={spot} onMouseDown={(e) => e.preventDefault()}>
          {rows.map((r, i) => <button type="button" role="option" aria-selected={i === at} key={r.id} onMouseMove={() => setAt(i)} onClick={() => pick(r)}>{show(r)}</button>)}
          {!rows.length && <p className="none">{isFetching ? '正在查…' : '没有找到'}</p>}
          {data && data.count > rows.length && <p className="none">还有 {data.count - rows.length} 个，接着输入名字就能找到</p>}
          {onNew && <button type="button" className="new" onClick={() => (onNew(q), close())}>＋ 新建{q && `“${q}”`}</button>}
        </div>
      )}
    </span>
  )
}

// ---------- 列表 ----------

export type Column = { title: string; show: (r: Row) => ReactNode; num?: boolean; width?: number | string; hide?: boolean; className?: string }

export function List({ data, columns, card, to, empty, emptyAction, foot, onPage, onRow, dense }: {
  data: UseQueryResult<any, ApiError>; columns: Column[]; card?: (r: Row) => ReactNode; to?: (r: Row) => string | null; empty: string; emptyAction?: ReactNode; foot?: ReactNode[]; onPage?: (n: number) => void; onRow?: (r: Row) => void; dense?: boolean
}) {
  const small = useNarrow(), go = useNavigate()
  if (data.error) return <Empty text={data.error.message}><button className="btn" onClick={() => data.refetch()}>重试</button></Empty>
  if (!data.data) return <Loading />
  const rows: Row[] = data.data.rows
  const cols = columns.filter((c) => !c.hide)
  const open = (r: Row) => (onRow ? onRow(r) : to?.(r) && go(to(r)!))
  if (!rows.length) return <Empty text={empty}>{emptyAction}</Empty>
  return (
    <div className={data.isPlaceholderData ? 'stale' : ''}>
      {small && card ? (
        <div className="cards">{rows.map((r, i) => {
          const link = to?.(r)
          return link ? <Link className="card-row" key={r.id ?? r.key ?? i} to={link}>{card(r)}</Link> : <div className={`card-row ${onRow ? 'tap' : ''}`} key={r.id ?? r.key ?? i} onClick={() => onRow?.(r)}>{card(r)}</div>
        })}</div>
      ) : (
        <div className="table-box">
          <table className={dense ? 'dense' : ''}>
            <thead><tr>{cols.map((c) => <th key={c.title} className={c.num ? 'r' : ''} style={{ width: c.width }}>{c.title}</th>)}</tr></thead>
            <tbody>{rows.map((r, i) => (
              <tr key={r.id ?? r.key ?? i} className={to?.(r) || onRow ? 'tap' : ''} onClick={(e) => !(e.target as HTMLElement).closest('a,button,input,select,label') && !getSelection()?.toString() && open(r)}>
                {cols.map((c) => <td key={c.title} className={`${c.num ? 'r' : ''} ${c.className ?? ''}`}>{c.show(r)}</td>)}
              </tr>
            ))}</tbody>
            {foot && <tfoot><tr>{foot.filter((_, i) => !columns[i]?.hide).map((f, i) => <td key={i} className={cols[i]?.num ? 'r' : ''}>{f}</td>)}</tr></tfoot>}
          </table>
        </div>
      )}
      {onPage && <Pager page={data.data.page} size={data.data.size} count={data.data.count} onPage={onPage} />}
    </div>
  )
}

export function Pager({ page, size, count, onPage }: { page: number; size: number; count: number; onPage: (n: number) => void }) {
  const last = Math.max(1, Math.ceil(count / size))
  if (last === 1) return null
  const go = (n: number) => (onPage(n), window.scrollTo({ top: 0 }))
  return <nav className="pager" aria-label="翻页"><button className="icon-btn" disabled={page <= 1} aria-label="上一页" onClick={() => go(page - 1)}><ChevronLeft size={18} /></button><span>第 {page} / {last} 页，共 {count} 条</span><button className="icon-btn" disabled={page >= last} aria-label="下一页" onClick={() => go(page + 1)}><ChevronRight size={18} /></button></nav>
}

export function Stat({ label, value, sub, to, tone }: { label: string; value: ReactNode; sub?: ReactNode; to?: string; tone?: string }) {
  const body = <><span>{label}</span><b className={tone}>{value}</b>{sub && <small>{sub}</small>}</>
  return to ? <Link className="stat" to={to}>{body}</Link> : <div className="stat">{body}</div>
}

/** 弹窗里的表单：取消 + 保存。填了东西又误点到外面或按了 Esc，先问一句再关。 */
export function FormSheet({ title, onClose, onSave, onDraft, children, wide, save = '保存', more }: { title: string; onClose: () => void; onSave: () => Promise<unknown>; onDraft?: () => Promise<unknown>; children: ReactNode; wide?: boolean; save?: string; more?: ReactNode }) {
  const dirty = useRef(false)
  const [run, busy] = useSubmit(async (draft=false) => {
    if (await (draft && onDraft ? onDraft() : onSave()) === false) return
    await refresh()
    onClose()
  })
  const sure = async () => !dirty.current || (await ask({ title: '不保存就关掉吗？', body: '刚才填的内容会丢掉。', ok: '关掉', danger: true })) === true
  const leave = async () => (await sure()) && onClose()
  useLeave(sure)
  return (
    <Sheet title={title} wide={wide} onClose={onClose} onLeave={leave} foot={<>{more}{onDraft && <button className="btn" disabled={busy} onClick={() => run(true)}>存草稿</button>}<span className="push" /><button className="btn" onClick={onClose}>取消</button><button className="btn main" disabled={busy} onClick={() => run()}>{busy ? '保存中…' : save}</button></>}>
      <form className="grid" onInput={() => (dirty.current = true)} onSubmit={(e) => (e.preventDefault(), e.stopPropagation(), run())}>{children}<button hidden /></form>
    </Sheet>
  )
}
