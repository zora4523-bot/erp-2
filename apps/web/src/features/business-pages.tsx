import { ArrowLeftRight, BadgePercent, ChartNoAxesCombined, ClipboardList, FileText, Gift, PackageOpen, ReceiptText, ScanBarcode, Tags, Warehouse, type LucideIcon } from 'lucide-react'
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
    section: '资金', name: '资金调拨', to: '/funds/transfers', icon: ArrowLeftRight,
    allowed: m => m.can('cash.view'),
    Screen: lazy(() => import('../pages/transfer-log')),
  },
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
  {
    section: '销售', name: '积分兑换', to: '/exchange', icon: Gift,
    allowed: m => m.can('sale.view') && m.can('sale.edit') && m.can('stock.view') && m.can('stock.edit'),
    Screen: lazy(() => import('../pages/exchange')),
  },
  {
    section: '商品和库存', name: '商品套餐', to: '/product-kits', icon: PackageOpen,
    allowed: m => (m.can('product.edit') && m.can('price.edit') && !m.own && !m.company.warehouses) || (m.can('sale.view') && m.can('sale.edit')),
    Screen: lazy(() => import('../pages/product-kits')),
  },
  {
    section: '资金', name: '开票登记', to: '/invoices', icon: FileText,
    allowed: m => m.can('cash.view') && (m.can('sale.view') || (m.can('buy.view') && m.cost)),
    Screen: lazy(() => import('../pages/invoices')),
  },
  {
    section: '报表', name: '订单履约', to: '/reports/orders', icon: ClipboardList,
    allowed: m => m.can('report.view') && (m.can('sale.view') || (m.can('buy.view') && m.cost)),
    Screen: lazy(() => import('../pages/order-report')),
  },
  {
    section: '报表', name: '进销对比', to: '/reports/compare', icon: ChartNoAxesCombined,
    allowed: m => m.can('report.view') && m.can('sale.view') && m.can('buy.view') && m.cost,
    Screen: lazy(() => import('../pages/trade-compare')),
  },
  {
    section: '报表', name: '业绩提成', to: '/reports/commission', icon: BadgePercent,
    allowed: m => m.can('report.view') && m.can('sale.view'),
    Screen: lazy(() => import('../pages/commission')),
  },
  {
    section: '报表', name: '商品收发分析', to: '/reports/inventory', icon: Warehouse,
    allowed: m => m.can('report.view') && m.can('stock.view') && !m.own,
    Screen: lazy(() => import('../pages/inventory-flow')),
  },
  {
    section: '管理', name: '客户等级价', to: '/customer-prices', icon: Tags,
    allowed: m => m.can('customer.edit') && m.can('price.edit') && !m.own && !m.company.warehouses,
    Screen: lazy(() => import('../pages/customer-prices')),
  },
]

export function BusinessScreen({ page }: { page: BusinessPage }) {
  const me = useMe()
  if (!page.allowed(me)) return <Empty text="你没有查看这个页面的权限" />
  return <Suspense fallback={<Loading />}><page.Screen /></Suspense>
}
