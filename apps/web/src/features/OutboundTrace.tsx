import { lazy, Suspense, useState } from 'react'
import type { Row } from '../api'
import type { Line } from '../pages/doc-edit'
import { Loading } from '../ui'

const LineOptions = lazy(() => import('../pages/line-options'))

export type Trace = Pick<Line, 'batch' | 'serials' | 'secondary'>
type Item = Trace & Pick<Line, 'uid' | 'product' | 'qty' | 'name' | 'spec' | 'unit' | 'kit'>

/** 收银和兑换都只有一个出库仓。复用货单的批次、串码扫描和副数量校验。 */
export function OutboundTrace({ line, product, warehouse, factor = '1', lines, apply }: {
  line: Item
  product?: Row
  warehouse: number
  factor?: string
  lines: Item[]
  apply: (uid: string, patch: Trace & { qty: string }) => void
}) {
  const [open, show] = useState(false)
  if (!product || !(product.batched || product.serialized || product.secondary_unit)) return null
  const labels = [
    product.batched && (line.batch || '批号'),
    product.serialized && ('串码 ' + (line.serials?.length ?? 0)),
    product.secondary_unit && (line.secondary ? line.secondary + product.secondary_unit : '副数量'),
  ]
  return <>
    <button type="button" className="link wrap" onClick={() => show(true)}>{labels.filter(Boolean).join(' · ')}</button>
    {open && <Suspense fallback={<Loading />}>
      <LineOptions traceOnly type="stock_out" product={product} warehouse={warehouse} factor={factor} mine={[]} locked
        line={{ price: '0', rate: '100', gift: false, note: '', ...line }}
        others={lines.flatMap((x) => x.uid !== line.uid ? x.serials ?? [] : [])}
        onClose={() => show(false)}
        onDone={({ batch, secondary, serials, qty }) => apply(line.uid, { batch, secondary, serials, qty: qty ?? line.qty })} />
    </Suspense>}
  </>
}
