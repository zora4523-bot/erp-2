import { CircleHelp, Megaphone, Phone, X } from 'lucide-react'
import { useState } from 'react'
import { useGet } from './api'
import { agreement, dialable, readInfo } from './info'
import { server, serverEditable } from './native'
import { Dial, keep, kept, WebLink } from './outside'

const FRESH = 5 * 60_000

const usePublic = () => useGet(serverEditable && !server() ? null : '/public/info', serverEditable ? { at: server() } : undefined, { keep: false, stale: FRESH, every: FRESH })

/** 软件名称、客服和公告。登录前也能读，5 分钟更新一次 */
export const useInfo = () => readInfo(usePublic().data)

/** 用户协议和隐私政策的链接，填了哪个显示哪个 */
function Legal({ joint = ' · ' }: { joint?: string }) {
  const { terms, privacy } = useInfo()
  return <>{terms && <WebLink href={terms}>《用户协议》</WebLink>}{terms && privacy && joint}{privacy && <WebLink href={privacy}>《隐私政策》</WebLink>}</>
}

/** 客服电话、说明、帮助和协议链接，一项都没填就不显示。brief 用在一行提醒里，只给一种联系方式 */
export function Support({ className = '', brief }: { className?: string; brief?: boolean }) {
  const info = useInfo(), { phone } = info
  const note = brief && phone ? '' : info.note, help = brief ? '' : info.help, legal = !brief && !!agreement(info)
  if (!phone && !note && !help && !legal) return null
  const number = dialable(phone)
  return (
    <div className={`support ${className}`}>
      {phone && <span><Phone size={15} />客服电话 {number ? <Dial number={number}>{phone}</Dial> : phone}</span>}
      {note && <span className="wrap soft">{note}</span>}
      {help && <WebLink href={help}><CircleHelp size={15} />查看使用帮助</WebLink>}
      {legal && <span className="soft"><Legal /></span>}
    </div>
  )
}

const AGREED = 'legal:agreed'

/**
 * 登录和注册前请他同意协议。默认不勾，没勾时 agree() 返回提示文字、不让继续；同意过的这台设备记住，协议换了网址再问。
 * 协议没填、公开信息读不到时都不拦，不能因为这个登录不了
 */
export function useAgreement() {
  const { data, isLoading, refetch } = usePublic(), want = agreement(readInfo(data))
  const [done, setDone] = useState(() => kept(AGREED) ?? ''), [ticked, tick] = useState('')
  const waiting = !!want && done !== want
  return {
    /** 已经问清楚了，而且不用再同意：可以直接弹刷脸或指纹 */
    clear: !isLoading && !waiting,
    async agree(): Promise<string> {
      // 网慢又自动填好了密码，公开信息还没回来就会点登录：等它回来再看，不能没问就把手机号发出去
      const now = isLoading ? agreement(readInfo((await refetch()).data)) : want
      if (!now || now === done) return ''
      if (now !== ticked) return '请先阅读并勾选同意协议'
      keep(AGREED, now)
      setDone(now)
      return ''
    },
    box: waiting && (
      <label className="agree soft"><input type="checkbox" checked={ticked === want} onChange={(e) => tick(e.target.checked ? want : '')} /><span>我已阅读并同意<Legal joint="和" /></span></label>
    ),
  }
}

const CLOSED = 'notice:closed'

/** 平台公告。关掉以后记住这一条，内容改了会再出现 */
export function Notice() {
  const { notice } = useInfo()
  const [closed, setClosed] = useState(() => kept(CLOSED))
  if (!notice || notice === closed) return null
  return (
    <div className="notice-bar" role="status">
      <Megaphone size={16} />
      <span className="wrap">{notice}</span>
      <button type="button" aria-label="关闭公告" onMouseDown={(e) => e.preventDefault() /* 收银时别抢走扫码框的焦点 */} onClick={() => (keep(CLOSED, notice), setClosed(notice))}><X size={16} /></button>
    </div>
  )
}
