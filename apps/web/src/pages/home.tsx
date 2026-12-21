import { ChevronRight } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { useGet, type Row } from '../api'
import { big, money, qty, short } from '../format'
import { CREATE } from '../shell'
import { useMe } from '../session'
import { Empty, Loading, Page, Stat, useNarrow } from '../ui'

export function Home() {
  const { can, company } = useMe(), small = useNarrow(), { data: d, error } = useGet<Row>('/home')
  if (error) return <Empty text={error.message} />
  if (!d) return <Loading />
  const fresh = !d.ready.docs && can('product.edit') && can('sale.edit'), sale = !!d.day
  const gain = (x: Row) => `${x.docs} 张单${x.profit !== undefined ? `，毛利 ${short(x.profit)}` : ''}`
  return (
    <Page title={small ? company.name : '首页'} sub={<span className="soft">{d.today}</span>}
      actions={!small && <>{CREATE.filter(([t, , , p]) => ['sale', 'purchase'].includes(t) && can(p)).map(([t, name, Icon]) => <Link key={t} className="btn" to={`/docs/${t}/new`}><Icon size={16} />开{name}</Link>)}{can('cash.edit') && <Link className="btn" to="/cash?new=receive">收款</Link>}</>}>
      {fresh && <section className="card pad" style={{ marginBottom: 16 }}><h2 style={{ marginBottom: 12 }}>三步开始使用</h2><div className="steps">
        <Link to="/products?open=new" className={d.ready.products ? 'over' : ''}><span>录入商品<small>可以一个个建，也可以在“商品”里从 Excel 导入。手上有多少货填在“期初库存”。</small></span></Link>
        <Link to="/parties/customer"><span>录入客户和供应商<small>以前的欠款填在“期初欠款”，以后收款时一起结清。</small></span></Link>
        <Link to="/docs/sale/new"><span>开第一张销售单<small>保存后库存自动减少，客户欠款自动增加。</small></span></Link></div></section>}
      <div className="stats">
        {sale && <><Stat label="今天销售" value={short(d.day.amount)} sub={<>{gain(d.day)}<br />昨天 {short(d.yesterday.amount)}</>} to={`/docs/sale?since=${d.today}&until=${d.today}`} /><Stat label="本月销售" value={short(d.month.amount)} sub={gain(d.month)} to={can('report.view') ? '/reports/sales' : undefined} /></>}
        {d.receivable !== undefined && <><Stat label="客户欠我们" value={short(d.receivable)} to="/parties/customer?owe=true" />{d.payable !== undefined && <Stat label="我们欠供应商" value={short(d.payable)} to="/parties/supplier?owe=true" />}{d.funds !== undefined && <Stat label="账户里的钱" value={short(d.funds)} to="/funds" />}</>}
        {d.stock_value !== undefined && <Stat label="库存金额" value={short(d.stock_value)} to="/stock" />}
      </div>
      <div className={sale && !fresh ? 'cols' : 'cols one'}>
        {sale && !fresh && <section className="card"><h2>最近 30 天销售额</h2>{d.trend.some((r: Row) => !big(r.amount).eq(0)) ? <Trend rows={d.trend} /> : <p className="mute" style={{ padding: '4px 18px 18px' }}>最近 30 天还没有已审核的销售单</p>}</section>}
        <div className="stack">
          <section className="card todo"><h2 style={{ paddingBottom: 8 }}>待办</h2>{d.todo.length ? d.todo.map((t: Row) => <Link key={t.name} to={t.to}><span>{t.name}</span><span className="row"><b className="n">{t.count}</b><ChevronRight size={16} className="mute" /></span></Link>) : <p className="mute" style={{ padding: '4px 18px 16px' }}>没有要处理的事</p>}</section>
          {sale && d.top.length > 0 && <section className="card"><h2>本月热销</h2><div className="rank"><ol>{d.top.map((t: Row) => <li key={t.id}><span className="ell">{t.name} <small className="mute">{qty(t.qty)}{t.unit}</small></span><span className="n">{money(t.amount)}</span><i className="meter" style={{ width: `${Math.max(0, big(t.amount).div(big(d.top[0].amount).gt(0) ? d.top[0].amount : 1).times(100).toNumber())}%` }} /></li>)}</ol></div></section>}
        </div>
      </div>
    </Page>
  )
}

/** 每天一根柱子。鼠标移上去或手指点一下看那天的数字。 */
function Trend({ rows }: { rows: Row[] }) {
  const box = useRef<HTMLDivElement>(null), [width, setWidth] = useState(600), [at, setAt] = useState<number | null>(null)
  useEffect(() => {
    const o = new ResizeObserver(([e]) => setWidth(e.contentRect.width))
    o.observe(box.current!)
    return () => o.disconnect()
  }, [])
  const height = 210, foot = 22, left = 46, top = 14, values = rows.map((r) => Number(r.amount)), peak = Math.max(...values, 0), low = Math.min(...values, 0)
  const unit = 10 ** Math.floor(Math.log10(Math.max(peak - low, 1))), step = [0.2, 0.25, 0.5, 1, 2, 2.5, 5].map((x) => x * unit).find((s) => (peak - low) / s <= 4) ?? unit
  const max = Math.ceil(peak / step) * step || step * 4, min = Math.floor(low / step) * step, ticks: number[] = []
  for (let v = min; v <= max + step / 2; v += step) ticks.push(v)
  const y = (v: number) => top + ((max - v) / (max - min)) * (height - foot - top), slot = (width - left) / rows.length, bar = Math.min(24, Math.max(3, slot - 2)), x = (i: number) => left + slot * i + slot / 2
  const label = (v: number) => (Math.abs(max) >= 10000 ? `${+(v / 10000).toFixed(2)}万` : v.toLocaleString('zh-CN'))
  const r = at === null ? null : rows[at]
  return (
    <div className="chart" ref={box} style={{ position: 'relative' }} onMouseLeave={() => setAt(null)}>
      <svg height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`最近 30 天销售额，最高一天 ${money(peak)}`}>
        {ticks.map((v) => <g key={v}><line className={v === 0 ? 'base-line' : 'grid-line'} x1={left} x2={width} y1={y(v)} y2={y(v)} /><text x={left - 8} y={y(v) + 4} textAnchor="end">{label(v)}</text></g>)}
        {rows.map((d, i) => {
          const v = values[i], h = Math.abs(y(v) - y(0)), round = Math.min(4, h, bar / 2), l = x(i) - bar / 2
          const shape = v >= 0 ? `M${l},${y(0)} v${-(h - round)} q0,${-round} ${round},${-round} h${bar - 2 * round} q${round},0 ${round},${round} v${h - round} z` : `M${l},${y(0)} v${h - round} q0,${round} ${round},${round} h${bar - 2 * round} q${round},0 ${round},${-round} v${-(h - round)} z`
          return <g key={d.date}>{v !== 0 && <path className={`bar ${at !== null && at !== i ? 'off' : ''}`} d={shape} />}{(rows.length - 1 - i) % (slot < 16 ? 7 : 5) === 0 && <text x={x(i)} y={height - 4} textAnchor={i === rows.length - 1 ? 'end' : 'middle'} dx={i === rows.length - 1 ? slot / 2 : 0}>{d.date.slice(5).replace('-', '/')}</text>}
            <rect className="hit" tabIndex={0} aria-label={`${d.date} 销售 ${money(d.amount)}`} x={l - (slot - bar) / 2} y={0} width={slot} height={height - foot} onMouseEnter={() => setAt(i)} onFocus={() => setAt(i)} onBlur={() => setAt(null)} onClick={() => setAt(i)} /></g>
        })}
      </svg>
      {r && <div className="tip" style={{ left: Math.min(Math.max(x(at!) + 18, 78), width - 50), top: Math.max(46, y(Math.max(values[at!], 0)) + 2) }}><b>{money(r.amount)}</b>{r.date}{r.profit !== undefined && <><br />毛利 {money(r.profit)}</>}</div>}
    </div>
  )
}
