import { Ban, Check, ChevronDown, Copy, Pencil, Printer, RotateCcw, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { post, refresh, useGet, type Row } from '../api'
import { useFields } from '../directory'
import { big, money, packed, price, qty, time } from '../format'
import { KINDS, REASONS, STATUS } from '../kinds'
import { inApp } from '../native'
import { useMe } from '../session'
import { ask, Badge, Empty, Loading, Menu, Page, toast, useNarrow, useSubmit } from '../ui'
import { Attachments } from './trade-options'
import { CashForm } from './cash'
import { PayBadge } from './docs'

export function DocView() {
  const { id } = useParams(), [search, setSearch] = useSearchParams(), go = useNavigate(), small = useNarrow(), { can, settings } = useMe()
  const { data: d, error } = useGet<Row>(`/docs/${id}`, undefined, { keep: false }), [paying, setPaying] = useState(false)
  const { label, visible } = useFields(d?.type ?? '')
  const [act, busy] = useSubmit(async (what: string, done: string) => {
    await post(`/docs/${id}/act`, { do: what })
    await refresh()
    toast(done)
  })
  if (error) return <Empty text={error.message} />
  if (!d) return <Loading />
  const k = KINDS[d.type], priced = !d.masked && (!!k.priced || d.type === 'stock_out' || d.type === 'debt') && d.total !== undefined, prices = priced && !!k.priced, order = d.type.endsWith('_order')
  // 关掉的字段这里也不显示；写在单上的备注、配送、发票需求和附件有内容就照常显示，折扣和赠品影响金额，用到了也显示
  const each = prices && visible('price')
  const saved = search.get('saved') && d.status === 'done'
  const collect = k.owe && k.party && d.status === 'done' && big(d.open).gt(0) && can('cash.edit') && (!d.type.endsWith('_return') || settings.auto_approve || can('cash.approve'))
  const risky = async (what: string, title: string, body: string, ok: string, done: string) => (await ask({ title, body, ok, danger: true })) && act(what, done)
  const turns: Record<string, string> = { sale: '转成销售单', purchase: '转成进货单', sale_return: '退货', purchase_return: '退货' }
  const ticketNames: Record<string, string> = { sale: '零售小票', sale_return: '零售退货', exchange: '积分兑换' }
  const cut = d.lines.some((x: Row) => !big(x.rate ?? 100).eq(100))
  const line = (x: Row) => <><Link to={'/products?open=' + x.product}>{x.name}</Link>{x.gift && <> <Badge tone="main">{label('gift', '赠品')}</Badge></>}<span className="sub">{[visible('spec') && x.spec,x.code,x.warehouse_name,x.note].filter(Boolean).join(' · ')}</span>
    {['assemble','disassemble'].includes(d.type) && <Badge tone={x.output ? 'ok' : 'warn'}>{x.output ? '产出' : '消耗'}</Badge>}
    {!!x.secondary_unit && <span className="sub">{label('secondary', '副数量')} {qty(x.secondary)} {x.secondary_unit}</span>}
    {d.type === 'count' && <span className="sub">账面 {qty(x.book)} {x.base_unit} · 实盘 {qty(x.base)} {x.base_unit}</span>}
    {d.type === 'count' && x.secondary_book !== undefined && <span className="sub">{label('secondary', '副数量')}账面 {qty(x.secondary_book)} · 差异 <Diff x={{ base:x.secondary,book:x.secondary_book }} /> {x.secondary_unit}</span>}
    {x.batches?.map((b:Row,i:number) => <span className="sub" key={i}>批号 {b.batch} · {qty(b.qty)} {x.base_unit}{x.secondary_unit && b.secondary !== undefined && ' · '+qty(b.secondary)+' '+x.secondary_unit} {b.expires}</span>)}
    {!x.batches?.length && x.batch && <span className="sub">批号 {x.batch} {x.made} {x.expires}</span>}
    {x.bundle && <span className="sub">套餐 · {x.bundle}</span>}
      {!!x.serials?.length && <details className="wrap"><summary>{x.serials.length} 个串码</summary>
      {x.serials.map((v:string) => <span key={v}>{can('stock.view') ? <Link to={'/stock/serials?history=true&q='+encodeURIComponent(v)}>{v}</Link> : v} </span>)}
    </details>}
    {big(x.tax_rate).gt(0) && <span className="sub">{label('tax', '税率')} {x.tax_rate}% · 税额 {money(x.tax)}</span>}
    {x.cost !== undefined && d.status === 'done' && !order && <span className="sub">成本 {money(x.cost)}
      {(d.type === 'sale' || d.type === 'sale_return') && <> · 毛利 {money(big(x.net).minus(x.cost).times(d.type === 'sale' ? 1 : -1).toString())}{big(x.net).gt(0) && ' · 毛利率 '+big(x.net).minus(x.cost).times(100).div(x.net).round(2).toString()+'%'}</>}
      {big(x.expense).gt(0) && ' · 分摊支出 ' + money(x.expense)}</span>}
    {order && <span className="sub">未交 {qty(big(x.base).minus(x.done).toString())} {x.base_unit}</span>}
  </>
  const many = (x: Row) => <>{qty(x.qty)} {x.unit}{!big(x.factor).eq(1) && <span className="sub">{qty(x.base)} {x.base_unit}</span>}</>
  return (
    <Page back title={`${ticketNames[d.ticket_kind] ?? k.name} ${d.no}`} sub={<span className="row"><Badge tone={STATUS[d.status][1]}>{STATUS[d.status][0]}</Badge>{d.closed && <Badge>已终止</Badge>}{k.owe && <PayBadge r={d} />}</span>}
      actions={<>
        {d.can.approve && <button className="btn main" disabled={busy} onClick={() => act('approve', '已审核')}><Check size={16} />审核</button>}
        {collect && <button className="btn main" onClick={() => setPaying(true)}>{{ sale: '收款', purchase: '付款', sale_return: '退款', purchase_return: '收回退款' }[d.type as string]}</button>}
        {d.can.turn.map((t: string) => <Link key={t} className={`btn ${order ? 'main' : ''}`} to={`/docs/${t}/new?src=${id}`}>{turns[t]}</Link>)}
        {d.can.retail_return && <Link className="btn main" to={`/retail/returns?src=${id}`}>零售退货</Link>}
        {d.can.exchange && <Link className="btn main" to={`/exchange?open=${id}`}>查看兑换单</Link>}
        {d.can.edit && <Link className="btn" to={`/doc/${id}/edit`}><Pencil size={15} />修改</Link>}
        {d.type !== 'debt' && <Link className="btn" to={`/print/doc/${id}`} target={inApp ? undefined : '_blank'} rel="noreferrer"><Printer size={16} />打印与分享</Link>}
        {d.type !== 'debt' && (!d.ticket_kind || d.can.void) && <Menu button={<>更多<ChevronDown size={15} /></>}>{(close) => <>
          {!d.ticket_kind && can(k.module + '.edit') && !['count'].includes(d.type) && <Link to={`/docs/${d.type}/new?copy=${id}`}><Copy size={16} />照这张再开一张</Link>}
          {d.can.unapprove && <button onClick={() => (close(), risky('unapprove', '反审核这张单？', '库存、欠款和当场收付的钱都会退回到开单前，改好后可以重新审核。', '反审核', '已退回草稿'))}><Undo2 size={16} />反审核</button>}
          {order && d.status === 'done' && can(k.module + '.edit') && (d.closed ? <button onClick={() => (close(), act('reopen', '已恢复'))}><RotateCcw size={16} />恢复订单</button>
            : <button onClick={() => (close(), risky('close', '终止这张订单？', '还没交的数量不再交了，以后可以恢复。', '终止', '已终止'))}><Ban size={16} />终止订单</button>)}
          {d.can.void && <button className="bad-text" onClick={() => (close(), risky('void', '作废这张单？', d.status === 'done' ? '库存、欠款和当场收付的钱都会退回去，作废后不能恢复。' : '作废后不能恢复。', '作废', '已作废'))}><Ban size={16} />作废</button>}
        </>}</Menu>}
      </>}>
      {saved && <div className="done-bar"><Check size={18} /><span>已保存{d.total!=null && k.party && ' '+money(d.total)+' 元'}，{k.stock || ['transfer','count','assemble','disassemble'].includes(d.type) ? '库存已更新' : '可以开始处理'}。</span><span className="push" /><Link className="btn tiny" to={`/docs/${d.type}/new`}>再开一张</Link>{k.party && <Link className="btn tiny" to={`/print/doc/${id}`}>电子单据</Link>}{['sale','sale_order','purchase','purchase_order'].includes(d.type) && <Link className="btn tiny" to={`/print/doc/${id}?template=contract`}>预览合同</Link>}<button className="btn tiny" onClick={() => setSearch({}, { replace: true })}>知道了</button></div>}
      <div className="card">
        <dl className="facts">
          {d.party_name && <div><dt>{label('party', k.party === 'supplier' ? '供应商' : '客户')}</dt><dd><Link to={`/party/${d.party}`}>{d.party_name}</Link></dd></div>}
          {d.warehouse_name && <div><dt>{label('warehouse', d.type === 'transfer' ? '调出仓库' : '仓库')}</dt><dd>{d.warehouse_name}</dd></div>}
          {d.to_warehouse_name && <div><dt>调入仓库</dt><dd>{d.to_warehouse_name}</dd></div>}
          {d.reason && <div><dt>类型</dt><dd>{REASONS[d.type]?.[d.reason]}</dd></div>}
          <div><dt>{label('date', '日期')}</dt><dd>{d.date}</dd></div>
          {d.type !== 'debt' && <div><dt>打印次数</dt><dd>{d.printed} 次</dd></div>}
          {visible('salesman') && d.salesman_name && <div><dt>{label('salesman', '业务员')}</dt><dd>{d.salesman_name}</dd></div>}
          <div><dt>制单</dt><dd>{d.maker_name} {time(d.created_at)}</dd></div>
          {d.prepared_by && <div><dt>实际录入</dt><dd>{d.entered_by_name}</dd></div>}
          {d.approver_name && <div><dt>审核</dt><dd>{d.approver_name} {time(d.approved_at)}</dd></div>}
          {d.src_no && <div><dt>来自</dt><dd><Link to={`/doc/${d.src}`}>{KINDS[d.src_type].name} {d.src_no}</Link></dd></div>}
          {visible('address') && d.address && <div className="wide"><dt>{label('address', d.type.startsWith('purchase') ? '收货地址' : '送货地址')}</dt><dd>{d.address}</dd></div>}
          {d.delivery && <div><dt>{label('delivery', '配送')}</dt><dd>{d.delivery}</dd></div>}
          {d.invoice && <div><dt>{label('invoice', '发票需求')}</dt><dd>{d.invoice}</dd></div>}
          {!!d.attachments?.length && <div className="wide"><dt>{label('attachments', '附件')}</dt><dd><Attachments values={d.attachments} /></dd></div>}
          {d.note && <div className="wide"><dt>{label('note', '备注')}</dt><dd>{d.note}</dd></div>}
        </dl>
      </div>
      {d.lines.length > 0 && <div className="card">
        {small ? <div className="cards">{d.lines.map((x: Row) => <div className="card-row" key={x.n}><div className="line"><span>{line(x)}</span>{prices && <span className="amount">{money(x.amount)}</span>}</div>
          <div className="line soft"><span>{qty(x.qty)} {x.unit}{each && ` × ${price(x.price)}`}{prices && !big(x.rate).eq(100) && ` × ${qty(x.rate)}%`}</span>{d.type === 'count' ? <Diff x={x} /> : order && d.status === 'done' && <small>已交 {qty(x.done)} / {qty(x.base)}</small>}</div></div>)}</div>
          : <div className="table-box"><table>
            <thead><tr><th style={{ width: 44 }}>#</th><th>{label('product', '商品')}</th><th className="r">{d.type === 'count' ? '实际数量' : label('qty', '数量')}</th>{d.type === 'count' && <><th className="r">账面</th><th className="r">差异</th></>}{prices && <>{each && <th className="r">{label('price', '单价')}</th>}{cut && <th className="r">{label('rate', '折扣')}</th>}<th className="r">金额</th></>}{order && <th className="r">已交 / 总数</th>}{d.cost !== undefined && d.type === 'sale' && d.status === 'done' && <th className="r">毛利</th>}</tr></thead>
            <tbody>{d.lines.map((x: Row) => <tr key={x.n}><td className="mute">{x.n}</td><td>{line(x)}</td><td className="r">{many(x)}</td>{d.type === 'count' && <><td className="r">{packed(x.book, x.base_unit)}</td><td className="r"><Diff x={x} /></td></>}
              {prices && <>{each && <td className="r">{x.gift ? '' : price(x.price)}</td>}{cut && <td className="r">{big(x.rate).eq(100) ? '' : `${qty(x.rate)}%`}</td>}<td className="r strong">{money(x.amount)}</td></>}{order && <td className="r">{qty(x.done)} / {qty(x.base)}</td>}
              {d.cost !== undefined && d.type === 'sale' && d.status === 'done' && <td className="r soft">{money(big(x.net).minus(x.cost).toString())}</td>}</tr>)}</tbody>
          </table></div>}
        {priced && <div className="sum-box">
          {(big(d.discount).gt(0) || big(d.fee).gt(0)) && <div className="sum-line"><span>货款</span><span className="n">{money(d.goods)}</span></div>}
          {big(d.discount).gt(0) && <div className="sum-line"><span>优惠</span><span className="n">-{money(d.discount)}</span></div>}
          {big(d.fee).gt(0) && <div className="sum-line"><span>其他费用</span><span className="n">{money(d.fee)}</span></div>}
          <div className="sum-line total"><span>{k.due ?? '合计'}</span><b>{money(d.total)}</b></div>
          {k.owe && d.status === 'done' && <><div className="sum-line"><span>已结</span><span className="n">{money(d.settled)}</span></div><div className="sum-line"><span>未结</span><span className={`n strong ${big(d.open).gt(0) ? 'bad-text' : ''}`}>{money(d.open)}</span></div></>}
          {!k.owe && k.pay && big(d.paid).gt(0) && <div className="sum-line"><span>定金（{d.paid_fund_name ?? '默认账户'}）</span><span className="n">{money(d.paid)}</span></div>}
          {big(d.deposit_applied).gt(0) && <div className="sum-line"><span>原订单定金抵扣</span><b>{money(d.deposit_applied)}</b></div>}
          {order && d.deposit_left !== undefined && <div className="sum-line"><span>剩余定金</span><b>{money(d.deposit_left)}</b></div>}
          {big(d.expense).gt(0) && <div className="sum-line"><span>另付支出</span><b>{money(d.expense)}</b></div>}
          {big(d.tax).gt(0) && <div className="sum-line"><span>其中税额</span><b>{money(d.tax)}</b></div>}
          {big(d.redeem).gt(0) && <div className="sum-line"><span>储值抵扣</span><b>{money(d.redeem)}</b></div>}
          {d.status === 'draft' && k.owe && k.pay && big(d.paid).gt(0) && <div className="sum-line"><span>审核时{k.pay.replace('本次', '')}</span><span className="n">{money(d.paid)}</span></div>}
          {d.cost !== undefined && d.status === 'done' && d.type === 'sale' && <div className="sum-line"><span>毛利</span><span className="n">{money(big(d.total).minus(d.cost).toString())}</span></div>}
          {d.party_balance !== undefined && k.party && !big(d.party_balance).eq(0) && <div className="sum-line"><span>{k.party === 'customer' ? '客户现在共欠' : '现在共欠供应商'}</span><span className="n">{money(d.party_balance)}</span></div>}
        </div>}
      </div>}
      {(d.after.length > 0 || d.money.length > 0) && <div className="card"><h2>相关单据</h2><div className="todo" style={{ padding: '8px 0' }}>
        {d.after.map((x: Row) => <Link key={x.id} to={`/doc/${x.id}`}><span>{x.type_name} {x.no} <span className="mute">{x.date}</span> {x.status === 'draft' && <Badge tone="warn">未审核</Badge>}</span>{x.total !== undefined && <span className="n">{money(x.total)}</span>}</Link>)}
        {d.money.map((x: Row) => can('cash.view') && !x.type.startsWith('offset_') ? <Link key={x.id} to={`/cash?open=${x.id}`}><span>{x.type_name} {x.no} <span className="mute">{x.date}</span></span><span className="n">{money(x.amount)}</span></Link> : <a key={x.id}><span>{x.type_name} {x.no} <span className="mute">{x.date}</span></span><span className="n">{money(x.amount)}</span></a>)}
      </div></div>}
      {paying && <CashForm type={{ sale: 'receive', purchase: 'pay', sale_return: 'refund', purchase_return: 'pay_back' }[d.type as string]!} party={{ id: d.party, name: d.party_name }} doc={Number(id)} onClose={() => setPaying(false)} />}
      {d.status === 'draft' && !d.can.approve && !d.can.exchange && <p className="soft" style={{ marginTop: 14 }}>这张单还没生效，等有审核权限的同事处理。<button className="link" onClick={() => go(`/docs/${d.type}`)}>回到列表</button></p>}
    </Page>
  )
}

function Diff({ x }: { x: Row }) {
  const n = big(x.base).minus(x.book)
  return <span className={n.lt(0) ? 'bad-text' : n.gt(0) ? 'ok-text' : 'mute'}>{n.eq(0) ? '相符' : `${n.gt(0) ? '+' : ''}${qty(n.toString())}`}</span>
}
