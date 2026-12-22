import { CircleHelp, Megaphone, Phone, X } from 'lucide-react'
import { useId, useState } from 'react'
import { client, useGet } from './api'
import { agreement, dialable, isInfo, readInfo } from './info'
import { server, serverEditable } from './native'
import { Dial, keep, kept, WebLink } from './outside'

const FRESH = 5 * 60_000

/** 测试包还没填服务器地址，没有地方可以读 */
const nowhere = () => serverEditable && !server()

const usePublic = () => useGet(nowhere() ? null : '/public/info', serverEditable ? { at: server() } : undefined, { keep: false, stale: FRESH, every: FRESH })

client.setQueryDefaults(['/public/info'], { networkMode: 'always' })      // 断网时也去读一次，马上知道读不到，不会一直等到联网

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
 * 协议没填就不拦。读不到时先再读一次：还是连不上就提示，服务器明确答复出错才放行，不能因为这个谁都登录不了
 */
export function useAgreement() {
  const { data, refetch } = usePublic(), read = isInfo(data), want = agreement(readInfo(data)), off = nowhere()
  const [done, setDone] = useState(() => kept(AGREED) ?? ''), [ticked, tick] = useState(''), id = useId()
  const waiting = !!want && done !== want
  return {
    /** 已经读到了，而且不用再同意：可以直接弹刷脸或指纹 */
    clear: read && !waiting,
    async agree(): Promise<string> {
      let now = want
      if (!read && !off) {
        // 网慢又自动填好了密码，或者刚才没读成：等到有答复再说，不能没问就把手机号发出去
        const r = await refetch()
        if (isInfo(r.data)) now = agreement(readInfo(r.data))
        // 大于 500 的不是服务器自己说的：网关没连上它，或者鸿蒙外壳收到的是网页、残缺的答复
        else if (!r.error?.status || r.error.status > 500) return '暂时连不上服务器，请检查网络后再试'
      }
      if (!now || now === done) return ''
      if (now !== ticked) return '请先阅读并勾选同意协议'
      keep(AGREED, now)
      setDone(now)
      return ''
    },
    box: waiting && (
      // 链接不能放进 label：手指点旁边的字，浏览器会当成点链接，勾不上还打开了网页
      <div className="agree soft"><input id={id} type="checkbox" aria-labelledby={id + 'all'} checked={ticked === want} onChange={(e) => tick(e.target.checked ? want : '')} /><span id={id + 'all'}><label htmlFor={id}>我已阅读并同意</label><Legal joint="和" /></span></div>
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
