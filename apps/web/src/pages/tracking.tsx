import { useLocation } from 'react-router'
import { useGet, type Row } from '../api'
import { qty, time } from '../format'
import { KINDS } from '../kinds'
import { Scan } from '../mobile'
import { useBarcode } from '../peripherals'
import { useMe } from '../session'
import { Badge, Combo, List, Num, Page, Pick, Search, Text, useFilters, type Column } from '../ui'

const status: Record<string, string> = { in: '在库', sold: '已销售', out: '已出库' }
const serialState = (r: Row) => <Badge tone={r.state === 'in' ? 'ok' : 'mute'}>{status[r.state] ?? '已撤销'}</Badge>
const life = (r: Row) =>
  r.days == null ? (
    <span className="soft">无到期日</span>
  ) : (
    <Badge tone={r.days < 0 ? 'bad' : r.days <= 30 ? 'warn' : 'ok'}>
      {r.days < 0 ? '过期 ' + Math.abs(r.days) + ' 天' : !r.days ? '今天到期' : '剩 ' + r.days + ' 天'}
    </Badge>
  )

export default function Tracking() {
  const serial = useLocation().pathname.endsWith('serials')
  return <Query key={String(serial)} serial={serial} />
}
function Query({ serial }: { serial: boolean }) {
  const { settings } = useMe()
  const [f, set, page] = useFilters({
    q: '',
    product: '',
    name: '',
    warehouse: '',
    min_days: '',
    max_days: '',
    aux: 'yes',
    state: serial ? '' : 'soon',
    days: '30',
    include_zero: settings.hide_zero_lots === false ? 'true' : 'false',
    attribute: '',
    history: 'false',
  })
  const homes = useGet('/warehouses', { purpose: 'stock' })
  const { name, days, include_zero, attribute, history, aux, min_days, max_days, ...base } = f
  const data = useGet(serial ? '/stock/serials' : '/stock/expiring', {
    ...base,
    page,
    ...(serial
      ? { history }
      : {
          days: Math.min(36500, Number(days) || 0),
          include_zero,
          attribute,
          min_days: min_days === '-' ? '' : min_days,
          max_days: max_days === '-' ? '' : max_days,
        }),
  })
  useBarcode((q) => set({ q }))
  const columns: Column[] = [
    {
      title: '商品',
      show: (r) => (
        <>
          {r.name}
          <small className="sub">
            {r.spec} {Object.values(r.attributes ?? {}).join(' ')}
          </small>
        </>
      ),
    },
    { title: '仓库', show: (r) => r.warehouse_name },
    { title: '批号', show: (r) => r.batch },
    { title: '串码', show: (r) => r.code, hide: !serial },
    { title: '状态', show: serial ? serialState : life },
    { title: '时间', show: (r) => time(r.at), hide: !serial },
    {
      title: '单据',
      show: (r) => (
        <>
          {r.type && r.undo && '撤销'}
          {KINDS[r.type]?.name} {r.no}
        </>
      ),
      hide: !serial,
    },
    { title: '生产日期', show: (r) => r.made, hide: serial },
    { title: '到期日', show: (r) => r.expires, hide: serial },
    { title: '副数量', num: true, show: (r) => r.secondary_unit && qty(r.secondary) + r.secondary_unit, hide: serial || aux !== 'yes' },
    { title: '库存', num: true, show: (r) => qty(r.qty) + r.unit, hide: serial },
  ]
  return (
    <Page back title={serial ? '串码跟踪' : '批次与效期'}>
      <section className="card">
        <div className="filters">
          <Search placeholder={serial ? '商品、编号或串码' : '商品、编号或批号'} value={f.q} onChange={(q) => set({ q })} />
          <Scan onCode={(q) => set({ q })} />
          <Combo
            text={name || (f.product ? '商品 #' + f.product : '')}
            placeholder="全部商品"
            load={(q, { size }) => ['/products', { q, size }]}
            show={(r) => r.name + ' ' + r.spec}
            onPick={(r) => set({ product: String(r.id), name: r.name })}
            onClear={() => set({ product: '', name: '' })}
          />
          <Pick
            empty="全部仓库"
            aria-label="仓库"
            value={f.warehouse}
            options={(homes.data?.rows ?? []).map((r: Row) => [r.id, r.name])}
            onChange={(warehouse) => set({ warehouse })}
          />
          {serial ? (
            <>
              <Pick aria-label="流转状态" value={f.state} empty="全部状态" options={Object.entries(status)} onChange={(state) => set({ state })} />
              <label className="check">
                <input type="checkbox" checked={history === 'true'} onChange={(e) => set({ history: String(e.target.checked) })} />
                显示历史流转
              </label>
            </>
          ) : (
            <>
              <Pick
                aria-label="效期"
                value={f.state}
                options={[
                  ['soon', '临期和过期'],
                  ['expired', '仅过期'],
                  ['near', '仅临期'],
                  ['valid', '有效期内'],
                  ['all', '全部批次'],
                ]}
                onChange={(state) => set({ state })}
              />
              {['soon', 'near'].includes(f.state) && (
                <label className="row">
                  临期 <Num style={{ width: 72 }} aria-label="临期天数" places={0} value={days} onChange={(days) => set({ days })} /> 天内
                </label>
              )}
              <label className="row">
                剩余天数
                <Num
                  aria-label="最少剩余天数"
                  style={{ width: 82 }}
                  minus
                  places={0}
                  value={min_days}
                  placeholder="不限"
                  onChange={(v) => set({ min_days: v })}
                />{' '}
                至
                <Num
                  aria-label="最多剩余天数"
                  style={{ width: 82 }}
                  minus
                  places={0}
                  value={max_days}
                  placeholder="不限"
                  onChange={(v) => set({ max_days: v })}
                />
              </label>
              <label className="check">
                <input type="checkbox" checked={aux === 'yes'} onChange={(e) => set({ aux: e.target.checked ? 'yes' : 'no' })} />
                显示副数量
              </label>
              <Text style={{ width: 110 }} placeholder="商品属性" value={attribute} onChange={(attribute) => set({ attribute })} />
              <label className="check">
                <input type="checkbox" checked={include_zero === 'true'} onChange={(e) => set({ include_zero: String(e.target.checked) })} />
                显示零库存
              </label>
            </>
          )}
        </div>
        <List
          data={data}
          onPage={(n) => set({ page: String(n) })}
          columns={columns}
          empty={serial ? '没有匹配的串码' : '没有匹配的批次'}
          to={(r) =>
            serial
              ? r.doc
                ? '/doc/' + r.doc
                : null
              : `/stock/moves?product=${r.product}&name=${encodeURIComponent(r.name)}&warehouse=${r.warehouse}`
          }
          card={(r) => (
            <>
              <div className="line">
                <b>
                  {r.name} {r.spec}
                </b>
                {serial ? serialState(r) : life(r)}
              </div>
              <div className="row wrap">
                {serial && <b>{r.code}</b>} {r.batch && '批号 ' + r.batch} · {r.warehouse_name}
              </div>
              {serial ? (
                <p className="soft">
                  {time(r.at)}{r.type && ' · '}{r.type && r.undo && '撤销'}
                  {KINDS[r.type]?.name} {r.no}
                </p>
              ) : (
                <div className="line soft">
                  <span>{r.expires ? (r.made ? r.made + ' 至 ' : '到期 ') + r.expires : r.made || '仅批号'}</span>
                  <b>
                    {qty(r.qty)}
                    {r.unit}
                    {r.secondary_unit && aux === 'yes' && ' · ' + qty(r.secondary) + r.secondary_unit}
                  </b>
                </div>
              )}
            </>
          )}
        />
      </section>
    </Page>
  )
}
