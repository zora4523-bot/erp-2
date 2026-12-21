import { createContext, useContext, useLayoutEffect, type ReactNode } from 'react'
import { useGet } from './api'
import { changeServer, noBars, serverEditable } from './native'
import { tillMidnight } from './format'
import { Loading } from './ui'

export type Me = {
  account: { id: number; phone: string; name: string; vendor: boolean; temp: boolean }      // temp：现在的密码是别人替他设的
  companies: { id: number; name: string; mine: boolean }[]
  invites: { id: number; name: string }[]      // 添加了他、还没填加入码的企业
  blocked?: string
  company: null | {
    generation?: number; edition?: number
    id: number; name: string; expires: string; seats: number; today: string; now: string; warehouses: number[] | null
    settings: { auto_approve: boolean; allow_negative: boolean; price_memory: boolean; points_rate?: string; lock_date?: string; print_title?: string; print_phone?: string; print_address?: string; print_foot?: string }
    member: { name: string; role: string; role_name: string; perms: string[]; see_cost: boolean; own_only: boolean }
  }
}

const Box = createContext<Me | null>(null)

/** 查当前登录的人。没登录时 children 收到 null。 */
export function Session({ children }: { children: (me: Me | null) => ReactNode }) {
  const { data, isPending, error, refetch } = useGet<Me | null>('/me', undefined, { stale: 60_000, every: (d) => (d?.company ? tillMidnight(d.company.now) : false) })
  if (isPending) return <Loading full />
  if (error && error.status !== 401) return <SessionError message={error.message} retry={refetch} />
  const me = error ? null : data ?? null
  return <Box.Provider value={me}>{children(me)}</Box.Provider>
}

function SessionError({ message, retry }: { message: string; retry: () => void }) {
  useLayoutEffect(noBars, [])
  return <div className="center-page"><p>{message}</p><button className="btn" onClick={() => retry()}>重试</button>{serverEditable && <button className="btn" onClick={changeServer}>换服务器</button>}</div>
}

/** 进了企业以后才用：我是谁、能做什么。 */
export function useMe() {
  const me = useContext(Box)!
  const c = me.company!
  return { account: me.account, companies: me.companies, invites: me.invites, company: c, today: c.today, settings: c.settings, cost: c.member.see_cost, own: c.member.own_only, can: (p: string) => c.member.perms.includes(p) }
}
