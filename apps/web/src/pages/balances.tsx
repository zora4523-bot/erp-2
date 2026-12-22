import { Link } from 'react-router'
import { query, useGet, type Row } from '../api'
import { useOptions } from '../directory'
import { big, money } from '../format'
import { useMe } from '../session'
import { List, Page, Pick, Range, Search, useFilters } from '../ui'

export default function Balances() {
  const { today, cost } = useMe()
  const [f, set, page] = useFilters({ kind: 'customer', q: '', group: '', state: 'owed', since: today.slice(0, 8) + '01', until: today })
  const customer = f.kind === 'customer',
    groups = useOptions()(f.kind)
  const dates = { since: f.since || '2000-01-01', until: f.until || today }
  const data = useGet('/balances', { ...f, ...dates, page }, { keep: false }),
    result = data.data
  const metrics = [
    ['opening', '期初'],
    ['initial', '本期建账'],
    ['increase', customer ? '销售' : '进货'],
    ['returned', '退货'],
    ['paid', customer ? '实收净额' : '实付净额'],
    ['discount', '优惠'],
    ['redeem', '储值抵扣'],
    ['allocated', '仅本单核销额'],
    ['balance', customer ? '期末应收' : '期末应付'],
  ].filter(([key]) => (key !== 'redeem' || customer) && (key !== 'allocated' || result?.scoped))
  const to = (r: Row) => '/party/' + r.id + query(dates)
  return (
    <Page title="应收与应付">
      <section className="card">
        <div className="filters">
          <div className="picks">
            <button aria-pressed={customer} onClick={() => set({ kind: 'customer', q: '', group: '' })}>
              客户应收
            </button>
            {cost && (
              <button aria-pressed={!customer} onClick={() => set({ kind: 'supplier', q: '', group: '' })}>
                供应商应付
              </button>
            )}
          </div>
          <Range since={f.since} until={f.until} today={today} onChange={(since, until) => set({ since, until })} />
          <Search placeholder="往来单位、电话或联系人" value={f.q} onChange={(q) => set({ q })} />
          <Pick
            value={f.group}
            empty="全部分类"
            aria-label="分类"
            options={groups.map((r) => [r.name, r.name])}
            onChange={(group) => set({ group })}
          />
          <Pick
            value={f.state}
            aria-label="期末"
            options={[
              ['owed', '有欠款'],
              ['advance', customer ? '有预收' : '有预付'],
              ['', '全部往来'],
            ]}
            onChange={(state) => set({ state })}
          />
        </div>
        {result && (
          <>
            {result.scoped && <p className="soft card-row">仅汇总授权范围内的往来记录。</p>}
            <div className="sums">
              <span>
                共 <b>{result.count}</b> 家
              </span>
              {metrics.map(([key, label]) => (
                <span key={key}>
                  {label} <b>{money(result.summary[key])}</b>
                </span>
              ))}
            </div>
          </>
        )}
        <List
          data={data}
          to={to}
          onPage={(page) => set({ page: String(page) })}
          empty="该期间没有符合条件的往来"
          columns={[
            {
              title: customer ? '客户' : '供应商',
              show: (r) => (
                <Link to={to(r)}>
                  {r.name}
                  <small className="sub">{r.category}</small>
                </Link>
              ),
            },
            ...metrics.map(([key, title]) => ({ title, num: true, show: (r: Row) => money(r[key]) })),
          ]}
          card={(r) => (
            <>
              <div className="line">
                <b className="ell">{r.name}</b>
                <b className="amount">{money(r.balance)}</b>
              </div>
              <div className="row soft">
                {metrics.slice(0, -1).map(
                  ([key, title]) =>
                    !big(r[key]).eq(0) && (
                      <span key={key}>
                        {title} {money(r[key])}
                      </span>
                    ),
                )}
              </div>
            </>
          )}
        />
      </section>
    </Page>
  )
}
