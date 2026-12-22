import { lazy, Suspense, useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { client, post, useGet, type Row } from '../api'
import { KINDS } from '../kinds'
import { device, printer } from '../android'
import { BACK, bars, canGoBack, goBack, inApp, platform, print, useBack, useKey } from '../native'
import { useMe } from '../session'
import { Empty, Loading, Pick, Range, Text, toast, useSubmit } from '../ui'

import { desktop, prefs } from '../desktop'
import { SendSheet } from './devices'
import { planFor, usePeripheralKey } from '../peripherals'
import { DocSheet, docName, pageCss, paperClass, SIZES, StatementSheet, type SheetView } from './sheet'

const DeskFrame = lazy(() => import('./desktop-print').then((m) => ({ default: m.DeskFrame })))

function usePaper(defaultPaper: string) {
  const [size, setSize] = useState(defaultPaper), [long, setLong] = useState(200)
  const s = SIZES[size] ? size : 'a4', slip = s.startsWith('r')
  useLayoutEffect(() => {      // 小票是卷纸，没有固定长度：内容多长，纸就多长
    const box = slip && document.querySelector<HTMLElement>('.paper')
    if (box) setLong(Math.ceil((box.offsetHeight * 25.4) / 96) + 4)
  })
  return [s, (v: string) => (prefs.setItem('paper', v), setSize(v)), <style key="p">{pageCss(s, long)}</style>] as const
}

export const useWidth = () => useSyncExternalStore((f) => (window.addEventListener('resize', f), () => window.removeEventListener('resize', f)), () => document.documentElement.clientWidth)

/** 纸按真实宽度排版；手机屏幕放不下时整张缩小，打印出来还是原来大小 */
/** 关掉打印页：在 App 和同一个窗口里就回上一页，网页上单独开的窗口就关掉 */
const close = () => inApp ? goBack() : (history.length > 1 && !window.opener ? history.back() : window.close())

/**
 * 打印页不在外壳里。没加载出来或出错时，手机 App 里先给一个带返回的导航栏，网页上给一个“关闭”；
 * 加载出来以后由 Frame 换成打印页自己的“关闭”和“打印”。
 */
function usePrintRoute() {
  useKey('Escape', () => goBack())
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
  const { company, settings, can } = useMe(), prefix = usePeripheralKey()
  const [plan] = useState(() => planFor(prefix,d.type))
  const [params]=useSearchParams()
  const initialContract=params.get('template')==='contract' && ['sale','sale_order','purchase','purchase_order'].includes(d.type)
  const [size, setSize, css] = usePaper(initialContract?'a4':plan.paper)
  const [send, show] = useState(false), [custom, setTitle] = useState(plan.title)
  const [template, setTemplate] = useState<SheetView['template']>(initialContract?'contract':plan.template)
  const [terms, setTerms] = useState('')
  const [showPrice, setShowPrice] = useState(true), [showDebt, setShowDebt] = useState(false)
  const contract = template === 'contract', k = KINDS[d.type], prices = showPrice && !!k.priced && !d.masked
  const heading = settings.headings?.find((h) => h.title === custom)
  const view: SheetView = {
    size: size as SheetView['size'], template, title: custom, terms: contract ? terms : '', footer: custom === plan.title ? plan.footer : '', prices, debt: showDebt && prices && !!k.owe && d.party_balance !== undefined,
    attributes: plan.attributes, sizes: plan.sizes, large: plan.font === 2, since: '', until: '', returns: true,
  }
  const name = docName(d.type, template)
  const bar = <>
    {!!settings.headings?.length && <Pick value={custom} aria-label="常用抬头" empty="企业抬头" onChange={setTitle} options={settings.headings.map(h=>[h.title,h.title])}/>}
    <Pick value={template} aria-label="版式" onChange={(v) => { setTemplate(v); if (v === 'contract') setSize('a4') }}
      options={[['standard','标准明细'],['simple','精简'],...(['sale','sale_order','purchase','purchase_order'].includes(d.type) ? [['contract','合同'] as const] : [])]} />
    <Text aria-label="抬头" style={{ width:148 }} value={custom} placeholder={settings.print_title || company.name} onChange={setTitle} maxLength={80} />
    {contract && <Text aria-label="约定条款" style={{ width:200 }} value={terms} placeholder="填写交货、结算等约定" onChange={setTerms} maxLength={1000} />}
    {!contract && <Pick value={size} onChange={setSize} options={Object.entries(SIZES).map(([v, s]) => [v, s.name] as const)} aria-label="纸张" />}
    {k.priced && !d.masked && <label className="check"><input type="checkbox" checked={showPrice} onChange={(e) => setShowPrice(e.target.checked)} />打印价格</label>}
    {!contract && !desktop && (printer || can('print.cloud')) && <button className="btn" onClick={() => show(true)}>设备小票与记录</button>}
    {prices && k.owe && d.party_balance !== undefined && <label className="check"><input type="checkbox" checked={showDebt} onChange={(e) => setShowDebt(e.target.checked)} />打印当前累计欠款</label>}
  </>
  // 记次返回最新单据。立即显示服务器确认的次数，重新打开详情和列表时再复核。
  const counted = (updated: Row) => {
    const detail = `/docs/${id}`
    client.setQueryData([detail, null], updated)
    void client.invalidateQueries({ predicate: (q) => q.queryKey[0] === '/docs' || q.queryKey[0] === detail, refetchType: 'none' })
  }
  const printed = async () => {
    if (!can(k.module + '.view')) return
    try {
      counted(await post<Row>(`/docs/${id}/act`, { do: 'printed' }))
    } catch {
      toast('打印已提交，但未能确认打印次数。请先检查出纸情况。', 'bad')
    }
  }
  if (desktop) return <Suspense fallback={<Loading full />}><DeskFrame title={`${name} ${d.no}`} bar={bar} source={{ kind: 'doc', ref: id, view }} close={close} onPrinted={counted} /></Suspense>
  return (
    <>
    {send && <SendSheet type={d.type} options={{ doc:d.id,prices,title:custom || settings.print_title || company.name,address:heading?.address ?? settings.print_address,footer:view.footer || (heading?.note ?? settings.print_foot),debt:view.debt,template,paper:size }} onPrinted={printed} onClose={() => show(false)} />}
    <Frame title={`${name} ${d.no}`} paper={paperClass(view)} bar={bar} onPrint={printed}>
      {css}
      <DocSheet d={d} view={view} company={company} />
    </Frame></>
  )
}

const PLAIN: SheetView = { size: 'a4', template: 'standard', title: '', terms: '', footer: '', prices: true, debt: false, attributes: false, sizes: false, large: false, since: '', until: '', returns: true }

export function PrintStatement() {
  usePrintRoute()
  const { id } = useParams(), { today, company } = useMe(), [q, setQ] = useSearchParams()
  const since = q.get('since') ?? today.slice(0, 8) + '01', until = q.get('until') ?? today
  const returns = q.get('returns') ?? 'true'
  const { data: s, error } = useGet<Row>(`/parties/${id}/statement`, { since, until, returns }, { keep:false })
  if (error) return <Failed text={error.message} />
  if (!s) return <Loading full />
  const title = `${s.party.name} 对账单`
  const bar = <><Range all={false} since={since} until={until} today={today} onChange={(a, b) => setQ({ since: a, until: b, returns }, { replace: true })} /><label className="check"><input type="checkbox" checked={returns !== 'false'} onChange={(e) => setQ({ since, until, returns:String(e.target.checked) }, { replace:true })} />列出退货</label></>
  if (desktop) return <Suspense fallback={<Loading full />}><DeskFrame title={title} bar={bar} source={{ kind: 'statement', ref: id!, view: { ...PLAIN, since, until, returns: returns !== 'false' } }} close={close} /></Suspense>
  return (
    <Frame title={title} paper="a4" bar={bar}>
      <style>{pageCss('a4', 0)}</style>
      <StatementSheet s={s} since={since} until={until} company={company} />
    </Frame>
  )
}
