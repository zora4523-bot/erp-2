import { ChartLine, Table } from 'lucide-react'
import { lazy, Suspense, type ComponentProps } from 'react'
import { Loading } from '../../ui'
import './view-switch.css'

const Trend = lazy(() => import('./SalesAnalysis'))

export function SalesAnalysis(props: ComponentProps<typeof Trend>) {
  return <Suspense fallback={<Loading />}><Trend {...props} /></Suspense>
}

export function SalesViewSwitch({
  view,
  onChange,
}: {
  view: 'table' | 'chart'
  onChange: (next: 'table' | 'chart') => void
}) {
  return (
    <div className="sa-switch" role="group" aria-label="视图切换">
      <button
        type="button"
        className={view === 'table' ? 'on' : ''}
        aria-pressed={view === 'table'}
        onClick={() => onChange('table')}
      >
        <Table size={15} />
        表格
      </button>
      <button
        type="button"
        className={view === 'chart' ? 'on' : ''}
        aria-pressed={view === 'chart'}
        onClick={() => onChange('chart')}
      >
        <ChartLine size={15} />
        按天曲线
      </button>
    </div>
  )
}
