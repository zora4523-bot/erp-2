import { Download, Package } from 'lucide-react'
import type { ReactNode } from 'react'
import { download, useFile, useGet, type Row } from '../api'
import { big, money, price, qty } from '../format'
import { useMe } from '../session'
import { Badge, List, Page, Pick, Range, Search, useFilters, useSubmit, type Column } from '../ui'
import './reports.css'

type Group = 'product' | 'day' | 'month'

type CompareMetrics = {
  buy_docs: number
  buy_qty: string
  buy_return_qty: string
  buy_net_qty: string
  buy_return_rate: string | null
  buy_gross_amount: string
  buy_return_amount: string
  buy_avg_price: string | null
  buy_net_amount: string
  sale_docs: number
  sale_qty: string
  sale_return_qty: string
  sale_net_qty: string
  sale_return_rate: string | null
  sale_gross_amount: string
  sale_return_amount: string
  sale_avg_price: string | null
  sale_net_amount: string
  sale_cost: string
  gross_profit: string
  gross_margin: string | null
}

type CompareRow = CompareMetrics & {
  key: number | string
  name: string
  code: string
  spec: string
  brand?: string
  unit: string
  image?: number | null
  stock?: string
}

type CompareResponse = {
  rows: CompareRow[]
  totals: CompareMetrics
  basis: { unit: string; amount: string; cost: string; note: string }
  page: number
  size: number
  count: number
  group: Group
  stock?: string
}

const GROUPS: [Group, string][] = [['product', '按商品'], ['day', '按天'], ['month', '按月']]
const rate = (v: string | null | undefined) => (v === null || v === undefined || v === '' ? '—' : `${big(v).times(100).toFixed(1)}%`)
const avg = (v: string | null | undefined) => (v === null || v === undefined || v === '' ? '—' : price(v))
const signed = (v: string, strong = false) => <span className={`${strong ? 'strong ' : ''}${big(v).lt(0) ? 'bad-text' : ''}`}>{money(v)}</span>
const numQty = (v: string, strong = false) => (
  big(v).eq(0) && !strong
    ? <span className="mute">0</span>
    : <span className={`${strong ? 'strong ' : ''}${big(v).lt(0) ? 'bad-text' : ''}`}>{qty(v)}</span>
)

function tagOf(r: CompareMetrics): [string, string] | null {
  const noBuy = big(r.buy_qty).eq(0) && big(r.buy_return_qty).eq(0)
  const noSale = big(r.sale_qty).eq(0) && big(r.sale_return_qty).eq(0)
  const onlyReturn = big(r.buy_qty).eq(0) && big(r.sale_qty).eq(0) && (big(r.buy_return_qty).gt(0) || big(r.sale_return_qty).gt(0))
  if (onlyReturn) return ['warn', '仅退货']
  if (noSale && big(r.buy_qty).gt(0)) return ['', '只进未销']
  if (noBuy && big(r.sale_qty).gt(0)) return ['main', '只销未进']
  return null
}

const pair = (sale: ReactNode, purchase: ReactNode) => (
  <><div>{sale}</div><div className="soft">{purchase}</div></>
)

const figures: [string, (r: CompareMetrics) => ReactNode][] = [
  ['业务', () => pair('销售', '进货')],
  ['原量', r => pair(qty(r.sale_qty), qty(r.buy_qty))],
  ['退货量', r => pair(qty(r.sale_return_qty), qty(r.buy_return_qty))],
  ['净量', r => pair(numQty(r.sale_net_qty, true), numQty(r.buy_net_qty, true))],
  ['退货率', r => pair(rate(r.sale_return_rate), rate(r.buy_return_rate))],
  ['均价', r => pair(avg(r.sale_avg_price), avg(r.buy_avg_price))],
  ['净额', r => pair(signed(r.sale_net_amount, true), signed(r.buy_net_amount, true))],
  ['销售成本', r => signed(r.sale_cost)],
  ['毛利 / 毛利率', r => pair(signed(r.gross_profit, true), rate(r.gross_margin))],
]

function Thumb({ id }: { id: number | null | undefined }) {
  const fileId = id ?? null
  const src = useFile(fileId)
  return fileId && src
    ? <img className="thumb" src={src} alt="" loading="lazy" />
    : <span className="thumb" aria-hidden="true"><Package size={18} /></span>
}

function Side({ row: r, side }: { row: CompareRow; side: 'sale' | 'buy' }) {
  return (
    <div style={{ marginTop: 8 }}>
      <div className="line">
        <span>{side === 'sale' ? '销售' : '进货'}净额</span>
        {signed(r[`${side}_net_amount`], true)}
      </div>
      <div className="line soft">
        <small>原量 {qty(r[`${side}_qty`])}　退货 {qty(r[`${side}_return_qty`])}</small>
        <small>净量 {qty(r[`${side}_net_qty`])}</small>
      </div>
      <div className="line soft">
        <small>退货率 {rate(r[`${side}_return_rate`])}</small>
        <small>均价 {avg(r[`${side}_avg_price`])}</small>
      </div>
    </div>
  )
}

export default function TradeCompare() {
  const { today, can } = useMe()
  const canStock = can('stock.view')
  const [f, set, page] = useFilters({
    group: 'product',
    since: today.slice(0, 8) + '01',
    until: today,
    warehouse: '',
    category: '',
    brand: '',
    maker: '',
    note: '',
    q: '',
  })
  const group: Group = f.group === 'day' || f.group === 'month' ? f.group : 'product'
  const ask = {
    group,
    since: f.since || '2000-01-01',
    until: f.until || today,
    warehouse: f.warehouse,
    category: f.category,
    brand: f.brand,
    maker: f.maker,
    note: f.note,
    q: f.q,
  }
  const data = useGet<CompareResponse>('/reports/compare', { ...ask, page, size: 50 }, { keep: false })
  const homes = useGet('/warehouses'), groups = useGet('/categories'), people = useGet('/members')
  const [save, busy] = useSubmit(() => download('/export/compare', ask))
  const d = data.data, t = d?.totals
  const members: Row[] = people.data?.rows ?? []
  const isProduct = group === 'product'
  const showStock = isProduct && canStock && d?.stock !== undefined
  const what = group === 'day' ? '日期' : group === 'month' ? '月份' : '商品'
  const hasFilter = Boolean(f.warehouse || f.category || f.brand || f.maker || f.note || f.q)
  const canExport = !busy && !data.isFetching && !!d && !data.error

  const stockCell = (r: CompareRow) => {
    if (r.stock === undefined) return <span className="mute">—</span>
    const v = big(r.stock)
    const cls = v.lt(0) ? 'strong bad-text' : v.eq(0) ? 'mute' : 'strong'
    return <span className={cls}>{qty(r.stock)}{r.unit ? ` ${r.unit}` : ''}</span>
  }

  const columns: Column[] = [
    {
      title: what,
      show: (row) => {
        const r = row as CompareRow
        const tag = tagOf(r)
        const info = (
          <div style={{ minWidth: 0 }}>
            <div className="row" style={{ gap: 6, flexWrap: 'nowrap' }}>
              <span className="strong">{r.name}</span>
              {tag && <Badge tone={tag[0]}>{tag[1]}</Badge>}
            </div>
            {isProduct
              ? (r.brand || r.spec || r.code || r.unit) && <span className="sub">{[r.brand, r.spec, r.code, r.unit].filter(Boolean).join(' · ')}</span>
              : <span className="sub">销 {r.sale_docs} 单 · 进 {r.buy_docs} 单</span>}
          </div>
        )
        return isProduct ? <div className="with-thumb"><Thumb id={r.image} />{info}</div> : info
      },
    },
    ...figures.map(([title, cell], i) => ({ title, num: i !== 0, show: (row: Row) => cell(row as CompareRow) })),
    ...(showStock ? [{ title: '当前库存', num: true, show: (row: Row) => stockCell(row as CompareRow) }] : []),
  ]
  const foot: ReactNode[] | undefined = d && t
    ? [
        `合计（${d.count} 项）`,
        ...figures.map(([, cell]) => cell(t)),
        ...(showStock ? [d.stock !== undefined ? numQty(d.stock, !big(d.stock).eq(0)) : <span className="mute">—</span>] : []),
      ]
    : undefined

  return (
    <Page
      title="进销对比分析"
      actions={
        <button type="button" className="btn" aria-label="导出" disabled={!canExport} onClick={() => save()}>
          <Download size={16} />
          {busy ? '导出中…' : '导出'}
        </button>
      }
    >
      <div className="filters card report-period" style={{ marginBottom: 16 }}>
        <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
        <Pick aria-label="怎么汇总" value={group} onChange={(v) => set({ group: v })} options={GROUPS} />
        {(homes.data?.rows.length ?? 0) > 1 && (
          <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />
        )}
        {(groups.data?.rows.length ?? 0) > 0 && (
          <Pick aria-label="分类" value={f.category} empty="全部分类" onChange={(category) => set({ category })} options={groups.data.rows.map((c: Row) => [c.id, c.name])} />
        )}
        {members.length > 0 && (
          <Pick
            aria-label="制单人"
            value={f.maker}
            empty="全部制单人"
            onChange={(maker) => set({ maker })}
            options={members.map((m: Row) => [m.account, m.active === false ? `${m.name}（已停用）` : m.name])}
          />
        )}
        <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜商品名称、编号、规格、条码或拼音" />
        <Search value={f.brand} onChange={(brand) => set({ brand })} placeholder="按品牌筛选" />
        <Search value={f.note} onChange={(note) => set({ note })} placeholder="搜单据或行备注" />
        {hasFilter && (
          <button
            type="button"
            className="btn tiny"
            onClick={() => set({ warehouse: '', category: '', brand: '', maker: '', note: '', q: '' })}
          >
            清空筛选
          </button>
        )}
      </div>

      {d && t && d.count > 0 && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <div className="stat">
            <span>销售净额</span>
            <b className={big(t.sale_net_amount).lt(0) ? 'bad-text' : ''}>{money(t.sale_net_amount)}</b>
            <small>原 {qty(t.sale_qty)} / 退 {qty(t.sale_return_qty)} / 净 {qty(t.sale_net_qty)}</small>
            <small>退货率 {rate(t.sale_return_rate)} · 均价 {avg(t.sale_avg_price)}</small>
          </div>
          <div className="stat">
            <span>进货净额</span>
            <b className={big(t.buy_net_amount).lt(0) ? 'bad-text' : ''}>{money(t.buy_net_amount)}</b>
            <small>原 {qty(t.buy_qty)} / 退 {qty(t.buy_return_qty)} / 净 {qty(t.buy_net_qty)}</small>
            <small>退货率 {rate(t.buy_return_rate)} · 均价 {avg(t.buy_avg_price)}</small>
          </div>
          <div className="stat">
            <span>销售成本</span>
            <b>{money(t.sale_cost)}</b>
            <small>含退货冲回</small>
            <small>销售 {t.sale_docs} 单 · 进货 {t.buy_docs} 单</small>
          </div>
          <div className="stat">
            <span>销售毛利</span>
            <b className={big(t.gross_profit).lt(0) ? 'bad-text' : ''}>{money(t.gross_profit)}</b>
            <small>毛利率 {rate(t.gross_margin)}</small>
            <small>按所选期间合计</small>
          </div>
        </div>
      )}

      <div className="card">
        <div className="sums">
          <details><summary style={{ cursor: 'pointer' }}>查看数量、均价和毛利的计算方式</summary>
            <div style={{ paddingTop: 6 }}>
              {d?.basis?.note}
              {showStock && '当前库存为所选仓与有权库存仓交集的最新基本单位结存，不随日期区间回溯。'}
            </div>
          </details>
        </div>
        <List
          data={data}
          columns={columns}
          foot={foot}
          dense
          onPage={(n) => set({ page: String(n) })}
          empty={hasFilter ? '没有符合筛选条件的进销数据' : '这段时间没有进销数据'}
          card={(row) => {
            const r = row as CompareRow
            const tag = tagOf(r)
            const u = isProduct && r.unit ? r.unit : ''
            const head = (
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="line">
                  <div className="row" style={{ gap: 6, flexWrap: 'nowrap', minWidth: 0 }}>
                    <b className="ell">{r.name}</b>
                    {tag && <Badge tone={tag[0]}>{tag[1]}</Badge>}
                  </div>
                  <span className={`amount ${big(r.gross_profit).lt(0) ? 'bad-text' : ''}`}>毛利 {money(r.gross_profit)}</span>
                </div>
                <div className="line soft">
                  <small className="ell">
                    {isProduct ? [r.brand, r.spec, r.code, u && `基本单位 ${u}`].filter(Boolean).join(' · ') : `销 ${r.sale_docs} 单 · 进 ${r.buy_docs} 单`}
                  </small>
                  <small className="n">成本 {money(r.sale_cost)} · 毛利率 {rate(r.gross_margin)}</small>
                </div>
                {showStock && r.stock !== undefined && (
                  <div className="line soft">
                    <small>当前库存</small>
                    <small className={`n ${big(r.stock).lt(0) ? 'bad-text strong' : big(r.stock).eq(0) ? 'mute' : 'strong'}`}>
                      {qty(r.stock)}{u ? ` ${u}` : ''}
                    </small>
                  </div>
                )}
              </div>
            )
            return (
              <>
                {isProduct ? <div className="with-thumb" style={{ alignItems: 'flex-start' }}><Thumb id={r.image} />{head}</div> : head}
                <Side row={r} side="sale" />
                <Side row={r} side="buy" />
              </>
            )
          }}
        />
      </div>
    </Page>
  )
}
