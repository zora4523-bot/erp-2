import type { Row } from '../api'
import { big, half, plain } from '../format.ts'

/** 单位有定价时优先使用，未单独定价时先换算、再按账套单价精度取舍。 */
export function unitPrice(p: Row, unit: string, field: string, digits: number) {
  const u = unit === p.unit ? null : p.units?.find((x: Row) => x.name === unit)
  const value = !u ? big(p[field]) : big(u[field]).gt(0) ? big(u[field]) : big(p[field]).times(u.factor)
  return half(value, digits)
}

/** 等级价与折扣是成对核准的，不能再次按单价精度舍入。 */
export function usualLine(p: Row, unit: string, buy: boolean, level: string, digits: number) {
  const tier = !buy && p.tier_price?.[unit]
  if (tier) return { price: plain(tier.price), rate: plain(tier.rate) }
  const last = p.last_price?.[unit]
  if (last) return { price: plain(last), rate: '100' }
  const of = (field: string) => unitPrice(p, unit, field, digits)
  const retail = level === 'retail'
  const first = of(buy ? 'buy_price' : retail ? 'retail_price' : 'trade_price')
  const price = buy || first.gt(0) ? first : of(retail ? 'trade_price' : 'retail_price')
  return { price: price.toFixed(), rate: '100' }
}
