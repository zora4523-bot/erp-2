import { Download, FileSpreadsheet, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, download, query } from '../../api'
import { money, plain, qty as showQty } from '../../format'
import { Sheet, toast, useNarrow, useSubmit } from '../../ui'
import './exchange-import.css'
import {
  applyBlockReason,
  buildExchangePreviewParams,
  clampRemaining,
  computePointsSummary,
  createPreviewGuard,
  findBatchIssues,
  findExistingDuplicates,
  hasManualPointOverride,
  hasValidContext,
  MAX_EXCHANGE_IMPORT_LINES,
  sameImportContext,
  validateImportFile,
  type ExchangeImportContext,
  type ExchangePreviewResult,
  type ExchangePreviewRow,
} from './import-model'
import type { DraftLine } from './model'

export type ExchangeImportProps = {
  party: { id: number; name: string } | null
  warehouse: { id: number; name: string } | null
  existingLines: DraftLine[]
  availablePoints: string | null
  manualActualPoints: string
  manualPaidPoints: string
  disabled?: boolean
  onApply: (rows: ExchangePreviewRow[], opts: { resetManualPoints: boolean }) => void
}

export function ExchangeImport({
  party,
  warehouse,
  existingLines,
  availablePoints,
  manualActualPoints,
  manualPaidPoints,
  disabled,
  onApply,
}: ExchangeImportProps) {
  const small = useNarrow()
  const [open, setOpen] = useState(false)
  const [fileName, setFileName] = useState('')
  const [preview, setPreview] = useState<ExchangePreviewResult | null>(null)
  const [previewCtx, setPreviewCtx] = useState<ExchangeImportContext | null>(null)
  const [previewToken, setPreviewToken] = useState(0)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [ackResetManualPoints, setAckResetManualPoints] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const [guard] = useState(createPreviewGuard)

  const partyId = party?.id ?? null
  const warehouseId = warehouse?.id ?? 0
  const ctx: ExchangeImportContext = { partyId, warehouseId }
  const cap = clampRemaining(MAX_EXCHANGE_IMPORT_LINES - existingLines.length)
  const hasManualPoints = hasManualPointOverride(manualActualPoints, manualPaidPoints)

  // 客户或仓库变化时，作废仍在途中的旧预览请求，要求重新核对
  useEffect(() => {
    guard.invalidate()
    setAckResetManualPoints(false)
  }, [partyId, warehouseId, guard])

  useEffect(() => {
    setAckResetManualPoints(false)
  }, [manualActualPoints, manualPaidPoints])

  useEffect(() => () => {
    guard.invalidate()
  }, [guard])

  const reset = () => {
    guard.invalidate()
    setFileName('')
    setPreview(null)
    setPreviewCtx(null)
    setPreviewToken(0)
    setUploadError(null)
    setAckResetManualPoints(false)
  }

  const openSheet = () => {
    if (disabled || cap <= 0) return
    reset()
    setOpen(true)
  }

  const closeSheet = () => {
    reset()
    setOpen(false)
  }

  const [getTemplate, downloading] = useSubmit(async () => {
    if (disabled) return
    await download('/exchange-import/template')
  })

  const [upload, uploading] = useSubmit(async (file: File) => {
    if (disabled) return
    if (!hasValidContext(ctx)) {
      setUploadError('请先选择已建档客户和仓库后再上传表格')
      return
    }
    if (cap <= 0) {
      setUploadError(`当前兑换单已达 ${MAX_EXCHANGE_IMPORT_LINES} 行上限，无法继续导入`)
      return
    }
    const invalid = validateImportFile(file)
    if (invalid) {
      setFileName(file.name)
      setPreview(null)
      setPreviewCtx(null)
      setPreviewToken(0)
      setUploadError(invalid)
      return
    }
    const token = guard.begin()
    const snap: ExchangeImportContext = { partyId, warehouseId }
    setFileName(file.name)
    setUploadError(null)
    setPreview(null)
    setPreviewCtx(null)
    setPreviewToken(0)
    setAckResetManualPoints(false)
    try {
      const res = await api<ExchangePreviewResult>(
        'POST',
        '/exchange-import/preview' + query(buildExchangePreviewParams(snap, cap)),
        file,
      )
      if (!guard.isCurrent(token)) return
      setPreview(res)
      setPreviewCtx(snap)
      setPreviewToken(token)
    } catch (e) {
      if (!guard.isCurrent(token)) return
      setUploadError(e instanceof Error ? e.message : '核对失败，请稍后重试')
      throw e
    }
  })

  const busy = uploading || downloading
  const block = applyBlockReason({
    disabled,
    busy,
    ctx,
    previewCtx,
    preview,
    uploadError,
    remaining: cap,
    existingLines,
    hasManualPoints,
    ackResetManualPoints,
  })
  const canApply = block === null

  const contextMatched = !!preview && sameImportContext(previewCtx, ctx)
  const existingDups = preview?.ok && contextMatched ? findExistingDuplicates(preview.rows, existingLines) : []
  const batchIssues = preview?.ok && contextMatched ? findBatchIssues(preview.rows) : []
  const effectiveAvail = contextMatched && preview ? preview.available_points : availablePoints
  const showPreview =
    !!preview
    && preview.ok
    && block !== 'stale'
    && block !== 'over_limit'
    && block !== 'existing_duplicate'
    && block !== 'batch_invalid'
    && block !== 'missing_context'
  const ptsSummary = showPreview && preview ? computePointsSummary(existingLines, preview.rows, effectiveAvail) : null

  const handleApply = () => {
    const checkBlock = applyBlockReason({
      disabled,
      busy,
      ctx,
      previewCtx,
      preview,
      uploadError,
      remaining: cap,
      existingLines,
      hasManualPoints,
      ackResetManualPoints,
    })
    if (checkBlock !== null || !preview) return
    if (!guard.tryApply(previewToken)) return
    try {
      onApply(preview.rows, { resetManualPoints: hasManualPoints })
    } catch (error) {
      guard.rollbackApply(previewToken)
      toast(error instanceof Error ? error.message : '带入失败，请重新核对', 'bad')
      return
    }
    closeSheet()
  }

  const manualDesc = [
    manualActualPoints.trim() ? `实际积分 ${money(manualActualPoints)}` : '',
    manualPaidPoints.trim() ? `实收积分 ${money(manualPaidPoints)}` : '',
  ]
    .filter(Boolean)
    .join('、')

  const triggerDisabled = !!disabled || cap <= 0

  return (
    <>
      <button
        type="button"
        className="btn"
        aria-label="Excel 批量导入商品"
        disabled={triggerDisabled}
        title={
          cap <= 0
            ? `当前兑换单已达 ${MAX_EXCHANGE_IMPORT_LINES} 行上限`
            : !hasValidContext(ctx)
              ? '请先选择已建档客户和仓库'
              : undefined
        }
        onClick={openSheet}
      >
        <FileSpreadsheet size={15} />
        Excel 导入
      </button>

      {open && (
        <Sheet
          title="从 Excel 批量导入兑换商品"
          wide
          onClose={closeSheet}
          foot={
            <>
              <span className="ei-foot-tip">
                {canApply && preview
                  ? `将带入 ${preview.rows.length} 行，审核后才扣积分和库存`
                  : `当前最多还可导入 ${cap} 行`}
              </span>
              <span className="push" />
              <button type="button" className="btn" onClick={closeSheet}>
                取消
              </button>
              <button type="button" className="btn main" disabled={!canApply} onClick={handleApply}>
                {uploading ? '核对中…' : canApply && preview ? `确认带入（${preview.rows.length} 行）` : '确认带入'}
              </button>
            </>
          }
        >
          <div className="ei-box">
            <div className="ei-ctx">
              <span>
                客户：<b>{party?.name ?? '未选择'}</b>
              </span>
              <span>
                仓库：<b>{warehouse?.name ?? '未选择'}</b>
              </span>
              <span>
                可用积分：<b>{effectiveAvail != null ? money(effectiveAvail) : '—'}</b>
              </span>
              <span>
                还可导入：<b>{cap} 行</b>
              </span>
            </div>

            <div className="ei-bar">
              <button type="button" className="btn tiny" disabled={!!disabled || busy} onClick={() => getTemplate()}>
                <Download size={14} />
                {downloading ? '下载中…' : '下载模板'}
              </button>
              <button
                type="button"
                className="btn main tiny"
                disabled={!!disabled || busy || !hasValidContext(ctx) || cap <= 0}
                onClick={() => fileInput.current?.click()}
              >
                <Upload size={14} />
                {uploading ? '正在核对…' : fileName ? '重新选择 .xlsx' : '选择 .xlsx 文件'}
              </button>
              {fileName && <span className="ei-file ell">{fileName}</span>}
              <input
                ref={fileInput}
                hidden
                type="file"
                accept=".xlsx"
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ''
                  if (file) void upload(file)
                }}
              />
            </div>

            <p className="ei-hint">
              按基本单位兑换。请将编号、条码设为文本以保留开头的零。带入后需另行保存。
            </p>

            {!hasValidContext(ctx) && (
              <div className="ei-banner warn" role="alert">
                <b>请先在新建兑换单中选择已建档客户和仓库，再上传 .xlsx 文件核对。</b>
              </div>
            )}

            {cap <= 0 && (
              <div className="ei-banner bad" role="alert">
                <b>当前兑换单已达 {MAX_EXCHANGE_IMPORT_LINES} 行上限，无法继续导入。</b>
              </div>
            )}

            {block === 'stale' && (
              <div className="ei-banner warn" role="alert">
                <b>客户或仓库已变化，当前预览已失效。</b>
                <span>请重新选择 .xlsx 文件核对后再确认带入。</span>
              </div>
            )}

            {block === 'over_limit' && preview && (
              <div className="ei-banner bad" role="alert">
                <b>
                  本次核对共 {preview.rows.length} 行，但当前兑换单最多还可导入 {cap} 行。
                </b>
                <span>请删减表格行数或调整已有明细后整批重传，不能部分导入。</span>
              </div>
            )}

            {uploadError && (
              <div className="ei-banner bad" role="alert">
                <b>无法核对表格</b>
                <span>{uploadError}</span>
              </div>
            )}

            {preview && !preview.ok && (
              <div className="ei-banner bad" role="alert">
                <b>
                  共 {preview.total} 行，发现 {preview.error_count} 处问题。请修正后整批重传。
                </b>
                <div className="ei-errors">
                  {preview.errors.map((err, i) => (
                    <div className="ei-err-row" key={`${err.row}-${err.field}-${i}`}>
                      <span>{err.message}</span>
                    </div>
                  ))}
                  {preview.error_count > preview.errors.length && (
                    <div className="ei-err-row">……其余 {preview.error_count - preview.errors.length} 处未全部展开</div>
                  )}
                </div>
              </div>
            )}

            {block === 'batch_invalid' && batchIssues.length > 0 && (
              <div className="ei-banner bad" role="alert">
                <b>整批未导入。请使用基本单位，并填写大于零的数量和积分。</b>
                <div className="ei-errors">
                  {batchIssues.map((msg, i) => (
                    <div className="ei-err-row" key={i}>
                      <span>{msg}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {block === 'existing_duplicate' && existingDups.length > 0 && (
              <div className="ei-banner bad" role="alert">
                <b>
                  有 {existingDups.length} 行商品与当前兑换单重复。请移除重复商品后整批重传。
                </b>
                <div className="ei-errors">
                  {existingDups.map((d) => (
                    <div className="ei-err-row" key={`${d.row}-${d.productId}`}>
                      <span>
                        第 {d.row} 行 商品“{d.name}”{d.code ? `（${d.code}）` : ''} 已经在当前兑换单中
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {showPreview && preview && ptsSummary && (
              <>
                {hasManualPoints && (
                  <div className="ei-banner warn" role="alert">
                    <b>已手填{manualDesc}</b>
                    <label className="check ei-ack">
                      <input
                        type="checkbox"
                        checked={ackResetManualPoints}
                        onChange={(e) => setAckResetManualPoints(e.target.checked)}
                      />
                      <span>清空手填值，按新合计 {money(ptsSummary.projectedDocPoints)} 分重新计算。带入后仍可调整。</span>
                    </label>
                  </div>
                )}

                {!hasManualPoints && (
                  <div className="ei-banner ok" role="status">
                    已核对 {preview.rows.length} 行商品。请确认数量和积分。
                  </div>
                )}
                <div className="ei-summary">
                  <div className="ei-stat">
                    <span>本次导入积分</span>
                    <b>{money(ptsSummary.importedDocPoints)}</b>
                  </div>
                  {existingLines.length > 0 && (
                    <div className="ei-stat">
                      <span>已有行积分</span>
                      <b>{money(ptsSummary.existingDocPoints)}</b>
                    </div>
                  )}
                  <div className="ei-stat">
                    <span>带入后单据总积分</span>
                    <b>{money(ptsSummary.projectedDocPoints)}</b>
                  </div>
                  <div className="ei-stat">
                    <span>客户可用积分</span>
                    <b>{ptsSummary.availablePoints != null ? money(ptsSummary.availablePoints) : '—'}</b>
                  </div>
                  {ptsSummary.availablePoints != null && (
                    <div className="ei-stat">
                      <span>{ptsSummary.insufficientPoints ? '积分差额' : '审核后预计剩余'}</span>
                      <b className={ptsSummary.insufficientPoints ? 'bad-text' : 'ok-text'}>
                        {ptsSummary.insufficientPoints
                          ? `还差 ${money(ptsSummary.shortfallPoints)}`
                          : money(ptsSummary.remainingPoints)}
                      </b>
                    </div>
                  )}
                </div>

                {ptsSummary.insufficientPoints && (
                  <div className="ei-banner bad" role="alert">
                    <b>
                      客户还差 {money(ptsSummary.shortfallPoints)} 积分，暂时不能按此积分审核。
                    </b>
                    <span>带入后可调整数量、积分或优惠，也可以先存草稿。</span>
                  </div>
                )}

                <div className="ei-preview">
                  <div className="ei-preview-scroll">
                    {small ? (
                      <div className="cards">
                        {preview.rows.map((r) => (
                          <div className="ei-card" key={`${r.row}-${r.product.id}`}>
                            <div className="line">
                              <b className="ell">
                                第 {r.row} 行 · {r.product.name}
                                {r.product.spec ? <small className="mute"> {r.product.spec}</small> : null}
                              </b>
                              <span className="n strong">{money(r.points)}</span>
                            </div>
                            <div className="ei-card-meta">
                              <span>编号 {r.product.code}</span>
                              <span>
                                {showQty(r.qty)} {r.unit} × {plain(r.unit_points)} 积分/{r.unit}
                              </span>
                              {r.product.stock != null && <span>
                                库存 {showQty(r.product.stock)} {r.unit}
                              </span>}
                              {r.note && <span>备注：{r.note}</span>}
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="table-box">
                        <table className="dense">
                          <thead>
                            <tr>
                              <th>行号</th>
                              <th>商品</th>
                              <th>基本单位</th>
                              <th className="r">数量</th>
                              <th className="r">每件积分</th>
                              <th className="r">行积分</th>
                              <th>行备注</th>
                            </tr>
                          </thead>
                          <tbody>
                            {preview.rows.map((r) => (
                              <tr key={`${r.row}-${r.product.id}`}>
                                <td className="mute n">第 {r.row} 行</td>
                                <td>
                                  {r.product.name}
                                  <span className="sub">
                                    {[r.product.spec, r.product.code, r.product.stock != null && `库存 ${showQty(r.product.stock)} ${r.unit}`]
                                      .filter(Boolean)
                                      .join(' · ')}
                                  </span>
                                </td>
                                <td>{r.unit}</td>
                                <td className="r n">{showQty(r.qty)}</td>
                                <td className="r n">{plain(r.unit_points)}</td>
                                <td className="r n strong">{money(r.points)}</td>
                                <td className="soft">{r.note || '—'}</td>
                              </tr>
                            ))}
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

export default ExchangeImport
