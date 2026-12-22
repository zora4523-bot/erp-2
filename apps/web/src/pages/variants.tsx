import { useState } from 'react'
import { useOptions } from '../directory'
import { plain } from '../format'
import { Scan } from '../mobile'
import { useBarcode } from '../peripherals'
import { useMe } from '../session'
import { Field, Num, Pick, Text, toast } from '../ui'

export type Axes = Record<string, string[]>
type Price = 'buy_price' | 'trade_price' | 'retail_price'
type Unit = Partial<Record<Price | 'barcode', string>>
type Override = { code?: string; spec?: string; units?: Record<string, Unit> }
export type Extras = Record<string, Override>
type Prices = Unit & { name: string }
export function variants(axes: Axes, spec: string, overrides: Extras) {
  let rows: Record<string, string>[] = [{}]
  for (const [name, values] of Object.entries(axes)) {
    if (!values.length) continue
    if (rows.length * values.length > 100) return null
    rows = rows.flatMap((prior) => values.map((v) => ({ ...prior, [name]: v })))
  }
  return rows.map((attributes) => {
    const key = JSON.stringify(attributes)
    const desc = Object.values(attributes).join(' / ')
    return { attributes, key, desc, spec: [spec, desc].filter(Boolean).join(' · '), code: '', ...overrides[key] }
  })
}

export function override(prices: Prices, units?: Override['units'], base = false) {
  const unit = units?.[base ? '' : '@' + prices.name]
  return {
    barcode: unit?.barcode ?? '',
    buy_price: plain(unit?.buy_price || prices.buy_price),
    trade_price: plain(unit?.trade_price || prices.trade_price),
    retail_price: plain(unit?.retail_price || prices.retail_price),
  }
}

type Props = {
  axes: Axes
  change: (v: Axes) => void
  extras: Extras
  edit: (v: Extras) => void
  spec: string
  existing: boolean
  prices: Prices[]
  barcode: boolean
}
export function Variants({ axes, change, extras, edit, spec, existing, prices, barcode }: Props) {
  const options = useOptions()('attribute')
  const items = variants(axes, spec, extras)
  const [expanded, open] = useState(false)
  return (
    <details className="group wide" onToggle={(e) => open(e.currentTarget.open)}>
      <summary>属性与单品 · {items ? items.length + ' 个单品' : '组合超过 100 个'}</summary>
      <div className="stack">
        <p className="soft">
          {existing
            ? '每个属性选一个值，保留已有单品编号。'
            : '最多同时多选两个属性，按勾选顺序生成单品。每个单品可按单位分别定价、设置条码，空白价格沿用上面的统一定价。'}
        </p>
        {!options.length && <p>请在「基础资料 → 商品属性」添加颜色、尺码等属性和子选项。</p>}
        {options.map((r) => (
          <div key={r.id}>
            <h3>{r.name}</h3>
            <div className="picks">
              {[...new Set<string>([...r.options, ...(axes[r.name] ?? [])])].map((v) => {
                const values = axes[r.name] ?? [],
                  selected = values.includes(v)
                return (
                  <button
                    key={v}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => {
                      if (!existing && !selected && values.length === 1 && Object.values(axes).filter((a) => a.length > 1).length >= 2)
                        return toast('最多两个属性同时多选', 'bad')
                      change({ ...axes, [r.name]: selected ? values.filter((s) => s !== v) : existing ? [v] : [...values, v] })
                    }}
                  >
                    {v}
                  </button>
                )
              })}
            </div>
          </div>
        ))}
        {Object.entries(axes)
          .filter(([k, values]) => values.length && !options.some((o) => o.name === k))
          .map(([k, v]) => (
            <p key={k}>
              {k} · {v.join('、')}{' '}
              <button type="button" className="link" onClick={() => change({ ...axes, [k]: [] })}>
                移除旧属性
              </button>
            </p>
          ))}
        {expanded && items && items.length > 1 && <VariantList items={items} prices={prices} extras={extras} edit={edit} barcode={barcode} />}
      </div>
    </details>
  )
}

type Items = NonNullable<ReturnType<typeof variants>>
function VariantList({ items, prices, extras, edit, barcode }: Pick<Props, 'prices' | 'extras' | 'edit' | 'barcode'> & { items: Items }) {
  const { cost, settings } = useMe()
  const [unit, setUnit] = useState(''),
    [first, start] = useState(''),
    [page, go] = useState(0)
  const chunk = 10,
    offset = Math.min(page, Math.floor((items.length - 1) / chunk)) * chunk
  const index = prices.findIndex((u, i) => (i ? '@' + u.name === unit : unit === ''))
  const key = index < 1 ? '' : unit,
    defaults = prices[Math.max(index, 0)]
  const apply = (next: Extras, id: string, v: Unit) => {
    const old = next[id]
    next[id] = { ...old, units: { ...old?.units, [key]: { ...old?.units?.[key], ...v } } }
  }
  const update = (id: string, v: Unit) => {
    const next = { ...extras }
    apply(next, id, v)
    edit(next)
  }
  const generate = (code: boolean) => {
    const found = /^(.*?)([0-9]+)$/.exec(first.trim())
    if (!found) return toast('起始值需要以数字结尾，如 SP001', 'bad')
    const [, prefix, digits] = found,
      next = { ...extras }
    let count = 0
    for (const x of items) {
      if (code ? x.code : x.units?.[key]?.barcode) continue
      const value = prefix + String(BigInt(digits) + BigInt(count++)).padStart(digits.length, '0')
      if (value.length > 40) return toast('批量生成后的长度超过 40 位', 'bad')
      if (code) next[x.key] = { ...extras[x.key], code: value }
      else apply(next, x.key, { barcode: value })
    }
    edit(next)
    toast(count ? '已填写 ' + count + ' 个单品' : '没有空白项')
  }
  const scan = (value: string) => {
    if (value.length > 40) return toast('条码不能超过 40 位', 'bad')
    if (items.some((x) => Object.values(x.units ?? {}).some((u) => u.barcode === value))) return toast('已扫描该条码', 'bad')
    const i = items.findIndex((x) => !x.units?.[key]?.barcode)
    if (i < 0) return toast('当前单位条码已填完', 'bad')
    update(items[i].key, { barcode: value })
    go(Math.floor(i / chunk))
    toast(items[i].desc + ' 已录入')
  }
  useBarcode(scan, barcode, true)
  return (
    <>
      <Field label="设置单品的单位">
        <Pick value={key} onChange={setUnit} options={prices.map((u, i) => [i ? '@' + u.name : '', u.name || '待填单位名称'])} />
      </Field>
      <div className="row">
        <Text value={first} maxLength={40} onChange={start} placeholder="起始值，例如 SP001" />
        {!key && (
          <button type="button" className="btn" onClick={() => generate(true)}>
            填空白编号
          </button>
        )}
        {barcode && (
          <>
            <button type="button" className="btn" onClick={() => generate(false)}>
              填空白条码
            </button>
            <Scan onCode={scan} />
            <small className="soft">顺序扫码填入当前单位的第一处空白。</small>
          </>
        )}
      </div>
      {items.slice(offset, offset + chunk).map(({ key: id, desc, spec, code, units }, i) => {
        const patch = (v: Override) => edit({ ...extras, [id]: { ...extras[id], ...v } })
        const current = units?.[key]
        return (
          <div key={id} className="grid group">
            <b className="wide">
              {offset + i + 1}. {desc} · {defaults.name}
            </b>
            {!key && (
              <>
                <Field wide label="单品规格">
                  <Text value={spec} maxLength={100} onChange={(spec) => patch({ spec })} />
                </Field>
                <Field label="单品编号">
                  <Text value={code} maxLength={40} onChange={(code) => patch({ code })} />
                </Field>
              </>
            )}
            {barcode && (
              <Field label="单品条码">
                <div className="barcode-input">
                  <Text
                    value={current?.barcode ?? ''}
                    maxLength={40}
                    onChange={(barcode) => update(id, { barcode })}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') e.preventDefault()
                    }}
                  />
                  <Scan onCode={(barcode) => update(id, { barcode })} />
                </div>
              </Field>
            )}
            {(['buy_price', 'trade_price', 'retail_price'] as const).map(
              (field) =>
                (cost || field !== 'buy_price') && (
                  <Field key={field} label={{ buy_price: '单品进价', trade_price: '单品批发价', retail_price: '单品零售价' }[field]}>
                    <Num
                      value={current?.[field] ?? ''}
                      places={settings.price_decimals ?? 4}
                      placeholder={defaults[field] || '默认'}
                      onChange={(value) => update(id, { [field]: value })}
                    />
                  </Field>
                ),
            )}
          </div>
        )
      })}
      {items.length > chunk && (
        <div className="row">
          <button type="button" disabled={!offset} className="btn" onClick={() => go(offset / chunk - 1)}>
            上一页
          </button>
          <span>
            {offset + 1}–{Math.min(offset + chunk, items.length)} / {items.length}
          </span>
          <button type="button" disabled={offset + chunk >= items.length} className="btn" onClick={() => go(offset / chunk + 1)}>
            下一页
          </button>
        </div>
      )}
    </>
  )
}
