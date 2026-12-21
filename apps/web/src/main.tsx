import { QueryClientProvider } from '@tanstack/react-query'
import { lazy, StrictMode, Suspense, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { client } from './api'
import { businessPages, BusinessScreen } from './features/business-pages'
import { Cash, Funds } from './pages/cash'
import { DocView } from './pages/doc-view'
import { Docs } from './pages/docs'
import { Home } from './pages/home'
import { Blocked, Choose, Login } from './pages/login'
import { Parties, Party } from './pages/parties'
import { PrintDoc, PrintStatement } from './pages/print'
import { Products } from './pages/products'
import { changeServer, inApp, restoreSession, noBars, serverEditable, useUpgrade } from './native'
import { Session, type Me } from './session'
import { More, Shell } from './shell'
import './style.css'
import { boot, Shown, Updates } from './update'
import { Empty, Loading, Overlays } from './ui'

const Vendor = lazy(() => import('./pages/vendor').then(({ Vendor }) => ({ default: Vendor })))
const Trade = lazy(() => import('./pages/reports').then(({ Trade }) => ({ default: Trade })))
const Profit = lazy(() => import('./pages/reports').then(({ Profit }) => ({ default: Profit })))
const Flow = lazy(() => import('./pages/reports').then(({ Flow }) => ({ default: Flow })))
// 切换业务时只加载所需的页面，保留导航和当前登录状态。
function screenPage(load: () => Promise<{ default: () => React.JSX.Element }>) {
  const Page = lazy(load)
  return function DeferredPage() {
    return <Suspense fallback={<Loading />}><Page /></Suspense>
  }
}
const Moves = screenPage(() => import('./pages/stock').then(m => ({ default: m.Moves })))
const Stock = screenPage(() => import('./pages/stock').then(m => ({ default: m.Stock })))
const Logs = screenPage(() => import('./pages/manage').then(m => ({ default: m.Logs })))
const Members = screenPage(() => import('./pages/manage').then(m => ({ default: m.Members })))
const Settings = screenPage(() => import('./pages/manage').then(m => ({ default: m.Settings })))
const DocEdit = screenPage(() => import('./pages/doc-edit').then(m => ({ default: m.DocEdit })))

function App() {
  const need = useUpgrade()
  if (need !== null) return <Upgrade need={need} />
  // Shown 和真正的那一页一起画：正在试的新页面一画就崩，就不会记住它
  return <Session>{(me) => <><Shown />{screen(me)}</>}</Session>
}

/** 登录状态定下来以后画哪一页 */
function screen(me: Me | null) {
  if (!me) return <Login />
  if (me.account.vendor && (!me.company || location.pathname.startsWith('/vendor'))) return <Routes><Route path="/vendor" element={<Suspense fallback={<Loading />}><Vendor me={me} /></Suspense>} /><Route path="*" element={<Navigate to="/vendor" replace />} /></Routes>
  if (location.pathname === '/choose') return <Choose me={me} />
  if (me.blocked) return <Blocked me={me} />
  if (!me.company) return <Choose me={me} />
  return (
    <Routes>
      <Route path="/print/doc/:id" element={<PrintDoc />} />
      <Route path="/print/statement/:id" element={<PrintStatement />} />
      <Route element={<Shell />}>
        <Route index element={<Home />} />
        <Route path="/docs/:type" element={<Docs />} />
        <Route path="/docs/:type/new" element={<DocEdit />} />
        <Route path="/doc/:id" element={<DocView />} />
        <Route path="/doc/:id/edit" element={<DocEdit />} />
        <Route path="/products" element={<Products />} />
        <Route path="/parties/:kind" element={<Parties />} />
        <Route path="/party/:id" element={<Party />} />
        <Route path="/stock" element={<Stock />} />
        <Route path="/stock/moves" element={<Moves />} />
        <Route path="/cash" element={<Cash />} />
        <Route path="/funds" element={<Funds />} />
        <Route path="/reports/sales" element={<Suspense fallback={<Loading />}><Trade side="sales" /></Suspense>} />
        <Route path="/reports/purchases" element={<Suspense fallback={<Loading />}><Trade side="purchases" /></Suspense>} />
        <Route path="/reports/profit" element={<Suspense fallback={<Loading />}><Profit /></Suspense>} />
        <Route path="/reports/flow" element={<Suspense fallback={<Loading />}><Flow /></Suspense>} />
        <Route path="/members" element={<Members />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/logs" element={<Logs />} />
        {businessPages.map(page => <Route key={page.to} path={page.to} element={<BusinessScreen page={page} />} />)}
        <Route path="/more" element={<More />} />
        <Route path="*" element={<Empty text="没有这个页面" />} />
      </Route>
    </Routes>
  )
}

/** App 版本太旧，服务器不让用了。网页没有商店可去，重新打开就是服务器上最新的页面 */
function Upgrade({ need }: { need: string }) {
  useEffect(noBars, [])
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
