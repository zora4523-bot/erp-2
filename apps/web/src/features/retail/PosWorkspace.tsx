import { Barcode, Check, Gift, Minus, Pause, Play, Plus, Printer, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, newKey, post, query, refresh, useGet, type Row } from '../../api'
import { big, half, money, packed, plain, price as showPrice, qty as showQty } from '../../format'
import { useMe } from '../../session'
import { ask, Badge, Combo, Empty, Field, Loading, Num, Pick, Sheet, Text, toast, useNarrow, useSame, useSubmit } from '../../ui'
import {
  canApproveSale, MAX_HOLDS, holdTotal, lineAmount, loadHolds, resolveRetailPrice, roundDownDiscount, saveHolds, uid, unitFactor,
  type CartLine, type CheckoutResult, type HeldTicket, type PriceResolver, type PricingContext,
} from './model'
import { useScanQueue } from '../useScanQueue'
import QuickGoods from './QuickGoods'
import { KitPicker, kitGroups, scanKit, withoutItem, type KitItem } from '../KitPicker'
import { TicketDetail } from './TicketDetail'

type Props = {
  priceResolver?: PriceResolver
  onReturn?: (docId: number) => void
}

export function PosWorkspace({ priceResolver = resolveRetailPrice, onReturn }: Props) {
  const me = useMe(), small = useNarrow()
  const book = `${me.company.edition ?? 0}:${me.company.generation ?? 0}`
  const homesQ = useGet('/warehouses')
  const fundsQ = useGet('/funds')
  const custsQ = useGet('/parties', { kind: 'customer', size: 50, hot: true })
  const catsQ = useGet(small ? '/categories' : null)

  const mine: Row[] = useMemo(
    () => (homesQ.data?.rows ?? []).filter((w: Row) => w.active && (!me.company.warehouses || me.company.warehouses.includes(w.id))),
    [homesQ.data, me.company.warehouses],
  )
  const activeFunds: Row[] = useMemo(() => (fundsQ.data?.rows ?? []).filter((f: Row) => f.active), [fundsQ.data])
  const walkin: Row | undefined = useMemo(
    () => (custsQ.data?.rows ?? []).find((p: Row) => p.is_default),
    [custsQ.data],
  )

  const [warehouse, setWarehouse] = useState<number>(0)
  const [party, setParty] = useState<{ id: number; name: string; walkin: boolean; level: string } | null>(null)
  const [paidFund, setPaidFund] = useState<number | null>(null)
  const [lines, showLines] = useState<CartLine[]>([])
  const [discount, setDiscount] = useState('')
  const [note, setNote] = useState('')
  const [key, setKey] = useState(() => newKey())
  const [scanText, setScanText] = useState('')
  const [shortIds, setShortIds] = useState<number[]>([])
  const [seen, setSeen] = useState<Record<number, Row>>({})
  const [holds, setHolds] = useState<HeldTicket[]>(() => loadHolds(me.company.id, me.account.id, book))
  const [holdsOpen, setHoldsOpen] = useState(false)
  const [receipt, setReceipt] = useState<(CheckoutResult & { partyName: string; walkin: boolean }) | null>(null)
  const [viewDoc, setViewDoc] = useState<{ id: number; points?: string } | null>(null)

  const live = useRef(lines)
  const setLines = (x: CartLine[] | ((all: CartLine[]) => CartLine[])) => showLines((live.current = typeof x === 'function' ? x(live.current) : x))
  const scanRef = useRef<HTMLInputElement>(null)
  const { enqueue, scanning } = useScanQueue()
  const same = useSame<Row>()

  useEffect(() => {
    if (!warehouse && mine.length) setWarehouse((mine.find((w) => w.is_default) ?? mine[0]).id)
  }, [mine, warehouse])

  useEffect(() => {
    if (!party && walkin) setParty({ id: walkin.id, name: walkin.name, walkin: !!walkin.is_default, level: walkin.level ?? 'retail' })
  }, [walkin, party])

  useEffect(() => {
    if (!paidFund && activeFunds.length) setPaidFund((activeFunds.find((f) => f.is_default) ?? activeFunds[0]).id)
  }, [activeFunds, paidFund])

  const ids = [...new Set(lines.map((l) => l.product))].sort((a, b) => a - b).join()
  const prodCtx = { warehouse: warehouse || undefined, party: party?.id, kind: 'sale' }
  const got = useGet(ids && warehouse ? '/products' : null, { ids, size: 500, ...prodCtx }, { keep: false })
  const info = useMemo(
    () => ({ ...seen, ...Object.fromEntries(((got.data?.rows ?? []) as Row[]).map((p) => [p.id, p])) }) as Record<number, Row>,
    [got.data, seen],
  )
  const ptsQ = useGet<Row>(party && !party.walkin ? `/retail/points/${party.id}` : null, undefined, { keep: false })

  const lastParty = useRef<number | null>(null)
  useEffect(() => {
    if (!got.data || !party || lastParty.current === party.id) return
    lastParty.current = party.id
    const byId = Object.fromEntries((got.data.rows as Row[]).map((p) => [p.id, p]))
    const ctx: PricingContext = { partyId: party.id, partyLevel: party.level, warehouseId: warehouse || null }
    setLines((all) => all.map((l) => {
      if (l.kit || l.touched || l.gift || !byId[l.product]) return l
      const q = priceResolver(byId[l.product], l.unit, ctx)
      return { ...l, price: q.price, rate: q.rate ?? '100' }
    }))
  }, [got.data, party?.id]) // eslint-disable-line

  const canCheckout = canApproveSale(me)
  const canPrice = me.can('price.edit')
  const pricingCtx: PricingContext = { partyId: party?.id ?? null, partyLevel: party?.level, warehouseId: warehouse || null }

  const sums = lines.map(lineAmount)
  const goods = sums.reduce((a, b) => a.plus(b), big(0))
  const maxRound = roundDownDiscount(goods)
  const discBig = big(discount)
  const total = half(goods.minus(discBig))
  const pieces = lines.reduce((a, l) => a.plus(big(l.qty)), big(0))
  const pointsRate = big(me.settings.points_rate ?? 0)
  const estPoints = party && !party.walkin && total.gt(0) && pointsRate.gt(0) ? half(total.times(pointsRate)) : big(0)

  const needByProduct: Record<number, ReturnType<typeof big>> = {}
  for (const l of lines) {
    const f = unitFactor(info[l.product], l.unit)
    needByProduct[l.product] = (needByProduct[l.product] ?? big(0)).plus(big(l.qty).times(f))
  }
  const lacks = (l: CartLine) => !!info[l.product] && needByProduct[l.product].gt(big(info[l.product].stock))

  const editLine = (id: string, patch: Partial<CartLine>) => {
    setLines((all) => all.map((l) => (l.uid === id ? { ...l, ...patch } : l)))
    setShortIds([])
  }

  const addProduct = (p: Row, unitName?: string) => {
    const unit = unitName ?? p.unit
    setSeen((s) => ({ ...s, [p.id]: p }))
    setShortIds([])
    const found = live.current.find((l) => !l.kit && l.product === p.id && l.unit === unit && !l.gift)
    if (found) {
      editLine(found.uid, { qty: plain(big(found.qty).plus(1).toString()) })
      return
    }
    if (live.current.length >= 500) return toast('每张单最多 500 行，请先结清当前小票', 'bad')
    const q = priceResolver(p, unit, pricingCtx)
    const next: CartLine = {
      uid: uid(),
      product: p.id,
      code: p.code ?? '',
      name: p.name,
      spec: p.spec ?? '',
      unit,
      qty: '1',
      price: q.price,
      rate: q.rate ?? '100',
      gift: false,
    }
    setLines((all) => [...all, next])
  }

  const addKit = (items: KitItem[]) => {
    if (live.current.length + items.length > 500) throw new Error('加入套餐后将超过每单 500 行的上限')
    setShortIds([])
    setLines((all) => [...all, ...items])
    scanRef.current?.focus()
  }

  const lookBarcode = async (raw: string): Promise<boolean> => {
    const code = raw.trim()
    if (!code) return false
    const byCode = await api('GET', '/products' + query({ code, size: 2, ...prodCtx })).catch((e: Error) => (toast(e.message, 'bad'), null))
    if (!byCode) return true
    if (byCode.rows.length === 1) {
      const p: Row = byCode.rows[0]
      const unit = (p.units as Row[] | undefined)?.find((u) => u.barcode === code)?.name ?? p.unit
      addProduct(p, unit)
      return true
    }
    if (!byCode.rows.length && await scanKit(code, { warehouse, mode: 'retail', add: addKit })) return true
    const byQ = await api('GET', '/products' + query({ q: code, size: 2, ...prodCtx })).catch(() => null)
    if (byQ?.rows.length === 1) {
      addProduct(byQ.rows[0])
      return true
    }
    toast(`未找到条码或编号“${code}”`, 'bad')
    return true
  }

  const scan = (code: string) => enqueue(() => lookBarcode(code))

  const locked = (l: CartLine) =>
    !!l.kit || !canPrice && !!info[l.product] && (!!info[l.product].tier_price?.[l.unit] || big(info[l.product].retail_price).gt(0) || big(info[l.product].trade_price).gt(0))

  const unitsOf = (l: CartLine) =>
    [...new Set([info[l.product]?.unit ?? l.unit, ...((info[l.product]?.units ?? []) as Row[]).map((u) => u.name), l.unit])]

  const changeUnit = (l: CartLine, unit: string) => {
    const p = info[l.product]
    if (!p) return
    const quote = priceResolver(p, unit, pricingCtx)
    editLine(l.uid, { unit, price: quote.price, rate: quote.rate ?? '100', touched: false })
  }

  const clearCart = () => {
    setLines([])
    setDiscount('')
    setNote('')
    setShortIds([])
    setKey(newKey())
    setParty(walkin ? { id: walkin.id, name: walkin.name, walkin: true, level: walkin.level ?? 'retail' } : null)
    lastParty.current = null
    requestAnimationFrame(() => scanRef.current?.focus())
  }

  const persistHolds = (next: HeldTicket[]) => {
    if (!saveHolds(me.company.id, me.account.id, book, next)) {
      toast('此标签页无法保存挂单，请检查浏览器的存储设置', 'bad')
      return false
    }
    setHolds(next)
    return true
  }

  const holdCurrent = () => {
    if (!lines.length) return toast('当前没有商品可挂单', 'bad')
    if (holds.length >= MAX_HOLDS) return toast(`最多保留 ${MAX_HOLDS} 张挂单，请先取单或删除`, 'bad')
    if (!warehouse || !party) return toast('请先选择仓库和客户', 'bad')
    const now = new Date()
    const hh = String(now.getHours()).padStart(2, '0'), mm = String(now.getMinutes()).padStart(2, '0'), ss = String(now.getSeconds()).padStart(2, '0')
    const entry: HeldTicket = {
      id: uid(),
      savedAt: `${hh}:${mm}:${ss}`,
      companyId: me.company.id,
      accountId: me.account.id,
      warehouseId: warehouse,
      partyId: party?.id ?? null,
      discount,
      paidFundId: paidFund,
      note,
      lines: lines.map((l) => ({ product: l.product, unit: l.unit, qty: l.qty, price: l.price, rate: l.rate, gift: l.gift, touched: l.touched, kit: l.kit })),
    }
    if (!persistHolds([entry, ...holds])) return
    clearCart()
    toast('已在本标签页挂单，关闭标签页前请完成结账')
  }

  const [resumeHold, resuming] = useSubmit(async (h: HeldTicket) => {
    if (h.companyId !== me.company.id || h.accountId !== me.account.id) throw new Error('挂单归属校验失败')
    if (lines.length && !(await ask({ title: '替换当前购物栏？', body: '当前未结算的商品将被替换，建议先挂单或清空。', ok: '取单替换', danger: true }))) return

    const nextWh = h.warehouseId
    if (!mine.some((w) => w.id === nextWh)) throw new Error('原仓库已不可用，挂单已保留')
    const nextFund = h.paidFundId
    if (nextFund && !activeFunds.some((f) => f.id === nextFund)) throw new Error('原收款账户已不可用，挂单已保留')
    if (!h.partyId) throw new Error('挂单缺少原客户，无法取单')
    const original = await api<Row>('GET', `/parties/${h.partyId}`)
    if (!original.active || original.kind !== 'customer') throw new Error('原客户已不可用，挂单已保留')
    const nextParty = { id: original.id, name: original.name, walkin: !!original.is_default, level: original.level ?? 'retail' }

    const pids = [...new Set(h.lines.map((l) => l.product))].join(',')
    const r = await api('GET', '/products' + query({ ids: pids, size: 500, warehouse: nextWh, party: nextParty?.id, kind: 'sale' }))
    const byId = Object.fromEntries((r.rows as Row[]).map((p) => [p.id, p]))
    const restored: CartLine[] = []
    const ctx: PricingContext = { partyId: nextParty?.id ?? null, partyLevel: nextParty?.level, warehouseId: nextWh }
    let repriced = false
    for (const l of h.lines) {
      const p = byId[l.product]
      if (!p || !p.active) throw new Error('有商品已停用或不可用，挂单已保留')
      const validUnits = [p.unit, ...((p.units ?? []) as Row[]).map((u) => u.name)]
      if (!validUnits.includes(l.unit)) throw new Error('商品单位已发生变化，挂单已保留')
      const unit = l.unit
      const quote = priceResolver(p, unit, ctx)
      restored.push({
        uid: uid(),
        product: p.id,
        code: p.code ?? '',
        name: p.name,
        spec: p.spec ?? '',
        unit,
        qty: l.qty,
        price: l.kit || (canPrice && l.touched) ? l.price : quote.price,
        rate: l.kit || (canPrice && l.touched) ? l.rate : quote.rate ?? '100',
        kit: l.kit,
        gift: canPrice ? l.gift : false,
        touched: canPrice && l.touched && unit === l.unit,
      })
      if (!lineAmount(restored[restored.length - 1]).eq(lineAmount(l))) repriced = true
    }
    if (!persistHolds(holds.filter((x) => x.id !== h.id))) return
    setSeen((s) => ({ ...s, ...byId }))
    setWarehouse(nextWh)
    setParty(nextParty)
    setPaidFund(nextFund)
    setLines(restored)
    setDiscount(h.discount)
    setNote(h.note)
    setKey(newKey())
    setShortIds([])
    setHoldsOpen(false)
    toast(repriced ? '已按最新价格取单，请核对商品金额' : '已恢复挂单')
  })

  const [checkout, busy] = useSubmit(async () => {
    if (scanning) throw new Error('请等条码查询完成后再结账')
    if (!canCheckout) throw new Error('你没有零售结账权限，请联系管理员开通销售与审核权限')
    if (!party) throw new Error('请选择客户')
    if (!warehouse) throw new Error('请选择仓库')
    if (!lines.length) throw new Error('请先扫码或添加商品')
    if (!got.data || lastParty.current !== party.id) throw new Error('请等客户价格核对完成后再结账')
    if (discBig.lt(0)) throw new Error('优惠不能为负数')
    const badQty = lines.find((l) => l.qty === '' || big(l.qty).lte(0))
    if (badQty) throw new Error(`“${badQty.name}”的数量要大于 0`)
    if (total.lt(0)) throw new Error('优惠不能超过货款')
    if (!canPrice && discBig.gt(maxRound)) throw new Error('没有改价权限，整单优惠只能抹掉不到 1 元的零头')
    if (total.gt(0) && !paidFund) throw new Error('请选择收款账户')

    const body = same([warehouse, party.id, lines, discount, paidFund, note], () => ({
      key,
      type: 'sale',
      party: party.id,
      warehouse,
      kits: kitGroups(lines),
      lines: lines.map((l) => ({
        product: l.product,
        unit: l.unit,
        qty: plain(l.qty),
        price: plain(l.price),
        rate: plain(l.rate || 100),
        gift: l.gift,
      })),
      discount: discBig.gt(0) ? discBig.toFixed(2) : '0',
      paid: total.toFixed(2),
      paid_fund: total.gt(0) ? paidFund : null,
      note: note.trim(),
    }))
    try {
      const res = await post<CheckoutResult>('/retail/checkout', body)
      await refresh()
      setReceipt({ ...res, partyName: party.name, walkin: party.walkin })
      toast(res.repeated ? `该笔小票已结清：${res.no}` : `结账成功：${res.no}`)
      clearCart()
    } catch (e) {
      if (e instanceof ApiError && e.body.products) setShortIds(e.body.products)
      throw e
    }
  })

  const updating = busy || resuming || scanning
  const canSettle = canCheckout && !updating && lines.length > 0 && !!got.data && !!party && lastParty.current === party.id
  if (homesQ.error || fundsQ.error || custsQ.error) {
    const err = (homesQ.error ?? fundsQ.error ?? custsQ.error)!
    return <Empty text={err.message}><button className="btn" onClick={() => (homesQ.refetch(), fundsQ.refetch(), custsQ.refetch())}>重试</button></Empty>
  }
  if (!homesQ.data || !fundsQ.data || !custsQ.data) return <Loading />
  if (!mine.length) return <Empty text="你没有可用的仓库授权，无法办理零售收银" />

  const groups = ((catsQ.data?.rows ?? []) as Row[]).filter((c) => c.products > 0).map((c) => [c.id, c.name] as const)
  const prodOption = (p: Row) => (
    <span className="opt">
      <span>{p.name}<small>{[p.spec, p.code].filter(Boolean).join(' · ')}</small></span>
      <span className="side-info">
        ¥{showPrice(priceResolver(p, p.unit, pricingCtx).price)}　
        <span className={big(p.stock).lte(0) ? 'bad-text' : ''}>库存 {packed(p.stock, p.unit, p.units)}</span>
      </span>
    </span>
  )

  return (
    <div>
      {!canCheckout && (
        <div className="retail-warn">
          当前账号仅可查看，不能结账（需要“开销售单”且具备“审核销售单”权限，或开启系统设置“保存就生效”）。
        </div>
      )}

      {receipt && (
        <div className="retail-receipt">
          <Check size={18} />
          <span>
            已结清 <b>{receipt.no}</b>（{receipt.partyName}）· 实收 <b>¥{money(receipt.paid)}</b>
            {!receipt.walkin && <> · 本单积分 <b>+{showQty(receipt.points)}</b></>}
          </span>
          <span className="push" />
          <button type="button" className="btn tiny" onClick={() => setViewDoc({ id: receipt.id, points: receipt.points })}>查看明细</button>
          <a className="btn tiny" href={`/print/doc/${receipt.id}`} target="_blank" rel="noreferrer"><Printer size={14} />打印小票</a>
          <button type="button" className="icon-btn" aria-label="关闭提示" onClick={() => setReceipt(null)}><X size={16} /></button>
        </div>
      )}

      <div className="retail-pos" inert={busy || resuming}>
        <div className="card">
          <div className="retail-scan">
            <span className="retail-scan-box">
              <Barcode size={17} />
              <input
                ref={scanRef}
                value={scanText}
                autoFocus={!small}
                placeholder="扫条码回车加入"
                aria-label="扫描商品条码"
                onChange={(e) => setScanText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
                  e.preventDefault()
                  const v = scanText.trim()
                  if (!v) return
                  setScanText('')
                  void scan(v)
                }}
              />
              {scanText && <button type="button" aria-label="清空条码" onClick={() => setScanText('')}><X size={14} /></button>}
            </span>
            <Combo
              text=""
              keep
              title="查找商品"
              placeholder={small ? '搜索商品' : '查找商品名称、拼音首字母或编码'}
              load={(q, more) => ['/products', { q, size: more.size, category: more.group, hot: true, ...prodCtx }]}
              groups={groups}
              show={prodOption}
              onPick={(p) => addProduct(p)}
              onEnter={scan}
            />
            {!!warehouse && <QuickGoods warehouse={warehouse} party={party} disabled={busy || resuming || scanning} onPick={(p) => addProduct(p)} />}
            <KitPicker warehouse={warehouse} mode="retail" retailOnly add={addKit} />
          </div>

          {!lines.length ? (
            <Empty text="扫码枪扫条码回车，或在上方搜索商品加入购物栏" />
          ) : small ? (
            <div className="cards">
              {lines.map((l, i) => (
                <div key={l.uid} className={`m-line ${shortIds.includes(l.product) || (lacks(l) && !me.settings.allow_negative) ? 'short' : ''}`}>
                  <div className="line">
                    <b>{i + 1}. {l.name}<small className="mute"> {l.spec}</small>{l.kit && <small className="sub">{l.kit.label}</small>}</b>
                    <span className="amount">{l.gift ? '赠品' : `¥${money(sums[i].toString())}`}</span>
                  </div>
                  {info[l.product] && <div className="line mute"><small>库存 {packed(info[l.product].stock, info[l.product].unit, info[l.product].units)}</small></div>}
                  <div className="row">
                    <span className="stepper">
                      <button type="button" disabled={!!l.kit} aria-label="减少" onClick={() => editLine(l.uid, { qty: big(l.qty).gt(1) ? plain(big(l.qty).minus(1).toString()) : '1' })}><Minus size={15} /></button>
                      <Num places={6} disabled={!!l.kit} aria-label="数量" value={l.qty} onChange={(qty) => editLine(l.uid, { qty })} />
                      <button type="button" disabled={!!l.kit} aria-label="增加" onClick={() => editLine(l.uid, { qty: plain(big(l.qty).plus(1).toString()) })}><Plus size={15} /></button>
                    </span>
                    {unitsOf(l).length > 1 ? <Pick disabled={!!l.kit} aria-label="单位" value={l.unit} onChange={(u) => changeUnit(l, u)} options={unitsOf(l).map((u) => [u, u])} /> : <span>{l.unit}</span>}
                    {!l.gift && big(l.rate).lt(100) && <small className="mute">{plain(l.rate)}%</small>}
                    {!l.gift && <Num places={4} aria-label="单价" value={l.price} disabled={locked(l)} onChange={(price) => editLine(l.uid, { price, touched: true })} />}
                    <span className="push" />
                    {canPrice && !l.kit && <button type="button" className="icon-btn" aria-label="赠品" style={l.gift ? { color: 'var(--main)' } : undefined} onClick={() => editLine(l.uid, { gift: !l.gift })}><Gift size={17} /></button>}
                    <button type="button" className="icon-btn" aria-label={l.kit ? "移除整套" : "删除"} onClick={() => setLines(withoutItem(lines, l))}><Trash2 size={17} /></button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="table-box">
              <table className="lines dense">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>商品</th>
                    <th className="r" style={{ width: 150 }}>数量</th>
                    <th style={{ width: 82 }}>单位</th>
                    <th className="r" style={{ width: 106 }}>单价</th>
                    {canPrice && <th className="r" style={{ width: 76 }}>折扣%</th>}
                    <th className="r" style={{ width: 96 }}>小计</th>
                    <th style={{ width: 64 }} />
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l, i) => (
                    <tr key={l.uid} className={shortIds.includes(l.product) || (lacks(l) && !me.settings.allow_negative) ? 'short' : ''}>
                      <td>{i + 1}</td>
                      <td>
                        {l.name}{l.kit && <span className="sub">{l.kit.label}</span>}{l.gift && <> <Badge tone="main">赠</Badge></>}
                        <span className={`sub ${lacks(l) ? 'bad-text' : ''}`}>
                          {[l.spec, info[l.product] && `库存 ${packed(info[l.product].stock, info[l.product].unit, info[l.product].units)}`].filter(Boolean).join(' · ')}
                        </span>
                      </td>
                      <td className="r">
                        <span className="stepper">
                          <button type="button" disabled={!!l.kit} aria-label="减少" onClick={() => editLine(l.uid, { qty: big(l.qty).gt(1) ? plain(big(l.qty).minus(1).toString()) : '1' })}><Minus size={14} /></button>
                          <Num places={6} disabled={!!l.kit} aria-label={`${l.name} 数量`} value={l.qty} onChange={(qty) => editLine(l.uid, { qty })} />
                          <button type="button" disabled={!!l.kit} aria-label="增加" onClick={() => editLine(l.uid, { qty: plain(big(l.qty).plus(1).toString()) })}><Plus size={14} /></button>
                        </span>
                      </td>
                      <td>{unitsOf(l).length > 1 ? <Pick disabled={!!l.kit} aria-label="单位" value={l.unit} onChange={(u) => changeUnit(l, u)} options={unitsOf(l).map((u) => [u, u])} /> : l.unit}</td>
                      <td><Num places={4} aria-label={`${l.name} 单价`} value={l.gift ? '0' : l.price} disabled={l.gift || locked(l)} onChange={(price) => editLine(l.uid, { price, touched: true })} /></td>
                      {canPrice && <td><Num places={4} aria-label={`${l.name} 折扣`} value={l.rate} disabled={l.gift || locked(l)} onChange={(rate) => editLine(l.uid, { rate: big(rate).gt(100) ? '100' : rate })} /></td>}
                      <td className="r strong">{money(sums[i].toString())}</td>
                      <td>
                        <span className="row" style={{ flexWrap: 'nowrap', gap: 0 }}>
                          {canPrice && !l.kit && <button type="button" className="icon-btn" title="赠品" aria-label="赠品" style={l.gift ? { color: 'var(--main)' } : undefined} onClick={() => editLine(l.uid, { gift: !l.gift })}><Gift size={15} /></button>}
                          <button type="button" className="icon-btn" title={l.kit ? "移除整套" : "删除"} aria-label={l.kit ? `移除整套 ${l.kit.label}` : `删除 ${l.name}`} onClick={() => setLines(withoutItem(lines, l))}><Trash2 size={15} /></button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="add-line">
            <button type="button" className="btn tiny" disabled={updating || !lines.length} onClick={holdCurrent}><Pause size={14} />挂单</button>
            <button type="button" className="btn tiny" disabled={updating} onClick={() => setHoldsOpen(true)}><Play size={14} />取单{holds.length > 0 && ` (${holds.length})`}</button>
            <button type="button" className="btn tiny" disabled={updating || (!lines.length && !discount && !note)} onClick={async () => (await ask({ title: '清空当前购物栏？', ok: '清空', danger: true })) && clearCart()}>清空</button>
            <span className="push" />
            {scanning && <span role="status" className="soft">扫码中…</span>}
            {lines.length > 0 && <span className="soft">共 {new Set(lines.map((l) => l.product)).size} 种，{showQty(pieces.toString())} 件</span>}
          </div>
        </div>

        <div className="card retail-side">
          <div className="retail-meta">
            <Field label="客户">
              <Combo
                disabled={scanning}
                text={party?.name ?? ''}
                placeholder="选择客户（默认散客）"
                load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size, hot: true }]}
                show={(r) => <span className="opt"><span>{r.name}<small>{r.phone}</small></span>{r.is_default && <Badge>散客</Badge>}</span>}
                onPick={(r) => setParty({ id: r.id, name: r.name, walkin: !!r.is_default, level: r.level ?? 'retail' })}
              />
            </Field>
            {party && !party.walkin && (
              <div className="retail-points">
                <span>可用积分</span>
                <b>{ptsQ.data ? showQty(ptsQ.data.points) : '…'}</b>
              </div>
            )}
            <Field label="仓库">
              <Pick disabled={scanning} aria-label="仓库" value={warehouse} onChange={(v) => setWarehouse(Number(v))} options={mine.map((w) => [w.id, w.name])} />
            </Field>
            <Field label="收款账户">
              <div className="retail-funds">
                {activeFunds.map((f) => (
                  <button type="button" key={f.id} className={`chip ${paidFund === f.id ? 'on' : ''}`} onClick={() => setPaidFund(f.id)}>
                    {f.name}
                  </button>
                ))}
              </div>
            </Field>
            <Field label="备注">
              <Text value={note} maxLength={500} placeholder="小票备注（可选）" onChange={setNote} />
            </Field>
          </div>

          <div className="retail-total">
            <div className="sum-line"><span>货款合计</span><span className="n strong">¥{money(goods.toString())}</span></div>
            <div className="sum-line">
              <span>
                整单优惠
                {maxRound.gt(0) && (
                  <button type="button" className="link" style={{ marginLeft: 8 }} onClick={() => setDiscount(plain(maxRound.toString()))}>
                    抹零({money(maxRound.toString())})
                  </button>
                )}
              </span>
              <Num value={discount} placeholder={canPrice ? '0.00' : '仅抹零'} aria-label="整单优惠" onChange={setDiscount} />
            </div>
            {!canPrice && discBig.gt(maxRound) && <small className="bad-text">无改价权限，整单优惠不能超过抹零 {money(maxRound.toString())}</small>}
            <div className="sum-line total"><span>实收</span><b>¥{money(total.toString())}</b></div>
            {estPoints.gt(0) && <div className="sum-line"><span>预计本单积分</span><span className="ok-text strong">+{showQty(estPoints.toString())}</span></div>}
            <button type="button" className="btn main big block" disabled={!canSettle} onClick={() => checkout()}>
              {busy ? '结算中…' : `结算 ¥${money(total.toString())}`}
            </button>
          </div>
        </div>
      </div>

      {small && lines.length > 0 && (
        <div className="retail-sticky">
          <span className="amount">实收 ¥{money(total.toString())}</span>
          <span className="push" />
          <button type="button" className="btn" disabled={updating} onClick={holdCurrent}>挂单</button>
          <button type="button" className="btn main" disabled={!canSettle} onClick={() => checkout()}>
            {busy ? '结算中…' : '结算'}
          </button>
        </div>
      )}

      {holdsOpen && (
        <Sheet
          title={`挂单列表（${holds.length}）`}
          onClose={() => setHoldsOpen(false)}
          foot={holds.length ? (
            <>
              <button className="btn warn-line" onClick={async () => (await ask({ title: '清理全部挂单？', body: '本标签页当前账套的挂单都会清除。', ok: '全部清理', danger: true })) && persistHolds([]) && toast('已清理全部挂单')}>清理全部</button>
              <span className="push" />
              <button className="btn" onClick={() => setHoldsOpen(false)}>关闭</button>
            </>
          ) : undefined}
        >
          {!holds.length ? (
            <Empty text="当前没有挂单" />
          ) : (
            <div>
              {holds.map((h) => (
                <div className="retail-hold-row" key={h.id}>
                  <div>
                    <b>{h.savedAt || '挂单'} · {h.lines.length} 行商品</b>
                    <span className="sub">约 ¥{money(holdTotal(h).toString())}{h.note ? ` · ${h.note}` : ''}</span>
                  </div>
                  <span className="row">
                    <button type="button" className="btn main tiny" disabled={resuming} onClick={() => resumeHold(h)}>取单</button>
                    <button type="button" className="icon-btn" aria-label="删除挂单" onClick={() => persistHolds(holds.filter((x) => x.id !== h.id))}><Trash2 size={16} /></button>
                  </span>
                </div>
              ))}
            </div>
          )}
        </Sheet>
      )}

      {viewDoc && <TicketDetail id={viewDoc.id} points={viewDoc.points} onClose={() => setViewDoc(null)} onReturn={onReturn} />}
    </div>
  )
}
