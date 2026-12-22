import Big from 'big.js'

// 最小计量单位 0.00000001 在输入框和请求中保持普通小数写法。
Big.NE = -9

type Num = string | number | null | undefined
const group = (s: string) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ',')

export const big = (x: Num) => {
  try {
    return new Big(x === '' || x === null || x === undefined ? 0 : x)
  } catch {
    return new Big(0)
  }
}

/** 12345.6 → 12,345.60 */
export function money(x: Num) {
  const [a, b] = big(x).toFixed(2).replace('-', '').split('.')
  return (big(x).lt(0) ? '-' : '') + group(a) + '.' + b
}

/** 大数字在卡片上显示：过了 10 万就用万 */
export function short(x: Num) {
  const v = big(x)
  return v.abs().gte(100000) ? money(v.div(10000).toFixed(2)).replace(/\.?0+$/, '') + '万' : money(x)
}

/** 数量：去掉没用的 0 */
export function qty(x: Num) {
  const [a, b] = big(x).toFixed(8).replace('-', '').split('.')
  const tail = b.replace(/0+$/, '')
  return (big(x).lt(0) ? '-' : '') + group(a) + (tail ? '.' + tail : '')
}

/** 单价：至少两位小数，最多八位 */
export function price(x: Num) {
  const s = big(x).toFixed(8)
  return group(s.split('.')[0]) + '.' + s.split('.')[1].replace(/0{1,6}$/, '')
}

/** 数字放进输入框：不带逗号，不留多余的 0 */
export const plain = (x: Num) => big(x).toFixed()

/** 四舍五入 */
export const half = (x: Big, places = 2) => x.round(places, Big.roundHalfUp)
export const amount = (q: Num, p: Num, rate: Num = 100) => half(big(q).times(big(p)).times(big(rate)).div(100))

/** 100 瓶按 1 箱 = 24 瓶显示成“4 箱 4 瓶” */
export function packed(x: Num, unit: string, units?: { name: string; factor: string }[] | null) {
  let left = big(x).abs()
  const out: string[] = []
  for (const u of [...(units ?? [])].sort((a, b) => big(b.factor).cmp(a.factor))) {
    const n = left.div(u.factor).round(0, Big.roundDown)
    if (n.gt(0) && big(u.factor).gt(1)) {
      out.push(`${qty(n.toString())}${u.name}`)
      left = left.minus(n.times(u.factor))
    }
  }
  if (left.gt(0) || !out.length) out.push(`${qty(left.toString())}${unit}`)
  return (big(x).lt(0) ? '-' : '') + out.join('')
}

const pad = (n: number) => String(n).padStart(2, '0')
export const iso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
export const day = (s: string | null | undefined) => (s ? s.slice(5, 10).replace('-', '/') : '')

/** 服务器给的就是当地时间，照着显示。不能用电脑自己的时区，不然和单据日期对不上 */
export const time = (s: string) => s.slice(5, 16).replace('T', ' ')

/** 离当地半夜 12 点还有多久，最多等半小时。页面开着过夜，日期也会跟着变 */
export const tillMidnight = (now: string) => {
  const [h, m, s] = now.slice(11, 19).split(':').map(Number)
  return Math.min(1800, 86401 - h * 3600 - m * 60 - s) * 1000
}

export function range(name: string, today: string): [string, string] {
  const t = new Date(today + 'T00:00:00')
  const back = (n: number) => iso(new Date(t.getFullYear(), t.getMonth(), t.getDate() - n))
  switch (name) {
    case 'today': return [today, today]
    case 'yesterday': return [back(1), back(1)]
    case 'week': return [back(6), today]
    case 'month': return [today.slice(0, 8) + '01', today]
    case 'last': return [iso(new Date(t.getFullYear(), t.getMonth() - 1, 1)), iso(new Date(t.getFullYear(), t.getMonth(), 0))]
    case 'year': return [today.slice(0, 5) + '01-01', today]
    default: return ['', '']
  }
}

/** 1234.5 → 壹仟贰佰叁拾肆元伍角整，打印单据用 */
export function capital(x: Num) {
  const v = big(x)
  const digit = '零壹贰叁肆伍陆柒捌玖', small = ['', '拾', '佰', '仟'], large = ['', '万', '亿', '万亿']
  const [a, b] = v.abs().toFixed(2).split('.')
  let out = ''
  const parts = a.padStart(Math.ceil(a.length / 4) * 4, '0').match(/\d{4}/g) ?? []
  parts.forEach((p, i) => {
    let s = '', zero = false
    for (let k = 0; k < 4; k++) {
      const n = +p[k]
      if (n) {
        s += (zero ? '零' : '') + digit[n] + small[3 - k]
        zero = false
      } else zero = true
    }
    if (s) out += (out && p[0] === '0' && !s.startsWith('零') ? '零' : '') + s + large[parts.length - 1 - i]
  })
  out = (out.replace(/^零+/, '') || '零') + '元'
  const [jiao, fen] = [+b[0], +b[1]]
  if (!jiao && !fen) out += '整'
  else out += (jiao ? digit[jiao] + '角' : '零') + (fen ? digit[fen] + '分' : '整')
  return (v.lt(0) ? '负' : '') + out
}
