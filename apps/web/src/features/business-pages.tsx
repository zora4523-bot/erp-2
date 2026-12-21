import { PackageOpen, type LucideIcon } from 'lucide-react'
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
    section: '商品和库存', name: '商品套餐', to: '/product-kits', icon: PackageOpen,
    allowed: m => (m.can('product.edit') && m.can('price.edit') && !m.own && !m.company.warehouses) || (m.can('sale.view') && m.can('sale.edit')),
    Screen: lazy(() => import('../pages/product-kits')),
  },
]

export function BusinessScreen({ page }: { page: BusinessPage }) {
  const me = useMe()
  if (!page.allowed(me)) return <Empty text="你没有查看这个页面的权限" />
  return <Suspense fallback={<Loading />}><page.Screen /></Suspense>
}
