import assert from 'node:assert/strict'
import test from 'node:test'

import {
  applyCandidateStep,
  applyCandidateToReturnState,
  applyFillAllToReturnState,
  applyManualQtyToReturnState,
  applyScanSequence,
  applyScanToReturnState,
  applyStepQtyToReturnState,
  formatAmbiguityTitle,
  formatScanMessage,
  getReturnGuard,
  isBaseUnitLine,
  isReturnPreviewShortcut,
  normalizeScanCode,
  resolveReturnScan,
  selectedReturnLines,
  shouldTriggerPreviewShortcut,
} from '../src/features/retail/return-scan.ts'

const makeLine = (overrides = {}) => ({
  n: 1,
  product: 101,
  name: '农夫山泉',
  spec: '550ml',
  code: '00007',
  barcode: '0069011111111',
  unit: '瓶',
  base_unit: '瓶',
  factor: '1.000000',
  qty: '3.000000',
  base: '3.000000',
  done: '0.000000',
  price: '2.5000',
  rate: '100.0000',
  gift: false,
  note: '',
  ...overrides,
})

const makeKeyGen = (prefix = 'k') => {
  let seq = 0
  return () => `${prefix}-${++seq}`
}

const makeDoc = (lines, overrides = {}) => ({
  id: 501,
  type: 'sale',
  ticket_kind: 'sale',
  status: 'done',
  closed: false,
  can: { retail_return: true },
  lines,
  ...overrides,
})

test('只匹配原单行上可见的基本单位条码或原商品编号，严格保持前导零并过滤无关字段', () => {
  const lines = [
    makeLine({ n: 1, product: 1, name: '矿泉水A', code: '00007', barcode: '0069012345678', base: '2', done: '0' }),
    makeLine({ n: 2, product: 2, name: '矿泉水B', code: '0007', barcode: '69012345678', base: '2', done: '0' }),
    makeLine({ n: 3, product: 3, name: '无条码商品', code: '00123', barcode: '', base: '2', done: '0' }),
  ]

  assert.equal(normalizeScanCode('  00007\r\n '), '00007')
  assert.equal(normalizeScanCode('   '), '')

  // 空白输入不匹配空条码行
  assert.deepEqual(resolveReturnScan(lines, {}, '   '), { kind: 'empty' })

  // 前导零精确区分条码
  const hitA = resolveReturnScan(lines, {}, '0069012345678\r\n')
  assert.equal(hitA.kind, 'increment')
  assert.equal(hitA.code, '0069012345678')
  assert.equal(hitA.line.n, 1)
  assert.equal(hitA.qtys[1], '1')
  assert.equal(hitA.qtys[2], undefined)

  const hitB = resolveReturnScan(lines, hitA.qtys, '69012345678')
  assert.equal(hitB.kind, 'increment')
  assert.equal(hitB.line.n, 2)
  assert.equal(hitB.qtys[1], '1')
  assert.equal(hitB.qtys[2], '1')

  // 前导零精确区分商品编号
  const hitCodeA = resolveReturnScan(lines, {}, '00007')
  assert.equal(hitCodeA.kind, 'increment')
  assert.equal(hitCodeA.line.n, 1)

  const hitCodeB = resolveReturnScan(lines, {}, '0007')
  assert.equal(hitCodeB.kind, 'increment')
  assert.equal(hitCodeB.line.n, 2)

  const hitCodeNoBarcode = resolveReturnScan(lines, {}, '00123')
  assert.equal(hitCodeNoBarcode.kind, 'increment')
  assert.equal(hitCodeNoBarcode.line.n, 3)

  // 同一行商品编号与条码相同时只匹配一次，不误判为多行歧义
  const sameLineBoth = [makeLine({ n: 1, code: '00088', barcode: '00088', base: '2', done: '0' })]
  const hitSameLineBoth = resolveReturnScan(sameLineBoth, {}, '00088')
  assert.equal(hitSameLineBoth.kind, 'increment')
  assert.equal(hitSameLineBoth.line.n, 1)

  // 去前导零、商品名称、规格、备注、辅助单位条码、不在原单中的条码均不匹配
  for (const bad of ['7', '123', '矿泉水A', '550ml', '069012345678', '6909999999999', '1']) {
    const res = resolveReturnScan(lines, {}, bad)
    assert.equal(res.kind, 'not_found', `不应匹配 ${bad}`)
    assert.equal(res.code, bad)
  }
  assert.match(formatScanMessage(resolveReturnScan(lines, {}, '00009')), /00009/)
})

test('限制原单剩余可退数量，已退完和超量均被拦截且不修改已填数量', () => {
  const lines = [
    makeLine({ n: 1, name: '绿茶', code: '00201', barcode: '0690222222222', base: '5.000000', done: '3.000000' }),
    makeLine({ n: 2, name: '红茶', code: '00202', barcode: '0690333333333', base: '2.000000', done: '2.000000' }),
    makeLine({ n: 3, name: '散装果仁', code: '00203', barcode: '0690444444444', unit: '斤', base_unit: '斤', base: '2.500000', done: '0.000000' }),
  ]

  // 已在原单退完的行直接提示已退完
  const exhausted = resolveReturnScan(lines, {}, '0690333333333')
  assert.equal(exhausted.kind, 'exhausted')
  assert.equal(exhausted.lines.length, 1)

  // 原单剩 2 瓶，连续扫 3 次：第 1、2 次递增，第 3 次被拦截不超量
  const nextKey = makeKeyGen('lim')
  const seq = applyScanSequence(
    lines,
    { qtys: {}, preview: { paid: '5.00' }, key: 'init' },
    ['0690222222222', '00201', '0690222222222'],
    nextKey,
  )
  assert.deepEqual(
    seq.results.map((r) => r.kind),
    ['increment', 'increment', 'over_limit'],
  )
  assert.equal(seq.state.qtys[1], '2')

  // 小数可退数量：剩 0.5 斤不足 1 斤时不静默截断或超量，需手动填写
  const frac1 = resolveReturnScan(lines, { 3: '0.5' }, '0690444444444')
  assert.equal(frac1.kind, 'increment')
  assert.equal(frac1.nextQty, '1.5')
  const frac2 = resolveReturnScan(lines, frac1.qtys, '0690444444444')
  assert.equal(frac2.kind, 'increment')
  assert.equal(frac2.nextQty, '2.5')
  const frac3 = resolveReturnScan(lines, frac2.qtys, '0690444444444')
  assert.equal(frac3.kind, 'over_limit')

  const fracHalfLeft = resolveReturnScan(lines, { 3: '2' }, '0690444444444')
  assert.equal(fracHalfLeft.kind, 'over_limit')
  assert.equal(fracHalfLeft.remaining, '0.5')
  assert.match(formatScanMessage(fracHalfLeft), /0\.5/)
})

test('多行同码、非基本单位或含赠品歧义时明确展示可退行，由用户选择且不猜测换算', () => {
  // 1) 多行同码（不同单价/套餐分摊行）
  const multiLines = [
    makeLine({ n: 1, name: '农夫山泉', code: '00001', barcode: '0690111111111', base: '2', done: '0', price: '2.50' }),
    makeLine({ n: 2, name: '农夫山泉', code: '00001', barcode: '0690111111111', base: '1', done: '0', price: '2.00', note: '饮料套餐' }),
  ]
  const resMulti = resolveReturnScan(multiLines, {}, '0690111111111')
  assert.equal(resMulti.kind, 'ambiguous')
  assert.deepEqual(resMulti.reasons, ['multi_line'])
  assert.deepEqual(resMulti.candidates.map((c) => c.line.n), [1, 2])
  assert.equal(resMulti.candidates[0].canStepOne, true)
  assert.equal(resMulti.candidates[1].canStepOne, true)

  // 用户显式选择第 2 行，仅第 2 行 +1，原预览失效且幂等键重置
  const nextKey = makeKeyGen('pick')
  const initState = { qtys: {}, preview: { paid: '2.50', points: '-1' }, key: 'old-key' }
  const picked = applyCandidateToReturnState(multiLines, initState, 2, nextKey)
  assert.equal(picked.changed, true)
  assert.equal(picked.result.ok, true)
  assert.equal(picked.state.qtys[1], undefined)
  assert.equal(picked.state.qtys[2], '1')
  assert.equal(picked.state.preview, null)
  assert.equal(picked.state.key, 'pick-1')

  // 第 2 行已选满后再选第 2 行被拒绝，状态不变
  const pickedAgain = applyCandidateToReturnState(multiLines, { ...picked.state, preview: { paid: '2.00' } }, 2, nextKey)
  assert.equal(pickedAgain.changed, false)
  assert.equal(pickedAgain.result.ok, false)
  assert.equal(pickedAgain.result.reason, 'over_limit')
  assert.equal(pickedAgain.state.key, 'pick-1')
  assert.deepEqual(pickedAgain.state.preview, { paid: '2.00' })

  // 2) 非基本单位（单行箱装）：扫码展示可退行，不自动加 1 箱也不换算成 1/12 箱
  const boxLines = [
    makeLine({
      n: 1,
      name: '农夫山泉',
      code: '00001',
      barcode: '0690111111111',
      unit: '箱',
      base_unit: '瓶',
      factor: '12.000000',
      qty: '2.000000',
      base: '24.000000',
      done: '0.000000',
      price: '28.0000',
    }),
  ]
  assert.equal(isBaseUnitLine(boxLines[0]), false)
  const resBox = resolveReturnScan(boxLines, {}, '0690111111111')
  assert.equal(resBox.kind, 'ambiguous')
  assert.deepEqual(resBox.reasons, ['non_base_unit'])
  assert.equal(resBox.candidates.length, 1)
  assert.equal(resBox.candidates[0].isBaseUnit, false)
  assert.equal(resBox.candidates[0].canStepOne, false)
  assert.equal(resBox.candidates[0].max, '2')
  assert.match(formatAmbiguityTitle(resBox), /非基本单位/)

  // 即使按商品编号扫非基本单位行，也不猜测换算
  const resBoxCode = resolveReturnScan(boxLines, {}, '00001')
  assert.equal(resBoxCode.kind, 'ambiguous')
  assert.deepEqual(resBoxCode.reasons, ['non_base_unit'])

  // 对非基本单位调用自动 +1 步进被明确拒绝
  const refuseBoxStep = applyCandidateStep(boxLines, {}, 1)
  assert.equal(refuseBoxStep.ok, false)
  assert.equal(refuseBoxStep.reason, 'non_base_unit')

  // 单位倍数虽为 1 但单位名不同于基本单位也按非基本单位处理
  const oddUnitLine = makeLine({ n: 1, unit: '袋', base_unit: '瓶', factor: '1.000000' })
  assert.equal(isBaseUnitLine(oddUnitLine), false)
  assert.equal(resolveReturnScan([oddUnitLine], {}, '00007').kind, 'ambiguous')

  // 3) 含赠品歧义：普通行 + 赠品行
  const giftPair = [
    makeLine({ n: 1, name: '可乐', code: '00008', barcode: '0690888888888', base: '2', done: '0', price: '3.00', gift: false }),
    makeLine({ n: 2, name: '可乐', code: '00008', barcode: '0690888888888', base: '1', done: '0', price: '0.00', gift: true }),
  ]
  const resGiftPair = resolveReturnScan(giftPair, {}, '0690888888888')
  assert.equal(resGiftPair.kind, 'ambiguous')
  assert.deepEqual(resGiftPair.reasons, ['multi_line', 'gift'])
  assert.equal(resGiftPair.candidates[0].isGift, false)
  assert.equal(resGiftPair.candidates[1].isGift, true)

  // 普通行已退完，仅剩赠品行可退时仍明确提示赠品歧义，不静默退赠品
  const onlyGiftLeft = [
    makeLine({ n: 1, name: '可乐', code: '00008', barcode: '0690888888888', base: '2', done: '2', price: '3.00', gift: false }),
    makeLine({ n: 2, name: '可乐', code: '00008', barcode: '0690888888888', base: '1', done: '0', price: '0.00', gift: true }),
  ]
  const resOnlyGift = resolveReturnScan(onlyGiftLeft, {}, '0690888888888')
  assert.equal(resOnlyGift.kind, 'ambiguous')
  assert.deepEqual(resOnlyGift.reasons, ['gift'])
  assert.deepEqual(resOnlyGift.candidates.map((c) => c.line.n), [2])
  // 用户显式确认选该赠品行后才写入数量
  const pickGift = applyCandidateStep(onlyGiftLeft, {}, 2)
  assert.equal(pickGift.ok, true)
  assert.equal(pickGift.qtys[2], '1')

  // 4) 不同商品一行的条码恰好等于另一行的商品编号 -> 歧义，由用户选择
  const crossMatch = [
    makeLine({ n: 1, product: 10, name: '商品甲', code: 'A001', barcode: '00055', base: '2', done: '0' }),
    makeLine({ n: 2, product: 20, name: '商品乙', code: '00055', barcode: '', base: '2', done: '0' }),
  ]
  const resCross = resolveReturnScan(crossMatch, {}, '00055')
  assert.equal(resCross.kind, 'ambiguous')
  assert.deepEqual(resCross.reasons, ['multi_line'])
  assert.equal(resCross.candidates[0].matchedBy, 'barcode')
  assert.equal(resCross.candidates[1].matchedBy, 'code')

  // 5) 赠品行已在原单退完，仅剩唯一基本单位正常行可退 -> 无歧义可直接累加
  const giftAlreadyDone = [
    makeLine({ n: 1, name: '可乐', code: '00008', barcode: '0690888888888', base: '2', done: '0', price: '3.00', gift: false }),
    makeLine({ n: 2, name: '可乐', code: '00008', barcode: '0690888888888', base: '1', done: '1', price: '0.00', gift: true }),
  ]
  const resClear = resolveReturnScan(giftAlreadyDone, {}, '0690888888888')
  assert.equal(resClear.kind, 'increment')
  assert.equal(resClear.line.n, 1)
  assert.equal(resClear.nextQty, '1')

  // 6) 混合基本单位行 + 非基本单位行同码：明确列出两行，仅基本单位行允许 +1，非基本单位行拒绝自动换算
  const mixedUnits = [
    makeLine({ n: 1, name: '农夫山泉', code: '00001', barcode: '0690111111111', unit: '瓶', base_unit: '瓶', factor: '1', base: '3', done: '0' }),
    makeLine({ n: 2, name: '农夫山泉', code: '00001', barcode: '0690111111111', unit: '箱', base_unit: '瓶', factor: '12', base: '12', done: '0' }),
  ]
  const resMixed = resolveReturnScan(mixedUnits, {}, '0690111111111')
  assert.equal(resMixed.kind, 'ambiguous')
  assert.deepEqual(resMixed.reasons, ['multi_line', 'non_base_unit'])
  assert.equal(resMixed.candidates[0].canStepOne, true)
  assert.equal(resMixed.candidates[1].canStepOne, false)
  assert.equal(applyCandidateStep(mixedUnits, {}, 1).ok, true)
  assert.equal(applyCandidateStep(mixedUnits, {}, 2).ok, false)
})

test('连续扫码不超量不丢失，与全部退清、清空数量、部分数量同步，并使原预览失效且重置幂等键', () => {
  const lines = [
    makeLine({ n: 1, product: 1, name: '牛奶', code: '00001', barcode: '0690000000001', base: '3', done: '0' }),
    makeLine({ n: 2, product: 2, name: '面包', code: '00002', barcode: '0690000000002', base: '2', done: '0' }),
    makeLine({ n: 3, product: 3, name: '饼干', code: '00003', barcode: '0690000000003', base: '1', done: '1' }),
  ]
  const nextKey = makeKeyGen('sync')

  // 先有一次已核算的退款预览
  let state = {
    qtys: { 1: '1' },
    preview: { paid: '2.50', paid_fund: 1, points: '-1', amounts: ['2.50'] },
    key: 'preview-key-0',
  }

  // 未命中的扫码不破坏原数量、预览与幂等键
  const miss = applyScanToReturnState(lines, state, '99999', nextKey)
  assert.equal(miss.changed, false)
  assert.equal(miss.result.kind, 'not_found')
  assert.equal(miss.state.preview, state.preview)
  assert.equal(miss.state.key, 'preview-key-0')

  // 连续交叉扫码：奶、面包、奶、奶(超量)、面包、面包(超量)
  const batch = applyScanSequence(
    lines,
    state,
    ['0690000000001', '0690000000002', '00001', '0690000000001', '00002', '0690000000002'],
    nextKey,
  )
  state = batch.state
  assert.deepEqual(
    batch.results.map((r) => r.kind),
    ['increment', 'increment', 'increment', 'over_limit', 'increment', 'over_limit'],
  )
  assert.equal(state.qtys[1], '3')
  assert.equal(state.qtys[2], '2')
  assert.equal(state.preview, null)
  assert.notEqual(state.key, 'preview-key-0')
  assert.equal(state.key, 'sync-4')

  // 全部退清后所有可退行均达上限，再扫应拦截且保持预览失效与幂等键更新
  state = applyFillAllToReturnState(lines, { ...state, preview: { paid: '10.00' } }, true, nextKey)
  assert.equal(state.qtys[1], '3')
  assert.equal(state.qtys[2], '2')
  assert.equal(state.qtys[3], '')
  assert.equal(state.preview, null)
  assert.equal(state.key, 'sync-5')
  assert.equal(resolveReturnScan(lines, state.qtys, '0690000000001').kind, 'over_limit')

  // 多行同码在全部退清后再次扫码，直接提示已达上限而不是弹出无法选择的列表
  const dupLines = [
    makeLine({ n: 1, code: '00010', barcode: '069010', base: '1', done: '0' }),
    makeLine({ n: 2, code: '00010', barcode: '069010', base: '2', done: '0' }),
  ]
  const dupAll = applyFillAllToReturnState(dupLines, { qtys: {}, preview: null, key: 'd0' }, true, nextKey)
  assert.equal(resolveReturnScan(dupLines, dupAll.qtys, '069010').kind, 'over_limit')

  // 清空数量后重新扫码，从 1 开始累加
  state = applyFillAllToReturnState(lines, { ...state, preview: { paid: '10.00' } }, false, nextKey)
  assert.equal(selectedReturnLines(lines, state.qtys).length, 0)
  assert.equal(state.preview, null)
  const afterClear = applyScanToReturnState(lines, state, '0690000000002', nextKey)
  assert.equal(afterClear.changed, true)
  assert.equal(afterClear.state.qtys[2], '1')
  assert.equal(afterClear.state.preview, null)

  // 手动填写部分数量 + 步进器调整后再扫码，数量完全同步
  state = applyManualQtyToReturnState(lines, { ...afterClear.state, preview: { paid: '2.50' } }, 1, '1', nextKey)
  assert.equal(state.qtys[1], '1')
  assert.equal(state.preview, null)
  state = applyStepQtyToReturnState(lines, { ...state, preview: { paid: '5.00' } }, 1, 1, nextKey)
  assert.equal(state.qtys[1], '2')
  assert.equal(state.preview, null)
  const afterManualScan = applyScanToReturnState(lines, { ...state, preview: { paid: '7.50' } }, '0690000000001', nextKey)
  assert.equal(afterManualScan.changed, true)
  assert.equal(afterManualScan.state.qtys[1], '3')
  assert.equal(afterManualScan.state.preview, null)
  assert.notEqual(afterManualScan.state.key, state.key)

  // 步进器减少归零后可再次扫码
  const dec = applyStepQtyToReturnState(lines, afterManualScan.state, 2, -1, nextKey)
  assert.equal(dec.qtys[2], '')
  const reScan = applyScanToReturnState(lines, dec, '0690000000002', nextKey)
  assert.equal(reScan.state.qtys[2], '1')

  // 手动输入保留小数输入中间态且超过上限时自动钳位，不修改已退完行
  const typingDot = applyManualQtyToReturnState(lines, reScan.state, 1, '0.', nextKey)
  assert.equal(typingDot.qtys[1], '0.')
  const overTyped = applyManualQtyToReturnState(lines, typingDot, 1, '99', nextKey)
  assert.equal(overTyped.qtys[1], '3')
  const exhaustedTyped = applyManualQtyToReturnState(lines, overTyped, 3, '1', nextKey)
  assert.equal(exhaustedTyped.qtys[3], '')
})

test('Ctrl+Q 仅在无重复、无输入法且可核算时触发退款与积分核算', () => {
  // 合法 Ctrl+Q（含大写 Q 与 CapsLock）
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'q' }), true)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'Q', code: 'KeyQ', shiftKey: false }), true)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'Unidentified', code: 'KeyQ' }), true)

  // 拒绝重复按键
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'q', repeat: true }), false)

  // 拒绝输入法组合状态
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'q', isComposing: true }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'Process', code: 'KeyQ' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'q', keyCode: 229 }), false)

  // 拒绝其他修饰键或其他按键
  assert.equal(isReturnPreviewShortcut({ metaKey: true, key: 'q' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, metaKey: true, key: 'q' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, altKey: true, key: 'q' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, shiftKey: true, key: 'Q' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: false, key: 'q' }), false)
  assert.equal(isReturnPreviewShortcut({ ctrlKey: true, key: 'Enter' }), false)

  // 结合守卫状态：仅 canPreview=true 时触发
  assert.equal(shouldTriggerPreviewShortcut({ ctrlKey: true, key: 'q' }, true), true)
  assert.equal(shouldTriggerPreviewShortcut({ ctrlKey: true, key: 'q' }, false), false)
  assert.equal(shouldTriggerPreviewShortcut({ ctrlKey: true, key: 'q', repeat: true }, true), false)
  assert.equal(shouldTriggerPreviewShortcut({ ctrlKey: true, key: 'q', isComposing: true }, true), false)
})

test('原单不可改、无权、加载、提交、退完等状态一律禁止扫码、改量和快捷键核算', () => {
  const refundableLines = [makeLine({ n: 1, base: '3', done: '1' })]
  const exhaustedLines = [makeLine({ n: 1, base: '3', done: '3' })]
  const base = {
    loading: false,
    hasError: false,
    done: false,
    canApproveReturn: true,
    doc: makeDoc(refundableLines),
    previewing: false,
    submitting: false,
    selectedCount: 1,
  }

  // 正常可编辑且已选退货数量
  const ok = getReturnGuard(base)
  assert.deepEqual(ok, {
    editable: true,
    canScan: true,
    canEditQty: true,
    canPreview: true,
    refundableCount: 1,
    reason: 'ok',
  })

  // 未选任何退货行：可扫码、可改量，但不能触发核算
  const emptySel = getReturnGuard({ ...base, selectedCount: 0 })
  assert.equal(emptySel.editable, true)
  assert.equal(emptySel.canScan, true)
  assert.equal(emptySel.canPreview, false)

  // 加载、出错、已完成、无权限、原单不可改、已退完均彻底禁止操作
  const blockedCases = [
    ['loading', { ...base, loading: true }, 'loading'],
    ['missing doc', { ...base, doc: null }, 'loading'],
    ['error', { ...base, hasError: true }, 'error'],
    ['done', { ...base, done: true }, 'done'],
    ['no perm', { ...base, canApproveReturn: false }, 'no_permission'],
    ['not retail ticket', { ...base, doc: makeDoc(refundableLines, { ticket_kind: undefined }) }, 'invalid_doc'],
    ['return ticket', { ...base, doc: makeDoc(refundableLines, { type: 'sale_return', ticket_kind: 'sale_return' }) }, 'invalid_doc'],
    ['draft doc', { ...base, doc: makeDoc(refundableLines, { status: 'draft' }) }, 'invalid_doc'],
    ['void doc', { ...base, doc: makeDoc(refundableLines, { status: 'void' }) }, 'invalid_doc'],
    ['closed doc', { ...base, doc: makeDoc(refundableLines, { closed: true }) }, 'invalid_doc'],
    ['server forbids retail_return', { ...base, doc: makeDoc(refundableLines, { can: { retail_return: false } }) }, 'invalid_doc'],
    ['exhausted doc', { ...base, doc: makeDoc(exhaustedLines) }, 'exhausted'],
  ]

  for (const [label, input, reason] of blockedCases) {
    const g = getReturnGuard(input)
    assert.equal(g.editable, false, `${label}: editable 应为 false`)
    assert.equal(g.canScan, false, `${label}: canScan 应为 false`)
    assert.equal(g.canEditQty, false, `${label}: canEditQty 应为 false`)
    assert.equal(g.canPreview, false, `${label}: canPreview 应为 false`)
    assert.equal(g.reason, reason, `${label}: reason 应为 ${reason}`)
  }

  // 核算中或提交中禁止扫码、改量与快捷键重复触发
  for (const busyState of [{ ...base, previewing: true }, { ...base, submitting: true }]) {
    const g = getReturnGuard(busyState)
    assert.equal(g.editable, true)
    assert.equal(g.canScan, false)
    assert.equal(g.canEditQty, false)
    assert.equal(g.canPreview, false)
    assert.equal(g.reason, 'busy')
  }
})
