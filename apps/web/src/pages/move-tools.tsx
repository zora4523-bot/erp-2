import { Filter, Package } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useFile, useGet, type Row } from '../api'
import { big, money, price, qty, time } from '../format'
import { Combo, Pick, Range, Search, type Column } from '../ui'
import './reports.css'

export type MoveFilters = {
  product: string
  name: string
  warehouse: string
  kind: string
  source: string
  product_q: string
  product_note: string
  doc_note: string
  brand: string
  match_products: string
  category: string
  party: string
  party_name: string
  party_kind: string
  account: string
  q: string
  since: string
  until: string
}

export const EMPTY_MOVE_FILTERS: MoveFilters = {
  product: '',
  name: '',
  warehouse: '',
  kind: '',
  source: '',
  product_q: '',
  product_note: '',
  doc_note: '',
  brand: '',
  match_products: '',
  category: '',
  party: '',
  party_name: '',
  party_kind: '',
  account: '',
  q: '',
  since: '',
  until: '',
}

const PARTY_KINDS: [string, string][] = [['customer', '客户'], ['supplier', '供应商']]

export const hasVal = (v: unknown) => v !== undefined && v !== null && v !== ''

export function MoveThumb({ id, alt = '' }: { id: number | null | undefined; alt?: string }) {
  const imageId = typeof id === 'number' && id > 0 ? id : null
  const src = useFile(imageId)
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [src])
  if (imageId !== null && src && !broken) {
    return <img className="thumb" src={src} alt={alt} loading="lazy" onError={() => setBroken(true)} />
  }
  return (
    <span className="thumb" aria-hidden="true">
      <Package size={18} />
    </span>
  )
}

export function moveQueryParams(f: MoveFilters) {
  return {
    product: f.product,
    warehouse: f.warehouse,
    kind: f.kind,
    source: f.source,
    product_q: f.product_q,
    product_note: f.product_note,
    doc_note: f.doc_note,
    brand: f.brand,
    match_products: f.match_products === '1' ? '1' : '',
    category: f.category,
    party: f.party,
    account: f.account,
    q: f.q,
    since: f.since,
    until: f.until,
  }
}

export function MoveFilterBar({
  f,
  set,
  today,
  moves,
  warehouses,
  can,
}: {
  f: MoveFilters
  set: (change: Partial<Record<keyof MoveFilters | 'page', string>>) => void
  today: string
  moves: [string, string][]
  warehouses: Row[]
  can: (perm: string) => boolean
}) {
  const extraCount = Number(!!f.category) + Number(!!f.account) + Number(!!f.party) + Number(!!f.brand)
  const [more, setMore] = useState(extraCount > 0)
  const groups = useGet(more ? '/categories' : null)
  const people = useGet(more ? '/members' : null)

  const canCustomer = can('sale.view') || can('customer.edit') || can('cash.view')
  const canSupplier = can('buy.view') || can('supplier.edit') || can('cash.view')
  const canParty = canCustomer || canSupplier
  const defaultKind: 'customer' | 'supplier' = !canCustomer
    ? 'supplier'
    : !canSupplier
      ? 'customer'
      : (f.source || f.kind).startsWith('purchase')
        ? 'supplier'
        : 'customer'
  const partyKind: 'customer' | 'supplier' =
    f.party_kind === 'supplier' && canSupplier
      ? 'supplier'
      : f.party_kind === 'customer' && canCustomer
        ? 'customer'
        : defaultKind

  const hasAny = Boolean(
    f.product || f.warehouse || f.kind || f.source || f.product_q || f.product_note || f.doc_note || f.category ||
    f.party || f.account || f.q || f.since || f.until || f.brand || f.match_products,
  )

  return (
    <div className="filters report-period">
      <Combo
        text={f.name || (f.product ? `商品 #${f.product}` : '')}
        placeholder="全部商品"
        load={(q, opt) => ['/products', { q, size: opt.size }]}
        show={(r) => <span>{r.name} <small className="mute">{r.spec}</small></span>}
        onPick={(r) => set({ product: String(r.id), name: r.name })}
        onClear={() => set({ product: '', name: '' })}
      />
      <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
      {warehouses.length > 1 && (
        <Pick
          aria-label="仓库"
          value={f.warehouse}
          empty="全部仓库"
          onChange={(warehouse) => set({ warehouse })}
          options={warehouses.map((w): [number, string] => [w.id, w.name])}
        />
      )}
      <Pick
        aria-label="业务来源"
        value={f.source || f.kind}
        empty="全部来源"
        onChange={(source) => set({ source, kind: '' })}
        options={moves}
      />
      <Search value={f.product_q} onChange={(product_q) => set({ product_q })} placeholder="搜商品、编号、条码、品牌、拼音" />
      <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜单号、备注、往来单位、品牌" />
      <Search value={f.product_note} onChange={(product_note) => set({ product_note })} placeholder="搜商品档案备注（当前资料）" />
      <Search value={f.doc_note} onChange={(doc_note) => set({ doc_note })} placeholder="搜单据备注" />
      <button type="button" className={`btn tiny ${more || extraCount > 0 ? 'on' : ''}`} onClick={() => setMore(!more)}>
        <Filter size={14} />
        {more ? '收起' : extraCount > 0 ? `更多 (${extraCount})` : '更多'}
      </button>
      {hasAny && (
        <button type="button" className="btn tiny" onClick={() => set(EMPTY_MOVE_FILTERS)}>
          重置
        </button>
      )}
      {more && (
        <>
          <Search value={f.brand} onChange={(brand) => set({ brand })} placeholder="品牌全称" />
          {(groups.data?.rows.length ?? 0) > 0 && (
            <Pick
              aria-label="类别"
              value={f.category}
              empty="全部类别"
              onChange={(category) => set({ category })}
              options={(groups.data?.rows ?? []).map((c: Row): [number, string] => [c.id, c.name])}
            />
          )}
          {(people.data?.rows.length ?? 0) > 0 && (
            <Pick
              aria-label="制单人"
              value={f.account}
              empty="全部制单人"
              onChange={(account) => set({ account })}
              options={(people.data?.rows ?? []).map((m: Row): [number, string] => [m.account, m.active === false ? `${m.name}（停用）` : m.name])}
            />
          )}
          {canParty && (
            <>
              {canCustomer && canSupplier && (
                <Pick
                  aria-label="往来类型"
                  value={partyKind}
                  onChange={(kind) => set({ party_kind: kind, party: '', party_name: '' })}
                  options={PARTY_KINDS}
                />
              )}
              <Combo
                text={f.party_name || (f.party ? `往来 #${f.party}` : '')}
                placeholder={partyKind === 'supplier' ? '全部供应商' : '全部客户'}
                load={(q, opt) => ['/parties', { kind: partyKind, q, size: opt.size }]}
                show={(r) => r.name}
                onPick={(r) => set({ party: String(r.id), party_name: r.name, party_kind: partyKind })}
                onClear={() => set({ party: '', party_name: '' })}
              />
            </>
          )}
        </>
      )}
    </div>
  )
}

export function MoveSums({ d, hasProduct, showCost }: { d: Row; hasProduct: boolean; showCost: boolean }) {
  const note = showCost && d.after_cost_note ? String(d.after_cost_note) : ''
  if (!d.count && !note) return null
  return (
    <div className="sums">
      {d.count > 0 && <span>共 <b>{d.count}</b> 条</span>}
      {d.count > 0 && hasProduct && (
        <>
          <span>进 <b>{qty(d.came)}</b>{showCost && hasVal(d.came_cost) && <>（{money(d.came_cost)}）</>}</span>
          <span>出 <b>{qty(d.went)}</b>{showCost && hasVal(d.went_cost) && <>（{money(d.went_cost)}）</>}</span>
        </>
      )}
      {d.count > 0 && <span className="mute">商品档案备注为当前资料，非历史单据行备注</span>}
      {note && <span className="soft">{note}</span>}
    </div>
  )
}

export function moveColumns(showCost: boolean, afterCostNote?: string): Column[] {
  const tip = afterCostNote || '多仓或限仓流水无法精确重建单仓结存成本'
  return [
    { title: '时间', show: (r) => <>{time(r.at)}<span className="sub">单据日期 {r.date}</span></> },
    { title: '业务', show: (r) => <>{r.name}{(r.no || r.maker_name) && <span className="sub">{[r.no, r.maker_name].filter(Boolean).join(' · ')}</span>}</> },
    {
      title: '商品',
      show: (r) => (
        <div className="with-thumb">
          <MoveThumb id={r.image} alt={r.product_name ?? ''} />
          <div>
            {r.product_name}
            <span className="sub">{[r.spec, r.brand, r.category_name, r.code].filter(Boolean).join(' · ')}</span>
          </div>
        </div>
      ),
    },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '往来单位', show: (r) => r.party_name },
    { title: '数量', num: true, show: (r) => <span className={`strong ${big(r.qty).lt(0) ? 'bad-text' : 'ok-text'}`}>{big(r.qty).gt(0) && '+'}{qty(r.qty)} {r.unit}</span> },
    { title: '结存', num: true, show: (r) => `${qty(r.after)} ${r.unit}` },
    { title: '单位成本', num: true, hide: !showCost, show: (r) => (hasVal(r.unit_cost) ? price(r.unit_cost) : '') },
    { title: '金额', num: true, hide: !showCost, show: (r) => (hasVal(r.cost) ? money(r.cost) : '') },
    { title: '结存成本', num: true, hide: !showCost, show: (r) => (hasVal(r.after_cost) ? money(r.after_cost) : <span className="mute" title={tip}>—</span>) },
    { title: '单据备注', show: (r) => (r.note ? <span className="soft">{r.note}</span> : '') },
    { title: '商品档案备注', show: (r) => (r.product_note ? <span className="soft">{r.product_note}</span> : '') },
  ]
}

export function MoveCard({ r, showCost }: { r: Row; showCost: boolean }) {
  const showRowCost = showCost && hasVal(r.cost)
  return (
    <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
      <MoveThumb id={r.image} alt={r.product_name ?? ''} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="line">
          <b className="ell">{r.product_name}{r.spec ? ` ${r.spec}` : ''}</b>
          <span className={`n strong ${big(r.qty).lt(0) ? 'bad-text' : 'ok-text'}`}>{big(r.qty).gt(0) && '+'}{qty(r.qty)} {r.unit}</span>
        </div>
        <div className="line soft">
          <small className="ell">{[r.name, r.party_name, r.maker_name].filter(Boolean).join(' · ')}</small>
          <small className="n">结存 {qty(r.after)} {r.unit}</small>
        </div>
        <div className="line mute">
          <small className="ell">{[r.no, r.warehouse_name, r.brand, r.category_name].filter(Boolean).join(' · ')}</small>
          <small className="n">{time(r.at)}</small>
        </div>
        {showRowCost && (
          <div className="line mute">
            <small className="n">
              {hasVal(r.unit_cost) ? <>单价 <span className="soft">{price(r.unit_cost)}</span> · </> : null}
              金额 <span className="soft">{money(r.cost)}</span>
            </small>
            <small className="n">结存成本 <span className="soft">{hasVal(r.after_cost) ? money(r.after_cost) : '—'}</span></small>
          </div>
        )}
        {r.note && <div className="mute ell"><small>单据备注：{r.note}</small></div>}
        {r.product_note && <div className="mute ell"><small>商品档案备注：{r.product_note}</small></div>}
      </div>
    </div>
  )
}
