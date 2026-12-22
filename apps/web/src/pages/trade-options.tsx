import { useRef, useState } from 'react'
import { api, useFile, useGet, type Row } from '../api'
import { useFields } from '../directory'
import { money } from '../format'
import { Field, Num, Pick, Sheet, Text, useSubmit } from '../ui'
import { shrink, Thumb } from './products'
import type { Head } from './doc-edit'

function FullImage({ id }: { id: number }) {
  const url = useFile(id)
  return url && <img alt="附件" style={{ width: '100%' }} src={url} />
}
export function Attachments({
  values,
  purpose,
  set,
  onBusy,
  disabled,
}: {
  values: number[]
  purpose?: string
  set?: (v: number[]) => void
  onBusy?: (busy: boolean) => void
  disabled?: boolean
}) {
  const picker = useRef<HTMLInputElement>(null),
    [image, show] = useState<number>()
  const [upload, busy] = useSubmit(async (files: File[]) => {
    if (!set || disabled) return
    if (values.length + files.length > 9) throw new Error('最多上传 9 张图片')
    onBusy?.(true)
    try {
      const ids = [...values]
      for (const file of files) {
        const blob = await shrink(file)
        ids.push((await api('POST', '/files?purpose=' + purpose, blob)).id)
        set([...ids])
      }
    } finally {
      onBusy?.(false)
    }
  })
  const { label } = useFields()
  return (
    <div className="row wide">
      {values.map((id, i) => (
        <div key={id} className="row">
          <button type="button" aria-label={'查看附件 ' + (i + 1)} onClick={() => show(id)}>
            <Thumb id={id} />
          </button>
          {set && (
            <button type="button" className="link" disabled={busy || disabled} onClick={() => set(values.filter((x) => x !== id))}>
              移除
            </button>
          )}
        </div>
      ))}
      {set && values.length < 9 && (
        <>
          <button type="button" disabled={busy || disabled} className="btn" onClick={() => picker.current?.click()}>
            {busy ? '上传中…' : '添加' + label('attachments', '附件') + '图片'}
          </button>
          <input
            hidden
            type="file"
            multiple
            ref={picker}
            accept="image/*"
            onChange={(e) => {
              if (e.target.files?.length) upload(Array.from(e.target.files))
              e.target.value = ''
            }}
          />
        </>
      )}
      {image && (
        <Sheet title="查看附件" onClose={() => show(undefined)} wide>
          <FullImage id={image} />
        </Sheet>
      )}
    </div>
  )
}

export const addressOf = (p: Row) => p.profile?.addresses?.find((x: Row) => x.default)?.address || p.address || ''
export function Delivery({ head, who, update, sale }: { head: Head; who?: Row; update: (v: Partial<Head>) => void; sale: boolean }) {
  const { visible, label } = useFields()
  const choices: Row[] = who?.profile?.addresses ?? []
  return (
    <>
      {visible('address') && (
        <Field label={label('address', sale ? '送货地址' : '收货地址')} wide>
          {!!choices.length && (
            <Pick
              value={choices.findIndex((r) => r.address === head.address)}
              empty="选择配送地址"
              options={choices.map((r, i) => [i, [r.contact, r.phone, r.address].filter(Boolean).join(' ')])}
              onChange={(v) => {
                if (v !== '') update({ address: choices[Number(v)].address })
              }}
            />
          )}
          <Text value={head.address} maxLength={200} onChange={(address) => update({ address })} />
        </Field>
      )}
      {visible('delivery') && (
        <Field label={label('delivery', '配送方式')}>
          <Text value={head.delivery ?? ''} maxLength={200} onChange={(delivery) => update({ delivery })} />
        </Field>
      )}
      {visible('invoice') && (
        <Field label={label('invoice', '发票需求')}>
          <Text value={head.invoice ?? ''} maxLength={200} placeholder={who?.profile?.invoice_title} onChange={(invoice) => update({ invoice })} />
        </Field>
      )}
    </>
  )
}

export type Expense = { item: number; fund: number; amount: string; note: string }
export function Expenses({
  head,
  update,
  funds,
  sale,
  total,
}: {
  head: Head
  update: (v: Partial<Head>) => void
  funds: Row[]
  sale: boolean
  total: string
}) {
  const { data } = useGet('/cash-items')
  const options = (data?.rows ?? []).filter((r: Row) => r.kind === 'expense')
  const rows = head.expenses ?? []
  const edit = (i: number, change: Partial<Expense>) => update({ expenses: rows.map((r, j) => (i === j ? { ...r, ...change } : r)) })
  return (
    <details className="group wide">
      <summary>
        {sale ? '销售' : '进货'}实际支出 · {money(total)}
      </summary>
      <div className="stack">
        <p className="soft">从所选账户实际支付，{sale ? '分摊到销售成本' : '分摊到采购入库成本'}，不改变本单应收应付。</p>
        {rows.map((r, i) => (
          <div key={i} className="grid">
            <Field label="费用项目">
              <Pick value={r.item} options={options.map((x: Row) => [x.id, x.name])} onChange={(v) => edit(i, { item: Number(v) })} />
            </Field>
            <Field label="支出账户">
              <Pick value={r.fund} options={funds.map((x) => [x.id, x.name])} onChange={(v) => edit(i, { fund: Number(v) })} />
            </Field>
            <Field label="支出金额">
              <Num value={r.amount} onChange={(amount) => edit(i, { amount })} />
            </Field>
            <Field label="支出说明">
              <Text value={r.note} maxLength={200} onChange={(note) => edit(i, { note })} />
            </Field>
            <button type="button" className="link" onClick={() => update({ expenses: rows.filter((_, j) => j !== i) })}>
              删除支出
            </button>
          </div>
        ))}
        {options.length && funds.length ? (
          <button
            type="button"
            className="btn"
            disabled={rows.length >= 30}
            onClick={() => update({ expenses: [...rows, { item: options[0].id, fund: funds[0].id, amount: '', note: '' }] })}
          >
            添加支出
          </button>
        ) : (
          <span className="soft">请先在资金页面维护费用项目和账户。</span>
        )}
      </div>
    </details>
  )
}
