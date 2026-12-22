import { useState } from 'react'
import { api, newKey, post, query, useGet, type Params, type Row } from '../api'
import { big, plain } from '../format'
import { KINDS } from '../kinds'
import { useMe } from '../session'
import { Badge, Combo, Field, Num, Pick, Search, Sheet, useLater, useSubmit } from '../ui'
import { ProductForm } from './products'

type Props = {
  mode: 'smart' | 'import'
  source: 'sale' | 'purchase'
  ctx: Params
  onClose: () => void
  onAdd: (p: Row, unit: string, qty: string) => void
}
type Choice = { id: number; name: string; code: string; spec: string; unit: string; units: string[] }
type Item = { uid: string; text: string; query?: string; state: string; options: Choice[]; chosen?: Choice; qty: string; unit: string }
const states: Record<string, string> = { exact: '匹配成功', similar: '相似 · 请确认', none: '未找到', manual: '已手选', source: '来自原单' }
const describe = (p: Row) => [p.name, p.spec, p.code].filter(Boolean).join(' · ')

export default function Entry({ mode, source, ctx, onAdd, onClose }: Props) {
  const { can, settings } = useMe(),
    smart = mode === 'smart'
  const [text, edit] = useState(''),
    [rows, set] = useState<Item[]>([]),
    [limited, limit] = useState(false)
  const [q, search] = useState(''),
    [fresh, create] = useState<number>()
  const list = useGet(!smart && !rows.length ? '/docs' : null, { type: source, status: 'done', q: useLater(q), size: 30 }, { keep: false })
  const title = smart ? '文字开单' : '从' + KINDS[source].name + '带入'
  const [load, waiting] = useSubmit(async (id?: number) => {
    if (smart) {
      const data = await post('/recognize', { text })
      limit(data.limited)
      set(data.rows.map((r: Item) => ({ ...r, uid: newKey(), chosen: r.state === 'exact' ? r.options[0] : undefined })))
      return
    }
    const d: Row = await api('GET', '/docs/' + id)
    if (d.status !== 'done' || d.type !== source) throw new Error('原单发生变化，请重新选择')
    set(
      d.lines.map((r: Row) => ({
        uid: newKey(),
        text: d.no,
        state: 'source',
        qty: plain(r.qty),
        unit: r.unit,
        options: [],
        chosen: { ...r, id: r.product, units: [r.unit] },
      })),
    )
  })
  const change = (i: number, patch: Partial<Item>) => set(rows.map((r, j) => (i === j ? { ...r, ...patch } : r)))
  const pick = (i: number, p: Row) => {
    const chosen = { id: p.id, name: p.name, spec: p.spec, code: p.code, unit: p.unit, units: [p.unit, ...p.units.map((u: Row) => u.name)] }
    change(i, { chosen, unit: chosen.units.includes(rows[i].unit) ? rows[i].unit : p.unit, state: 'manual' })
  }
  const [apply, busy] = useSubmit(async () => {
    if (!rows.length || rows.some((x) => !x.chosen || !big(x.qty).gt(0))) throw new Error('请逐项确认商品和数量，或删除不需要的行')
    const ids = [...new Set(rows.map((x) => x.chosen!.id))]
    const products: Row[] = (await api('GET', '/products' + query({ ...ctx, ids: ids.join(','), size: 500 }))).rows
    const all = new Map(products.filter((p) => p.active).map((p) => [p.id, p]))
    for (const r of rows) {
      const p = all.get(r.chosen!.id)
      if (!p || ![p.unit, ...p.units.map((u: Row) => u.name)].includes(r.unit)) throw new Error(r.chosen!.name + ' 已停用或单位有变，请更换商品')
    }
    rows.forEach((r) => onAdd(all.get(r.chosen!.id)!, r.unit, r.qty))
    onClose()
  })
  return (
    <Sheet
      wide
      title={title}
      onClose={onClose}
      foot={
        rows.length > 0 && (
          <>
            <button className="link" disabled={busy} onClick={() => set([])}>
              重新选择
            </button>
            <span className="push" />
            <button disabled={busy} className="btn main" onClick={() => apply()}>
              确认带入 {rows.length} 行
            </button>
          </>
        )
      }
    >
      <div className="stack">
        {!rows.length &&
          (smart ? (
            <>
              <Field label="粘贴订货文字" hint="每行一项，最多 50 行。支持名称、编号、条码和单位。">
                <textarea
                  className="input"
                  value={text}
                  onChange={(e) => edit(e.target.value)}
                  placeholder={'例如\n红茶 3 箱\n绿茶 2 瓶'}
                  maxLength={5000}
                  rows={8}
                />
              </Field>
              <button className="btn main" disabled={!text.trim() || waiting} onClick={() => load()}>
                识别商品
              </button>
            </>
          ) : (
            <>
              <p className="soft">只带入商品、单位和数量。重新取本单的价格，原单收付款和履约进度不变。</p>
              <Search placeholder="按单号、往来单位或商品搜索" value={q} onChange={search} />
              {list.error && <p className="bad">{list.error.message}</p>}
              {list.data && !list.data.count && <p className="soft">未找到已审核的单据</p>}
              {list.data?.rows.map((d: Row) => (
                <button className="card-row tap full" key={d.id} disabled={waiting} onClick={() => load(d.id)}>
                  <div className="line">
                    <b>{d.no}</b>
                    <span>{d.date}</span>
                  </div>
                  <p>
                    {d.party_name} · {d.brief}
                  </p>
                </button>
              ))}
            </>
          ))}
        {limited && !!rows.length && <p className="soft">候选商品过多，请核对或手动搜索。</p>}
        {rows.map((r, i) => (
          <div className="group stack" key={r.uid}>
            <div className="line">
              <b>{r.text}</b>
              <Badge tone={r.chosen ? 'ok' : 'warn'}>{states[r.state]}</Badge>
            </div>
            {!r.chosen && !!r.options.length && (
              <div className="picks">
                {r.options.map((x) => (
                  <button key={x.id} onClick={() => change(i, { chosen: x, unit: x.units.includes(x.unit) ? x.unit : x.units[0], state: 'manual' })}>
                    {describe(x)}
                  </button>
                ))}
              </div>
            )}
            <Combo
              text={r.chosen ? describe(r.chosen) : ''}
              placeholder="选择或更换商品"
              load={(q, { size }) => ['/products', { q, size }]}
              show={describe}
              onPick={(p) => pick(i, p)}
              onNew={settings.create_in_doc !== false && can('product.edit') ? () => create(i) : undefined}
            />
            <div className="row">
              <Num aria-label="订货数量" style={{ width: 100 }} places={settings.qty_decimals ?? 6} value={r.qty} onChange={(qty) => change(i, { qty })} />
              {r.chosen && (
                <Pick aria-label="订货单位" value={r.unit} options={r.chosen.units.map((v) => [v, v])} onChange={(unit) => change(i, { unit })} />
              )}
              {!r.chosen && settings.create_in_doc !== false && can('product.edit') && (
                <button className="link" onClick={() => create(i)}>
                  建新品
                </button>
              )}
              <button className="link" onClick={() => set(rows.filter((_, j) => i !== j))}>
                删除
              </button>
            </div>
          </div>
        ))}
      </div>
      {fresh !== undefined && (
        <ProductForm
          name={rows[fresh].query || rows[fresh].text}
          onClose={() => create(undefined)}
          onDone={async (id) => pick(fresh, await api('GET', '/products/' + id))}
        />
      )}
    </Sheet>
  )
}
