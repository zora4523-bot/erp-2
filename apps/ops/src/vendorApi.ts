import { api, post, put } from './api.ts'
import type {
  AuditData,
  BundleState,
  CompanyActionKind,
  CompanyFilterScope,
  CompanyPurpose,
  CompanySubKind,
  OpsLoginPayload,
  OpsLoginResponse,
  OpsMe,
  OpsPermission,
  OpsRole,
  OpsSection,
  VendorAccount,
  VendorAccountCompany,
  VendorAccountDetail,
  VendorAccountDevice,
  VendorAccountListParams,
  VendorApiResponse,
  VendorAuditListParams,
  VendorAuditRow,
  VendorBundleUpdatePayload,
  VendorBundlesResponse,
  VendorCompany,
  VendorCompanyActionPayload,
  VendorCompanyCreatePayload,
  VendorCompanyListParams,
  VendorCompanyUsage,
  VendorConfigHistoryRow,
  VendorConfigItem,
  VendorConfigUpdatePayload,
  VendorLedgerEntry,
  VendorOverview,
  VendorPaged,
  VendorPasswordResetPayload,
  VendorPasswordResetResult,
} from './types.ts'

export const DEFAULT_PAGE_SIZE = 20

export const OPS_SECTION_PATHS: Record<OpsSection, string> = {
  overview: '/overview',
  companies: '/companies',
  sandbox: '/sandbox',
  accounts: '/accounts',
  bundles: '/bundles',
  audit: '/audit',
  settings: '/settings',
}

export const OPS_SECTION_PERMISSIONS: Record<OpsSection, OpsPermission> = {
  overview: 'company.read',
  companies: 'company.read',
  sandbox: 'company.read',
  accounts: 'account.manage',
  bundles: 'bundle.manage',
  audit: 'audit.read',
  settings: 'config.manage',
}

export const OPS_ROLE_LABELS: Record<OpsRole, string> = {
  admin: '超级管理员',
  support: '客服',
  finance: '财务',
  release: '发布',
}

export const ALL_OPS_PERMISSIONS: readonly OpsPermission[] = [
  'company.read',
  'company.create',
  'company.note',
  'company.billing',
  'company.freeze',
  'account.manage',
  'account.disable',
  'bundle.manage',
  'config.manage',
  'audit.read',
]

export function opsSectionFromPath(pathname: string): OpsSection {
  const normalized = pathname.replace(/\/+$/, '') || '/'
  for (const [section, sectionPath] of Object.entries(OPS_SECTION_PATHS) as [OpsSection, string][]) {
    if (normalized === sectionPath) return section
  }
  return 'overview'
}

export function firstAllowedSection(permissions: readonly string[]): OpsSection | null {
  const order: OpsSection[] = ['overview', 'companies', 'sandbox', 'accounts', 'bundles', 'audit', 'settings']
  for (const section of order) {
    if (permissions.includes(OPS_SECTION_PERMISSIONS[section])) return section
  }
  return null
}

export function hasOpsPermission(permissions: readonly string[], permission: OpsPermission): boolean {
  return permissions.includes(permission)
}

export const COMPANY_PURPOSE_LABELS: Record<CompanyPurpose, string> = {
  customer: '正式客户',
  test: '测试企业',
  demo: '演示企业',
}

export const COMPANY_SUB_KIND_LABELS: Record<CompanySubKind, string> = {
  paid: '付费订阅',
  trial: '试用',
  gift: '赠送',
}

export const COMPANY_ACTION_LABELS: Record<CompanyActionKind, string> = {
  renew: '续期',
  seats: '改席位',
  plan: '改套餐',
  freeze: '暂停使用',
  unfreeze: '恢复使用',
  note: '改备注',
  purpose: '改用途',
  sub_kind: '改订阅',
}

export const COMPANY_ACTION_PERMISSIONS: Record<CompanyActionKind, OpsPermission> = {
  renew: 'company.billing',
  seats: 'company.billing',
  plan: 'company.billing',
  sub_kind: 'company.billing',
  purpose: 'company.billing',
  freeze: 'company.freeze',
  unfreeze: 'company.freeze',
  note: 'company.note',
}

export const BUNDLE_STATE_LABELS: Record<BundleState, [string, string]> = {
  draft: ['草稿', ''],
  pilot: ['试点', 'warn'],
  live: ['全部发布', 'ok'],
  withdrawn: ['已撤回', 'bad'],
}

export const BUNDLE_PLATFORM_LABELS: Record<string, string> = {
  web: '网页',
  ios: 'iOS',
  android: '安卓',
  desktop: 'Windows',
}

export interface VendorConfigMeta {
  label: string
  description: string
  valueType?: 'string' | 'number' | 'boolean' | 'json'
}

export const VENDOR_CONFIG_META: Record<string, VendorConfigMeta> = {
  app_name: {
    label: '软件名称',
    description: '面向客户登录页和主界面展示的系统名称',
    valueType: 'string',
  },
  support_phone: {
    label: '客服电话',
    description: '面向企业端展示的官方客服联系电话',
    valueType: 'string',
  },
  support_note: {
    label: '客服说明',
    description: '服务时间、微信或其他售后联系说明',
    valueType: 'string',
  },
  notice: {
    label: '系统公告',
    description: '向客户展示的系统通知或维护公告，留空表示不显示',
    valueType: 'string',
  },
  help_url: {
    label: '帮助文档链接',
    description: '客户侧帮助中心或使用手册的访问地址',
    valueType: 'string',
  },
  'signup.enabled': {
    label: '允许自助注册',
    description: '控制新用户是否可以通过登录页自助注册账号',
    valueType: 'boolean',
  },
  'trial.enabled': {
    label: '允许开通试用',
    description: '控制是否开放自助试用企业开通入口',
    valueType: 'boolean',
  },
  'trial.days': {
    label: '默认试用天数',
    description: '新建试用企业的默认有效天数',
    valueType: 'number',
  },
  'trial.seats': {
    label: '默认试用席位',
    description: '新建试用企业的默认账号席位数',
    valueType: 'number',
  },
  'support.phone': {
    label: '客服联系电话',
    description: '面向企业端展示的客服联系电话',
    valueType: 'string',
  },
  'maintenance.notice': {
    label: '维护公告',
    description: '平台维护期间向企业端展示的公告内容，留空表示不显示',
    valueType: 'string',
  },
}

export function getVendorConfigMeta(key: string): VendorConfigMeta {
  return VENDOR_CONFIG_META[key] ?? { label: key, description: '' }
}

export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') s.set(k, String(v))
  }
  const out = s.toString()
  return out ? '?' + out : ''
}

export function companyScopeToParams(
  scope: CompanyFilterScope,
): Pick<VendorCompanyListParams, 'purpose' | 'sub_kind'> {
  switch (scope) {
    case 'customer':
      return { purpose: 'customer' }
    case 'test':
      return { purpose: 'test' }
    case 'demo':
      return { purpose: 'demo' }
    case 'trial':
      return { sub_kind: 'trial' }
    case 'all':
      return {}
  }
}

export function opsMePath(): string {
  return '/ops/me'
}

export function opsLoginPath(): string {
  return '/ops/login'
}

export function opsLogoutPath(): string {
  return '/ops/logout'
}

export function vendorOverviewPath(): string {
  return '/vendor/overview'
}

export function vendorCompaniesPath(params: VendorCompanyListParams = {}): string {
  return (
    '/vendor/companies' +
    buildQuery({
      q: params.q?.trim() || '',
      purpose: params.purpose || '',
      sub_kind: params.sub_kind || '',
      page: params.page ?? 1,
      size: params.size ?? DEFAULT_PAGE_SIZE,
    })
  )
}

export function vendorCompanyPath(id: number): string {
  return `/vendor/companies/${id}`
}

export function vendorCompanyActionPath(id: number): string {
  return `/vendor/companies/${id}/action`
}

export function vendorCompanyLedgerPath(id: number): string {
  return `/vendor/companies/${id}/ledger`
}

export function vendorAccountsPath(params: VendorAccountListParams = {}): string {
  return (
    '/vendor/accounts' +
    buildQuery({
      q: params.q?.trim() || '',
      disabled: params.disabled || '',
      page: params.page ?? 1,
      size: params.size ?? DEFAULT_PAGE_SIZE,
    })
  )
}

export function vendorAccountPath(id: number): string {
  return `/vendor/accounts/${id}`
}

export function vendorAccountOpPath(id: number, op: 'name' | 'disable' | 'revoke' | 'unlock'): string {
  return `/vendor/accounts/${id}/${op}`
}

export function vendorPasswordPath(): string {
  return '/vendor/password'
}

export function vendorBundlesPath(): string {
  return '/vendor/bundles'
}

export function vendorBundlePath(version: string): string {
  return `/vendor/bundles/${encodeURIComponent(version)}`
}

export function vendorAuditPath(params: VendorAuditListParams = {}): string {
  return (
    '/vendor/audit' +
    buildQuery({
      q: params.q?.trim() || '',
      action: params.action?.trim() || '',
      company: params.company?.trim() || '',
      account: params.account?.trim() || '',
      page: params.page ?? 1,
      size: params.size ?? DEFAULT_PAGE_SIZE,
    })
  )
}

export function vendorConfigPath(): string {
  return '/vendor/config'
}

export function vendorConfigItemPath(key: string): string {
  return `/vendor/config/${encodeURIComponent(key)}`
}

export function vendorConfigHistoryPath(key: string): string {
  return `/vendor/config/${encodeURIComponent(key)}/history`
}

export function maskPhone(phone: string): string {
  const clean = phone.trim()
  if (/^\d{11}$/.test(clean)) return `${clean.slice(0, 3)}****${clean.slice(7)}`
  if (clean.includes('*')) return clean
  if (clean.length >= 7) return `${clean.slice(0, 3)}****${clean.slice(-2)}`
  return clean
}

export function isAccountLocked(lockedUntil: string | null | undefined, nowMs = Date.now()): boolean {
  if (!lockedUntil) return false
  const ts = Date.parse(lockedUntil)
  return Number.isFinite(ts) ? ts > nowMs : true
}

/** 还能用来快捷登录的设备数；撤销过的只留作记录，不计入 */
export function activeDeviceCount(devices: readonly VendorAccountDevice[]): number {
  return devices.filter((d) => d.revoked_at === null).length
}

export function accountCompanyRole(company: Pick<VendorAccountCompany, 'is_owner' | 'joined'>): string {
  if (company.is_owner) return '老板'
  return company.joined ? '员工' : '待加入'
}

const AUDIT_FIELD_LABELS: Record<string, string> = {
  name: '名称',
  owner: '老板',
  seats: '席位',
  expires: '到期日',
  frozen: '暂停',
  note: '备注',
  purpose: '用途',
  sub_kind: '订阅类型',
  trial: '试用',
  plan: '套餐',
  disabled: '封禁',
  disabled_reason: '封禁原因',
  sessions_deleted: '退出会话数',
  devices_revoked: '撤销设备数',
  cleared: '清除锁定数',
  temp: '临时密码',
  existing: '已有账号密码',
  phone: '手机号',
  ip: '来源 IP',
  key: '配置键',
  value: '值',
  version: '版本',
  state: '状态',
  companies: '试点企业',
  min_native: '最低外壳',
  api: '最低接口',
  role: '角色',
  active: '启用',
  created: '新建',
  totp_reset: '重置动态码',
}

function auditValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '（空）'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) return value.length ? value.map(auditValue).join('、') : '（空）'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** 审计前后值转成可读文字：两边都有的字段只列改动过的，只有一边有的照实列出。 */
export function describeAuditChange(before: AuditData | null, after: AuditData | null): string[] {
  const old = before ?? {}
  const now = after ?? {}
  const out: string[] = []
  for (const key of new Set([...Object.keys(old), ...Object.keys(now)])) {
    const label = AUDIT_FIELD_LABELS[key] ?? key
    if (key in old && key in now) {
      const [a, b] = [auditValue(old[key]), auditValue(now[key])]
      if (a !== b) out.push(`${label}：${a} → ${b}`)
      // 说明改的是哪一项配置、哪一个页面版本，没变也要显示
      else if (key === 'key' || (key === 'version' && 'state' in now)) out.push(`${label}：${b}`)
    } else {
      out.push(`${label}：${auditValue(key in now ? now[key] : old[key])}`)
    }
  }
  return out
}

export function conflictMessage(serverMessage?: string): string {
  const base = (serverMessage ?? '').trim()
  if (base.includes('已被别人修改')) return base
  return base
    ? `${base}（已被别人修改，已刷新最新数据，请确认后重试）`
    : '这条记录已被别人修改，已刷新最新数据，请确认后重试'
}

export function resolveCompanyPurpose(company: Pick<VendorCompany, 'purpose' | 'trial'>): CompanyPurpose {
  if (company.purpose === 'test' || company.purpose === 'demo' || company.purpose === 'customer') {
    return company.purpose
  }
  return company.trial ? 'test' : 'customer'
}

export function resolveCompanySubKind(company: Pick<VendorCompany, 'sub_kind' | 'trial'>): CompanySubKind {
  if (company.sub_kind === 'trial' || company.sub_kind === 'paid' || company.sub_kind === 'gift') {
    return company.sub_kind
  }
  return company.trial ? 'trial' : 'paid'
}

export function validateCompanyAction(payload: VendorCompanyActionPayload, today = ''): string | null {
  if (!Number.isInteger(payload.version) || payload.version < 0) return '数据版本无效，请刷新后重试'
  if (!payload.reason.trim()) return '请填写变更原因'
  switch (payload.action) {
    case 'renew':
      if (!payload.expires || !/^\d{4}-\d{2}-\d{2}$/.test(payload.expires)) return '请选择有效的到期日期'
      if (payload.expires < today) return '新的到期日期不能早于今天，要立刻停用请用“暂停”'
      return null
    case 'seats':
      if (payload.seats === undefined || !Number.isInteger(payload.seats) || payload.seats < 1 || payload.seats > 10000) {
        return '席位数需为 1 到 10000 的整数'
      }
      return null
    case 'plan':
      if (!payload.plan?.trim()) return '请填写套餐名称'
      return null
    case 'purpose':
      if (!payload.purpose) return '请选择企业用途'
      return null
    case 'sub_kind':
      if (!payload.sub_kind) return '请选择订阅类型'
      return null
    case 'freeze':
    case 'unfreeze':
    case 'note':
      return null
  }
}

export function validateConfigUpdate(payload: VendorConfigUpdatePayload): string | null {
  if (!Number.isInteger(payload.version) || payload.version < 0) return '配置版本无效，请刷新后重试'
  if (!payload.reason.trim()) return '请填写配置变更原因'
  return null
}

export function parsePilotCompanies(raw: string): { companies: number[]; error: string | null } {
  const tokens = raw.split(/[,，、\s]+/).filter(Boolean)
  const companies = tokens.map(Number)
  if (companies.some((n) => !Number.isInteger(n) || n <= 0)) {
    return { companies: [], error: '企业编号填数字，用逗号隔开' }
  }
  if (!companies.length) {
    return { companies: [], error: '试点要填至少一家企业的编号' }
  }
  return { companies, error: null }
}

export function validateBundleTransition(
  to: BundleState,
  pilotIds: string,
  reason: string,
): {
  companies: number[]
  error: string | null
} {
  if (to === 'pilot') {
    const parsed = parsePilotCompanies(pilotIds)
    return { companies: parsed.companies, error: parsed.error }
  }
  if (to === 'live' && !reason.trim()) {
    return { companies: [], error: '全部发布需填写变更原因' }
  }
  // draft 与 withdrawn 不强制要求原因；withdrawn 急着撤回时不能被试点输入框或原因挡住
  return { companies: [], error: null }
}

export const fetchOpsMe = () => api<OpsMe>('GET', opsMePath())

export const opsLogin = (payload: OpsLoginPayload) =>
  post<OpsLoginResponse>(opsLoginPath(), payload)

export const opsLogout = () => post<{ ok: boolean }>(opsLogoutPath())

export const fetchOverview = () => api<VendorOverview>('GET', vendorOverviewPath())

export const fetchCompanies = (params: VendorCompanyListParams) =>
  api<VendorPaged<VendorCompany>>('GET', vendorCompaniesPath(params))

export const fetchCompanyUsage = (id: number) =>
  api<VendorCompanyUsage>('GET', vendorCompanyPath(id))

export const createCompany = (payload: VendorCompanyCreatePayload) =>
  post<VendorCompany>(vendorCompaniesPath(), payload)

export const runCompanyAction = (id: number, payload: VendorCompanyActionPayload) =>
  post<VendorApiResponse>(vendorCompanyActionPath(id), payload)

export const fetchCompanyLedger = (id: number) =>
  api<{ rows: VendorLedgerEntry[] } | VendorLedgerEntry[]>('GET', vendorCompanyLedgerPath(id))

export const fetchAccounts = (params: VendorAccountListParams) =>
  api<VendorPaged<VendorAccount>>('GET', vendorAccountsPath(params))

export const fetchAccountDetail = (id: number) =>
  api<VendorAccountDetail>('GET', vendorAccountPath(id))

export const updateAccountName = (id: number, name: string, reason: string) =>
  post<VendorApiResponse>(vendorAccountOpPath(id, 'name'), { name, reason })

export const setAccountDisabled = (id: number, disabled: boolean, reason: string) =>
  post<VendorApiResponse>(vendorAccountOpPath(id, 'disable'), { disabled, reason })

export const revokeAccountSessions = (id: number, reason: string) =>
  post<VendorApiResponse>(vendorAccountOpPath(id, 'revoke'), { reason })

export const unlockAccount = (id: number, reason: string) =>
  post<VendorApiResponse>(vendorAccountOpPath(id, 'unlock'), { reason })

export const resetAccountPassword = (payload: VendorPasswordResetPayload) =>
  post<VendorPasswordResetResult>(vendorPasswordPath(), payload)

export const fetchBundles = () => api<VendorBundlesResponse>('GET', vendorBundlesPath())

export function uploadBundle(file: File, note: string): Promise<{ version: string }> {
  return api<{ version: string }>(
    'POST',
    vendorBundlesPath() + buildQuery({ note: note.trim() }),
    new Blob([file], { type: 'application/zip' }),
  )
}

export const updateBundle = (version: string, payload: VendorBundleUpdatePayload) =>
  put<VendorApiResponse>(vendorBundlePath(version), payload)

export const fetchAuditLogs = (params: VendorAuditListParams) =>
  api<VendorPaged<VendorAuditRow>>('GET', vendorAuditPath(params))

export const fetchVendorConfig = () =>
  api<{ rows?: VendorConfigItem[]; items?: VendorConfigItem[] } | VendorConfigItem[]>('GET', vendorConfigPath())

export const updateVendorConfig = (key: string, payload: VendorConfigUpdatePayload) =>
  put<VendorApiResponse>(vendorConfigItemPath(key), payload)

export const fetchVendorConfigHistory = (key: string) =>
  api<{ rows?: VendorConfigHistoryRow[] } | VendorConfigHistoryRow[]>('GET', vendorConfigHistoryPath(key))
