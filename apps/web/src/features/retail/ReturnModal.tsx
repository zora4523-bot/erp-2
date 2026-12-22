import { Link } from 'react-router'
import { inApp } from '../../native'
import { Check, Minus, Plus, Printer, RotateCcw } from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ApiError, newKey, post, refresh, useGet, type Row } from '../../api'
import { big, money, plain, price, qty } from '../../format'
import { useMe } from '../../session'
import { Badge, Empty, Field, Loading, Num, Sheet, Text, toast, useNarrow, useSubmit } from '../../ui'
import { canApproveSale, maxReturnQty, type CheckoutResult, type ReturnPreview } from './model'
import { applyImportToReturnState, returnDocSignature, type ReturnImportRow } from './return-import'
import { ReturnImport } from './ReturnImport'
import {
  applyCandidateToReturnState,
  applyFillAllToReturnState,
  applyManualQtyToReturnState,
  applyScanToReturnState,
  applyStepQtyToReturnState,
  formatCandidatePickMessage,
  formatScanMessage,
  getReturnGuard,
  isBaseUnitLine,
  resolveReturnScan,
  selectedReturnLines,
  shouldTriggerPreviewShortcut,
  type ReturnDocLine,
  type ReturnFormState,
  type ReturnQtyMap,
} from './return-scan'
import { ReturnScan, type ScanFeedback } from './ReturnScan'

type Props = {
  src: number
  onClose: () => void
  onDone?: (res: CheckoutResult) => void
}

type QuotedPreview = ReturnPreview & { key: string }

export function ReturnModal({ src, onClose, onDone }: Props) {
  const me = useMe(), small = useNarrow()
  const doc = useGet<Row>(`/docs/${src}`, undefined, { fresh: true })
  const fundsQ = useGet('/funds')
  const d = doc.data
  const ptsQ = useGet<Row>(d?.party && !d.party_default ? `/retail/points/${d.party}` : null, undefined, { keep: false })

  const [trace, setTrace] = useState<Record<number, { serials?: string; batch?: string; secondary?: string }>>({})
  const [qtys, setQtys] = useState<ReturnQtyMap>({})
  const [fund, setFund] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const [key, setKey] = useState<string>(() => newKey())
  const [quote, setPreview] = useState<QuotedPreview | null>(null)
  const preview = quote?.key === key ? quote : null
  const [done, setDone] = useState<CheckoutResult | null>(null)
  const [inited, setInited] = useState<string>('')
  const [scanResetCount, setScanResetCount] = useState(0)
  const [ambiguousCode, setAmbiguousCode] = useState<string | null>(null)
  const [scanFeedback, setScanFeedback] = useState<ScanFeedback | null>(null)
  const [highlightedLine, setHighlightedLine] = useState<number | null>(null)
  const [importBusy, setImportBusy] = useState(false)

  const modalBodyRef = useRef<HTMLDivElement>(null)
  const scanInputRef = useRef<HTMLInputElement>(null)
  const autoFocusedSig = useRef('')
  const formRef = useRef<ReturnFormState<QuotedPreview>>({ qtys: {}, preview: null, key })
  const fundRef = useRef<number | null>(fund)
  const noteRef = useRef(note)
  const previewingLockRef = useRef(false)
  const submittingLockRef = useRef(false)
  const importBusyRef = useRef(false)
  fundRef.current = fund
  noteRef.current = note
  importBusyRef.current = importBusy

  const activeFunds: Row[] = (fundsQ.data?.rows ?? []).filter((f: Row) => f.active)

  const commitForm = (next: ReturnFormState<QuotedPreview>) => {
    formRef.current = next
    setQtys(next.qtys)
    setPreview(next.preview)
    setKey(next.key)
  }

  const mutateMeta = (fn: () => void) => {
    fn()
    const nextKey = newKey()
    formRef.current = { qtys: formRef.current.qtys, preview: null, key: nextKey }
    setPreview(null)
    setKey(nextKey)
  }

  useLayoutEffect(() => {
    if (!d || !fundsQ.data) return
    const sig = `${d.id}:${d.version}:${d.lines?.map((x: Row) => x.done).join(',')}`
    if (sig === inited) return
    if (inited) {
      setScanResetCount((c) => c + 1)
      if (!inited.startsWith(`${d.id}:`)) {
        setDone(null)
        noteRef.current = ''
        setNote('')
      }
    }
    setInited(sig)
    setTrace({})
    commitForm({ qtys: {}, preview: null, key: newKey() })
    const origOk = activeFunds.some((f) => f.id === d.paid_fund)
    const nextFund = origOk ? d.paid_fund : (activeFunds.find((f) => f.is_default)?.id ?? activeFunds[0]?.id ?? null)
    fundRef.current = nextFund
    setFund(nextFund)
    setAmbiguousCode(null)
    setScanFeedback(null)
    setHighlightedLine(null)
  }, [d, fundsQ.data]) // eslint-disable-line

  const qtyDigits = me.settings.qty_decimals ?? 6
  const lines: ReturnDocLine[] = useMemo(() => (d?.lines ?? []).map((l: ReturnDocLine) => ({ ...l, qtyDigits })), [d?.lines, qtyDigits])
  const selected = selectedReturnLines(lines, qtys)
  const linesRef = useRef<ReturnDocLine[]>(lines)
  linesRef.current = lines

  const buildPayload = () => {
    const liveSelected = selectedReturnLines(linesRef.current, formRef.current.qtys)
    if (!liveSelected.length) throw new Error('请填写至少一行退货数量')
    for (const x of liveSelected) {
      if (big(x.qty).gt(x.max)) throw new Error(`${x.line.name} 超过剩余可退数量 ${qty(x.max.toString())}${x.line.unit}`)
    }
    return {
      key: formRef.current.key,
      src,
      lines: liveSelected.map(({ line, qty }) => {
        const t = trace[line.n]
        return { src_line: line.n, qty: plain(qty), batch: t?.batch?.trim() || undefined,
          serials: t?.serials?.split(/[，,;；\s]+/).filter(Boolean), secondary: t?.secondary || undefined }
      }),
      paid_fund: fundRef.current,
      note: noteRef.current.trim(),
    }
  }

  const [runPreview, previewing] = useSubmit(async () => {
    previewingLockRef.current = true
    try {
      const payload = buildPayload()
      const res = await post<ReturnPreview>('/retail/return/preview', payload)
      const quoted: QuotedPreview = { ...res, key: payload.key }
      if (formRef.current.key === payload.key) {
        formRef.current = { ...formRef.current, preview: quoted }
      }
      setPreview(quoted)
    } finally {
      previewingLockRef.current = false
    }
  })

  const [runSubmit, submitting] = useSubmit(async () => {
    if (!preview) throw new Error('请先核算应退金额和扣回积分')
    submittingLockRef.current = true
    try {
      const payload = buildPayload()
      if (payload.key !== preview.key) throw new Error('退货内容已变动，请重新核算应退金额和扣回积分')
      const res = await post<CheckoutResult>('/retail/return', {
        ...payload,
        paid_fund: preview.paid_fund ?? fundRef.current,
        paid: preview.paid,
      })
      await refresh()
      setDone(res)
      toast(res.repeated ? '该笔退款刚才已提交成功' : `退款成功：${res.no}`)
      onDone?.(res)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        formRef.current = { ...formRef.current, preview: null }
        setPreview(null)
        await doc.refetch()
      }
      throw e
    } finally {
      submittingLockRef.current = false
    }
  })

  const hasError = Boolean(doc.error || fundsQ.error)
  const loadingDoc = !d || !fundsQ.data || (doc.isEnabled && !doc.isFetchedAfterMount)
  const canDo = canApproveSale(me, 'sale_return')
    && (!me.company.warehouses || !d?.warehouse || me.company.warehouses.includes(d.warehouse))

  const guard = getReturnGuard({
    loading: loadingDoc,
    hasError,
    done: Boolean(done),
    canApproveReturn: canDo,
    doc: d,
    previewing,
    submitting,
    selectedCount: selected.length,
  })
  const busy = !guard.canScan
  const actionBusy = busy || importBusy
  const returnTrace = (l: ReturnDocLine) => {
    if (!big(qtys[l.n]).gt(0) || !(l.batches?.length || l.serials?.length || l.secondary_unit)) return null
    const value = trace[l.n] ?? {}
    const set = (field: keyof typeof value) => (v: string) =>
      mutateMeta(() => setTrace(old => ({ ...old, [l.n]: { ...old[l.n], [field]: v } })))
    return <div className="stack">
      {!!l.batches?.length && <Field label="原批号" hint={l.batches.map(x => x.batch).join('、')}>
        <Text disabled={actionBusy} maxLength={80} value={value.batch ?? ''} placeholder="留空按原批次退回" onChange={set('batch')} />
      </Field>}
      {!!l.serials?.length && <Field label="实退串码" hint="部分退货按实物填写，多个用逗号隔开。全部退回可留空">
        <Text disabled={actionBusy} value={value.serials ?? ''} onChange={set('serials')} />
      </Field>}
      {l.secondary_unit && <Field label={'实退副数量 · ' + l.secondary_unit}>
        <Num disabled={actionBusy} value={value.secondary ?? ''} places={8} placeholder="全部退回可留空" onChange={set('secondary')} />
      </Field>}
    </div>
  }
  const docSig = returnDocSignature(d)

  const canScanRef = useRef(guard.canScan)
  canScanRef.current = guard.canScan
  const isActionAllowed = () => canScanRef.current && !previewingLockRef.current && !submittingLockRef.current && !importBusyRef.current

  const shortcutCtxRef = useRef({
    loading: loadingDoc,
    hasError,
    done: Boolean(done),
    canApproveReturn: canDo,
    doc: d,
    previewing,
    submitting,
    trigger: () => { void runPreview() },
  })
  shortcutCtxRef.current = {
    loading: loadingDoc,
    hasError,
    done: Boolean(done),
    canApproveReturn: canDo,
    doc: d,
    previewing,
    submitting,
    trigger: () => { void runPreview() },
  }

  useEffect(() => {
    if (!guard.editable) return
    const dialog = modalBodyRef.current?.closest('dialog')
    if (!dialog) return
    const onKeyDown = (e: KeyboardEvent) => {
      const ctx = shortcutCtxRef.current
      const liveGuard = getReturnGuard({
        loading: ctx.loading,
        hasError: ctx.hasError,
        done: ctx.done,
        canApproveReturn: ctx.canApproveReturn,
        doc: ctx.doc,
        previewing: ctx.previewing || previewingLockRef.current || importBusyRef.current,
        submitting: ctx.submitting || submittingLockRef.current,
        selectedCount: selectedReturnLines(linesRef.current, formRef.current.qtys).length,
      })
      if (!shouldTriggerPreviewShortcut(e, liveGuard.canPreview)) return
      e.preventDefault()
      e.stopPropagation()
      ctx.trigger()
    }
    dialog.addEventListener('keydown', onKeyDown)
    return () => dialog.removeEventListener('keydown', onKeyDown)
  }, [guard.editable])

  useLayoutEffect(() => {
    const input = scanInputRef.current
    if (small || !guard.editable || !d || !input || input.disabled) return
    const sig = `${d.id}:${d.version}`
    if (autoFocusedSig.current === sig) return
    autoFocusedSig.current = sig
    // 首次显示由 Sheet 聚焦。异步取回原单时，只在还没有选中具体控件时补焦。
    // 延迟到下一帧会把用户已经开始输入的退货数量送进扫码框。
    const dialog = input.closest('dialog')
    if (dialog?.open && (document.activeElement === dialog || document.activeElement === document.body)) input.focus()
  }, [small, guard.editable, d])

  const focusLineInput = (lineNo: number) => {
    if (!isActionAllowed()) return
    const line = linesRef.current.find((l) => l.n === lineNo)
    setAmbiguousCode(null)
    setHighlightedLine(lineNo)
    if (line) {
      const unitHint = isBaseUnitLine(line)
        ? `已定位第 ${line.n} 行“${line.name}”，请手动调整退货数量（${line.unit}）`
        : `已定位第 ${line.n} 行“${line.name}”（非基本单位 ${line.unit}，1 ${line.unit} = ${plain(line.factor)} ${line.base_unit || '基本单位'}），请手动填写本次退货数量`
      setScanFeedback({ tone: 'warn', text: unitHint })
    }
    const el = modalBodyRef.current?.querySelector<HTMLInputElement>(`[data-return-line="${lineNo}"]`)
    if (el) {
      el.focus({ preventScroll: true })
      requestAnimationFrame(() => {
        if (document.activeElement === el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      })
    }
  }

  const handleScan = (rawCode: string) => {
    if (!isActionAllowed()) return
    const { state, result, changed } = applyScanToReturnState(linesRef.current, formRef.current, rawCode, newKey)
    if (result.kind === 'empty') return
    if (changed && result.kind === 'increment') {
      commitForm(state)
      setAmbiguousCode(null)
      setHighlightedLine(result.line.n)
      setScanFeedback({ tone: 'ok', text: formatScanMessage(result) })
      return
    }
    if (result.kind === 'ambiguous') {
      setAmbiguousCode(result.code)
      setScanFeedback(null)
      return
    }
    setAmbiguousCode(null)
    setScanFeedback({
      tone: result.kind === 'over_limit' ? 'warn' : 'bad',
      text: formatScanMessage(result),
    })
  }

  const handlePickCandidate = (lineNo: number) => {
    if (!isActionAllowed()) return
    const { state, result, changed } = applyCandidateToReturnState(linesRef.current, formRef.current, lineNo, newKey)
    if (changed && result.ok) {
      commitForm(state)
      setAmbiguousCode(null)
      setHighlightedLine(result.line.n)
      setScanFeedback({ tone: 'ok', text: formatCandidatePickMessage(result) })
      if (!small) scanInputRef.current?.focus()
      return
    }
    if (!result.ok && result.reason === 'non_base_unit') {
      focusLineInput(lineNo)
      return
    }
    setScanFeedback({ tone: 'warn', text: formatCandidatePickMessage(result) })
  }

  const fillAll = (yes: boolean) => {
    if (!isActionAllowed()) return
    commitForm(applyFillAllToReturnState(linesRef.current, formRef.current, yes, newKey))
    setAmbiguousCode(null)
    setHighlightedLine(null)
    setScanFeedback(null)
  }

  const setManualQty = (lineNo: number, nv: string) => {
    if (!isActionAllowed()) return
    commitForm(applyManualQtyToReturnState(linesRef.current, formRef.current, lineNo, nv, newKey))
  }

  const stepQty = (lineNo: number, delta: 1 | -1) => {
    if (!isActionAllowed()) return
    commitForm(applyStepQtyToReturnState(linesRef.current, formRef.current, lineNo, delta, newKey))
  }

  const handleApplyImport = (rows: ReturnImportRow[]) => {
    if (!canScanRef.current || previewingLockRef.current || submittingLockRef.current) {
      return { ok: false as const, reason: 'empty' as const, message: '当前状态不可带入退货数量，请稍后重试' }
    }
    const res = applyImportToReturnState(linesRef.current, formRef.current, rows, newKey)
    if (!res.ok) return res
    commitForm(res.state)
    setAmbiguousCode(null)
    setHighlightedLine(null)
    setScanFeedback({
      tone: 'ok',
      text: `已从表格带入 ${res.appliedCount} 行退货数量${res.replacedExisting ? '（已替换原有数量）' : ''}，请点击“核算退款与扣分”后确认退款`,
    })
    return res
  }

  const activeAmbiguity = (() => {
    if (!ambiguousCode || !guard.editable) return null
    const resolved = resolveReturnScan(lines, qtys, ambiguousCode)
    return resolved.kind === 'ambiguous' ? resolved : null
  })()

  const fundName = activeFunds.find((f) => f.id === (preview?.paid_fund ?? fund))?.name ?? d?.paid_fund_name ?? '默认账户'

  const foot = done ? (
    <>
      <Link className="btn" to={`/print/doc/${done.id}`} target={inApp ? undefined : '_blank'} rel="noreferrer"><Printer size={15} />打印退货单</Link>
      <button className="btn main" onClick={onClose}>完成</button>
    </>
  ) : guard.editable ? (
    <>
      <button className="btn" disabled={submitting || importBusy} onClick={onClose}>取消</button>
      <span className="push" />
      <button
        className="btn"
        title="快捷键 Ctrl+Q：仅核算应退金额与扣回积分，不自动提交退款"
        disabled={!guard.canPreview || importBusy}
        onClick={() => runPreview()}
      >
        {previewing ? '核算中…' : preview ? '重新核算' : '核算退款与扣分'}
        {!small && !previewing && <span className="mute" aria-hidden="true" style={{ fontSize: 12 }}>Ctrl+Q</span>}
      </button>
      <button className="btn main" disabled={!preview || submitting || previewing || importBusy} onClick={() => runSubmit()}>
        <RotateCcw size={15} />{submitting ? '提交中…' : '确认退款并提交'}
      </button>
    </>
  ) : (
    <button className="btn" onClick={onClose}>关闭</button>
  )

  return (
    <Sheet title={d ? `零售退货 · 原单 ${d.no}` : '零售退货'} wide onClose={onClose} foot={foot}>
      {doc.error || fundsQ.error ? (
        <Empty text={(doc.error ?? fundsQ.error)!.message}><button className="btn" onClick={() => (doc.refetch(), fundsQ.refetch())}>重试</button></Empty>
      ) : !d || !fundsQ.data || (doc.isEnabled && !doc.isFetchedAfterMount) ? (
        <Loading />
      ) : done ? (
        <div className="stack">
          <div className="retail-receipt" style={{ marginBottom: 0 }}>
            <Check size={18} />
            <span>退货单 <b>{done.no}</b> 已生效，实退 <b>¥{money(done.paid)}</b>，积分变动 <b>{qty(done.points)}</b></span>
          </div>
        </div>
      ) : guard.reason === 'no_permission' ? (
        <Empty text="你没有零售退货结清权限（需要开销售单且具备审核权限，或开启“保存就生效”）" />
      ) : guard.reason === 'exhausted' ? (
        <Empty text="这张小票的商品已经全部退完，没有剩余可退数量" />
      ) : !guard.editable ? (
        <Empty text={d.ticket_kind === 'sale' && d.status === 'done' && !d.closed ? '当前原单不可办理零售退货或你没有操作权限' : '只能对已生效的零售销售小票办理退货'} />
      ) : (
        <div className="stack" ref={modalBodyRef}>
          <dl className="facts" style={{ padding: '4px 0' }}>
            <div><dt>客户</dt><dd>{d.party_name ?? '散客'}</dd></div>
            <div><dt>仓库</dt><dd>{d.warehouse_name}</dd></div>
            <div><dt>原单日期</dt><dd>{d.date}</dd></div>
            <div><dt>原实收</dt><dd>¥{money(d.paid)}（{d.paid_fund_name ?? '—'}）</dd></div>
            {!d.party_default && ptsQ.data && <div><dt>客户当前积分</dt><dd className="strong">{qty(ptsQ.data.points)}</dd></div>}
          </dl>

          <ReturnScan
            key={scanResetCount}
            disabled={actionBusy}
            small={small}
            inputRef={scanInputRef}
            ambiguity={activeAmbiguity}
            feedback={scanFeedback}
            onScan={handleScan}
            onPickCandidate={handlePickCandidate}
            onFocusLine={focusLineInput}
            onDismissAmbiguity={() => {
              setAmbiguousCode(null)
              if (!small) scanInputRef.current?.focus()
            }}
          />

          <div className="ri-toolbar">
            <span className="soft">只填本次要退的数量，留空的商品不退。</span>
            <span className="push" />
            <div className="ri-actions">
              <ReturnImport
                src={d.id}
                ticketNo={d.no}
                docVersion={d.version}
                docSig={docSig}
                lines={lines}
                currentQtys={qtys}
                hasPreview={Boolean(preview)}
                disabled={busy}
                fetching={doc.isFetching || fundsQ.isFetching}
                small={small}
                onBusyChange={setImportBusy}
                onStaleDoc={() => { void doc.refetch() }}
                onApply={handleApplyImport}
              />
              <button type="button" className="btn tiny" disabled={actionBusy} onClick={() => fillAll(true)}>全部退清</button>
              <button type="button" className="btn tiny" disabled={actionBusy} onClick={() => fillAll(false)}>清空数量</button>
            </div>
          </div>

          {small ? (
            <div className="cards">
              {lines.map((l) => {
                const m = maxReturnQty(l.base, l.done, l.factor, l.qtyDigits, l.qty)
                const v = qtys[l.n] ?? ''
                const selIdx = selected.findIndex((x) => x.line.n === l.n)
                const nonBase = !isBaseUnitLine(l)
                const unitHint = nonBase ? `1${l.unit}=${plain(l.factor)}${l.base_unit || '基本单位'}` : ''
                const codes = [l.code ? `编号 ${l.code}` : '', l.barcode ? `条码 ${l.barcode}` : ''].filter(Boolean).join(' · ')
                const hi = highlightedLine === l.n
                return (
                  <div
                    className="card-row"
                    key={l.n}
                    style={{
                      paddingInline: hi ? 8 : 2,
                      borderRadius: hi ? 'var(--r)' : undefined,
                      background: hi ? 'var(--main-l)' : undefined,
                    }}
                  >
                    <div className="line">
                      <b>
                        <span className="mute" style={{ marginRight: 4 }}>#{l.n}</span>
                        {l.name}
                        {l.gift && <> <Badge tone="main">赠</Badge></>}
                        {nonBase && <> <Badge tone="warn">非基本单位</Badge></>}
                      </b>
                      {m.lte(0) ? <Badge tone="mute">已退完</Badge> : <small className="soft">可退 {qty(m.toString())}{l.unit}</small>}
                    </div>
                    <div className="line mute">
                      <small>{[`原购 ${qty(l.qty)}${l.unit}`, l.gift ? '单价 0.00' : `单价 ${price(l.price)}`, unitHint].filter(Boolean).join(' · ')}</small>
                      {selIdx >= 0 && preview && <span className="strong bad-text">退 ¥{money(preview.amounts[selIdx])}</span>}
                    </div>
                    {codes && <div className="line mute"><small>{codes}</small></div>}
                    {returnTrace(l)}
                    {m.gt(0) && (
                      <div className="row" style={{ marginTop: 8 }}>
                        <span className="stepper">
                          <button type="button" disabled={actionBusy} aria-label="减少" onClick={() => stepQty(l.n, -1)}><Minus size={15} /></button>
                          <Num places={qtyDigits} disabled={actionBusy} data-return-line={String(l.n)} aria-label={`${l.name} 退货数量`} value={v} placeholder="0" onChange={(nv) => setManualQty(l.n, nv)} />
                          <button type="button" disabled={actionBusy} aria-label="增加" onClick={() => stepQty(l.n, 1)}><Plus size={15} /></button>
                        </span>
                        <span>{l.unit}</span>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="table-box">
              <table className="dense">
                <thead>
                  <tr>
                    <th style={{ width: 38 }}>#</th>
                    <th>商品</th>
                    <th className="r">原购</th>
                    <th className="r">剩余可退</th>
                    <th className="r" style={{ width: 150 }}>本次退货</th>
                    {preview && <th className="r">核算应退</th>}
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l) => {
                    const m = maxReturnQty(l.base, l.done, l.factor, l.qtyDigits, l.qty)
                    const v = qtys[l.n] ?? ''
                    const selIdx = selected.findIndex((x) => x.line.n === l.n)
                    const nonBase = !isBaseUnitLine(l)
                    const unitHint = nonBase ? `1${l.unit}=${plain(l.factor)}${l.base_unit || '基本单位'}` : ''
                    return (
                      <tr key={l.n} style={highlightedLine === l.n ? { background: 'var(--main-l)' } : undefined}>
                        <td className="mute">{l.n}</td>
                        <td>
                          {l.name}
                          {l.gift && <> <Badge tone="main">赠</Badge></>}
                          {nonBase && <> <Badge tone="warn">非基本单位</Badge></>}
                          <span className="sub">
                            {[
                              l.spec,
                              l.gift ? '赠品' : `单价 ${price(l.price)}`,
                              unitHint,
                              l.code ? `编号 ${l.code}` : '',
                              l.barcode ? `条码 ${l.barcode}` : '',
                            ].filter(Boolean).join(' · ')}
                          </span>
                          {returnTrace(l)}
                        </td>
                        <td className="r">{qty(l.qty)} {l.unit}</td>
                        <td className="r">{m.lte(0) ? <Badge tone="mute">已退完</Badge> : `${qty(m.toString())} ${l.unit}`}</td>
                        <td className="r">
                          {m.gt(0) && (
                            <span className="stepper">
                              <button type="button" disabled={actionBusy} aria-label="减少" onClick={() => stepQty(l.n, -1)}><Minus size={14} /></button>
                              <Num places={qtyDigits} disabled={actionBusy} data-return-line={String(l.n)} aria-label={`${l.name} 退货数量`} value={v} placeholder="0" onChange={(nv) => setManualQty(l.n, nv)} />
                              <button type="button" disabled={actionBusy} aria-label="增加" onClick={() => stepQty(l.n, 1)}><Plus size={14} /></button>
                            </span>
                          )}
                        </td>
                        {preview && <td className="r strong bad-text">{selIdx >= 0 ? `¥${money(preview.amounts[selIdx])}` : '—'}</td>}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="grid">
            <Field label="退款账户">
              <div className="retail-funds">
                {activeFunds.map((f) => (
                  <button
                    type="button"
                    key={f.id}
                    disabled={actionBusy}
                    className={`chip ${fund === f.id ? 'on' : ''}`}
                    onClick={() => mutateMeta(() => { fundRef.current = f.id; setFund(f.id) })}
                  >
                    {f.name}
                  </button>
                ))}
              </div>
            </Field>
            <Field label="退货备注">
              <Text
                value={note}
                disabled={actionBusy}
                maxLength={500}
                placeholder="可选"
                onChange={(v) => mutateMeta(() => { noteRef.current = v; setNote(v) })}
              />
            </Field>
          </div>

          {preview && (
            <div className="retail-confirm">
              <div className="line"><span>核算应退金额（{fundName}）</span><b className="amount">¥{money(preview.paid)}</b></div>
              <div className="line">
                <span>本次扣回积分</span>
                <b className={big(preview.points).lt(0) ? 'bad-text' : ''}>{qty(preview.points)}</b>
              </div>
              <small className="soft">请核对所选商品、退款账户和积分变动。</small>
            </div>
          )}
        </div>
      )}
    </Sheet>
  )
}
