/** 运营后台“软件配置”里填的公开信息。读不到就当没填，不影响登录和使用 */
export type Info = { name: string; phone: string; note: string; notice: string; help: string }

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
  }
}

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

/** 能直接拨的才给拨号链接，“400-800-1234 转 2”和一次填了两个号码的只显示文字 */
export function phoneLink(phone: string): string {
  const digits = phone.replace(/\D/g, ''), abroad = phone.startsWith('+')
  return /^\+?[\d\s()-]{3,}$/.test(phone) && digits.length <= (abroad ? 15 : 13) ? `tel:${abroad ? '+' : ''}${digits}` : ''
}
