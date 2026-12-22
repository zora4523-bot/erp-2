import { ShieldAlert } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, client, setUnauthorizedHandler } from './api'
import { Empty, Page } from './ui'
import { fetchOpsMe, hasOpsPermission, opsLogin, opsLogout } from './vendorApi'
import type { OpsLoginPayload, OpsMe, OpsPermission } from './types'

interface OpsAuthValue {
  me: OpsMe | null
  loading: boolean
  error: string | null
  can: (permission: OpsPermission) => boolean
  login: (payload: OpsLoginPayload) => Promise<void>
  logout: () => Promise<void>
  refreshMe: () => Promise<void>
}

const OpsAuthContext = createContext<OpsAuthValue | null>(null)

export function OpsAuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<OpsMe | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const clearSession = useCallback(() => {
    setMe(null)
    client.clear()
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(clearSession)
    return () => setUnauthorizedHandler(null)
  }, [clearSession])

  const refreshMe = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const next = await fetchOpsMe()
      setMe(next)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        setMe(null)
      } else {
        setError(e instanceof Error ? e.message : '无法连接运营后台服务')
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refreshMe()
  }, [refreshMe])

  const login = useCallback(async (payload: OpsLoginPayload) => {
    const res = await opsLogin(payload)
    client.clear()
    setError(null)
    setMe({
      account: res.account,
      role: res.role,
      permissions: res.permissions,
    })
  }, [])

  const logout = useCallback(async () => {
    try {
      await opsLogout()
    } finally {
      clearSession()
    }
  }, [clearSession])

  const can = useCallback(
    (permission: OpsPermission) => {
      if (!me) return false
      return hasOpsPermission(me.permissions, permission)
    },
    [me],
  )

  const value = useMemo<OpsAuthValue>(
    () => ({ me, loading, error, can, login, logout, refreshMe }),
    [me, loading, error, can, login, logout, refreshMe],
  )

  return <OpsAuthContext.Provider value={value}>{children}</OpsAuthContext.Provider>
}

export function useOpsAuth(): OpsAuthValue {
  const ctx = useContext(OpsAuthContext)
  if (!ctx) throw new Error('useOpsAuth must be used within OpsAuthProvider')
  return ctx
}

export function NoPermission({ title = '无权限访问' }: { title?: string }) {
  return (
    <Page title={title}>
      <div className="card">
        <Empty text="当前账号角色没有访问此页面或执行该操作的权限。">
          <span className="soft" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
            <ShieldAlert size={16} />
            <span>如需开通权限，请联系超级管理员。</span>
          </span>
        </Empty>
      </div>
    </Page>
  )
}
