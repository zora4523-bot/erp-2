import { QueryClientProvider } from '@tanstack/react-query'
import { Component, StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { client, setStaleHandler } from './api'
import { NoPermission, OpsAuthProvider, useOpsAuth } from './auth'
import { OpsLayout } from './layout'
import { AccountsPage } from './pages/accounts'
import { AuditPage } from './pages/audit'
import { BundlesPage } from './pages/bundles'
import { CompaniesPage } from './pages/companies'
import { LedgerPage } from './pages/ledger'
import { LoginPage } from './pages/login'
import { OverviewPage } from './pages/overview'
import { SettingsPage } from './pages/settings'
import './theme.css'
import './style.css'
import type { CompanyStatus, OpsPermission, OpsSection } from './types'
import { Empty, Loading, Overlays, toast } from './ui'
import { firstAllowedSection, isCompanyStatus, OPS_SECTION_PATHS, opsSectionFromPath } from './vendorApi'

function PermissionRoute({
  permission,
  children,
}: {
  permission: OpsPermission
  children: ReactNode
}) {
  const { can } = useOpsAuth()
  if (!can(permission)) return <NoPermission />
  return <>{children}</>
}

/** 某一页渲染出错时只换掉这一页，导航还能用，不会整页白屏。换页后重新开始 */
class PageGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div className="page">
        <div className="card">
          <Empty text="这个页面出错了，请重新加载。反复出现请联系开发人员。">
            <button type="button" className="btn main" onClick={() => window.location.reload()}>
              重新加载
            </button>
          </Empty>
        </div>
      </div>
    )
  }
}

function OpsApp() {
  const { me, loading, error, refreshMe, logout } = useOpsAuth()
  const location = useLocation()
  const navigate = useNavigate()

  if (loading) return <Loading full />
  if (error) {
    return (
      <div className="center-page">
        <Empty text={error}>
          <button type="button" className="btn main" onClick={() => void refreshMe()}>
            重试
          </button>
        </Empty>
      </div>
    )
  }
  if (!me) return <LoginPage />

  const section = opsSectionFromPath(location.pathname)
  const fallbackSection = firstAllowedSection(me.permissions)
  const fallbackPath = fallbackSection ? OPS_SECTION_PATHS[fallbackSection] : null

  // 状态筛选随浏览历史走，不写进网址
  const handleSelect = (next: OpsSection, status?: CompanyStatus) => {
    const target = OPS_SECTION_PATHS[next]
    if (location.pathname !== target) navigate(target, { state: status ? { status } : null })
  }
  const linkedStatus: unknown = (location.state as { status?: unknown } | null)?.status

  return (
    <OpsLayout section={section} onSelect={handleSelect}>
      {!fallbackPath ? (
        <div className="page">
          <div className="card">
            <Empty text="当前账号没有任何运营后台模块权限。">
              <button type="button" className="btn" onClick={() => void logout()}>
                退出登录
              </button>
            </Empty>
          </div>
        </div>
      ) : (
        <PageGuard key={location.pathname}>
          <Routes>
            <Route index element={<Navigate to={fallbackPath} replace />} />
            <Route
              path="/overview"
              element={
                <PermissionRoute permission="company.read">
                  <OverviewPage onNavigate={handleSelect} />
                </PermissionRoute>
              }
            />
            <Route
              path="/companies"
              element={
                <PermissionRoute permission="company.read">
                  <CompaniesPage
                    key="customer"
                    mode="customer"
                    initialStatus={isCompanyStatus(linkedStatus) ? linkedStatus : ''}
                  />
                </PermissionRoute>
              }
            />
            <Route
              path="/sandbox"
              element={
                <PermissionRoute permission="company.read">
                  <CompaniesPage key="sandbox" mode="sandbox" />
                </PermissionRoute>
              }
            />
            <Route
              path="/ledger"
              element={
                <PermissionRoute permission="company.billing">
                  <LedgerPage />
                </PermissionRoute>
              }
            />
            <Route
              path="/accounts"
              element={
                <PermissionRoute permission="account.manage">
                  <AccountsPage />
                </PermissionRoute>
              }
            />
            <Route
              path="/bundles"
              element={
                <PermissionRoute permission="bundle.manage">
                  <BundlesPage />
                </PermissionRoute>
              }
            />
            <Route
              path="/audit"
              element={
                <PermissionRoute permission="audit.read">
                  <AuditPage />
                </PermissionRoute>
              }
            />
            <Route
              path="/settings"
              element={
                <PermissionRoute permission="config.manage">
                  <SettingsPage />
                </PermissionRoute>
              }
            />
            <Route path="*" element={<Navigate to={fallbackPath} replace />} />
          </Routes>
        </PageGuard>
      )}
    </OpsLayout>
  )
}

setStaleHandler(() => toast('刷新失败，显示的是之前的数据', 'bad'))

const root = createRoot(document.getElementById('root')!)
root.render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <OpsAuthProvider>
          <OpsApp />
          <Overlays />
        </OpsAuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
