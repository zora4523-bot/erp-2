import { Download, Filter, Search as SearchIcon, X } from 'lucide-react'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Link } from 'react-router'
import { client, download, useFile, useGet, type Row } from '../api'
import { big, money, qty } from '../format'
import { useMe } from '../session'
import { Badge, Combo, Empty, List, Page, Pick, Range, useFilters, useNarrow, useSubmit, type Column } from '../ui'
import './reports.css'

type Side = 'sales' | 'purchases'
type Group = 'product' | 'party' | 'detail'

function FilterInput({
  value,
  onChange,
  placeholder,
  label,
  icon = false,
  style,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
  label: string
  icon?: boolean
  style?: CSSProperties
}) {
  const [text, setText] = useState(value)
  const composing = useRef(false)
  const sent = useRef(value)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const onChangeRef = useRef(onChange)
  onChangeRef.current = onChange

  const flush = (next: string) => {
    if (timer.current) {
      clearTimeout(timer.current)
      timer.current = null
    }
    if (next !== sent.current) {
      sent.current = next
      onChangeRef.current(next)
    }
  }

  const schedule = (next: string) => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = setTimeout(() => flush(next), 250)
  }

  useEffect(() => {
    if (!composing.current && value !== sent.current) {
      if (timer.current) {
        clearTimeout(timer.current)
        timer.current = null
      }
      sent.current = value
      setText(value)
    }
  }, [value])

  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current)
  }, [])

  return (
    <span className="search" style={style} data-filter-pending={text !== value || undefined}>
      {icon && <SearchIcon size={16} />}
      <input
        type="search"
        value={text}
        placeholder={placeholder}
        aria-label={label}
        onCompositionStart={() => {
          composing.current = true
          if (timer.current) {
            clearTimeout(timer.current)
            timer.current = null
          }
        }}
        onCompositionEnd={(e) => {
          composing.current = false
          const next = e.currentTarget.value
          setText(next)
          schedule(next)
        }}
        onChange={(e) => {
          const next = e.target.value
          setText(next)
          if (!composing.current) schedule(next)
        }}
        onBlur={() => {
          if (!composing.current) flush(text)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !composing.current && !e.nativeEvent.isComposing) {
            flush(text)
          }
        }}
      />
      {text && (
        <button
          type="button"
          aria-label={`清空${label}`}
          onClick={() => {
            composing.current = false
            setText('')
            flush('')
          }}
        >
          <X size={15} />
        </button>
      )}
    </span>
  )
}

function StatusBadge({ r, sale }: { r: Row; sale: boolean }) {
  if (r.closed) return <Badge>已终止</Badge>
  if (big(r.open_qty).eq(0)) return <Badge tone="ok">已完成</Badge>
  if (big(r.done_qty).gt(0)) return <Badge tone="warn">部分完成</Badge>
  return <Badge tone="main">{sale ? '待交' : '待收'}</Badge>
}

function QtyMoney({ q, amt, unit = '', strong = false, muteZero = false }: { q: string; amt: string; unit?: string; strong?: boolean; muteZero?: boolean }) {
  const zero = big(q).eq(0) && big(amt).eq(0)
  if (muteZero && zero) return <span className="mute">—</span>
  return (
    <>
      <span className={strong && big(q).gt(0) ? 'strong' : zero ? 'mute' : ''}>{qty(q)}{unit ? ` ${unit}` : ''}</span>
      <span className="sub">{money(amt)}</span>
    </>
  )
}

function imageIdOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null
}

function noteTextOf(value: unknown): string {
  return typeof value === 'string' && value.trim() ? value : ''
}

function OrderThumb({ id, scope }: { id: number; scope: string }) {
  const src = useFile(id)
  const [broken, setBroken] = useState(false)
  useEffect(() => {
    setBroken(false)
  }, [scope, id, src])
  if (!src || broken) return null
  return (
    <img
      key={`${scope}:${id}`}
      className="thumb"
      src={src}
      alt=""
      loading="lazy"
      onError={() => setBroken(true)}
    />
  )
}

function ProductCell({ r, meta, scope }: { r: Row; meta: string; scope: string }) {
  const imageId = imageIdOf(r.image)
  const note = noteTextOf(r.product_note)
  const body = (
    <div style={{ minWidth: 0 }}>
      <div>{r.name}</div>
      {meta && <span className="sub">{meta}</span>}
      {note && (
        <span className="sub ell" title={note} style={{ maxWidth: 320 }}>
          商品备注：{note}
        </span>
      )}
    </div>
  )
  if (imageId === null) return body
  return (
    <div className="with-thumb">
      <OrderThumb key={`${scope}:${imageId}`} id={imageId} scope={scope} />
      {body}
    </div>
  )
}

export default function OrderReport() {
  const { today, cost, own, company, can } = useMe()
  const small = useNarrow()
  const canReport = can('report.view')
  const canSales = canReport && can('sale.view')
  const canPurchases = canReport && can('buy.view') && cost
  const canStock = can('stock.view')
  const canPickMembers = can('member.edit') && !own && company.warehouses === null
  const allowed = canSales || canPurchases
  const defaultSide: Side = canSales ? 'sales' : 'purchases'

  const [f, set, page] = useFilters({
    side: defaultSide,
    group: 'product',
    since: today.slice(0, 8) + '01',
    until: today,
    warehouse: '',
    party: '',
    party_name: '',
    product: '',
    product_name: '',
    category: '',
    brand: '',
    product_q: '',
    product_note: '',
    maker: '',
    maker_q: '',
    salesman: '',
    salesman_q: '',
    q: '',
    open_only: '',
  })

  const side: Side = f.side === 'purchases' && canPurchases ? 'purchases' : f.side === 'sales' && canSales ? 'sales' : defaultSide
  const group: Group = f.group === 'party' || f.group === 'detail' ? f.group : 'product'
  const sale = side === 'sales'
  const openOnly = f.open_only === 'true'
  const doneLabel = sale ? '已交' : '已收'
  const openLabel = sale ? '待交' : '待收'
  const partyLabel = sale ? '客户' : '供应商'

  const advancedCount = [
    f.category,
    f.brand.trim(),
    f.product_q.trim(),
    f.maker,
    f.maker_q.trim(),
    sale ? f.salesman : '',
    sale ? f.salesman_q.trim() : '',
  ].filter(Boolean).length

  const [more, setMore] = useState(() => advancedCount > 0)
  const [resetTick, setResetTick] = useState(0)
  const companyScope = `${company.id}:${company.edition ?? 0}:${company.generation ?? 0}`
  const [activeScope, setActiveScope] = useState(companyScope)
  const scopeReady = activeScope === companyScope

  useEffect(() => {
    if (activeScope !== companyScope) {
      client.removeQueries({
        predicate: (q) => q.queryKey[0] === 'file' || q.queryKey[0] === '/reports/orders',
      })
      setActiveScope(companyScope)
    }
  }, [activeScope, companyScope])

  const queryParams = {
    side,
    group,
    since: f.since || undefined,
    until: f.until || undefined,
    warehouse: f.warehouse || undefined,
    party: f.party || undefined,
    product: f.product || undefined,
    category: f.category || undefined,
    brand: f.brand.trim() || undefined,
    product_q: f.product_q.trim() || undefined,
    product_note: f.product_note.trim() || undefined,
    maker: f.maker || undefined,
    maker_q: f.maker_q.trim() || undefined,
    salesman: sale ? (f.salesman || undefined) : undefined,
    salesman_q: sale ? (f.salesman_q.trim() || undefined) : undefined,
    q: f.q.trim() || undefined,
    open_only: openOnly ? 'true' : undefined,
  }

  const data = useGet(
    allowed && scopeReady ? '/reports/orders' : null,
    { ...queryParams, page, size: 50 },
    { keep: false },
  )
  const homes = useGet(allowed && scopeReady ? '/warehouses' : null)
  const categories = useGet(allowed && scopeReady && (more || !!f.category) ? '/categories' : null)
  const people = useGet(allowed && scopeReady && more && canPickMembers ? '/members' : null)
  const [exportExcel, exporting] = useSubmit(() => download('/export/orders', queryParams))

  const d = scopeReady ? data.data : undefined
  const showStock = canStock && (!d || d.stock !== undefined)
  const hasClosed = !!d && (big(d.closed_qty).gt(0) || big(d.closed_amount).gt(0))
  const exportDisabled = !scopeReady || exporting || data.isFetching || !d || !!data.error || d.count === 0

  if (!allowed) {
    return (
      <Page title="订单履约统计">
        <Empty text="你没有查看销售或进货订单报表的权限" />
      </Page>
    )
  }

  const switchSide = (next: Side) => {
    if (next !== side) {
      set({
        side: next,
        party: '',
        party_name: '',
        ...(next === 'purchases' ? { salesman: '', salesman_q: '' } : {}),
      })
    }
  }

  const clearAdvanced = () => {
    setResetTick((n) => n + 1)
    set({
      category: '',
      brand: '',
      product_q: '',
      maker: '',
      maker_q: '',
      salesman: '',
      salesman_q: '',
    })
  }

  const memberOptions: [number, string][] = (people.data?.rows ?? []).map((m: Row) => [
    m.account,
    m.active === false ? `${m.name}（已停用）` : m.name,
  ])

  const groups: [Group, string][] = [
    ['product', '按商品'],
    ['party', `按${partyLabel}`],
    ['detail', '按单行明细'],
  ]

  const stockCell = (r: Row, withUnit: boolean) => {
    const short = sale && group !== 'party' && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
    return <span className={short ? 'strong bad-text' : ''}>{qty(r.stock)}{withUnit ? ` ${r.unit}` : ''}</span>
  }

  const columns: Column[] = group === 'product'
    ? [
        {
          title: '商品',
          show: (r) => (
            <ProductCell
              r={r}
              meta={[r.spec, r.code, r.brand, r.category_name].filter(Boolean).join(' · ')}
              scope={companyScope}
            />
          ),
        },
        { title: '单数', num: true, show: (r) => r.docs },
        { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} unit={r.unit} /> },
        { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} unit={r.unit} /> },
        { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} unit={r.unit} strong /> },
        { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} unit={r.unit} muteZero /> },
        { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, true) },
      ]
    : group === 'party'
      ? [
          { title: partyLabel, show: (r) => <>{r.name}<span className="sub">{r.docs} 张单 · {r.products} 种商品</span></> },
          { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} /> },
          { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} /> },
          { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} strong /> },
          { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} muteZero /> },
          { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, false) },
        ]
      : [
          { title: '订单', show: (r) => <><Link to={`/doc/${r.doc}`}>{r.no}</Link><span className="sub">{r.date} · {r.warehouse_name}</span></> },
          { title: partyLabel, show: (r) => r.party_name },
          {
            title: sale ? '制单 / 业务' : '制单人',
            show: (r) => <>{r.maker_name || '—'}{sale && r.salesman_name && <span className="sub">业务 {r.salesman_name}</span>}</>,
          },
          {
            title: '商品',
            show: (r) => (
              <ProductCell
                r={r}
                meta={[r.spec, r.code, r.brand].filter(Boolean).join(' · ')}
                scope={companyScope}
              />
            ),
          },
          { title: '状态', show: (r) => <StatusBadge r={r} sale={sale} /> },
          { title: '原订', num: true, show: (r) => <QtyMoney q={r.order_qty} amt={r.order_amount} unit={r.unit} /> },
          { title: doneLabel, num: true, show: (r) => <QtyMoney q={r.done_qty} amt={r.done_amount} unit={r.unit} /> },
          { title: openLabel, num: true, show: (r) => <QtyMoney q={r.open_qty} amt={r.open_amount} unit={r.unit} strong /> },
          { title: '终止', num: true, hide: openOnly, show: (r) => <QtyMoney q={r.closed_qty} amt={r.closed_amount} unit={r.unit} muteZero /> },
          { title: '当前库存', num: true, hide: !showStock, show: (r) => stockCell(r, true) },
        ]

  const renderCard = (r: Row) => {
    if (group === 'product') {
      const short = sale && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
      const imageId = scopeReady ? imageIdOf(r.image) : null
      const productNote = noteTextOf(r.product_note)
      const body = (
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {qty(r.open_qty)}{r.unit}</span></div>
          <div className="line soft">
            <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
            <small>{money(r.open_amount)}</small>
          </div>
          <div className="line mute">
            <small className="ell">{[r.spec, r.brand, `${r.docs} 张单`, `原订 ${money(r.order_amount)}`].filter(Boolean).join(' · ')}</small>
            {showStock && <small className={short ? 'bad-text' : ''}>现存 {qty(r.stock)}{r.unit}</small>}
          </div>
          {productNote && (
            <div className="mute ell" style={{ marginTop: 3, fontSize: 12.5 }} title={productNote}>
              商品备注：{productNote}
            </div>
          )}
        </div>
      )
      return imageId !== null ? (
        <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
          <OrderThumb key={`${companyScope}:${imageId}`} id={imageId} scope={companyScope} />
          {body}
        </div>
      ) : body
    }
    if (group === 'party') {
      return (
        <>
          <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {money(r.open_amount)}</span></div>
          <div className="line soft">
            <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)} · {openLabel} {qty(r.open_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
            {showStock && <small>现存 {qty(r.stock)}</small>}
          </div>
          <div className="line mute">
            <small>{r.docs} 张单 · {r.products} 种商品</small>
            <small>原订 {money(r.order_amount)}</small>
          </div>
        </>
      )
    }
    const short = sale && big(r.open_qty).gt(0) && big(r.stock).lt(r.open_qty)
    const imageId = scopeReady ? imageIdOf(r.image) : null
    const productNote = noteTextOf(r.product_note)
    const body = (
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="line"><b className="ell">{r.name}</b><span className="amount">{openLabel} {qty(r.open_qty)}{r.unit}</span></div>
        <div className="line soft">
          <small className="ell">{r.party_name} · {r.no}</small>
          <StatusBadge r={r} sale={sale} />
        </div>
        <div className="line soft">
          <small>原订 {qty(r.order_qty)} · {doneLabel} {qty(r.done_qty)}{big(r.closed_qty).gt(0) ? ` · 终止 ${qty(r.closed_qty)}` : ''}</small>
          <small>{money(r.open_amount)}</small>
        </div>
        <div className="line mute">
          <small className="ell">{[r.date, r.warehouse_name, r.maker_name && `制单 ${r.maker_name}`, sale && r.salesman_name && `业务 ${r.salesman_name}`].filter(Boolean).join(' · ')}</small>
          {showStock && <small className={short ? 'bad-text' : ''}>现存 {qty(r.stock)}{r.unit}</small>}
        </div>
        {productNote && (
          <div className="mute ell" style={{ marginTop: 3, fontSize: 12.5 }} title={productNote}>
            商品备注：{productNote}
          </div>
        )}
      </div>
    )
    return imageId !== null ? (
      <div className="with-thumb" style={{ alignItems: 'flex-start' }}>
        <OrderThumb key={`${companyScope}:${imageId}`} id={imageId} scope={companyScope} />
        {body}
      </div>
    ) : body
  }

  const title = canSales && canPurchases ? '订单履约统计' : sale ? '销售订单履约' : '进货订单履约'

  return (
    <Page
      title={title}
      actions={
        <>
          {canSales && canPurchases && (
            <div className="chips" role="tablist" aria-label="订单方向">
              <button type="button" role="tab" aria-selected={sale} className={`chip ${sale ? 'on' : ''}`} onClick={() => switchSide('sales')}>销售待交</button>
              <button type="button" role="tab" aria-selected={!sale} className={`chip ${!sale ? 'on' : ''}`} onClick={() => switchSide('purchases')}>进货待收</button>
            </div>
          )}
          <button
            type="button"
            className="btn"
            aria-label="导出 Excel"
            disabled={exportDisabled}
            onClick={() => exportExcel()}
          >
            <Download size={16} />
            {exporting ? '导出中…' : !small && '导出'}
          </button>
        </>
      }
    >
      <div className="card report-period" style={{ marginBottom: 16 }}>
        <div className="filters" style={more ? undefined : { borderBottom: 0 }}>
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <Pick aria-label="汇总方式" value={group} onChange={(next) => set({ group: next })} options={groups} />
          <div className="chips">
            <button type="button" className={`chip ${!openOnly ? 'on' : ''}`} onClick={() => set({ open_only: '' })}>全部订单</button>
            <button type="button" className={`chip ${openOnly ? 'on' : ''}`} onClick={() => set({ open_only: 'true' })}>仅{openLabel}</button>
          </div>
          {(homes.data?.rows.length ?? 0) > 1 && (
            <Pick aria-label="仓库" value={f.warehouse} empty="全部仓库" onChange={(warehouse) => set({ warehouse })} options={homes.data.rows.map((w: Row) => [w.id, w.name])} />
          )}
          <Combo
            text={f.party_name}
            placeholder={`全部${partyLabel}`}
            load={(q, more) => ['/parties', { kind: sale ? 'customer' : 'supplier', q, size: more.size }]}
            show={(r) => r.name}
            onPick={(r) => set({ party: String(r.id), party_name: r.name })}
            onClear={() => set({ party: '', party_name: '' })}
          />
          <Combo
            text={f.product_name}
            placeholder="全部商品"
            load={(q, more) => ['/products', { q, size: more.size }]}
            show={(r) => <span>{r.name} <small className="mute">{r.spec}</small></span>}
            onPick={(r) => set({ product: String(r.id), product_name: r.name })}
            onClear={() => set({ product: '', product_name: '' })}
          />
          <FilterInput
            icon
            label={`搜单号、商品、${partyLabel}、单据备注`}
            value={f.q}
            onChange={(q) => set({ q })}
            placeholder={`搜单号、商品、${partyLabel}、单据备注`}
          />
          <FilterInput
            label="商品档案备注"
            value={f.product_note}
            onChange={(product_note) => set({ product_note })}
            placeholder="商品档案备注"
            style={small ? undefined : { width: 190 }}
          />
          <button
            type="button"
            className={`chip ${more || advancedCount > 0 ? 'on' : ''}`}
            aria-expanded={more}
            onClick={() => setMore((v) => !v)}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
          >
            <Filter size={14} />
            {more ? '收起筛选' : '高级筛选'}
            {advancedCount > 0 && ` (${advancedCount})`}
          </button>
        </div>

        {more && (
          <div className="filters" style={{ borderBottom: 0, background: '#fafbfc', borderRadius: '0 0 9px 9px' }}>
            <Pick
              aria-label="商品类别"
              value={f.category}
              empty="全部类别"
              onChange={(category) => set({ category })}
              options={(categories.data?.rows ?? []).map((c: Row) => [c.id, c.name])}
            />
            <FilterInput
              key={`brand-${resetTick}`}
              label="品牌"
              value={f.brand}
              onChange={(brand) => set({ brand })}
              placeholder="按品牌查找"
              style={small ? undefined : { width: 160 }}
            />
            <FilterInput
              key={`product-q-${resetTick}`}
              label="商品编号、规格或条码"
              value={f.product_q}
              onChange={(product_q) => set({ product_q })}
              placeholder="商品编号 / 规格 / 条码"
              style={small ? undefined : { width: 210 }}
            />
            {canPickMembers ? (
              <Pick
                aria-label="制单人"
                value={f.maker}
                empty="全部制单人"
                onChange={(maker) => set({ maker, maker_q: '' })}
                options={memberOptions}
              />
            ) : (
              <FilterInput
                key={`maker-q-${resetTick}`}
                label="制单人"
                value={f.maker_q}
                onChange={(maker_q) => set({ maker_q, maker: '' })}
                placeholder="按制单人姓名查找"
                style={small ? undefined : { width: 170 }}
              />
            )}
            {sale && (
              canPickMembers ? (
                <Pick
                  aria-label="销售业务员"
                  value={f.salesman}
                  empty="全部销售业务员"
                  onChange={(salesman) => set({ salesman, salesman_q: '' })}
                  options={memberOptions}
                />
              ) : (
                <FilterInput
                  key={`salesman-q-${resetTick}`}
                  label="销售业务员"
                  value={f.salesman_q}
                  onChange={(salesman_q) => set({ salesman_q, salesman: '' })}
                  placeholder="按销售业务员姓名查找"
                  style={small ? undefined : { width: 185 }}
                />
              )
            )}
            {advancedCount > 0 && (
              <button type="button" className="btn tiny" onClick={clearAdvanced}>
                清空高级筛选
              </button>
            )}
          </div>
        )}
      </div>

      {d && d.count > 0 && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <div className="stat">
            <span>原订金额</span>
            <b>{money(d.order_amount)}</b>
            <small>原订 {qty(d.order_qty)} · {d.docs} 张单</small>
          </div>
          <div className="stat">
            <span>{doneLabel}金额</span>
            <b>{money(d.done_amount)}</b>
            <small>{doneLabel} {qty(d.done_qty)}</small>
          </div>
          <div className="stat">
            <span>{openLabel}金额</span>
            <b className={big(d.open_amount).gt(0) ? '' : 'mute'}>{money(d.open_amount)}</b>
            <small>{openLabel} {qty(d.open_qty)}</small>
          </div>
          {!openOnly && hasClosed && (
            <div className="stat">
              <span>终止金额</span>
              <b>{money(d.closed_amount)}</b>
              <small>终止 {qty(d.closed_qty)}</small>
            </div>
          )}
          {showStock && (
            <div className="stat">
              <span>当前库存</span>
              <b>{qty(d.stock)}</b>
              <small>当前授权库存 · 去重汇总</small>
            </div>
          )}
        </div>
      )}

      <div className="card">
        {d && d.count > 0 && (
          <div className="sums">
            <span>共 <b>{d.count}</b> 条</span>
            <span>按订单日期统计（基本单位），不含草稿和作废</span>
            {showStock && <span>当前库存按授权仓库统计，总计按商品去重</span>}
          </div>
        )}
        <List
          data={data}
          columns={columns}
          dense
          onPage={(n) => set({ page: String(n) })}
          to={group === 'detail' ? (r) => `/doc/${r.doc}` : undefined}
          onRow={
            group === 'product'
              ? (r) => set({ group: 'detail', product: String(r.product), product_name: r.name })
              : group === 'party'
                ? (r) => set({ group: 'detail', party: String(r.party), party_name: r.name })
                : undefined
          }
          empty={openOnly ? `这段时间没有${openLabel}订单` : '这段时间没有已审核订单'}
          card={renderCard}
        />
      </div>
    </Page>
  )
}
