import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { client } from './api'
import { NoPermission, OpsAuthProvider, useOpsAuth } from './auth'
import { OpsLayout } from './layout'
import { AccountsPage } from './pages/accounts'
import { AuditPage } from './pages/audit'
import { BundlesPage } from './pages/bundles'
import { CompaniesPage } from './pages/companies'
import { LoginPage } from './pages/login'
import { OverviewPage } from './pages/overview'
import { SettingsPage } from './pages/settings'
import './theme.css'
import './style.css'
import type { OpsPermission, OpsSection } from './types'
import { Empty, Loading, Overlays } from './ui'
import { firstAllowedSection, OPS_SECTION_PATHS, opsSectionFromPath } from './vendorApi'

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

  const handleSelect = (next: OpsSection) => {
    const target = OPS_SECTION_PATHS[next]
    if (location.pathname !== target) navigate(target)
  }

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
                <CompaniesPage key="customer" mode="customer" />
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
      )}
    </OpsLayout>
  )
}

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
