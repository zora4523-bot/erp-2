import { ExternalLink, ReceiptText, RotateCcw, ShoppingCart } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { inApp } from '../native'
import { canApproveSale } from '../features/retail/model'
import { PosWorkspace } from '../features/retail/PosWorkspace'
import '../features/retail/retail.css'
import { ReturnModal } from '../features/retail/ReturnModal'
import { TicketList } from '../features/retail/TicketList'
import { useMe } from '../session'
import { Empty, Page } from '../ui'

export default function Retail() {
  const me = useMe()
  const canCheckout = canApproveSale(me), canRefund = canApproveSale(me, 'sale_return')
  const [search, setSearch] = useSearchParams()
  const [tab, setTab] = useState<'pos' | 'tickets'>(() =>
    search.get('tab') === 'tickets' || !canCheckout ? 'tickets' : 'pos',
  )
  const [retSrc, setRetSrc] = useState<number | null>(null)

  if (!me.can('sale.view')) {
    return <Page title="零售收银"><Empty text="你没有查看零售收银的权限" /></Page>
  }

  const switchTab = (next: 'pos' | 'tickets') => {
    setTab(next)
    setSearch((old) => {
      const p = new URLSearchParams(old)
      if (next === 'tickets') p.set('tab', 'tickets')
      else p.delete('tab')
      return p
    }, { replace: true })
  }

  return (
    <Page
      title="零售收银"
      actions={(
        <>
          <div className="chips">
            <button type="button" disabled={!canCheckout} className={`chip ${tab === 'pos' ? 'on' : ''}`} onClick={() => switchTab('pos')}>
              收银台
            </button>
            <button type="button" className={`chip ${tab === 'tickets' ? 'on' : ''}`} onClick={() => switchTab('tickets')}>
              小票记录
            </button>
          </div>
          {canCheckout && !inApp && <Link className="btn" to="/retail" target="_blank" rel="noopener"><ExternalLink size={15} />独立窗口</Link>}
          <Link className="btn" to="/retail/returns"><RotateCcw size={15} />零售退货</Link>
        </>
      )}
    >
      {canCheckout && (
        <div hidden={tab !== 'pos'}>
          <PosWorkspace key={`${me.company.id}:${me.account.id}:${me.company.edition}:${me.company.generation}`} onReturn={canRefund ? setRetSrc : undefined} />
        </div>
      )}
      {(tab === 'tickets' || !canCheckout) && (
        <TicketList kind="sale" onReturn={canRefund ? setRetSrc : undefined} />
      )}
      {canRefund && retSrc !== null && <ReturnModal src={retSrc} onClose={() => setRetSrc(null)} />}
    </Page>
  )
}

export function RetailReturns() {
  const me = useMe()
  const canRefund = canApproveSale(me, 'sale_return')
  const [search, setSearch] = useSearchParams()
  const [tab, setTab] = useState<'returns' | 'pick'>('returns')
  const [retSrc, setRetSrc] = useState<number | null>(() => {
    const raw = Number(search.get('src'))
    return Number.isInteger(raw) && raw > 0 ? raw : null
  })

  useEffect(() => {
    const raw = Number(search.get('src'))
    if (Number.isInteger(raw) && raw > 0) setRetSrc(raw)
  }, [search])

  if (!me.can('sale.view')) {
    return <Page title="零售退货"><Empty text="你没有查看零售退货的权限" /></Page>
  }

  const closeReturn = () => {
    setRetSrc(null)
    if (search.has('src')) {
      setSearch((old) => {
        const p = new URLSearchParams(old)
        p.delete('src')
        return p
      }, { replace: true })
    }
  }

  return (
    <Page
      title="零售退货"
      actions={(
        <>
          {canRefund && (
            <div className="chips">
              <button type="button" className={`chip ${tab === 'returns' ? 'on' : ''}`} onClick={() => setTab('returns')}>
                <ReceiptText size={14} style={{ verticalAlign: -2, marginRight: 4 }} />退货记录
              </button>
              <button type="button" className={`chip ${tab === 'pick' ? 'on' : ''}`} onClick={() => setTab('pick')}>
                <RotateCcw size={14} style={{ verticalAlign: -2, marginRight: 4 }} />原单退货
              </button>
            </div>
          )}
          <Link className="btn" to="/retail"><ShoppingCart size={15} />去收银</Link>
        </>
      )}
    >
      {!canRefund && (
        <div className="retail-warn">
          当前账号仅可查看零售退货记录，不能办理退货退款（需要“开销售单”且具备“审核销售单”权限，或开启“保存就生效”）。
        </div>
      )}

      {tab === 'pick' && canRefund ? (
        <div className="stack">
          <div className="retail-warn" style={{ marginBottom: 0 }}>
            选择下方可退的零售小票，系统将按原单剩余可退数量核算应退金额与扣回积分。
          </div>
          <TicketList kind="sale" pickMode onReturn={(id) => setRetSrc(id)} />
        </div>
      ) : (
        <TicketList kind="sale_return" />
      )}

      {canRefund && retSrc !== null && (
        <ReturnModal
          src={retSrc}
          onClose={closeReturn}
          onDone={() => setTab('returns')}
        />
      )}
    </Page>
  )
}
