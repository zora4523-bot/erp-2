import { useState } from 'react'
import { api, ApiError, query, useGet, type Row } from '../api'
import { useFields } from '../directory'
import { big, plain, qty } from '../format'
import { KINDS } from '../kinds'
import { scanner } from '../native'
import { useBarcode } from '../peripherals'
import { useMe } from '../session'
import { Field, FormSheet, Num, Pick, Text, Toggle, toast, useSubmit } from '../ui'
import type { Line } from './doc-edit'

export const splitCodes = (s: string) =>
  s
    .split(/[\n\r,，;；]+/)
    .map((t) => t.trim())
    .filter(Boolean)
type Props = {
  traceOnly?: boolean
  line: Line
  product: Row
  type: string
  warehouse: number
  mine: Row[]
  factor: string
  locked: boolean
  others: string[]
  onClose: () => void
  onDone: (patch: Partial<Line>) => void
}

export default function LineOptions({ traceOnly, line, product: p, type, warehouse, mine, factor, locked, others, onClose, onDone }: Props) {
  const { settings, can, cost } = useMe(),
    { visible, label } = useFields()
  const [f, set] = useState(line),
    [list, write] = useState((line.serials ?? []).join('\n'))
  const [start, first] = useState(''),
    [count, number] = useState('')
  const counting = type === 'count',
    tracking = !type.endsWith('_order'),
    k = KINDS[type]
  const batch = tracking && p.batched,
    sn = tracking && p.serialized
  const w = f.warehouse || warehouse
  const [q, search] = useState('')
  const batches = useGet(
    batch && can('stock.view') ? '/stock/expiring' : null,
    {
      product: p.id,
      warehouse: w,
      state: 'all',
      q,
      include_zero: !settings.hide_zero_lots && settings.hide_zero_lots !== undefined,
      size: 80,
    },
    { keep: false },
  )
  function chooseBatch(batch: string) {
    const lot = batches.data?.rows.find((r: Row) => r.batch === batch.trim())
    set({ ...f, batch, made: lot?.made ?? '', expires: lot?.expires ?? '', book: lot?.qty })
  }
  const tax = k.module === 'sale' ? settings.sale_tax : settings.purchase_tax
  const priced = k.priced && (k.module === 'sale' || cost)
  const codes = splitCodes(list),
    required = big(f.qty).times(factor).round(Math.max(6, settings.qty_decimals ?? 6))
  const change = (key: keyof Line) => (v: unknown) => set({ ...f, [key]: v })
  const duplicate = (values: string[]) => {
    const seen = new Set(others)
    return values.find((v) => {
      if (seen.has(v)) return true
      seen.add(v)
      return false
    })
  }
  const add = (raw: string) => {
    const code = raw.trim()
    if (!code) return
    write((old) => {
      const all = splitCodes(old)
      if (all.includes(code) || others.includes(code)) {
        queueMicrotask(() => toast('串码已重复 · ' + code, 'bad'))
        return old
      }
      if (all.length >= 1000) return old
      return [...all, code].join('\n')
    })
  }
  useBarcode(add, !!sn, true)
  const [scan, busy] = useSubmit(async () => {
    const value = (await scanner!.scan({ maxLength: 100 })).code
    if (value) add(value)
  })
  const [generate] = useSubmit(async () => {
    const parts = /^(.*?)(\d{1,18})$/.exec(start.trim()),
      n = Number(count)
    if (!parts || !Number.isInteger(n) || n < 1 || n > 100 || n + codes.length > 1000)
      throw new ApiError(422, '起始串码需以数字结尾，单次最多生成 100 个，每行最多 1000 个')
    const result = [
      ...codes,
      ...Array.from({ length: n }, (_, i) => parts[1] + (BigInt(parts[2]) + BigInt(i)).toString().padStart(parts[2].length, '0')),
    ]
    const dup = duplicate(result)
    if (dup) throw new ApiError(422, '串码重复 · ' + dup)
    write(result.join('\n'))
  })
  const [verify] = useSubmit(async () => {
    const dup = duplicate(codes)
    if (dup) throw new ApiError(422, '串码重复 · ' + dup)
    toast('本单未发现重复串码，审核时会再核对库存')
  })
  const save = async () => {
    if (sn) {
      const dup = duplicate(codes)
      if (dup) throw new ApiError(422, '串码重复 · ' + dup)
      if (!required.eq(codes.length)) throw new ApiError(422, '串码个数需等于基本单位数量')
      if (codes.some((s) => s.length > 100)) throw new ApiError(422, '串码长度不能超过 100')
    }
    const code = (f.batch ?? '').trim()
    let book = p.stock
    if (counting && batch) {
      if (!code) throw new ApiError(422, '盘点请填写批号')
      book = batches.data?.rows.find((r: Row) => r.batch === code)?.qty
      // 手填的批次可能在列表下一页或已清空，不能沿用上个批次的账面数。
      if (book == null && can('stock.view')) {
        const choice = query({ product: p.id, warehouse: w, batch: code, state: 'all', include_zero: true, size: 1 })
        book = (await api('GET', '/stock/expiring' + choice)).rows[0]?.qty ?? '0'
      }
    }
    onDone({ ...f, serials: codes, ...(counting ? { at: Date.now(), book, batch: code } : {}) })
  }
  return (
    <FormSheet title={p.name + ' · 行明细'} wide onClose={onClose} onSave={save} save="应用到这一行">
      <Field label={label('qty', '数量') + ' · ' + f.unit}>
        <Num disabled={!!line.kit} value={f.qty} places={settings.qty_decimals ?? 6} onChange={change('qty')} />
      </Field>
      {!traceOnly && type !== 'transfer' && !counting && (
        <Field label={label('warehouse', '行仓库')}>
          <Pick
            disabled={!!line.kit}
            value={f.warehouse}
            empty="跟随单据"
            options={mine.map((v) => [v.id, v.name])}
            onChange={(v) => set({ ...f, warehouse: Number(v) || undefined, batch: '' })}
          />
        </Field>
      )}
      {k.party === 'customer' && (
        <Field label="所属套餐" hint="同名商品行合为一组，仍按单品计算库存和毛利">
          <Text value={f.bundle ?? ''} maxLength={60} onChange={change('bundle')} disabled={!!line.kit || !!line.src_line} placeholder="选填，如早餐组合" />
        </Field>
      )}
      {priced && k.party && visible('rate') && (
        <Field label={label('rate', '折扣') + ' %'}>
          <Num
            value={f.rate}
            places={4}
            disabled={locked || f.gift}
            onChange={(v) => set({ ...f, rate: big(v).gt(100) ? '100' : v, touched: true })}
          />
        </Field>
      )}
      {priced && k.party && visible('tax') && ((tax && tax !== 'off') || big(f.tax_rate).gt(0)) && (
        <>
          <Field label={label('tax', '税率') + ' %'}>
            <Num value={f.tax_rate ?? '0'} places={4} disabled={!can('price.edit')} onChange={change('tax_rate')} />
          </Field>
          <Toggle label="单价含税" on={!!f.tax_included} disabled={!can('price.edit')} onChange={change('tax_included')} />
        </>
      )}
      {f.output && (
        <Field label="分摊成本权重" hint="默认按产出基本数量分摊">
          <Num value={f.weight ?? ''} places={8} onChange={change('weight')} />
        </Field>
      )}
      {p.secondary_unit && (
        <Field label={label('secondary', '副数量') + ' · ' + p.secondary_unit} hint={counting ? '请填写当前批次的实盘副数量' : undefined}>
          <Num value={f.secondary ?? ''} places={8} onChange={change('secondary')} />
        </Field>
      )}
      {batch && (
        <div className="group wide grid">
          <Field
            label="批号"
            hint={
              ['sale', 'transfer', 'purchase_return', 'stock_out'].includes(type) && !sn && settings.auto_lots !== false
                ? '留空自动按效期分配，过期批次不能销售'
                : '按实物批号填写'
            }
          >
            <Text value={f.batch ?? ''} maxLength={80} onChange={counting ? chooseBatch : change('batch')} />
          </Field>
          {can('stock.view') && (
            <Field label="选择现有批次">
              <Pick
                value={f.batch}
                empty="可手动输入"
                options={(batches.data?.rows ?? []).map((r: Row) => [
                  r.batch,
                  `${r.batch} · ${qty(r.qty)}${r.unit}${r.secondary_unit ? ' · ' + qty(r.secondary) + r.secondary_unit : ''} · ${r.expires ?? '仅批号'}`,
                ])}
                onChange={chooseBatch}
              />
            </Field>
          )}
          {(q || batches.data?.count > 80) && (
            <Field label="搜索批号">
              <Text value={q} onChange={search} />
            </Field>
          )}
          {!counting && (
            <>
              <Field label="生产日期">
                <Text type="date" value={f.made ?? ''} onChange={change('made')} />
              </Field>
              <Field
                label="到期日"
                hint={p.shelf_days ? '未填时按生产日期加 ' + p.shelf_days + ' 天' : p.require_expiry === false ? '可选' : '新批次必填'}
              >
                <Text type="date" value={f.expires ?? ''} onChange={change('expires')} />
              </Field>
            </>
          )}
        </div>
      )}
      {sn && (
        <div className="group wide stack">
          <div className="row">
            <b>
              串码 {codes.length} / {required.toString()}
            </b>
            {scanner && (
              <button className="btn" type="button" disabled={busy} onClick={() => scan()}>
                扫描串码
              </button>
            )}
            <button className="link" type="button" onClick={() => verify()}>
              本单查重
            </button>
            <button className="link" type="button" disabled={!!line.kit} onClick={() => change('qty')(big(codes.length).div(factor).round(settings.qty_decimals ?? 6).toString())}>
              按串码填数量
            </button>
          </div>
          <textarea
            className="input"
            rows={4}
            aria-label="串码"
            value={list}
            placeholder="每行一个，也可使用逗号分隔"
            onChange={(e) => write(e.target.value)}
          />
          <div className="row">
            <Text style={{ width: 150 }} value={start} maxLength={100} onChange={first} placeholder="起始串码 SN001" />
            <Num style={{ width: 80 }} places={0} value={count} onChange={number} placeholder="个数" />
            <button type="button" className="btn" onClick={() => generate()}>
              批量生成
            </button>
          </div>
        </div>
      )}
      {!traceOnly && visible('note') && (
        <Field wide label={label('note', '行备注')}>
          <Text disabled={!!line.kit} value={f.note} onChange={change('note')} maxLength={200} />
        </Field>
      )}
      {counting && (
        <p className="wide soft">
          盘点按应用时记录时间。{sn ? '串码盘点只用基本单位。' : ''}账面{' '}
          {batch && !f.batch?.trim()
            ? '请选择批号'
            : batch && f.book == null
              ? '应用时核对'
              : plain(f.book ?? p.stock) + ' ' + p.unit}
        </p>
      )}
    </FormSheet>
  )
}
