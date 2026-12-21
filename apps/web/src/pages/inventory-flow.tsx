import { Download } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { download, useGet, type Row } from '../api'
import { big, money, qty } from '../format'
import { KINDS } from '../kinds'
import { useMe } from '../session'
import { Combo, Empty, List, Page, Pick, Range, Search, useFilters, useNarrow, useSubmit, type Column } from '../ui'
import { InventoryMatrix } from './inventory-matrix'
import { ProductThumb } from '../features/ProductThumb'
import './inventory-matrix.css'
import './reports.css'

type Group = 'product' | 'kind' | 'matrix'

const GROUPS: [Group, string][] = [
  ['product', '按商品'],
  ['kind', '按来源'],
  ['matrix', '按商品分来源'],
]

const EXTRA_LABELS: Record<string, string> = {
  fix: '成本尾差',
  opening: '期初入库',
  retail: '零售收银',
  retail_return: '零售退货',
  exchange: '积分兑换',
  assemble: '组装单',
  disassemble: '拆卸单',
}

const signedQty = (v: string | number | null | undefined) => (big(v).gt(0) ? `+${qty(v)}` : qty(v))
const toneOf = (v: string | number | null | undefined) => (big(v).gt(0) ? 'ok-text' : big(v).lt(0) ? 'bad-text' : '')
const labelOf = (r: Row) => r.name || KINDS[r.kind]?.name || EXTRA_LABELS[r.kind] || r.kind

function movesUrl(params: Record<string, string>) {
  const s = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v) s.set(k, v)
  const q = s.toString()
  return `/stock/moves${q ? `?${q}` : ''}`
}

export default function InventoryFlow() {
  const { today, cost, company } = useMe()
  const small = useNarrow()
  const [f, set, page] = useFilters({
    group: 'product',
    since: today.slice(0, 8) + '01',
    until: today,
    warehouse: '',
    category: '',
    brand: '',
    product: '',
    product_name: '',
    maker: '',
    note: '',
    show_all: '',
    q: '',
  })
  const group: Group = f.group === 'kind' || f.group === 'matrix' ? f.group : 'product'
  const byKind = group === 'kind'
  const byMatrix = group === 'matrix'
  const showAll = f.show_all === '1' || f.show_all === 'true'
  const noteTrim = f.note.trim()
  const hasDocFilter = Boolean(f.maker || noteTrim)

  const baseAsk = {
    group,
    since: f.since || '2000-01-01',
    until: f.until || today,
    warehouse: f.warehouse,
    category: f.category,
    brand: f.brand,
    product: f.product,
    maker: f.maker,
    note: f.note,
    show_all: !byKind && showAll ? 'true' : '',
    q: f.q,
  }
  const ask = { ...baseAsk, page, size: 50 }
  const data = useGet('/reports/inventory', ask, { keep: false })
  const homes = useGet('/warehouses')
  const categories = useGet('/categories')
  const people = useGet('/members')
  const d = data.data
  const members: Row[] = people.data?.rows ?? []
  const makerName = f.maker ? (members.find((m) => String(m.account) === f.maker)?.name ?? '') : ''
  const docFilterParts = [
    f.maker ? `制单人：${makerName || '指定制单人'}` : '',
    noteTrim ? `单据备注：${noteTrim}` : '',
  ].filter(Boolean)
  const docFilterSummary = hasDocFilter
    ? `按本期单据筛选商品（${docFilterParts.join('、')}）。收发和结存仍包含所选仓库内的全部可见流水。`
    : ''
  const hasFilter = Boolean(f.warehouse || f.category || f.brand || f.product || f.maker || noteTrim || f.q || showAll)

  const [brandList, setBrandList] = useState<string[]>([])
  useEffect(() => {
    setBrandList([])
  }, [company.id])
  useEffect(() => {
    if (Array.isArray(d?.brands)) setBrandList(d.brands)
  }, [d?.brands])
  const brandOpts = f.brand && !brandList.includes(f.brand) ? [f.brand, ...brandList] : brandList

  const [save, busy] = useSubmit(() => download('/export/inventory', baseAsk))

  const hasMoney = (v: unknown): v is string | number => cost && v !== undefined && v !== null && v !== ''
  const showCost = cost && (!d || hasMoney(d.close_amount))
  const hasStats = !!d && (
    d.count > 0 ||
    !big(d.open_qty).eq(0) ||
    !big(d.close_qty).eq(0) ||
    (hasMoney(d.open_amount) && (!big(d.open_amount).eq(0) || !big(d.close_amount).eq(0)))
  )

  const netQty = d ? big(d.close_qty).minus(d.open_qty).toString() : '0'
  const netAmount = d && hasMoney(d.close_amount) && hasMoney(d.open_amount) ? big(d.close_amount).minus(d.open_amount).toString() : undefined

  const productCols: Column[] = [
    {
      title: '商品',
      show: (r) => (
        <div className="with-thumb">
          <ProductThumb id={r.image} />
          <div style={{ minWidth: 0 }}>
            {r.name}
            <span className="sub">{[r.spec, r.code, r.category_name, r.brand, r.unit].filter(Boolean).join(' · ')}</span>
          </div>
        </div>
      ),
    },
    { title: '期初数量', num: true, show: (r) => qty(r.open_qty) },
    { title: '期初金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.open_amount) ? money(r.open_amount) : '') },
    { title: '入库数量', num: true, show: (r) => (big(r.in_qty).eq(0) ? '0' : <span className="ok-text">{qty(r.in_qty)}</span>) },
    { title: '入库金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.in_amount) ? money(r.in_amount) : '') },
    { title: '出库数量', num: true, show: (r) => qty(r.out_qty) },
    { title: '出库金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.out_amount) ? money(r.out_amount) : '') },
    { title: '调整数量', num: true, show: (r) => (big(r.adjust_qty).eq(0) ? '0' : <span className={toneOf(r.adjust_qty)}>{signedQty(r.adjust_qty)}</span>) },
    { title: '调整金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.adjust_amount) ? <span className={toneOf(r.adjust_amount)}>{money(r.adjust_amount)}</span> : '') },
    { title: '期末数量', num: true, show: (r) => <span className={`strong ${big(r.close_qty).lt(0) ? 'bad-text' : ''}`}>{qty(r.close_qty)}</span> },
    { title: '期末金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.close_amount) ? <span className={`strong ${big(r.close_amount).lt(0) ? 'bad-text' : ''}`}>{money(r.close_amount)}</span> : '') },
  ]

  const kindCols: Column[] = [
    { title: '业务来源', show: (r) => <>{labelOf(r)}{r.kind === 'fix' && <span className="sub">企业级成本调整，不归属单仓</span>}</> },
    { title: '单数', num: true, show: (r) => r.docs },
    { title: '入库数量', num: true, show: (r) => (big(r.in_qty).eq(0) ? '' : <span className="ok-text">{qty(r.in_qty)}</span>) },
    { title: '入库金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.in_amount) && !big(r.in_amount).eq(0) ? money(r.in_amount) : '') },
    { title: '出库数量', num: true, show: (r) => (big(r.out_qty).eq(0) ? '' : qty(r.out_qty)) },
    { title: '出库金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.out_amount) && !big(r.out_amount).eq(0) ? money(r.out_amount) : '') },
    { title: '调整数量', num: true, show: (r) => (big(r.adjust_qty).eq(0) ? '' : <span className={toneOf(r.adjust_qty)}>{signedQty(r.adjust_qty)}</span>) },
    { title: '调整金额', num: true, hide: !showCost, show: (r) => (hasMoney(r.adjust_amount) && !big(r.adjust_amount).eq(0) ? <span className={toneOf(r.adjust_amount)}>{money(r.adjust_amount)}</span> : '') },
    { title: '净变动数', num: true, show: (r) => <span className={`strong ${toneOf(r.net_qty)}`}>{signedQty(r.net_qty)}</span> },
    { title: '净变动额', num: true, hide: !showCost, show: (r) => (hasMoney(r.net_amount) ? <span className={`strong ${toneOf(r.net_amount)}`}>{money(r.net_amount)}</span> : '') },
  ]

  const productFoot = d && d.count > 0 ? [
    '全期合计',
    qty(d.open_qty),
    hasMoney(d.open_amount) ? money(d.open_amount) : '',
    qty(d.in_qty),
    hasMoney(d.in_amount) ? money(d.in_amount) : '',
    qty(d.out_qty),
    hasMoney(d.out_amount) ? money(d.out_amount) : '',
    signedQty(d.adjust_qty),
    hasMoney(d.adjust_amount) ? money(d.adjust_amount) : '',
    qty(d.close_qty),
    hasMoney(d.close_amount) ? money(d.close_amount) : '',
  ] : undefined

  const kindFoot = d && d.count > 0 ? [
    '全期合计',
    '',
    qty(d.in_qty),
    hasMoney(d.in_amount) ? money(d.in_amount) : '',
    qty(d.out_qty),
    hasMoney(d.out_amount) ? money(d.out_amount) : '',
    signedQty(d.adjust_qty),
    hasMoney(d.adjust_amount) ? money(d.adjust_amount) : '',
    signedQty(netQty),
    hasMoney(netAmount) ? money(netAmount) : '',
  ] : undefined

  const moveFilters = {
    since: ask.since,
    until: ask.until,
    warehouse: f.warehouse,
    category: f.category,
    brand: f.brand,
    product: f.product,
    name: f.product_name,
    product_q: f.q,
    account: f.maker,
    doc_note: noteTrim,
  }

  return (
    <Page
      title="商品收发分析"
      actions={
        <>
          <Link className="btn" to={movesUrl(moveFilters)}>{hasDocFilter ? '查匹配流水' : '收发明细'}</Link>
          <button
            type="button"
            className="btn"
            aria-label="导出"
            disabled={busy || data.isFetching || !d || !!data.error}
            onClick={() => save()}
          >
            <Download size={16} />
            {!small && (busy ? '导出中…' : '导出')}
          </button>
        </>
      }
    >
      <div className="filters card report-period" style={{ marginBottom: 16 }}>
        <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
        <div className="chips" role="tablist" aria-label="汇总方式">
          {GROUPS.map(([v, t]) => (
            <button key={v} type="button" role="tab" aria-selected={group === v} className={`chip ${group === v ? 'on' : ''}`} onClick={() => set({ group: v })}>{t}</button>
          ))}
        </div>
        {(homes.data?.rows.length ?? 0) > 1 && (
          <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />
        )}
        {(categories.data?.rows.length ?? 0) > 0 && (
          <Pick aria-label="分类" value={f.category} empty="全部分类" onChange={(category) => set({ category })} options={categories.data.rows.map((c: Row) => [c.id, c.name])} />
        )}
        {brandOpts.length > 0 && (
          <Pick aria-label="品牌" value={f.brand} empty="全部品牌" onChange={(brand) => set({ brand })} options={brandOpts.map((b) => [b, b])} />
        )}
        {members.length > 0 && (
          <Pick
            aria-label="制单人"
            value={f.maker}
            empty="全部制单人"
            onChange={(maker) => set({ maker })}
            options={members.map((m: Row): [number, string] => [m.account, m.active === false ? `${m.name}（已停用）` : m.name])}
          />
        )}
        <Combo
          text={f.product_name}
          placeholder="全部商品"
          load={(q, more) => ['/products', { q, size: more.size }]}
          show={(r) => <span>{r.name} <small className="mute">{r.spec}</small></span>}
          onPick={(r) => set({ product: String(r.id), product_name: r.name })}
          onClear={() => set({ product: '', product_name: '' })}
        />
        <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、编号、条码、拼音" />
        <Search value={f.note} onChange={(note) => set({ note })} placeholder="搜可见单据备注" />
        {!byKind && (
          <label className="check inv-all-check">
            <input
              type="checkbox"
              checked={showAll}
              onChange={(e) => set({ show_all: e.target.checked ? '1' : '' })}
            />
            <span>全量显示（含零库存无发生）</span>
          </label>
        )}
        {hasFilter && (
          <button
            type="button"
            className="btn tiny"
            onClick={() => set({ warehouse: '', category: '', brand: '', product: '', product_name: '', maker: '', note: '', q: '', show_all: '' })}
          >
            清空筛选
          </button>
        )}
      </div>

      {data.error?.status === 403 ? (
        <div className="card"><Empty text={data.error.message} /></div>
      ) : (
        <>
          {hasStats && (
            <div className="stats" style={{ marginBottom: 16 }}>
              <div className="stat">
                <span>期初</span>
                <b>{qty(d.open_qty)}</b>
                {hasMoney(d.open_amount) && <small>金额 {money(d.open_amount)}</small>}
              </div>
              <div className="stat">
                <span>本期入库</span>
                <b className={big(d.in_qty).gt(0) ? 'ok-text' : ''}>{qty(d.in_qty)}</b>
                {hasMoney(d.in_amount) && <small>金额 {money(d.in_amount)}</small>}
              </div>
              <div className="stat">
                <span>本期出库</span>
                <b>{qty(d.out_qty)}</b>
                {hasMoney(d.out_amount) && <small>金额 {money(d.out_amount)}</small>}
              </div>
              <div className="stat">
                <span>本期调整</span>
                <b className={toneOf(d.adjust_qty)}>{signedQty(d.adjust_qty)}</b>
                {hasMoney(d.adjust_amount) && <small>金额 {money(d.adjust_amount)}</small>}
              </div>
              <div className="stat">
                <span>期末</span>
                <b className={big(d.close_qty).lt(0) ? 'bad-text' : ''}>{qty(d.close_qty)}</b>
                {hasMoney(d.close_amount) && <small>金额 {money(d.close_amount)}</small>}
              </div>
            </div>
          )}

          <div className="card">
            {byMatrix ? (
              <InventoryMatrix
                data={data}
                showCost={showCost}
                showAll={showAll}
                hasDocFilter={hasDocFilter}
                docFilterSummary={docFilterSummary}
                since={ask.since}
                until={ask.until}
                warehouse={f.warehouse}
                onPage={(n) => set({ page: String(n) })}
                movesUrl={movesUrl}
              />
            ) : (
              <>
                {d && (hasStats || hasDocFilter) && (
                  <div className="sums">
                    <span>共 <b>{d.count}</b> {byKind ? '种来源' : '种商品'}</span>
                    {!byKind && showAll && <span>{hasDocFilter ? '全量仅限命中商品' : '已含零库存无发生在用商品'}</span>}
                    {docFilterSummary && <span>{docFilterSummary}</span>}
                    {showCost && d.includes_fix !== undefined && (
                      <span>{d.includes_fix ? '全部仓库的金额含企业成本尾差' : '按仓口径：不含企业级成本尾差'}</span>
                    )}
                  </div>
                )}
                <List
                  data={data}
                  dense
                  columns={byKind ? kindCols : productCols}
                  foot={byKind ? kindFoot : productFoot}
                  onPage={(n) => set({ page: String(n) })}
                  empty={
                    hasDocFilter
                      ? '本期可见单据中没有命中符合条件的商品'
                      : byKind
                        ? '这段时间没有出入库业务'
                        : (showAll ? '没有符合条件的商品' : '这段时间没有期初或出入库记录')
                  }
                  to={(r) => (
                    byKind
                      ? (r.kind === 'fix' ? null : movesUrl({ ...moveFilters, source: r.kind, match_products: hasDocFilter ? '1' : '' }))
                      : movesUrl({ product: String(r.id), name: r.name, since: ask.since, until: ask.until, warehouse: f.warehouse })
                  )}
                  card={(r) => (
                    byKind ? (
                      <>
                        <div className="line">
                          <b className="ell">{labelOf(r)}</b>
                          <span className={`n strong ${toneOf(r.kind === 'fix' && hasMoney(r.net_amount) ? r.net_amount : r.net_qty)}`}>
                            {r.kind === 'fix' && hasMoney(r.net_amount) ? money(r.net_amount) : signedQty(r.net_qty)}
                          </span>
                        </div>
                        <div className="line soft">
                          <small>{r.kind === 'fix' ? '企业级调整，不归属单仓' : `${r.docs} 张单`}</small>
                          <small className="n">入 {qty(r.in_qty)} · 出 {qty(r.out_qty)}{!big(r.adjust_qty).eq(0) ? ` · 调 ${signedQty(r.adjust_qty)}` : ''}</small>
                        </div>
                        {hasMoney(r.net_amount) && (
                          <div className="mute" style={{ marginTop: 3 }}>
                            <small className="n">
                              入额 {money(r.in_amount)} · 出额 {money(r.out_amount)}
                              {!big(r.adjust_amount).eq(0) ? ` · 调额 ${money(r.adjust_amount)}` : ''}
                              {' · '}净额 <span className="soft">{money(r.net_amount)}</span>
                            </small>
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
                        <ProductThumb id={r.image} />
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div className="line">
                            <b className="ell">{r.name}{r.spec ? ` ${r.spec}` : ''}</b>
                            <span className={`n strong ${big(r.close_qty).lt(0) ? 'bad-text' : ''}`}>期末 {qty(r.close_qty)}{r.unit}</span>
                          </div>
                          {(r.category_name || r.brand || r.code) && (
                            <div className="soft">
                              <small className="ell">{[r.code, r.category_name, r.brand].filter(Boolean).join(' · ')}</small>
                            </div>
                          )}
                          <div className="soft" style={{ marginTop: 3 }}>
                            <small className="n">期初 {qty(r.open_qty)} · 入 {qty(r.in_qty)} · 出 {qty(r.out_qty)}{!big(r.adjust_qty).eq(0) ? ` · 调 ${signedQty(r.adjust_qty)}` : ''}</small>
                          </div>
                          {hasMoney(r.close_amount) && (
                            <div className="mute" style={{ marginTop: 3 }}>
                              <small className="n">
                                期初额 {money(r.open_amount)} · 入额 {money(r.in_amount)} · 出额 {money(r.out_amount)}
                                {!big(r.adjust_amount).eq(0) ? ` · 调额 ${money(r.adjust_amount)}` : ''}
                                {' · '}期末额 <span className="soft strong">{money(r.close_amount)}</span>
                              </small>
                            </div>
                          )}
                        </div>
                      </div>
                    )
                  )}
                />
              </>
            )}
          </div>
        </>
      )}
    </Page>
  )
}
