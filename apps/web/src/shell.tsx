import { ArrowLeftRight, Boxes, ChartColumn, ChevronDown, ClipboardCheck, HandCoins, History, House, KeyRound, LayoutGrid, LogOut, Package, PackageMinus, PackagePlus, Plus, ReceiptText, Settings, ShoppingCart, Store, TrendingUp, Truck, Undo2, UserCog, Users, Wallet, type LucideIcon } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ExitGuard } from './use-exit-guard'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { client, logout, post } from './api'
import { left, renewFace, turnOffFace, turnOnFace } from './face'
import { Reminders } from './mobile'
import { appVersion, BACK, canGoBack, bars, face, faceName, nativeBars, setTabs, useBack, useTabClick, type FaceKind, type Tab } from './native'
import { businessPages } from './features/business-pages'
import { useMe } from './session'
import { Badge, Field, FormSheet, Menu, Page, Sheet, Text, Toggle, toast, useNarrow } from './ui'
import { native } from './update'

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
    { to: '/docs/count', name: '盘点', icon: ClipboardCheck, perm: ['stock.view'] },
    { to: '/docs/transfer', name: '调拨', icon: ArrowLeftRight, perm: ['stock.view'] },
    { to: '/docs/stock_in', name: '其他入库', icon: PackagePlus, perm: ['stock.view'] },
    { to: '/docs/stock_out', name: '其他出库', icon: PackageMinus, perm: ['stock.view'] },
  ] },
  { title: '资金', items: [
    { to: '/cash', name: '收付款和收支', icon: HandCoins, perm: ['cash.view'] },
    { to: '/funds', name: '资金账户', icon: Wallet, perm: ['cash.view'] },
  ] },
  { title: '报表', items: [
    { to: '/reports/sales', name: '销售统计', icon: ChartColumn, perm: ['report.view'] },
    { to: '/reports/purchases', name: '进货统计', icon: ChartColumn, perm: ['report.view', 'cost'] },
    { to: '/reports/profit', name: '经营利润', icon: TrendingUp, perm: ['report.view', 'cost', 'whole'] },
    { to: '/reports/flow', name: '收发存', icon: ChartColumn, perm: ['report.view', 'all'] },
  ] },
  { title: '管理', items: [
    { to: '/members', name: '员工和权限', icon: UserCog, perm: ['member.edit'] },
    { to: '/settings', name: '系统设置', icon: Settings, perm: ['setting.edit'] },
    { to: '/logs', name: '操作日志', icon: History, perm: ['log.view'] },
  ] },
]

/** 报表和管理要全部满足，其他的有一项就显示 */
function useNav() {
  const me = useMe(), { can, cost, own, company } = me
  const ok = (p: string) => (p === 'cost' ? cost : p === 'all' ? !own : p === 'whole' ? !own && !company.warehouses : can(p))
  return NAV.map(g => {
    const items = g.items.filter(i => !i.perm || (g.title === '报表' ? i.perm.every(ok) : i.perm.some(ok)))
    const extra = businessPages.filter(p => p.section === g.title && p.allowed(me))
    return { ...g, items: [...items, ...extra] }
  }).filter(g => g.items.length)
}

export const CREATE: [string, string, LucideIcon, string][] = [
  ['sale', '销售单', ShoppingCart, 'sale.edit'], ['sale_order', '销售订单', ReceiptText, 'sale.edit'], ['sale_return', '销售退货单', Undo2, 'sale.edit'],
  ['purchase', '进货单', Truck, 'buy.edit'], ['purchase_order', '进货订单', ReceiptText, 'buy.edit'], ['purchase_return', '进货退货单', Undo2, 'buy.edit'],
  ['count', '盘点单', ClipboardCheck, 'stock.edit'], ['transfer', '调拨单', ArrowLeftRight, 'stock.edit'], ['stock_in', '其他入库单', PackagePlus, 'stock.edit'], ['stock_out', '其他出库单', PackageMinus, 'stock.edit'],
]

export async function leave() {
  left.mark()      // 登录页就不自动弹面容 ID 了
  await logout()
  client.clear()
  location.replace('/')
}

export async function changeCompany(company: number) {
  try {
    await post('/choose', { company })
    client.clear()
    location.replace('/')
  } catch (e) {
    toast(e instanceof Error ? e.message : '未能切换企业，请重试', 'bad')
  }
}

export function Shell() {
  const guard = useRef<(() => boolean) | null>(null)
  const small = useNarrow(), { pathname } = useLocation(), { company, companies, invites, account, today } = useMe(), nav = useNav()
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
  return (
    <div className="shell" onClickCapture={(event) => {
      if (!guard.current || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const link = event.target instanceof Element && event.target.closest<HTMLAnchorElement>('a[href]')
      if (!link || link.target === '_blank' || link.hasAttribute('download') || link.pathname === pathname) return
      if (guard.current()) {
        event.preventDefault()
        event.stopPropagation()
      }
    }}>
      {!small && (
        <aside className="side">
          <div className="side-top">
            {companies.length > 1 || invites.length > 0
              ? <Menu className="brand" button={<><img src="/icon.svg" alt="" /><span className="ell">{company.name}</span><ChevronDown size={15} /></>}>{() => <>{companies.map((c) => <button key={c.id} onClick={() => changeCompany(c.id)}>{c.name}{c.id === company.id && '（当前）'}</button>)}{invites.map((c) => <a key={c.id} href="/choose">{c.name} <Badge tone="main">邀请你加入</Badge></a>)}</>}</Menu>
              : <Link className="brand" to="/" style={{ color: 'inherit' }}><img src="/icon.svg" alt="" /><span className="ell">{company.name}</span></Link>}
            <CreateMenu />
          </div>
          <nav>{nav.map((g, i) => <div key={i}>{g.title && <h3>{g.title}</h3>}{g.items.map((x) => <NavLink key={x.to} to={x.to} end={x.to === '/' || x.to === '/stock' || x.to === '/retail'}><x.icon size={17} />{x.name}</NavLink>)}</div>)}</nav>
          <div className="side-foot">
            <Menu className="who" button={<><span className="face">{company.member.name.slice(0, 1)}</span><span className="ell">{company.member.name}<small>{company.member.role_name}</small></span></>}>
              {(close) => <><Reminders /><button onClick={() => (close(), setPass(true))}><KeyRound size={16} />修改密码</button>{account.vendor && <a href="/vendor"><Store size={16} />厂商后台</a>}<button onClick={leave}><LogOut size={16} />退出登录</button></>}
            </Menu>
          </div>
        </aside>
      )}
      <div className="main">
        {left <= 15 && <div className={`note-bar ${left <= 3 ? 'bad' : ''}`}>使用期到 {company.expires}，还剩 {left} 天，请联系客服续费。</div>}
        <Outlet context={guard} key={pathname.startsWith('/docs/') || pathname.startsWith('/parties/') ? pathname : undefined} />
      </div>
      {small && !writing && (nativeBars ? <NativeTabs guard={guard} /> : <Tabs />)}
      {pass && <Password onClose={() => setPass(false)} />}
    </div>
  )
}

function CreateMenu() {
  const { can } = useMe()
  const list = CREATE.filter(([, , , p]) => can(p))
  if (!list.length) return null
  return <Menu className="btn main block" button={<><Plus size={17} />开单</>}>{(close) => list.map(([t, name, Icon]) => <Link key={t} to={`/docs/${t}/new`} onClick={close}><Icon size={16} />{name}</Link>)}</Menu>
}

function Tabs() {
  const { can } = useMe()
  const [open, setOpen] = useState(false)
  const list = CREATE.filter(([, , , p]) => can(p))
  const docs = can('sale.view') ? 'sale' : can('buy.view') ? 'purchase' : 'stock_in'
  return (
    <nav className="tabs">
      <NavLink to="/" end><House size={21} />首页</NavLink>
      <NavLink to={`/docs/${docs}`} className={({ isActive }) => (isActive || location.pathname.startsWith('/doc') ? 'active' : '')}><ReceiptText size={21} />单据</NavLink>
      {list.length ? <button className="go" onClick={() => setOpen(true)}><span><Plus size={24} /></span>开单</button> : <NavLink to="/products"><Package size={21} />商品</NavLink>}
      <NavLink to={can('stock.view') ? '/stock' : '/products'}><Boxes size={21} />库存</NavLink>
      <NavLink to="/more"><LayoutGrid size={21} />更多</NavLink>
      {open && <Sheet title="开什么单" onClose={() => setOpen(false)}><div className="more-grid">{list.map(([t, name, Icon]) => <Link key={t} to={`/docs/${t}/new`} onClick={() => setOpen(false)}><Icon size={24} />{name}</Link>)}</div></Sheet>}
    </nav>
  )
}

/** 手机 App 的底部标签：和 Tabs 一样的五个，画在原生标签栏上。“开单”还是弹出页面里的面板 */
function NativeTabs({ guard }: { guard: ExitGuard }) {
  const { can } = useMe()
  const go = useNavigate(), { pathname } = useLocation()
  const [open, setOpen] = useState(false)
  const list = CREATE.filter(([, , , p]) => can(p))
  const docs = can('sale.view') ? 'sale' : can('buy.view') ? 'purchase' : can('stock.view') ? 'stock_in' : ''
  const items: (Tab & { to: string })[] = [{ id: 'home', title: '首页', icon: 'house', to: '/' }]
  if (docs) items.push({ id: 'docs', title: '单据', icon: 'doc.text', to: `/docs/${docs}` })
  if (list.length) items.push({ id: 'create', title: '开单', icon: 'plus.circle.fill', to: '' })
  if (!list.length || !can('stock.view')) items.push({ id: 'products', title: '商品', icon: 'shippingbox', to: '/products' })
  if (can('stock.view')) items.push({ id: 'stock', title: '库存', icon: 'cube.box', to: '/stock' })
  items.push({ id: 'more', title: '更多', icon: 'square.grid.2x2', to: '/more' })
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
  return open ? <Sheet title="开什么单" onClose={() => setOpen(false)}><div className="more-grid">{list.map(([t, name, Icon]) => <Link key={t} to={`/docs/${t}/new`} onClick={() => setOpen(false)}><Icon size={24} />{name}</Link>)}</div></Sheet> : null
}

/** 手机上的“更多”。最下面写着页面和 App 外壳的版本，客服问“用的哪一版”时看这里 */
export function More() {
  const nav = useNav(), { company, companies, invites, account } = useMe()
  const [pass, setPass] = useState(false)
  return (
    <Page title="更多">
      <div className="card pad"><div className="line"><b>{company.name}</b><span className="soft">到期 {company.expires}</span></div><div className="line soft"><span>{company.member.name} · {company.member.role_name}</span><span>{account.phone}</span></div></div>
      {nav.filter((g) => g.title).map((g) => <section className="card" key={g.title}><h2>{g.title}</h2><div className="more-grid">{g.items.map((x) => <Link key={x.to} to={x.to}><x.icon size={24} />{x.name}</Link>)}</div></section>)}
      <section className="card"><div className="more-grid" style={{ paddingTop: 12 }}>
        <Reminders />
        <button onClick={() => setPass(true)}><KeyRound size={24} />修改密码</button>
        {companies.length > 1 && companies.filter((c) => c.id !== company.id).map((c) => <button key={c.id} onClick={() => changeCompany(c.id)}><Store size={24} />{c.name}</button>)}
        {invites.map((c) => <a key={c.id} href="/choose"><Store size={24} />加入 {c.name}</a>)}
        <button onClick={leave}><LogOut size={24} />退出登录</button>
      </div></section>
      <FaceSwitch phone={account.phone} />
      <p className="mute" style={{ textAlign: 'center', fontSize: 12.5, margin: '16px 0 4px' }}>版本 页面 {appVersion}{native > 0 && ` · 外壳 ${native}`}</p>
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
