import assert from 'node:assert/strict'
import test from 'node:test'

import {
  createScannerGuard,
  exitFullscreenIfActive,
  hasOpenModal,
  isComboboxExpanded,
  isEditableTarget,
  isFullscreenActive,
  isInteractiveTarget,
  isWorkspaceActive,
  openModalCount,
  POS_SHORTCUTS,
  resolveConfirmModalKey,
  resolvePosHotkey,
  toggleFullscreen,
} from '../src/features/retail/hotkeys.ts'

function baseState(overrides = {}) {
  return {
    active: true,
    busy: false,
    scanning: false,
    scanDirty: false,
    scanBurst: false,
    productSearchPending: false,
    readOnly: false,
    modalOpen: false,
    helpOpen: false,
    confirmOpen: false,
    composing: false,
    inEditable: false,
    inIdleScanInput: false,
    inInteractive: false,
    canSettle: true,
    canRoundDown: true,
    hasLines: true,
    ...overrides,
  }
}

function key(overrides = {}) {
  return {
    key: '',
    code: '',
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    repeat: false,
    isComposing: false,
    keyCode: 0,
    defaultPrevented: false,
    ...overrides,
  }
}

test('快捷键清单覆盖全部收银动作，且不使用全局单字母键', () => {
  const actions = new Set(POS_SHORTCUTS.map((s) => s.action))
  for (const required of [
    'help', 'fullscreen', 'preferences', 'refresh', 'focusScan', 'focusNote', 'focusParty',
    'focusDiscount', 'roundDown', 'hold', 'resume', 'checkout',
  ]) {
    assert.equal(actions.has(required), true, `缺少快捷键定义: ${required}`)
  }
  const byAction = Object.fromEntries(POS_SHORTCUTS.map((s) => [s.action, s]))
  assert.equal(byAction.help.keys, 'F2')
  assert.match(byAction.fullscreen.keys, /Alt\s*\+\s*U/)
  assert.match(byAction.focusNote.keys, /Alt\s*\+\s*B/)
  assert.match(byAction.focusParty.keys, /Alt\s*\+\s*K/)
  assert.match(byAction.focusDiscount.keys, /Alt\s*\+\s*Y/)
  assert.match(byAction.roundDown.keys, /Alt\s*\+\s*M/)
  assert.match(byAction.hold.keys, /Alt\s*\+\s*G/)
  assert.match(byAction.resume.keys, /Alt\s*\+\s*Q/)
  assert.match(byAction.focusScan.keys, /Alt\s*\+\s*S/)
  assert.match(byAction.checkout.keys, /空格/)
})

test('正常映射 F2、Alt 组合键（兼容 macOS Option 特殊字符）和空格待确认收款', () => {
  const s = baseState()
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), s), { kind: 'action', action: 'help', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), s), { kind: 'action', action: 'checkout', preventDefault: true })

  // 常规 Windows / Linux Alt+字母
  const pairs = [
    ['p', 'KeyP', 'preferences'],
    ['r', 'KeyR', 'refresh'],
    ['u', 'KeyU', 'fullscreen'],
    ['s', 'KeyS', 'focusScan'],
    ['b', 'KeyB', 'focusNote'],
    ['k', 'KeyK', 'focusParty'],
    ['y', 'KeyY', 'focusDiscount'],
    ['m', 'KeyM', 'roundDown'],
    ['g', 'KeyG', 'hold'],
    ['q', 'KeyQ', 'resume'],
  ]
  for (const [k, code, action] of pairs) {
    assert.deepEqual(
      resolvePosHotkey(key({ key: k, code, altKey: true }), s),
      { kind: 'action', action, preventDefault: true },
    )
    // CapsLock 大写同样可用
    assert.deepEqual(
      resolvePosHotkey(key({ key: k.toUpperCase(), code, altKey: true }), s),
      { kind: 'action', action, preventDefault: true },
    )
  }

  // macOS Option+字母产生 Dead / 特殊字符时通过 code 正确映射
  assert.deepEqual(resolvePosHotkey(key({ key: 'Dead', code: 'KeyU', altKey: true }), s), { kind: 'action', action: 'fullscreen', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: '∫', code: 'KeyB', altKey: true }), s), { kind: 'action', action: 'focusNote', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: '˚', code: 'KeyK', altKey: true }), s), { kind: 'action', action: 'focusParty', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: '¥', code: 'KeyY', altKey: true }), s), { kind: 'action', action: 'focusDiscount', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'µ', code: 'KeyM', altKey: true }), s), { kind: 'action', action: 'roundDown', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: '©', code: 'KeyG', altKey: true }), s), { kind: 'action', action: 'hold', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'œ', code: 'KeyQ', altKey: true }), s), { kind: 'action', action: 'resume', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'ß', code: 'KeyS', altKey: true }), s), { kind: 'action', action: 'focusScan', preventDefault: true })
})

test('绝不绑定会吞扫码枪字符的全局单字母键', () => {
  const s = baseState()
  for (const ch of ['u', 'b', 'k', 'y', 'm', 'g', 'q', 's', 'U', 'B', 'K', 'Y', 'M', 'G', 'Q', 'S', '1', '/', '-']) {
    const res = resolvePosHotkey(key({ key: ch, code: /^[a-z]$/i.test(ch) ? `Key${ch.toUpperCase()}` : '' }), s)
    assert.equal(res.kind, 'ignore')
    assert.equal(res.reason, 'unmatched')
  }
})

test('防误触保护：系统快捷键、组合键修饰符、按住重复、组合输入、已拦截事件', () => {
  const s = baseState()
  // 系统快捷键（Ctrl / Meta / AltGr / Shift）
  assert.deepEqual(resolvePosHotkey(key({ key: 'c', code: 'KeyC', ctrlKey: true }), s), { kind: 'ignore', reason: 'system' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'r', code: 'KeyR', metaKey: true }), s), { kind: 'ignore', reason: 'system' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', ctrlKey: true, altKey: true }), s), { kind: 'ignore', reason: 'system' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', ctrlKey: true }), s), { kind: 'ignore', reason: 'system' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', metaKey: true }), s), { kind: 'ignore', reason: 'system' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', altKey: true }), s), { kind: 'ignore', reason: 'unmatched' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true, shiftKey: true }), s), { kind: 'ignore', reason: 'unmatched' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2', shiftKey: true }), s), { kind: 'ignore', reason: 'unmatched' })

  // 按住重复
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', repeat: true }), s), { kind: 'ignore', reason: 'repeat' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2', repeat: true }), s), { kind: 'ignore', reason: 'repeat' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true, repeat: true }), s), { kind: 'ignore', reason: 'repeat' })

  // 组合输入（IME）
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', isComposing: true }), s), { kind: 'ignore', reason: 'composing' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'Process', code: 'Space', keyCode: 229 }), s), { kind: 'ignore', reason: 'composing' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), baseState({ composing: true })), { kind: 'ignore', reason: 'composing' })

  // 子控件已处理
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space', defaultPrevented: true }), s), { kind: 'ignore', reason: 'default_prevented' })
})

test('防误触保护：焦点编辑区、空闲扫码框、按钮交互与 Esc 退出编辑焦点', () => {
  // 普通编辑区（备注/优惠/数量/单价/商品搜索/客户/仓库）：全部拦截，不吞输入
  const editing = baseState({ inEditable: true, inIdleScanInput: false })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), editing), { kind: 'ignore', reason: 'editable' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), editing), { kind: 'ignore', reason: 'editable' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true }), editing), { kind: 'ignore', reason: 'editable' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), editing), { kind: 'ignore', reason: 'editable' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'Escape', code: 'Escape' }), editing), { kind: 'blur_editable', preventDefault: false })
  // 扫码中 / 忙碌时不因 Esc 强制失焦打断输入
  assert.deepEqual(resolvePosHotkey(key({ key: 'Escape', code: 'Escape' }), baseState({ inEditable: true, scanning: true })), { kind: 'ignore', reason: 'unmatched' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'Escape', code: 'Escape' }), baseState({ inEditable: true, busy: true })), { kind: 'ignore', reason: 'unmatched' })

  // 扫码框为空且空闲时：空格仍严禁触发收款，F2 与 Alt 组合键可用
  const idleScan = baseState({ inEditable: true, inIdleScanInput: true })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), idleScan), { kind: 'ignore', reason: 'editable' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), idleScan), { kind: 'action', action: 'help', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'b', code: 'KeyB', altKey: true }), idleScan), { kind: 'action', action: 'focusNote', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'u', code: 'KeyU', altKey: true }), idleScan), { kind: 'action', action: 'fullscreen', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true }), idleScan), { kind: 'action', action: 'roundDown', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'Escape', code: 'Escape' }), idleScan), { kind: 'blur_editable', preventDefault: false })

  // 空闲扫码框内按下当前被禁用的 Alt 组合键时，拦截动作并阻止 macOS 误打特殊字符
  const idleScanNoLines = baseState({ inEditable: true, inIdleScanInput: true, hasLines: false, canRoundDown: false })
  assert.deepEqual(
    resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), idleScanNoLines),
    { kind: 'ignore', reason: 'disabled', preventDefault: true },
  )

  // 焦点在按钮/链接等交互控件上：空格交还原生点击，不误触收款；Alt 组合键与 F2 仍可用
  const onBtn = baseState({ inInteractive: true })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), onBtn), { kind: 'ignore', reason: 'interactive' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), onBtn), { kind: 'action', action: 'help', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 's', code: 'KeyS', altKey: true }), onBtn), { kind: 'action', action: 'focusScan', preventDefault: true })
})

test('防误触保护：忙碌、连续扫码、扫码框有字、商品搜索未完成、只读、模态框、切换页与禁用条件', () => {
  // 切换页 / 工作区隐藏
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), baseState({ active: false })), { kind: 'ignore', reason: 'inactive' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ active: false })), { kind: 'ignore', reason: 'inactive' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'u', code: 'KeyU', altKey: true }), baseState({ active: false })), { kind: 'ignore', reason: 'inactive' })

  // 忙碌（结账中 / 取单中）
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ busy: true })), { kind: 'ignore', reason: 'busy' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), baseState({ busy: true })), { kind: 'ignore', reason: 'busy' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'q', code: 'KeyQ', altKey: true }), baseState({ busy: true })), { kind: 'ignore', reason: 'busy' })

  // 连续扫码 / 扫码队列中 / 扫码框有未回车字符
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ scanning: true })), { kind: 'ignore', reason: 'scanning' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ scanBurst: true })), { kind: 'ignore', reason: 'scanning' })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ scanDirty: true })), { kind: 'ignore', reason: 'scanning' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), baseState({ scanning: true })), { kind: 'ignore', reason: 'scanning' })

  // 商品搜索未完成 / 价格核对未完成
  const searching = baseState({ productSearchPending: true })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), searching), { kind: 'ignore', reason: 'search_pending' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true }), searching), { kind: 'ignore', reason: 'search_pending' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), searching), { kind: 'ignore', reason: 'search_pending' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'Escape', code: 'Escape' }), baseState({ inEditable: true, productSearchPending: true })), { kind: 'ignore', reason: 'unmatched' })

  // 只读（无结账权限）：阻止一切改单/收款/挂单/取单/聚焦编辑动作，仅允许查看帮助与全屏
  const ro = baseState({ readOnly: true, canSettle: false })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'q', code: 'KeyQ', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'b', code: 'KeyB', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'k', code: 'KeyK', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'y', code: 'KeyY', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 's', code: 'KeyS', altKey: true }), ro), { kind: 'ignore', reason: 'readonly' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), ro), { kind: 'action', action: 'help', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'u', code: 'KeyU', altKey: true }), ro), { kind: 'action', action: 'fullscreen', preventDefault: true })

  // 模态框打开时：其他弹窗完全拦截；仅帮助弹窗自身允许 F2 关闭
  const otherModal = baseState({ modalOpen: true, helpOpen: false })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), otherModal), { kind: 'ignore', reason: 'modal' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), otherModal), { kind: 'ignore', reason: 'modal' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'u', code: 'KeyU', altKey: true }), otherModal), { kind: 'ignore', reason: 'modal' })

  const onlyHelp = baseState({ modalOpen: true, helpOpen: true })
  assert.deepEqual(resolvePosHotkey(key({ key: 'F2', code: 'F2' }), onlyHelp), { kind: 'action', action: 'help', preventDefault: true })
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), onlyHelp), { kind: 'ignore', reason: 'modal' })

  // 复用原有禁用条件：不可结账、无商品不可挂单、无零头不可抹零
  assert.deepEqual(resolvePosHotkey(key({ key: ' ', code: 'Space' }), baseState({ canSettle: false })), { kind: 'ignore', reason: 'disabled' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'g', code: 'KeyG', altKey: true }), baseState({ hasLines: false })), { kind: 'ignore', reason: 'disabled' })
  assert.deepEqual(resolvePosHotkey(key({ key: 'm', code: 'KeyM', altKey: true }), baseState({ canRoundDown: false })), { kind: 'ignore', reason: 'disabled' })
  // 无商品时仍可取单
  assert.deepEqual(resolvePosHotkey(key({ key: 'q', code: 'KeyQ', altKey: true }), baseState({ hasLines: false, canSettle: false })), { kind: 'action', action: 'resume', preventDefault: true })
})

test('连续扫码突发检测：高速扫码输入及紧随回车后进入冷却保护，慢速人工按键不误判', () => {
  const guard = createScannerGuard()

  // 模拟扫码枪每 15ms 输入一个字符，最后回车
  guard.observe(key({ key: '6' }), 1000)
  assert.equal(guard.isBursting(1010), false)
  guard.observe(key({ key: '9' }), 1015)
  assert.equal(guard.isBursting(1020), false)
  guard.observe(key({ key: '0' }), 1030)
  assert.equal(guard.isBursting(1035), true)
  guard.observe(key({ key: 'Enter' }), 1045)
  assert.equal(guard.isBursting(1200), true)
  assert.equal(guard.isBursting(1800), false)

  // 重置后，慢速人工按键与按住重复键均不误判为扫码突发
  guard.reset()
  guard.observe(key({ key: 'a' }), 2000)
  guard.observe(key({ key: 'b' }), 2200)
  guard.observe(key({ key: 'c' }), 2400)
  assert.equal(guard.isBursting(2410), false)

  guard.observe(key({ key: 'a', repeat: true }), 2420)
  guard.observe(key({ key: 'a', repeat: true }), 2440)
  guard.observe(key({ key: 'a', repeat: true }), 2460)
  assert.equal(guard.isBursting(2470), false)
})

test('收款弹窗拦截扫码枪末尾回车和空格，只有明确的确认组合键可以收款', () => {
  const ok = { active: true, canConfirm: true, composing: false }
  const blocked = { kind: 'block', preventDefault: true }
  const enter = { key: 'Enter', code: 'Enter' }
  for (const event of [enter, { key: ' ', code: 'Space' }, { ...enter, code: 'NumpadEnter' }]) {
    assert.deepEqual(resolveConfirmModalKey(key(event), ok), blocked)
    assert.deepEqual(resolveConfirmModalKey(key({ ...event, repeat: true }), ok), blocked)
  }
  for (const mod of [{ ctrlKey: true }, { metaKey: true }]) {
    const submit = { ...enter, ...mod }
    assert.deepEqual(resolveConfirmModalKey(key(submit), ok), { kind: 'confirm', preventDefault: true })
    for (const flag of ['isComposing', 'repeat', 'shiftKey', 'altKey', 'defaultPrevented']) {
      assert.deepEqual(resolveConfirmModalKey(key({ ...submit, [flag]: true }), ok), blocked)
    }
    for (const state of [{canConfirm: false}, {composing: true}]) {
      assert.deepEqual(resolveConfirmModalKey(key(submit), { ...ok, ...state }), blocked)
    }
    assert.equal(resolveConfirmModalKey(key(submit), { ...ok, active: false }).kind, 'ignore')
  }
})

test('DOM 目标识别、工作区隐藏切换保护与模态框检测', () => {
  assert.equal(isEditableTarget({ tagName: 'INPUT' }), true)
  assert.equal(isEditableTarget({ tagName: 'TEXTAREA' }), true)
  assert.equal(isEditableTarget({ tagName: 'SELECT' }), true)
  assert.equal(isEditableTarget({ tagName: 'DIV', isContentEditable: true }), true)
  assert.equal(isEditableTarget({ tagName: 'DIV', getAttribute: (n) => (n === 'role' ? 'combobox' : null) }), true)
  assert.equal(isEditableTarget({ tagName: 'BUTTON' }), false)
  assert.equal(isEditableTarget(null), false)

  assert.equal(isInteractiveTarget({ tagName: 'BUTTON' }), true)
  assert.equal(isInteractiveTarget({ tagName: 'A', getAttribute: (n) => (n === 'href' ? '/print/doc/1' : null) }), true)
  assert.equal(isInteractiveTarget({ tagName: 'SPAN', closest: (s) => (s.includes('button') ? { tagName: 'BUTTON' } : null) }), true)
  assert.equal(isInteractiveTarget({ tagName: 'DIV' }), false)

  // 切换页签（<div hidden={tab !== 'pos'}>）或浏览器标签页隐藏时均判为非激活
  const visibleRoot = { isConnected: true, closest: () => null }
  const hiddenTabRoot = { isConnected: true, closest: (s) => (s === '[hidden]' ? {} : null) }
  assert.equal(isWorkspaceActive(visibleRoot, { hidden: false, visibilityState: 'visible' }), true)
  assert.equal(isWorkspaceActive(hiddenTabRoot, { hidden: false, visibilityState: 'visible' }), false)
  assert.equal(isWorkspaceActive(visibleRoot, { hidden: true, visibilityState: 'hidden' }), false)
  assert.equal(isWorkspaceActive({ isConnected: false, closest: () => null }, { hidden: false, visibilityState: 'visible' }), false)

  assert.equal(hasOpenModal({ querySelector: () => ({ tagName: 'DIALOG' }) }), true)
  assert.equal(hasOpenModal({ querySelector: () => null }), false)
  assert.equal(openModalCount({ querySelectorAll: () => [{}, {}] }), 2)
  assert.equal(isComboboxExpanded({ getAttribute: (n) => (n === 'aria-expanded' ? 'true' : null) }), true)
  assert.equal(isComboboxExpanded({ getAttribute: (n) => (n === 'aria-expanded' ? 'false' : null) }), false)
})

test('全屏切换支持正常进出、浏览器不支持提示与浏览器拒绝提示', async () => {
  // 正常进入与退出
  let fsEl = null
  const target = {
    requestFullscreen: async () => { fsEl = target },
  }
  const doc = {
    fullscreenEnabled: true,
    get fullscreenElement() { return fsEl },
    exitFullscreen: async () => { fsEl = null },
  }
  assert.equal(isFullscreenActive(doc), false)
  assert.deepEqual(await toggleFullscreen(doc, target), { ok: true, active: true })
  assert.equal(isFullscreenActive(doc), true)
  assert.deepEqual(await toggleFullscreen(doc, target), { ok: true, active: false })
  assert.equal(isFullscreenActive(doc), false)

  // 浏览器不支持全屏
  const unsupportedDoc = { fullscreenEnabled: false, fullscreenElement: null }
  const unsupportedRes = await toggleFullscreen(unsupportedDoc, {})
  assert.equal(unsupportedRes.ok, false)
  assert.equal(unsupportedRes.active, false)
  assert.match(unsupportedRes.message, /不支持全屏/)

  // 浏览器拒绝进入全屏
  const deniedTarget = {
    requestFullscreen: async () => { throw new Error('Permissions check failed') },
  }
  const deniedDoc = { fullscreenEnabled: true, fullscreenElement: null }
  const deniedRes = await toggleFullscreen(deniedDoc, deniedTarget)
  assert.equal(deniedRes.ok, false)
  assert.equal(deniedRes.active, false)
  assert.match(deniedRes.message, /拒绝|全屏/)

  // 退出全屏异常
  const badExitDoc = {
    fullscreenEnabled: true,
    fullscreenElement: target,
    exitFullscreen: async () => { throw new Error('Exit failed') },
  }
  const badExitRes = await toggleFullscreen(badExitDoc, target)
  assert.equal(badExitRes.ok, false)
  assert.equal(badExitRes.active, true)
  assert.match(badExitRes.message, /退出全屏/)

  // webkit 前缀兜底与卸载/切页安全退出全屏
  let wkEl = null
  const wkTarget = { webkitRequestFullscreen: async () => { wkEl = wkTarget } }
  const wkDoc = {
    webkitFullscreenEnabled: true,
    get webkitFullscreenElement() { return wkEl },
    webkitExitFullscreen: async () => { wkEl = null },
  }
  assert.deepEqual(await toggleFullscreen(wkDoc, wkTarget), { ok: true, active: true })
  assert.equal(isFullscreenActive(wkDoc), true)
  await exitFullscreenIfActive(wkDoc)
  assert.equal(isFullscreenActive(wkDoc), false)
})
