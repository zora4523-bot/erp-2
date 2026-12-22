/** 运营后台“软件配置”里填的公开信息。读不到就当没填，不影响使用；登录前要不要同意协议看 useAgreement */
export type Info = { name: string; phone: string; note: string; notice: string; help: string; terms: string; privacy: string }

export const APP_NAME = '进销存'

const text = (v: unknown) => (typeof v === 'string' ? v.trim() : '')

export function readInfo(data: unknown): Info {
  const d = (data ?? {}) as Record<string, unknown>
  return {
    name: text(d.app_name) || APP_NAME,
    phone: text(d.support_phone),
    note: text(d.support_note),
    notice: text(d.notice),
    help: safeLink(text(d.help_url)),
    terms: safeLink(text(d.terms_url)),
    privacy: safeLink(text(d.privacy_url)),
  }
}

/** 服务器总会答回软件名称，没填的是空文字。没有这一项就不是它的答复，例如被酒店网络换成了登录页。只少协议两项的是旧服务器，当作没填 */
export const isInfo = (data: unknown) => typeof ((data ?? {}) as Record<string, unknown>).app_name === 'string'

/** 登录前要同意的是哪一版。没填协议就不用同意；内容有重要改动时运营后台换一个网址，这里跟着变，会再请他勾一次 */
export const agreement = (info: Pick<Info, 'terms' | 'privacy'>) => [info.terms, info.privacy].filter(Boolean).join(' ')

/** 只认不带账号密码的 https 网址 */
export function safeLink(value: string): string {
  if (!/^https:\/\//i.test(value) || /[\s\\\x00-\x1f\x7f]/.test(value)) return ''
  try {
    const url = new URL(value)
    return url.username || url.password ? '' : url.href
  } catch {
    return ''
  }
}

/** 能直接拨的才给出号码，“400-800-1234 转 2”和一次填了两个号码的只显示文字 */
export function dialable(phone: string): string {
  const digits = phone.replace(/\D/g, ''), abroad = phone.startsWith('+')
  return /^\+?[\d\s()-]{3,}$/.test(phone) && digits.length <= (abroad ? 15 : 13) ? (abroad ? '+' : '') + digits : ''
}
