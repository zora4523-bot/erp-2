export type VendorSection =
  | 'overview'
  | 'companies'
  | 'sandbox'
  | 'accounts'
  | 'audit'
  | 'settings'

export type CompanyPurpose = 'customer' | 'test' | 'demo'
export type CompanySubKind = 'trial' | 'paid' | 'gift' | 'internal'

export type CompanyActionKind =
  | 'renew'
  | 'seats'
  | 'freeze'
  | 'unfreeze'
  | 'note'
  | 'purpose'
  | 'sub_kind'

export type CompanyFilterScope = 'customer' | 'sandbox' | 'trial' | 'test' | 'demo' | 'all'

export interface VendorOverview {
  today: string
  total_accounts: number
  vendor_accounts: number
  disabled_accounts: number
  total_companies: number
  customer_companies: number
  test_companies: number
  demo_companies: number
  active_companies: number
  trial_companies: number
  expiring_7d: number
  expired_companies: number
  frozen_companies: number
  opening_stuck: number
  active_sessions: number
}

export interface VendorPaged<T> {
  rows: T[]
  page: number
  size: number
  count: number
  today?: string
}

export interface VendorCompany {
  id: number
  name: string
  owner_id?: number
  owner_name: string
  phone: string
  seats: number
  expires: string
  frozen: boolean
  note: string
  trial: boolean
  plan: string
  purpose?: CompanyPurpose
  sub_kind?: CompanySubKind
  version?: number
  created_at: string
  opening_stuck?: boolean
  opening_status?: string
}

export interface VendorCompanyDetail extends VendorCompany {
  members: number
  warehouses: number
  products: number
  docs: number
  last_used: string | null
  active_sessions?: number
  owner_disabled?: boolean
}

export interface VendorCompanyCreatePayload {
  name: string
  owner: string
  phone: string
  password: string
  seats: number
  expires: string
  note: string
  trial: boolean
  plan: string
  purpose?: CompanyPurpose
  sub_kind?: CompanySubKind
}

export interface VendorCompanyActionPayload {
  action: CompanyActionKind
  version: number
  expires?: string
  seats?: number
  note?: string
  purpose?: CompanyPurpose
  sub_kind?: CompanySubKind
  amount?: string
  ref_no?: string
  reason: string
}

export interface VendorLedgerEntry {
  id: number
  company_id: number
  action: CompanyActionKind | string
  actor_id?: number
  actor_name?: string
  before?: string | null
  after?: string | null
  amount?: string | null
  ref_no?: string | null
  reason: string
  created_at: string
}

export interface VendorAccount {
  id: number
  name: string
  phone: string
  vendor: boolean
  disabled: boolean
  locked?: boolean
  locked_until?: string | null
  companies_count?: number
  sessions_count?: number
  last_login_at?: string | null
  created_at: string
}

export interface VendorAccountCompany {
  id: number
  name: string
  role?: string
  role_name?: string
  frozen?: boolean
  expires?: string
}

export interface VendorAccountDetail extends VendorAccount {
  companies: VendorAccountCompany[]
  active_sessions?: number
  active_devices?: number
  failed_attempts?: number
}

export interface VendorPasswordResetPayload {
  phone: string
  password: string
}

export interface VendorPasswordResetResult {
  name: string
}

export interface VendorAuditRow {
  id: number
  action: string
  actor_id?: number | null
  actor_name?: string
  company_id?: number | null
  company_name?: string | null
  account_id?: number | null
  account_name?: string | null
  target?: string | null
  reason?: string | null
  detail?: string | null
  ip?: string | null
  created_at: string
}

export interface VendorConfigItem {
  key: string
  label?: string
  description?: string
  value: string
  value_type?: 'string' | 'number' | 'integer' | 'boolean' | 'json'
  default_value?: string
  version: number
  updated_at?: string | null
  updated_by?: string | null
}

export interface VendorConfigUpdatePayload {
  value: string
  version: number
  reason: string
}

export interface VendorConfigHistoryRow {
  id: number
  key: string
  old_value: string | null
  new_value: string
  version: number
  reason: string
  actor_name?: string | null
  actor_id?: number | null
  created_at: string
}

export interface VendorApiResponse {
  ok?: boolean
  version?: number
}

export interface VendorCompanyListParams {
  q?: string
  page?: number
  size?: number
}

export interface VendorAccountListParams {
  q?: string
  disabled?: '' | '0' | '1' | 'true' | 'false'
  page?: number
  size?: number
}

export interface VendorAuditListParams {
  q?: string
  action?: string
  company?: string
  account?: string
  page?: number
  size?: number
}

export interface VendorMe {
  account: {
    id: number
    phone: string
    name: string
    vendor: boolean
    temp: boolean
  }
  companies: { id: number; name: string; mine: boolean }[]
  invites: { id: number; name: string }[]
  company: { id: number; name: string } | null
}
