import { useState } from 'react'
import { Link } from 'react-router'
import { post, put, refresh } from '../api'
import { requiredField } from '../fields'
import { CASH, KINDS } from '../kinds'
import { useMe, type Settings } from '../session'
import { Empty, Field, Page, Pick, Text, Toggle, toast, useSubmit } from '../ui'

const core = { product: '商品', qty: '数量', warehouse: '仓库', party: '往来单位', date: '日期' }
const optional = {
  spec: '规格',
  unit: '单位',
  price: '单价',
  rate: '折扣',
  gift: '赠品',
  tax: '税率',
  note: '备注',
  delivery: '配送方式',
  address: '送货地址',
  invoice: '发票需求',
  attachments: '附件',
  salesman: '业务员',
  barcode: '条码',
  brand: '品牌',
  location: '货位',
  secondary: '副数量',
}
const prefix: Record<string, string> = {
  sale_retail: 'LS',
  sale_return_retail: 'LT',
  sale: 'XS',
  sale_return: 'XT',
  sale_order: 'XD',
  purchase: 'JH',
  purchase_return: 'JT',
  purchase_order: 'JD',
  count: 'PD',
  stock_in: 'QR',
  stock_out: 'QC',
  transfer: 'DB',
  assemble: 'ZZ',
  disassemble: 'CX',
  debt: 'QK',
  receive: 'SK',
  pay: 'FK',
  pay_back: 'GT',
  refund: 'TK',
  income: 'SR',
  expense: 'ZC',
  move: 'ZZ',
  pre_in: 'YS',
  pre_out: 'YF',
  offset_in: 'DX',
  offset_out: 'DJ',
  voucher_recharge: 'CZD',
  recharge: 'CZ',
  redeem: 'DK',
  sale_fee: 'XC',
  purchase_fee: 'JC',
  voucher_receive: 'SKD',
  voucher_pay: 'FKD',
  voucher_match: 'HX',
  voucher_income: 'QSR',
  voucher_expense: 'QZC',
}
const vouchers: Record<string, string> = {
  sale_retail: '零售单',
  sale_return_retail: '零售退货单',
  offset_in: '销售退货抵欠款',
  offset_out: '采购退货抵欠款',
  voucher_recharge: '储值凭证',
  voucher_receive: '收款凭证',
  voucher_pay: '付款凭证',
  voucher_match: '核销单',
  voucher_income: '其他收入凭证',
  voucher_expense: '其他支出凭证',
}
type Rule = NonNullable<Settings['numbers']>[string]
const defaults = (kind: string): Rule => ({ prefix: prefix[kind], stamp: 'short', digits: 3, reset: true, by_customer: false })

export default function Numbering() {
  const { settings, can } = useMe()
  const [kind, choose] = useState('sale'),
    [sample, preview] = useState('')
  const [numbers, edit] = useState(settings.numbers ?? {}),
    [fields, configure] = useState(settings.fields ?? {})
  const [page, changePage] = useState('')
  const path = (k: string) => (page ? page + '.' + k : k)
  const applies = (k: string) => {
    if (!page) return true
    if (page === 'goods') return ['product', 'unit', 'barcode', 'spec', 'brand', 'location', 'note'].includes(k)
    if (['barcode', 'brand', 'location'].includes(k)) return false
    if (['rate', 'tax', 'address', 'delivery', 'invoice', 'party'].includes(k)) return !!KINDS[page]?.party
    if (['price', 'gift'].includes(k)) return !!KINDS[page]?.priced
    return k !== 'salesman' || page.startsWith('sale')
  }
  const item = numbers[kind] ?? defaults(kind)
  const update = (patch: Partial<Rule>) => {
    preview('')
    edit({ ...numbers, [kind]: { ...item, ...patch } })
  }
  const [save, busy] = useSubmit(async (which: string) => {
    if (which === 'preview') {
      const r = await post('/settings/preview', item)
      preview(r.sample)
      return
    }
    await put('/settings', which === 'numbers' ? { numbers } : { fields })
    await refresh()
    toast('已保存')
  })
  if (!can('setting.edit')) return <Empty text="需要修改系统设置的权限" />
  return (
    <Page title="字段与编号" back actions={can('log.view') && <Link to="/logs">操作日志</Link>}>
      <section className="card pad stack">
        <h2>单号规则</h2>
        <div className="grid">
          <Field label="适用业务">
            <Pick
              value={kind}
              onChange={(v) => {
                choose(v)
                preview('')
              }}
              options={Object.keys(prefix).map((k) => [k, vouchers[k] ?? KINDS[k]?.name ?? CASH[k]?.name])}
            />
          </Field>
          <Field label="编号前缀">
            <Text value={item.prefix} maxLength={16} onChange={(prefix) => update({ prefix })} />
          </Field>
          <Field label="日期格式">
            <Pick
              value={item.stamp}
              options={[
                ['short', '年月日 · 两位年份'],
                ['day', '年月日 · 四位年份'],
                ['month', '年月'],
                ['year', '年份'],
                ['none', '无日期'],
              ]}
              onChange={(stamp) => update({ stamp, reset: stamp === 'none' ? false : item.reset })}
            />
          </Field>
          <Field label="流水号最少位数">
            <Pick
              value={item.digits}
              options={Array.from({ length: 10 }, (_, i) => [i + 1, String(i + 1)])}
              onChange={(v) => update({ digits: Number(v) })}
            />
          </Field>
          <Toggle label="按日期周期重新编号" disabled={item.stamp === 'none'} on={item.reset} onChange={(reset) => update({ reset })} />
          {kind.startsWith('sale') && kind !== 'sale_fee' && (
            <Toggle label="客户分别编号" on={item.by_customer} onChange={(by_customer) => update({ by_customer })} />
          )}
        </div>
        <div className="row">
          <button className="btn" disabled={busy} onClick={() => save('preview')}>
            预览样例
          </button>
          <button className="btn main" disabled={busy} onClick={() => save('numbers')}>
            保存单号规则
          </button>
          {sample && <b>{sample}</b>}
          <button
            className="link"
            disabled={busy || !numbers[kind]}
            onClick={() => {
              const next = { ...numbers }
              delete next[kind]
              edit(next)
              preview('')
            }}
          >
            还原本类规则
          </button>
        </div>
        <p className="soft">预览以流水号 1 为例。修改仅影响新单据。零售类没有独立规则时沿用对应的销售规则。</p>
        <details>
          <summary>全部编号与位数</summary>
          {Object.keys(prefix).map((k) => {
            const inherits = k.endsWith('_retail') && !numbers[k],
              key = inherits ? k.replace('_retail', '') : k
            const rule = numbers[key] ?? defaults(key)
            return (
              <div className="line" key={k}>
                <button
                  type="button"
                  className="link"
                  onClick={() => {
                    choose(k)
                    preview('')
                  }}
                >
                  {vouchers[k] ?? KINDS[k]?.name ?? CASH[k]?.name}
                </button>
                <small className="soft">
                  {rule.prefix} · {rule.digits} 位{inherits ? ' · 随销售' : ''}
                </small>
              </div>
            )
          })}
        </details>
      </section>
      <section className="card pad stack">
        <h2>开单与商品字段</h2>
        <Field label="字段适用页面">
          <Pick
            value={page}
            options={[
              ['', '通用设置'],
              ['goods', '商品资料'],
              ...Object.entries(KINDS)
                .filter(([k]) => k !== 'debt')
                .map(([k, v]) => [k, v.name] as const),
            ]}
            onChange={changePage}
          />
        </Field>
        <p className="soft">开单、单据详情、打印和小票都按这里显示。页面未单独设置时沿用通用设置。留空使用原名。业务必需的字段始终显示，商品资料的基本单位不受通用隐藏设置影响。还原后请保存。</p>
        <div className="grid">
          {Object.entries({ ...core, ...optional })
            .filter(([k]) => applies(k))
            .map(([k, n]) => {
              const value = fields[path(k)] ?? fields[k] ?? {}
              const required = requiredField(page, k)
              return (
                <div className="group" key={k}>
                  <Field label={n}>
                    <Text
                      value={value.label ?? ''}
                      maxLength={20}
                      placeholder={n}
                      onChange={(label) => configure({ ...fields, [path(k)]: { ...value, label, hidden: required ? false : value.hidden } })}
                    />
                  </Field>
                  {required ? (
                    <small className="soft">必显</small>
                  ) : (
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={!value.hidden}
                        onChange={(e) => configure({ ...fields, [path(k)]: { ...value, hidden: !e.target.checked } })}
                      />
                      显示
                    </label>
                  )}
                </div>
              )
            })}
        </div>
        <div className="row">
          <button className="btn main" disabled={busy} onClick={() => save('fields')}>
            保存显示设置
          </button>
          <button
            className="link"
            onClick={() =>
              configure(Object.fromEntries(Object.entries(fields).filter(([k]) => (page ? !k.startsWith(page + '.') : k.includes('.')))))
            }
          >
            还原当前页面
          </button>
        </div>
      </section>
    </Page>
  )
}
