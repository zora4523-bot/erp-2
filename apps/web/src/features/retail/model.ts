import type { Trace } from '../OutboundTrace'
import Big from 'big.js'
import { unitPrice } from '../pricing.ts'
import type { KitTag } from '../KitPicker'
import type { Row } from '../../api'
import { amount, big, half, plain } from '../../format.ts'

export type CartLine = Trace & {
  uid: string
  product: number
  code: string
  name: string
  spec: string
  unit: string
  qty: string
  price: string
  rate: string
  gift: boolean
  touched?: boolean
  kit?: KitTag
}

export type CheckoutResult = {
  id: number
  no: string
  status: string
  paid: string
  points: string
  repeated?: boolean
}

export type ReturnPreview = {
  paid: string
  paid_fund: number | null
  points: string
  amounts: string[]
}

/** 按当前客户、单位和仓库取价。套餐单独整套计价。 */
export type PricingContext = {
  partyId: number | null
  partyLevel?: string
  warehouseId: number | null
  priceDigits?: number
}

export type PriceQuote = {
  price: string
  rate?: string
  source: 'retail' | 'trade' | 'level' | 'bundle'
}

export type PriceResolver = (product: Row, unit: string, ctx: PricingContext) => PriceQuote

export const uid = () => Math.random().toString(36).slice(2)

/** 按零售价组装基础单价（无零售价时回退批发价；大单位未单独定零售价时按基本单位零售价×倍数）。 */
export const resolveRetailPrice: PriceResolver = (p, unit, ctx) => {
  const tier = p.tier_price?.[unit]
  if (tier) return { price: plain(tier.price), rate: plain(tier.rate), source: 'level' }
  const of = (field: string) => unitPrice(p, unit, field, ctx?.priceDigits ?? 4)
  const retail = of('retail_price')
  if (retail.gt(0)) return { price: plain(retail.toString()), source: 'retail' }
  return { price: plain(of('trade_price').toString()), source: 'trade' }
}

export function unitFactor(p: Row | undefined, unit: string): Big {
  if (!p || unit === p.unit) return big(1)
  const u = (p.units as Row[] | undefined)?.find((x) => x.name === unit)
  return u ? big(u.factor) : big(1)
}

export function lineAmount(l: Pick<CartLine, 'qty' | 'price' | 'rate' | 'gift'>, addTax = '0'): Big {
  const net = l.gift ? big(0) : amount(l.qty, l.price, l.rate || 100)
  return net.plus(half(net.times(big(addTax)).div(100)))
}

/** 抹零：抹掉不到 1 元的零头，按分精确计算。 */
export function roundDownDiscount(goods: Big): Big {
  if (goods.lte(0)) return big(0)
  return half(goods.minus(goods.round(0, Big.roundDown)))
}

/** 原单行按原单位核算最大可退数量（按账套和原单精度向下取整，确保乘倍数后不超剩余基本数）。 */
export function maxReturnQty(base: string | number, done: string | number, factor: string | number, digits = 6, original?: string | number): Big {
  const left = big(base).minus(done)
  if (left.lte(0)) return big(0)
  // 历史数量须能按原倍数换回账面基本数。异常输入仍以剩余基本数为上限。
  if (original != null && big(done).eq(0) && half(big(original).times(factor), 6).eq(half(left, 6))) return big(original)
  const places = left.toFixed().split('.')[1]?.length ?? 0
  return left.div(big(factor).gt(0) ? factor : 1).round(Math.max(6, digits, places), Big.roundDown)
}

type Review = 'default' | 'manual' | 'auto'
type RetailAccess = { can: (p: string) => boolean; settings: { auto_approve: boolean; sale_review?: Review; sale_return_review?: Review } }

export function canApproveSale(me: RetailAccess, kind: 'sale' | 'sale_return' = 'sale'): boolean {
  const rule = kind === 'sale' ? me.settings.sale_review : me.settings.sale_return_review
  const automatic = !rule || rule === 'default' ? me.settings.auto_approve : rule === 'auto'
  return me.can('sale.view') && me.can('sale.edit') && (me.can('sale.approve') || automatic)
}

// ---------- sessionStorage 挂单（仅存最小字段，不存客户个人信息与余额） ----------

export type HeldLine = Trace & {
  product: number
  unit: string
  qty: string
  price: string
  rate: string
  gift: boolean
  touched?: boolean
  kit?: KitTag
}

export type HeldTicket = {
  id: string
  savedAt: string
  companyId: number
  accountId: number
  warehouseId: number
  partyId: number | null
  discount: string
  paidFundId: number | null
  note: string
  lines: HeldLine[]
}

export const MAX_HOLDS = 20

export const holdsKey = (companyId: number, accountId: number, book: string) => `retail:holds:${companyId}:${accountId}:${book}`

export function loadHolds(companyId: number, accountId: number, book: string): HeldTicket[] {
  try {
    const raw = sessionStorage.getItem(holdsKey(companyId, accountId, book))
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter((x): x is HeldTicket =>
        x && typeof x === 'object'
        && x.companyId === companyId
        && x.accountId === accountId
        && typeof x.id === 'string'
        && Array.isArray(x.lines)
        && x.lines.length > 0,
      )
      .slice(0, MAX_HOLDS)
      .map((x) => ({
        id: x.id,
        savedAt: typeof x.savedAt === 'string' ? x.savedAt : '',
        companyId,
        accountId,
        warehouseId: Number(x.warehouseId) || 0,
        partyId: typeof x.partyId === 'number' ? x.partyId : null,
        discount: typeof x.discount === 'string' ? x.discount : '',
        paidFundId: typeof x.paidFundId === 'number' ? x.paidFundId : null,
        note: typeof x.note === 'string' ? x.note.slice(0, 500) : '',
        lines: x.lines
          .filter((l) => l && typeof l.product === 'number' && typeof l.qty === 'string')
          .map((l) => ({
            product: l.product,
            unit: typeof l.unit === 'string' ? l.unit : '',
            qty: l.qty,
            price: typeof l.price === 'string' ? l.price : '0',
            rate: typeof l.rate === 'string' ? l.rate : '100',
            gift: !!l.gift,
            touched: !!l.touched,
            batch: typeof l.batch === 'string' ? l.batch.slice(0, 80) : undefined,
            secondary: typeof l.secondary === 'string' ? l.secondary : undefined,
            serials: Array.isArray(l.serials) ? l.serials.filter((v) => typeof v === 'string' && v.length <= 100).slice(0, 1000) : undefined,
            kit: l.kit && typeof l.kit.batch === 'string' && typeof l.kit.label === 'string' ? l.kit : undefined,
          })),
      }))
      .filter((x) => x.lines.length > 0)
  } catch {
    return []
  }
}

export function saveHolds(companyId: number, accountId: number, book: string, list: HeldTicket[]) {
  const key = holdsKey(companyId, accountId, book)
  const clean = list.filter((x) => x.companyId === companyId && x.accountId === accountId && x.lines.length > 0).slice(0, MAX_HOLDS)
  try {
    if (clean.length) sessionStorage.setItem(key, JSON.stringify(clean))
    else sessionStorage.removeItem(key)
  } catch {
    return false
  }
  return true
}

export function holdTotal(h: HeldTicket, addTax = '0'): Big {
  const goods = h.lines.reduce((acc, l) => acc.plus(lineAmount(l, addTax)), big(0))
  const t = goods.minus(big(h.discount))
  return t.lt(0) ? big(0) : half(t)
}
