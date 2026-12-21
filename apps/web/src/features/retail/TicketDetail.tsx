import { Link } from 'react-router'
import { inApp } from '../../native'
import { Ban, Printer, RotateCcw } from 'lucide-react'
import { post, refresh, useGet, type Row } from '../../api'
import { big, money, price, qty, time } from '../../format'
import { STATUS } from '../../kinds'
import { useMe } from '../../session'
import { ask, Badge, Empty, Loading, Sheet, toast, useNarrow, useSubmit } from '../../ui'
import { canApproveSale } from './model'

type Props = {
  id: number
  points?: string
  onClose: () => void
  onReturn?: (docId: number) => void
}

export function TicketDetail({ id, points, onClose, onReturn }: Props) {
  const me = useMe(), small = useNarrow()
  const { data: d, error, refetch } = useGet<Row>(`/docs/${id}`, undefined, { keep: false })
  const [voidIt, busy] = useSubmit(async () => {
    await post(`/docs/${id}/act`, { do: 'void' })
    await refresh()
    toast('已作废')
    onClose()
  })

  const canRet = d?.can?.retail_return
    && canApproveSale(me, 'sale_return') && !!onReturn

  const foot = d ? (
    <>
      {d.can?.void && (
        <button className="btn warn-line" disabled={busy} onClick={async () => (await ask({
          title: '作废这张零售单？',
          body: '库存、收退款和积分都会退回，作废后不能恢复。',
          ok: '作废',
          danger: true,
        })) && voidIt()}>
          <Ban size={15} />作废
        </button>
      )}
      <span className="push" />
      <Link className="btn" to={`/print/doc/${id}`} target={inApp ? undefined : '_blank'} rel="noreferrer"><Printer size={15} />打印</Link>
      {canRet && <button className="btn main" onClick={() => (onClose(), onReturn!(id))}><RotateCcw size={15} />办理退货</button>}
    </>
  ) : undefined

  return (
    <Sheet title={d ? `${d.type === 'sale_return' ? '零售退货' : '零售小票'} ${d.no}` : '小票明细'} wide onClose={onClose} foot={foot}>
      {error ? (
        <Empty text={error.message}><button className="btn" onClick={() => refetch()}>重试</button></Empty>
      ) : !d ? (
        <Loading />
      ) : (
        <div className="stack">
          <dl className="facts" style={{ padding: '4px 0' }}>
            <div><dt>状态</dt><dd><Badge tone={STATUS[d.status]?.[1]}>{STATUS[d.status]?.[0] ?? d.status}</Badge></dd></div>
            <div><dt>日期</dt><dd>{d.date}</dd></div>
            <div><dt>客户</dt><dd>{d.party_name ?? '散客'}</dd></div>
            <div><dt>仓库</dt><dd>{d.warehouse_name}</dd></div>
            <div><dt>收银员</dt><dd>{d.maker_name}</dd></div>
            <div><dt>账户</dt><dd>{d.paid_fund_name ?? '—'}</dd></div>
            <div><dt>时间</dt><dd>{time(d.created_at)}</dd></div>
            {points !== undefined && <div><dt>积分变动</dt><dd className={big(points).lt(0) ? 'bad-text strong' : big(points).gt(0) ? 'ok-text strong' : ''}>{big(points).gt(0) ? `+${qty(points)}` : qty(points)}</dd></div>}
            {d.src_no && <div><dt>原小票</dt><dd>{d.src_no}</dd></div>}
            {d.note && <div className="wide"><dt>备注</dt><dd>{d.note}</dd></div>}
          </dl>

          {small ? (
            <div className="cards">
              {d.lines.map((x: Row) => (
                <div className="card-row" key={x.n} style={{ paddingInline: 2 }}>
                  <div className="line">
                    <b>{x.name}{x.gift && <> <Badge tone="main">赠</Badge></>}</b>
                    <span className="amount">{money(d.status === 'done' ? x.net : x.amount)}</span>
                  </div>
                  <div className="line soft">
                    <span>{qty(x.qty)} {x.unit}{!x.gift && ` × ${price(x.price)}`}{!big(x.rate ?? 100).eq(100) && ` × ${qty(x.rate)}%`}</span>
                    {d.type === 'sale' && big(x.done).gt(0) && <small>已退 {qty(x.done)} {x.base_unit}</small>}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="table-box">
              <table className="dense">
                <thead>
                  <tr>
                    <th style={{ width: 38 }}>#</th>
                    <th>商品</th>
                    <th className="r">数量</th>
                    <th className="r">单价</th>
                    <th className="r">折后额</th>
                    {d.type === 'sale' && <th className="r">已退</th>}
                  </tr>
                </thead>
                <tbody>
                  {d.lines.map((x: Row) => (
                    <tr key={x.n}>
                      <td className="mute">{x.n}</td>
                      <td>{x.name}{x.gift && <> <Badge tone="main">赠</Badge></>}<span className="sub">{[x.spec, x.code].filter(Boolean).join(' · ')}</span></td>
                      <td className="r">{qty(x.qty)} {x.unit}</td>
                      <td className="r">{x.gift ? '0.00' : price(x.price)}{!x.gift && !big(x.rate ?? 100).eq(100) && <span className="sub">{qty(x.rate)}%</span>}</td>
                      <td className="r strong">{money(d.status === 'done' ? x.net : x.amount)}</td>
                      {d.type === 'sale' && <td className="r soft">{big(x.done).gt(0) ? `${qty(x.done)} ${x.base_unit}` : '—'}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="sum-box" style={{ padding: '4px 0' }}>
            {big(d.discount).gt(0) && <><div className="sum-line"><span>货款</span><span className="n">{money(d.goods)}</span></div>
              <div className="sum-line"><span>优惠</span><span className="n">-{money(d.discount)}</span></div></>}
            <div className="sum-line total"><span>{d.type === 'sale_return' ? '实退' : '实收'}</span><b>¥{money(d.paid)}</b></div>
          </div>

          {d.after?.length > 0 && (
            <div>
              <h3 className="soft" style={{ marginBottom: 6 }}>关联退货</h3>
              {d.after.map((x: Row) => (
                <div className="line" key={x.id} style={{ padding: '4px 0' }}>
                  <span>{x.no} <span className="mute">{x.date}</span></span>
                  <span className="n">¥{money(x.total)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Sheet>
  )
}
