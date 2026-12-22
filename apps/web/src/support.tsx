import { CircleHelp, Megaphone, Phone, X } from 'lucide-react'
import { useState } from 'react'
import { useGet } from './api'
import { phoneLink, readInfo } from './info'
import { desktop, prefs } from './desktop'
import { inApp, server, serverEditable } from './native'

const FRESH = 5 * 60_000

/** 软件名称、客服和公告。登录前也能读，5 分钟更新一次 */
export function useInfo() {
  const { data } = useGet(inApp && !server() ? null : '/public/info', serverEditable ? { at: server() } : undefined, { keep: false, stale: FRESH, every: FRESH })
  return readInfo(data)
}

/** 客服电话、说明和帮助链接，一项都没填就不显示。brief 用在一行提醒里，只给一种联系方式 */
export function Support({ className = '', brief }: { className?: string; brief?: boolean }) {
  const info = useInfo(), { phone } = info
  const note = brief && phone ? '' : info.note, help = brief ? '' : info.help
  if (!phone && !note && !help) return null
  const tel = phoneLink(phone)
  return (
    <div className={`support ${className}`}>
      {phone && <span><Phone size={15} />客服电话 {tel ? <a href={tel}>{phone}</a> : phone}</span>}
      {note && <span className="wrap soft">{note}</span>}
      {help && desktop && <button type="button" className="link" onClick={() => desktop!.app.help()}><CircleHelp size={15} />查看使用帮助</button>}
      {help && !desktop && <a href={help} target="_blank" rel="noopener noreferrer"><CircleHelp size={15} />查看使用帮助</a>}
    </div>
  )
}

const CLOSED = 'notice:closed'

/** 平台公告。关掉以后记住这一条，内容改了会再出现 */
export function Notice() {
  const { notice } = useInfo()
  const [closed, setClosed] = useState(() => prefs.getItem(CLOSED))
  if (!notice || notice === closed) return null
  return (
    <div className="notice-bar" role="status">
      <Megaphone size={16} />
      <span className="wrap">{notice}</span>
      <button type="button" aria-label="关闭公告" onMouseDown={(e) => e.preventDefault() /* 收银时别抢走扫码框的焦点 */} onClick={() => (prefs.setItem(CLOSED, notice), setClosed(notice))}><X size={16} /></button>
    </div>
  )
}
