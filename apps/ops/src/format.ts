const pad = (n: number) => String(n).padStart(2, '0')

export const iso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`

/** 服务器返回的是当地时间字符串，直接截取展示，避免受客户端时区影响 */
export const time = (s: string) => s.slice(5, 16).replace('T', ' ')

/** 带年份的时间，审计和台账会跨年查 */
export const stamp = (s: string) => s.slice(0, 16).replace('T', ' ')

/** 金额加千分位。服务器给的是字符串，不转成浮点数 */
export const money = (s: string) => {
  const [whole = '0', cents = ''] = s.split('.')
  return `${whole.replace(/\B(?=(\d{3})+$)/g, ',')}.${cents.padEnd(2, '0')}`
}
