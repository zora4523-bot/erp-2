import { createContext, lazy, Suspense, useCallback, useContext, useLayoutEffect, type ReactNode } from 'react'
import { useGet } from './api'
import { desktop } from './desktop'
import { changeServer, noBars, serverEditable } from './native'
import { tillMidnight } from './format'
import { Loading } from './ui'

export type Settings = {
  auto_approve: boolean; allow_negative: boolean; price_memory: boolean; lock_date?: string
  print_title?: string; print_phone?: string; print_address?: string; print_foot?: string
  choose_preparer?: boolean; smart_entry?: boolean; salespeople?: boolean; sale_large?: boolean; purchase_large?: boolean
  low_stock?: string; hide_zero_lots?: boolean; fast_count?: boolean; chart_days?: number
  batch_enabled?: boolean; serial_enabled?: boolean; secondary_enabled?: boolean
  require_expiry?: boolean; auto_lots?: boolean
  duplicate_customer?: boolean; duplicate_barcode?: boolean; duplicate_goods?: boolean; create_in_doc?: boolean
  sale_review?: 'auto'|'manual'|'default'; purchase_review?: 'auto'|'manual'|'default'
  auto_prepaid?: boolean; company_phone?: string; company_address?: string; business?: string
  wallet_enabled?: boolean; points_rate?: string; gifts?: boolean; above_buy?: boolean
  sale_tax?: string; purchase_tax?: string; sale_rate?: string; purchase_rate?: string
  price_decimals?: number; qty_decimals?: number; sale_fill?: boolean; purchase_fill?: boolean
  headings?: { title:string; address:string; note:string }[]
  labels?: { name: string; width: number; height: number; fields: string[] }[]
  numbers?: Record<string, { prefix: string; stamp: string; digits: number; reset: boolean; by_customer: boolean }>
  fields?: Record<string, { label?: string; hidden?: boolean }>
}

export type Me = {
  account: { id: number; phone: string; name: string; vendor: boolean; temp: boolean }      // temp：现在的密码是别人替他设的
  companies: { id: number; name: string; mine: boolean }[]
  invites: { id: number; name: string }[]      // 添加了他、还没填加入码的企业
  blocked?: string
  company: null | {
    id: number; name: string; expires: string; seats: number; today: string; now: string; warehouses: number[] | null
    settings: Settings
    edition: number; generation: number
    member: { store?: number; warehouse_limit?: boolean; scopes?: Record<string, number[]>; name: string; role: string; role_name: string; perms: string[]; see_cost: boolean; own_only: boolean }
  }
}

const Cover = lazy(() => import('./desktop-ui').then((m) => ({ default: m.Cover })))
const Box = createContext<Me | null>(null)

/** 查当前登录的人。没登录时 children 收到 null。 */
export function Session({ children }: { children: (me: Me | null) => ReactNode }) {
  const { data, isPending, error, refetch, isRefetchError } = useGet<Me | null>('/me', undefined, { stale: 60_000, every: (d) => (d?.company ? tillMidnight(d.company.now) : false) })
  const again = useCallback(() => void refetch(), [refetch])
  if (isPending) return <Loading full />
  if (error && error.status !== 401) return <SessionError message={error.message} retry={refetch} />
  const me = error ? null : data ?? null
  const page = <Box.Provider value={me}>{children(me)}</Box.Provider>
  // 桌面端核对不了身份时先遮住，别让人对着旧内容操作
  return desktop ? <Suspense fallback={<Loading full />}><Cover on={isRefetchError && !!me?.company} retry={again}>{page}</Cover></Suspense> : page
}

function SessionError({ message, retry }: { message: string; retry: () => void }) {
  useLayoutEffect(noBars, [])
  return <div className="center-page"><p>{message}</p><button className="btn" onClick={() => retry()}>重试</button>{serverEditable && <button className="btn" onClick={changeServer}>换服务器</button>}</div>
}

/** 进了企业以后才用：我是谁、能做什么。 */
export function useMe() {
  const me = useContext(Box)!
  const c = me.company!
  const whole = !c.member.own_only && c.warehouses === null && !Object.keys(c.member.scopes ?? {}).length
  // 旧会话缺少仓库字段时保留页面，只有明确的 null 才表示全部仓库。
  const hasWarehouse = c.warehouses === null || !!c.warehouses?.length
  return { whole, hasWarehouse, account: me.account, companies: me.companies, invites: me.invites, company: c, today: c.today, settings: c.settings, cost: c.member.see_cost, own: c.member.own_only, can: (p: string) => c.member.perms.includes(p) }
}
