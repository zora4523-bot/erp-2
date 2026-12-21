import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { client } from './api'
import { Cash, Funds } from './pages/cash'
import { DocEdit } from './pages/doc-edit'
import { DocView } from './pages/doc-view'
import { Docs } from './pages/docs'
import { Home } from './pages/home'
import { Blocked, Choose, Login } from './pages/login'
import { Logs, Members, Settings } from './pages/manage'
import { Parties, Party } from './pages/parties'
import { PrintDoc, PrintStatement } from './pages/print'
import { Products } from './pages/products'
import { Flow, Profit, Trade } from './pages/reports'
import { Moves, Stock } from './pages/stock'
import { Vendor } from './pages/vendor'
import { changeServer, inApp, restoreSession, noBars, serverEditable, useUpgrade } from './native'
import { Session } from './session'
import { More, Shell } from './shell'
import './style.css'
import { Empty, Overlays } from './ui'
import { boot, Updates } from './update'

function App() {
  const need = useUpgrade()
  if (need !== null) return <Upgrade need={need} />
  return (
    <Session>
      {(me) => {
        if (!me) return <Login />
        if (me.account.vendor && (!me.company || location.pathname.startsWith('/vendor'))) return <Routes><Route path="/vendor" element={<Vendor me={me} />} /><Route path="*" element={<Navigate to="/vendor" replace />} /></Routes>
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
              <Route path="/reports/sales" element={<Trade side="sales" />} />
              <Route path="/reports/purchases" element={<Trade side="purchases" />} />
              <Route path="/reports/profit" element={<Profit />} />
              <Route path="/reports/flow" element={<Flow />} />
              <Route path="/members" element={<Members />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/logs" element={<Logs />} />
              <Route path="/more" element={<More />} />
              <Route path="*" element={<Empty text="没有这个页面" />} />
            </Route>
          </Routes>
        )
      }}
    </Session>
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
