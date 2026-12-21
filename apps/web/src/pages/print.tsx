import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { client, post, useGet, type Row } from '../api'
import { big, capital, money, price, qty } from '../format'
import { KINDS, REASONS } from '../kinds'
import { printer } from '../android'
import { BACK, bars, canGoBack, goBack, inApp, platform, print, useBack } from '../native'
import { useMe } from '../session'
import { Empty, Loading, Pick, Range, toast, useSubmit } from '../ui'

const SIZES: Record<string, { name: string; page: string; width: string; margin: string }> = {
  a4: { name: 'A4 纸', page: 'A4 portrait', width: '210mm', margin: '12mm' },
  triple: { name: '三联单 241×140', page: '241mm 140mm', width: '241mm', margin: '6mm 10mm' },
  r80: { name: '小票 80 毫米', page: '80mm', width: '80mm', margin: '2mm 4mm' },      // 80 的机器能印 72 毫米宽，58 的能印 48 毫米
  r58: { name: '小票 58 毫米', page: '58mm', width: '58mm', margin: '2mm 5mm' },
}

function usePaper() {
  const [size, setSize] = useState(() => localStorage.getItem('paper') ?? 'a4'), [long, setLong] = useState(200)
  const s = SIZES[size] ? size : 'a4', slip = s.startsWith('r')
  useLayoutEffect(() => {      // 小票是卷纸，没有固定长度：内容多长，纸就多长
    const box = slip && document.querySelector<HTMLElement>('.paper')
    if (box) setLong(Math.ceil((box.offsetHeight * 25.4) / 96) + 4)
  })
  return [s, (v: string) => (localStorage.setItem('paper', v), setSize(v)), <style key="p">{`@page { size: ${SIZES[s].page}${slip ? ` ${long}mm` : ''}; margin: ${SIZES[s].margin}; } .paper { width: ${SIZES[s].width}; }`}</style>] as const
}

const useWidth = () => useSyncExternalStore((f) => (window.addEventListener('resize', f), () => window.removeEventListener('resize', f)), () => document.documentElement.clientWidth)

/** 纸按真实宽度排版；手机屏幕放不下时整张缩小，打印出来还是原来大小 */
/** 关掉打印页：在 App 和同一个窗口里就回上一页，网页上单独开的窗口就关掉 */
const close = () => inApp ? goBack() : (history.length > 1 && !window.opener ? history.back() : window.close())

/**
 * 打印页不在外壳里。没加载出来或出错时，手机 App 里先给一个带返回的导航栏，网页上给一个“关闭”；
 * 加载出来以后由 Frame 换成打印页自己的“关闭”和“打印”。
 */
function usePrintRoute() {
  const go = useNavigate()
  useLayoutEffect(() => bars({ nav: true, title: '打印', back: true, tabs: false }), [])
  useBack(BACK.route, () => {
    if (canGoBack()) go(-1)
    else go('/')
    return true
  })
}

const Failed = ({ text }: { text: string }) => <Empty text={text}><button className="btn" onClick={close}>关闭</button></Empty>

/** 小票只取预览中已显示的文字，隐藏的价格、成本和欠款不再单独取数。 */
function receipt(paper: string) {
  const width = paper.endsWith('r58') ? 32 : 48
  const sheet = document.querySelector<HTMLElement>('.paper.slip')
  if (!sheet) throw new Error('请先选择 58 或 80 毫米小票')
  const lines = Array.from(sheet.children).flatMap((element) => {
    if (element.tagName === 'HR') return ['-'.repeat(width)]
    if (element.tagName === 'STYLE') return []
    return (element as HTMLElement).innerText.split('\n').map((line) => line.trim()).filter(Boolean)
  })
  return { lines, width }
}

function Frame({ title, paper, children, bar, onPrint }: { title: string; paper: string; children: React.ReactNode; bar: React.ReactNode; onPrint?: () => Promise<void> }) {
  useEffect(() => bars({ nav: false, tabs: false, back: true }), [])      // 打印页有自己的“关闭”和“打印”，不要原生的栏
  const [run, busy] = useSubmit(async (bluetooth: boolean) => {
    if (await print(bluetooth ? receipt(paper) : undefined)) await onPrint?.()
    else if (!printer) toast(platform === 'ios' ? 'App 里还不能打印，请先在电脑上打印这张单' : '当前设备未提交打印任务', 'bad')      // iOS 接上 AirPrint 之前
  })
  useBack(BACK.guard, () => busy)
  const zoom = Math.min(1, (useWidth() - 24) / ((parseInt(SIZES[paper.split(' ').at(-1)!].width) * 96) / 25.4))
  useEffect(() => void (document.title = title), [title])
  return <div className="print-page"><div className="print-bar">{bar}<span className="push" /><button className="btn" disabled={busy} onClick={close}>关闭</button>{printer && paper.startsWith('slip') && <button className="btn" disabled={busy} onClick={() => run(true)}>蓝牙小票</button>}<button className="btn main" disabled={busy} onClick={() => run(false)}>{printer ? '系统打印' : '打印'}</button></div><div className={`paper ${paper}`} style={{ zoom }}>{children}</div></div>
}

export function PrintDoc() {
  usePrintRoute()
  const { id } = useParams(), { company, settings, can } = useMe(), { data: d, error } = useGet<Row>(`/docs/${id}`)
  const [size, setSize, css] = usePaper()
  const [showPrice, setShowPrice] = useState(true), [showDebt, setShowDebt] = useState(false)
  if (error) return <Failed text={error.message} />
  if (!d) return <Loading full />
  const k = KINDS[d.type], slip = size.startsWith('r'), prices = showPrice && !!k.priced && !d.masked, title = settings.print_title || company.name
  const sum = (f: (x: Row) => string) => d.lines.reduce((a: ReturnType<typeof big>, x: Row) => a.plus(f(x)), big(0)).toString()
  const name = d.type === 'sale' ? '销售单' : k.name
  const bar = <>
    <Pick value={size} onChange={setSize} options={Object.entries(SIZES).map(([v, s]) => [v, s.name] as const)} aria-label="纸张" />
    {k.priced && !d.masked && <label className="check"><input type="checkbox" checked={showPrice} onChange={(e) => setShowPrice(e.target.checked)} />打印价格</label>}
    {k.owe && d.party_balance !== undefined && <label className="check"><input type="checkbox" checked={showDebt} onChange={(e) => setShowDebt(e.target.checked)} />打印当前累计欠款</label>}
  </>
  const contact = [settings.print_phone && `电话 ${settings.print_phone}`, settings.print_address].filter(Boolean).join('　')
  const even = big(d.total).eq(d.goods)      // 有优惠或运费时，大写金额跟着应收走，不和货款合计写在一行
  const money_ = prices && k.party && <>
    {big(d.discount).gt(0) && <span>优惠 {money(d.discount)}</span>}{big(d.fee).gt(0) && <span>其他费用 {money(d.fee)}</span>}
    <span>{k.due} <b>{money(d.total)}</b>{!slip && !even && `（${capital(d.total)}）`}</span>{k.owe && <span>已结 {money(d.status === 'done' ? d.settled : d.paid)}</span>}{k.owe && d.status === 'done' && big(d.open).gt(0) && <span>未结 {money(d.open)}</span>}
    {showDebt && <span>当前累计欠款 {money(d.party_balance)}</span>}
  </>
  const printed = async () => {
    if (!can(k.module + '.view')) return
    try {
      const updated = await post<Row>(`/docs/${id}/act`, { do: 'printed' })
      // 记次返回最新单据。立即显示服务器确认的次数，重新打开详情和列表时再复核。
      const detail = `/docs/${id}`
      client.setQueryData([detail, null], updated)
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] === '/docs' || q.queryKey[0] === detail, refetchType: 'none' })
    } catch {
      toast('打印已提交，但未能确认打印次数。请先检查出纸情况。', 'bad')
    }
  }
  return (
    <Frame title={`${name} ${d.no}`} paper={slip ? `slip ${size}` : size} bar={bar} onPrint={printed}>
      {css}
      <h1>{title}</h1><h2>{name}{d.status === 'draft' && '（未审核）'}{d.status === 'void' && '（已作废）'}</h2>
      {slip ? <>
        <p>单号 {d.no}</p><p>日期 {d.date}</p>{d.party_name && <p>{k.party === 'customer' ? '客户' : '供应商'} {d.party_name}</p>}{d.salesman_name && <p>业务员 {d.salesman_name}</p>}
        <hr />
        {d.lines.map((x: Row) => <div className="slip-line" key={x.n}><div>{x.name} {x.spec}{x.gift && '（赠）'}</div><div className="row-between"><span>{qty(x.qty)}{x.unit}{prices && !x.gift && ` × ${price(x.price)}`}</span>{prices && <span>{money(x.amount)}</span>}</div></div>)}
        <hr />
        <div className="row-between"><span>共 {d.lines.length} 种</span><span>{qty(sum((x) => x.qty))} 件</span></div>
        {money_ && <div className="slip-sum">{money_}</div>}
        {d.note && <p>备注 {d.note}</p>}{contact && <p>{contact}</p>}{settings.print_foot && <p className="foot">{settings.print_foot}</p>}
      </> : <>
        <div className="p-head">
          {k.party ? <span className="two">{k.party === 'customer' ? '客户' : '供应商'}：{d.party_name}{d.party_phone && `　${d.party_phone}`}</span> : <span className="two">{d.reason && `类型：${REASONS[d.type]?.[d.reason]}`}</span>}<span>单号：{d.no}</span><span>日期：{d.date}</span>
          <span className="two">{d.type === 'sale' && (d.address || d.party_address) && `送货地址：${d.address || d.party_address}`}</span><span>仓库：{d.warehouse_name}{d.to_warehouse_name && ` → ${d.to_warehouse_name}`}</span>{d.salesman_name && <span>业务员：{d.salesman_name}</span>}
        </div>
        <table><thead><tr><th>序号</th><th>编号</th><th>商品名称</th><th>规格</th><th>单位</th><th>数量</th>{prices && <><th>单价</th><th>金额</th></>}<th>备注</th></tr></thead>
          <tbody>{d.lines.map((x: Row) => <tr key={x.n}><td className="c">{x.n}</td><td>{x.code}</td><td>{x.name}</td><td>{x.spec}</td><td className="c">{x.unit}</td><td className="r">{qty(x.qty)}</td>{prices && <><td className="r">{x.gift ? '' : price(big(x.price).times(x.rate ?? 100).div(100).toString())}</td><td className="r">{money(x.amount)}</td></>}<td>{x.gift ? '赠品 ' : ''}{x.note}</td></tr>)}
            <tr className="sum"><td colSpan={5}>合计{prices && k.party && even && `　${capital(d.total)}`}</td><td className="r">{qty(sum((x) => x.qty))}</td>{prices && <><td /><td className="r">{money(d.goods)}</td></>}<td /></tr></tbody></table>
        {money_ && <div className="p-money">{money_}</div>}
        {d.note && <p>备注：{d.note}</p>}
        {settings.print_foot && <p>{settings.print_foot}</p>}
        <div className="p-sign"><span>制单：{d.maker_name}</span><span>审核：{d.approver_name}</span><span>送货：</span><span>{k.party === 'customer' ? '客户' : '收货'}签字：</span></div>
        {contact && <p className="p-contact">{contact}</p>}
      </>}
    </Frame>
  )
}

export function PrintStatement() {
  usePrintRoute()
  const { id } = useParams(), { today, company } = useMe(), [q, setQ] = useSearchParams()
  const since = q.get('since') ?? today.slice(0, 8) + '01', until = q.get('until') ?? today
  const { data: s, error } = useGet<Row>(`/parties/${id}/statement`, { since, until })
  if (error) return <Failed text={error.message} />
  if (!s) return <Loading full />
  const customer = s.party.kind === 'customer'
  return (
    <Frame title={`${s.party.name} 对账单`} paper="a4" bar={<Range all={false} since={since} until={until} today={today} onChange={(a, b) => setQ({ since: a, until: b }, { replace: true })} />}>
      <style>{'@page { size: A4 portrait; margin: 12mm; } .paper { width: 210mm; }'}</style>
      <h1>{s.title || company.name}</h1><h2>对账单</h2>
      <div className="p-head"><span className="two">{customer ? '客户' : '供应商'}：{s.party.name}{s.party.phone && `　${s.party.phone}`}</span><span className="two">期间：{since} 至 {until}</span></div>
      <table><thead><tr><th>日期</th><th>业务</th><th>单号</th><th>内容</th><th>增加</th><th>减少</th><th>余额</th></tr></thead>
        <tbody><tr><td /><td>期初</td><td /><td /><td /><td /><td className="r">{money(s.start)}</td></tr>
          {s.rows.map((r: Row, i: number) => <tr key={i}><td className="nw">{r.date}</td><td className="nw">{r.name}</td><td className="nw">{r.no}</td><td>{r.brief || r.note}</td><td className="r">{big(r.amount).gt(0) && money(r.amount)}</td><td className="r">{big(r.amount).lt(0) && money(big(r.amount).abs().toString())}</td><td className="r">{money(r.after)}</td></tr>)}
          <tr className="sum"><td colSpan={4}>期末{customer ? '应收' : '应付'}　{capital(s.end)}</td><td colSpan={3} className="r">{money(s.end)}</td></tr></tbody></table>
      <div className="p-sign"><span>对账人：</span><span>{customer ? '客户' : '供应商'}确认：</span><span>日期：</span></div>
      {(s.settings.print_phone || s.settings.print_address) && <p className="p-contact">{[s.settings.print_phone, s.settings.print_address].filter(Boolean).join('　')}</p>}
    </Frame>
  )
}
