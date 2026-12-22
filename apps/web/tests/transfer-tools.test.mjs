import assert from 'node:assert/strict'
import test from 'node:test'

import {
  applyFromFundChange,
  applyToFundChange,
  buildMoveCashPayload,
  createEmptyTransferForm,
  createIdempotentMovePayloadCache,
  createInitialTransferForm,
  createSubmitGuard,
  formatFundOptionLabel,
  getActiveFunds,
  getDefaultFundId,
  hasTransferDraftInput,
  isComposingKeyEvent,
  isTopOpenDialog,
  isTransferConfirmShortcut,
  parseTransferAmount,
  planTransferCopy,
  reconcileDraftWithActiveFunds,
  resolveConfirmDialogKey,
  resolveTransferFormShortcut,
  validateMoveTransfer,
} from '../src/features/transfer-tools/model.ts'

const funds = [
  { id: 1, name: '现金', active: true, is_default: true, balance: '1234.50' },
  { id: 2, name: '银行卡', active: true, is_default: false, balance: '5000.00' },
  { id: 3, name: '微信', active: true, is_default: false, balance: '88.10' },
  { id: 4, name: '支付宝', active: false, is_default: false, balance: '0.00' },
]

const noBalanceFunds = [
  { id: 1, name: '现金', active: true, is_default: true },
  { id: 2, name: '银行卡', active: true, is_default: false },
]

const TODAY = '2026-12-21'

test('历史带入：仅带入仍启用的两个不同账户和金额，绝不带入旧日期、单号、请求号、备注、制单人或关联信息', () => {
  const source = {
    id: 99,
    no: 'ZZ261201-001',
    date: '2026-12-01',
    status: 'done',
    from_fund: 2,
    from_fund_name: '银行卡',
    from_fund_active: true,
    to_fund: 3,
    to_fund_name: '微信',
    to_fund_active: true,
    amount: '250.50',
    effective_amount: '250.50',
    maker: 7,
    maker_name: '小王财务',
    note: '旧备注绝不能带入',
    created_at: '2026-12-01T09:15:00',
    void_at: null,
    key: 'old-request-key-12345678',
    party: 88,
    doc: 66,
    src: 55,
    allocs: [{ doc: 66, amount: '250.50' }],
    moves: [
      { id: 1, fund: 2, amount: '-250.50' },
      { id: 2, fund: 3, amount: '250.50' },
    ],
  }

  const plan = planTransferCopy(source, funds)
  assert.equal(plan.ok, true)
  assert.deepEqual(Object.keys(plan.draft).sort(), ['amount', 'fromFund', 'toFund'])
  assert.deepEqual(plan.draft, {
    fromFund: '2',
    toFund: '3',
    amount: '250.5',
  })

  // 用带入结果初始化表单：日期为空（默认今天）、备注为空，不带任何历史元数据
  const form = createInitialTransferForm(plan.draft, funds)
  assert.deepEqual(form, {
    fromFund: '2',
    toFund: '3',
    amount: '250.5',
    date: '',
    note: '',
  })
  assert.equal(hasTransferDraftInput(form), true)

  // 已作废历史记录若两边账户仍启用，按原金额带入且绝不带入作废状态与冲回信息
  const voidSource = {
    ...source,
    status: 'void',
    effective_amount: '0.00',
    void_at: '2026-12-02T10:00:00',
  }
  const voidPlan = planTransferCopy(voidSource, funds)
  assert.equal(voidPlan.ok, true)
  assert.deepEqual(voidPlan.draft, {
    fromFund: '2',
    toFund: '3',
    amount: '250.5',
  })

  // 生成提交载荷使用全新请求号，绝不携带旧单号、旧日期、旧备注、旧请求号或关联字段
  const checked = validateMoveTransfer(form, funds, TODAY)
  assert.equal(checked.ok, true)
  const payload = buildMoveCashPayload(checked.data, 'fresh-key-87654321')
  assert.deepEqual(payload, {
    key: 'fresh-key-87654321',
    type: 'move',
    date: null,
    party: null,
    item: null,
    funds: [
      { fund: 2, amount: '250.5' },
      { fund: 3, amount: '250.5' },
    ],
    discount: '0',
    allocs: [],
    auto: false,
    note: '',
  })
  assert.equal('no' in payload, false)
  assert.equal('maker' in payload, false)
  assert.equal('src' in payload, false)
  assert.equal('moves' in payload, false)
})

test('历史带入拒绝路径：账户停用、角色不可见、同账户、可用账户不足、金额无效均被拦截', () => {
  const base = {
    from_fund: 1,
    from_fund_name: '现金',
    from_fund_active: true,
    to_fund: 2,
    to_fund_name: '银行卡',
    to_fund_active: true,
    amount: '100.00',
  }

  // 1) 调出账户已停用（live /funds 或详情任一标记停用均拒绝）
  const fromOffLive = planTransferCopy({ ...base, from_fund: 4, from_fund_name: '支付宝' }, funds)
  assert.equal(fromOffLive.ok, false)
  assert.equal(fromOffLive.reason, 'from_inactive')
  assert.equal(fromOffLive.draft, null)
  assert.match(fromOffLive.message, /调出账户.*支付宝.*停用/)

  const fromOffDetail = planTransferCopy({ ...base, from_fund_active: false }, funds)
  assert.equal(fromOffDetail.ok, false)
  assert.equal(fromOffDetail.reason, 'from_inactive')

  // 2) 调入账户已停用
  const toOff = planTransferCopy({ ...base, to_fund: 4, to_fund_name: '支付宝', to_fund_active: false }, funds)
  assert.equal(toOff.ok, false)
  assert.equal(toOff.reason, 'to_inactive')
  assert.equal(toOff.draft, null)
  assert.match(toOff.message, /调入账户.*支付宝.*停用/)

  // 3) 两边账户均已停用
  const bothOff = planTransferCopy(
    { ...base, from_fund: 4, from_fund_active: false, to_fund: 99, to_fund_active: false },
    funds,
  )
  assert.equal(bothOff.ok, false)
  assert.equal(bothOff.reason, 'both_inactive')

  // 4) 当前角色无权访问其中一侧账户（不在当前 /funds 返回列表中）
  const restricted = planTransferCopy(base, [funds[0], funds[2]])
  assert.equal(restricted.ok, false)
  assert.equal(restricted.reason, 'to_inactive')

  // 5) 调出与调入为同一账户
  const sameFund = planTransferCopy({ ...base, to_fund: 1, to_fund_name: '现金' }, funds)
  assert.equal(sameFund.ok, false)
  assert.equal(sameFund.reason, 'same_fund')

  // 6) 启用账户不足两个
  const oneFund = planTransferCopy(base, [funds[0], funds[3]])
  assert.equal(oneFund.ok, false)

  // 7) 金额非法（0、负数、空、超两位小数、非数字）
  for (const badAmt of ['', '0', '0.00', '-10', '10.123', '10.', 'abc', null, undefined]) {
    const bad = planTransferCopy({ ...base, amount: badAmt }, funds)
    assert.equal(bad.ok, false, `amount=${String(badAmt)}`)
    assert.equal(bad.reason, 'invalid_amount')
    assert.equal(bad.draft, null)
  }

  // 8) 缺少来源记录
  assert.equal(planTransferCopy(null, funds).reason, 'missing_source')
  assert.equal(parseTransferAmount('999999999999.99'), '999999999999.99')
  assert.equal(parseTransferAmount('1000000000000.00'), null)
})

test('余额、默认账户与角色可见性：无余额字段时绝不编造余额', () => {
  assert.deepEqual(
    getActiveFunds(funds).map((f) => f.id),
    [1, 2, 3],
  )
  assert.equal(getDefaultFundId(getActiveFunds(funds)), '1')
  assert.equal(formatFundOptionLabel(funds[0]), '现金（1,234.50）')
  assert.equal(formatFundOptionLabel(noBalanceFunds[0]), '现金')

  const form = { fromFund: '1', toFund: '2', amount: '50', date: '', note: '' }
  const withBal = validateMoveTransfer(form, funds, TODAY)
  assert.equal(withBal.ok, true)
  assert.equal(withBal.data.fromFundBalance, '1,234.50')
  assert.equal(withBal.data.toFundBalance, '5,000.00')

  const withoutBal = validateMoveTransfer(form, noBalanceFunds, TODAY)
  assert.equal(withoutBal.ok, true)
  assert.equal('fromFundBalance' in withoutBal.data, false)
  assert.equal('toFundBalance' in withoutBal.data, false)
})

test('清空输入、同账户联动与编辑期间账户停用保护（不静默替换账户）', () => {
  const empty = createEmptyTransferForm()
  assert.deepEqual(empty, { fromFund: '', toFund: '', amount: '', date: '', note: '' })
  assert.equal(hasTransferDraftInput(empty), false)

  // 新建无带入时默认选中默认账户，清空后所有输入归空
  const fresh = createInitialTransferForm(null, funds)
  assert.equal(fresh.fromFund, '1')
  assert.equal(fresh.toFund, '')
  assert.equal(hasTransferDraftInput(fresh), true)

  // 切换调出账户为当前调入账户时，自动清空调入账户避免同账户幽灵态
  const pair = { fromFund: '1', toFund: '2', amount: '80', date: '2026-12-20', note: '测试' }
  const switched = applyFromFundChange(pair, '2')
  assert.equal(switched.fromFund, '2')
  assert.equal(switched.toFund, '')

  // 调入账户不允许设为与调出账户相同
  assert.equal(applyToFundChange(pair, '1').toFund, '2')
  assert.equal(applyToFundChange(pair, '3').toFund, '3')

  // 编辑期间账户被后台停用：仅清空停用侧并提示，绝不静默切回默认账户
  const afterToDisabled = reconcileDraftWithActiveFunds(pair, [funds[0], funds[2], { ...funds[1], active: false }])
  assert.equal(afterToDisabled.clearedFrom, false)
  assert.equal(afterToDisabled.clearedTo, true)
  assert.equal(afterToDisabled.draft.fromFund, '1')
  assert.equal(afterToDisabled.draft.toFund, '')
  assert.match(afterToDisabled.message, /调入账户已停用/)

  const afterFromDisabled = reconcileDraftWithActiveFunds(pair, [{ ...funds[0], active: false }, funds[1], funds[2]])
  assert.equal(afterFromDisabled.clearedFrom, true)
  assert.equal(afterFromDisabled.clearedTo, false)
  assert.equal(afterFromDisabled.draft.fromFund, '')
  assert.equal(afterFromDisabled.draft.toFund, '2')
  assert.match(afterFromDisabled.message, /调出账户已停用/)

  const afterBothDisabled = reconcileDraftWithActiveFunds(pair, [funds[2]])
  assert.equal(afterBothDisabled.clearedFrom, true)
  assert.equal(afterBothDisabled.clearedTo, true)
  assert.equal(afterBothDisabled.draft.fromFund, '')
  assert.equal(afterBothDisabled.draft.toFund, '')
  assert.match(afterBothDisabled.message, /所选资金账户已停用/)

  const stillActive = reconcileDraftWithActiveFunds(pair, funds)
  assert.equal(stillActive.clearedFrom, false)
  assert.equal(stillActive.clearedTo, false)
  assert.equal(stillActive.message, null)

  // 带入初始化：账户列表尚未返回时先保留白名单字段，返回后若发现停用则清空停用侧；列表已返回时直接过滤停用或同账户
  const pendingSeed = createInitialTransferForm({ fromFund: '1', toFund: '4', amount: '66.50' }, [], false)
  assert.deepEqual(pendingSeed, { fromFund: '1', toFund: '4', amount: '66.5', date: '', note: '' })
  const afterLoad = reconcileDraftWithActiveFunds(pendingSeed, funds)
  assert.equal(afterLoad.clearedTo, true)
  assert.equal(afterLoad.draft.fromFund, '1')
  assert.equal(afterLoad.draft.toFund, '')

  const loadedInvalidSeed = createInitialTransferForm({ fromFund: '4', toFund: '2', amount: '66.50' }, funds, true)
  assert.deepEqual(loadedInvalidSeed, { fromFund: '', toFund: '2', amount: '66.5', date: '', note: '' })
  const loadedSameSeed = createInitialTransferForm({ fromFund: '2', toFund: '2', amount: '66.50' }, funds, true)
  assert.deepEqual(loadedSameSeed, { fromFund: '2', toFund: '', amount: '66.5', date: '', note: '' })
})

test('表单校验：核对账户、金额、未来日期和展示字段', () => {
  const valid = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '1234.5', date: '', note: '门店存现' },
    funds,
    TODAY,
  )
  assert.equal(valid.ok, true)
  assert.equal(valid.data.fromFundName, '现金')
  assert.equal(valid.data.toFundName, '银行卡')
  assert.equal(valid.data.amount, '1234.5')
  assert.equal(valid.data.amountText, '1,234.50')
  assert.equal(valid.data.date, null)
  assert.equal(valid.data.displayDate, TODAY)
  assert.equal(valid.data.note, '门店存现')

  // 过去日期允许，未来日期拒绝
  const past = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '10', date: '2026-12-20', note: '' },
    funds,
    TODAY,
  )
  assert.equal(past.ok, true)
  assert.equal(past.data.date, '2026-12-20')

  const future = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '10', date: '2026-12-22', note: '' },
    funds,
    TODAY,
  )
  assert.equal(future.ok, false)
  assert.equal(future.code, 'invalid_date')

  // 缺项、停用、同账户、非法金额逐一拒绝
  assert.equal(validateMoveTransfer({ fromFund: '', toFund: '2', amount: '10', date: '', note: '' }, funds, TODAY).code, 'missing_from')
  assert.equal(validateMoveTransfer({ fromFund: '4', toFund: '2', amount: '10', date: '', note: '' }, funds, TODAY).code, 'from_inactive')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '', amount: '10', date: '', note: '' }, funds, TODAY).code, 'missing_to')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '4', amount: '10', date: '', note: '' }, funds, TODAY).code, 'to_inactive')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '1', amount: '10', date: '', note: '' }, funds, TODAY).code, 'same_fund')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '2', amount: '0', date: '', note: '' }, funds, TODAY).code, 'invalid_amount')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '2', amount: '10.', date: '', note: '' }, funds, TODAY).code, 'invalid_amount')
  assert.equal(validateMoveTransfer({ fromFund: '1', toFund: '2', amount: '10', date: '', note: '' }, [funds[0]], TODAY).code, 'insufficient_funds')
})

test('Ctrl/⌘+Q 仅在互转表单顶层进入确认对话框，拦截组合输入、连发、提交中、禁用与非顶层', () => {
  const ctrlQ = { key: 'q', code: 'KeyQ', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, repeat: false, isComposing: false }
  const cmdQ = { key: 'Q', code: 'KeyQ', ctrlKey: false, metaKey: true, altKey: false, shiftKey: false, repeat: false, isComposing: false }
  const ready = {
    formOpen: true,
    isTopModal: true,
    confirmOpen: false,
    canEdit: true,
    fundsReady: true,
    busy: false,
    hasSubmitted: false,
    composing: false,
  }

  assert.equal(isTransferConfirmShortcut(ctrlQ), true)
  assert.equal(isTransferConfirmShortcut(cmdQ), true)
  assert.equal(isTransferConfirmShortcut({ ...ctrlQ, metaKey: true }), false)
  assert.equal(isTransferConfirmShortcut({ ...ctrlQ, shiftKey: true }), false)
  assert.equal(isTransferConfirmShortcut({ ...ctrlQ, altKey: true }), false)
  assert.equal(isTransferConfirmShortcut({ key: 'q', ctrlKey: false, metaKey: false }), false)

  assert.deepEqual(resolveTransferFormShortcut(ctrlQ, ready), { kind: 'open_confirm', preventDefault: true })
  assert.deepEqual(resolveTransferFormShortcut(cmdQ, ready), { kind: 'open_confirm', preventDefault: true })

  // 确认框已打开时连续热键必须被拦截，绝不静默划款或重复弹窗
  assert.deepEqual(resolveTransferFormShortcut(ctrlQ, { ...ready, confirmOpen: true, isTopModal: false }), {
    kind: 'block',
    reason: 'confirm_open',
    preventDefault: true,
  })
  assert.deepEqual(resolveTransferFormShortcut(cmdQ, { ...ready, confirmOpen: true }), {
    kind: 'block',
    reason: 'confirm_open',
    preventDefault: true,
  })

  // 长按连发 repeat、提交中、已提交、无权限、账户未就绪均拦截
  assert.equal(resolveTransferFormShortcut({ ...ctrlQ, repeat: true }, ready).kind, 'block')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, busy: true }).reason, 'busy')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, hasSubmitted: true }).reason, 'submitted')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, canEdit: false }).reason, 'no_permission')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, fundsReady: false }).reason, 'funds_not_ready')

  // 组合输入法（IME）、表单未开、非顶层弹窗、已 preventDefault 均忽略
  assert.equal(isComposingKeyEvent({ key: 'q', isComposing: true }), true)
  assert.equal(isComposingKeyEvent({ key: 'q', keyCode: 229 }), true)
  assert.equal(isComposingKeyEvent({ key: 'Process' }), true)
  assert.equal(resolveTransferFormShortcut({ ...ctrlQ, isComposing: true }, ready).reason, 'composing')
  assert.equal(resolveTransferFormShortcut({ ...ctrlQ, keyCode: 229 }, ready).reason, 'composing')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, composing: true }).reason, 'composing')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, formOpen: false }).reason, 'inactive')
  assert.equal(resolveTransferFormShortcut(ctrlQ, { ...ready, isTopModal: false }).reason, 'inactive')
  assert.equal(resolveTransferFormShortcut({ ...ctrlQ, defaultPrevented: true }, ready).reason, 'default_prevented')
})

test('确认对话框内：回车、空格和连续 Ctrl/⌘+Q 均不得静默划款，仅非提交态允许 Esc 取消', () => {
  const openIdle = { open: true, busy: false }
  const openBusy = { open: true, busy: true }

  for (const ev of [
    { key: 'Enter', code: 'Enter' },
    { key: 'Enter', code: 'NumpadEnter' },
    { key: ' ', code: 'Space' },
    { key: 'q', code: 'KeyQ', ctrlKey: true },
    { key: 'q', code: 'KeyQ', metaKey: true },
    { key: 'q', code: 'KeyQ', ctrlKey: true, repeat: true },
  ]) {
    assert.deepEqual(resolveConfirmDialogKey(ev, openIdle), { kind: 'block', preventDefault: true })
    assert.deepEqual(resolveConfirmDialogKey(ev, openBusy), { kind: 'block', preventDefault: true })
  }

  // 非提交态允许 Esc 取消；提交中阻断 Esc 防止中途关窗
  assert.deepEqual(resolveConfirmDialogKey({ key: 'Escape', code: 'Escape' }, openIdle), { kind: 'ignore' })
  assert.deepEqual(resolveConfirmDialogKey({ key: 'Escape', code: 'Escape' }, openBusy), { kind: 'block', preventDefault: true })
  assert.deepEqual(resolveConfirmDialogKey({ key: 'Tab', code: 'Tab' }, openIdle), { kind: 'ignore' })
  assert.deepEqual(resolveConfirmDialogKey({ key: 'Enter', code: 'Enter' }, { open: false, busy: false }), { kind: 'ignore' })
})

test('顶层弹窗检测：页面隐藏或上层有其他弹窗时返回 false', () => {
  const d1 = { id: 'form' }
  const d2 = { id: 'ask' }
  assert.equal(isTopOpenDialog(d1, { hidden: false, visibilityState: 'visible', querySelectorAll: () => [d1] }), true)
  assert.equal(isTopOpenDialog(d1, { hidden: false, visibilityState: 'visible', querySelectorAll: () => [d1, d2] }), false)
  assert.equal(isTopOpenDialog(d2, { hidden: false, visibilityState: 'visible', querySelectorAll: () => [d1, d2] }), true)
  assert.equal(isTopOpenDialog(d1, { hidden: true, visibilityState: 'hidden', querySelectorAll: () => [d1] }), false)
  assert.equal(isTopOpenDialog(d1, { hidden: false, visibilityState: 'visible', querySelectorAll: () => [] }), false)
  assert.equal(isTopOpenDialog(null, { hidden: false, querySelectorAll: () => [d1] }), false)
})

test('重复点击防护与非重复请求复用：失败重试或取消后再次确认复用原请求号与载荷', () => {
  const guard = createSubmitGuard()
  assert.equal(guard.tryEnter(), true)
  assert.equal(guard.isLocked(), true)
  // 并发/连点被拒绝
  assert.equal(guard.tryEnter(), false)
  // 失败后解锁允许重试
  guard.markFailed()
  assert.equal(guard.isLocked(), false)
  assert.equal(guard.hasSucceeded(), false)
  assert.equal(guard.tryEnter(), true)
  // 成功后永久锁死
  guard.markSucceeded()
  assert.equal(guard.hasSucceeded(), true)
  assert.equal(guard.isLocked(), true)
  assert.equal(guard.tryEnter(), false)

  // 同表单实例重试（网络失败后再点确认，或取消确认后再次 Ctrl+Q -> 点确定）复用完全相同的 key 与载荷
  const cache = createIdempotentMovePayloadCache('idem-key-11112222')
  const checked = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '300.00', date: '', note: '日常调拨' },
    funds,
    TODAY,
  )
  assert.equal(checked.ok, true)
  const firstBody = cache.build(checked.data)
  const retryBody = cache.build(checked.data)
  assert.strictEqual(retryBody, firstBody)
  assert.equal(retryBody.key, 'idem-key-11112222')
  assert.deepEqual(retryBody.funds, [
    { fund: 1, amount: '300' },
    { fund: 2, amount: '300' },
  ])

  // 金额改写等价形式 '300' 与 '300.00' 视为同一载荷
  const sameNormalized = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '300', date: '', note: '日常调拨' },
    funds,
    TODAY,
  )
  assert.equal(sameNormalized.ok, true)
  assert.strictEqual(cache.build(sameNormalized.data), firstBody)

  // 修改金额后生成新载荷，仍带同一表单实例的 key 交由后端防错重复核对
  const edited = validateMoveTransfer(
    { fromFund: '1', toFund: '2', amount: '301', date: '', note: '日常调拨' },
    funds,
    TODAY,
  )
  assert.equal(edited.ok, true)
  const editedBody = cache.build(edited.data)
  assert.notStrictEqual(editedBody, firstBody)
  assert.equal(editedBody.key, 'idem-key-11112222')
  assert.equal(editedBody.funds[0].amount, '301')
})
