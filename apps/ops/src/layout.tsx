import {
  Building2,
  ClipboardList,
  FlaskConical,
  LayoutDashboard,
  LogOut,
  Package,
  ReceiptText,
  Settings,
  Users,
  type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { useOpsAuth } from './auth'
import type { OpsPermission, OpsSection } from './types'
import { OPS_ROLE_LABELS, OPS_SECTION_PERMISSIONS } from './vendorApi'

export interface OpsNavItem {
  id: OpsSection
  label: string
  icon: LucideIcon
  permission: OpsPermission
}

export const OPS_NAV_ITEMS: OpsNavItem[] = [
  { id: 'overview', label: '运营概览', icon: LayoutDashboard, permission: OPS_SECTION_PERMISSIONS.overview },
  { id: 'companies', label: '企业管理', icon: Building2, permission: OPS_SECTION_PERMISSIONS.companies },
  { id: 'sandbox', label: '测试与试用', icon: FlaskConical, permission: OPS_SECTION_PERMISSIONS.sandbox },
  { id: 'ledger', label: '变更台账', icon: ReceiptText, permission: OPS_SECTION_PERMISSIONS.ledger },
  { id: 'accounts', label: '用户管理', icon: Users, permission: OPS_SECTION_PERMISSIONS.accounts },
  { id: 'bundles', label: '页面版本', icon: Package, permission: OPS_SECTION_PERMISSIONS.bundles },
  { id: 'audit', label: '操作审计', icon: ClipboardList, permission: OPS_SECTION_PERMISSIONS.audit },
  { id: 'settings', label: '软件配置', icon: Settings, permission: OPS_SECTION_PERMISSIONS.settings },
]

export function OpsLayout({
  section,
  onSelect,
  children,
}: {
  section: OpsSection
  onSelect: (next: OpsSection) => void
  children: ReactNode
}) {
  const { me, can, logout } = useOpsAuth()
  const visibleItems = OPS_NAV_ITEMS.filter((item) => can(item.permission))
  const roleLabel = me ? (OPS_ROLE_LABELS[me.role] ?? me.role) : ''

  return (
    <div className="v-shell">
      <aside className="v-side" aria-label="运营后台导航">
        <div className="v-brand">
          <span className="v-brand-mark">运</span>
          <div>
            <strong>运营后台</strong>
            <small>平台治理与配置</small>
          </div>
        </div>
        <nav className="v-nav">
          {visibleItems.map((item) => {
            const Icon = item.icon
            const active = section === item.id
            return (
              <button
                key={item.id}
                type="button"
                className={active ? 'active' : ''}
                aria-current={active ? 'page' : undefined}
                onClick={() => onSelect(item.id)}
              >
                <Icon size={17} />
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>
        <div className="v-foot">
          <div className="v-user">
            <b>{me?.account.name}</b>
            <small>{roleLabel}</small>
          </div>
          <div className="v-foot-actions">
            <button type="button" className="btn" onClick={() => void logout()}>
              <LogOut size={15} />
              <span>退出登录</span>
            </button>
          </div>
        </div>
      </aside>

      <div className="v-main">
        <header className="v-mobile-bar">
          <div className="v-mobile-top">
            <strong>运营后台</strong>
            <button type="button" className="btn tiny" onClick={() => void logout()}>
              <LogOut size={14} />
              <span>退出</span>
            </button>
          </div>
          <nav className="v-mobile-nav" aria-label="运营后台移动导航">
            {visibleItems.map((item) => (
              <button
                key={item.id}
                type="button"
                className={section === item.id ? 'active' : ''}
                onClick={() => onSelect(item.id)}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </header>
        {children}
      </div>
    </div>
  )
}
