import { Download, Filter, RotateCcw, Search as SearchIcon, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useGet, type Row } from '../../api'
import { useMe } from '../../session'
import { Combo, Pick, Range, useLater } from '../../ui'

export type TicketFilterState = {
  q: string
  warehouse: string
  party: string
  partyName: string
  maker: string
  fund: string
  category: string
  brand: string
  note: string
  doc_note: string
  line_note: string
  product_note: string
  since: string
  until: string
  status: '' | 'void'
}

export const EMPTY_TICKET_FILTERS: TicketFilterState = {
  q: '',
  warehouse: '',
  party: '',
  partyName: '',
  maker: '',
  fund: '',
  category: '',
  brand: '',
  note: '',
  doc_note: '',
  line_note: '',
  product_note: '',
  since: '',
  until: '',
  status: '',
}

type InputProps = {
  value: string
  placeholder: string
  label: string
  search?: boolean
  hint?: string
  onChange: (v: string) => void
  onPending?: (busy: boolean) => void
}

function DebouncedInput({ value, placeholder, label, search, hint, onChange, onPending }: InputProps) {
  const [text, setText] = useState(value)
  const later = useLater(text, 250)
  const sent = useRef(value)

  useEffect(() => {
    onPending?.(text !== sent.current)
  }, [text, onPending])

  useEffect(() => {
    if (later !== sent.current) {
      sent.current = later
      onChange(later)
      onPending?.(false)
    }
  }, [later]) // eslint-disable-line

  useEffect(() => {
    if (value !== sent.current) {
      sent.current = value
      setText(value)
      onPending?.(false)
    }
  }, [value]) // eslint-disable-line

  useEffect(() => () => onPending?.(false), [onPending])

  return (
    <span className={search ? 'search' : 'ticket-input-wrap'} data-filter-pending={text !== value || undefined}>
      {search && <SearchIcon size={16} />}
      {hint && text && <small className="mute" aria-hidden="true">{hint}</small>}
      <input
        type={search ? 'search' : 'text'}
        value={text}
        aria-label={label}
        placeholder={placeholder}
        onChange={(e) => setText(e.target.value)}
      />
      {text && (
        <button type="button" aria-label={`清空${label}`} onClick={() => setText('')}>
          <X size={15} />
        </button>
      )}
    </span>
  )
}

type Props = {
  value: TicketFilterState
  onChange: (patch: Partial<TicketFilterState>) => void
  onReset: () => void
  detail: boolean
  onDetail: (next: boolean) => void
  pickMode?: boolean
  onExport?: () => void
  exporting?: boolean
  exportDisabled?: boolean
  onPendingChange?: (pending: boolean) => void
}

export function TicketFilters({
  value,
  onChange,
  onReset,
  detail,
  onDetail,
  pickMode,
  onExport,
  exporting,
  exportDisabled,
  onPendingChange,
}: Props) {
  const me = useMe()
  const [more, setMore] = useState(false)
  const [resetSeq, setResetSeq] = useState(0)
  const [qBusy, setQBusy] = useState(false)
  const [brandBusy, setBrandBusy] = useState(false)
  const [noteBusy, setNoteBusy] = useState(false)
  const [docNoteBusy, setDocNoteBusy] = useState(false)
  const [lineNoteBusy, setLineNoteBusy] = useState(false)
  const [productNoteBusy, setProductNoteBusy] = useState(false)

  useEffect(() => {
    onPendingChange?.(qBusy || brandBusy || noteBusy || docNoteBusy || lineNoteBusy || productNoteBusy)
  }, [qBusy, brandBusy, noteBusy, docNoteBusy, lineNoteBusy, productNoteBusy, onPendingChange])

  const handleReset = () => {
    setResetSeq((n) => n + 1)
    onReset()
  }

  const hasWhScope = !me.company.warehouses || me.company.warehouses.length > 0
  const homes = useGet(hasWhScope ? '/warehouses' : null)
  const people = useGet(more && hasWhScope && !me.own ? '/members' : null)
  const fundsQ = useGet(more && hasWhScope ? '/funds' : null)
  const catsQ = useGet(more && hasWhScope ? '/categories' : null)

  const whRows: Row[] = (homes.data?.rows ?? []).filter(
    (w: Row) => w.active && (!me.company.warehouses || me.company.warehouses.includes(w.id)),
  )
  const memberRows: Row[] = people.data?.rows ?? []
  const fundRows: Row[] = (fundsQ.data?.rows ?? []).filter(
    (f: Row) => f.active || me.can('cash.view'),
  )
  const catRows: Row[] = catsQ.data?.rows ?? []

  const extraCount = [
    value.party,
    value.warehouse,
    !me.own ? value.maker : '',
    value.fund,
    value.category,
    value.brand,
    value.note,
    value.doc_note,
    value.line_note,
    value.product_note,
  ].filter(Boolean).length

  const hasAny = Boolean(
    value.q || value.since || value.until || value.status || extraCount > 0,
  )

  return (
    <>
      <div className="ticket-bar">
        {!pickMode && (
          <div className="chips">
            <button type="button" className={`chip ${!detail ? 'on' : ''}`} onClick={() => onDetail(false)}>按小票</button>
            <button type="button" className={`chip ${detail ? 'on' : ''}`} onClick={() => onDetail(true)}>按商品明细</button>
          </div>
        )}
        <DebouncedInput
          key={`q-${resetSeq}`}
          search
          label="搜单号、客户、商品或条码"
          value={value.q}
          onChange={(q) => onChange({ q })}
          onPending={setQBusy}
          placeholder="搜单号、客户、商品或条码"
        />
        <Range since={value.since} until={value.until} today={me.today} onChange={(since, until) => onChange({ since, until })} />
        {!pickMode && (
          <div className="chips">
            <button type="button" className={`chip ${value.status === '' ? 'on' : ''}`} onClick={() => onChange({ status: '' })}>有效</button>
            <button type="button" className={`chip ${value.status === 'void' ? 'on' : ''}`} onClick={() => onChange({ status: 'void' })}>已作废</button>
          </div>
        )}
        <div className="ticket-bar-actions">
          {hasWhScope && (
            <button
              type="button"
              className={`btn ticket-filter-btn ${more || extraCount > 0 ? 'on' : ''}`}
              aria-expanded={more}
              onClick={() => setMore((v) => !v)}
            >
              <Filter size={15} />
              {extraCount > 0 ? `筛选 (${extraCount})` : more ? '收起筛选' : '更多筛选'}
            </button>
          )}
          {hasAny && (
            <button type="button" className="btn" onClick={handleReset}>
              <RotateCcw size={15} />重置
            </button>
          )}
          {!pickMode && onExport && (
            <button
              type="button"
              className="btn ticket-export-btn"
              aria-label="导出 Excel"
              disabled={exportDisabled || exporting}
              onClick={onExport}
            >
              <Download size={15} />
              {exporting ? '导出中…' : '导出'}
            </button>
          )}
        </div>
      </div>

      {more && hasWhScope && (
        <div className="ticket-more">
          <Combo
            text={value.partyName}
            placeholder="全部客户"
            title="选择客户"
            load={(q, opt) => ['/parties', { kind: 'customer', q, size: opt.size }]}
            show={(r) => r.name}
            onPick={(r) => onChange({ party: String(r.id), partyName: r.name })}
            onClear={() => onChange({ party: '', partyName: '' })}
          />
          {whRows.length > 1 && (
            <Pick
              aria-label="仓库"
              value={value.warehouse}
              onChange={(warehouse) => onChange({ warehouse })}
              empty="全部仓库"
              options={whRows.map((w) => [w.id, w.name])}
            />
          )}
          {!me.own && (
            <Pick
              aria-label="制单人"
              value={value.maker}
              onChange={(maker) => onChange({ maker })}
              empty="全部制单人"
              options={memberRows.map((m) => [m.account, m.active ? m.name : `${m.name}（停用）`])}
            />
          )}
          {fundRows.length > 0 && (
            <Pick
              aria-label="结算账户"
              value={value.fund}
              onChange={(fund) => onChange({ fund })}
              empty="全部账户"
              options={fundRows.map((f) => [f.id, f.active ? f.name : `${f.name}（停用）`])}
            />
          )}
          {catRows.length > 0 && (
            <Pick
              aria-label="商品分类"
              value={value.category}
              onChange={(category) => onChange({ category })}
              empty="全部分类"
              options={catRows.map((c) => [c.id, c.name])}
            />
          )}
          <DebouncedInput
            key={`brand-${resetSeq}`}
            label="商品品牌"
            hint="品牌"
            value={value.brand}
            placeholder="品牌筛选"
            onChange={(brand) => onChange({ brand })}
            onPending={setBrandBusy}
          />
          <DebouncedInput
            key={`note-${resetSeq}`}
            label="单据或商品备注"
            hint="单据或行"
            value={value.note}
            placeholder="单据/商品备注"
            onChange={(note) => onChange({ note })}
            onPending={setNoteBusy}
          />
          <DebouncedInput
            key={`doc-note-${resetSeq}`}
            hint="单据"
            label="单据备注"
            value={value.doc_note}
            placeholder="单据备注"
            onChange={(doc_note) => onChange({ doc_note })}
            onPending={setDocNoteBusy}
          />
          <DebouncedInput
            key={`line-note-${resetSeq}`}
            label="单据行备注"
            hint="单据行"
            value={value.line_note}
            placeholder="单据行备注"
            onChange={(line_note) => onChange({ line_note })}
            onPending={setLineNoteBusy}
          />
          <DebouncedInput
            key={`product-note-${resetSeq}`}
            label="商品档案备注"
            hint="档案"
            value={value.product_note}
            placeholder="商品档案备注"
            onChange={(product_note) => onChange({ product_note })}
            onPending={setProductNoteBusy}
          />
        </div>
      )}
    </>
  )
}
