export type PosHotkeyAction =
  | 'help'
  | 'fullscreen'
  | 'preferences'
  | 'refresh'
  | 'focusScan'
  | 'focusNote'
  | 'focusParty'
  | 'focusDiscount'
  | 'roundDown'
  | 'hold'
  | 'resume'
  | 'checkout'

export type PosShortcutGroup = 'window' | 'focus' | 'order'

export type PosShortcutDef = {
  action: PosHotkeyAction
  keys: string
  label: string
  group: PosShortcutGroup
  note: string
}

/**
 * 收银快捷键清单（唯一真相来源，同时供 F2 帮助弹窗与测试使用）。
 * 不绑定全局单字母键，改用 Alt + 字母防误触组合键，避免拦截扫码枪字符输入。
 */
export const POS_SHORTCUTS: readonly PosShortcutDef[] = [
  { action: 'help', keys: 'F2', label: '快捷键帮助', group: 'window', note: '打开或关闭本说明' },
  { action: 'fullscreen', keys: 'Alt + U', label: '全屏切换', group: 'window', note: '进入或退出收银独立全屏' },
  { action: 'preferences', keys: 'Alt + P', label: '本机偏好', group: 'window', note: '为本机当前企业与账号设置默认值' },
  { action: 'refresh', keys: 'Alt + R', label: '刷新资料', group: 'window', note: '更新可用资料，保留购物栏、挂单与手工选择' },
  { action: 'focusScan', keys: 'Alt + S', label: '聚焦扫码框', group: 'focus', note: '快速回到条码扫描输入框' },
  { action: 'focusParty', keys: 'Alt + K', label: '聚焦客户', group: 'focus', note: '切换散客或会员客户' },
  { action: 'focusNote', keys: 'Alt + B', label: '聚焦备注', group: 'focus', note: '填写小票备注' },
  { action: 'focusDiscount', keys: 'Alt + Y', label: '聚焦整单优惠', group: 'focus', note: '输入整单优惠金额' },
  { action: 'roundDown', keys: 'Alt + M', label: '整单抹零', group: 'order', note: '按当前可抹零金额一键抹零' },
  { action: 'hold', keys: 'Alt + G', label: '挂单', group: 'order', note: '暂存当前购物栏至本标签页' },
  { action: 'resume', keys: 'Alt + Q', label: '取单', group: 'order', note: '打开挂单列表恢复小票' },
  { action: 'checkout', keys: '空格', label: '待确认收款', group: 'order', note: '打开收款确认提示（非输入焦点时可用，可取消）' },
]

export const ALT_LETTER_ACTIONS: Readonly<Record<string, PosHotkeyAction>> = {
  u: 'fullscreen',
  p: 'preferences',
  r: 'refresh',
  s: 'focusScan',
  b: 'focusNote',
  k: 'focusParty',
  y: 'focusDiscount',
  m: 'roundDown',
  g: 'hold',
  q: 'resume',
}

export type HotkeyEventLike = {
  key: string
  code?: string
  altKey?: boolean
  ctrlKey?: boolean
  metaKey?: boolean
  shiftKey?: boolean
  repeat?: boolean
  isComposing?: boolean
  keyCode?: number
  defaultPrevented?: boolean
}

export type PosHotkeyState = {
  active: boolean
  busy: boolean
  scanning: boolean
  scanDirty: boolean
  scanBurst: boolean
  productSearchPending: boolean
  readOnly: boolean
  modalOpen: boolean
  helpOpen: boolean
  confirmOpen: boolean
  composing: boolean
  inEditable: boolean
  inIdleScanInput: boolean
  inInteractive: boolean
  canSettle: boolean
  canRoundDown: boolean
  hasLines: boolean
}

export type PosHotkeyBlockReason =
  | 'default_prevented'
  | 'inactive'
  | 'repeat'
  | 'composing'
  | 'system'
  | 'modal'
  | 'busy'
  | 'scanning'
  | 'search_pending'
  | 'editable'
  | 'interactive'
  | 'readonly'
  | 'disabled'
  | 'unmatched'

export type PosHotkeyDecision =
  | { kind: 'action'; action: PosHotkeyAction; preventDefault: true }
  | { kind: 'blur_editable'; preventDefault: false }
  | { kind: 'ignore'; reason: PosHotkeyBlockReason; preventDefault?: true }

export type ElementLike = {
  tagName?: string
  isContentEditable?: boolean
  isConnected?: boolean
  getAttribute?: (name: string) => string | null
  closest?: (selector: string) => unknown
}

export type DocumentLike = {
  hidden?: boolean
  visibilityState?: string
  querySelector?: (selector: string) => unknown
  querySelectorAll?: (selector: string) => { length: number }
}

const EDITABLE_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT'])
const EDITABLE_ROLES = new Set(['textbox', 'combobox', 'searchbox', 'spinbutton'])
const EDITABLE_SELECTOR =
  'input, textarea, select, [contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"], [role="textbox"], [role="combobox"], [role="searchbox"], [role="spinbutton"]'

const INTERACTIVE_ROLES = new Set(['button', 'link', 'checkbox', 'switch', 'radio', 'option', 'menuitem', 'tab'])
const INTERACTIVE_SELECTOR =
  'button, a[href], summary, [role="button"], [role="link"], [role="checkbox"], [role="switch"], [role="radio"], [role="option"], [role="menuitem"], [role="tab"]'

const MODAL_SELECTOR = 'dialog[open], [aria-modal="true"]'

export function isEditableTarget(target: ElementLike | null | undefined): boolean {
  if (!target) return false
  const tag = target.tagName?.toUpperCase()
  if (tag && EDITABLE_TAGS.has(tag)) return true
  if (target.isContentEditable) return true
  const ce = target.getAttribute?.('contenteditable')
  if (ce === '' || ce === 'true' || ce === 'plaintext-only') return true
  const role = target.getAttribute?.('role')
  if (role && EDITABLE_ROLES.has(role)) return true
  return Boolean(target.closest?.(EDITABLE_SELECTOR))
}

export function isInteractiveTarget(target: ElementLike | null | undefined): boolean {
  if (!target) return false
  const tag = target.tagName?.toUpperCase()
  if (tag === 'BUTTON' || tag === 'SUMMARY') return true
  if (tag === 'A' && target.getAttribute?.('href') != null) return true
  const role = target.getAttribute?.('role')
  if (role && INTERACTIVE_ROLES.has(role)) return true
  return Boolean(target.closest?.(INTERACTIVE_SELECTOR))
}

export function isComboboxExpanded(el: ElementLike | null | undefined): boolean {
  return el?.getAttribute?.('aria-expanded') === 'true'
}

export function isWorkspaceActive(
  root: ElementLike | null | undefined,
  doc: DocumentLike | null | undefined,
): boolean {
  if (!root || root.isConnected === false) return false
  if (doc?.hidden === true) return false
  if (doc?.visibilityState && doc.visibilityState !== 'visible') return false
  if (root.closest?.('[hidden]')) return false
  if (typeof globalThis.getComputedStyle === 'function' && typeof Element !== 'undefined' && root instanceof Element) {
    const style = globalThis.getComputedStyle(root)
    if (style.display === 'none' || style.visibility === 'hidden') return false
  }
  return true
}

export function hasOpenModal(doc: DocumentLike | null | undefined): boolean {
  return doc?.querySelector?.(MODAL_SELECTOR) != null
}

export function openModalCount(doc: DocumentLike | null | undefined): number {
  return doc?.querySelectorAll?.(MODAL_SELECTOR).length ?? 0
}

export type ScannerGuardOptions = {
  maxIntervalMs?: number
  minFastGaps?: number
  burstCooldownMs?: number
  enterCooldownMs?: number
}

export type ScannerGuard = {
  observe: (event: HotkeyEventLike, now: number) => void
  isBursting: (now: number) => boolean
  reset: () => void
}

/**
 * 检测 USB HID 扫码枪高速连续输入（字符间隔 <= 60ms），在突发扫码及紧随回车后短暂封锁全局快捷键，
 * 避免扫码末尾杂散空格或连续扫码期间误触发结账与改单动作。
 */
export function createScannerGuard(opts: ScannerGuardOptions = {}): ScannerGuard {
  const maxIntervalMs = opts.maxIntervalMs ?? 60
  const minFastGaps = opts.minFastGaps ?? 2
  const burstCooldownMs = opts.burstCooldownMs ?? 350
  const enterCooldownMs = opts.enterCooldownMs ?? 250

  let lastCharAt = 0
  let fastGaps = 0
  let burstUntil = 0

  return {
    observe(event, now) {
      if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return
      if (event.key === 'Enter') {
        if (fastGaps >= minFastGaps || now < burstUntil) {
          burstUntil = Math.max(burstUntil, now + enterCooldownMs)
        }
        fastGaps = 0
        lastCharAt = 0
        return
      }
      if (event.key === ' ') {
        if (now < burstUntil) burstUntil = Math.max(burstUntil, now + burstCooldownMs)
        return
      }
      if (event.key.length === 1) {
        if (lastCharAt > 0 && now - lastCharAt <= maxIntervalMs) {
          fastGaps += 1
          if (fastGaps >= minFastGaps) {
            burstUntil = Math.max(burstUntil, now + burstCooldownMs)
          }
        } else {
          fastGaps = 0
        }
        lastCharAt = now
      }
    },
    isBursting(now) {
      return now < burstUntil
    },
    reset() {
      lastCharAt = 0
      fastGaps = 0
      burstUntil = 0
    },
  }
}

function extractAltLetter(event: HotkeyEventLike): string | null {
  const codeMatch = /^Key([A-Z])$/.exec(event.code ?? '')
  if (codeMatch) return codeMatch[1].toLowerCase()
  if (/^[a-zA-Z]$/.test(event.key)) return event.key.toLowerCase()
  return null
}

function matchCandidate(event: HotkeyEventLike): PosHotkeyAction | null {
  if (event.shiftKey) return null
  if (!event.altKey) {
    if (event.code === 'F2' || event.key === 'F2') return 'help'
    if (event.code === 'Space' || event.key === ' ') return 'checkout'
    return null
  }
  const letter = extractAltLetter(event)
  return letter ? (ALT_LETTER_ACTIONS[letter] ?? null) : null
}

export function resolvePosHotkey(event: HotkeyEventLike, state: PosHotkeyState): PosHotkeyDecision {
  if (event.defaultPrevented) return { kind: 'ignore', reason: 'default_prevented' }
  if (!state.active) return { kind: 'ignore', reason: 'inactive' }
  if (event.repeat) return { kind: 'ignore', reason: 'repeat' }
  if (state.composing || event.isComposing || event.keyCode === 229 || event.key === 'Process') {
    return { kind: 'ignore', reason: 'composing' }
  }
  if (event.ctrlKey || event.metaKey) return { kind: 'ignore', reason: 'system' }

  if (
    event.key === 'Escape'
    && !event.altKey
    && !event.shiftKey
    && state.inEditable
    && !state.modalOpen
    && !state.busy
    && !state.scanning
    && !state.scanBurst
    && !state.productSearchPending
  ) {
    return { kind: 'blur_editable', preventDefault: false }
  }

  const candidate = matchCandidate(event)
  if (!candidate) return { kind: 'ignore', reason: 'unmatched' }

  const ignore = (reason: PosHotkeyBlockReason): PosHotkeyDecision => (
    event.altKey && state.inIdleScanInput && reason !== 'editable' && reason !== 'modal'
      ? { kind: 'ignore', reason, preventDefault: true }
      : { kind: 'ignore', reason }
  )

  if (state.modalOpen) {
    const canToggleHelpOff = candidate === 'help' && state.helpOpen && !state.confirmOpen
    if (!canToggleHelpOff) return ignore('modal')
  }

  if (state.busy) return ignore('busy')
  if (state.scanning || state.scanBurst || state.scanDirty) return ignore('scanning')
  if (state.productSearchPending) return ignore('search_pending')

  if (candidate === 'checkout') {
    if (state.inEditable) return ignore('editable')
    if (state.inInteractive) return ignore('interactive')
  } else if (state.inEditable && !state.inIdleScanInput) {
    return ignore('editable')
  }

  if (state.readOnly && candidate !== 'help' && candidate !== 'fullscreen') {
    return ignore('readonly')
  }

  if (candidate === 'checkout' && !state.canSettle) return ignore('disabled')
  if (candidate === 'hold' && !state.hasLines) return ignore('disabled')
  if (candidate === 'roundDown' && !state.canRoundDown) return ignore('disabled')

  return { kind: 'action', action: candidate, preventDefault: true }
}

export type ConfirmModalKeyState = {
  active: boolean
  canConfirm: boolean
  composing: boolean
}

export type ConfirmModalKeyDecision =
  | { kind: 'block' | 'confirm'; preventDefault: true }
  | { kind: 'ignore' }

/** 扫码枪也会发回车，即使焦点在支付按钮上也必须拦住默认点击。 */
export function resolveConfirmModalKey(
  event: HotkeyEventLike,
  state: ConfirmModalKeyState,
): ConfirmModalKeyDecision {
  const enter = event.key === 'Enter' || event.code === 'Enter' || event.code === 'NumpadEnter'
  if (!state.active || (!enter && event.code !== 'Space' && event.key !== ' ')) return { kind: 'ignore' }
  const explicit = enter && (!!event.ctrlKey !== !!event.metaKey) && !event.altKey && !event.shiftKey
  if (!explicit || !state.canConfirm || state.composing || event.repeat ||
      event.isComposing || event.keyCode === 229 || event.defaultPrevented) {
    return { kind: 'block', preventDefault: true }
  }
  return { kind: 'confirm', preventDefault: true }
}

export type FullscreenDocLike = {
  fullscreenEnabled?: boolean
  webkitFullscreenEnabled?: boolean
  fullscreenElement?: unknown
  webkitFullscreenElement?: unknown
  exitFullscreen?: () => Promise<void> | void
  webkitExitFullscreen?: () => Promise<void> | void
}

export type FullscreenTargetLike = {
  requestFullscreen?: () => Promise<void> | void
  webkitRequestFullscreen?: () => Promise<void> | void
}

export type FullscreenResult =
  | { ok: true; active: boolean }
  | { ok: false; active: boolean; message: string }

export function isFullscreenActive(doc: FullscreenDocLike | null | undefined): boolean {
  return Boolean(doc?.fullscreenElement ?? doc?.webkitFullscreenElement)
}

export async function exitFullscreenIfActive(doc: FullscreenDocLike | null | undefined): Promise<void> {
  if (!doc || !isFullscreenActive(doc)) return
  const exit = doc.exitFullscreen?.bind(doc) ?? doc.webkitExitFullscreen?.bind(doc)
  if (!exit) return
  try {
    await exit()
  } catch {
    // 页面卸载或切页时静默兜底
  }
}

export async function toggleFullscreen(
  doc: FullscreenDocLike | null | undefined,
  target: FullscreenTargetLike | null | undefined,
): Promise<FullscreenResult> {
  if (!doc) {
    return { ok: false, active: false, message: '当前环境不支持全屏切换' }
  }

  if (isFullscreenActive(doc)) {
    const exit = doc.exitFullscreen?.bind(doc) ?? doc.webkitExitFullscreen?.bind(doc)
    if (!exit) {
      return { ok: false, active: true, message: '当前浏览器不支持退出全屏，请按 Esc 退出' }
    }
    try {
      await exit()
      return { ok: true, active: false }
    } catch {
      return { ok: false, active: true, message: '退出全屏失败，请按 Esc 退出' }
    }
  }

  const enabled = doc.fullscreenEnabled ?? doc.webkitFullscreenEnabled
  const enter = target?.requestFullscreen?.bind(target) ?? target?.webkitRequestFullscreen?.bind(target)
  if (enabled === false || !enter) {
    return { ok: false, active: false, message: '当前浏览器不支持全屏，请使用浏览器自带全屏功能' }
  }

  try {
    await enter()
    return { ok: true, active: true }
  } catch {
    return { ok: false, active: false, message: '浏览器拒绝进入全屏，请点击“全屏”按钮或按浏览器全屏键重试' }
  }
}
