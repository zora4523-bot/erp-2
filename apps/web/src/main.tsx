import { QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense, StrictMode, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router'
import { client } from './api'
import { Home } from './pages/home'
import { Blocked, Choose, Login } from './pages/login'
import { businessPages, BusinessScreen } from './features/business-pages'
import { bootDesktop, desktop } from './desktop'
import { boot, Shown, Updates } from './update'
import { changeServer, inApp, restoreSession, noBars, serverEditable, useUpgrade } from './native'
import { Session, type Me } from './session'
import { More, Shell, leave } from './shell'
import './style.css'
import { Empty, Loading, Overlays } from './ui'

const Balances = lazy(() => import('./pages/balances'))
const Cash = lazy(() => import('./pages/cash').then((m) => ({ default: m.Cash })))
const Funds = lazy(() => import('./pages/cash').then((m) => ({ default: m.Funds })))
const DocEdit = lazy(() => import('./pages/doc-edit').then((m) => ({ default: m.DocEdit })))
const DocView = lazy(() => import('./pages/doc-view').then((m) => ({ default: m.DocView })))
const Docs = lazy(() => import('./pages/docs').then((m) => ({ default: m.Docs })))
const Logs = lazy(() => import('./pages/manage').then((m) => ({ default: m.Logs })))
const Members = lazy(() => import('./pages/manage').then((m) => ({ default: m.Members })))
const Settings = lazy(() => import('./pages/manage').then((m) => ({ default: m.Settings })))
const Parties = lazy(() => import('./pages/parties').then((m) => ({ default: m.Parties })))
const Party = lazy(() => import('./pages/parties').then((m) => ({ default: m.Party })))
const Products = lazy(() => import('./pages/products').then((m) => ({ default: m.Products })))
const Flow = lazy(() => import('./pages/reports').then((m) => ({ default: m.Flow })))
const Profit = lazy(() => import('./pages/reports').then((m) => ({ default: m.Profit })))
const Trade = lazy(() => import('./pages/reports').then((m) => ({ default: m.Trade })))
const Moves = lazy(() => import('./pages/stock').then((m) => ({ default: m.Moves })))
const Stock = lazy(() => import('./pages/stock').then((m) => ({ default: m.Stock })))
const PrintDoc = lazy(() => import('./pages/print').then((m) => ({ default: m.PrintDoc })))
const PrintStatement = lazy(() => import('./pages/print').then((m) => ({ default: m.PrintStatement })))
const Organization = lazy(() => import('./pages/organization'))
const Numbering = lazy(() => import('./pages/numbering'))
const Labels = lazy(() => import('./pages/labels'))
const Devices = lazy(() => import('./pages/devices'))
const Vouchers = lazy(() => import('./pages/vouchers'))
const Tracking = lazy(() => import('./pages/tracking'))
const Portal = lazy(() => import('./pages/portal'))
const Pending = lazy(() => import('./pages/pending'))
const Gate = lazy(() => import('./desktop-ui').then((m) => ({ default: m.Gate })))
if (desktop) void import('./desktop-ui').then((m) => m.answerLeave())

function App() {
  return desktop ? <Suspense fallback={<Loading full />}><Gate><Pages /></Gate></Suspense> : <Pages />
}

function Pages() {
  const { pathname } = useLocation()
  const need = useUpgrade()
  if (need !== null) return <Upgrade need={need} />
  return (
    <Session>
      {(me) => <><Shown /><Suspense fallback={<Loading full />}><Screen me={me} path={pathname} /></Suspense></>}
    </Session>
  )
}

function Screen({ me, path: pathname }: { me: Me | null; path: string }) {
  if (!me) return <Login />
  if (pathname === '/choose') return <Choose me={me} />
  if (me.account.vendor && !me.company) {
    return (
      <div className="login">
        <div className="box">
          <h1>请使用独立运营后台</h1>
          <p>该账号为平台运营账号，未关联业务企业。请通过独立的运营后台地址登录管理。</p>
          <button type="button" className="btn main block" onClick={leave}>退出登录</button>
        </div>
      </div>
    )
  }
  if (me.blocked) return <Blocked me={me} />
  if (!me.company) return <Choose me={me} />
  return (
    <Routes>
      <Route path="/print/doc/:id" element={<PrintDoc />} />
      <Route path="/print/statement/:id" element={<PrintStatement />} />
      <Route element={<Shell />}>
        {['messages', 'pair', 'books', 'service'].map((p) => <Route key={p} path={'/' + p} element={<Portal />} />)}
        <Route path="/directory" element={<Organization key="directory" />} />
        <Route path="/organization" element={<Organization key="organization" />} />
        <Route path="/numbering" element={<Numbering />} />
        <Route path="/devices" element={<Devices />} />
        <Route path="/labels" element={<Labels />} />
        <Route index element={<Home />} />
        <Route path="/docs/:type" element={<Docs />} />
        <Route path="/docs/:type/new" element={<DocEdit />} />
        <Route path="/doc/:id" element={<DocView />} />
        <Route path="/doc/:id/edit" element={<DocEdit />} />
        <Route path="/products" element={<Products />} />
        <Route path="/parties/:kind" element={<Parties />} />
        <Route path="/party/:id" element={<Party />} />
        <Route path="/opening" element={<Navigate to="/docs/stock_in/new?reason=opening" replace />} />
        <Route path="/stock" element={<Stock />} />
        <Route path="/stock/lots" element={<Tracking />} />
        <Route path="/stock/serials" element={<Tracking />} />
        <Route path="/stock/moves" element={<Moves />} />
        <Route path="/vouchers" element={<Vouchers />} />
        <Route path="/balances" element={<Balances />} />
        <Route path="/cash" element={<Cash />} />
        <Route path="/funds" element={<Funds />} />
        <Route path="/reports/sales" element={<Trade side="sales" />} />
        <Route path="/reports/purchases" element={<Trade side="purchases" />} />
        <Route path="/reports/profit" element={<Profit />} />
        <Route path="/reports/flow" element={<Flow />} />
        <Route path="/members" element={<Members />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/logs" element={<Logs />} />
        {businessPages.map(page => <Route key={page.to} path={page.to} element={<BusinessScreen page={page} />} />)}
        {desktop && <Route path="/pending" element={<Pending />} />}
        <Route path="/more" element={<More />} />
        <Route path="*" element={<Empty text="没有这个页面" />} />
      </Route>
    </Routes>
  )
}

/** App 版本太旧，服务器不让用了。网页没有商店可去，重新打开就是服务器上最新的页面 */
function Upgrade({ need }: { need: string }) {
  useEffect(noBars, [])
  useEffect(() => {
    if (desktop) void bootDesktop()      // 主进程已经知道要升级，重新问一次状态，由 Gate 换成升级页
  }, [])
  if (desktop) return <Loading full />
  if (!inApp) return <div className="login"><div className="box"><h1>页面已更新</h1><p>请刷新后再用。</p><button className="btn main" onClick={() => location.reload()}>刷新</button></div></div>
  return (
    <div className="login"><div className="box">
      <h1>请升级 App</h1>
      <p>这个版本太旧了，请到应用商店升级到{need ? ` ${need} 或更新的版本` : '最新版'}，再接着用。数据都在服务器上，升级不会丢。</p>
      {serverEditable && <button className="btn" onClick={changeServer}>换服务器</button>}
    </div></div>
  )
}

const root = createRoot(document.getElementById('root')!)
// 下载好了新页面的 App 先换过去再画
restoreSession().then(boot).then((go) => go && root.render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <App />
        <Overlays />
        <Updates />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)).catch(() => {
  root.render(<div className="center-page"><p>无法初始化设备或服务器配置，请重试或联系管理员。</p><button className="btn" onClick={() => location.reload()}>重试</button></div>)
})
