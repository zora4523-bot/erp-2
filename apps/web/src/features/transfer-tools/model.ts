import { big, money, plain } from '../../format.ts'

export type FundOption = {
  id: number
  name: string
  active?: boolean
  is_default?: boolean
  balance?: string | number
}

export type TransferHistorySource = {
  from_fund?: number | string | null
  from_fund_name?: string | null
  from_fund_active?: boolean
  to_fund?: number | string | null
  to_fund_name?: string | null
  to_fund_active?: boolean
  amount?: string | number | null
  id?: number
  no?: string
  date?: string
  status?: string
  note?: string
  maker?: number
  maker_name?: string
  created_at?: string
  void_at?: string | null
  key?: string
  moves?: unknown[]
  [extra: string]: unknown
}

/** 从历史调拨带入新建表单的最小白名单：只允许启用账户与正数金额，绝不携带旧日期、单号、请求号、备注、制单人或关联信息。 */
export type TransferDraftSeed = {
  fromFund: string
  toFund: string
  amount: string
}

export type TransferFormState = {
  fromFund: string
  toFund: string
  amount: string
  date: string
  note: string
}

export type TransferCopyBlockReason =
  | 'missing_source'
  | 'both_inactive'
  | 'from_inactive'
  | 'to_inactive'
  | 'same_fund'
  | 'insufficient_funds'
  | 'invalid_amount'

export type TransferCopyPlan =
  | { ok: true; draft: TransferDraftSeed }
  | { ok: false; reason: TransferCopyBlockReason; message: string; draft: null }

export type ValidatedTransfer = {
  fromFundId: number
  fromFundName: string
  fromFundBalance?: string
  toFundId: number
  toFundName: string
  toFundBalance?: string
  amount: string
  amountText: string
  date: string | null
  displayDate: string
  note: string
}

export type TransferValidationCode =
  | 'insufficient_funds'
  | 'missing_from'
  | 'from_inactive'
  | 'missing_to'
  | 'to_inactive'
  | 'same_fund'
  | 'invalid_amount'
  | 'invalid_date'

export type TransferValidationResult =
  | { ok: true; data: ValidatedTransfer }
  | { ok: false; code: TransferValidationCode; error: string }

export type MoveCashPayload = {
  key: string
  type: 'move'
  date: string | null
  party: null
  item: null
  funds: { fund: number; amount: string }[]
  discount: '0'
  allocs: never[]
  auto: false
  note: string
}

export type TransferKeyEventLike = {
  key: string
  code?: string
  ctrlKey?: boolean
  metaKey?: boolean
  altKey?: boolean
  shiftKey?: boolean
  repeat?: boolean
  isComposing?: boolean
  keyCode?: number
  defaultPrevented?: boolean
}

export type TransferShortcutState = {
  formOpen: boolean
  isTopModal: boolean
  confirmOpen: boolean
  canEdit: boolean
  fundsReady: boolean
  busy: boolean
  hasSubmitted: boolean
  composing: boolean
}

export type TransferShortcutBlockReason =
  | 'confirm_open'
  | 'repeat'
  | 'busy'
  | 'submitted'
  | 'no_permission'
  | 'funds_not_ready'

export type TransferShortcutIgnoreReason =
  | 'default_prevented'
  | 'inactive'
  | 'composing'
  | 'unmatched'

export type TransferShortcutDecision =
  | { kind: 'open_confirm'; preventDefault: true }
  | { kind: 'block'; reason: TransferShortcutBlockReason; preventDefault: true }
  | { kind: 'ignore'; reason: TransferShortcutIgnoreReason }

export type ConfirmDialogKeyState = {
  open: boolean
  busy: boolean
}

export type ConfirmDialogKeyDecision =
  | { kind: 'block'; preventDefault: true }
  | { kind: 'ignore' }

export type DocumentModalLike = {
  hidden?: boolean
  visibilityState?: string
  querySelectorAll?: (selector: string) => ArrayLike<unknown>
}

const MONEY_RE = /^\d{1,12}(\.\d{1,2})?$/
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/

function toPositiveInt(raw: unknown): number | null {
  if (typeof raw === 'number') {
    return Number.isSafeInteger(raw) && raw > 0 ? raw : null
  }
  if (typeof raw === 'string' && /^\d+$/.test(raw.trim())) {
    const n = Number(raw.trim())
    return Number.isSafeInteger(n) && n > 0 ? n : null
  }
  return null
}

function hasBalance(fund: FundOption): boolean {
  return fund.balance !== undefined && fund.balance !== null && fund.balance !== ''
}

export function getActiveFunds(funds: readonly FundOption[]): FundOption[] {
  return funds.filter((f) => Boolean(f && toPositiveInt(f.id) !== null && f.active === true))
}

export function getDefaultFundId(activeFunds: readonly FundOption[]): string {
  const home = activeFunds.find((f) => f.is_default) ?? activeFunds[0]
  return home ? String(home.id) : ''
}

export function formatFundOptionLabel(fund: FundOption): string {
  return hasBalance(fund) ? `${fund.name}（${money(fund.balance)}）` : fund.name
}

export function parseTransferAmount(raw: unknown): string | null {
  if (typeof raw !== 'string' && typeof raw !== 'number') return null
  const text = String(raw).trim()
  if (!text || !MONEY_RE.test(text)) return null
  const v = big(text)
  if (v.lte(0)) return null
  return plain(v.toString())
}

/** 核对历史调拨详情是否可“按此新建”，仅提取仍启用的两个不同账户与金额。 */
export function planTransferCopy(
  source: TransferHistorySource | null | undefined,
  funds: readonly FundOption[],
): TransferCopyPlan {
  if (!source) {
    return { ok: false, reason: 'missing_source', message: '缺少调拨历史记录', draft: null }
  }

  const activeFunds = getActiveFunds(funds)
  const activeMap = new Map<number, FundOption>(activeFunds.map((f) => [f.id, f]))

  const fromId = toPositiveInt(source.from_fund)
  const toId = toPositiveInt(source.to_fund)
  const fromActive = fromId !== null && source.from_fund_active !== false && activeMap.has(fromId)
  const toActive = toId !== null && source.to_fund_active !== false && activeMap.has(toId)
  const fromName = typeof source.from_fund_name === 'string' && source.from_fund_name.trim() ? source.from_fund_name.trim() : '原调出账户'
  const toName = typeof source.to_fund_name === 'string' && source.to_fund_name.trim() ? source.to_fund_name.trim() : '原调入账户'

  if (!fromActive && !toActive) {
    return {
      ok: false,
      reason: 'both_inactive',
      message: '原调出和调入账户均已停用或不可用，无法按此新建',
      draft: null,
    }
  }
  if (!fromActive) {
    return {
      ok: false,
      reason: 'from_inactive',
      message: `原调出账户“${fromName}”已停用或不可用，无法按此新建`,
      draft: null,
    }
  }
  if (!toActive) {
    return {
      ok: false,
      reason: 'to_inactive',
      message: `原调入账户“${toName}”已停用或不可用，无法按此新建`,
      draft: null,
    }
  }
  if (fromId === toId) {
    return {
      ok: false,
      reason: 'same_fund',
      message: '调出和调入账户相同，无法按此新建',
      draft: null,
    }
  }
  if (activeFunds.length < 2) {
    return {
      ok: false,
      reason: 'insufficient_funds',
      message: '当前启用资金账户不足两个，无法按此新建',
      draft: null,
    }
  }

  const amount = parseTransferAmount(source.amount)
  if (!amount) {
    return {
      ok: false,
      reason: 'invalid_amount',
      message: '原调拨金额无效，无法按此新建',
      draft: null,
    }
  }

  return {
    ok: true,
    draft: {
      fromFund: String(fromId),
      toFund: String(toId),
      amount,
    },
  }
}

export function createEmptyTransferForm(): TransferFormState {
  return {
    fromFund: '',
    toFund: '',
    amount: '',
    date: '',
    note: '',
  }
}

export function createInitialTransferForm(
  initial: TransferDraftSeed | null | undefined,
  funds: readonly FundOption[],
  fundsLoaded = true,
): TransferFormState {
  const activeFunds = getActiveFunds(funds)
  if (!initial) {
    return {
      fromFund: getDefaultFundId(activeFunds),
      toFund: '',
      amount: '',
      date: '',
      note: '',
    }
  }

  const amount = parseTransferAmount(initial.amount) ?? ''
  const rawFromId = toPositiveInt(initial.fromFund)
  const rawToId = toPositiveInt(initial.toFund)

  if (!fundsLoaded) {
    const fromFund = rawFromId !== null ? String(rawFromId) : ''
    const toFund = rawToId !== null && String(rawToId) !== fromFund ? String(rawToId) : ''
    return { fromFund, toFund, amount, date: '', note: '' }
  }

  const activeIds = new Set(activeFunds.map((f) => String(f.id)))
  const fromFund = rawFromId !== null && activeIds.has(String(rawFromId)) ? String(rawFromId) : ''
  const toFund =
    rawToId !== null && String(rawToId) !== fromFund && activeIds.has(String(rawToId))
      ? String(rawToId)
      : ''
  return { fromFund, toFund, amount, date: '', note: '' }
}

export function hasTransferDraftInput(draft: TransferFormState): boolean {
  return Boolean(draft.fromFund || draft.toFund || draft.amount || draft.date || draft.note)
}

export function applyFromFundChange(draft: TransferFormState, nextFromFund: string): TransferFormState {
  return {
    ...draft,
    fromFund: nextFromFund,
    toFund: nextFromFund !== '' && nextFromFund === draft.toFund ? '' : draft.toFund,
  }
}

export function applyToFundChange(draft: TransferFormState, nextToFund: string): TransferFormState {
  if (nextToFund !== '' && nextToFund === draft.fromFund) return draft
  return { ...draft, toFund: nextToFund }
}

/** 账户列表刷新后若已选账户被停用，仅清空停用侧并提示，绝不静默切到其他账户。 */
export function reconcileDraftWithActiveFunds(
  draft: TransferFormState,
  funds: readonly FundOption[],
): {
  draft: TransferFormState
  clearedFrom: boolean
  clearedTo: boolean
  message: string | null
} {
  const activeIds = new Set(getActiveFunds(funds).map((f) => String(f.id)))
  const clearedFrom = Boolean(draft.fromFund) && !activeIds.has(draft.fromFund)
  const clearedTo = Boolean(draft.toFund) && !activeIds.has(draft.toFund)
  if (!clearedFrom && !clearedTo) {
    return { draft, clearedFrom: false, clearedTo: false, message: null }
  }

  const nextDraft: TransferFormState = {
    ...draft,
    fromFund: clearedFrom ? '' : draft.fromFund,
    toFund: clearedTo ? '' : draft.toFund,
  }
  const message =
    clearedFrom && clearedTo
      ? '所选资金账户已停用，请重新选择'
      : clearedFrom
        ? '原调出账户已停用，请重新选择'
        : '原调入账户已停用，请重新选择'

  return { draft: nextDraft, clearedFrom, clearedTo, message }
}

export function validateMoveTransfer(
  draft: TransferFormState,
  funds: readonly FundOption[],
  today: string,
): TransferValidationResult {
  const activeFunds = getActiveFunds(funds)
  if (activeFunds.length < 2) {
    return { ok: false, code: 'insufficient_funds', error: '当前启用资金账户不足两个，无法互转' }
  }

  const activeMap = new Map<string, FundOption>(activeFunds.map((f) => [String(f.id), f]))
  if (!draft.fromFund) {
    return { ok: false, code: 'missing_from', error: '请选择调出账户' }
  }
  const from = activeMap.get(draft.fromFund)
  if (!from) {
    return { ok: false, code: 'from_inactive', error: '原调出账户已停用或不可用，请重新选择' }
  }

  if (!draft.toFund) {
    return { ok: false, code: 'missing_to', error: '请选择调入账户' }
  }
  const to = activeMap.get(draft.toFund)
  if (!to) {
    return { ok: false, code: 'to_inactive', error: '原调入账户已停用或不可用，请重新选择' }
  }

  if (from.id === to.id) {
    return { ok: false, code: 'same_fund', error: '请选两个不同的账户' }
  }

  const amount = parseTransferAmount(draft.amount)
  if (!amount) {
    return { ok: false, code: 'invalid_amount', error: '金额要大于 0' }
  }

  const dateText = draft.date.trim()
  if (dateText) {
    if (!ISO_DATE_RE.test(dateText)) {
      return { ok: false, code: 'invalid_date', error: '调拨日期格式不正确' }
    }
    if (today && dateText > today) {
      return { ok: false, code: 'invalid_date', error: '调拨日期不能晚于今天' }
    }
  }

  const data: ValidatedTransfer = {
    fromFundId: from.id,
    fromFundName: from.name,
    ...(hasBalance(from) ? { fromFundBalance: money(from.balance) } : {}),
    toFundId: to.id,
    toFundName: to.name,
    ...(hasBalance(to) ? { toFundBalance: money(to.balance) } : {}),
    amount,
    amountText: money(amount),
    date: dateText || null,
    displayDate: dateText || today,
    note: draft.note,
  }
  return { ok: true, data }
}

export function buildMoveCashPayload(
  valid: Pick<ValidatedTransfer, 'fromFundId' | 'toFundId' | 'amount' | 'date' | 'note'>,
  key: string,
): MoveCashPayload {
  const normalizedAmount = plain(valid.amount)
  return {
    key,
    type: 'move',
    date: valid.date || null,
    party: null,
    item: null,
    funds: [
      { fund: valid.fromFundId, amount: normalizedAmount },
      { fund: valid.toFundId, amount: normalizedAmount },
    ],
    discount: '0',
    allocs: [],
    auto: false,
    note: valid.note,
  }
}

/** 复用原非重复请求：同一表单实例内容不变时，重试或取消后再次确认仍复用同一个 key 与载荷对象。 */
export function createIdempotentMovePayloadCache(key: string) {
  let lastSig: string | null = null
  let lastPayload: MoveCashPayload | null = null
  return {
    getKey: () => key,
    build(valid: Pick<ValidatedTransfer, 'fromFundId' | 'toFundId' | 'amount' | 'date' | 'note'>): MoveCashPayload {
      const normalizedAmount = plain(valid.amount)
      const sig = JSON.stringify([valid.fromFundId, valid.toFundId, normalizedAmount, valid.date || null, valid.note])
      if (lastSig === sig && lastPayload) return lastPayload
      lastSig = sig
      lastPayload = buildMoveCashPayload({ ...valid, amount: normalizedAmount }, key)
      return lastPayload
    },
  }
}

export function isComposingKeyEvent(event: TransferKeyEventLike, composing = false): boolean {
  return composing || Boolean(event.isComposing) || event.keyCode === 229 || event.key === 'Process'
}

export function isTransferConfirmShortcut(event: TransferKeyEventLike): boolean {
  const primaryMod = Boolean(event.ctrlKey) !== Boolean(event.metaKey)
  if (!primaryMod || event.altKey || event.shiftKey) return false
  return event.code === 'KeyQ' || event.key === 'q' || event.key === 'Q'
}

export function resolveTransferFormShortcut(
  event: TransferKeyEventLike,
  state: TransferShortcutState,
): TransferShortcutDecision {
  if (event.defaultPrevented) return { kind: 'ignore', reason: 'default_prevented' }
  if (!state.formOpen) return { kind: 'ignore', reason: 'inactive' }
  if (isComposingKeyEvent(event, state.composing)) return { kind: 'ignore', reason: 'composing' }
  if (!isTransferConfirmShortcut(event)) return { kind: 'ignore', reason: 'unmatched' }
  if (state.confirmOpen) return { kind: 'block', reason: 'confirm_open', preventDefault: true }
  if (!state.isTopModal) return { kind: 'ignore', reason: 'inactive' }
  if (event.repeat) return { kind: 'block', reason: 'repeat', preventDefault: true }
  if (state.busy) return { kind: 'block', reason: 'busy', preventDefault: true }
  if (state.hasSubmitted) return { kind: 'block', reason: 'submitted', preventDefault: true }
  if (!state.canEdit) return { kind: 'block', reason: 'no_permission', preventDefault: true }
  if (!state.fundsReady) return { kind: 'block', reason: 'funds_not_ready', preventDefault: true }
  return { kind: 'open_confirm', preventDefault: true }
}

/** 确认对话框内拦截回车、空格与连续热键，确保不得静默划款，仅在非提交中允许 Esc 取消。 */
export function resolveConfirmDialogKey(
  event: TransferKeyEventLike,
  state: ConfirmDialogKeyState,
): ConfirmDialogKeyDecision {
  if (!state.open) return { kind: 'ignore' }
  if (isTransferConfirmShortcut(event)) return { kind: 'block', preventDefault: true }
  if (event.key === 'Enter' || event.code === 'Enter' || event.code === 'NumpadEnter') {
    return { kind: 'block', preventDefault: true }
  }
  if (event.key === ' ' || event.code === 'Space') {
    return { kind: 'block', preventDefault: true }
  }
  if ((event.key === 'Escape' || event.code === 'Escape') && state.busy) {
    return { kind: 'block', preventDefault: true }
  }
  return { kind: 'ignore' }
}

export function isTopOpenDialog(dialogEl: unknown, doc: DocumentModalLike | null | undefined): boolean {
  if (!dialogEl || !doc) return false
  if (doc.hidden === true) return false
  if (doc.visibilityState && doc.visibilityState !== 'visible') return false
  const open = doc.querySelectorAll?.('dialog[open]')
  if (!open || open.length === 0) return false
  return open[open.length - 1] === dialogEl
}

export function createSubmitGuard() {
  let inFlight = false
  let finished = false
  return {
    tryEnter() {
      if (inFlight || finished) return false
      inFlight = true
      return true
    },
    markSucceeded() {
      finished = true
      inFlight = false
    },
    markFailed() {
      inFlight = false
    },
    isLocked: () => inFlight || finished,
    hasSucceeded: () => finished,
  }
}
