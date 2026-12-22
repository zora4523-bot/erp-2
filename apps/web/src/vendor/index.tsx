import { useState } from 'react'
import { VendorLayout } from './layout'
import { AccountsPage } from './pages/accounts'
import { AuditPage } from './pages/audit'
import { CompaniesPage } from './pages/companies'
import { OverviewPage } from './pages/overview'
import { SettingsPage } from './pages/settings'
import './style.css'
import type { VendorMe, VendorSection } from './types'

export function VendorApp({ me }: { me: VendorMe }) {
  const [section, setSection] = useState<VendorSection>('overview')

  return (
    <VendorLayout me={me} section={section} onSelect={setSection}>
      {section === 'overview' && <OverviewPage onNavigate={setSection} />}
      {section === 'companies' && <CompaniesPage key="customer" mode="customer" />}
      {section === 'sandbox' && <CompaniesPage key="sandbox" mode="sandbox" />}
      {section === 'accounts' && <AccountsPage />}
      {section === 'audit' && <AuditPage />}
      {section === 'settings' && <SettingsPage />}
    </VendorLayout>
  )
}

export default VendorApp
