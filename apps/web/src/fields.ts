import type { Settings } from './session'

const MUST = ['product', 'qty', 'warehouse', 'party', 'date', 'secondary']

/** 必须有的字段只能改名，不能隐藏 */
export const requiredField = (page: string, key: string) => MUST.includes(key) || (page === 'goods' && key === 'unit')

/** 按页面取字段设置：这个页面单独设过的用它，没设过用通用的。服务器印小票的规则和这里一致 */
export function fieldsOf(rules: Settings['fields'], page: string) {
  const field = (key: string) => rules?.[page + '.' + key] ?? rules?.[key]
  return {
    label: (key: string, fallback: string) => field(key)?.label || fallback,
    visible: (key: string) => requiredField(page, key) || !field(key)?.hidden,
  }
}
