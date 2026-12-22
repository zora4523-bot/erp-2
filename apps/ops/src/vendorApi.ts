import { api, post, put } from './api.ts'
import type {
  AuditData,
  BundleState,
  CompanyActionKind,
  CompanyFilterScope,
  CompanyPurpose,
  CompanyStatus,
  CompanySubKind,
  LedgerKind,
  OpsLoginPayload,
  OpsLoginResponse,
  OpsMe,
  OpsPermission,
  OpsRole,
  OpsSection,
  VendorAccountCompany,
  VendorAccountDevice,
  VendorAccountListParams,
  VendorApiResponse,
  VendorAuditListParams,
  VendorBundleUpdatePayload,
  VendorCompany,
  VendorCompanyActionPayload,
  VendorCompanyActionResponse,
  VendorCompanyCreatePayload,
  VendorCompanyCreateResult,
  VendorCompanyListParams,
  VendorConfigUpdatePayload,
  VendorLedgerParams,
  VendorPasswordResetPayload,
  VendorPasswordResetResult,
} from './types.ts'

export const DEFAULT_PAGE_SIZE = 20

export const OPS_SECTION_PATHS: Record<OpsSection, string> = {
  overview: '/overview',
  companies: '/companies',
  sandbox: '/sandbox',
  ledger: '/ledger',
  accounts: '/accounts',
  bundles: '/bundles',
  audit: '/audit',
  settings: '/settings',
}

export const OPS_SECTION_PERMISSIONS: Record<OpsSection, OpsPermission> = {
  overview: 'company.read',
  companies: 'company.read',
  sandbox: 'company.read',
  ledger: 'company.billing',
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
  const order: OpsSection[] = ['overview', 'companies', 'sandbox', 'ledger', 'accounts', 'bundles', 'audit', 'settings']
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
  adjust: '更正金额',
}

/** 台账里的变更类型：多一个开通，改备注不进台账 */
export const LEDGER_KIND_LABELS: Record<LedgerKind, string> = {
  create: '开通',
  renew: '续期',
  seats: '改席位',
  plan: '改套餐',
  sub_kind: '改订阅',
  purpose: '改用途',
  freeze: '暂停使用',
  unfreeze: '恢复使用',
  adjust: '更正金额',
}

/** 审计动作的中文名，也是筛选的选项。后端新增动作时要补一条，前端测试会核对 */
export const AUDIT_ACTION_LABELS: Record<string, string> = {
  'company.create': '开通企业',
  'company.renew': '企业续期',
  'company.seats': '改席位',
  'company.plan': '改套餐',
  'company.sub_kind': '改订阅类型',
  'company.purpose': '改企业用途',
  'company.freeze': '暂停企业',
  'company.unfreeze': '恢复企业',
  'company.note': '改企业备注',
  'company.adjust': '更正登记金额',
  'company.open': '补完开通',
  'company.export': '代客户导出数据',
  'company.close': '注销企业',
  'company.purge': '清除企业数据',
  'account.name': '改账号姓名',
  'account.phone': '更换手机号',
  'account.password_reset': '重设密码',
  'account.unlock': '解除登录锁定',
  'account.revoke': '强制下线',
  'account.disable': '停用账号',
  'account.enable': '恢复账号',
  'account.forget': '注销个人账号',
  'bundle.upload': '上传页面',
  'bundle.state': '改页面版本状态',
  'config.update': '改软件配置',
  'ledger.export': '导出台账',
  'staff.login': '员工登录',
  'staff.login_failed': '员工登录失败',
  'staff.upsert': '开通员工账号',
  'staff.disable': '停用员工',
  'staff.reset_totp': '重置动态码',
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
  adjust: 'company.billing',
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
  maxLength?: number
  multiline?: boolean
}

/** 说明写清楚客户在哪里看得到；长度上限和服务端 ops_config.MAX_LENGTHS 一致 */
export const VENDOR_CONFIG_META: Record<string, VendorConfigMeta> = {
  app_name: {
    label: '软件名称',
    description: '显示在客户登录页和手机“更多”页底部，留空用“进销存”',
    maxLength: 60,
  },
  support_phone: {
    label: '客服电话',
    description: '显示在客户登录页、到期提醒、停用提示、会员服务和消息与帮助',
    maxLength: 40,
  },
  support_note: {
    label: '客服说明',
    description: '服务时间、微信等联系方式，和客服电话一起显示',
    maxLength: 200,
    multiline: true,
  },
  notice: {
    label: '系统公告',
    description: '在客户登录页和每个页面顶部显示，客户可以关掉；内容改了会重新出现。未登录也能看到，不要写内部信息。留空表示不显示',
    maxLength: 500,
    multiline: true,
  },
  help_url: {
    label: '帮助文档链接',
    description: '和客服电话一起显示的使用手册链接，必须以 https:// 开头',
    maxLength: 500,
  },
  terms_url: {
    label: '用户协议链接',
    description: '填了以后，客户登录和注册前要先勾选同意，登录后在会员服务、消息与帮助里也能打开。内容有重要改动时换一个网址，例如末尾加 ?v=2，客户会重新确认一次。必须以 https:// 开头',
    maxLength: 500,
  },
  privacy_url: {
    label: '隐私政策链接',
    description: '和用户协议一起请客户勾选同意，用法相同。App 上架前必须填好。必须以 https:// 开头',
    maxLength: 500,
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

export const COMPANY_STATUS_LABELS: Record<CompanyStatus, string> = {
  active: '使用中',
  expiring: '7 天内到期',
  expired: '已到期',
  frozen: '已暂停',
  stuck: '开通卡住',
  closed: '已注销',
}

export function isCompanyStatus(value: unknown): value is CompanyStatus {
  return typeof value === 'string' && Object.hasOwn(COMPANY_STATUS_LABELS, value)
}

/** 列表里每家只显示一个状态，几项同时成立时取最需要处理的 */
export function resolveCompanyStatus(
  company: Pick<VendorCompany, 'opening_stuck' | 'frozen' | 'expires'> & { state?: string },
  today: string,
): CompanyStatus {
  if (company.state === 'closed') return 'closed'
  if (company.opening_stuck) return 'stuck'
  if (company.frozen) return 'frozen'
  if (company.expires < today) return 'expired'
  const soon = new Date(Date.parse(today) + 7 * 86400_000).toISOString().slice(0, 10)
  return company.expires <= soon ? 'expiring' : 'active'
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
      status: params.status || '',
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

export function vendorCompanyOpenPath(id: number): string {
  return `/vendor/companies/${id}/open`
}

export function vendorCompanyLedgerPath(id: number, page = 1): string {
  return `/vendor/companies/${id}/ledger` + buildQuery({ page, size: DEFAULT_PAGE_SIZE })
}

function ledgerFilter(params: VendorLedgerParams) {
  return {
    q: params.q?.trim() || '',
    kind: params.kind || '',
    purpose: params.purpose || '',
    since: params.since || '',
    until: params.until || '',
    paid: params.paid ? 'true' : '',
  }
}

export function vendorLedgerPath(params: VendorLedgerParams = {}): string {
  return (
    '/vendor/ledger' +
    buildQuery({ ...ledgerFilter(params), page: params.page ?? 1, size: params.size ?? DEFAULT_PAGE_SIZE })
  )
}

/** 导出用同样的筛选，不分页 */
export function vendorLedgerExportPath(params: VendorLedgerParams = {}): string {
  return '/vendor/ledger/export' + buildQuery(ledgerFilter(params))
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

export function vendorAccountOpPath(id: number, op: 'name' | 'phone' | 'disable' | 'revoke' | 'unlock'): string {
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
      since: params.since || '',
      until: params.until || '',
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

export function vendorConfigHistoryPath(key: string, page = 1): string {
  return `/vendor/config/${encodeURIComponent(key)}/history` + buildQuery({ page, size: DEFAULT_PAGE_SIZE })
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
  amount: '登记金额',
  rows: '条数',
  files: '图片和附件',
  pictures: '图片和附件',
  accounts: '注销账号数',
  stopped: '停用员工身份数',
  q: '关键词',
  kind: '变更类型',
  since: '开始日期',
  until: '结束日期',
  paid: '只看有金额',
}

/** 这些字段存的是代码，给人看时换成中文；认不出的照原样显示 */
const AUDIT_VALUE_LABELS: Record<string, Record<string, string>> = {
  purpose: COMPANY_PURPOSE_LABELS,
  sub_kind: COMPANY_SUB_KIND_LABELS,
  kind: LEDGER_KIND_LABELS,
  role: OPS_ROLE_LABELS,
  existing: { keep: '保留原密码', reset: '重设密码' },
  state: {
    ...Object.fromEntries(Object.entries(BUNDLE_STATE_LABELS).map(([k, v]) => [k, v[0]])),
    opening: '开通中',
    active: '已开通',
    closed: '已注销',
  },
}

function auditValue(value: unknown, key = ''): string {
  if (value === null || value === undefined || value === '') return '（空）'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) return value.length ? value.map((v) => auditValue(v)).join('、') : '（空）'
  if (typeof value === 'object') return JSON.stringify(value)
  return AUDIT_VALUE_LABELS[key]?.[String(value)] ?? String(value)
}

/** 审计前后值转成可读文字：两边都有的字段只列改动过的，只有一边有的照实列出。 */
export function describeAuditChange(before: AuditData | null, after: AuditData | null): string[] {
  const old = before ?? {}
  const now = after ?? {}
  const out: string[] = []
  for (const key of new Set([...Object.keys(old), ...Object.keys(now)])) {
    const label = AUDIT_FIELD_LABELS[key] ?? key
    if (key in old && key in now) {
      const [a, b] = [auditValue(old[key], key), auditValue(now[key], key)]
      if (a !== b) out.push(`${label}：${a} → ${b}`)
      // 说明改的是哪一项配置、哪一个页面版本，没变也要显示
      else if (key === 'key' || (key === 'version' && 'state' in now)) out.push(`${label}：${b}`)
    } else {
      out.push(`${label}：${auditValue(key in now ? now[key] : old[key], key)}`)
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

/** 人工登记的金额，选填。和服务端 numeric(14,2) 一致 */
export function validateAmount(amount: string | undefined, signed = false): string | null {
  const text = signed ? amount?.trim().replace(/^-/, '') : amount?.trim()
  return !text || /^\d{1,12}(\.\d{1,2})?$/.test(text) ? null : '金额只填数字，最多两位小数'
}

/** 每打开一次表单生成一个。内网用 http 打开时没有 crypto.randomUUID，所以自己拼 */
export function newRequest(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
}

/** current 是改之前的企业：内容没变就不提交，免得只登记了金额却没真的续上 */
export function validateCompanyAction(
  payload: VendorCompanyActionPayload,
  today = '',
  current?: Pick<VendorCompany, 'expires' | 'seats' | 'plan' | 'purpose' | 'sub_kind' | 'note'>,
): string | null {
  if (!Number.isInteger(payload.version) || payload.version < 0) return '数据版本无效，请刷新后重试'
  if (!payload.reason.trim()) return '请填写变更原因'
  const badAmount = validateAmount(payload.amount, payload.action === 'adjust')
  if (badAmount) return badAmount
  switch (payload.action) {
    case 'renew':
      if (!payload.expires || !/^\d{4}-\d{2}-\d{2}$/.test(payload.expires)) return '请选择有效的到期日期'
      if (payload.expires < today) return '新的到期日期不能早于今天，要立刻停用请用“暂停”'
      if (payload.expires === current?.expires) return '新到期日和原来一样，请先改日期。只补登金额请用“更正金额”'
      return null
    case 'seats':
      if (payload.seats === undefined || !Number.isInteger(payload.seats) || payload.seats < 1 || payload.seats > 10000) {
        return '席位数需为 1 到 10000 的整数'
      }
      if (payload.seats === current?.seats) return '席位数和原来一样'
      return null
    case 'plan':
      if (!payload.plan?.trim()) return '请填写套餐名称'
      if (payload.plan.trim() === current?.plan) return '套餐和原来一样'
      return null
    case 'purpose':
      if (!payload.purpose) return '请选择企业用途'
      if (payload.purpose === current?.purpose) return '用途和原来一样'
      return null
    case 'sub_kind':
      if (!payload.sub_kind) return '请选择订阅类型'
      if (payload.sub_kind === current?.sub_kind) return '订阅类型和原来一样'
      return null
    case 'note':
      return payload.note === current?.note ? '备注和原来一样' : null
    case 'adjust':
      return Number(payload.amount) ? null : '请填写金额：补登填正数，退款或冲掉多记的填负数'
    case 'freeze':
    case 'unfreeze':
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

export const createCompany = (payload: VendorCompanyCreatePayload) =>
  post<VendorCompanyCreateResult>('/vendor/companies', payload)

export const runCompanyAction = (id: number, payload: VendorCompanyActionPayload) =>
  post<VendorCompanyActionResponse>(vendorCompanyActionPath(id), payload)

export const reopenCompany = (id: number) => post<VendorApiResponse>(vendorCompanyOpenPath(id))

export const updateAccountPhone = (id: number, phone: string, reason: string) =>
  post<VendorApiResponse>(vendorAccountOpPath(id, 'phone'), { phone, reason })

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

export function uploadBundle(file: File, note: string): Promise<{ version: string }> {
  return api<{ version: string }>(
    'POST',
    vendorBundlesPath() + buildQuery({ note: note.trim() }),
    new Blob([file], { type: 'application/zip' }),
  )
}

export const updateBundle = (version: string, payload: VendorBundleUpdatePayload) =>
  put<VendorApiResponse>(vendorBundlePath(version), payload)

export const updateVendorConfig = (key: string, payload: VendorConfigUpdatePayload) =>
  put<VendorApiResponse>(vendorConfigItemPath(key), payload)
