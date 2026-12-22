import { PackageOpen } from 'lucide-react'
import { useState } from 'react'
import { api, newKey, post, query, type Row } from '../api'
import { big, money, plain, price } from '../format'
import { Combo, Field, FormSheet, Num, Pick, toast } from '../ui'

type Mode = 'trade' | 'retail'
type Group = { kit: number; version: number; price_type: Mode; sets: string; first_line: number; last_line: number }
export type KitTag = Omit<Group, 'first_line' | 'last_line'> & { batch: string; label: string }
type Linked = { kit?: KitTag }
export type KitItem = {
  uid: string; product: number; name: string; spec: string; code: string; unit: string; qty: string
  price: string; rate: string; gift: boolean; note: string; touched: boolean; kit: KitTag
}
type Selection = { warehouse: number; mode: Mode; add: (items: KitItem[]) => void }

export function kitGroups(rows: Linked[]) {
  const groups: Group[] = []
  let last = ''
  rows.forEach(({ kit: g }, i) => {
    if (g && g.batch === last) groups[groups.length - 1].last_line = i + 1
    else if (g) groups.push({ kit: g.kit, version: g.version, price_type: g.price_type, sets: g.sets, first_line: i + 1, last_line: i + 1 })
    last = g?.batch ?? ''
  })
  return groups
}

export function markSavedKits(rows: (Linked & { note: string })[], groups: Group[]) {
  for (const g of groups) {
    const tag = { ...g, batch: newKey(), label: rows[g.first_line - 1]?.note ?? '商品套餐' }
    for (let n = g.first_line; n <= g.last_line && n <= rows.length; n++) rows[n - 1].kit = tag
  }
}

export function withoutItem<T extends Linked>(rows: T[], row: T) {
  return rows.filter((x) => row.kit ? x.kit?.batch !== row.kit.batch : x !== row)
}

async function expand(id: number, sets: string, { warehouse, mode, add }: Selection) {
  const sale = await post<Row>(`/product-kits/${id}/expand`, { warehouse, price_type: mode, sets })
  const kit: KitTag = {
    batch: newKey(), kit: id, version: sale.kit.version, sets: plain(sale.sets),
    price_type: mode, label: sale.items[0].note,
  }
  add(sale.items.map((l: Row) => ({
    uid: newKey(), product: l.product, name: l.name, spec: l.spec, code: l.code, unit: l.unit,
    qty: plain(l.qty), price: plain(l.price), rate: '100', gift: false, note: l.note, touched: true, kit,
  })))
}

export async function scanKit(code: string, selection: Selection) {
  try {
    const { rows } = await api('GET', '/product-kits' + query({ code, usable: true, warehouse: selection.warehouse, size: 2 }))
    const found = rows.find((row: Row) => row.barcode === code) ?? rows.find((row: Row) => row.code === code)
    if (!found) return false
    await expand(found.id, '1', selection)
    return true
  } catch (err) {
    toast((err as Error).message, 'bad')
    return true
  }
}

export function KitPicker({ warehouse, mode, add, retailOnly }: Selection & { retailOnly?: boolean }) {
  const [open, setOpen] = useState(false)
  const [item, pick] = useState<Row | null>(null)
  const [sets, count] = useState('1'), [level, choose] = useState<Mode>(mode)
  const start = () => { pick(null); count('1'); choose(mode); setOpen(true) }
  const amount = (r: Row) => r[level === 'trade' ? 'trade_price' : 'retail_price']
  return <>
    <button type="button" className="btn" disabled={!warehouse} onClick={start}><PackageOpen size={15} />添加套餐</button>
    {open && <FormSheet title="添加商品套餐" save="整套加入" onClose={() => setOpen(false)} onSave={async () => {
      if (!item || !big(sets).gt(0)) throw new Error('请选择套餐并填写套数')
      await expand(item.id, sets, { mode: level, add, warehouse })
      setOpen(false)
    }}>
      <Field label="商品套餐" must>
        <Combo title="选择套餐" text={item?.name ?? ''} placeholder="搜索套餐名称、编号或条码"
          load={(q, more) => ['/product-kits', { q, warehouse, usable: true, size: more.size }]}
          show={(row) => <span className="opt"><span>{row.name}<small>{row.brief}</small></span><span>{price(amount(row))}</span></span>}
          onPick={pick} />
      </Field>
      {!retailOnly && <Field label="使用价格"><Pick value={level} options={[[ 'trade', '批发价' ], [ 'retail', '零售价' ]]} onChange={(v) => choose(v as Mode)} /></Field>}
      <Field label="套数" must><Num places={6} value={sets} onChange={count} aria-label="套数" /></Field>
      {item && <div className="stack">
        <span className="mute">{item.brief}</span>
        <div className="line"><span>{level === 'trade' ? '批发' : '零售'}合计</span><b>¥{money(big(amount(item)).times(big(sets)).toString())}</b></div>
        <small>按组成商品出库。要改套数，请整套移除后重新添加。</small>
      </div>}
    </FormSheet>}
  </>
}
