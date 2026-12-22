import { Download, FileSpreadsheet, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, download, query } from '../../api'
import { plain, qty as showQty } from '../../format'
import { ask, Badge, Sheet, toast, useSubmit } from '../../ui'
import './return-import.css'
import {
  buildReplaceConfirmBody,
  countExistingReturnInputs,
  getReturnImportApplyBlock,
  needsReplaceConfirm,
  validateReturnImportFile,
  type ApplyImportResult,
  type ReturnImportContext,
  type ReturnImportPreview,
  type ReturnImportRow,
} from './return-import'
import { isBaseUnitLine, type ReturnDocLine, type ReturnQtyMap } from './return-scan'

export type ReturnImportProps = {
  src: number
  ticketNo: string
  docVersion?: number
  docSig: string
  lines: ReturnDocLine[]
  currentQtys: ReturnQtyMap
  hasPreview: boolean
  disabled: boolean
  fetching?: boolean
  small: boolean
  onBusyChange?: (busy: boolean) => void
  onStaleDoc?: () => void
  onApply: (rows: ReturnImportRow[]) => ApplyImportResult
}

export function ReturnImport({
  src,
  ticketNo,
  docVersion,
  docSig,
  lines,
  currentQtys,
  hasPreview,
  disabled,
  fetching = false,
  small,
  onBusyChange,
  onStaleDoc,
  onApply,
}: ReturnImportProps) {
  const [open, setOpen] = useState(false)
  const [fileName, setFileName] = useState('')
  const [preview, setPreview] = useState<ReturnImportPreview | null>(null)
  const [previewCtx, setPreviewCtx] = useState<ReturnImportContext | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)

  const fileInput = useRef<HTMLInputElement>(null)
  const reqSeq = useRef(0)
  const confirmingRef = useRef(false)
  const onBusyRef = useRef(onBusyChange)
  onBusyRef.current = onBusyChange

  const ctx: ReturnImportContext = { src, ticketNo, docSig, docVersion }
  const liveRef = useRef({
    disabled,
    fetching,
    ctx,
    lines,
    currentQtys,
    hasPreview,
    onApply,
    onStaleDoc,
  })
  liveRef.current = { disabled, fetching, ctx, lines, currentQtys, hasPreview, onApply, onStaleDoc }

  // 切换原小票时作废在途核对请求并清空旧结果
  useEffect(() => {
    reqSeq.current += 1
    setFileName('')
    setPreview(null)
    setPreviewCtx(null)
    setUploadError(null)
  }, [src])

  const reset = () => {
    reqSeq.current += 1
    setFileName('')
    setPreview(null)
    setPreviewCtx(null)
    setUploadError(null)
  }

  const [downloadTemplate, downloading] = useSubmit(async () => {
    if (liveRef.current.disabled || liveRef.current.fetching || !src) return
    try {
      await download('/return-import/template', { src })
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) liveRef.current.onStaleDoc?.()
      throw e
    }
  })

  const [uploadFile, uploading] = useSubmit(async (file: File) => {
    if (liveRef.current.disabled || !src) return
    const invalid = validateReturnImportFile(file)
    if (invalid) {
      setFileName(file.name)
      setPreview(null)
      setPreviewCtx(null)
      setUploadError(invalid)
      return
    }
    const seq = ++reqSeq.current
    const snap: ReturnImportContext = { ...liveRef.current.ctx }
    setFileName(file.name)
    setUploadError(null)
    setPreview(null)
    setPreviewCtx(null)
    try {
      const res = await api<ReturnImportPreview>('POST', '/return-import/preview' + query({ src: snap.src }), file)
      if (seq !== reqSeq.current) return
      setPreview(res)
      setPreviewCtx(snap)
      if (snap.docVersion !== undefined && res.doc_version !== snap.docVersion) {
        liveRef.current.onStaleDoc?.()
      }
    } catch (e) {
      if (seq !== reqSeq.current) return
      setUploadError(e instanceof Error ? e.message : '核对失败，请稍后重试')
      if (e instanceof ApiError && e.status === 409) liveRef.current.onStaleDoc?.()
      throw e
    }
  })

  const modalActive = open || downloading || uploading || confirming
  useEffect(() => {
    onBusyRef.current?.(modalActive)
  }, [modalActive])

  useEffect(() => () => {
    onBusyRef.current?.(false)
  }, [])

  const openSheet = () => {
    if (disabled || fetching || downloading || uploading || confirming || !src) return
    reset()
    setOpen(true)
  }

  const closeSheet = () => {
    if (uploading || confirmingRef.current) return
    reset()
    setOpen(false)
  }

  const busy = downloading || uploading || confirming
  const block = getReturnImportApplyBlock({
    disabled: disabled || fetching,
    busy,
    ctx,
    previewCtx,
    preview,
    uploadError,
    lines,
  })
  const canApply = block === null
  const existingCount = countExistingReturnInputs(lines, currentQtys)

  const handleApply = async () => {
    if (confirmingRef.current || !preview) return
    const beforeBlock = getReturnImportApplyBlock({
      disabled: liveRef.current.disabled || liveRef.current.fetching,
      busy: downloading || uploading,
      ctx: liveRef.current.ctx,
      previewCtx,
      preview,
      uploadError,
      lines: liveRef.current.lines,
    })
    if (beforeBlock !== null) return

    const live = liveRef.current
    if (needsReplaceConfirm(live.lines, live.currentQtys, live.hasPreview)) {
      const curExisting = countExistingReturnInputs(live.lines, live.currentQtys)
      confirmingRef.current = true
      setConfirming(true)
      let confirmed = false
      try {
        confirmed = (await ask({
          title: '替换当前已填的退货数量？',
          body: buildReplaceConfirmBody(curExisting, preview.rows.length, live.hasPreview),
          ok: '确认替换',
        })) === true
      } finally {
        confirmingRef.current = false
        setConfirming(false)
      }
      if (!confirmed) return

      const afterBlock = getReturnImportApplyBlock({
        disabled: liveRef.current.disabled || liveRef.current.fetching,
        busy: downloading || uploading,
        ctx: liveRef.current.ctx,
        previewCtx,
        preview,
        uploadError,
        lines: liveRef.current.lines,
      })
      if (afterBlock !== null) {
        toast('原小票状态已变化，请重新核对后再带入', 'bad')
        return
      }
    }

    const applied = liveRef.current.onApply(preview.rows)
    if (!applied.ok) {
      toast(applied.message, 'bad')
      liveRef.current.onStaleDoc?.()
      return
    }
    reset()
    setOpen(false)
    toast(`已带入 ${applied.appliedCount} 行退货数量，请重新核算退款与扣分`)
  }

  const triggerDisabled = disabled || fetching || busy || !src

  return (
    <>
      <button
        type="button"
        className="btn tiny"
        disabled={triggerDisabled}
        onClick={() => void downloadTemplate()}
      >
        <Download size={14} />
        {downloading ? '下载中…' : '下载模板'}
      </button>
      <button
        type="button"
        className="btn tiny"
        disabled={triggerDisabled}
        onClick={openSheet}
      >
        <FileSpreadsheet size={14} />
        导入商品
      </button>

      {open && (
        <Sheet
          title={`导入退货商品 · 原单 ${ticketNo}`}
          wide
          onClose={closeSheet}
          onLeave={closeSheet}
          foot={(
            <>
              <span className="ri-foot-tip">
                {canApply && preview
                  ? `核对通过，将带入 ${preview.rows.length} 行数量（需重新核算退款与扣分）`
                  : '仅核对并回填退货数量，绝不直接退款或记账'}
              </span>
              <span className="push" />
              <button type="button" className="btn" disabled={uploading || confirming} onClick={closeSheet}>
                取消
              </button>
              <button type="button" className="btn main" disabled={!canApply} onClick={() => void handleApply()}>
                {uploading
                  ? '核对中…'
                  : confirming
                    ? '确认中…'
                    : canApply && preview
                      ? `带入退货数量（${preview.rows.length} 行）`
                      : '带入退货数量'}
              </button>
            </>
          )}
        >
          <div className="ri-box">
            <div className="ri-bar">
              <button
                type="button"
                className="btn tiny"
                disabled={disabled || fetching || busy || !src}
                onClick={() => void downloadTemplate()}
              >
                <Download size={14} />
                {downloading ? '下载中…' : '下载当前小票模板'}
              </button>
              <button
                type="button"
                className="btn main tiny"
                disabled={disabled || busy || !src}
                onClick={() => fileInput.current?.click()}
              >
                <Upload size={14} />
                {uploading ? '正在核对…' : fileName ? '重新选择 .xlsx' : '选择 .xlsx 文件'}
              </button>
              {fileName && <span className="ri-file ell">{fileName}</span>}
              <input
                ref={fileInput}
                hidden
                type="file"
                accept=".xlsx"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (file) void uploadFile(file)
                }}
              />
            </div>

            <p className="ri-hint">
              请使用当前原小票模板，只填写“本次退货数量”（不退的商品留空即可），不要改动原小票号、原单行号和原单单位。
              导入仅核对并回填退货数量，不会自动保存或退款。
            </p>

            {block === 'stale' && (
              <div className="ri-banner warn" role="alert">
                <b>原小票内容或可退余量已变化，当前核对结果已失效。</b>
                <span>请重新选择文件核对后再带入。</span>
              </div>
            )}

            {uploadError && (
              <div className="ri-banner bad" role="alert">
                <b>无法核对表格</b>
                <span>{uploadError}</span>
              </div>
            )}

            {preview && !preview.ok && (
              <div className="ri-banner bad" role="alert">
                <b>
                  核对未通过：已填 {preview.filled_count} 行，发现 {preview.error_count} 处问题（请修正后整批重传，不能部分带入）
                </b>
                <div className="ri-errors">
                  {preview.errors.map((err, i) => (
                    <div className="ri-err-row" key={`${err.row}-${err.field}-${i}`}>
                      <span>{err.message}</span>
                    </div>
                  ))}
                  {preview.error_count > preview.errors.length && (
                    <div className="ri-err-row">……其余 {preview.error_count - preview.errors.length} 处未全部展开</div>
                  )}
                </div>
              </div>
            )}

            {preview && preview.ok && block !== 'stale' && (
              <>
                <div className="ri-banner ok" role="status">
                  <b>
                    核对通过：共 {preview.rows.length} 行待退商品
                    {preview.skipped_count > 0 ? `（已跳过 ${preview.skipped_count} 行留空商品）` : ''}。
                  </b>
                  <span>请核对下方原单行号、单位与本次退货数量，带入后须再次点击“核算退款与扣分”才能提交。</span>
                </div>

                {(existingCount > 0 || hasPreview) && (
                  <div className="ri-banner warn" role="status">
                    <b>
                      {existingCount > 0
                        ? `当前退货窗已填 ${existingCount} 行数量${hasPreview ? '（含旧试算结果）' : ''}，带入时将确认并整体替换。`
                        : '当前退货窗已有旧试算结果，带入后旧试算结果将作废，须重新核算。'}
                    </b>
                  </div>
                )}

                <div className="ri-preview">
                  <div className="ri-preview-scroll">
                    {small ? (
                      <div className="cards">
                        {preview.rows.map((r) => {
                          const nonBase = !isBaseUnitLine(r)
                          const unitHint = nonBase ? `1${r.unit}=${plain(r.factor)}${r.base_unit || '基本单位'}` : ''
                          const codes = [r.code ? `编号 ${r.code}` : '', r.barcode ? `条码 ${r.barcode}` : ''].filter(Boolean).join(' · ')
                          return (
                            <div className="ri-card" key={`${r.row}-${r.src_line}`}>
                              <div className="line">
                                <b className="ell">
                                  <span className="mute" style={{ marginRight: 4 }}>#{r.src_line}</span>
                                  {r.name}
                                  {r.gift && <> <Badge tone="main">赠</Badge></>}
                                  {nonBase && <> <Badge tone="warn">非基本单位</Badge></>}
                                </b>
                                <span className="n strong">
                                  退 {showQty(r.qty)} {r.unit}
                                </span>
                              </div>
                              <div className="ri-card-meta">
                                <span>表格第 {r.row} 行</span>
                                <span>原购 {showQty(r.orig_qty)} {r.unit}</span>
                                <span>可退 {showQty(r.max_qty)} {r.unit}</span>
                                {r.spec && <span>{r.spec}</span>}
                                {unitHint && <span>{unitHint}</span>}
                                {codes && <span>{codes}</span>}
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    ) : (
                      <div className="table-box">
                        <table className="dense">
                          <thead>
                            <tr>
                              <th>表格行</th>
                              <th>原单行</th>
                              <th>商品</th>
                              <th>单位</th>
                              <th className="r">原购</th>
                              <th className="r">剩余可退</th>
                              <th className="r">本次退货</th>
                            </tr>
                          </thead>
                          <tbody>
                            {preview.rows.map((r) => {
                              const nonBase = !isBaseUnitLine(r)
                              const unitHint = nonBase ? `1${r.unit}=${plain(r.factor)}${r.base_unit || '基本单位'}` : ''
                              return (
                                <tr key={`${r.row}-${r.src_line}`}>
                                  <td className="mute n">第 {r.row} 行</td>
                                  <td className="mute n">#{r.src_line}</td>
                                  <td>
                                    {r.name}
                                    {r.gift && <> <Badge tone="main">赠</Badge></>}
                                    {nonBase && <> <Badge tone="warn">非基本单位</Badge></>}
                                    <span className="sub">
                                      {[
                                        r.spec,
                                        unitHint,
                                        r.code ? `编号 ${r.code}` : '',
                                        r.barcode ? `条码 ${r.barcode}` : '',
                                      ].filter(Boolean).join(' · ')}
                                    </span>
                                  </td>
                                  <td>{r.unit}</td>
                                  <td className="r n">{showQty(r.orig_qty)} {r.unit}</td>
                                  <td className="r n">{showQty(r.max_qty)} {r.unit}</td>
                                  <td className="r n strong">{showQty(r.qty)} {r.unit}</td>
                                </tr>
                              )
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        </Sheet>
      )}
    </>
  )
}
