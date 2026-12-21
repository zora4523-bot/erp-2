import { Check, Minus, Plus, Printer, RotateCcw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { ApiError, newKey, post, refresh, useGet, type Row } from '../../api'
import { big, money, plain, price, qty } from '../../format'
import { useMe } from '../../session'
import { Badge, Empty, Field, Loading, Num, Sheet, Text, toast, useNarrow, useSubmit } from '../../ui'
import { canApproveSale, maxReturnQty, type CheckoutResult, type ReturnPreview } from './model'

type Props = {
  src: number
  onClose: () => void
  onDone?: (res: CheckoutResult) => void
}

export function ReturnModal({ src, onClose, onDone }: Props) {
  const me = useMe(), small = useNarrow()
  const doc = useGet<Row>(`/docs/${src}`, undefined, { fresh: true })
  const fundsQ = useGet('/funds')
  const d = doc.data
  const ptsQ = useGet<Row>(d?.party && !d.party_default ? `/retail/points/${d.party}` : null, undefined, { keep: false })

  const [qtys, setQtys] = useState<Record<number, string>>({})
  const [fund, setFund] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const [key, setKey] = useState(() => newKey())
  const [preview, setPreview] = useState<ReturnPreview | null>(null)
  const [done, setDone] = useState<CheckoutResult | null>(null)
  const [inited, setInited] = useState<string>('')

  const activeFunds: Row[] = (fundsQ.data?.rows ?? []).filter((f: Row) => f.active)

  useEffect(() => {
    if (!d || !fundsQ.data) return
    const sig = `${d.id}:${d.version}:${d.lines?.map((x: Row) => x.done).join(',')}`
    if (sig === inited) return
    setInited(sig)
    const next: Record<number, string> = {}
    for (const l of (d.lines ?? []) as Row[]) {
      const m = maxReturnQty(l.base, l.done, l.factor)
      next[l.n] = m.gt(0) ? plain(m.toString()) : ''
    }
    setQtys(next)
    const origOk = activeFunds.some((f) => f.id === d.paid_fund)
    setFund(origOk ? d.paid_fund : (activeFunds.find((f) => f.is_default)?.id ?? activeFunds[0]?.id ?? null))
    setPreview(null)
    setKey(newKey())
  }, [d, fundsQ.data]) // eslint-disable-line

  const mutate = (fn: () => void) => {
    fn()
    setPreview(null)
    setKey(newKey())
  }

  const lines: Row[] = d?.lines ?? []
  const refundable = lines.filter((l) => maxReturnQty(l.base, l.done, l.factor).gt(0))
  const selected = lines
    .map((l) => ({ line: l, qty: qtys[l.n] ?? '', max: maxReturnQty(l.base, l.done, l.factor) }))
    .filter((x) => x.qty !== '' && big(x.qty).gt(0))

  const buildPayload = () => {
    if (!selected.length) throw new Error('请填写至少一行退货数量')
    for (const x of selected) {
      if (big(x.qty).gt(x.max)) throw new Error(`${x.line.name} 超过剩余可退数量 ${qty(x.max.toString())}${x.line.unit}`)
    }
    return {
      key,
      src,
      lines: selected.map((x) => ({ src_line: x.line.n, qty: plain(x.qty) })),
      paid_fund: fund,
      note: note.trim(),
    }
  }

  const [runPreview, previewing] = useSubmit(async () => {
    const res = await post<ReturnPreview>('/retail/return/preview', buildPayload())
    setPreview(res)
  })

  const [runSubmit, submitting] = useSubmit(async () => {
    if (!preview) throw new Error('请先核算应退金额和扣回积分')
    try {
      const res = await post<CheckoutResult>('/retail/return', {
        ...buildPayload(),
        paid_fund: preview.paid_fund ?? fund,
        paid: preview.paid,
      })
      await refresh()
      setDone(res)
      toast(res.repeated ? '该笔退款刚才已提交成功' : `退款成功：${res.no}`)
      onDone?.(res)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setPreview(null)
        doc.refetch()
      }
      throw e
    }
  })

  const canDo = canApproveSale(me)
  const fillAll = (yes: boolean) => mutate(() => {
    const next: Record<number, string> = {}
    for (const l of lines) {
      const m = maxReturnQty(l.base, l.done, l.factor)
      next[l.n] = yes && m.gt(0) ? plain(m.toString()) : ''
    }
    setQtys(next)
  })

  const fundName = activeFunds.find((f) => f.id === (preview?.paid_fund ?? fund))?.name ?? d?.paid_fund_name ?? '默认账户'

  const foot = done ? (
    <>
      <a className="btn" href={`/print/doc/${done.id}`} target="_blank" rel="noreferrer"><Printer size={15} />打印退货单</a>
      <button className="btn main" onClick={onClose}>完成</button>
    </>
  ) : d && refundable.length > 0 && canDo ? (
    <>
      <button className="btn" onClick={onClose}>取消</button>
      <span className="push" />
      <button className="btn" disabled={previewing || submitting || !selected.length} onClick={() => runPreview()}>
        {previewing ? '核算中…' : preview ? '重新核算' : '核算退款与扣分'}
      </button>
      <button className="btn main" disabled={!preview || submitting || previewing} onClick={() => runSubmit()}>
        <RotateCcw size={15} />{submitting ? '提交中…' : '确认退款并提交'}
      </button>
    </>
  ) : (
    <button className="btn" onClick={onClose}>关闭</button>
  )

  return (
    <Sheet title={d ? `零售退货 · 原单 ${d.no}` : '零售退货'} wide onClose={onClose} foot={foot}>
      {doc.error || fundsQ.error ? (
        <Empty text={(doc.error ?? fundsQ.error)!.message}><button className="btn" onClick={() => doc.refetch()}>重试</button></Empty>
      ) : !d || !fundsQ.data || (doc.isEnabled && !doc.isFetchedAfterMount) ? (
        <Loading />
      ) : done ? (
        <div className="stack">
          <div className="retail-receipt" style={{ marginBottom: 0 }}>
            <Check size={18} />
            <span>退货单 <b>{done.no}</b> 已生效，实退 <b>¥{money(done.paid)}</b>，积分变动 <b>{qty(done.points)}</b></span>
          </div>
        </div>
      ) : !canDo ? (
        <Empty text="你没有零售退货结清权限（需要开销售单且具备审核权限，或开启“保存就生效”）" />
      ) : d.type !== 'sale' || d.status !== 'done' ? (
        <Empty text="只能对已生效的零售销售小票办理退货" />
      ) : !refundable.length ? (
        <Empty text="这张小票的商品已经全部退完，没有剩余可退数量" />
      ) : (
        <div className="stack">
          <dl className="facts" style={{ padding: '4px 0' }}>
            <div><dt>客户</dt><dd>{d.party_name ?? '散客'}</dd></div>
            <div><dt>仓库</dt><dd>{d.warehouse_name}</dd></div>
            <div><dt>原单日期</dt><dd>{d.date}</dd></div>
            <div><dt>原实收</dt><dd>¥{money(d.paid)}（{d.paid_fund_name ?? '—'}）</dd></div>
            {!d.party_default && ptsQ.data && <div><dt>客户当前积分</dt><dd className="strong">{qty(ptsQ.data.points)}</dd></div>}
          </dl>

          <div className="row">
            <span className="soft">按原单剩余可退数量填写本次退货：</span>
            <span className="push" />
            <button type="button" className="btn tiny" onClick={() => fillAll(true)}>全部退清</button>
            <button type="button" className="btn tiny" onClick={() => fillAll(false)}>清空数量</button>
          </div>

          {small ? (
            <div className="cards">
              {lines.map((l) => {
                const m = maxReturnQty(l.base, l.done, l.factor)
                const v = qtys[l.n] ?? ''
                const selIdx = selected.findIndex((x) => x.line.n === l.n)
                return (
                  <div className="card-row" key={l.n} style={{ paddingInline: 2 }}>
                    <div className="line">
                      <b>{l.name}{l.gift && <> <Badge tone="main">赠</Badge></>}</b>
                      {m.lte(0) ? <Badge tone="mute">已退完</Badge> : <small className="soft">可退 {qty(m.toString())}{l.unit}</small>}
                    </div>
                    <div className="line mute"><small>原购 {qty(l.qty)}{l.unit} · 单价 {l.gift ? '0.00' : price(l.price)}</small>{selIdx >= 0 && preview && <span className="strong bad-text">退 ¥{money(preview.amounts[selIdx])}</span>}</div>
                    {m.gt(0) && (
                      <div className="row" style={{ marginTop: 8 }}>
                        <span className="stepper">
                          <button type="button" aria-label="减少" onClick={() => mutate(() => setQtys((old) => ({ ...old, [l.n]: big(v).gt(1) ? plain(big(v).minus(1).toString()) : '' })))}><Minus size={15} /></button>
                          <Num places={6} aria-label={`${l.name} 退货数量`} value={v} placeholder="0" onChange={(nv) => mutate(() => setQtys((old) => ({ ...old, [l.n]: big(nv).gt(m) ? plain(m.toString()) : nv })))} />
                          <button type="button" aria-label="增加" onClick={() => mutate(() => setQtys((old) => { const n = big(v).plus(1); return { ...old, [l.n]: plain((n.gt(m) ? m : n).toString()) } }))}><Plus size={15} /></button>
                        </span>
                        <span>{l.unit}</span>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="table-box">
              <table className="dense">
                <thead>
                  <tr>
                    <th style={{ width: 38 }}>#</th>
                    <th>商品</th>
                    <th className="r">原购</th>
                    <th className="r">剩余可退</th>
                    <th className="r" style={{ width: 150 }}>本次退货</th>
                    {preview && <th className="r">核算应退</th>}
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l) => {
                    const m = maxReturnQty(l.base, l.done, l.factor)
                    const v = qtys[l.n] ?? ''
                    const selIdx = selected.findIndex((x) => x.line.n === l.n)
                    return (
                      <tr key={l.n}>
                        <td className="mute">{l.n}</td>
                        <td>{l.name}{l.gift && <> <Badge tone="main">赠</Badge></>}<span className="sub">{[l.spec, l.gift ? '赠品' : `单价 ${price(l.price)}`].filter(Boolean).join(' · ')}</span></td>
                        <td className="r">{qty(l.qty)} {l.unit}</td>
                        <td className="r">{m.lte(0) ? <Badge tone="mute">已退完</Badge> : `${qty(m.toString())} ${l.unit}`}</td>
                        <td className="r">
                          {m.gt(0) && (
                            <span className="stepper">
                              <button type="button" aria-label="减少" onClick={() => mutate(() => setQtys((old) => ({ ...old, [l.n]: big(v).gt(1) ? plain(big(v).minus(1).toString()) : '' })))}><Minus size={14} /></button>
                              <Num places={6} aria-label={`${l.name} 退货数量`} value={v} placeholder="0" onChange={(nv) => mutate(() => setQtys((old) => ({ ...old, [l.n]: big(nv).gt(m) ? plain(m.toString()) : nv })))} />
                              <button type="button" aria-label="增加" onClick={() => mutate(() => setQtys((old) => { const n = big(v).plus(1); return { ...old, [l.n]: plain((n.gt(m) ? m : n).toString()) } }))}><Plus size={14} /></button>
                            </span>
                          )}
                        </td>
                        {preview && <td className="r strong bad-text">{selIdx >= 0 ? `¥${money(preview.amounts[selIdx])}` : '—'}</td>}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="grid">
            <Field label="退款账户">
              <div className="retail-funds">
                {activeFunds.map((f) => (
                  <button type="button" key={f.id} className={`chip ${fund === f.id ? 'on' : ''}`} onClick={() => mutate(() => setFund(f.id))}>
                    {f.name}
                  </button>
                ))}
              </div>
            </Field>
            <Field label="退货备注">
              <Text value={note} maxLength={500} placeholder="可选" onChange={(v) => mutate(() => setNote(v))} />
            </Field>
          </div>

          {preview && (
            <div className="retail-confirm">
              <div className="line"><span>核算应退金额（{fundName}）</span><b className="amount">¥{money(preview.paid)}</b></div>
              <div className="line">
                <span>本次扣回积分</span>
                <b className={big(preview.points).lt(0) ? 'bad-text' : ''}>{qty(preview.points)}</b>
              </div>
              <small className="soft">确认无误后点击“确认退款并提交”，若网络异常重试将复用同一提交编号，不会重复退款。</small>
            </div>
          )}
        </div>
      )}
    </Sheet>
  )
}
