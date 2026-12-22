import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { ApiError, newKey, post, put, refresh, useGet, type Row } from '../api'
import { big, money, plain } from '../format'
import { useMe } from '../session'
import {
  ask,
  Badge,
  Combo,
  Empty,
  Field,
  List,
  Loading,
  Num,
  Page,
  Pager,
  Pick,
  Range,
  Search,
  Sheet,
  Text,
  toast,
  useFilters,
  useSubmit,
} from '../ui'
import { Items, CashForm } from './cash'
import { Attachments } from './trade-options'

const TYPES: Record<string, string> = {
  match: '核销单',
  recharge: '储值单',
  receive: '收款单',
  pay: '付款单',
  income: '其他收入单',
  expense: '其他支出单',
}
const STATES: Record<string, string> = { draft: '待审核', done: '已审核', void: '已作废' }
type Part = { id: number; no?: string; amount: string; date: string }
type Side = 'cash' | 'doc'
const total = (items: Part[]) => items.reduce((a, p) => a.plus(big(p.amount)), big(0))
const status = (r: Row) => <Badge tone={r.status === 'done' ? 'ok' : undefined}>{STATES[r.status]}</Badge>
const label = (r: Row) => r.party_name || r.object || r.note || r.no

export default function Vouchers() {
  const { today, can, cost } = useMe()
  const [f, set, page] = useFilters({
    type: '',
    status: '',
    q: '',
    since: '',
    until: '',
    open: '',
    new: '',
    employee: '',
    item: '',
    fund: '',
    party: '',
    party_name: '',
    kind: 'customer',
  })
  const staff = useGet('/members'),
    items = useGet('/cash-items', { active: 'false' }),
    funds = useGet('/funds')
  const { open, new: fresh, party_name, kind, ...params } = f,
    data = useGet('/vouchers', { ...params, page, size: 20 })
  const [form, edit] = useState<Row | undefined>(() => (can('cash.edit') && TYPES[fresh] && (fresh !== 'pay' || cost) ? { type: fresh } : undefined))
  const options = Object.entries(TYPES).filter(([t]) => t !== 'pay' || cost)
  const close = () => {
    edit(undefined)
    set({ open: '', new: '' })
  }
  return (
    <Page
      title="收付款、收支和核销凭证"
      actions={
        can('cash.edit') &&
        options
          .filter(([t]) => !['receive', 'pay'].includes(t))
          .map(([type, name]) => (
            <button key={type} className={type === 'match' ? 'btn main' : 'btn'} onClick={() => edit({ type })}>
              开{name}
            </button>
          ))
      }
    >
      <div className="card">
        <div className="filters">
          {can('cash.edit') && (
            <>
              <button className="btn" onClick={() => edit({ type: 'receive' })}>
                开收款单
              </button>
              {cost && (
                <button className="btn" onClick={() => edit({ type: 'pay' })}>
                  开付款单
                </button>
              )}
            </>
          )}
          <Pick
            aria-label="制单人"
            empty="全部制单人"
            value={f.employee}
            options={(staff.data?.rows ?? []).map((r: Row) => [r.account, r.name])}
            onChange={(employee) => set({ employee })}
          />
          {cost && (
            <Pick
              aria-label="单位类型"
              value={kind}
              options={[
                ['customer', '按客户'],
                ['supplier', '按供应商'],
              ]}
              onChange={(kind) => set({ kind, party: '', party_name: '' })}
            />
          )}
          <Combo
            text={party_name}
            placeholder={kind === 'customer' ? '全部客户' : '全部供应商'}
            load={(q, { size }) => ['/parties', { kind, q, size }]}
            show={(r) => r.name}
            onPick={(r) => set({ party: String(r.id), party_name: r.name })}
            onClear={() => set({ party: '', party_name: '' })}
          />
          <Search value={f.q} placeholder="单号、单位、收支对象、备注" onChange={(q) => set({ q })} />
          <Pick aria-label="凭证类型" empty="全部类型" options={options} value={f.type} onChange={(type) => set({ type })} />
          <Pick aria-label="凭证状态" empty="全部状态" options={Object.entries(STATES)} value={f.status} onChange={(status) => set({ status })} />
          <Pick
            aria-label="收支项目"
            empty="全部项目"
            value={f.item}
            options={(items.data?.rows ?? []).map((r: Row) => [r.id, r.name])}
            onChange={(item) => set({ item })}
          />
          <Pick
            aria-label="结算账户"
            empty="全部账户"
            value={f.fund}
            options={(funds.data?.rows ?? []).map((r: Row) => [r.id, r.name])}
            onChange={(fund) => set({ fund })}
          />
          <Range today={today} since={f.since} until={f.until} onChange={(since, until) => set({ since, until })} />
        </div>
        {!!data.data?.by?.length && (
          <div className="sums">
            <span>已审核合计</span>
            {data.data.by.map((row: Row) => (
              <span key={row.type}>
                {TYPES[row.type]} <b>{money(row.amount)}</b>
              </span>
            ))}
          </div>
        )}
        <List
          data={data}
          empty="没有符合条件的凭证"
          onRow={(r) => set({ open: String(r.id) })}
          onPage={(n) => set({ page: String(n) })}
          columns={[
            { title: '日期', show: (r) => r.date },
            { title: '单号', show: (r) => r.no },
            {
              title: '类型',
              show: (r) => (
                <>
                  {TYPES[r.type]}
                  <small className="sub">
                    {r.fund_name} {r.item_name}
                  </small>
                </>
              ),
            },
            { title: '单位或对象', show: (r) => r.party_name || r.object },
            { title: '金额', num: true, show: (r) => money(r.amount) },
            { title: '制单人', show: (r) => r.maker_name },
            { title: '状态', show: status },
            { title: '备注', show: (r) => r.note },
          ]}
          card={(r) => (
            <>
              <div className="line">
                <b className="ell">{label(r)}</b>
                <span className="amount">{money(r.amount)}</span>
              </div>
              <div className="line soft">
                <small>
                  {TYPES[r.type]}　{r.date}
                </small>
                {status(r)}
              </div>
              <small>
                {r.no}　{r.maker_name} {r.fund_name} {r.item_name}
              </small>
            </>
          )}
        />
      </div>
      {form ? (
        ['receive', 'pay'].includes(form.type) ? (
          <CashForm type={form.type} voucher={form} onClose={close} />
        ) : (
          <Editor v={form} onClose={close} />
        )
      ) : (
        open && <Detail id={open} edit={edit} onClose={close} />
      )}
    </Page>
  )
}

function Detail({ id, edit, onClose }: { id: string; edit: (v: Row) => void; onClose: () => void }) {
  const { can, settings } = useMe()
  const { data: v, error } = useGet<Row>('/vouchers/' + id, undefined, { keep: false })
  const [act, busy] = useSubmit(async (action: string, name: string) => {
    if (
      !(await ask({
        title: name + '这张' + TYPES[v!.type] + '？',
        body: v!.no + '　' + money(v!.amount) + ' 元',
        danger: action !== 'approve',
        ok: name,
      }))
    )
      return
    await post('/vouchers/' + id + '/act', { do: action })
    await refresh()
    toast('已' + name)
  })
  if (!v)
    return (
      <Sheet title="查看凭证" onClose={onClose}>
        {error ? <Empty text={error.message} /> : <Loading />}
      </Sheet>
    )
  const draft = v.status === 'draft',
    approve = can('cash.approve'),
    write = can('cash.edit')
  return (
    <Sheet
      title={TYPES[v.type] + ' ' + v.no}
      onClose={onClose}
      foot={
        <>
          {((draft && write) || (v.status === 'done' && approve)) && (
            <button className="btn warn-line" disabled={busy} onClick={() => act('void', '作废')}>
              作废
            </button>
          )}
          <span className="push" />
          {draft && write && (
            <button className="btn" disabled={busy} onClick={() => edit(v)}>
              修改
            </button>
          )}
          {draft && (approve || (settings.auto_approve && write)) && (
            <button className="btn main" disabled={busy} onClick={() => act('approve', '审核')}>
              审核
            </button>
          )}
          {v.status === 'done' && approve && (
            <button className="btn" disabled={busy} onClick={() => act('unapprove', '反审核')}>
              反审核
            </button>
          )}
        </>
      }
    >
      <dl className="facts">
        <div>
          <dt>状态</dt>
          <dd>{status(v)}</dd>
        </div>
        <div>
          <dt>日期</dt>
          <dd>{v.date}</dd>
        </div>
        <div>
          <dt>单位或对象</dt>
          <dd>{[v.party_name, v.object].filter(Boolean).join(' · ') || '—'}</dd>
        </div>
        <div>
          <dt>金额</dt>
          <dd className="amount">{money(v.amount)}</dd>
        </div>
        {v.type === 'recharge' && (
          <>
            <div>
              <dt>赠送</dt>
              <dd>{money(v.entries.bonus)}</dd>
            </div>
            <div>
              <dt>储值合计</dt>
              <dd>{money(big(v.amount).plus(v.entries.bonus).toString())}</dd>
            </div>
          </>
        )}
        {v.item && (
          <div>
            <dt>项目</dt>
            <dd>{v.item_name}</dd>
          </div>
        )}
        {v.fund && (
          <div>
            <dt>账户</dt>
            <dd>{v.fund_name}</dd>
          </div>
        )}
        {v.note && (
          <div className="wide">
            <dt>备注</dt>
            <dd>{v.note}</dd>
          </div>
        )}
        {!!v.attachments.length && (
          <div className="wide">
            <dt>附件</dt>
            <dd>
              <Attachments values={v.attachments} />
            </dd>
          </div>
        )}
      </dl>
      {v.entries?.funds && (
        <section className="stack">
          {v.entries.funds.map((p: Row) => (
            <div className="sum-line" key={p.fund}>
              <span>{p.name}</span>
              <b>{money(p.amount)}</b>
            </div>
          ))}
          <div className="sum-line">
            <span>优惠</span>
            <b>{money(v.entries.discount)}</b>
          </div>
          <div>
            {v.entries.quick && '便捷收付 · '}
            {v.entries.auto ? (v.entries.newest ? '自动核销最新' : '按日期从早到晚核销') : v.entries.allocs.length ? '手动分配' : '存为预收预付'}
          </div>
          {v.entries.allocs.map((p: Row) => (
            <div className="sum-line" key={p.doc}>
              <span>
                {p.no || '同事经手的单'} · {p.type_name}
              </span>
              <b>{money(p.amount)}</b>
            </div>
          ))}
        </section>
      )}
      {v.cash && (
        <Link className="btn" to={'/cash?open=' + v.cash}>
          查看资金单
        </Link>
      )}
      {v.type === 'match' &&
        (['cash', 'doc'] as const).map((side) => (
          <section key={side}>
            <h3>{caption(side, v.kind)}</h3>
            {v.entries[side === 'cash' ? 'credits' : 'bills'].map((p: Row) => (
              <div key={p.id} className="sum-line">
                <span>
                  {side === 'cash' ? (
                    <Link to={'/cash?open=' + p.id}>{p.no}</Link>
                  ) : p.no && p.type !== 'debt' && can(v.kind === 'supplier' ? 'buy.view' : 'sale.view') ? (
                    <Link to={'/doc/' + p.id}>{p.no}</Link>
                  ) : (
                    (p.no ?? '同事经手的单')
                  )}
                  <small className="sub">
                    {p.date}　{p.type_name}
                  </small>
                </span>
                <b>{money(p.amount)}</b>
              </div>
            ))}
          </section>
        ))}
    </Sheet>
  )
}

function caption(side: Side, kind: string) {
  return side === 'cash' ? (kind === 'customer' ? '预收' : '预付') : kind === 'customer' ? '应收' : '应付'
}

function Editor({ v, onClose }: { v: Row; onClose: () => void }) {
  const { cost, can, today, settings } = useMe()
  const match = v.type === 'match',
    recharge = v.type === 'recharge',
    name = TYPES[v.type]
  const go = useNavigate()
  const [key] = useState(newKey)
  const [party, choose] = useState<Row | undefined>(v.party ? { id: v.party, name: v.party_name } : undefined)
  const [kind, changeKind] = useState<string>(v.kind ?? 'customer')
  const [credits, applyCredits] = useState<Part[]>(v.entries?.credits ?? [])
  const [bills, applyBills] = useState<Part[]>(v.entries?.bills ?? [])
  const [manage, setManage] = useState(false)
  const [attachments, attach] = useState<number[]>(v.attachments ?? [])
  const [f, set] = useState({
    bonus: v.entries?.bonus ?? '',
    date: v.date ?? today,
    object: v.object ?? '',
    note: v.note ?? '',
    fund: String(v.fund ?? ''),
    item: String(v.item ?? ''),
    amount: v.amount ?? '',
  })
  const funds: Row[] = (useGet(match ? null : '/funds').data?.rows ?? []).filter((r: Row) => r.active)
  const items: Row[] = (useGet(match || recharge ? null : '/cash-items').data?.rows ?? []).filter((r: Row) => r.kind === v.type && r.active)
  const reset = async (r?: Row, next = kind) => {
    if (party?.id === r?.id && next === kind) return
    if (credits.length + bills.length && !(await ask({ title: '清空已选单据？', body: '切换单位后需重新选择两侧单据并分配金额。', ok: '确认切换' })))
      return
    changeKind(next)
    choose(r)
    applyCredits([])
    applyBills([])
  }
  const wallet = useGet(recharge && party ? '/wallet/' + party.id : null, { size: 1 }, { keep: false })
  const [uploading, uploadingNow] = useState(false)
  const [save, saving] = useSubmit(async (approve: boolean) => {
    if (uploading) return toast('请等附件上传完成再保存', 'bad')
    if (recharge && !party) return toast('请选择已建档的客户', 'bad')
    if (!match && (!f.fund || !big(f.amount).gt(0))) return toast('请选择账户并填写正数金额', 'bad')
    const a = total(credits),
      b = total(bills)
    if (match && (!party || !credits.length || !bills.length || [...credits, ...bills].some((p) => big(p.amount).lte(0))))
      return toast('请选两侧单据，并填写大于零的核销额', 'bad')
    const adjust = match && !a.eq(b)
    if (
      adjust &&
      !(await ask({
        title: '两边金额不等',
        body: `${caption('cash', kind)} ${money(a.toString())} 元，${caption('doc', kind)} ${money(b.toString())} 元。按勾选顺序核销 ${money((a.lt(b) ? a : b).toString())} 元，超过部分留待下次使用。`,
        ok: '调整并保存',
      }))
    )
      return
    const body = {
      ...f,
      bonus: plain(f.bonus),
      party: party?.id,
      amount: match ? '0' : plain(f.amount),
      fund: Number(f.fund) || null,
      item: Number(f.item) || null,
      type: v.type,
      key,
      version: v.version,
      attachments,
      approve,
      adjust,
      credits: credits.map((p) => ({ cash: p.id, amount: plain(p.amount) })),
      bills: bills.map((p) => ({ doc: p.id, amount: plain(p.amount) })),
    }
    try {
      const result = v.id ? await put('/vouchers/' + v.id, body) : await post('/vouchers', body)
      await refresh()
      toast(result.no + (result.repeated ? ' 已保存，请核对原凭证' : approve ? ' 已审核' : ' 已保存'))
      onClose()
    } catch (e) {
      if (!(e instanceof ApiError) || e.body.code !== 'repeated') throw e
      await refresh()
      toast(e.message, 'bad')
      onClose()
      go('/vouchers?open=' + e.body.id)
    }
  })
  const busy = saving || uploading
  const leave = async () => !busy && (await ask({ title: '放弃编辑这张' + name + '？', danger: true, ok: '放弃' })) && onClose()
  return (
    <Sheet
      title={(v.id ? '编辑' : '开') + name}
      onClose={leave}
      wide={match}
      foot={
        <>
          <button className="btn" disabled={busy} onClick={() => save(false)}>
            存草稿
          </button>
          {(can('cash.approve') || settings.auto_approve) && (
            <button className="btn main" disabled={busy} onClick={() => save(true)}>
              保存并审核
            </button>
          )}
        </>
      }
    >
      <div className="grid">
        <Field label="业务日期">
          <Text type="date" value={f.date} max={today} onChange={(date) => set({ ...f, date })} />
        </Field>
        {!recharge && (
          <Field label="往来类型">
            <Pick
              value={kind}
              options={
                cost
                  ? [
                      ['customer', '客户'],
                      ['supplier', '供应商'],
                    ]
                  : [['customer', '客户']]
              }
              onChange={(k) => reset(undefined, k)}
            />
          </Field>
        )}
        <Field label={kind === 'customer' ? '客户' : '供应商'} must={match || recharge} wide={match}>
          <Combo
            text={party?.name ?? ''}
            placeholder={kind === 'customer' ? '选择客户' : '选择供应商'}
            onClear={() => reset()}
            load={(q, { size }) => ['/parties', { kind, q, size }]}
            show={(r) => r.name}
            onPick={(r) => reset(r)}
          />
          {!match && !!party && (
            <button className="link" onClick={() => reset()}>
              清空单位
            </button>
          )}
        </Field>
        {match ? (
          party && (
            <>
              <Selection key={'cash' + party.id} side="cash" kind={kind} party={party.id} parts={credits} set={applyCredits} />
              <Selection key={'doc' + party.id} side="doc" kind={kind} party={party.id} parts={bills} set={applyBills} />
            </>
          )
        ) : (
          <>
            {!recharge && (
              <Field label="收支对象">
                <Text value={f.object} maxLength={100} placeholder="如经办单位或个人" onChange={(object) => set({ ...f, object })} />
              </Field>
            )}
            <Field label="账户" must>
              <Pick empty="请选择账户" value={f.fund} options={funds.map((r) => [r.id, r.name])} onChange={(fund) => set({ ...f, fund })} />
            </Field>
            <Field label={recharge ? '实收金额' : '金额'} must>
              <Num value={f.amount} placeholder="0.00" onChange={(amount) => set({ ...f, amount })} />
            </Field>
            {recharge ? (
              <>
                <Field label="赠送金额">
                  <Num value={f.bonus} onChange={(bonus) => set({ ...f, bonus })} />
                </Field>
                <p className="wide">
                  储值增加 <b>{money(big(f.amount).plus(big(f.bonus)).toString())}</b>
                  {wallet.data && '　当前余额 ' + money(wallet.data.balance)}
                </p>
              </>
            ) : (
              <Field label="收支项目" must wide>
                <div className="row">
                  <Pick value={f.item} empty="请选择收支项目" options={items.map((r) => [r.id, r.name])} onChange={(item) => set({ ...f, item })} />
                  <button className="link" onClick={() => setManage(true)}>
                    管理项目
                  </button>
                </div>
              </Field>
            )}
          </>
        )}
        <Field label="备注" wide>
          <Text value={f.note} maxLength={500} onChange={(note) => set({ ...f, note })} />
        </Field>
        <Attachments onBusy={uploadingNow} disabled={saving} purpose="cash" values={attachments} set={attach} />
        {manage && <Items onClose={() => setManage(false)} />}
      </div>
    </Sheet>
  )
}

function Selection({ side, party, kind, parts, set }: { side: Side; party: number; kind: string; parts: Part[]; set: (p: Part[]) => void }) {
  const [page, go] = useState(1),
    [q, filter] = useState(''),
    size = 8,
    cash = side === 'cash'
  const type = kind === 'customer' ? 'receive,pre_in' : 'pay,pre_out'
  const { data, error } = useGet(cash ? '/cash' : '/parties/' + party, cash ? { type, party, spare: true, q, page, size } : undefined, {
    keep: false,
    fresh: true,
  })
  const docs = (data?.open ?? []).filter((d: Row) => d.owe === 1 && [d.no, d.date, d.type_name].join(' ').toLowerCase().includes(q.toLowerCase()))
  const rows: Row[] = cash ? (data?.rows ?? []) : docs.slice((page - 1) * size, page * size)
  const name = caption(side, kind)
  return (
    <div className="wide">
      <div className="line">
        <h3>
          {name}单据 · 已选 {parts.length}
        </h3>
        <b className="amount">{money(total(parts).toString())}</b>
      </div>
      {!cash && data && (
        <small className="mute">
          可用{caption('cash', kind)} {money(data.spare)} 元
        </small>
      )}
      {parts.map((p, i) => (
        <div className="sum-line" key={p.id}>
          <span>
            {i + 1}. {p.no ?? p.date}
          </span>
          <div className="row">
            <Num
              value={p.amount}
              aria-label={name + '核销额 ' + (i + 1)}
              style={{ width: 100 }}
              onChange={(amount) => set(parts.map((r) => (r.id === p.id ? { ...p, amount } : r)))}
            />
            <button className="link" onClick={() => set(parts.filter((x) => x.id !== p.id))}>
              移除
            </button>
          </div>
        </div>
      ))}
      <Search
        value={q}
        onChange={(s) => {
          filter(s)
          go(1)
        }}
        placeholder={'查找' + name + '单号'}
      />
      {error ? (
        <Empty text={error.message} />
      ) : !data ? (
        <Loading />
      ) : !rows.length ? (
        <p className="mute">没有未结的{name}单据</p>
      ) : (
        rows.map((r) => {
          const value = cash ? big(r.amount).plus(r.discount).minus(r.used).toString() : plain(r.open)
          return (
            <div className="sum-line" key={r.id}>
              <span>
                {r.no ?? '同事经手的单'}
                <small className="sub">
                  {r.date}　{r.type_name}
                </small>
              </span>
              <button
                className="btn tiny"
                disabled={parts.some((x) => x.id === r.id) || parts.length >= 200}
                onClick={() => set([...parts, { id: r.id, no: r.no, date: r.date, amount: value }])}
              >
                选入 {money(value)}
              </button>
            </div>
          )
        })
      )}
      <Pager page={page} count={cash ? (data?.count ?? 0) : docs.length} size={size} onPage={go} />
    </div>
  )
}
