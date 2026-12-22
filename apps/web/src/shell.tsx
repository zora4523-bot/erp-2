import { ArrowDownToLine, Bell, BookOpen, CalendarClock, ContactRound, FileCheck2, Layers3, MonitorCheck, PackageOpen, PanelsTopLeft, Printer, ScanBarcode, Tags, Wrench, ArrowLeftRight, Boxes, ChartColumn, ChevronDown, ClipboardCheck, ClipboardList, HandCoins, History, House, KeyRound, LayoutGrid, LogOut, Package, PackageMinus, PackagePlus, Plus, ReceiptText, Settings, ShoppingCart, Store, TrendingUp, Truck, Undo2, UserCog, Users, Wallet, type LucideIcon } from 'lucide-react'
import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ExitGuard } from './use-exit-guard'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { ApiError, client, logout, post, useGet } from './api'
import { money, qty } from './format'
import { desktop, useDesktop } from './desktop'
import { left, renewFace, turnOffFace, turnOnFace } from './face'
import { Reminders } from './mobile'
import { appVersion, BACK, canGoBack, bars, face, faceName, goBack, nativeBars, setTabs, useBack, useKey, useTabClick, type FaceKind, type Tab } from './native'
import { businessPages } from './features/business-pages'
import { useMe } from './session'
import { Notice, Support, useInfo } from './support'
import { Badge, Field, FormSheet, Menu, Page, Sheet, Text, Toggle, toast, useNarrow } from './ui'
import { native } from './update'

const Life = lazy(() => import('./desktop-ui').then((m) => ({ default: m.Life })))
const PendingCount = lazy(() => import('./desktop-ui').then((m) => ({ default: m.PendingCount })))

type Item = { to: string; name: string; icon: LucideIcon; perm?: string[] }

const NAV: { title?: string; items: Item[] }[] = [
  { items: [{ to: '/', name: '首页', icon: House }] },
  { title: '销售', items: [
    { to: '/docs/sale', name: '销售单', icon: ShoppingCart, perm: ['sale.view'] },
    { to: '/docs/sale_order', name: '销售订单', icon: ReceiptText, perm: ['sale.view'] },
    { to: '/docs/sale_return', name: '销售退货', icon: Undo2, perm: ['sale.view'] },
    { to: '/parties/customer', name: '客户', icon: Users, perm: ['customer.edit', 'sale.view', 'cash.view'] },
  ] },
  { title: '进货', items: [
    { to: '/docs/purchase', name: '进货单', icon: Truck, perm: ['buy.view'] },
    { to: '/docs/purchase_order', name: '进货订单', icon: ReceiptText, perm: ['buy.view'] },
    { to: '/docs/purchase_return', name: '进货退货', icon: Undo2, perm: ['buy.view'] },
    { to: '/parties/supplier', name: '供应商', icon: Store, perm: ['supplier.edit', 'buy.view', 'cash.view'] },
  ] },
  { title: '商品和库存', items: [
    { to: '/products', name: '商品', icon: Package },
    { to: '/stock', name: '库存查询', icon: Boxes, perm: ['stock.view'] },
    { to: '/stock/lots', name: '批次与效期', icon: CalendarClock, perm: ['stock.view'] },
    { to: '/stock/serials', name: '串码跟踪', icon: ScanBarcode, perm: ['stock.view'] },
    { to: '/docs/assemble', name: '组装', icon: Layers3, perm: ['stock.view'] },
    { to: '/docs/disassemble', name: '拆卸', icon: PackageOpen, perm: ['stock.view'] },
    { to: '/opening', name: '期初库存', icon: PackagePlus, perm: ['stock.edit'] },
    { to: '/labels', name: '商品标签', icon: Tags, perm: ['stock.view'] },
    { to: '/docs/count', name: '盘点', icon: ClipboardCheck, perm: ['stock.view'] },
    { to: '/docs/transfer', name: '调拨', icon: ArrowLeftRight, perm: ['stock.view'] },
    { to: '/docs/stock_in', name: '其他入库', icon: PackagePlus, perm: ['stock.view'] },
    { to: '/docs/stock_out', name: '其他出库', icon: PackageMinus, perm: ['stock.view'] },
  ] },
  { title: '资金', items: [
    { to: '/cash', name: '收付款和收支', icon: HandCoins, perm: ['cash.view'] },
    { to: '/vouchers', name: '收付和核销凭证', icon: FileCheck2, perm: ['cash.view'] },
    { to: '/balances', name:'应收和应付', icon:ReceiptText, perm:['cash.view'] },
    { to: '/funds', name: '资金账户', icon: Wallet, perm: ['cash.view'] },
  ] },
  { title: '报表', items: [
    { to: '/reports/sales', name: '销售统计', icon: ChartColumn, perm: ['report.view'] },
    { to: '/reports/purchases', name: '进货统计', icon: ChartColumn, perm: ['report.view', 'cost'] },
    { to: '/reports/profit', name: '经营利润', icon: TrendingUp, perm: ['report.view', 'cash.view', 'cost', 'whole'] },
    { to: '/reports/flow', name: '收发存', icon: ChartColumn, perm: ['report.view', 'all'] },
  ] },
  { title: '我的', items: [
    { to: '/messages', name: '消息与帮助', icon: Bell },
    { to: '/pending', name: '待核对', icon: ClipboardList },
    { to: '/pair', name: '电脑登录', icon: MonitorCheck },
    { to: '/devices', name: '扫码与打印', icon: Printer },
    { to: '/service', name: '会员服务', icon: ContactRound, perm: ['owner'] },
  ] },
  { title: '管理', items: [
    { to: '/directory', name: '基础资料', icon: PanelsTopLeft },
    { to: '/organization', name: '门店仓库与人员', icon: Store },
    { to: '/numbering', name: '字段与编号', icon: Wrench, perm: ['setting.edit'] },
    { to: '/books', name: '初始化与恢复', icon: BookOpen, perm: ['owner'] },
    { to: '/members', name: '员工和权限', icon: UserCog, perm: ['member.edit'] },
    { to: '/settings', name: '系统设置', icon: Settings, perm: ['setting.edit'] },
    { to: '/logs', name: '操作日志', icon: History, perm: ['log.view'] },
  ] },
]

/** Windows 客户端多一个“待核对”，少扫码授权和标签打印（要用手机） */
const here = ({ to }: Item) => (desktop ? to !== '/pair' && to !== '/labels' : to !== '/pending')

/** 报表和管理要全部满足，其他的有一项就显示 */
export function useNav() {
  const me = useMe(), { can, cost, own, company } = me
  const ok = (p: string) => (p === 'owner' ? company.member.role === 'owner' : p === 'cost' ? cost : p === 'all' ? !own : p === 'whole' ? me.whole : can(p))
  return NAV.map(g => {
    const items = g.items.filter(here).filter(i => !i.perm || (g.title === '报表' ? i.perm.every(ok) : i.perm.some(ok)))
    const extra = businessPages.filter(p => p.section === g.title && p.allowed(me))
    return { ...g, items: [...items, ...extra] }
  }).filter(g => g.items.length)
}

const CREATE: [string, string, LucideIcon, string][] = [
  ['sale', '销售单', ShoppingCart, 'sale.edit'], ['sale_order', '销售订单', ReceiptText, 'sale.edit'], ['sale_return', '销售退货单', Undo2, 'sale.edit'],
  ['purchase', '进货单', Truck, 'buy.edit'], ['purchase_order', '进货订单', ReceiptText, 'buy.edit'], ['purchase_return', '进货退货单', Undo2, 'buy.edit'],
  ['assemble', '组装单', Layers3, 'stock.edit'], ['disassemble', '拆卸单', PackageOpen, 'stock.edit'],
  ['count', '盘点单', ClipboardCheck, 'stock.edit'], ['transfer', '调拨单', ArrowLeftRight, 'stock.edit'], ['stock_in', '其他入库单', PackagePlus, 'stock.edit'], ['stock_out', '其他出库单', PackageMinus, 'stock.edit'],
]

export async function leave() {
  try {
    await logout()
    left.mark()
  } catch {
    if (!desktop) toast('尚未退出登录，请检查网络后重试', 'bad')      // 桌面端是用户自己选了留下
    return
  }
  if (desktop) return      // 主进程会换一个新窗口
  client.clear()
  location.replace('/')
}

export async function changeCompany(company: number) {
  try {
    await post('/choose', { company })
    if (desktop) return
    client.clear()
    location.replace('/')
  } catch (e) {
    toast(e instanceof Error ? e.message : '未能切换企业，请重试', 'bad')
    if (desktop && e instanceof ApiError && e.status === 0 && e.body.code !== 'stay') void client.invalidateQueries({ queryKey: ['/me'] })      // 不知道换成没有，重新核对
  }
}

export function Shell() {
  const guard = useRef<(() => boolean) | null>(null)
  const small = useNarrow(), { pathname } = useLocation(), { company, companies, invites, today } = useMe(), nav = useNav()
  const [pass, setPass] = useState(false)
  const left = Math.round((+new Date(company.expires) - +new Date(today)) / 86400000)
  const writing = /\/new$|\/edit$/.test(pathname), go = useNavigate()
  // 每换一页先给原生栏一套完整的默认值：有导航栏，除了首页都有返回，标题等页面加载出来再填。页面没加载出来、出了错，也退得回去
  useLayoutEffect(() => bars({ nav: true, title: '', back: pathname !== '/' }), [pathname])
  useBack(BACK.route, () => {
    if (canGoBack()) go(-1)
    else go('/', { replace: true })
    return true
  })
  useKey('Escape', () => pathname === '/' || pathname.startsWith('/retail') || goBack())      // 收银台有自己的一套快捷键
  return (
    <div className="shell" onClickCapture={(event) => {
      if (!guard.current || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const link = event.target instanceof Element && event.target.closest<HTMLAnchorElement>('a[href]')
      // 打电话不会离开页面，不用拦
      if (!link || link.protocol === 'tel:' || link.target === '_blank' || link.hasAttribute('download') || link.pathname === pathname) return
      if (guard.current()) {
        event.preventDefault()
        event.stopPropagation()
      }
    }}>
      {!small && (
        <aside className="side">
          <div className="side-top">
            {companies.length > 1 || invites.length > 0
              ? <Menu className="brand" button={<><img src="/icon.svg" alt="" /><span className="ell">{company.name}</span><ChevronDown size={15} /></>}>{(close) => <>{companies.map((c) => <button key={c.id} onClick={() => (close(), void changeCompany(c.id))}>{c.name}{c.id === company.id && '（当前）'}</button>)}{invites.map((c) => <a key={c.id} href="/choose">{c.name} <Badge tone="main">邀请你加入</Badge></a>)}</>}</Menu>
              : <Link className="brand" to="/" style={{ color: 'inherit' }}><img src="/icon.svg" alt="" /><span className="ell">{company.name}</span></Link>}
            <CreateMenu />
          </div>
          <nav>{nav.map((g, i) => <div key={i}>{g.title && <h3>{g.title}</h3>}{g.items.map((x) => <NavLink key={x.to} to={x.to} end={x.to === '/' || x.to === '/stock' || x.to === '/retail'}><x.icon size={17} />{x.name}{x.to === '/pending' && <Suspense><PendingCount /></Suspense>}</NavLink>)}</div>)}</nav>
          <div className="side-foot">
            <Menu className="who" button={<><span className="face">{company.member.name.slice(0, 1)}</span><span className="ell">{company.member.name}<small>{company.member.role_name}</small></span></>}>
              {(close) => <><Reminders />{desktop && <button onClick={() => (close(), void desktop!.app.toTray())}><ArrowDownToLine size={16} />收进托盘</button>}<button onClick={() => (close(), setPass(true))}><KeyRound size={16} />修改密码</button><button onClick={() => (close(), void leave())}><LogOut size={16} />退出登录</button></>}
            </Menu>
          </div>
        </aside>
      )}
      <div className="main">
        {left <= 15 && <div className={`note-bar ${left <= 3 ? 'bad' : ''}`}>使用期到 {company.expires}，还剩 {left} 天，请联系客服续费。<Support className="inline" brief /></div>}
        <Notice />
        <Outlet context={guard} key={pathname.startsWith('/docs/') || pathname.startsWith('/parties/') ? pathname : undefined} />
      </div>
      {small && !writing && (nativeBars ? <NativeTabs guard={guard} /> : <Tabs />)}
      {pass && <Password onClose={() => setPass(false)} />}
      {desktop && <Suspense><Life /></Suspense>}
    </div>
  )
}

export function useCreateItems() {
  const { can, company } = useMe()
  if (company.warehouses?.length === 0) return []
  const stock = company.member.scopes?.stock
  const count = can('stock.view') && (!stock || stock.some(id => !company.warehouses || company.warehouses.includes(id)))
  return CREATE.filter(([type, , , p]) => can(p) && (type !== 'count' || count))
}

function CreateMenu() {
  const list = useCreateItems()
  if (!list.length) return null
  return <Menu className="btn main block" button={<><Plus size={17} />开单</>}>{(close) => list.map(([t, name, Icon]) => <Link key={t} to={`/docs/${t}/new`} onClick={close}><Icon size={16} />{name}</Link>)}</Menu>
}

function useTabs() {
  const { can } = useMe()
  const [open, setOpen] = useState(false)
  const list = useCreateItems()
  const docs = can('sale.view') ? 'sale' : can('buy.view') ? 'purchase' : can('stock.view') ? 'stock_in' : ''
  const items: (Tab & { to: string })[] = [{ id: 'home', title: '首页', icon: 'house', to: '/' }]
  if (docs) items.push({ id: 'docs', title: '单据', icon: 'doc.text', to: `/docs/${docs}` })
  if (list.length) items.push({ id: 'create', title: '开单', icon: 'plus.circle.fill', to: '' })
  if (!list.length || !can('stock.view')) items.push({ id: 'products', title: '商品', icon: 'shippingbox', to: '/products' })
  if (can('stock.view')) items.push({ id: 'stock', title: '库存', icon: 'cube.box', to: '/stock' })
  items.push({ id: 'more', title: '更多', icon: 'square.grid.2x2', to: '/more' })
  const chooser = open ? <Sheet title="开什么单" onClose={() => setOpen(false)}><div className="more-grid">{list.map(([t, name, Icon]) => <Link key={t} to={`/docs/${t}/new`} onClick={() => setOpen(false)}><Icon size={24} />{name}</Link>)}</div></Sheet> : null
  return { items, setOpen, chooser }
}

const tabIcons: Record<string, LucideIcon> = { home: House, docs: ReceiptText, products: Package, stock: Boxes, more: LayoutGrid }

function Tabs() {
  const { items, setOpen, chooser } = useTabs()
  const { pathname } = useLocation()
  return (
    <nav className="tabs">
      {items.map(({ id, title, to }) => {
        if (id === 'create') return <button key={id} className="go" onClick={() => setOpen(true)}><span><Plus size={24} /></span>{title}</button>
        const Icon = tabIcons[id]
        return <NavLink key={id} to={to} end={id === 'home'} className={({ isActive }) => isActive || (id === 'docs' && pathname.startsWith('/doc')) ? 'active' : ''}>
          <Icon size={21} />{title}
        </NavLink>
      })}
      {chooser}
    </nav>
  )
}

/** 网页与原生底栏使用同一份岗位菜单和开单面板。 */
function NativeTabs({ guard }: { guard: ExitGuard }) {
  const go = useNavigate(), { pathname } = useLocation()
  const { items, setOpen, chooser } = useTabs()
  const key = items.map((x) => x.id + x.to).join()
  // 选中哪个标签照着实际的标签配置算：单据详情也算“单据”，几个标签指向同一页时选第一个，找不到就都不选
  const tab = pathname === '/' ? 'home' : pathname.startsWith('/doc') ? 'docs' : items.find((x) => x.to && x.to !== '/' && pathname.startsWith(x.to))?.id ?? null
  useEffect(() => setTabs(items.map(({ id, title, icon }) => ({ id, title, icon }))), [key])      // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => bars({ tabs: true, tab }), [tab])
  useEffect(() => () => bars({ tabs: false }), [])
  useTabClick((id) => {
    const x = items.find((i) => i.id === id)
    if (x?.id === 'create') (setOpen(true), bars({ tab }))      // “开单”只是弹面板，选中的标签还停在原处
    else if (x && x.to !== pathname) {
      if (guard.current?.()) bars({ tab })
      else go(x.to, { replace: x.to === '/' })
    }
  })
  return chooser
}

/** 手机上的“更多”。最下面写着页面和 App 外壳的版本，客服问“用的哪一版”时看这里 */
export function More() {
  const nav = useNav(), { company, companies, invites, account } = useMe(), { name: app } = useInfo(), pc = useDesktop()?.version
  const { data: h } = useGet('/home', undefined, { stale: 45_000 })
  const summary = (title: string) => {
    if (title === '销售' && h?.month) return '本月销售 ' + money(h.month.amount)
    if (title === '报表' && h?.month?.profit !== undefined) return '本月毛利 ' + money(h.month.profit)
    if (title === '商品和库存' && h?.stock_qty !== undefined) return '共 ' + qty(h.stock_qty) + (h.stock_value !== undefined ? ' · 金额 ' + money(h.stock_value) : '')
    if (title === '资金' && h?.receivable !== undefined) return (h.scoped ? '范围内应收 ' : '应收 ') + money(h.receivable) + (h.payable !== undefined ? ' · 应付 ' + money(h.payable) : '')
  }
  const [pass, setPass] = useState(false)
  return (
    <Page title="更多">
      <div className="card pad"><div className="line"><b>{company.name}</b><span className="soft">到期 {company.expires}</span></div><div className="line soft"><span>{company.member.name} · {company.member.role_name}</span><span>{account.phone}</span></div></div>
      {nav.filter((g) => g.title).map((g) => <section className="card" key={g.title}><h2 className="row">{g.title}<small className="soft">{summary(g.title!)}</small></h2><div className="more-grid">{g.items.map((x) => <Link key={x.to} to={x.to}><x.icon size={24} />{x.name}</Link>)}</div></section>)}
      <section className="card"><div className="more-grid" style={{ paddingTop: 12 }}>
        <Reminders />
        <button onClick={() => setPass(true)}><KeyRound size={24} />修改密码</button>
        {companies.length > 1 && companies.filter((c) => c.id !== company.id).map((c) => <button key={c.id} onClick={() => changeCompany(c.id)}><Store size={24} />{c.name}</button>)}
        {invites.map((c) => <a key={c.id} href="/choose"><Store size={24} />加入 {c.name}</a>)}
        <button onClick={leave}><LogOut size={24} />退出登录</button>
      </div></section>
      <FaceSwitch phone={account.phone} />
      <p className="mute" style={{ textAlign: 'center', fontSize: 12.5, margin: '16px 0 4px' }}>{app} · 版本 {desktop ? pc : '页面 ' + appVersion}{native > 0 && ` · 外壳 ${native}`}</p>
      {pass && <Password onClose={() => setPass(false)} />}
    </Page>
  )
}

/** iOS App 的“更多”里开关面容 ID 登录。手机不支持或没录入面容就不显示 */
function FaceSwitch({ phone }: { phone: string }) {
  const [kind, setKind] = useState<FaceKind | null>(null), [on, setOn] = useState(() => face.get()?.phone === phone), [busy, setBusy] = useState(false)
  useEffect(() => void face.kind().then(setKind), [])
  if (!kind) return null
  const name = faceName(kind)
  const flip = async (v: boolean) => {
    setBusy(true)
    if (v) {
      const ok = await turnOnFace(phone, kind)
      setOn(ok)
      if (ok) toast(`已开启${name} 登录`)
    } else {
      await turnOffFace()
      setOn(false)
      toast(`已关闭${name} 登录`)
    }
    setBusy(false)
  }
  return <section className="card pad face-switch"><Toggle label={`${name} 登录`} hint={on ? '登录时不用输密码，刷一下就进来' : '开启后，登录时不用输密码'} on={on} disabled={busy} onChange={flip} /></section>
}

function Password({ onClose }: { onClose: () => void }) {
  const [old, setOld] = useState(''), [a, setA] = useState(''), [b, setB] = useState(''), { account } = useMe()
  return (
    <FormSheet title="修改密码" onClose={onClose} onSave={async () => {
      if (a !== b) throw new Error('两次填的新密码不一样')
      await post('/password', { old, new: a })
      await renewFace(account.phone)      // 这台手机开着面容 ID 登录的，换一把新钥匙接着用
      toast('密码已修改，其他设备需要重新登录')
    }}>
      <Field label="原密码" wide><Text type="password" autoComplete="current-password" value={old} onChange={setOld} autoFocus /></Field>
      <Field label="新密码" hint="至少 8 位"><Text type="password" autoComplete="new-password" value={a} onChange={setA} /></Field>
      <Field label="再填一次"><Text type="password" autoComplete="new-password" value={b} onChange={setB} /></Field>
    </FormSheet>
  )
}
