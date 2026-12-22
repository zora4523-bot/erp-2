import assert from 'node:assert/strict'
import test from 'node:test'

import {
  MAX_RETURN_IMPORT_BYTES,
  applyImportToReturnState,
  buildReplaceConfirmBody,
  countExistingReturnInputs,
  getReturnImportApplyBlock,
  needsReplaceConfirm,
  returnDocSignature,
  sameReturnImportContext,
  validateImportRowsAgainstLines,
  validateReturnImportFile,
} from '../src/features/retail/return-import.ts'
import {
  applyScanToReturnState,
  getReturnGuard,
  selectedReturnLines,
  shouldTriggerPreviewShortcut,
} from '../src/features/retail/return-scan.ts'

const makeLine = (overrides = {}) => ({
  n: 1,
  product: 101,
  name: '山泉水',
  spec: '550ml',
  code: '00007',
  barcode: '0069012345678',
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

const makeImportRow = (overrides = {}) => ({
  row: 3,
  src_line: 1,
  product: 101,
  code: '00007',
  barcode: '0069012345678',
  name: '山泉水',
  spec: '550ml',
  unit: '瓶',
  base_unit: '瓶',
  factor: '1',
  gift: false,
  orig_qty: '3',
  max_qty: '3',
  qty: '2',
  ...overrides,
})

const makePreview = (rows, overrides = {}) => ({
  ok: true,
  src: 501,
  ticket_no: 'XS261221-001',
  doc_version: 2,
  warehouse: 10,
  warehouse_name: '主仓库',
  party_name: '张三',
  filled_count: rows.length,
  skipped_count: 0,
  valid_count: rows.length,
  error_count: 0,
  rows,
  errors: [],
  ...overrides,
})

const makeKeyGen = (prefix = 'k') => {
  let seq = 0
  return () => `${prefix}-${++seq}`
}

test('文件校验仅接受非空且不超过 8MB 的 .xlsx 文件', () => {
  assert.equal(validateReturnImportFile({ name: '退货模板.xlsx', size: 1024 }), null)
  assert.equal(validateReturnImportFile({ name: 'TEMPLATE.XLSX', size: MAX_RETURN_IMPORT_BYTES }), null)
  assert.match(validateReturnImportFile({ name: 'empty.xlsx', size: 0 }) ?? '', /空/)
  assert.match(validateReturnImportFile({ name: 'big.xlsx', size: MAX_RETURN_IMPORT_BYTES + 1 }) ?? '', /8 MB/)
  assert.match(validateReturnImportFile({ name: 'legacy.xls', size: 512 }) ?? '', /\.xlsx/)
  assert.match(validateReturnImportFile({ name: 'notes.csv', size: 512 }) ?? '', /\.xlsx/)
})

test('按原单行号、商品与原单单位精确核对导入行，同商品多行互不串行且拦截重复、错单位和超余量', () => {
  const lines = [
    makeLine({ n: 1, product: 101, name: '山泉水', unit: '瓶', base_unit: '瓶', factor: '1', base: '3', done: '0', gift: false }),
    makeLine({ n: 2, product: 101, name: '山泉水', unit: '瓶', base_unit: '瓶', factor: '1', base: '1', done: '0', gift: true }),
    makeLine({ n: 3, product: 101, name: '山泉水', unit: '箱', base_unit: '瓶', factor: '12', qty: '2', base: '24', done: '6' }),
  ]

  // 同商品不同行（基本单位正常行 + 赠品行 + 非基本单位箱行）可同时精确通过
  const okBatch = [
    makeImportRow({ row: 3, src_line: 1, unit: '瓶', qty: '2' }),
    makeImportRow({ row: 4, src_line: 2, unit: '瓶', gift: true, orig_qty: '1', max_qty: '1', qty: '1' }),
    makeImportRow({ row: 5, src_line: 3, unit: '箱', factor: '12', orig_qty: '2', max_qty: '1.5', qty: '1.5' }),
  ]
  assert.deepEqual(validateImportRowsAgainstLines(lines, okBatch), { ok: true })

  // 空批拒绝
  const emptyRes = validateImportRowsAgainstLines(lines, [])
  assert.equal(emptyRes.ok, false)
  assert.equal(emptyRes.reason, 'empty')

  // 重复原单行号拒绝
  const dupRes = validateImportRowsAgainstLines(lines, [
    makeImportRow({ row: 3, src_line: 1, qty: '1' }),
    makeImportRow({ row: 4, src_line: 1, qty: '1' }),
  ])
  assert.equal(dupRes.ok, false)
  assert.equal(dupRes.reason, 'duplicate_line')
  assert.equal(dupRes.srcLine, 1)

  // 原单行不存在拒绝
  const missRes = validateImportRowsAgainstLines(lines, [makeImportRow({ src_line: 9 })])
  assert.equal(missRes.ok, false)
  assert.equal(missRes.reason, 'missing_line')

  // 单位不匹配拒绝
  const unitRes = validateImportRowsAgainstLines(lines, [makeImportRow({ src_line: 3, unit: '瓶', qty: '1' })])
  assert.equal(unitRes.ok, false)
  assert.equal(unitRes.reason, 'unit_mismatch')

  // 商品不匹配拒绝
  const prodRes = validateImportRowsAgainstLines(lines, [makeImportRow({ src_line: 1, product: 999, qty: '1' })])
  assert.equal(prodRes.ok, false)
  assert.equal(prodRes.reason, 'product_mismatch')

  // 非正数数量拒绝
  for (const badQty of ['', '0', '-1', 'abc']) {
    const qtyRes = validateImportRowsAgainstLines(lines, [makeImportRow({ src_line: 1, qty: badQty })])
    assert.equal(qtyRes.ok, false)
    assert.equal(qtyRes.reason, 'invalid_qty')
  }

  // 超过实时剩余可退数量拒绝（第 3 行仅剩 1.5 箱，导入 1.6 箱拒绝）
  const overRes = validateImportRowsAgainstLines(lines, [makeImportRow({ src_line: 3, unit: '箱', qty: '1.6' })])
  assert.equal(overRes.ok, false)
  assert.equal(overRes.reason, 'over_limit')
  assert.equal(overRes.srcLine, 3)
})

test('带入数量前检测已有输入并要求确认替换，确认后整体替换、作废旧试算结果并重置幂等键', () => {
  const lines = [
    makeLine({ n: 1, product: 101, name: '山泉水', base: '3', done: '0' }),
    makeLine({ n: 2, product: 102, name: '绿茶', code: '00008', barcode: '0690222222222', base: '2', done: '0' }),
    makeLine({ n: 3, product: 103, name: '薯片', code: '00009', barcode: '0690333333333', base: '4', done: '0' }),
  ]
  const nextKey = makeKeyGen('imp')

  // 初始无输入、无旧试算：无需替换确认
  assert.equal(countExistingReturnInputs(lines, {}), 0)
  assert.equal(countExistingReturnInputs(lines, { 1: '', 2: '0' }), 0)
  assert.equal(needsReplaceConfirm(lines, {}, false), false)

  // 有输入或有旧试算：必须确认替换
  assert.equal(countExistingReturnInputs(lines, { 1: '2', 3: '1' }), 2)
  assert.equal(countExistingReturnInputs(lines, { 1: '0.' }), 1)
  assert.equal(needsReplaceConfirm(lines, { 1: '2', 3: '1' }, false), true)
  assert.equal(needsReplaceConfirm(lines, {}, true), true)
  const confirmText = buildReplaceConfirmBody(2, 1, true)
  assert.match(confirmText, /2 行/)
  assert.match(confirmText, /1 行/)
  assert.match(confirmText, /重新核算/)

  // 已有手动输入 + 旧试算结果，导入只含第 2 行：确认后整体替换（清空第 1、3 行），作废旧 preview 且更换 key
  const prevState = {
    qtys: { 1: '2', 3: '1' },
    preview: { paid: '10.00', paid_fund: 1, points: '-5', amounts: ['5.00', '5.00'], key: 'old-key' },
    key: 'old-key',
  }
  const imported = [makeImportRow({ row: 4, src_line: 2, product: 102, name: '绿茶', unit: '瓶', qty: '1.5', orig_qty: '2', max_qty: '2' })]
  const applied = applyImportToReturnState(lines, prevState, imported, nextKey)
  assert.equal(applied.ok, true)
  assert.equal(applied.appliedCount, 1)
  assert.equal(applied.replacedExisting, true)
  assert.equal(applied.existingCount, 2)
  assert.deepEqual(applied.state.qtys, { 2: '1.5' })
  assert.equal(applied.state.preview, null)
  assert.notEqual(applied.state.key, 'old-key')
  assert.equal(applied.state.key, 'imp-1')

  // 带入后与扫码及 Ctrl+Q 守卫无缝衔接：必须重新核算才能提交，再扫码不会越界
  const selected = selectedReturnLines(lines, applied.state.qtys)
  assert.equal(selected.length, 1)
  assert.equal(selected[0].line.n, 2)
  assert.equal(selected[0].qty, '1.5')

  const doc = { id: 501, type: 'sale', ticket_kind: 'sale', status: 'done', closed: false, can: { retail_return: true }, lines }
  const guardAfterImport = getReturnGuard({
    loading: false, hasError: false, done: false, canApproveReturn: true,
    doc, previewing: false, submitting: false, selectedCount: selected.length,
  })
  assert.equal(guardAfterImport.canScan, true)
  assert.equal(guardAfterImport.canPreview, true)
  assert.equal(shouldTriggerPreviewShortcut({ ctrlKey: true, key: 'q' }, guardAfterImport.canPreview), true)

  // 导入第 2 行 1.5 后再扫第 2 行（剩 0.5 不足 1），扫码保护仍拦截不超量
  const scanOver = applyScanToReturnState(lines, applied.state, '0690222222222', nextKey)
  assert.equal(scanOver.changed, false)
  assert.equal(scanOver.result.kind, 'over_limit')
  assert.equal(scanOver.state.qtys[2], '1.5')

  // 扫第 1 行可继续正常累加
  const scanLine1 = applyScanToReturnState(lines, applied.state, '00007', nextKey)
  assert.equal(scanLine1.changed, true)
  assert.equal(scanLine1.state.qtys[1], '1')
  assert.equal(scanLine1.state.qtys[2], '1.5')
  assert.equal(scanLine1.state.preview, null)
})

test('原单切换、版本或余量变化、并发忙碌或存在错误时阻止应用旧预览', () => {
  const lines = [makeLine({ n: 1, base: '3', done: '0' })]
  const docV2 = { id: 501, version: 2, status: 'done', closed: false, lines }
  const docV3 = { id: 501, version: 3, status: 'done', closed: false, lines }
  const docReduced = { id: 501, version: 2, status: 'done', closed: false, lines: [makeLine({ n: 1, base: '3', done: '2' })] }

  const sigV2 = returnDocSignature(docV2)
  const sigV3 = returnDocSignature(docV3)
  const sigReduced = returnDocSignature(docReduced)
  assert.notEqual(sigV2, sigV3)
  assert.notEqual(sigV2, sigReduced)

  const ctx = { src: 501, ticketNo: 'XS261221-001', docSig: sigV2, docVersion: 2 }
  assert.equal(sameReturnImportContext(ctx, { ...ctx }), true)
  assert.equal(sameReturnImportContext(ctx, { ...ctx, docSig: sigReduced }), false)
  assert.equal(sameReturnImportContext(ctx, { ...ctx, src: 502 }), false)

  const okPreview = makePreview([makeImportRow({ src_line: 1, qty: '2' })])
  const base = {
    disabled: false,
    busy: false,
    ctx,
    previewCtx: ctx,
    preview: okPreview,
    uploadError: null,
    lines,
  }
  assert.equal(getReturnImportApplyBlock(base), null)

  // 忙碌、禁用、上传出错、核对未通过、空行均拦截
  assert.equal(getReturnImportApplyBlock({ ...base, disabled: true }), 'disabled')
  assert.equal(getReturnImportApplyBlock({ ...base, busy: true }), 'busy')
  assert.equal(getReturnImportApplyBlock({ ...base, uploadError: '网络不通' }), 'error')
  assert.equal(getReturnImportApplyBlock({ ...base, preview: null }), 'empty')
  assert.equal(getReturnImportApplyBlock({ ...base, preview: makePreview([], { ok: false, error_count: 1, errors: [{ row: 2, field: 'qty', code: 'over_limit', message: '第 2 行 超量' }] }) }), 'error')
  assert.equal(getReturnImportApplyBlock({ ...base, preview: makePreview([]) }), 'empty')

  // 原单版本变化或余量变化 -> stale
  assert.equal(getReturnImportApplyBlock({ ...base, ctx: { ...ctx, docSig: sigV3, docVersion: 3 } }), 'stale')
  assert.equal(getReturnImportApplyBlock({ ...base, preview: makePreview([makeImportRow({ qty: '2' })], { doc_version: 9 }) }), 'stale')
  assert.equal(getReturnImportApplyBlock({ ...base, preview: makePreview([makeImportRow({ qty: '2' })], { ticket_no: 'XS261221-999' }) }), 'stale')

  // 即使 ctx 未变，只要实时 lines 余量不足（仅剩 1，预览要退 2）-> 依然判 stale 拦住
  assert.equal(getReturnImportApplyBlock({ ...base, lines: docReduced.lines }), 'stale')

  // 同样，直接调 applyImportToReturnState 也会拦住且不破坏原 state
  const oldState = { qtys: { 1: '1' }, preview: { paid: '2.50' }, key: 'keep-me' }
  const blocked = applyImportToReturnState(docReduced.lines, oldState, [makeImportRow({ src_line: 1, qty: '2' })], makeKeyGen())
  assert.equal(blocked.ok, false)
  assert.equal(blocked.reason, 'over_limit')
  assert.deepEqual(oldState.qtys, { 1: '1' })
})
