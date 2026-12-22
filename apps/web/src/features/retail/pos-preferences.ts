import type { Row } from '../../api'

export const POS_PREFERENCES_VERSION = 1
export const POS_PREFERENCES_PREFIX = 'retail:pos-prefs:v1'
export const MAX_TITLE_LENGTH = 40

/** 存储隔离作用域：按服务器、企业、账号三者隔离。 */
export type PosPreferenceScope = {
  /** 服务器地址（默认取当前 location.origin） */
  server?: string
  companyId: number
  accountId: number
}

/**
 * 零售收银本机偏好（仅保存在当前浏览器，与企业权限、系统参数、积分比例、打印策略及记账无关）。
 * 严禁包含商品、金额、客户或凭据等业务与敏感信息。
 */
export type PosPreferencesData = {
  /** 本机窗口标题（T49），空字符串表示使用默认标题 */
  title: string
  /** 新空单的收款账户偏好（T54），null 表示跟随系统默认，失效时不沿用 */
  defaultFundId: number | null
  /** 结算成功后提示打印（仅手动确认打开打印页，不自动触发物理打印） */
  promptPrint: boolean
  /** 结算成功后用给销售单设好的小票机直接打（T52），打开后不再提示 */
  autoPrint: boolean
  /** 扫码加入商品后自动聚焦条码框 */
  autoFocusScan: boolean
}

export type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

export type PreferenceValidation =
  | { ok: true; value: PosPreferencesData }
  | { ok: false; error: string }

export const DEFAULT_POS_PREFERENCES: Readonly<PosPreferencesData> = Object.freeze({
  title: '',
  defaultFundId: null,
  promptPrint: false,
  autoPrint: false,
  autoFocusScan: true,
})

function isPositiveInt(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function readLocationOrigin(): string {
  try {
    const origin = globalThis.location?.origin
    return typeof origin === 'string' ? origin : ''
  } catch {
    return ''
  }
}

function getDefaultStorage(): StorageLike | null {
  try {
    const store = globalThis.localStorage
    if (
      store
      && typeof store.getItem === 'function'
      && typeof store.setItem === 'function'
      && typeof store.removeItem === 'function'
    ) {
      return store
    }
    return null
  } catch {
    return null
  }
}

export function defaultPreferences(): PosPreferencesData {
  return { ...DEFAULT_POS_PREFERENCES }
}

/** 规范化服务器标识：仅保留来源与路径，剥离凭据、查询参数和哈希。 */
export function normalizeServer(server?: string): string {
  const raw = server !== undefined ? server : readLocationOrigin()
  if (typeof raw !== 'string') return ''
  const trimmed = raw.trim()
  if (!trimmed || trimmed.toLowerCase() === 'null') return ''

  if (/^[a-zA-Z][a-zA-Z\d+.-]*:\/\//.test(trimmed)) {
    try {
      const url = new URL(trimmed)
      if ((url.protocol !== 'http:' && url.protocol !== 'https:') || !url.origin || url.origin === 'null') {
        return ''
      }
      const path = url.pathname.replace(/\/+$/, '')
      return path ? `${url.origin}${path}` : url.origin
    } catch {
      return ''
    }
  }

  if (/[\u0000-\u0020\u007F@?#]/.test(trimmed)) return ''
  return trimmed.replace(/\/+$/, '').toLowerCase()
}

/** 生成按服务器、企业、账号三者隔离的存储键；作用域无效时返回 null。 */
export function preferencesKey(scope: PosPreferenceScope | null | undefined): string | null {
  if (!scope || typeof scope !== 'object') return null
  const server = normalizeServer(scope.server)
  if (!server || !isPositiveInt(scope.companyId) || !isPositiveInt(scope.accountId)) return null
  return `${POS_PREFERENCES_PREFIX}:${encodeURIComponent(server)}:${scope.companyId}:${scope.accountId}`
}

export function cleanTitleInput(raw: string): string {
  return raw.replace(/[\r\n\t]+/g, ' ').replace(/[\u0000-\u001F\u007F]/g, '').trim()
}

export function titleLength(title: string): number {
  return Array.from(title).length
}

/** 清洗并截断本机标题，去除控制字符并按完整字符限制长度。 */
export function sanitizeTitle(raw: unknown): string {
  if (typeof raw !== 'string') return ''
  const cleaned = cleanTitleInput(raw)
  const chars = Array.from(cleaned)
  return chars.length > MAX_TITLE_LENGTH ? chars.slice(0, MAX_TITLE_LENGTH).join('') : cleaned
}

/** 解析当前窗口应显示的标题（T49），为空时回退默认标题。 */
export function resolveTitle(
  prefs?: Pick<PosPreferencesData, 'title'> | string | null,
  fallback = '零售收银',
): string {
  const raw = typeof prefs === 'string' ? prefs : prefs?.title
  const clean = sanitizeTitle(raw)
  return clean || fallback
}

/** 仅提取允许存储的白名单偏好字段，严格校验字段类型。 */
export function sanitizePreferences(raw: unknown): PosPreferencesData {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return defaultPreferences()
  const rec = raw as Record<string, unknown>
  return {
    title: sanitizeTitle(rec.title),
    defaultFundId: isPositiveInt(rec.defaultFundId) ? rec.defaultFundId : null,
    promptPrint: typeof rec.promptPrint === 'boolean' ? rec.promptPrint : DEFAULT_POS_PREFERENCES.promptPrint,
    autoPrint: rec.autoPrint === true,
    autoFocusScan: typeof rec.autoFocusScan === 'boolean' ? rec.autoFocusScan : DEFAULT_POS_PREFERENCES.autoFocusScan,
  }
}

export function isDefaultPreferences(prefs: PosPreferencesData): boolean {
  return (
    prefs.title === DEFAULT_POS_PREFERENCES.title
    && prefs.defaultFundId === DEFAULT_POS_PREFERENCES.defaultFundId
    && prefs.promptPrint === DEFAULT_POS_PREFERENCES.promptPrint
    && prefs.autoPrint === DEFAULT_POS_PREFERENCES.autoPrint
    && prefs.autoFocusScan === DEFAULT_POS_PREFERENCES.autoFocusScan
  )
}

/** 读取本机偏好；遇隐私模式、存储异常、损坏数据或跨作用域载荷时安全回退默认值。 */
export function readPreferences(
  scope: PosPreferenceScope,
  storage?: StorageLike | null,
): PosPreferencesData {
  const key = preferencesKey(scope)
  if (!key) return defaultPreferences()
  const store = storage === undefined ? getDefaultStorage() : storage
  if (!store) return defaultPreferences()
  const server = normalizeServer(scope.server)

  try {
    const raw = store.getItem(key)
    if (!raw) return defaultPreferences()
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return defaultPreferences()
    const rec = parsed as Record<string, unknown>
    if (rec.v !== POS_PREFERENCES_VERSION) return defaultPreferences()

    const savedScope = rec.scope
    if (!savedScope || typeof savedScope !== 'object' || Array.isArray(savedScope)) return defaultPreferences()
    const s = savedScope as Record<string, unknown>
    if (s.server !== server || s.companyId !== scope.companyId || s.accountId !== scope.accountId) {
      return defaultPreferences()
    }

    return sanitizePreferences(rec)
  } catch {
    return defaultPreferences()
  }
}

/** 保存本机偏好；仅持久化白名单字段，恢复默认值时自动清理键，异常时返回 false。 */
export function savePreferences(
  scope: PosPreferenceScope,
  prefs: Partial<PosPreferencesData> | PosPreferencesData,
  storage?: StorageLike | null,
): boolean {
  const key = preferencesKey(scope)
  if (!key) return false
  const store = storage === undefined ? getDefaultStorage() : storage
  if (!store) return false
  const server = normalizeServer(scope.server)
  const clean = sanitizePreferences(prefs)

  try {
    if (isDefaultPreferences(clean)) {
      store.removeItem(key)
      return true
    }
    const payload = {
      v: POS_PREFERENCES_VERSION,
      scope: {
        server,
        companyId: scope.companyId,
        accountId: scope.accountId,
      },
      title: clean.title,
      defaultFundId: clean.defaultFundId,
      promptPrint: clean.promptPrint,
      autoPrint: clean.autoPrint,
      autoFocusScan: clean.autoFocusScan,
    }
    store.setItem(key, JSON.stringify(payload))
    return true
  } catch {
    return false
  }
}

export function clearPreferences(
  scope: PosPreferenceScope,
  storage?: StorageLike | null,
): boolean {
  const key = preferencesKey(scope)
  if (!key) return false
  const store = storage === undefined ? getDefaultStorage() : storage
  if (!store) return false
  try {
    store.removeItem(key)
    return true
  } catch {
    return false
  }
}

/** 判断资金账户行是否处于可用状态。 */
export function isActiveFund(fund: Row | null | undefined): fund is Row {
  if (!fund || typeof fund !== 'object') return false
  if (!isPositiveInt(fund.id)) return false
  if (typeof fund.name !== 'string' || !fund.name.trim()) return false
  if (fund.active === false || fund.active === 0) return false
  return true
}

/** 过滤当前可用且去重后的收款账户列表。 */
export function usableFunds(funds: readonly Row[] | null | undefined): Row[] {
  if (!Array.isArray(funds)) return []
  const seen = new Set<number>()
  const out: Row[] = []
  for (const fund of funds) {
    if (!isActiveFund(fund) || seen.has(fund.id)) continue
    seen.add(fund.id)
    out.push(fund)
  }
  return out
}

/** 取当前可用的系统默认收款账户（优先 is_default，否则取首个可用账户）。 */
export function systemDefaultFund(funds: readonly Row[] | null | undefined): Row | null {
  const list = usableFunds(funds)
  if (!list.length) return null
  return list.find((f) => Boolean(f.is_default)) ?? list[0]
}

/** 判断偏好收款账户在当前可用账户列表中是否有效（null 表示跟随系统默认，始终有效）。 */
export function isPreferredFundAvailable(
  funds: readonly Row[] | null | undefined,
  preferred?: Pick<PosPreferencesData, 'defaultFundId'> | number | null,
): boolean {
  const prefId = typeof preferred === 'number'
    ? preferred
    : preferred && typeof preferred === 'object'
      ? preferred.defaultFundId
      : null
  if (prefId === null || prefId === undefined) return true
  if (!isPositiveInt(prefId)) return false
  return usableFunds(funds).some((f) => f.id === prefId)
}

/**
 * 解析新空单默认收款账户（T54）：
 * 优先使用仍在用的本机偏好账户；若未设置或已停用/不存在，则自动回退系统默认可用账户。
 */
export function resolveFund(
  funds: readonly Row[] | null | undefined,
  preferred?: Pick<PosPreferencesData, 'defaultFundId'> | number | null,
): number | null {
  const list = usableFunds(funds)
  if (!list.length) return null
  const prefId = typeof preferred === 'number'
    ? preferred
    : preferred && typeof preferred === 'object'
      ? preferred.defaultFundId
      : null
  if (isPositiveInt(prefId) && list.some((f) => f.id === prefId)) {
    return prefId
  }
  return (list.find((f) => Boolean(f.is_default)) ?? list[0]).id as number
}

/** 校验偏好表单草稿（标题长度与收款账户可用性），返回严格白名单结果。 */
export function validatePreferences(
  draft: PosPreferencesData,
  funds: readonly Row[] | null | undefined,
): PreferenceValidation {
  const cleanedTitle = cleanTitleInput(typeof draft.title === 'string' ? draft.title : '')
  if (titleLength(cleanedTitle) > MAX_TITLE_LENGTH) {
    return { ok: false, error: `本机标题最多 ${MAX_TITLE_LENGTH} 个字` }
  }
  if (draft.defaultFundId !== null) {
    if (!isPositiveInt(draft.defaultFundId) || !usableFunds(funds).some((f) => f.id === draft.defaultFundId)) {
      return { ok: false, error: '所选收款账户已停用或不可用，请重新选择或恢复系统默认' }
    }
  }
  return {
    ok: true,
    value: {
      title: cleanedTitle,
      defaultFundId: draft.defaultFundId,
      promptPrint: Boolean(draft.promptPrint),
      autoPrint: Boolean(draft.autoPrint),
      autoFocusScan: Boolean(draft.autoFocusScan),
    },
  }
}

/** 防重复提交锁：同一时刻只允许执行一次保存，完成后自动释放。 */
export function createSubmitGuard() {
  let locked = false
  return {
    get busy() {
      return locked
    },
    async run<T>(task: () => T | Promise<T>): Promise<{ ran: true; value: T } | { ran: false }> {
      if (locked) return { ran: false }
      locked = true
      try {
        return { ran: true, value: await task() }
      } finally {
        locked = false
      }
    },
  }
}
