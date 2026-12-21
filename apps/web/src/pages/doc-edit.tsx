import { Gift, MessageSquare, Minus, Plus, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { api, ApiError, newKey, post, put, query, refresh, useGet, type Row } from '../api'
import { Scan } from '../mobile'
import { BACK, inApp, scope, useBack } from '../native'
import { amount, big, half, money, packed, plain, price as showPrice, qty as showQty } from '../format'
import LineImport, { type ImportRow } from '../features/line-import'
import { useScanQueue } from '../features/useScanQueue'
import { KitPicker, kitGroups, markSavedKits, scanKit, withoutItem, type KitItem, type KitTag } from '../features/KitPicker'
import { KINDS, REASONS } from '../kinds'
import { useMe } from '../session'
import { ask, Badge, Combo, Empty, Field, Loading, Num, Page, Pick, Text, toast, useNarrow, useSame, useSubmit } from '../ui'
import { PartyForm } from './parties'
import { ProductForm } from './products'

type Line = { kit?: KitTag; uid: string; product: number; name: string; spec: string; unit: string; qty: string; price: string; rate: string; gift: boolean; note: string; touched?: boolean; src_line?: number
  at?: number; book?: string }      // 盘点：什么时候数的，那时账上多少
type Head = { party: number | null; party_name: string; level: string; walkin: boolean; warehouse: number; to_warehouse: number | null; salesman: number | null; fee: string; paid: string; full: boolean; paid_fund: number | null; reason: string; address: string; note: string
  date: string | null               // 没选过就是空的，表示今天。页面开着过了零点，也不会记成昨天
  discount: string | null }         // 空的表示照原单的优惠按比例带，改过才是自己填的
/** 原单上的一行，和它还剩多少没处理（max 按基本单位算，worth 是剩下这些值多少钱） */
type Root = { src_line: number; product: number; name: string; spec: string; unit: string; factor: string; max: string; price: string | null; rate: string; gift: boolean; worth: string | null }
type From = { no: string; lines: Root[]; discount: string; worth: string; open: string; deposit: string }
type Start = { key: string; head: Head; lines: Line[]; version?: number; src?: number; src_no?: string; from?: From; restored?: boolean }
type Big = ReturnType<typeof big>

const uid = () => Math.random().toString(36).slice(2)

function usualBase(p: Row, unit: string, buy: boolean, level: string): string {
  if (p.last_price?.[unit]) return plain(p.last_price[unit])
  const u = unit === p.unit ? null : p.units?.find((x: Row) => x.name === unit)
  const of = (f: string) => (u ? (big(u[f]).gt(0) ? big(u[f]) : big(p[f]).times(u.factor).round(4, 2)) : big(p[f]))
  if (buy) return of('buy_price').toString()
  const [a, b] = level === 'retail' ? ['retail_price', 'trade_price'] : ['trade_price', 'retail_price']
  return (of(a).gt(0) ? of(a) : of(b)).toString()
}

/** 这个商品按这个单位适用的单价和折扣：销售时客户等级价优先于上次成交价和默认价，避免重复打折 */
export function usualLine(p: Row, unit: string, buy: boolean, level: string): { price: string; rate: string } {
  if (!buy && p.tier_price?.[unit]) return { price: plain(p.tier_price[unit].price), rate: plain(p.tier_price[unit].rate) }
  return { price: usualBase(p, unit, buy, level), rate: '100' }
}

/** 这个商品按这个单位平时卖多少、进多少：销售时先看客户等级折后价，再看上次成交价和资料里的价 */
export function usual(p: Row, unit: string, buy: boolean, level: string): string {
  if (!buy && p.tier_price?.[unit]) return plain(p.tier_price[unit].net)
  return usualBase(p, unit, buy, level)
}

/** 一个单位等于几个基本单位。原单那一行没换过单位，就按原单开出时的倍数算 */
const sizeOf = (p: Row | undefined, unit: string, root?: Root) => big(root?.unit === unit ? root.factor : unit === p?.unit ? 1 : p?.units?.find((u: Row) => u.name === unit)?.factor ?? 1)
const rootOf = (from: From | undefined, l: { src_line?: number }) => (l.src_line === undefined ? undefined : from?.lines.find((r) => r.src_line === l.src_line))

/** 这次处理了原单剩下的几成，就带走几成优惠。和服务器的算法一样 */
function shareOf(from: From | undefined, lines: Line[], factor: (l: Line) => Big) {
  if (!from || big(from.worth).lte(0)) return big(0)
  const worth = lines.reduce((a, l) => {
    const r = rootOf(from, l)
    return r ? a.plus(big(r.worth).times(big(l.qty)).times(factor(l)).div(r.max)) : a
  }, big(0))
  return half(big(from.discount).times(worth.gt(from.worth) ? 1 : worth.div(from.worth)))
}

export function DocEdit() {
  const { type, id } = useParams(), [search] = useSearchParams()
  return <Open key={[type, id, search].join()} />
}

/** 把要用的资料都取齐了再打开编辑页。打开以后就一直开着：后台重新取数，不能把人写到一半的单换掉 */
function Open() {
  const { type: t, id } = useParams(), [search] = useSearchParams(), me = useMe(), opened = useRef<React.ReactNode>(null)
  const src = search.get('src'), copy = search.get('copy'), party = search.get('party'), fresh = { fresh: true }
  const homes = useGet('/warehouses', { all: t === 'transfer' || !!id }), funds = useGet('/funds')
  const doc = useGet(id ? `/docs/${id}` : copy ? `/docs/${copy}` : src ? `/docs/${src}/turn` : null, src ? { to: t } : undefined, fresh)
  const root = useGet(id && doc.data?.src && doc.data.status === 'draft' ? `/docs/${doc.data.src}/turn` : null, { to: doc.data?.type }, fresh)      // 改转来的草稿：原单还剩多少。查不到也照样能改
  const who = useGet(party ? `/parties/${party}` : null, undefined, fresh), old = (q: typeof doc) => q.isEnabled && !q.isFetchedAfterMount
  if (opened.current) return opened.current
  const bad = [homes, funds].find((q) => q.error) ?? [doc, who].find((q) => q.isError)
  if (bad) return <Empty text={bad.error?.message ?? '网络不通，请检查网络后再试'}><button className="btn" onClick={() => bad.refetch()}>重试</button></Empty>
  // 单据要等这次取回来的，不能用几分钟前看过的：别人可能已经改过，或者又交了一部分
  if (!homes.data || !funds.data || old(doc) || old(root) || old(who)) return <Loading />
  const type = id ? doc.data.type : t!, k = KINDS[type]
  if (!k || type === 'debt') return <Empty text="没有这种单据" />
  if (!me.can(k.module + '.edit')) return <Empty text={`你没有开${k.name}的权限`} />
  if (id && doc.data.status !== 'draft') return <Empty text="已审核的单不能改，要先反审核" />

  const mine = homes.data.rows.filter((w: Row) => w.active && (!me.company.warehouses || me.company.warehouses.includes(w.id)))
  const d: Row = doc.data ?? {}, p = who.data, now = Date.now(), some = (x: unknown) => (big(x as string).gt(0) ? plain(x as string) : '')
  const blank: Head = {
    date: null, party: p?.id ?? null, party_name: p?.name ?? '', level: p?.level ?? 'trade', walkin: !!p?.is_default, warehouse: (mine.find((w: Row) => w.is_default) ?? mine[0])?.id, to_warehouse: null,
    salesman: null, discount: '', fee: '', paid: '', full: !!p?.is_default && !!k.owe, paid_fund: null, reason: Object.keys(REASONS[type] ?? {}).at(type === 'stock_in' ? -1 : 0) ?? '', address: '', note: '',
  }
  const store = `draft:${scope()}${me.company.id}:${me.account.id}:${type}` + (me.company.generation ? `:${me.company.generation}` : "")
  let start: Start = { key: newKey(), head: blank, lines: [] }
  if (id || copy || src) {
    const o: Row | undefined = src ? d : root.data, from = o && { no: o.src_no, lines: o.lines, discount: o.discount ?? '0', worth: o.worth ?? '0', open: o.open ?? '0', deposit: o.deposit ?? '0' }, walkin = !!(d.walkin ?? d.party_default)
    const lines: Line[] = d.lines.map((x: Row) => ({
      uid: uid(), product: x.product, name: x.name, spec: x.spec, unit: x.unit, qty: plain(x.qty), price: plain(x.price), rate: plain(x.rate ?? 100), gift: x.gift, note: x.note ?? '', touched: !copy, src_line: copy ? undefined : x.src_line ?? undefined,
      ...(id && x.ago !== undefined && x.ago !== null ? { at: now - x.ago * 1000, book: x.book } : {}),
    }))
    if (type === 'sale' && !src && d.kits) markSavedKits(lines, d.kits)
    const share = shareOf(from, lines, (l) => big(d.lines[lines.indexOf(l)].factor))
    start = {
      key: newKey(), version: id ? d.version : undefined, src: src ? Number(src) : id ? d.src ?? undefined : undefined, src_no: d.src_no, from,
      head: { ...blank, party: d.party, party_name: d.party_name ?? '', walkin, full: !id && walkin && !!k.owe && k.module === 'sale', warehouse: d.warehouse ?? blank.warehouse, to_warehouse: d.to_warehouse ?? null, salesman: d.salesman ?? null, address: type === 'sale_return' ? '' : d.address ?? '', reason: d.reason || blank.reason,
        discount: src || (id && from && share.eq(big(d.discount))) ? null : id ? some(d.discount) : '', fee: copy ? '' : some(d.fee), ...(id ? { date: d.date, paid: some(d.paid), paid_fund: d.paid_fund, note: d.note } : {}) },
      lines,
    }
  } else if (!party) {
    try {      // 上次没保存就关掉了，接着写
      const old = JSON.parse(localStorage.getItem(store) ?? 'null')
      if (old?.lines?.length && mine.some((w: Row) => w.id === old.head.warehouse)) start = { ...old, head: { ...blank, ...old.head }, restored: true }
    } catch { /* 坏了就当没有 */ }
  }
  if (!start.head.warehouse) return <Empty text="还没有能用的仓库，请找管理员开通" />
  return (opened.current = <Editor type={type} id={id ? Number(id) : undefined} start={start} store={id || copy || src || party ? null : store} homes={homes.data.rows} mine={mine} funds={funds.data.rows.filter((x: Row) => x.active)} />)
}

/** start 是打开那一刻的内容和版本，一直不变，不然别人的修改会被悄悄盖住 */
function Editor({ type, id, start, store, homes, mine, funds }: { type: string; id?: number; start: Start; store: string | null; homes: Row[]; mine: Row[]; funds: Row[] }) {
  const done = useRef(false), k = KINDS[type], { can, cost, settings, today, account } = useMe(), small = useNarrow(), go = useNavigate(), from = start.from
  const [head, setHead] = useState(start.head), [lines, show] = useState(start.lines), [key, setKey] = useState(start.key), [restored, setRestored] = useState(!!start.restored)
  const [short, setShort] = useState<number[]>([]), [fresh, setFresh] = useState<{ what: 'party' | 'product'; name: string } | null>(null)
  const find = useRef<HTMLInputElement>(null), table = useRef<HTMLDivElement>(null), burst = useRef({ at: 0, on: '', text: '', was: lines[0] }), same = useSame<Row>()
  const live = useRef(lines), setLines = (x: Line[] | ((all: Line[]) => Line[])) => show((live.current = typeof x === 'function' ? x(live.current) : x))      // live 永远是最新的：连续扫码时，等查询的工夫单上可能又多了一行
  const set = (x: Partial<Head>) => setHead((h) => ({ ...h, ...x }))
  const edit = (u: string, x: Partial<Line>) => (setLines((all) => all.map((l) => (l.uid === u ? { ...l, ...x } : l))), setShort([]))
  const sale = k.module === 'sale', back = type.endsWith('_return'), count = type === 'count', buy = k.module === 'buy' || type === 'stock_in', hidden = !sale && !cost, priced = !!k.priced && !hidden, order = type.endsWith('_order')
  const groups = ((useGet(small ? '/categories' : null).data?.rows ?? []) as Row[]).filter((c) => c.products > 0).map((c) => [c.id, c.name] as const)
  const people = useGet(sale && can('price.edit') ? '/members' : null), whoIs = useGet<Row>(head.party ? `/parties/${head.party}` : null, undefined, { keep: false }), who = whoIs.data
  const level = who?.level ?? head.level, walkin: boolean = who?.is_default ?? head.walkin

  // 仓库和客户一变，库存和上次成交价都要重新取。盘点时别人可能还在卖货，账面数每 10 秒更新一次
  const ids = [...new Set(lines.map((l) => l.product))].sort((a, b) => a - b).join()
  const ctx = { warehouse: head.warehouse, party: head.party, kind: sale ? 'sale' : k.module === 'buy' ? 'purchase' : '' }
  const got = useGet(ids ? '/products' : null, { ids, size: 500, ...ctx }, { every: count ? 10_000 : undefined })
  const [seen, setSeen] = useState<Record<number, Row>>({})
  const info = useMemo(() => ({ ...seen, ...Object.fromEntries(((got.data?.rows ?? []) as Row[]).map((p) => [p.id, p])) }) as Record<number, Row>, [got.data, seen])
  const linePriceOf = (p: Row, unit: string) => (priced ? usualLine(p, unit, buy, level) : { price: '0', rate: '100' })
  const lastParty = useRef(head.party)
  useEffect(() => {      // 换了客户：没手动改过的单价和折扣跟着变，避免残留旧折扣重复打折
    if (!got.data || got.isPlaceholderData || lastParty.current === head.party || whoIs.isLoading) return
    lastParty.current = head.party
    const now = Object.fromEntries(got.data.rows.map((p: Row) => [p.id, p]))
    setLines((all) => all.map((l) => (l.kit || l.touched || l.src_line || !now[l.product] ? l : { ...l, ...linePriceOf(now[l.product], l.unit) })))
  }, [got.data, got.isPlaceholderData, head.party, whoIs.isLoading]) // eslint-disable-line

  useEffect(() => {
    if (!store) return
    const persist = () => {
      if (done.current) return
      if (lines.length) localStorage.setItem(store, JSON.stringify({ key, head, lines }))
      else localStorage.removeItem(store)
    }
    const t = setTimeout(persist, 300)
    // 切到相机或退到后台时，最后一次修改可能还在等防抖计时器。
    const hide = () => { if (document.hidden) { clearTimeout(t); persist() } }
    if (inApp) document.addEventListener('visibilitychange', hide)
    return () => { clearTimeout(t); document.removeEventListener('visibilitychange', hide) }
  }, [store, key, head, lines])

  const factor = (l: Line) => sizeOf(info[l.product], l.unit, rootOf(from, l))
  const sums = lines.map((l) => (l.gift ? big(0) : amount(l.qty, l.price, l.rate))), sum = (all: Big[]) => all.reduce((a, b) => a.plus(b), big(0)), least = (a: Big, b: Big) => (a.lt(b) ? a : b)
  const goods = sum(sums), share = shareOf(from, lines, factor), discount = head.discount === null ? share : big(head.discount), whole = goods.minus(share).plus(big(head.fee)), total = goods.minus(discount).plus(big(head.fee))
  // 不用再收付的那部分：开单时自动抵掉的余款和定金；退货时先抵原单的欠款。散客是很多人合用的，只认原订单自己的定金
  const covered = k.owe && total.gt(0) ? least(total, big(back ? from?.open : walkin ? from?.deposit : who?.spare)) : big(0)
  const paid = head.full ? total.minus(covered) : big(head.paid), rest = total.minus(paid), used = rest.gt(0) ? least(rest, covered) : big(0)
  const pieces = sum(lines.map((l) => big(l.qty)))
  const takes = k.stock === -1 || type === 'transfer'
  const need: Record<number, Big> = {}
  for (const l of lines) need[l.product] = (need[l.product] ?? big(0)).plus(big(l.qty).times(factor(l)))
  const lacks = (l: Line) => takes && info[l.product] && need[l.product].gt(big(info[l.product].stock))
  const gain = sale && cost && !order && !back && lines.length ? total.minus(sum(lines.map((l) => big(l.qty).times(factor(l)).times(big(info[l.product]?.cost))))) : null

  const jump = (u: string, cell: string, tries = 10) => {      // 马上跳过去；刚加的一行要等画出来才有格子
    const to = table.current?.querySelector<HTMLInputElement>(`[data-cell="${u}:${cell}"]`)
    if (to) to.focus()
    else if (tries) requestAnimationFrame(() => jump(u, cell, tries - 1))
  }
  /** 改数量。盘点要记下什么时候数的、那时账上多少：数完以后又卖掉的，不会算成盘亏 */
  const tally = (l: Line, qty: string, stock = info[l.product]?.stock) => edit(l.uid, { qty, ...(count ? { at: Date.now(), book: stock } : {}) })
  const add = (p: Row, o: { unit?: string; move?: boolean } = {}) => {
    const unit = o.unit ?? p.unit, one = (r?: Root) => sizeOf(p, unit, r), linked = from?.lines.filter((r) => r.product === p.id) ?? []
    setSeen((s) => ({ ...s, [p.id]: p }))
    setShort([])
    // 从原单转来的单：先算在原单的行上，原单的够了才另起一行。退货只能退原单里的
    const r = linked.sort((a, b) => Number(a.gift) - Number(b.gift)).find((r) => sum(live.current.filter((l) => l.src_line === r.src_line).map((l) => big(l.qty).times(factor(l)))).plus(one(r)).lte(r.max))
    if (start.src && back && !r) return toast(linked.length ? `${p.name} 能退的都已经在单上了` : `原单里没有 ${p.name}。要退别的货，请另开一张退货单`, 'bad')
    const same = live.current.find((l) => !l.kit && l.product === p.id && l.unit === unit && l.gift === !!r?.gift && l.src_line === r?.src_line)
    if (same && count && o.move) return jump(same.uid, 'qty')
    if (same) {
      tally(same, big(same.qty).plus(1).toString(), p.stock)
      return o.move && jump(same.uid, 'qty')
    }
    const init = r ? { price: half(big(r.price).times(one(r)).div(r.factor), 4).toString(), rate: plain(r.rate) } : linePriceOf(p, unit)
    const l: Line = { uid: uid(), product: p.id, name: p.name, spec: p.spec, unit, qty: count && o.move ? '' : '1', price: init.price, rate: init.rate, gift: !!r?.gift, note: '', touched: !!r, src_line: r?.src_line, ...(count && !o.move ? { at: Date.now(), book: p.stock } : {}) }
    setLines((all) => [...all, l])
    if (o.move) jump(l.uid, 'qty')
  }
  // 原单履约和按原单退货必须保留行号与可退上限，不允许通过新表格绕开。
  const allowImport = !start.src && can(k.module + '.edit')
    && ['sale_order', 'sale', 'sale_return', 'purchase_order', 'purchase', 'purchase_return', 'stock_in', 'stock_out', 'transfer', 'count'].includes(type)
  const importRows = (rows: ImportRow[]) => {
    const current = live.current
    if (!rows.length || current.length + rows.length > 500) throw new Error('请重新核对导入行数，每单最多 500 行')
    const seenAt = Date.now()
    const additions = rows.map(({ product: p, unit, qty, price, note }): Line => {
      if (current.some(l => l.product === p.id && (count || l.unit === unit))) {
        throw new Error(`“${p.name}”已经在当前单据中，请先移除重复项。本次没有导入任何行。`)
      }
      const custom = priced && price !== undefined
      const quote = custom ? { price, rate: '100' } : linePriceOf(p, unit)
      return {
        uid: uid(), product: p.id, name: p.name, spec: p.spec, unit, qty, ...quote, note,
        gift: false, touched: custom, ...(count ? { at: seenAt, book: p.stock } : {}),
      }
    })
    setSeen(prev => ({ ...prev, ...Object.fromEntries(rows.map(r => [r.product.id, r.product])) }))
    setShort([])
    setLines([...current, ...additions])
  }
  const allowKit = type === 'sale' && !start.src && can('sale.view')
  const kitMode = level === 'retail' ? 'retail' : 'trade'
  const addKit = (items: KitItem[]) => {
    if (live.current.length + items.length > 500) throw new Error('加入套餐后将超过每单 500 行的上限')
    setShort([])
    setLines((all) => [...all, ...items])
  }
  /** 扫码枪：扫到就加一行，再扫一次数量加 1，光标不动，可以连续扫；扫得快就排队一个个查 */
  const { enqueue, scanning } = useScanQueue()
  const scan = (code: string, sure = /^\d{8,}$/.test(code)) => enqueue(() => look(code, sure))
  const look = async (code: string, sure: boolean) => {
    const r = await api('GET', '/products' + query({ code, size: 2, ...ctx })).catch((e: Error) => (toast(`${code} 没加上：${e.message}`, 'bad'), null))
    if (!r) return true
    if (allowKit && !r.rows.length && await scanKit(code, { warehouse: head.warehouse, mode: kitMode, add: addKit })) return true
    if (r.rows.length !== 1) {
      if (sure) toast(`没有条码是 ${code} 的商品`, 'bad')
      return sure
    }
    const p: Row = r.rows[0]
    add(p, { unit: p.units.find((u: Row) => u.barcode === code)?.name ?? p.unit })
    return true
  }
  /** 数量、单价格子：回车跳到下一格。光标停在格子里就扫了码，也当成扫码，格子里的数不变。
   *  扫码枪一个字接一个字出得飞快，人打不了这么快：先打了 5 再扫码，留下的是 5，不会连成一长串 */
  const cell = (l: Line, what: 'qty' | 'price' | 'rate', then?: string) => ({
    value: l[what], 'data-cell': `${l.uid}:${what}`,
    onKeyDown: (e: React.KeyboardEvent) => {
      const b = burst.current, on = l.uid + what, quick = b.on === on && e.timeStamp - b.at < 150, char = e.key.length === 1 ? e.key : /^(Digit|Numpad)\d$/.test(e.code) ? e.code.slice(-1) : ''
      if (char && !e.repeat && !e.metaKey && !e.ctrlKey && !e.altKey) burst.current = { at: e.timeStamp, on, text: quick ? b.text + char : char, was: quick ? b.was : l }
      if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
      e.preventDefault()
      const code = quick && /^(\d{8,}|(?=.*\d)(?=.*[a-z])[\w-]{6,})$/i.test(b.text) ? b.text : ''
      if (code) edit(l.uid, { [what]: b.was[what], touched: b.was.touched, at: b.was.at, book: b.was.book })
      then && !code ? jump(l.uid, then) : find.current?.focus()
      if (code) scan(code, true)
    },
  })
  const fill = useSubmit(async () => {
    const rows: Row[] = []
    for (let page = 1; page < 3; page++) {
      const r = await api('GET', '/products' + query({ stock: 'have', size: 500, page, ...ctx }))
      rows.push(...r.rows)
      if (r.count > 500) throw new Error(`这个仓库有 ${r.count} 种商品，一张单最多盘 500 种，请按分类分几张盘`)
      if (r.rows.length < 500) break
    }
    const have = new Set(lines.map((l) => l.product)), fresh = rows.filter((p) => !have.has(p.id))
    setSeen((s) => ({ ...s, ...Object.fromEntries(fresh.map((p) => [p.id, p])) }))
    setLines((all) => [...all, ...fresh.map((p) => ({ uid: uid(), product: p.id, name: p.name, spec: p.spec, unit: p.unit, qty: '', price: '0', rate: '100', gift: false, note: '' }))])
    toast(fresh.length ? `列出了 ${fresh.length} 种有库存的商品，填上实际数量` : '有库存的商品都已经在单上了')
  })
  // 从原单转来时数量已经按剩下的填满。只退一两样的时候，先全部清空，再填那一两样；没填的行保存时不算
  const linked = lines.filter((l) => rootOf(from, l)), none = linked.every((l) => l.qty === '')
  const flip = () => setLines((all) => all.map((l) => {
    const r = rootOf(from, l)
    return r ? { ...l, qty: none ? big(r.max).div(factor(l)).round(6).toString() : '' } : l
  }))

  const [save, busy] = useSubmit(async (approve: boolean, print = false) => {
    if (scanning) throw new Error('请等条码查询完成后再保存')
    if (k.party && !head.party) throw new Error(k.party === 'customer' ? '请选择客户' : '请选择供应商')
    if (type === 'transfer' && !head.to_warehouse) throw new Error('请选择调入仓库')
    if (!lines.length) throw new Error('还没有添加商品')
    const empty = (l: Line) => l.qty === '' || (!count && big(l.qty).lte(0)), blank = lines.filter(empty).length
    let rows = lines.filter((l) => !(empty(l) && start.src && l.src_line !== undefined))
    if (!rows.length) throw new Error('还没有填数量')
    if (count && blank && blank < lines.length && (await ask({ title: `有 ${blank} 种没填实际数量`, body: '没填的就不盘，库存不变，只保存填了的。', ok: '只保存填了的' }))) rows = lines.filter((l) => !empty(l))
    const miss = rows.find(empty)
    if (miss) return jump(miss.uid, 'qty'), toast(`第 ${lines.indexOf(miss) + 1} 行“${miss.name}”没填数量`, 'bad')
    if (total.lt(0)) throw new Error('优惠不能比货款还多')
    const free = rows.filter((l) => priced && !l.gift && big(l.price).eq(0))
    if (approve && free.length && sale && !(await ask({ title: '有商品的单价是 0', body: free.slice(0, 5).map((l) => l.name).join('、') + '\n要按 0 元保存吗？', ok: '按 0 元保存' }))) return
    const body = same([head, lines, approve], () => ({
      key, type, approve, version: start.version, date: head.date, party: head.party, warehouse: head.warehouse, to_warehouse: head.to_warehouse, salesman: head.salesman, src: start.src, reason: head.reason, address: head.address, note: head.note,
      discount: discount.toString(), fee: plain(head.fee), paid: plain(k.pay && !hidden ? paid.toString() : 0), paid_fund: head.paid_fund ?? funds.find((f) => f.is_default)?.id ?? funds[0]?.id ?? null,
      kits: kitGroups(rows),
      lines: rows.map((l) => ({ product: l.product, unit: l.unit, qty: plain(l.qty), price: plain(l.price), rate: plain(l.rate || 100), gift: l.gift, note: l.note, src_line: l.src_line ?? null,
        ago: l.at ? { toJSON: () => Math.max(0, (Date.now() - l.at!) / 1000) } : 0 })),      // 多久以前数的，每次发出去那一刻才算，断网重试也不会差
    }))
    const finish = async (ref: number) => {
      done.current = true
      if (store) localStorage.removeItem(store)
      await refresh()
      go(`/doc/${ref}${approve ? '?saved=1' : ''}`, { replace: true })
    }
    try {
      const r = id ? await put(`/docs/${id}`, body) : await post('/docs', body)
      if (print && !inApp && !window.open(`/print/doc/${r.id}`, '_blank')) toast('浏览器拦住了打印窗口，请点“打印”', 'bad')
      if (r.repeated) toast('这张单刚才已经保存成功了')
      await finish(r.id)
      if (print && inApp) go(`/print/doc/${r.id}`)          // App 里没有新窗口：存好后到打印页，打完点“关闭”回到这张单
    } catch (e) {
      if (e instanceof ApiError && e.body.products) setShort(e.body.products)
      if (!(e instanceof ApiError) || e.body.code !== 'repeated') throw e
      toast(e.message, 'bad')      // 上次点保存其实存好了，只是没收到回复，后来又改了内容：带他去看存好的那张
      await finish(e.body.id)
    }
  })

  // 新开的单写了一半就要离开（点返回或右滑）：先问一句，存成草稿、不要了，还是继续写。手机上那份自动保存只管意外退出
  const away = useBack(BACK.guard, () => {
    if (busy) return true
    if (done.current || (id && head === start.head && lines === start.lines)) return false
    if (!id && !lines.length && head === start.head) return false
    void (async () => {
      const pick = await ask({ title: '这张单还没保存', body: lines.length ? '存成草稿以后，在电脑上也能接着改。' : '还没添加商品，离开将丢失未保存的内容。', ok: lines.length ? '存成草稿' : '不要了', no: '继续写', other: lines.length ? '不要了' : undefined })
      if (pick === true && lines.length) save(false)
      else if (pick === 'other' || pick === true) {
        done.current = true
        if (store) localStorage.removeItem(store)
        away()
      }
    })()
    return true
  })
  const again = () => (setHead({ ...start.head, date: null, party: null, party_name: '', walkin: false, discount: '', fee: '', paid: '', full: false, note: '', address: '' }), setLines([]), setKey(newKey()), setRestored(false))
  const choose = (p: Row) => (set({ party: p.id, party_name: p.name, level: p.level, walkin: p.is_default, full: p.is_default && !!k.owe && sale, address: sale ? p.address : '' }), [0, 60].forEach((ms) => setTimeout(() => !live.current.length && find.current?.focus(), ms)))

  const approve = settings.auto_approve || can(k.module + '.approve')
  // 没有改价权限的销售员：价格按资料，从原单转来的按原单；不能送赠品，整单只能抹掉零头
  const free = !sale || can('price.edit'), gifts = priced && (free || (back && !start.src))
  const locked = (l: Line) => !!l.kit || !free && (l.src_line !== undefined || (!!info[l.product] && (!!info[l.product].tier_price?.[l.unit] || big(info[l.product].trade_price).gt(0) || big(info[l.product].retail_price).gt(0))))
  const units = (l: Line) => [...new Set([info[l.product]?.unit ?? l.unit, ...((info[l.product]?.units ?? []) as Row[]).map((u) => u.name), l.unit])]
  const turnUnit = (l: Line, unit: string) => edit(l.uid, { unit, ...(count && l.qty !== '' ? { at: Date.now(), book: info[l.product]?.stock } : {}), ...(l.touched && info[l.product] ? { price: half(big(l.price).div(factor(l)).times(sizeOf(info[l.product], unit, rootOf(from, l))), 4).toString() } : info[l.product] ? linePriceOf(info[l.product], unit) : { price: l.price, rate: l.rate }) })
  const left = (l: Line) => {
    const p = info[l.product], r = rootOf(from, l)
    if (!p) return ''
    if (count) return `账面 ${packed(l.qty === '' ? p.stock : l.book ?? p.stock, p.unit, p.units)}`
    return r ? `原单还剩 ${packed(r.max, p.unit, p.units)}` : `库存 ${packed(p.stock, p.unit, p.units)}`
  }
  const diff = (l: Line) => {
    const p = info[l.product], x = big(l.qty).times(factor(l)).minus(big(l.book ?? p?.stock))
    return l.qty === '' || !p ? null : <span className={x.lt(0) ? 'bad-text' : x.gt(0) ? 'ok-text' : 'mute'}>{x.eq(0) ? '相符' : `${x.gt(0) ? '盘盈' : '盘亏'} ${packed(x.abs().toString(), p.unit, p.units)}`}</span>
  }
  const row = (p: Row) => {
    const n = lines.filter((l) => l.product === p.id).reduce((a, l) => a.plus(big(l.qty)), big(0))
    return <span className="opt"><span>{p.name}<small>{[p.spec, p.code].filter(Boolean).join(' · ')}</small></span><span className="side-info">{priced && <>{showPrice(usual(p, p.unit, buy, level))}　</>}<span className={takes && big(p.stock).lte(0) ? 'bad-text' : ''}>库存 {packed(p.stock, p.unit, p.units)}</span>{small && n.gt(0) && <>　<Badge tone="main">已选 {showQty(n.toString())}</Badge></>}</span></span>
  }
  const picker = <Combo text="" keep inputRef={find} title="添加商品" placeholder={small ? '＋ 添加商品' : '扫条码，或输入商品名称、拼音首字母，回车添加'} load={(q, more) => ['/products', { q, size: more.size, category: more.group, hot: true, ...ctx }]} groups={groups} show={row} onPick={(p) => add(p, { move: !small })} onEnter={scan}
    onNew={can('product.edit') && !(start.src && back) ? (name) => setFresh({ what: 'product', name }) : undefined} />
  const owed = who?.balance === undefined || walkin ? '' : [big(who.balance).gt(0) ? `${k.party === 'customer' ? '他现在欠' : '我们现在欠'} ${money(who.balance)}` : big(who.balance).lt(0) ? `${k.party === 'customer' ? '他有余款' : '预付过'} ${money(big(who.balance).abs().toString())}` : '', who.credit_limit ? `最多欠 ${money(who.credit_limit)}` : ''].filter(Boolean).join('，')
  const bar = (name: React.ReactNode, value: React.ReactNode, tone = '') => <div className="sum-line"><span>{name}</span><span className={`n ${tone}`}>{value}</span></div>

  return (
    <Page title={id ? `修改${k.name}` : `新开${k.name}`} back sub={start.src ? <Badge tone="main">来自 {start.src_no}</Badge> : undefined}>
      <div className="editor">
        {restored && <div className="restored"><span>已恢复上次没保存的内容。</span><button className="link" disabled={scanning} onClick={again}>重新开一张</button></div>}
        <div className="card">
          <div className="head-grid">
            {k.party && <Field must label={k.party === 'customer' ? '客户' : '供应商'} hint={owed || undefined}>
              <Combo text={head.party_name} disabled={scanning || !!start.src} autoFocus={!small && !head.party} placeholder={k.party === 'customer' ? '选择客户' : '选择供应商'} load={(q, more) => ['/parties', { kind: k.party, q, size: more.size, hot: true }]} onPick={choose}
                show={(r) => <span className="opt"><span>{r.name}<small>{r.phone}</small></span>{r.balance !== undefined && !big(r.balance).eq(0) && <span className="side-info">{big(r.balance).gt(0) ? `欠 ${money(r.balance)}` : `余 ${money(big(r.balance).abs().toString())}`}</span>}</span>}
                onNew={can(`${k.party}.edit`) ? (name) => setFresh({ what: 'party', name }) : undefined} />
            </Field>}
            <Field label={type === 'transfer' ? '调出仓库' : k.stock === 1 ? '入库仓库' : k.stock === -1 ? '出库仓库' : '仓库'}><Pick value={head.warehouse} onChange={(v) => set({ warehouse: Number(v) })} options={mine.map((w) => [w.id, w.name])} disabled={scanning || (count && lines.length > 0)} /></Field>
            {type === 'transfer' && <Field label="调入仓库" must><Pick value={head.to_warehouse} empty="请选择" onChange={(v) => set({ to_warehouse: Number(v) || null })} options={homes.filter((w) => w.active && w.id !== head.warehouse).map((w) => [w.id, w.name])} /></Field>}
            {REASONS[type] && <Field label="类型"><Pick value={head.reason} onChange={(reason) => set({ reason })} options={Object.entries(REASONS[type])} /></Field>}
            <Field label="日期"><Text type="date" value={head.date ?? today} max={today} onChange={(date) => set({ date: date || null })} /></Field>
            {sale && can('price.edit') && <Field label="业务员"><Pick value={head.salesman ?? ''} empty={id ? '按客户资料' : `默认（客户的业务员或${account.name}）`} onChange={(v) => set({ salesman: Number(v) || null })} options={(people.data?.rows ?? []).filter((m: Row) => m.active).map((m: Row) => [m.account, m.name])} /></Field>}
          </div>
        </div>

        <div className="card" ref={table}>
          {small ? lines.map((l, i) => (
            <div key={l.uid} className={`m-line ${short.includes(l.product) || (lacks(l) && !settings.allow_negative && !order) ? 'short' : ''}`}>
              <div className="line"><b>{i + 1}. {l.name}<small className="mute"> {l.spec}</small>{l.kit && <small className="sub">{l.kit.label}</small>}</b>{priced && <span className="amount">{l.gift ? '赠品' : money(sums[i].toString())}</span>}</div>
              <div className="line mute"><small>{left(l)}</small><small>{count ? diff(l) : null}</small></div>
              <div className="row">
                <span className="stepper"><button type="button" disabled={!!l.kit} aria-label="减少" onClick={() => tally(l, big(l.qty).gt(1) ? big(l.qty).minus(1).toString() : count ? '0' : '1')}><Minus size={16} /></button><Num places={6} disabled={!!l.kit} aria-label="数量" data-cell={`${l.uid}:qty`} value={l.qty} onChange={(qty) => tally(l, qty)} /><button type="button" disabled={!!l.kit} aria-label="增加" onClick={() => tally(l, big(l.qty).plus(1).toString())}><Plus size={16} /></button></span>
                {units(l).length > 1 ? <Pick disabled={!!l.kit} aria-label="单位" value={l.unit} onChange={(u) => turnUnit(l, u)} options={units(l).map((u) => [u, u])} /> : <span>{l.unit}</span>}
                {priced && !l.gift && <><Num places={4} aria-label="单价" value={l.price} disabled={locked(l)} onChange={(price) => edit(l.uid, { price, touched: true })} />{big(l.rate).lt(100) && <small className="mute nw">{plain(l.rate)}%</small>}</>}
                <span className="push" />
                {gifts && !l.kit && <button type="button" className="icon-btn" aria-label="赠品" style={l.gift ? { color: 'var(--main)' } : undefined} onClick={() => edit(l.uid, { gift: !l.gift })}><Gift size={18} /></button>}
                <button type="button" className="icon-btn" aria-label={l.kit ? "移除整套" : "删除"} onClick={() => setLines(withoutItem(lines, l))}><Trash2 size={18} /></button>
              </div>
            </div>
          )) : lines.length > 0 && (
            <div className="table-box"><table className="lines">
              <thead><tr><th>#</th><th>商品</th><th className="r">{count ? '实际数量' : '数量'}</th><th>单位</th>{priced && <><th className="r">单价</th>{k.party && <th className="r">折扣 %</th>}<th className="r">金额</th></>}{count && <th>差异</th>}<th>备注</th><th /></tr></thead>
              <tbody>{lines.map((l, i) => (
                <tr key={l.uid} className={short.includes(l.product) || (lacks(l) && !settings.allow_negative && !order) ? 'short' : ''}>
                  <td>{i + 1}</td>
                  <td className="c-name">{l.name}{l.kit && <span className="sub">{l.kit.label}</span>}{l.gift && <> <Badge tone="main">赠品</Badge></>}<span className={`sub ${lacks(l) ? 'bad-text' : ''}`}>{[l.spec, left(l)].filter(Boolean).join(' · ')}</span></td>
                  <td className="c-qty"><Num places={6} disabled={!!l.kit} aria-label={`${l.name} 数量`} {...cell(l, 'qty', priced && !l.gift && !locked(l) ? 'price' : undefined)} onChange={(qty) => tally(l, qty)} /></td>
                  <td className="c-unit">{units(l).length > 1 ? <Pick disabled={!!l.kit} aria-label="单位" value={l.unit} onChange={(u) => turnUnit(l, u)} options={units(l).map((u) => [u, u])} /> : l.unit}</td>
                  {priced && <>
                    <td className="c-price"><Num places={4} aria-label={`${l.name} 单价`} {...cell(l, 'price')} value={l.gift ? '0' : l.price} disabled={l.gift || locked(l)} onChange={(price) => edit(l.uid, { price, touched: true })} /></td>
                    {k.party && <td className="c-rate"><Num places={4} aria-label={`${l.name} 折扣`} {...cell(l, 'rate')} disabled={l.gift || locked(l)} onChange={(rate) => edit(l.uid, { rate: big(rate).gt(100) ? '100' : rate, touched: true })} /></td>}
                    <td className="c-sum r strong">{money(sums[i].toString())}</td>
                  </>}
                  {count && <td>{diff(l)}</td>}
                  <td className="c-note"><Text disabled={!!l.kit} value={l.note} maxLength={200} aria-label={`${l.name} 备注`} onChange={(note) => edit(l.uid, { note })} /></td>
                  <td className="c-x"><span className="row" style={{ flexWrap: 'nowrap', gap: 0 }}>{gifts && !l.kit && <button type="button" className="icon-btn" title={l.gift ? '取消赠品' : '设为赠品'} aria-label="赠品" style={l.gift ? { color: 'var(--main)' } : undefined} onClick={() => edit(l.uid, { gift: !l.gift })}><Gift size={16} /></button>}<button type="button" className="icon-btn" title={l.kit ? "移除整套" : "删除这一行"} aria-label={l.kit ? `移除整套 ${l.kit.label}` : `删除 ${l.name}`} onClick={() => setLines(withoutItem(lines, l))}><Trash2 size={16} /></button></span></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
          <div className="add-line">{picker}
            <Scan onCode={(code) => scan(code, true)} />
            {allowImport && <LineImport
              type={type} warehouse={head.warehouse} party={head.party}
              disabled={busy || scanning || fill[1]} remaining={500 - lines.length} onApply={importRows}
            />}
            {allowKit && <KitPicker warehouse={head.warehouse} mode={kitMode} add={addKit} />}{count && <button className="btn" onClick={() => fill[0]()} disabled={fill[1]}>列出这个仓库的全部商品</button>}{linked.length > 1 && <button type="button" className="btn" onClick={flip}>{none ? '按原单填满' : '数量全部清空'}</button>}<span className="soft">{none && linked.length > 0 ? '只填这次要处理的，没填的不算' : count && pieces.eq(0) ? '可以边卖边盘：数完一种马上填，之后卖掉的不会算成盘亏' : lines.length > 0 && <>共 {new Set(lines.map((l) => l.product)).size} 种，{showQty(pieces.toString())} 件</>}</span></div>
        </div>

        <div className="card"><div className="totals">
          <div className="grid" style={{ alignContent: 'start' }}>
            <Field label={<><MessageSquare size={13} style={{ verticalAlign: -2 }} /> 备注</>} wide><textarea className="input" maxLength={500} value={head.note} onChange={(e) => set({ note: e.target.value })} /></Field>
            {sale && type !== 'sale_return' && <Field label="送货地址" wide><Text value={head.address} maxLength={200} onChange={(address) => set({ address })} /></Field>}
          </div>
          {priced && <div className="sum-col">
            <div className="sum-line"><span>货款</span><b className="n">{money(goods.toString())}</b></div>
            {k.party && <>
              <div className="sum-line"><span>{back && share.gt(0) ? '扣掉原单的优惠' : '优惠'}{whole.gt(0) && !whole.eq(whole.round(0, 0)) && <button type="button" className="link" style={{ marginLeft: 8 }} onClick={() => set({ discount: share.plus(whole.minus(whole.round(0, 0))).toString() })}>抹零</button>}</span><Num value={head.discount ?? (share.gt(0) ? share.toFixed(2) : '')} placeholder={free ? '0.00' : '只能抹零'} aria-label="优惠" onChange={(discount) => set({ discount })} /></div>
              {(free || !back) && <div className="sum-line"><span>运费等其他费用</span><Num value={head.fee} placeholder="0.00" aria-label="其他费用" onChange={(fee) => set({ fee })} /></div>}
            </>}
            <div className="sum-line total"><span>{k.due ?? '合计'}</span><b>{money(total.toString())}</b></div>
            {gain && <div className="sum-line" style={{ minHeight: 22 }}><span>预计毛利</span><span className="soft n">{money(gain.toString())}</span></div>}
            {k.pay && (sale || can('cash.edit')) && <>
              {back && big(from?.open).gt(0) && bar('原单还没结清', money(from!.open))}
              <div className="sum-line"><span>{k.pay}{!order && total.gt(covered) && <button type="button" className="link" style={{ marginLeft: 8 }} onClick={() => set({ full: true })}>全部</button>}</span><Num value={head.full ? paid.toFixed(2) : head.paid} placeholder="0.00" aria-label={k.pay} onChange={(paid) => set({ paid, full: false })} /></div>
              {paid.gt(0) && <div className="sum-line"><span>账户</span><Pick aria-label="账户" value={head.paid_fund ?? funds.find((f) => f.is_default)?.id ?? ''} onChange={(v) => set({ paid_fund: Number(v) })} options={funds.map((f) => [f.id, f.name])} /></div>}
              {used.gt(0) && bar(back ? '先抵原单没结清的' : from && big(from.deposit).gte(used) ? '用定金抵' : '用以前的余款抵', money(used.toString()))}
              {k.owe && (back ? rest.gt(used) && bar(type === 'sale_return' ? '剩下的记作他的余款' : '剩下的记作预付', money(rest.minus(used).toString())) : bar(rest.lt(0) ? '多出的部分存作余款' : '还差', money(rest.minus(used).abs().toString()), `strong ${rest.gt(used) ? 'bad-text' : ''}`))}
            </>}
          </div>}
        </div></div>
      </div>
      <div className="save-bar">
        {scanning && <span className="soft" role="status">扫码中…</span>}
        {priced && <span className="amount">{small ? '' : '合计 '}¥{money(total.toString())}</span>}
        <span className="push" />
        {approve ? <><button className="btn" disabled={busy || scanning} onClick={() => save(false)}>存草稿</button>{!small && k.party && <button className="btn" disabled={busy || scanning} onClick={() => save(true, true)}>保存并打印</button>}<button className="btn main" disabled={busy || scanning} onClick={() => save(true)}>{busy ? '保存中…' : k.verb}</button></>
          : <button className="btn main" disabled={busy || scanning} onClick={() => save(false)}>{busy ? '保存中…' : '保存，等待审核'}</button>}
      </div>
      {fresh?.what === 'party' && <PartyForm kind={k.party!} name={fresh.name} onClose={() => setFresh(null)} onDone={async (ref) => choose(await api('GET', `/parties/${ref}`))} />}
      {fresh?.what === 'product' && <ProductForm name={fresh.name} onClose={() => setFresh(null)} onDone={async (ref) => {
        const r = await api('GET', '/products' + query({ ids: ref, ...ctx }))
        if (r.rows[0]) add(r.rows[0], { move: !small })
      }} />}
    </Page>
  )
}
