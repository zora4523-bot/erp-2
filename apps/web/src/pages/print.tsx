import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { client, post, useGet, type Row } from '../api'
import { useFields } from '../directory'
import { big, capital, money, price, qty } from '../format'
import { KINDS, REASONS } from '../kinds'
import { device, printer } from '../android'
import { BACK, bars, canGoBack, goBack, inApp, platform, print, useBack } from '../native'
import { useMe } from '../session'
import { Empty, Loading, Pick, Range, Text, toast, useSubmit } from '../ui'

import { SendSheet } from './devices'
import { planFor, usePeripheralKey } from '../peripherals'
import { headingOf } from '../receipt'

// form 是针式打印机用的连续纸，矮，排得紧一些；小票以外的编号不要用 r 开头
const SIZES: Record<string, { name: string; page: string; width: string; margin: string; form?: boolean }> = {
  a4: { name: 'A4 纸', page: 'A4 portrait', width: '210mm', margin: '12mm' },
  triple: { name: '三联单 241×140', page: '241mm 140mm', width: '241mm', margin: '6mm 10mm', form: true },
  third: { name: '三等分 241×93', page: '241mm 93mm', width: '241mm', margin: '4mm 10mm', form: true },
  narrow: { name: '针打纸 190×130', page: '190mm 130mm', width: '190mm', margin: '6mm 8mm', form: true },
  r80: { name: '小票 80 毫米', page: '80mm', width: '80mm', margin: '2mm 4mm' },      // 80 的机器能印 72 毫米宽，58 的能印 48 毫米
  r58: { name: '小票 58 毫米', page: '58mm', width: '58mm', margin: '2mm 5mm' },
}

function usePaper(defaultPaper: string) {
  const [size, setSize] = useState(defaultPaper), [long, setLong] = useState(200)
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
    else if (!printer && platform !== 'ios') toast('当前设备未提交打印任务', 'bad')
  })
  const [image, preparing] = useSubmit(async (share: boolean) => (await import('../paper-image')).paperImage(title, share))
  useBack(BACK.guard, () => busy || preparing)
  const zoom = Math.min(1, (useWidth() - 24) / ((parseInt(SIZES[paper.split(' ').at(-1)!].width) * 96) / 25.4))
  useEffect(() => void (document.title = title), [title])
  return <div className="print-page"><div className="print-bar">{bar}<span className="push" />
    <button className="btn" disabled={busy || preparing} onClick={() => image(false)}>{preparing ? '生成中…' : '保存图片'}</button>
    {(device || !!navigator.canShare) && <button className="btn" disabled={busy || preparing} onClick={() => image(true)}>分享图片</button>}
    <button className="btn" disabled={busy || preparing} onClick={close}>关闭</button>{printer && paper.startsWith('slip') && <button className="btn" disabled={busy || preparing} onClick={() => run(true)}>临时选择已配对小票机</button>}<button className="btn main" disabled={busy || preparing} onClick={() => run(false)}>{printer ? '系统打印' : '打印'}</button></div><div className={`paper ${paper}`} style={{ zoom }}>{children}</div></div>
}

export function PrintDoc() {
  usePrintRoute()
  const { id } = useParams(), { data: d, error } = useGet<Row>(`/docs/${id}`)
  if (error) return <Failed text={error.message} />
  if (!d) return <Loading full />
  return <Paper key={id} d={d} id={id!} />
}

function Paper({ d, id }: { d: Row; id: string }) {
  const { company, settings, can } = useMe(), prefix = usePeripheralKey(), { label, visible } = useFields(d.type)
  const [plan] = useState(() => planFor(prefix,d.type))
  const [params]=useSearchParams()
  const initialContract=params.get('template')==='contract' && ['sale','sale_order','purchase','purchase_order'].includes(d.type)
  const [size, setSize, css] = usePaper(initialContract?'a4':plan.paper)
  const [send, show] = useState(false), [custom, setTitle] = useState(plan.title)
  const [template, setTemplate] = useState<string>(initialContract?'contract':plan.template)
  const [terms, setTerms] = useState('')
  const [showPrice, setShowPrice] = useState(true), [showDebt, setShowDebt] = useState(false)
  const contract = template === 'contract', simple = template === 'simple'
  const k = KINDS[d.type], slip = size.startsWith('r'), prices = showPrice && !!k.priced && !d.masked
  // 关掉的字段不印；备注列里真有内容时照常印，免得漏掉写在单上的话
  const spec = visible('spec'), each = prices && visible('price'), gift = label('gift', '赠品'), who = label('party', k.party === 'customer' ? '客户' : '供应商')
  const remark = visible('note') || d.lines.some((x: Row) => x.gift || x.note || (!simple && (x.batches?.length || x.serials?.length)))
  const sum = (f: (x: Row) => string) => d.lines.reduce((a: ReturnType<typeof big>, x: Row) => a.plus(f(x)), big(0)).toString()
  const name = contract ? ({ sale:'销售合同', sale_order:'预售合同', purchase:'采购合同', purchase_order:'预购合同' } as Record<string,string>)[d.type] : k.name
  const { title, address, footer } = headingOf(plan, settings, company.name, custom)
  const attrs=(x:Row)=>plan.attributes && !simple && Object.keys(x.attributes??{}).length>0 &&
    <small className="sub">{Object.entries(x.attributes).map(([k,v])=>k+' '+v).join(' · ')}</small>
  const bar = <>
    {!!settings.headings?.length && <Pick value={custom} aria-label="常用抬头" empty="企业抬头" onChange={setTitle} options={settings.headings.map(h=>[h.title,h.title])}/>}
    <Pick value={template} aria-label="版式" onChange={(v) => { setTemplate(v); if (v === 'contract') setSize('a4') }}
      options={[['standard','标准明细'],['simple','精简'],...(['sale','sale_order','purchase','purchase_order'].includes(d.type) ? [['contract','合同'] as const] : [])]} />
    <Text aria-label="抬头" style={{ width:148 }} value={custom} placeholder={settings.print_title || company.name} onChange={setTitle} maxLength={80} />
    {contract && <Text aria-label="约定条款" style={{ width:200 }} value={terms} placeholder="填写交货、结算等约定" onChange={setTerms} maxLength={1000} />}
    {!contract && <Pick value={size} onChange={setSize} options={Object.entries(SIZES).map(([v, s]) => [v, s.name] as const)} aria-label="纸张" />}
    {k.priced && !d.masked && <label className="check"><input type="checkbox" checked={showPrice} onChange={(e) => setShowPrice(e.target.checked)} />打印价格</label>}
    {!contract && (printer || can('print.cloud')) && <button className="btn" onClick={() => show(true)}>设备小票与记录</button>}
    {prices && k.owe && d.party_balance !== undefined && <label className="check"><input type="checkbox" checked={showDebt} onChange={(e) => setShowDebt(e.target.checked)} />打印当前累计欠款</label>}
  </>
  const contact = [settings.print_phone && `电话 ${settings.print_phone}`, address].filter(Boolean).join('　')
  const even = big(d.total).eq(d.goods)      // 有优惠或运费时，大写金额跟着应收走，不和货款合计写在一行
  const money_ = prices && !k.party && slip ? <span>合计 <b>{money(d.total)}</b></span> : prices && k.party && <>
    {big(d.tax ?? 0).gt(0) && <span>其中税额 {money(d.tax)}</span>}
    {big(d.deposit_applied ?? 0).gt(0) && <span>定金抵扣 {money(d.deposit_applied)}</span>}
    {k.pay && <span>{k.pay} {money(d.paid)}</span>}
    {big(d.redeem ?? 0).gt(0) && <span>储值抵扣 {money(d.redeem)}</span>}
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
    <>
    {send && <SendSheet type={d.type} options={{ doc:d.id,prices,title,address,footer,debt:showDebt && prices,template,paper:size }} onPrinted={printed} onClose={() => show(false)} />}
    <Frame title={`${name} ${d.no}`} paper={`${slip ? 'slip ' : ''}${SIZES[size].form ? 'form ' : ''}${plan.font === 2 ? 'large ' : ''}${size}`} bar={bar} onPrint={printed}>
      {css}
      <h1>{title}</h1><h2>{name}{d.status === 'draft' && '（未审核）'}{d.status === 'void' && '（已作废）'}</h2>
      {contract && <div className="wrap"><p>买方　{k.party === 'customer' ? d.party_name : title}</p><p>卖方　{k.party === 'customer' ? title : d.party_name}</p></div>}
      {plan.sizes && <Sizes rows={d.lines} />}
      {slip ? <>
        <p>单号 {d.no}</p><p>{label('date', '日期')} {d.date}</p>{d.party_name && <p>{who} {d.party_name}</p>}{visible('salesman') && d.salesman_name && <p>{label('salesman', '业务员')} {d.salesman_name}</p>}
        <hr />
        {d.lines.map((x: Row) => <div className="slip-line" key={x.n}><div>{x.bundle && '〔' + x.bundle + '〕'}{x.name} {spec && x.spec}{x.gift && `（${label('gift', '赠')}）`}{attrs(x)}{x.note && <small className="sub wrap">{x.note}</small>}</div><div className="row-between"><span>{qty(x.qty)}{x.unit}{each && !x.gift && ` × ${price(big(x.price).times(x.rate ?? 100).div(100).toString())}`}</span>{prices && <span>{money(x.amount)}</span>}</div></div>)}
        <hr />
        <div className="row-between"><span>共 {d.lines.length} 种</span><span>{qty(sum((x) => x.qty))} 件</span></div>
        {money_ && <div className="slip-sum">{money_}</div>}
        {d.note && <p>{label('note', '备注')} {d.note}</p>}{!simple && contact && <p>{contact}</p>}{footer && <p className="foot">{footer}</p>}
      </> : <>
        <div className="p-head">
          {k.party ? <span className="two">{who}：{d.party_name}{d.party_phone && `　${d.party_phone}`}</span> : <span className="two">{d.reason && `类型：${REASONS[d.type]?.[d.reason]}`}</span>}<span>单号：{d.no}</span><span>{label('date', '日期')}：{d.date}</span>
          <span className="two">{k.party === 'customer' && visible('address') && (d.address || d.party_address) && `${label('address', '送货地址')}：${d.address || d.party_address}`}</span><span>{label('warehouse', '仓库')}：{d.warehouse_name}{d.to_warehouse_name && ` → ${d.to_warehouse_name}`}</span>{visible('salesman') && d.salesman_name && <span>{label('salesman', '业务员')}：{d.salesman_name}</span>}
        </div>
        <table><thead><tr><th>序号</th><th>编号</th><th>{label('product', '商品名称')}</th>{spec && <th>{label('spec', '规格')}</th>}<th>{label('unit', '单位')}</th><th>{label('qty', '数量')}</th>{each && <th>{label('price', '单价')}</th>}{prices && <th>金额</th>}{remark && <th>{label('note', '备注')}</th>}</tr></thead>
          <tbody>{d.lines.map((x: Row) => <tr key={x.n}><td className="c">{x.n}</td><td>{x.code}</td><td>{x.name}{attrs(x)}{x.bundle && <small className="sub">套餐 · {x.bundle}</small>}</td>{spec && <td>{x.spec}</td>}<td className="c">{x.unit}</td><td className="r">{qty(x.qty)}</td>{each && <td className="r">{x.gift ? '' : price(big(x.price).times(x.rate ?? 100).div(100).toString())}</td>}{prices && <td className="r">{money(x.amount)}</td>}{remark && <td>{x.gift && gift + ' '}{x.note} {!simple && <>{x.batches?.map((r:Row) => r.batch).join(' ')} {x.serials?.join(' ')}</>}</td>}</tr>)}
            <tr className="sum"><td colSpan={spec ? 5 : 4}>合计{prices && k.party && even && `　${capital(d.total)}`}</td><td className="r">{qty(sum((x) => x.qty))}</td>{each && <td />}{prices && <td className="r">{money(d.goods)}</td>}{remark && <td />}</tr></tbody></table>
        {money_ && <div className="p-money">{money_}</div>}
        {d.note && <p>{label('note', '备注')}：{d.note}</p>}
        {footer && <p>{footer}</p>}
        <div className="p-sign"><span>制单：{d.maker_name}</span><span>审核：{d.approver_name}</span><span>送货：</span><span>{k.party === 'customer' ? who : '收货'}签字：</span></div>
        {contract && <div className="stack"><p className="wrap">双方约定　{terms || '________________________________'}</p>
          <div className="p-sign"><span>买方签章　____________</span><span>卖方签章　____________</span></div></div>}
        {!simple && contact && <p className="p-contact">{contact}</p>}
      </>}
    </Frame></>
  )
}

function Sizes({ rows }: { rows: Row[] }) {
  const grouped = new Map<string, { title: string; amounts: Map<string, ReturnType<typeof big>> }>()
  for (const x of rows) {
    const { 尺码, 尺寸, ...rest } = x.attributes ?? {}
    const size = 尺码 || 尺寸
    if (!size) continue
    const attrs = Object.entries(rest).sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0)
    const key = JSON.stringify([x.family, x.name, attrs, x.unit])
    const title = [x.name, ...attrs.map(([,value]) => value), x.unit].join(' ')
    if (!grouped.has(key)) grouped.set(key, { title, amounts: new Map() })
    const { amounts } = grouped.get(key)!
    amounts.set(size, (amounts.get(size) ?? big(0)).plus(x.qty))
  }
  return Array.from(grouped.entries()).map(([key,{title,amounts}]) => <div key={key}><b>{title}</b>
    <div className="row">{Array.from(amounts.entries()).map(([k,v]) => <span key={k}>{k} × {qty(v.toString())}</span>)}</div></div>)
}

export function PrintStatement() {
  usePrintRoute()
  const { id } = useParams(), { today, company } = useMe(), [q, setQ] = useSearchParams()
  const since = q.get('since') ?? today.slice(0, 8) + '01', until = q.get('until') ?? today
  const returns = q.get('returns') ?? 'true'
  const { data: s, error } = useGet<Row>(`/parties/${id}/statement`, { since, until, returns }, { keep:false })
  if (error) return <Failed text={error.message} />
  if (!s) return <Loading full />
  const customer = s.party.kind === 'customer'
  return (
    <Frame title={`${s.party.name} 对账单`} paper="a4" bar={<><Range all={false} since={since} until={until} today={today} onChange={(a, b) => setQ({ since: a, until: b, returns }, { replace: true })} /><label className="check"><input type="checkbox" checked={returns !== 'false'} onChange={(e) => setQ({ since, until, returns:String(e.target.checked) }, { replace:true })} />列出退货</label></>}>
      <style>{'@page { size: A4 portrait; margin: 12mm; } .paper { width: 210mm; }'}</style>
      <h1>{s.title || company.name}</h1><h2>对账单</h2>
      {s.scoped && <p>仅列授权范围内的记录</p>}
      <div className="p-head"><span className="two">{customer ? '客户' : '供应商'}：{s.party.name}{s.party.phone && `　${s.party.phone}`}</span><span className="two">期间：{since} 至 {until}</span></div>
      <table><thead><tr><th>日期</th><th>业务</th><th>单号</th><th>内容</th><th>增加</th><th>减少</th><th>余额</th></tr></thead>
        <tbody><tr><td /><td>期初</td><td /><td /><td /><td /><td className="r">{money(s.start)}</td></tr>
          {s.rows.map((r: Row, i: number) => <tr key={i}><td className="nw">{r.date}</td><td className="nw">{r.name}</td><td className="nw">{r.no}</td><td>{r.brief || r.note}</td><td className="r">{big(r.amount).gt(0) && money(r.amount)}</td><td className="r">{big(r.amount).lt(0) && money(big(r.amount).abs().toString())}</td><td className="r">{money(r.after)}</td></tr>)}
          {!big(s.hidden_returns ?? 0).eq(0) && <tr><td colSpan={7}>退货合计 {money(s.hidden_returns)} · 明细已隐藏，余额包含退货</td></tr>}
          <tr className="sum"><td colSpan={4}>期末{customer ? '应收' : '应付'}　{capital(s.end)}</td><td colSpan={3} className="r">{money(s.end)}</td></tr></tbody></table>
      <p className="p-contact">本期{customer?'实收':'实付'}净额 {money(s.paid)}　优惠 {money(s.discount)}</p>
      <div className="p-sign"><span>对账人：</span><span>{customer ? '客户' : '供应商'}确认：</span><span>日期：</span></div>
      {(s.settings.print_phone || s.settings.print_address) && <p className="p-contact">{[s.settings.print_phone, s.settings.print_address].filter(Boolean).join('　')}</p>}
    </Frame>
  )
}
