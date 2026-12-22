import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Search as SearchIcon,
  X,
} from 'lucide-react'
import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { ApiError, refresh } from './api'

const narrow = window.matchMedia('(max-width: 899px)')

export function useLater<T>(value: T, ms = 250) {
  const [out, set] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => set(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return out
}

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
      if (e instanceof ApiError && e.status === 409) refresh()
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return [run, busy] as const
}

// ---------- 提示与确认框 ----------

type Toast = { id: number; text: string; kind: 'ok' | 'bad' }
type Ask = {
  title: string
  body?: ReactNode
  ok?: string
  no?: string
  danger?: boolean
  done: (yes: boolean) => void
}

let toasts: Toast[] = []
let asking: Ask | null = null
const sheets: HTMLDialogElement[] = []
const ears = new Set<() => void>()
const tell = () => ears.forEach((f) => f())
const listen = (f: () => void) => {
  ears.add(f)
  return () => {
    ears.delete(f)
  }
}

export function toast(text: string, kind: Toast['kind'] = 'ok') {
  const t = { id: Math.random(), text, kind }
  toasts = [...toasts.filter((x) => x.text !== text), t].slice(-3)
  tell()
  setTimeout(
    () => {
      toasts = toasts.filter((x) => x !== t)
      tell()
    },
    kind === 'ok' ? 2500 : 6000,
  )
}

function hush() {
  if (!toasts.some((x) => x.kind === 'bad')) return
  toasts = toasts.filter((x) => x.kind !== 'bad')
  tell()
}

export const ask = (a: Omit<Ask, 'done'>) =>
  new Promise<boolean>((resolve) => {
    asking = {
      ...a,
      done: (yes) => {
        asking = null
        tell()
        resolve(yes)
      },
    }
    tell()
  })

export function Overlays() {
  const list = useSyncExternalStore(listen, () => toasts)
  const a = useSyncExternalStore(listen, () => asking)
  const host = useSyncExternalStore(listen, () => sheets[sheets.length - 1] ?? document.body)
  return (
    <>
      {a && (
        <Sheet
          title={a.title}
          onClose={() => a.done(false)}
          small
          foot={
            <>
              <button type="button" className="btn" onClick={() => a.done(false)}>
                {a.no ?? '取消'}
              </button>
              <button
                type="button"
                className={`btn ${a.danger ? 'danger' : 'main'}`}
                data-auto
                onClick={() => a.done(true)}
              >
                {a.ok ?? '确定'}
              </button>
            </>
          }
        >
          {a.body && <div className="ask">{a.body}</div>}
        </Sheet>
      )}
      {createPortal(
        <div className="toasts" role="status" aria-live="polite">
          {list.map((t) => (
            <div key={t.id} className={`toast ${t.kind}`}>
              {t.kind === 'ok' ? <CircleCheck size={18} /> : <CircleAlert size={18} />}
              <span>{t.text}</span>
            </div>
          ))}
        </div>,
        host,
      )}
    </>
  )
}

export function Sheet({
  title,
  onClose,
  onLeave = onClose,
  children,
  foot,
  wide,
  small,
}: {
  title: ReactNode
  onClose: () => void
  onLeave?: () => void
  children?: ReactNode
  foot?: ReactNode
  wide?: boolean
  small?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current!
    const from = document.activeElement as HTMLElement | null
    el.showModal()
    sheets.push(el)
    tell()
    const first =
      el.querySelector<HTMLElement>('[data-auto]') ??
      (narrow.matches
        ? null
        : el.querySelector<HTMLElement>('.sheet-body :is(input, select, textarea):not([type=checkbox], [hidden], :disabled)'))
    ;(first ?? el).focus()
    return () => {
      const idx = sheets.indexOf(el)
      if (idx >= 0) sheets.splice(idx, 1)
      el.close()
      tell()
      from?.focus?.()
    }
  }, [])

  return createPortal(
    <dialog
      ref={ref}
      tabIndex={-1}
      className={`sheet ${wide ? 'wide' : ''} ${small ? 'small' : ''}`}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onLeave()
      }}
      onMouseDown={(e) => {
        if (e.target === ref.current) onLeave()
      }}
    >
      <div className="sheet-in">
        <header>
          <h2>{title}</h2>
          <button type="button" className="icon-btn" aria-label="关闭" onClick={onClose}>
            <X size={20} />
          </button>
        </header>
        {children && <div className="sheet-body">{children}</div>}
        {foot && <footer>{foot}</footer>}
      </div>
    </dialog>,
    document.body,
  )
}

// ---------- 基础元素 ----------

export const Loading = ({ full }: { full?: boolean }) => (
  <div className={full ? 'center-page' : 'loading'}>
    <span className="spin" aria-label="加载中" />
  </div>
)

export const Badge = ({ tone, children }: { tone?: string; children: ReactNode }) => (
  <span className={`badge ${tone ?? ''}`}>{children}</span>
)

export const Empty = ({ text, children }: { text: string; children?: ReactNode }) => (
  <div className="empty">
    <p>{text}</p>
    {children}
  </div>
)

export function Page({
  title,
  actions,
  children,
  sub,
}: {
  title: ReactNode
  actions?: ReactNode
  children: ReactNode
  sub?: ReactNode
}) {
  const named = typeof title === 'string'
  useEffect(() => {
    if (named) document.title = `${title} · 运营后台`
  }, [title, named])
  return (
    <div className="page">
      <header className="page-head">
        <div className="page-title">
          <h1>{title}</h1>
          {sub}
        </div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </div>
  )
}

export function Field({
  label,
  children,
  hint,
  wide,
  must,
}: {
  label: ReactNode
  children: ReactNode
  hint?: ReactNode
  wide?: boolean
  must?: boolean
}) {
  return (
    <label className={`field ${wide ? 'wide' : ''}`}>
      <span>
        {label}
        {must && <i className="must">*</i>}
      </span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  )
}

type Plain = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'>

export const Text = ({
  value,
  onChange,
  ...rest
}: Plain & { value: string; onChange: (v: string) => void }) => (
  <input
    className="input"
    value={value}
    onChange={(e) => onChange(e.target.value)}
    {...rest}
  />
)

export function Pick({
  value,
  onChange,
  options,
  empty,
  ...rest
}: {
  value: string | number | null | undefined
  onChange: (v: string) => void
  options: (readonly [string | number, string])[]
  empty?: string
  disabled?: boolean
  'aria-label'?: string
  className?: string
}) {
  return (
    <span className={`select ${rest.className ?? ''}`}>
      <select
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value)}
        disabled={rest.disabled}
        aria-label={rest['aria-label']}
      >
        {empty !== undefined && <option value="">{empty}</option>}
        {options.map(([v, t]) => (
          <option key={v} value={v}>
            {t}
          </option>
        ))}
      </select>
      <ChevronDown size={16} />
    </span>
  )
}

export function Toggle({
  on,
  onChange,
  label,
  hint,
  disabled,
}: {
  on: boolean
  onChange: (v: boolean) => void
  label: string
  hint?: string
  disabled?: boolean
}) {
  return (
    <label className="toggle">
      <span>
        <b>{label}</b>
        {hint && <small>{hint}</small>}
      </span>
      <input
        type="checkbox"
        role="switch"
        checked={on}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
    </label>
  )
}

export function Search({
  value,
  onChange,
  placeholder,
  autoFocus,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
  autoFocus?: boolean
}) {
  const [text, setText] = useState(value)
  const later = useLater(text)
  const sent = useRef(value)
  useEffect(() => {
    if (later !== sent.current) {
      sent.current = later
      onChange(later)
    }
  }, [later]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (value !== sent.current) {
      sent.current = value
      setText(value)
    }
  }, [value])
  return (
    <span className="search" data-filter-pending={text !== value || undefined}>
      <SearchIcon size={16} />
      <input
        type="search"
        value={text}
        autoFocus={autoFocus}
        placeholder={placeholder}
        aria-label={placeholder}
        onChange={(e) => setText(e.target.value)}
      />
      {text && (
        <button type="button" aria-label="清空" onClick={() => setText('')}>
          <X size={15} />
        </button>
      )}
    </span>
  )
}

export function Pager({
  page,
  size,
  count,
  onPage,
}: {
  page: number
  size: number
  count: number
  onPage: (n: number) => void
}) {
  const last = Math.max(1, Math.ceil(count / size))
  if (last === 1) return null
  const go = (n: number) => {
    onPage(n)
    window.scrollTo({ top: 0 })
  }
  return (
    <nav className="pager" aria-label="翻页">
      <button
        type="button"
        className="icon-btn"
        disabled={page <= 1}
        aria-label="上一页"
        onClick={() => go(page - 1)}
      >
        <ChevronLeft size={18} />
      </button>
      <span>
        第 {page} / {last} 页，共 {count} 条
      </span>
      <button
        type="button"
        className="icon-btn"
        disabled={page >= last}
        aria-label="下一页"
        onClick={() => go(page + 1)}
      >
        <ChevronRight size={18} />
      </button>
    </nav>
  )
}

export function Stat({
  label,
  value,
  sub,
  tone,
}: {
  label: string
  value: ReactNode
  sub?: ReactNode
  tone?: string
}) {
  return (
    <div className="stat">
      <span>{label}</span>
      <b className={tone}>{value}</b>
      {sub && <small>{sub}</small>}
    </div>
  )
}

export function FormSheet({
  title,
  onClose,
  onSave,
  children,
  wide,
  save = '保存',
}: {
  title: string
  onClose: () => void
  onSave: () => Promise<unknown>
  children: ReactNode
  wide?: boolean
  save?: string
}) {
  const dirty = useRef(false)
  const [run, busy] = useSubmit(async () => {
    if ((await onSave()) === false) return
    await refresh()
    onClose()
  })
  const leave = async () => {
    if (
      !dirty.current ||
      (await ask({
        title: '不保存就关掉吗？',
        body: '刚才填的内容会丢掉。',
        ok: '关掉',
        danger: true,
      }))
    ) {
      onClose()
    }
  }
  return (
    <Sheet
      title={title}
      wide={wide}
      onClose={onClose}
      onLeave={leave}
      foot={
        <>
          <span className="push" />
          <button type="button" className="btn" onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn main" disabled={busy} onClick={() => run()}>
            {busy ? '保存中…' : save}
          </button>
        </>
      }
    >
      <form
        className="grid"
        onInput={() => {
          dirty.current = true
        }}
        onSubmit={(e) => {
          e.preventDefault()
          e.stopPropagation()
          run()
        }}
      >
        {children}
        <button hidden type="submit" />
      </form>
    </Sheet>
  )
}
