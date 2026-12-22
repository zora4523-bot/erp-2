import { useState } from 'react'
import { Link } from 'react-router'
import { client, put, refresh, useGet, type Row } from '../api'
import { useMe } from '../session'
import { Field, Num, Pick, Search, Text, Toggle, toast, useLater, useSubmit } from '../ui'

const SCOPES: Record<string, string> = {
  stores: '门店',
  customers: '客户',
  suppliers: '供应商',
  employees: '职员',
  funds: '资金账户',
  stock: '库存查询仓库',
  transfer: '调拨仓库',
}
type Range = Record<string, number[]>
export function Scopes({ scopes, update }: { scopes: Range; update: (v: Range) => void }) {
  const [kind, select] = useState('')
  const mine = useMe().company.member.scopes ?? {}
  return (
    <div className="group wide stack">
      <h3>数据授权</h3>
      <p className="soft">
        不限表示在授权人可见的范围内全部开放。指定范围但不勾选时，无权访问该类资料。职员范围始终包含本人，查询仓库还受业务仓库限制。
      </p>
      <div className="picks">
        {Object.entries(SCOPES).map(([k, n]) => (
          <button type="button" key={k} aria-pressed={k === kind} onClick={() => select(k === kind ? '' : k)}>
            {n} · {(scopes[k] ?? mine[k])?.length ?? '不限'}
          </button>
        ))}
      </div>
      {kind && (
        <div className="stack">
          <Toggle
            label={'仅指定' + SCOPES[kind]}
            on={!!scopes[kind] || !!mine[kind]}
            disabled={!!mine[kind]}
            onChange={(limited) => {
              const next = { ...scopes }
              if (limited) next[kind] = []
              else delete next[kind]
              update(next)
            }}
          />
          {(scopes[kind] || mine[kind]) && (
            <Grant key={kind} kind={kind} chosen={scopes[kind] ?? mine[kind]} set={(ids) => update({ ...scopes, [kind]: ids })} />
          )}
        </div>
      )}
    </div>
  )
}
function Grant({ kind, chosen, set }: { kind: string; chosen: number[]; set: (ids: number[]) => void }) {
  const [q, search] = useState(''),
    [page, go] = useState(1)
  const { data, error } = useGet('/members/options', { kind, q: useLater(q), page }, { keep: false })
  const ids: number[] = data?.rows.map((v: Row) => v.id) ?? []
  const have = new Set(chosen)
  return (
    <div className="stack">
      <div className="row">
        <Search
          placeholder={'搜索' + SCOPES[kind]}
          value={q}
          onChange={(v) => {
            search(v)
            go(1)
          }}
        />
        <button className="link" type="button" onClick={() => set([...new Set([...chosen, ...ids])])}>
          选本页
        </button>
        <button className="link" type="button" onClick={() => set([])}>
          清空选择
        </button>
      </div>
      {error && <p className="bad">{error.message}</p>}
      <div className="perm-grid">
        {data?.rows.map((x: Row) => (
          <label className="check" key={x.id}>
            <input
              type="checkbox"
              checked={have.has(x.id)}
              onChange={(e) => set(e.target.checked ? [...chosen, x.id] : chosen.filter((r) => r !== x.id))}
            />
            {x.name} · {x.id}
          </label>
        ))}
      </div>
      {data && !ids.length && <p className="soft">暂无匹配资料</p>}
      {(page > 1 || data?.more) && (
        <div className="row">
          <button type="button" disabled={page === 1} className="btn" onClick={() => go(page - 1)}>
            上页
          </button>
          {page}
          <button type="button" disabled={!data?.more} className="btn" onClick={() => go(page + 1)}>
            下页
          </button>
        </div>
      )}
    </div>
  )
}

const flags: [string, string, boolean][] = [
  ['choose_preparer', '制单人可选（需另授指定权限）', false],
  ['smart_entry', '文字智能录单', true],
  ['salespeople', '选择业务员', true],
  ['sale_fill', '销售自动补齐实收', false],
  ['purchase_fill', '进货自动补齐实付', false],
  ['sale_large', '销售默认大单位', false],
  ['purchase_large', '进货默认大单位', false],
  ['above_buy', '售价不得低于进价', false],
  ['gifts', '开单允许赠品', true],
  ['auto_prepaid', '自动抵扣其他预收预付', true],
  ['hide_zero_lots', '隐藏零库存批次', true],
  ['fast_count', '盘点默认快扫', false],
  ['wallet_enabled', '客户储值与抵扣', false],
]
const catalogFlags: [string, string, boolean][] = [
  ['batch_enabled', '启用批次管理', true],
  ['require_expiry', '新批次商品要求到期日', true],
  ['auto_lots', '出库按效期自动选批', true],
  ['serial_enabled', '启用串码管理', true],
  ['secondary_enabled', '启用双库存（副数量）', true],
  ['create_in_doc', '开单时可直接建新品', true],
  ['duplicate_barcode', '允许不同商品条码重复', false],
  ['duplicate_goods', '允许同名同规格同属性商品', true],
  ['duplicate_customer', '允许客户名称重复', false],
]
const review: [string, string][] = [
  ['default', '跟随保存就生效'],
  ['auto', '保存可直接审核'],
  ['manual', '仅有审核权限可生效'],
]
const tax: [string, string][] = [
  ['off', '不计税'],
  ['net', '价格未含税'],
  ['gross', '价格已含税'],
]
const prec = (max: number) => Array.from({ length: max + 1 }, (_, i) => [i, i + ' 位'] as const)

export function Parameters() {
  const { settings, company } = useMe()
  const [draft, set] = useState<Row>({})
  const f: Row = { ...settings, ...draft }
  const field = (k: string) => (v: unknown) => set({ ...draft, [k]: v })
  const [save, busy] = useSubmit(async () => {
    const values = { ...draft }
    for (const key of ['points_rate', 'low_stock', 'sale_rate', 'purchase_rate']) {
      if (values[key] === '') values[key] = '0'
    }
    if (values.chart_days === '') throw new Error('请填写首页统计天数')
    await put('/settings', values)
    await refresh()
    set({})
    toast('经营参数已保存')
  })
  return (
    <section className="card pad stack">
      <div className="row">
        <h2>经营参数</h2>
        <Link to="/numbering">字段与编号</Link>
        <Link to="/devices">打印策略</Link>
      </div>
      <details className="group">
        <summary>企业资料</summary>
        <div className="grid">
          <Field label="公司电话">
            <Text value={f.company_phone ?? ''} maxLength={80} onChange={field('company_phone')} />
          </Field>
          <Field label="主营业务">
            <Text value={f.business ?? ''} maxLength={100} onChange={field('business')} />
          </Field>
          <Field label="公司地址" wide>
            <Text value={f.company_address ?? ''} maxLength={200} onChange={field('company_address')} />
          </Field>
          <button
            className="btn wide"
            onClick={() => set({ ...draft, print_title: company.name, print_phone: f.company_phone ?? '', print_address: f.company_address ?? '' })}
          >
            将当前企业资料带入打印模板
          </button>
        </div>
      </details>
      <details className="group">
        <summary>商品追溯与重名</summary>
        <p className="soft">关闭追溯功能后，新品无法选用，原有商品继续按原方式进出库。填写保质期天数的商品入库必须有有效日期。重码时请先选择商品。</p>
        {catalogFlags.map(([k, n, initial]) => (
          <Toggle key={k} label={n} on={f[k] ?? initial} onChange={field(k)} />
        ))}
      </details>
      <details className="group">
        <summary>开单、库存与会员</summary>
        <div className="grid">
          <Field label="销售单审核">
            <Pick value={f.sale_review ?? 'default'} options={review} onChange={field('sale_review')} />
          </Field>
          <Field label="进货单审核">
            <Pick value={f.purchase_review ?? 'default'} options={review} onChange={field('purchase_review')} />
          </Field>
        </div>
        {flags.map(([k, name, initial]) => (
          <Toggle key={k} label={name} on={f[k] ?? initial} onChange={field(k)} />
        ))}
        <div className="grid">
          <Field label="每元销售额积分" hint="填 0 关闭积分">
            <Num places={4} value={String(f.points_rate ?? 0)} onChange={field('points_rate')} />
          </Field>
          <Field label="默认库存预警数量">
            <Num value={String(f.low_stock ?? 0)} places={8} onChange={field('low_stock')} />
          </Field>
          <Field label="首页趋势天数 · 1–90">
            <Num value={String(f.chart_days ?? 30)} places={0} onChange={field('chart_days')} />
          </Field>
        </div>
      </details>
      <details className="group">
        <summary>税率与精度</summary>
        <div className="grid">
          {['sale', 'purchase'].map((side) => (
            <div key={side} className="stack">
              <Field label={side === 'sale' ? '销售税价' : '进货税价'}>
                <Pick value={f[side + '_tax'] ?? 'off'} options={tax} onChange={field(side + '_tax')} />
              </Field>
              <Field label="税率 %">
                <Num value={String(f[side + '_rate'] ?? 0)} places={4} onChange={field(side + '_rate')} />
              </Field>
            </div>
          ))}
          <Field label="单价小数位" hint="降低精度只影响新录入的价格，原单保留原价">
            <Pick value={f.price_decimals ?? 4} options={prec(8)} onChange={(v) => field('price_decimals')(Number(v))} />
          </Field>
          <Field label="数量小数位" hint="降低前请先核对库存尾数及未完成的订单">
            <Pick value={f.qty_decimals ?? 6} options={prec(8)} onChange={(v) => field('qty_decimals')(Number(v))} />
          </Field>
        </div>
      </details>
      <div className="sum-line">
        <small className="soft">清除本机闲置的查询和图片缓存，保留草稿、登录状态与设备配置</small>
        <button
          className="btn"
          onClick={() => {
            client.removeQueries({ type: 'inactive' })
            void refresh()
            toast('已清除闲置缓存')
          }}
        >
          清除缓存
        </button>
      </div>
      <div className="row">
        <button className="btn main" disabled={busy || !Object.keys(draft).length} onClick={() => save()}>
          保存经营参数
        </button>
        {Object.keys(draft).length > 0 && (
          <button className="link" disabled={busy} onClick={() => set({})}>
            放弃修改
          </button>
        )}
      </div>
    </section>
  )
}
