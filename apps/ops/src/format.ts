const pad = (n: number) => String(n).padStart(2, '0')

export const iso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`

/** 服务器返回的是当地时间字符串，直接截取展示，避免受客户端时区影响 */
export const time = (s: string) => s.slice(5, 16).replace('T', ' ')
