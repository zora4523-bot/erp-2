import { AlertTriangle, RefreshCw, X } from 'lucide-react'
import { useState } from 'react'
import { ApiError, newKey, post, refresh, type Row } from '../api'
import { big, plain, price as showPrice, qty as showQty } from '../format'
import { ask, Badge, Combo, Empty, Field, Num, Pick, Sheet, toast, useNarrow, useSame, useSubmit } from '../ui'

const MODE_LABEL: Record<string, string> = { price: '单价', discounted: '折后单价' }
const BASE_LABEL: Record<string, string> = { retail: '零售价', trade: '批发价' }
const MAX_BATCH = 200

export type BulkPickedProduct = {
  product: number
  name: string
  spec?: string
  code?: string
  unit?: string
}

export function TierBulkDiscountSheet({
  tier,
  initialProducts,
  onClose,
  onDone,
}: {
  tier: Row
  initialProducts: BulkPickedProduct[]
  onClose: () => void
  onDone: () => void
}) {
  const small = useNarrow()
  const [selected, setSelected] = useState<BulkPickedProduct[]>(() => initialProducts.slice(0, MAX_BATCH))
  const [base, setBase] = useState<'retail' | 'trade'>('retail')
  const [rate, setRate] = useState('')
  const [mode, setMode] = useState<'' | 'price' | 'discounted'>('')
  const [preview, setPreview] = useState<Row | null>(null)
  const [allowBelowMin, setAllowBelowMin] = useState(false)
  const [staleError, setStaleError] = useState('')
  const sameApply = useSame<Row>()

  const invalidate = () => {
    setPreview(null)
    setAllowBelowMin(false)
    setStaleError('')
  }

  const addProduct = (r: Row) => {
    if (selected.some((x) => x.product === r.id)) {
      toast(`“${r.name}”已在待更新列表中`, 'bad')
      return
    }
    if (selected.length >= MAX_BATCH) {
      toast(`一次最多选择 ${MAX_BATCH} 个商品`, 'bad')
      return
    }
    setSelected((old) => [...old, { product: r.id, name: r.name, spec: r.spec, code: r.code, unit: r.unit }])
    invalidate()
  }

  const removeProduct = (productId: number) => {
    setSelected((old) => old.filter((x) => x.product !== productId))
    invalidate()
  }

  const [runPreview, previewing] = useSubmit(async (list?: BulkPickedProduct[]) => {
    const items = list ?? selected
    if (!tier.active) throw new Error('已停用等级不能按比例更新折扣')
    if (!items.length) throw new Error('请先选择至少一个商品')
    if (!rate || big(rate).lte(0)) throw new Error('请输入大于 0 的折扣百分比')
    if (big(rate).gt(100)) throw new Error('折扣百分比不能超过 100%')
    if (!mode) throw new Error('请明确选择按单价或折后单价填充')
    const data = await post(`/customer-prices/tiers/${tier.id}/discount/preview`, {
      products: items.map((x) => x.product),
      base,
      rate: plain(rate),
      mode,
    })
    setPreview(data)
    setAllowBelowMin(false)
    setStaleError('')
  })

  const excludeAndRepreview = (dropIds: Set<number>) => {
    const next = selected.filter((x) => !dropIds.has(x.product))
    setSelected(next)
    setPreview(null)
    setAllowBelowMin(false)
    setStaleError('')
    if (next.length > 0 && rate && mode) {
      void runPreview(next)
    }
  }

  const [runApply, applying] = useSubmit(async () => {
    if (!preview) throw new Error('请先生成预览')
    if (preview.summary.blocked_count > 0) throw new Error('存在不可写入的商品，请先移出异常项或调整参数')
    if (preview.summary.below_min_count > 0 && (!preview.can_below_min || !allowBelowMin)) {
      throw new Error('存在低于最低售价的商品，必须先确认或移出后再提交')
    }
    const sig = JSON.stringify({
      t: preview.tier.id,
      tv: preview.tier.version,
      b: preview.base,
      r: preview.rate,
      m: preview.mode,
      low: allowBelowMin,
      rows: (preview.rows as Row[]).map((x) => [x.product, x.product_version, x.item_version, x.old_price, x.old_mode, x.new_price]),
    })
    const body = sameApply([sig], () => ({
      key: newKey(),
      tier_version: preview.tier.version,
      base: preview.base,
      rate: preview.rate,
      mode: preview.mode,
      allow_below_min: allowBelowMin,
      items: (preview.rows as Row[]).map((r) => ({
        product: r.product,
        product_version: r.product_version,
        item_version: r.item_version,
        old_price: r.old_price,
        old_mode: r.old_mode,
        expected_price: r.new_price,
      })),
    }))
    try {
      const res = await post(`/customer-prices/tiers/${tier.id}/discount/apply`, body)
      if (res.repeated) {
        toast('该批折扣更新已生效，未重复写入')
      } else {
        const parts = [`新增 ${res.created}`, `更新 ${res.updated}`, res.unchanged ? `不变 ${res.unchanged}` : ''].filter(Boolean)
        toast(`已写入 ${res.total} 个商品（${parts.join('，')}）`)
      }
      await refresh()
      onDone()
      onClose()
    } catch (e) {
      if (e instanceof ApiError && ['changed', 'inactive', 'zero_price', 'repeated'].includes(String(e.body?.code ?? ''))) {
        setStaleError(e.message)
      }
      throw e
    }
  })

  const canConfirm =
    !!preview &&
    preview.summary.total > 0 &&
    preview.summary.blocked_count === 0 &&
    (preview.summary.below_min_count === 0 || (preview.can_below_min && allowBelowMin)) &&
    !staleError

  const leave = async () => {
    if (applying) return
    if (preview && !(await ask({ title: '放弃本次批量折扣预览吗？', body: '尚未确认写入，关闭后本次预览结果不会生效。', ok: '关闭', danger: true }))) {
      return
    }
    onClose()
  }

  const baseLabel = BASE_LABEL[preview?.base ?? base]
  const previewRows: Row[] = preview?.rows ?? []

  return (
    <Sheet
      title={`按比例更新折扣 · ${tier.name}`}
      wide
      tall={small}
      onClose={() => void leave()}
      onLeave={() => void leave()}
      foot={
        <>
          {preview && (
            <button type="button" className="btn" disabled={previewing || applying} onClick={() => void runPreview()}>
              {!small && <RefreshCw size={14} />}{small ? '重预览' : '重新预览'}
            </button>
          )}
          <span className="push" />
          <button type="button" className="btn" disabled={applying} onClick={() => void leave()}>取消</button>
          {!preview ? (
            <button
              type="button"
              className="btn main"
              disabled={previewing || !selected.length || !rate || !mode || !tier.active}
              onClick={() => void runPreview()}
            >
              {previewing ? '预览中…' : `预览变更 (${selected.length})`}
            </button>
          ) : (
            <button
              type="button"
              className="btn main"
              disabled={applying || previewing || !canConfirm}
              onClick={() => void runApply()}
            >
              {applying ? '写入中…' : small ? `确认(${preview.summary.total})` : `确认写入 (${preview.summary.total} 项)`}
            </button>
          )}
        </>
      }
    >
      <div className="stack">
        <div className="soft" style={{ fontSize: 13 }}>
          仅更新当前等级「<b>{tier.name}</b>」中明确选中的商品，按基本单位基准价计算并自动换算大单位；不修改其他等级、未选中商品或客户默认价别。
        </div>

        {/* 1. 选择商品 */}
        <div className="card pad" style={{ padding: 14 }}>
          <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
            <span className="strong">1. 选择商品（已选 {selected.length} / {MAX_BATCH}）</span>
            {selected.length > 0 && (
              <button
                type="button"
                className="link"
                style={{ fontSize: 13 }}
                disabled={applying || previewing}
                onClick={() => {
                  setSelected([])
                  invalidate()
                }}
              >
                清空已选
              </button>
            )}
          </div>
          <Combo
            text=""
            keep
            placeholder="搜索并添加商品（名称、编号、条码、拼音）"
            title="添加待更新商品"
            disabled={applying || selected.length >= MAX_BATCH}
            load={(q, more) => ['/products', { q, size: more.size, hot: true }]}
            show={(r) => (
              <span className="opt">
                <span>
                  {r.name}
                  <small>{[r.spec, r.code].filter(Boolean).join(' · ')}</small>
                </span>
                <span className="side-info">零 {showPrice(r.retail_price)} / 批 {showPrice(r.trade_price)}</span>
              </span>
            )}
            onPick={addProduct}
          />
          {selected.length > 0 ? (
            <div className="chips" style={{ marginTop: 10, maxHeight: 112, overflowY: 'auto' }}>
              {selected.map((p) => (
                <span
                  key={p.product}
                  className="chip"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 4, paddingRight: 6 }}
                >
                  <span className="ell" style={{ maxWidth: small ? 180 : 240 }}>
                    {p.name}{p.spec ? `（${p.spec}）` : ''}
                  </span>
                  <button
                    type="button"
                    aria-label={`移出 ${p.name}`}
                    disabled={applying}
                    onClick={() => removeProduct(p.product)}
                    style={{ display: 'inline-grid', placeItems: 'center', color: 'var(--ink-3)' }}
                  >
                    <X size={13} />
                  </button>
                </span>
              ))}
            </div>
          ) : (
            <div className="mute" style={{ fontSize: 13, marginTop: 8 }}>
              可在等级价格表勾选商品，或直接在上方搜索添加（不会自动全选全部商品）。
            </div>
          )}
        </div>

        {/* 2. 设置折扣参数 */}
        <div className="card pad" style={{ padding: 14 }}>
          <div className="strong" style={{ marginBottom: 10 }}>2. 设置基准与折扣</div>
          <div className="grid">
            <div className={`field ${small ? 'wide' : ''}`} role="group" aria-label="计算基准（基本单位）">
              <span>计算基准（基本单位）<i className="must">*</i></span>
              <div className="chips">
                <button
                  type="button"
                  aria-pressed={base === 'retail'}
                  className={`chip ${base === 'retail' ? 'on' : ''}`}
                  disabled={applying}
                  onClick={() => {
                    if (base !== 'retail') {
                      setBase('retail')
                      invalidate()
                    }
                  }}
                >
                  基本单位零售价
                </button>
                <button
                  type="button"
                  aria-pressed={base === 'trade'}
                  className={`chip ${base === 'trade' ? 'on' : ''}`}
                  disabled={applying}
                  onClick={() => {
                    if (base !== 'trade') {
                      setBase('trade')
                      invalidate()
                    }
                  }}
                >
                  基本单位批发价
                </button>
              </div>
              <small>始终按基本单位原价乘以百分比，重试不会叠加打折</small>
            </div>
            <Field label="折扣百分比 (%)" must wide={small} hint="0 < 百分比 ≤ 100，最多 4 位小数（如 85 表示八五折，92.55 表示 92.55%）">
              <Num
                places={4}
                value={rate}
                disabled={applying}
                placeholder="例如 85 或 88.1234"
                onChange={(v) => {
                  setRate(v)
                  invalidate()
                }}
              />
            </Field>
            <Field
              label="开单填入方式"
              must
              wide
              hint={
                mode === 'discounted'
                  ? '折后单价：开单保留客户标准价，按计算结果反算折扣 %；标准价不足时自动回退为直接填单价'
                  : mode === 'price'
                    ? '单价：开单直接填入计算后的单价，折扣固定 100%，避免重复打折'
                    : '请明确选择写入后的开单填入方式'
              }
            >
              <Pick
                aria-label="开单填入方式"
                value={mode}
                empty="请选择开单填入方式（必填）"
                disabled={applying}
                onChange={(v) => {
                  setMode(v as '' | 'price' | 'discounted')
                  invalidate()
                }}
                options={[
                  ['price', '按单价填充（直接填折后价，折扣 100%）'],
                  ['discounted', '按折后单价填充（原价 × 折扣 %）'],
                ]}
              />
            </Field>
          </div>
        </div>

        {/* 3. 预览结果 */}
        {preview && (
          <div className="card">
            <div className="sums">
              <span>预览 <b>{preview.summary.total}</b> 项</span>
              <span>未配置（新增）<b>{preview.summary.unconfigured}</b></span>
              <span>已有价 <b>{preview.summary.configured}</b>（更新 {preview.summary.update_count} / 不变 {preview.summary.unchanged_count}）</span>
              {preview.summary.below_min_count > 0 && <Badge tone="bad">低于最低价 {preview.summary.below_min_count}</Badge>}
              {preview.summary.blocked_count > 0 && <Badge tone="bad">不可写入 {preview.summary.blocked_count}</Badge>}
              <span className="push" />
              {preview.summary.blocked_count > 0 && (
                <button
                  type="button"
                  className="btn tiny warn-line"
                  disabled={previewing || applying}
                  onClick={() => excludeAndRepreview(new Set(previewRows.filter((r) => r.blocked).map((r) => r.product)))}
                >
                  移出不可写入项 ({preview.summary.blocked_count})
                </button>
              )}
              {preview.summary.below_min_count > 0 && preview.summary.blocked_count === 0 && (
                <button
                  type="button"
                  className="btn tiny"
                  disabled={previewing || applying}
                  onClick={() => excludeAndRepreview(new Set(previewRows.filter((r) => r.below_min).map((r) => r.product)))}
                >
                  移出低于最低价项 ({preview.summary.below_min_count})
                </button>
              )}
            </div>

            {staleError && (
              <div className="note-bar bad row" style={{ justifyContent: 'space-between' }}>
                <span><AlertTriangle size={14} style={{ verticalAlign: -2, marginRight: 5 }} />{staleError}</span>
                <button type="button" className="btn tiny" disabled={previewing} onClick={() => void runPreview()}>
                  重新预览最新数据
                </button>
              </div>
            )}

            {preview.summary.blocked_count > 0 && (
              <div className="note-bar bad">
                有 {preview.summary.blocked_count} 个商品因停用、零价或缺少“低于最低售价开单”权限不可写入；整批确认会被服务端拒绝，不会只写一半。请先移出异常项或调整参数。
              </div>
            )}

            {preview.summary.blocked_count === 0 && preview.summary.below_min_count > 0 && preview.can_below_min && (
              <div className="note-bar">
                <label className="check" style={{ minHeight: 24 }}>
                  <input
                    type="checkbox"
                    checked={allowBelowMin}
                    disabled={applying}
                    onChange={(e) => setAllowBelowMin(e.target.checked)}
                  />
                  <span>
                    有 {preview.summary.below_min_count} 个商品新价低于最低售价，不会静默覆盖。勾选确认仍要写入（开单时仍受“低于最低售价开单”权限控制）
                  </span>
                </label>
              </div>
            )}

            {!previewRows.length ? (
              <Empty text="没有待预览的商品" />
            ) : small ? (
              <div className="cards">
                {previewRows.map((r) => {
                  const hasNew = r.new_price !== null && big(r.new_price).gt(0)
                  return (
                    <div className="card-row" key={r.product}>
                      <div className="line">
                        <b className="ell">{r.name}</b>
                        <RowStatusBadge r={r} />
                      </div>
                      <div className="line soft" style={{ fontSize: 13 }}>
                        <span>原价（{baseLabel}）：{showPrice(r.base_price)}/{r.unit}</span>
                        <span className={`strong ${r.below_min || r.blocked ? 'bad-text' : ''}`}>
                          新价：{hasNew ? `${showPrice(r.new_price)}/${r.unit}` : '无法计算'}
                        </span>
                      </div>
                      <div className="line soft" style={{ fontSize: 12.5 }}>
                        <span>
                          原配置：
                          {r.configured ? (
                            <>
                              <Badge tone="main">已有价</Badge> {showPrice(r.old_price)}/{r.unit}（{MODE_LABEL[r.old_mode]}）
                            </>
                          ) : (
                            <Badge tone="warn">未配置</Badge>
                          )}
                        </span>
                        <Badge tone={r.new_mode === 'discounted' ? 'main' : ''}>新：{MODE_LABEL[r.new_mode]}</Badge>
                      </div>
                      {hasNew && (
                        <div className="line mute" style={{ fontSize: 12 }}>
                          <span>
                            开单参考：{showPrice(r.fill_price)} × {plain(r.fill_rate)}%
                            {big(r.min_price).gt(0) ? ` · 最低 ${showPrice(r.min_price)}` : ''}
                          </span>
                        </div>
                      )}
                      {hasNew && r.units?.length > 0 && (
                        <div className="line mute" style={{ fontSize: 12 }}>
                          <span>大单位：{r.units.map((u: Row) => `1${u.name}=${showPrice(u.new_price)}`).join(' · ')}</span>
                        </div>
                      )}
                      {(r.issue_text || previewRows.length > 1) && (
                        <div className="line" style={{ marginTop: 6, alignItems: 'center' }}>
                          <small className={r.blocked || r.below_min ? 'bad-text' : 'mute'}>{r.issue_text || ''}</small>
                          {previewRows.length > 1 && (
                            <button
                              type="button"
                              className="btn tiny"
                              disabled={previewing || applying}
                              onClick={() => excludeAndRepreview(new Set([r.product]))}
                            >
                              移出本批
                            </button>
                          )}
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
                      <th>商品</th>
                      <th className="r">原价（{baseLabel}）</th>
                      <th>原配置</th>
                      <th className="r">新价 / 填入方式</th>
                      <th>状态</th>
                      <th className="r" style={{ width: 68 }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {previewRows.map((r) => {
                      const hasNew = r.new_price !== null && big(r.new_price).gt(0)
                      return (
                        <tr key={r.product}>
                          <td>
                            {r.name}
                            <span className="sub">{[r.spec, r.code].filter(Boolean).join(' · ') || r.unit}</span>
                          </td>
                          <td className="r">
                            {showPrice(r.base_price)}/{r.unit}
                            <span className="sub">{big(r.min_price).gt(0) ? `最低 ${showPrice(r.min_price)}` : '无最低价'}</span>
                          </td>
                          <td>
                            {r.configured ? (
                              <>
                                <Badge tone="main">已有价</Badge> <span>{showPrice(r.old_price)}/{r.unit}</span>
                                <span className="sub">原方式：{MODE_LABEL[r.old_mode] ?? r.old_mode}</span>
                              </>
                            ) : (
                              <>
                                <Badge tone="warn">未配置</Badge>
                                <span className="sub">当前等级暂无定价</span>
                              </>
                            )}
                          </td>
                          <td className="r">
                            {hasNew ? (
                              <>
                                <span className={`strong ${r.below_min ? 'bad-text' : ''}`}>{showPrice(r.new_price)}/{r.unit}</span>
                                <span className="sub">
                                  <Badge tone={r.new_mode === 'discounted' ? 'main' : ''}>{MODE_LABEL[r.new_mode]}</Badge>{' '}
                                  开单 {showPrice(r.fill_price)} × {plain(r.fill_rate)}%
                                </span>
                                {r.units?.length > 0 && (
                                  <span className="sub">
                                    {r.units.map((u: Row) => `1${u.name}(${showQty(u.factor)}${r.unit})=${showPrice(u.new_price)}`).join(' · ')}
                                  </span>
                                )}
                              </>
                            ) : (
                              <span className="bad-text">无法计算</span>
                            )}
                          </td>
                          <td>
                            <RowStatusBadge r={r} />
                            {r.issue_text && <span className="sub bad-text">{r.issue_text}</span>}
                          </td>
                          <td className="r">
                            {previewRows.length > 1 && (
                              <button
                                type="button"
                                className="btn tiny"
                                disabled={previewing || applying}
                                onClick={() => excludeAndRepreview(new Set([r.product]))}
                              >
                                移出
                              </button>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </Sheet>
  )
}

function RowStatusBadge({ r }: { r: Row }) {
  if (r.blocked) return <Badge tone="bad">不可写入</Badge>
  if (r.below_min) return <Badge tone="bad">低于最低价</Badge>
  if (!r.configured) return <Badge tone="ok">新增</Badge>
  if (r.changed) return <Badge tone="main">更新</Badge>
  return <Badge>无变化</Badge>
}
