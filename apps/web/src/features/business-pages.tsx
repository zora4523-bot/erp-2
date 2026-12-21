import { ReceiptText, ScanBarcode, type LucideIcon } from 'lucide-react'
import { lazy, Suspense, type ComponentType } from 'react'
import { useMe } from '../session'
import { Empty, Loading } from '../ui'

type BusinessPage = {
  section: string
  name: string
  to: string
  icon: LucideIcon
  allowed: (me: ReturnType<typeof useMe>) => boolean
  Screen: ComponentType
}

/** 电脑菜单、手机“更多”和直接访问页面使用同一份权限条件。 */
export const businessPages: BusinessPage[] = [
  {
    section: '销售', name: '零售收银', to: '/retail', icon: ScanBarcode,
    allowed: m => m.can('sale.view'),
    Screen: lazy(() => import('../pages/retail')),
  },
  {
    section: '销售', name: '零售退货', to: '/retail/returns', icon: ReceiptText,
    allowed: m => m.can('sale.view'),
    Screen: lazy(() => import('../pages/retail').then(m => ({ default: m.RetailReturns }))),
  },
]

export function BusinessScreen({ page }: { page: BusinessPage }) {
  const me = useMe()
  if (!page.allowed(me)) return <Empty text="你没有查看这个页面的权限" />
  return <Suspense fallback={<Loading />}><page.Screen /></Suspense>
}
