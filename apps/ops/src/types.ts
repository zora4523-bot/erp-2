export type OpsSection =
  | 'overview'
  | 'companies'
  | 'sandbox'
  | 'ledger'
  | 'accounts'
  | 'bundles'
  | 'audit'
  | 'settings'

export type OpsRole = 'admin' | 'support' | 'finance' | 'release'

export type OpsPermission =
  | 'company.read'
  | 'company.create'
  | 'company.note'
  | 'company.billing'
  | 'company.freeze'
  | 'account.manage'
  | 'account.disable'
  | 'bundle.manage'
  | 'config.manage'
  | 'audit.read'

export interface OpsMe {
  account: {
    id: number
    phone: string
    name: string
  }
  role: OpsRole
  permissions: OpsPermission[]
}

export interface OpsLoginPayload {
  phone: string
  password: string
  code: string
}

export interface OpsLoginResponse extends OpsMe {
  ok: boolean
}

export type CompanyPurpose = 'customer' | 'test' | 'demo'
export type CompanySubKind = 'trial' | 'paid' | 'gift'

export type CompanyActionKind =
  | 'renew'
  | 'seats'
  | 'plan'
  | 'freeze'
  | 'unfreeze'
  | 'note'
  | 'purpose'
  | 'sub_kind'
  | 'adjust'

export type CompanyFilterScope = 'customer' | 'test' | 'demo' | 'trial' | 'all'

/** 与概览数字同一口径，服务端 ops_config.COMPANY_STATUS 是唯一定义 */
export type CompanyStatus = 'active' | 'expiring' | 'expired' | 'frozen' | 'stuck' | 'closed'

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
  owner_name: string
  phone: string
  seats: number
  expires: string
  frozen: boolean
  note: string
  trial: boolean
  plan: string
  purpose: CompanyPurpose
  sub_kind: CompanySubKind
  version: number
  created_at: string
  /** opening 表示已登记、业务库还没开好；closed 表示已经注销，业务数据都清掉了 */
  state: string
  /** 超过 10 分钟还没开完账 */
  opening_stuck: boolean
}

/** GET /vendor/companies/{ref} 返回的使用量统计（不包含企业基础元数据） */
export interface VendorCompanyUsage {
  members: number
  warehouses: number
  products: number
  docs: number
  last_used: string | null
}

export interface VendorCompanyCreatePayload {
  name: string
  owner: string
  phone: string
  password: string
  seats: number
  expires: string
  note: string
  plan: string
  purpose: CompanyPurpose
  sub_kind: CompanySubKind
  amount?: string
  ref_no?: string
  /** 手机号已有账号时必填：保留原密码，或换成 password */
  existing?: ExistingAccountChoice
  /** existing 为 reset 时必填 */
  reason?: string
  request: string
}

/** opening：已登记但开账没完成；repeated：同一次提交重试，没有再登记 */
export interface VendorCompanyCreateResult {
  id: number
  opening: boolean
  repeated?: boolean
}

export type ExistingAccountChoice = 'keep' | 'reset'

export interface VendorCompanyActionPayload {
  action: CompanyActionKind
  version: number
  expires?: string
  seats?: number
  plan?: string
  note?: string
  purpose?: CompanyPurpose
  sub_kind?: CompanySubKind
  amount?: string
  ref_no?: string
  reason: string
  /** 提交编号，断网重试时不变 */
  request?: string
}

/** GET /vendor/companies/{ref}/ledger 单条台账记录 */
export interface VendorLedgerEntry {
  id: number
  actor_name: string | null
  kind: string
  delta_seats: number | null
  old_expires: string | null
  new_expires: string | null
  amount: string | null
  ref_no: string | null
  note: string | null
  at: string
}

export type LedgerKind = 'create' | Exclude<CompanyActionKind, 'note'>

/** GET /vendor/ledger 跨企业台账。summary 是当前筛选下的合计，不只是这一页 */
export interface VendorLedgerResponse extends VendorPaged<VendorLedgerEntry & { company: number; company_name: string }> {
  summary: {
    amount: string
    paid_count: number
    kinds: { kind: LedgerKind; count: number; paid_count: number; amount: string }[]
  }
}

export interface VendorLedgerParams {
  q?: string
  kind?: LedgerKind | ''
  purpose?: CompanyPurpose | ''
  since?: string
  until?: string
  paid?: boolean
  page?: number
  size?: number
}

/** GET /vendor/accounts 列表项 */
export interface VendorAccount {
  id: number
  name: string
  phone: string
  vendor: boolean
  disabled: boolean
  temp: boolean
  locked_until: string | null
  disabled_reason: string | null
  disabled_at: string | null
  company_count: number
  session_count: number
  created_at: string
}

export interface VendorAccountCompany {
  id: number
  name: string
  state: string
  frozen: boolean
  expires: string
  seats: number
  purpose: CompanyPurpose
  sub_kind: CompanySubKind
  /** false 表示被邀请但还没填加入码 */
  joined: boolean
  is_owner: boolean
}

export interface VendorAccountDevice {
  id: number
  name: string
  created_at: string
  used_at: string | null
  revoked_at: string | null
}

/** GET /vendor/accounts/{ref} 嵌套详情响应 */
export interface VendorAccountDetail {
  account: Omit<VendorAccount, 'company_count' | 'session_count' | 'locked_until'>
  companies: VendorAccountCompany[]
  session_count: number
  devices: VendorAccountDevice[]
  locked_until: string | null
  today: string
}

export interface VendorPasswordResetPayload {
  phone: string
  password: string
  reason: string
}

export interface VendorPasswordResetResult {
  name: string
}

/** 审计前后值：后端按动作写入的 JSON 对象，字段随动作不同 */
export type AuditData = Record<string, unknown>

/** GET /vendor/audit 单条审计记录 */
export interface VendorAuditRow {
  id: number
  actor: number | null
  actor_name: string | null
  action: string
  target_company: number | null
  company_name: string | null
  target_account: number | null
  account_name: string | null
  before_data: AuditData | null
  after_data: AuditData | null
  reason: string | null
  ref_no: string | null
  at: string
}

/** GET /vendor/config 单项白名单配置 */
export interface VendorConfigItem {
  key: string
  value: string
  version: number
  updated_at: string | null
  updated_by_name: string | null
}

export interface VendorConfigUpdatePayload {
  value: string
  version: number
  reason: string
}

/** GET /vendor/config/{key}/history 单条变更历史 */
export interface VendorConfigHistoryRow {
  id: number
  key: string
  actor: number | null
  actor_name: string | null
  old_value: string | null
  new_value: string
  version: number
  reason: string
  at: string
}

export type BundleState = 'draft' | 'pilot' | 'live' | 'withdrawn'

export interface VendorBundleRow {
  version: string
  state: BundleState
  companies: number[]
  signed: boolean
  server: string
  min_native: number
  api: number
  size: number
  failures: number
  note: string
  created_at: string
  created_by: string
  changed_at: string
}

export interface VendorBundleUsage {
  version: string
  platform: string
  count: number
}

export interface VendorBundlesResponse {
  dist: string
  api: number
  min: number
  rows: VendorBundleRow[]
  usage: VendorBundleUsage[]
}

export interface VendorBundleUpdatePayload {
  state: BundleState
  companies?: number[]
  note: string
  reason?: string
}

export interface VendorApiResponse {
  ok?: boolean
  version?: number
}

/** POST /vendor/companies/{ref}/action 返回改后的企业字段 */
export interface VendorCompanyActionResponse extends VendorApiResponse {
  company: Partial<VendorCompany>
  repeated?: boolean
}

export interface VendorCompanyListParams {
  q?: string
  purpose?: CompanyPurpose
  sub_kind?: CompanySubKind
  status?: CompanyStatus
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
  since?: string
  until?: string
  page?: number
  size?: number
}
