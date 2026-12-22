/** 上纸的内容：货单和对账单怎么排。打印预览、保存图片、Windows 客户端的纸样窗口都用这一份，只看给它的数据，不查接口。 */
import type { SheetView } from '../../../desktop/src/contract'
import type { Row } from '../api'
import { big, capital, money, price, qty } from '../format'
import { KINDS, REASONS } from '../kinds'
import type { Settings } from '../session'

export type { SheetView }
export type Firm = { name: string; settings: Pick<Settings, 'print_title' | 'print_phone' | 'print_address' | 'print_foot' | 'headings'> }

export const SIZES: Record<string, { name: string; page: string; width: string; margin: string }> = {
  a4: { name: 'A4 纸', page: 'A4 portrait', width: '210mm', margin: '12mm' },
  triple: { name: '三联单 241×140', page: '241mm 140mm', width: '241mm', margin: '6mm 10mm' },
  r80: { name: '小票 80 毫米', page: '80mm', width: '80mm', margin: '2mm 4mm' },      // 80 的机器能印 72 毫米宽，58 的能印 48 毫米
  r58: { name: '小票 58 毫米', page: '58mm', width: '58mm', margin: '2mm 5mm' },
}

export const paperClass = (v: Pick<SheetView, 'size' | 'large'>) => `${v.size.startsWith('r') ? 'slip ' : ''}${v.large ? 'large ' : ''}${v.size}`
/** 小票是卷纸，没有固定长度：内容多长，纸就多长。long 是毫米 */
export const pageCss = (size: string, long: number) => `@page { size: ${SIZES[size].page}${size.startsWith('r') ? ` ${long}mm` : ''}; margin: ${SIZES[size].margin}; } .paper { width: ${SIZES[size].width}; }`

export function DocSheet({ d, view, company }: { d: Row; view: SheetView; company: Firm }) {
  const { settings } = company, k = KINDS[d.type], slip = view.size.startsWith('r'), contract = view.template === 'contract', simple = view.template === 'simple'
  const prices = view.prices && !!k.priced && !d.masked, title = view.title || settings.print_title || company.name, { terms } = view
  const heading = settings.headings?.find((h) => h.title === view.title)
  const address = heading?.address ?? settings.print_address, footer = view.footer || (heading?.note ?? settings.print_foot)
  const name = docName(d.type, view.template)
  const sum = (f: (x: Row) => string) => d.lines.reduce((a: ReturnType<typeof big>, x: Row) => a.plus(f(x)), big(0)).toString()
  const attrs = (x: Row) => view.attributes && !simple && Object.keys(x.attributes ?? {}).length > 0 &&
    <small className="sub">{Object.entries(x.attributes).map(([k, v]) => k + ' ' + v).join(' · ')}</small>
  const contact = [settings.print_phone && `电话 ${settings.print_phone}`, address].filter(Boolean).join('　')
  const even = prices && big(d.total).eq(d.goods)      // 有优惠或运费时，大写金额跟着应收走，不和货款合计写在一行
  const money_ = prices && !k.party && slip ? <span>合计 <b>{money(d.total)}</b></span> : prices && k.party && <>
    {big(d.tax ?? 0).gt(0) && <span>其中税额 {money(d.tax)}</span>}
    {big(d.deposit_applied ?? 0).gt(0) && <span>定金抵扣 {money(d.deposit_applied)}</span>}
    {k.pay && <span>{k.pay} {money(d.paid)}</span>}
    {big(d.redeem ?? 0).gt(0) && <span>储值抵扣 {money(d.redeem)}</span>}
    {big(d.discount).gt(0) && <span>优惠 {money(d.discount)}</span>}{big(d.fee).gt(0) && <span>其他费用 {money(d.fee)}</span>}
    <span>{k.due} <b>{money(d.total)}</b>{!slip && !even && `（${capital(d.total)}）`}</span>{k.owe && <span>已结 {money(d.status === 'done' ? d.settled : d.paid)}</span>}{k.owe && d.status === 'done' && big(d.open).gt(0) && <span>未结 {money(d.open)}</span>}
    {view.debt && d.party_balance !== undefined && <span>当前累计欠款 {money(d.party_balance)}</span>}
  </>
  return <>
    <h1>{title}</h1><h2>{name}{d.status === 'draft' && '（未审核）'}{d.status === 'void' && '（已作废）'}</h2>
    {contract && <div className="wrap"><p>买方　{k.party === 'customer' ? d.party_name : title}</p><p>卖方　{k.party === 'customer' ? title : d.party_name}</p></div>}
    {view.sizes && <Sizes rows={d.lines} />}
    {slip ? <>
      <p>单号 {d.no}</p><p>日期 {d.date}</p>{d.party_name && <p>{k.party === 'customer' ? '客户' : '供应商'} {d.party_name}</p>}{d.salesman_name && <p>业务员 {d.salesman_name}</p>}
      <hr />
      {d.lines.map((x: Row) => <div className="slip-line" key={x.n}><div>{x.bundle && '〔' + x.bundle + '〕'}{x.name} {x.spec}{x.gift && '（赠）'}{attrs(x)}</div><div className="row-between"><span>{qty(x.qty)}{x.unit}{prices && !x.gift && ` × ${price(big(x.price).times(x.rate ?? 100).div(100).toString())}`}</span>{prices && <span>{money(x.amount)}</span>}</div></div>)}
      <hr />
      <div className="row-between"><span>共 {d.lines.length} 种</span><span>{qty(sum((x) => x.qty))} 件</span></div>
      {money_ && <div className="slip-sum">{money_}</div>}
      {d.note && <p>备注 {d.note}</p>}{!simple && contact && <p>{contact}</p>}{footer && <p className="foot">{footer}</p>}
    </> : <>
      <div className="p-head">
        {k.party ? <span className="two">{k.party === 'customer' ? '客户' : '供应商'}：{d.party_name}{d.party_phone && `　${d.party_phone}`}</span> : <span className="two">{d.reason && `类型：${REASONS[d.type]?.[d.reason]}`}</span>}<span>单号：{d.no}</span><span>日期：{d.date}</span>
        <span className="two">{k.party === 'customer' && (d.address || d.party_address) && `送货地址：${d.address || d.party_address}`}</span><span>仓库：{d.warehouse_name}{d.to_warehouse_name && ` → ${d.to_warehouse_name}`}</span>{d.salesman_name && <span>业务员：{d.salesman_name}</span>}
      </div>
      <table><thead><tr><th>序号</th><th>编号</th><th>商品名称</th><th>规格</th><th>单位</th><th>数量</th>{prices && <><th>单价</th><th>金额</th></>}<th>备注</th></tr></thead>
        <tbody>{d.lines.map((x: Row) => <tr key={x.n}><td className="c">{x.n}</td><td>{x.code}</td><td>{x.name}{attrs(x)}{x.bundle && <small className="sub">套餐 · {x.bundle}</small>}</td><td>{x.spec}</td><td className="c">{x.unit}</td><td className="r">{qty(x.qty)}</td>{prices && <><td className="r">{x.gift ? '' : price(big(x.price).times(x.rate ?? 100).div(100).toString())}</td><td className="r">{money(x.amount)}</td></>}<td>{x.gift ? '赠品 ' : ''}{x.note} {!simple && <>{x.batches?.map((r:Row) => r.batch).join(' ')} {x.serials?.join(' ')}</>}</td></tr>)}
          <tr className="sum"><td colSpan={5}>合计{prices && k.party && even && `　${capital(d.total)}`}</td><td className="r">{qty(sum((x) => x.qty))}</td>{prices && <><td /><td className="r">{money(d.goods)}</td></>}<td /></tr></tbody></table>
      {money_ && <div className="p-money">{money_}</div>}
      {d.note && <p>备注：{d.note}</p>}
      {footer && <p>{footer}</p>}
      <div className="p-sign"><span>制单：{d.maker_name}</span><span>审核：{d.approver_name}</span><span>送货：</span><span>{k.party === 'customer' ? '客户' : '收货'}签字：</span></div>
      {contract && <div className="stack"><p className="wrap">双方约定　{terms || '________________________________'}</p>
        <div className="p-sign"><span>买方签章　____________</span><span>卖方签章　____________</span></div></div>}
      {!simple && contact && <p className="p-contact">{contact}</p>}
    </>}
  </>
}

export const docName = (type: string, template: string) => (template === 'contract' ? ({ sale: '销售合同', sale_order: '预售合同', purchase: '采购合同', purchase_order: '预购合同' } as Record<string, string>)[type] : undefined) ?? KINDS[type].name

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
export function StatementSheet({ s, since, until, company }: { s: Row; since: string; until: string; company: { name: string } }) {
  const customer = s.party.kind === 'customer'
  return <>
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
  </>
}
