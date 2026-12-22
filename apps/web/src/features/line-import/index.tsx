import { Download, FileSpreadsheet, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, download, query } from '../../api'
import { packed, price as showPrice, qty as showQty } from '../../format'
import { KINDS } from '../../kinds'
import { useMe } from '../../session'
import { Badge, Sheet, toast, useNarrow, useSubmit } from '../../ui'
import './line-import.css'
import {
  applyBlockReason,
  buildPreviewParams,
  clampRemaining,
  previewHint,
  toImportRows,
  validateFile,
  type ImportContext,
  type ImportRow,
  type PreviewResult,
} from './model'

export type { ImportRow } from './model'

export type LineImportProps = {
  type: string
  warehouse: number
  party: number | null
  disabled?: boolean
  remaining: number
  onApply: (rows: ImportRow[]) => void
}

export function LineImport({ type, warehouse, party, disabled, remaining, onApply }: LineImportProps) {
  const { can, cost } = useMe()
  const small = useNarrow()
  const [open, setOpen] = useState(false)
  const [fileName, setFileName] = useState('')
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewCtx, setPreviewCtx] = useState<ImportContext | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const reqSeq = useRef(0)

  const cap = clampRemaining(remaining)
  const ctx: ImportContext = { type, warehouse, party }
  const kindName = KINDS[type]?.name ?? '单据'

  // 单据类型、仓库或往来单位变化时，作废仍在途中的旧核对请求，避免串数应用
  useEffect(() => {
    reqSeq.current += 1
  }, [type, warehouse, party])

  const reset = () => {
    reqSeq.current += 1
    setFileName('')
    setPreview(null)
    setPreviewCtx(null)
    setUploadError(null)
  }

  const openSheet = () => {
    if (disabled || !warehouse || cap <= 0) return
    reset()
    setOpen(true)
  }

  const closeSheet = () => {
    reset()
    setOpen(false)
  }

  const [getTemplate, downloading] = useSubmit(async () => {
    if (disabled || !type) return
    await download('/line-import/template', { type })
  })

  const [upload, uploading] = useSubmit(async (file: File) => {
    if (disabled || !warehouse) return
    if (cap <= 0) {
      setUploadError('当前单据已达 500 行上限，无法继续导入')
      return
    }
    const invalid = validateFile(file)
    if (invalid) {
      setFileName(file.name)
      setPreview(null)
      setPreviewCtx(null)
      setUploadError(invalid)
      return
    }
    const seq = ++reqSeq.current
    const snap: ImportContext = { type, warehouse, party }
    setFileName(file.name)
    setUploadError(null)
    setPreview(null)
    setPreviewCtx(null)
    try {
      const res = await api<PreviewResult>('POST', '/line-import/preview' + query(buildPreviewParams(snap, remaining)), file)
      if (seq !== reqSeq.current) return
      setPreview(res)
      setPreviewCtx(snap)
    } catch (e) {
      if (seq !== reqSeq.current) return
      setUploadError(e instanceof Error ? e.message : '核对失败，请稍后重试')
      throw e
    }
  })

  const busy = uploading || downloading
  const block = applyBlockReason({ disabled, busy, ctx, previewCtx, preview, uploadError, remaining })
  const canApply = block === null

  const handleApply = () => {
    if (applyBlockReason({ disabled, busy, ctx, previewCtx, preview, uploadError, remaining }) !== null || !preview) return
    const rows = toImportRows(preview.rows)
    if (!rows.length) return
    try {
      onApply(rows)
    } catch (error) {
      toast(error instanceof Error ? error.message : '导入失败，请重新核对', 'bad')
      return
    }
    closeSheet()
    toast(`已带入 ${rows.length} 行商品`)
  }

  const triggerDisabled = !!disabled || !warehouse || cap <= 0

  return (
    <>
      <button
        type="button"
        className="btn"
        disabled={triggerDisabled}
        title={cap <= 0 ? '当前单据已达 500 行上限' : undefined}
        onClick={openSheet}
      >
        <FileSpreadsheet size={15} />
        Excel 导入
      </button>

      {open && (
        <Sheet
          title={`从 Excel 导入${kindName}商品`}
          wide
          onClose={closeSheet}
          foot={
            <>
              <span className="li-foot-tip">
                {canApply && preview ? `核对通过，将带入 ${preview.rows.length} 行（仅回填到当前编辑页，不直接保存）` : `当前最多还可导入 ${cap} 行`}
              </span>
              <span className="push" />
              <button type="button" className="btn" onClick={closeSheet}>
                取消
              </button>
              <button type="button" className="btn main" disabled={!canApply} onClick={handleApply}>
                {uploading ? '核对中…' : canApply && preview ? `确认导入（${preview.rows.length} 行）` : '确认导入'}
              </button>
            </>
          }
        >
          <div className="li-box">
            <div className="li-bar">
              <button type="button" className="btn tiny" disabled={!!disabled || busy || !type} onClick={() => getTemplate()}>
                <Download size={14} />
                {downloading ? '下载中…' : '下载模板'}
              </button>
              <button
                type="button"
                className="btn main tiny"
                disabled={!!disabled || busy || !warehouse || cap <= 0}
                onClick={() => fileInput.current?.click()}
              >
                <Upload size={14} />
                {uploading ? '正在核对…' : fileName ? '重新选择 .xlsx' : '选择 .xlsx 文件'}
              </button>
              {fileName && <span className="li-file ell">{fileName}</span>}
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

            <p className="li-hint">
              {previewHint(type, can('price.edit'), cost)} 仅核对并回填到开单页，不会自动保存或改库。当前最多还可导入 {cap} 行。
            </p>

            {cap <= 0 && (
              <div className="li-banner bad" role="alert">
                <b>当前单据已达 500 行上限，无法继续导入。</b>
              </div>
            )}

            {block === 'stale' && (
              <div className="li-banner warn" role="alert">
                <b>单据类型、仓库或往来单位已变化，当前预览已失效。</b>
                <span>请重新选择文件核对后再确认导入。</span>
              </div>
            )}

            {block === 'over_limit' && preview && (
              <div className="li-banner bad" role="alert">
                <b>本次核对共 {preview.rows.length} 行，但当前单据最多还可导入 {cap} 行。</b>
                <span>请删减表格行数或调整单据后重新上传，不能部分导入。</span>
              </div>
            )}

            {uploadError && (
              <div className="li-banner bad" role="alert">
                <b>无法核对表格</b>
                <span>{uploadError}</span>
              </div>
            )}

            {preview && !preview.ok && (
              <div className="li-banner bad" role="alert">
                <b>
                  核对未通过：表格共 {preview.total} 行，发现 {preview.error_count} 处问题（请修正后整批重传，不能部分导入）
                </b>
                <div className="li-errors">
                  {preview.errors.map((err, i) => (
                    <div className="li-err-row" key={`${err.row}-${err.field}-${i}`}>
                      <span>{err.message}</span>
                    </div>
                  ))}
                  {preview.error_count > preview.errors.length && (
                    <div className="li-err-row">……其余 {preview.error_count - preview.errors.length} 处未全部展开</div>
                  )}
                </div>
              </div>
            )}

            {preview && preview.ok && block !== 'stale' && block !== 'over_limit' && (
              <>
                <div className="li-banner ok" role="status">
                  <b>核对通过：共 {preview.rows.length} 行商品，请确认后带入开单页。</b>
                </div>

                <div className="li-preview">
                  <div className="li-preview-scroll">
                    {small ? (
                      <div className="cards">
                        {preview.rows.map((r) => (
                          <div className="li-card" key={`${r.row}-${r.product.id}-${r.unit}`}>
                            <div className="line">
                              <b className="ell">
                                第 {r.row} 行 · {r.product.name}
                                {r.product.spec ? <small className="mute"> {r.product.spec}</small> : null}
                              </b>
                              <span className="n strong">
                                {showQty(r.qty)} {r.unit}
                              </span>
                            </div>
                            <div className="li-card-meta">
                              <span>编号 {r.product.code}</span>
                              {r.product.stock != null && <span>库存 {packed(r.product.stock, r.product.unit, r.product.units)}</span>}
                              {preview.priced && (
                                <span>单价 {r.price !== undefined && r.price !== null && r.price !== '' ? showPrice(r.price) : '按开单价'}</span>
                              )}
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
                              <th>单位</th>
                              <th className="r">数量</th>
                              {preview.priced && <th className="r">单价</th>}
                              <th>备注</th>
                            </tr>
                          </thead>
                          <tbody>
                            {preview.rows.map((r) => (
                              <tr key={`${r.row}-${r.product.id}-${r.unit}`}>
                                <td className="mute n">第 {r.row} 行</td>
                                <td>
                                  {r.product.name}
                                  <span className="sub">
                                    {[r.product.spec, r.product.code, r.product.stock != null && `库存 ${packed(r.product.stock, r.product.unit, r.product.units)}`]
                                      .filter(Boolean)
                                      .join(' · ')}
                                  </span>
                                </td>
                                <td>{r.unit}</td>
                                <td className="r n strong">{showQty(r.qty)}</td>
                                {preview.priced && (
                                  <td className="r n">
                                    {r.price !== undefined && r.price !== null && r.price !== '' ? (
                                      showPrice(r.price)
                                    ) : (
                                      <Badge>按开单价</Badge>
                                    )}
                                  </td>
                                )}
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

export default LineImport
