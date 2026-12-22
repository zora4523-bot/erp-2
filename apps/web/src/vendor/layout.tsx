import {
  Building2,
  ClipboardList,
  FlaskConical,
  LayoutDashboard,
  LogOut,
  Settings,
  Users,
  type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { leave } from '../shell'
import type { VendorMe, VendorSection } from './types'

export interface VendorNavItem {
  id: VendorSection
  label: string
  icon: LucideIcon
}

export const VENDOR_NAV_ITEMS: VendorNavItem[] = [
  { id: 'overview', label: '运营概览', icon: LayoutDashboard },
  { id: 'companies', label: '企业管理', icon: Building2 },
  { id: 'sandbox', label: '测试与试用', icon: FlaskConical },
  { id: 'accounts', label: '用户管理', icon: Users },
  { id: 'audit', label: '操作审计', icon: ClipboardList },
  { id: 'settings', label: '系统设置', icon: Settings },
]

export function VendorLayout({
  me,
  section,
  onSelect,
  children,
}: {
  me: VendorMe
  section: VendorSection
  onSelect: (next: VendorSection) => void
  children: ReactNode
}) {
  const canEnterCompany = me.companies.length > 0 || me.invites.length > 0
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
          {VENDOR_NAV_ITEMS.map((item) => {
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
            <b>{me.account.name}</b>
            <small>运营管理员</small>
          </div>
          <div className="v-foot-actions">
            {canEnterCompany && (
              <a className="btn" href={me.company ? '/' : '/choose'}>
                进入我的企业
              </a>
            )}
            <button type="button" className="btn" onClick={leave}>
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
            <button type="button" className="btn tiny" onClick={leave}>
              <LogOut size={14} />
              <span>退出</span>
            </button>
          </div>
          <nav className="v-mobile-nav" aria-label="运营后台移动导航">
            {VENDOR_NAV_ITEMS.map((item) => (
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
