import { QueryClientProvider } from '@tanstack/react-query'
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { client } from './api'
import { businessPages, BusinessScreen } from './features/business-pages'
import { Cash, Funds } from './pages/cash'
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
import { Session } from './session'
import { More, Shell } from './shell'
import './style.css'
import { Empty, Loading, Overlays } from './ui'

const Editor = lazy(() => import('./pages/doc-edit').then(({ DocEdit }) => ({ default: DocEdit })))
function DocEdit() {
  return <Suspense fallback={<Loading />}><Editor /></Suspense>
}

function App() {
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
              {businessPages.map(page => <Route key={page.to} path={page.to} element={<BusinessScreen page={page} />} />)}
              <Route path="/more" element={<More />} />
              <Route path="*" element={<Empty text="没有这个页面" />} />
            </Route>
          </Routes>
        )
      }}
    </Session>
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <App />
        <Overlays />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
