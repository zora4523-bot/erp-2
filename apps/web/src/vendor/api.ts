import type {
  CompanyActionKind,
  CompanyFilterScope,
  CompanyPurpose,
  CompanySubKind,
  VendorAccount,
  VendorAccountDetail,
  VendorAccountListParams,
  VendorApiResponse,
  VendorAuditListParams,
  VendorAuditRow,
  VendorCompany,
  VendorCompanyActionPayload,
  VendorCompanyCreatePayload,
  VendorCompanyDetail,
  VendorCompanyListParams,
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

export const COMPANY_PURPOSE_LABELS: Record<CompanyPurpose, string> = {
  customer: '正式客户',
  test: '测试企业',
  demo: '演示企业',
}

export const COMPANY_SUB_KIND_LABELS: Record<CompanySubKind, string> = {
  paid: '付费订阅',
  trial: '试用',
  gift: '赠送',
  internal: '内部',
}

export const COMPANY_ACTION_LABELS: Record<CompanyActionKind, string> = {
  renew: '续期',
  seats: '改席位',
  freeze: '暂停使用',
  unfreeze: '恢复使用',
  note: '改备注',
  purpose: '改用途',
  sub_kind: '改订阅',
}

export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') s.set(k, String(v))
  }
  const out = s.toString()
  return out ? '?' + out : ''
}

export function vendorOverviewPath(): string {
  return '/vendor/overview'
}

export function vendorCompaniesPath(params: VendorCompanyListParams = {}): string {
  return (
    '/vendor/companies' +
    buildQuery({
      q: params.q?.trim() || '',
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

export function resolveCompanyPurpose(company: Pick<VendorCompany, 'purpose' | 'trial'>): CompanyPurpose {
  if (company.purpose === 'test' || company.purpose === 'demo' || company.purpose === 'customer') {
    return company.purpose
  }
  return company.trial ? 'test' : 'customer'
}

export function resolveCompanySubKind(company: Pick<VendorCompany, 'sub_kind' | 'trial'>): CompanySubKind {
  if (
    company.sub_kind === 'trial' ||
    company.sub_kind === 'paid' ||
    company.sub_kind === 'gift' ||
    company.sub_kind === 'internal'
  ) {
    return company.sub_kind
  }
  return company.trial ? 'trial' : 'paid'
}

export function matchesCompanyScope(company: VendorCompany, scope: CompanyFilterScope): boolean {
  if (scope === 'all') return true
  const purpose = resolveCompanyPurpose(company)
  const subKind = resolveCompanySubKind(company)
  if (scope === 'customer') return purpose === 'customer'
  if (scope === 'sandbox') return purpose === 'test' || purpose === 'demo' || company.trial || subKind === 'trial'
  if (scope === 'trial') return company.trial || subKind === 'trial'
  return purpose === scope
}

export function validateCompanyAction(payload: VendorCompanyActionPayload): string | null {
  if (!Number.isInteger(payload.version) || payload.version < 0) return '数据版本无效，请刷新后重试'
  if (!payload.reason.trim()) return '请填写变更原因'
  switch (payload.action) {
    case 'renew':
      if (!payload.expires || !/^\d{4}-\d{2}-\d{2}$/.test(payload.expires)) return '请选择有效的到期日期'
      return null
    case 'seats':
      if (payload.seats === undefined || !Number.isInteger(payload.seats) || payload.seats < 1 || payload.seats > 10000) {
        return '席位数需为 1 到 10000 的整数'
      }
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

async function getJson<T>(path: string): Promise<T> {
  const { api } = await import('../api.ts')
  return api<T>('GET', path)
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const { post } = await import('../api.ts')
  return post<T>(path, body)
}

async function putJson<T>(path: string, body: unknown): Promise<T> {
  const { put } = await import('../api.ts')
  return put<T>(path, body)
}

export const fetchOverview = () => getJson<VendorOverview>(vendorOverviewPath())

export const fetchCompanies = (params: VendorCompanyListParams) =>
  getJson<VendorPaged<VendorCompany>>(vendorCompaniesPath(params))

export const fetchCompanyDetail = (id: number) =>
  getJson<VendorCompanyDetail>(vendorCompanyPath(id))

export const createCompany = (payload: VendorCompanyCreatePayload) =>
  postJson<VendorCompany>(vendorCompaniesPath(), payload)

export const runCompanyAction = (id: number, payload: VendorCompanyActionPayload) =>
  postJson<VendorApiResponse>(vendorCompanyActionPath(id), payload)

export const fetchCompanyLedger = (id: number) =>
  getJson<{ rows: VendorLedgerEntry[] } | VendorLedgerEntry[]>(vendorCompanyLedgerPath(id))

export const fetchAccounts = (params: VendorAccountListParams) =>
  getJson<VendorPaged<VendorAccount>>(vendorAccountsPath(params))

export const fetchAccountDetail = (id: number) =>
  getJson<VendorAccountDetail>(vendorAccountPath(id))

export const updateAccountName = (id: number, name: string, reason: string) =>
  postJson<VendorApiResponse>(vendorAccountOpPath(id, 'name'), { name, reason })

export const setAccountDisabled = (id: number, disabled: boolean, reason: string) =>
  postJson<VendorApiResponse>(vendorAccountOpPath(id, 'disable'), { disabled, reason })

export const revokeAccountSessions = (id: number, reason: string) =>
  postJson<VendorApiResponse>(vendorAccountOpPath(id, 'revoke'), { reason })

export const unlockAccount = (id: number, reason: string) =>
  postJson<VendorApiResponse>(vendorAccountOpPath(id, 'unlock'), { reason })

export const resetAccountPassword = (payload: VendorPasswordResetPayload) =>
  postJson<VendorPasswordResetResult>(vendorPasswordPath(), payload)

export const fetchAuditLogs = (params: VendorAuditListParams) =>
  getJson<VendorPaged<VendorAuditRow>>(vendorAuditPath(params))

export const fetchVendorConfig = () =>
  getJson<{ rows?: VendorConfigItem[]; items?: VendorConfigItem[] } | VendorConfigItem[]>(vendorConfigPath())

export const updateVendorConfig = (key: string, payload: VendorConfigUpdatePayload) =>
  putJson<VendorApiResponse>(vendorConfigItemPath(key), payload)

export const fetchVendorConfigHistory = (key: string) =>
  getJson<{ rows?: VendorConfigHistoryRow[] } | VendorConfigHistoryRow[]>(vendorConfigHistoryPath(key))
