import { useIsFetching } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { download, type Params } from '../../api'
import { useMe } from '../../session'
import { useNarrow, useSubmit } from '../../ui'

export type MoneyExportKind = 'cash' | 'fund-moves' | 'funds'

export type MoneyExportProps = {
  kind: MoneyExportKind
  params?: Params
  disabled?: boolean
}

type ExportSpec = {
  path: string
  label: string
  ariaLabel: string
  queryKeys: readonly string[]
  allowedKeys: readonly string[]
}

const SPECS: Record<MoneyExportKind, ExportSpec> = {
  cash: {
    path: '/export/cash',
    label: '导出',
    ariaLabel: '导出收付款和收支',
    queryKeys: ['/cash'],
    allowedKeys: ['type', 'q', 'party', 'item', 'fund', 'spare', 'status', 'since', 'until'],
  },
  'fund-moves': {
    path: '/export/fund-moves',
    label: '导出流水',
    ariaLabel: '导出资金流水',
    queryKeys: ['/funds/moves'],
    allowedKeys: ['fund', 'item', 'party', 'account', 'kind', 'direction', 'since', 'until'],
  },
  funds: {
    path: '/export/funds',
    label: '导出账户',
    ariaLabel: '导出资金账户',
    queryKeys: ['/funds'],
    allowedKeys: [],
  },
}

/** 仅保留当前导出接口支持的筛选参数，去掉 page/size/弹窗状态等页面字段与空值。 */
export function pickExportParams(kind: MoneyExportKind, params?: Params): Params {
  const out: Params = {}
  if (!params) return out
  for (const key of SPECS[kind].allowedKeys) {
    const val = params[key]
    if (val !== undefined && val !== null && val !== '' && val !== false) out[key] = val
  }
  return out
}

export function MoneyExport({ kind, params, disabled }: MoneyExportProps) {
  const { can } = useMe()
  const small = useNarrow()
  const spec = SPECS[kind]
  const fetching = useIsFetching({
    predicate: (q) => spec.queryKeys.includes(String(q.queryKey[0])),
  }) > 0
  const [save, busy] = useSubmit(async () => {
    const cleaned = pickExportParams(kind, params)
    const since = cleaned.since ? String(cleaned.since) : ''
    const until = cleaned.until ? String(cleaned.until) : ''
    if (since && until && since > until) throw new Error('开始日期不能晚于结束日期')
    await download(spec.path, cleaned)
  })

  if (!can('cash.view')) return null
  const off = Boolean(disabled) || busy || fetching

  return (
    <button
      type="button"
      className="btn"
      aria-label={busy ? `${spec.ariaLabel}中` : spec.ariaLabel}
      aria-busy={busy}
      title={spec.ariaLabel}
      disabled={off}
      onClick={() => save()}
    >
      <Download size={16} />
      {!small && (busy ? '导出中…' : spec.label)}
    </button>
  )
}

export default MoneyExport
