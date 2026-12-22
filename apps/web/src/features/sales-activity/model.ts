import type { Params } from '../../api'

export type ActivityRow = {
  key: string
  date: string
  sale_docs: number
  return_docs: number
  qty: string
  sale_amount: string
  return_amount: string
  net_amount: string
  fee: string
  sale_fee: string
  return_fee: string
  sale_discount: string
  return_discount: string
  discount: string
  cost?: string
  profit?: string
}

export type ActivityOverview = {
  income: string
  expense: string
  net: string
  gross: string
  receive_discount: string
  pay_discount: string
  counted: string
  stock_out: string
  stock_in: string
  fix: string
  orders: number
  purchase_difference?: string
}

export type ActivityResponse = {
  rows: ActivityRow[]
  page: number
  size: number
  count: number
  sale_docs: number
  return_docs: number
  qty: string
  sale_amount: string
  return_amount: string
  net_amount: string
  fee: string
  sale_fee: string
  return_fee: string
  sale_discount: string
  return_discount: string
  discount: string
  cost?: string
  profit?: string
  overview: ActivityOverview | null
}

const FILTER_KEYS = ['q', 'party', 'salesman', 'warehouse', 'category', 'product', 'employee', 'store', 'brand', 'attribute', 'business', 'gift'] as const

const present = (v: unknown) => v !== undefined && v !== null && v !== false && String(v).trim() !== ''

export function normalizeFilters(params: Params, today: string) {
  const since = present(params.since) ? String(params.since).trim() : '2000-01-01'
  const until = present(params.until) ? String(params.until).trim() : today
  const filters: Params = { since, until }
  let unfiltered = true
  for (const k of FILTER_KEYS) {
    const raw = params[k]
    if (present(raw)) {
      filters[k] = typeof raw === 'string' ? raw.trim() : raw
      unfiltered = false
    }
  }
  const key = JSON.stringify([since, until, ...FILTER_KEYS.map((k) => filters[k] ?? '')])
  return { filters, unfiltered, key }
}
