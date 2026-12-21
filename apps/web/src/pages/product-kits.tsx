import { Layers, Plus, ScanBarcode, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import { api, ApiError, newKey, post, put, query, refresh, useGet, type Row } from '../api'
import { big, money, plain, price, qty } from '../format'
import { useMe } from '../session'
import { ask, Badge, Combo, Empty, Field, FormSheet, List, Loading, Num, Page, Pick, Search, Sheet, Text, toast, useFilters, useNarrow, useSame, useSubmit } from '../ui'

type KitItem = {
  product: number
  code: string
  name: string
  spec: string
  unit: string
  qty: string
  trade_price: string
  retail_price: string
  min_price: string
  active: boolean
}

const statusBadge = (r: Row) =>
  !r.active ? <Badge>已停用</Badge> : !r.usable ? <Badge tone="warn">含停用商品</Badge> : <Badge tone="ok">在用</Badge>

export function ProductKits() {
  const { can, own, company } = useMe()
  const small = useNarrow()
  const [params, setParams] = useSearchParams()
  const [f, set, page] = useFilters({ q: '', category: '', active: '1' })

  const manage = can('product.edit') && can('price.edit') && !own && company.warehouses === null
  const saleRead = can('sale.view') && can('sale.edit') && (company.warehouses === null || company.warehouses.length > 0)
  const allowed = manage || saleRead

  const activeParam = manage ? (f.active === '1' ? 'true' : 'false') : 'true'
  const data = useGet(allowed ? '/product-kits' : null, { q: f.q, category: f.category, active: activeParam, page, size: 30 }, { keep: false })
  const groups = useGet(allowed ? '/categories' : null)

  const open = params.get('open')
  const mode = params.get('mode')
  const show = (id: string | null, nextMode?: 'view') =>
    setParams(
      (p) => {
        if (id) p.set('open', id)
        else p.delete('open')
        if (id && nextMode) p.set('mode', nextMode)
        else p.delete('mode')
        return p
      },
      { replace: !id },
    )

  const [toggleStatus, toggling] = useSubmit(async (r: Row) => {
    const next = !r.active
    const ok = await ask({
      title: next ? `启用“${r.name}”吗？` : `停用“${r.name}”吗？`,
      body: next ? '启用后可用于销售开单展开。' : '停用后销售开单将无法选择该套餐。',
      ok: next ? '启用' : '停用',
      danger: !next,
    })
    if (!ok) return
    await post(`/product-kits/${r.id}/status`, { active: next, version: r.version })
    await refresh()
    toast(next ? '已启用' : '已停用')
  })

  const [scanOpen, setScanOpen] = useState(false)

  if (!allowed) {
    return (
      <Page title="商品套餐">
        <Empty text="你没有查看商品套餐的权限" />
      </Page>
    )
  }

  const cats: Row[] = groups.data?.rows ?? []
  const rows: Row[] = data.data?.rows ?? []

  return (
    <Page
      title="商品套餐"
      sub={!manage && <Badge tone="main">只读适用套餐</Badge>}
      actions={
        <>
          <button className="btn" onClick={() => setScanOpen(true)}>
            <ScanBarcode size={16} />
            {small ? '' : '按条码找'}
          </button>
          {manage && (
            <button className="btn main" onClick={() => show('new')}>
              <Plus size={16} />
              新建套餐
            </button>
          )}
        </>
      }
    >
      <div className="split">
        <div className="card cat-list">
          <button className={f.category ? '' : 'on'} onClick={() => set({ category: '' })}>
            全部套餐
          </button>
          {cats.map((c) => (
            <button key={c.id} className={f.category === String(c.id) ? 'on' : ''} onClick={() => set({ category: String(c.id) })}>
              <span className="ell">{c.name}</span>
            </button>
          ))}
        </div>
        <div className="card">
          <div className="filters">
            <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜套餐名称、编号、条码、拼音或子商品" />
            {manage && (
              <div className="chips">
                <button className={`chip ${f.active === '1' ? 'on' : ''}`} onClick={() => set({ active: '1' })}>
                  在用
                </button>
                <button className={`chip ${f.active === '1' ? '' : 'on'}`} onClick={() => set({ active: '0' })}>
                  已停用
                </button>
              </div>
            )}
          </div>
          {data.data && (
            <div className="sums">
              <span>
                共 <b>{data.data.count}</b> 个套餐
              </span>
              {!manage && <span>仅显示启用且子商品均在用的适用套餐</span>}
              {manage && rows.some((r) => r.active && !r.usable) && <span className="bad-text">部分在用套餐含已停用子商品，请核对</span>}
            </div>
          )}
          <List
            data={data}
            onRow={(r) => show(String(r.id), manage ? undefined : 'view')}
            onPage={(n) => set({ page: String(n) })}
            empty={f.q || f.category ? '没有找到商品套餐' : '还没有商品套餐'}
            emptyAction={
              manage &&
              !f.q &&
              !f.category &&
              f.active === '1' && (
                <button className="btn main" onClick={() => show('new')}>
                  新建第一个套餐
                </button>
              )
            }
            columns={[
              {
                title: '套餐',
                show: (r) => (
                  <div className="with-thumb">
                    <span className="thumb">
                      <Layers size={18} />
                    </span>
                    <div>
                      <span className="strong">{r.name}</span>
                      <span className="sub">{[r.code, r.barcode].filter(Boolean).join(' · ')}</span>
                    </div>
                  </div>
                ),
              },
              { title: '分类', show: (r) => r.category_name || <span className="mute">未分类</span> },
              {
                title: '组成',
                show: (r) => (
                  <>
                    <span>{r.brief || '无'}</span>
                    <span className="sub">共 {r.item_count} 种商品</span>
                  </>
                ),
              },
              {
                title: '批发价',
                num: true,
                show: (r) => (
                  <>
                    <span className="strong">{big(r.trade_price).gt(0) ? price(r.trade_price) : '未设'}</span>
                    <span className="sub">原价 {money(r.trade_list_total)}</span>
                  </>
                ),
              },
              {
                title: '零售价',
                num: true,
                show: (r) => (
                  <>
                    <span className="strong">{big(r.retail_price).gt(0) ? price(r.retail_price) : '未设'}</span>
                    <span className="sub">原价 {money(r.retail_list_total)}</span>
                  </>
                ),
              },
              { title: '状态', show: statusBadge },
              {
                title: '操作',
                num: true,
                show: (r) => (
                  <span className="row" style={{ justifyContent: 'flex-end', flexWrap: 'nowrap' }}>
                    {saleRead && r.usable && (
                      <button type="button" className="btn tiny" onClick={() => show(String(r.id), 'view')}>
                        试算
                      </button>
                    )}
                    {manage && (
                      <button type="button" className={`btn tiny ${r.active ? 'warn-line' : ''}`} disabled={toggling} onClick={() => toggleStatus(r)}>
                        {r.active ? '停用' : '启用'}
                      </button>
                    )}
                  </span>
                ),
              },
            ]}
            card={(r) => (
              <div className="with-thumb">
                <span className="thumb">
                  <Layers size={18} />
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="line">
                    <b className="ell">{r.name}</b>
                    <span className="amount">{big(r.trade_price).gt(0) ? price(r.trade_price) : big(r.retail_price).gt(0) ? price(r.retail_price) : '未定价'}</span>
                  </div>
                  <div className="line soft">
                    <small className="ell">{[r.code, r.barcode, r.category_name].filter(Boolean).join(' · ')}</small>
                    {statusBadge(r)}
                  </div>
                  <div className="line soft">
                    <small className="ell">{r.brief}</small>
                    <small className="nw">
                      零 {big(r.retail_price).gt(0) ? price(r.retail_price) : '未设'}
                    </small>
                  </div>
                </div>
              </div>
            )}
          />
        </div>
      </div>

      {open &&
        (manage && mode !== 'view' ? (
          <KitForm key={open} id={open === 'new' ? undefined : Number(open)} category={f.category ? Number(f.category) : undefined} onClose={() => show(null)} />
        ) : (
          open !== 'new' && <KitCard id={Number(open)} canExpand={saleRead} canManage={manage} onEdit={() => show(open)} onClose={() => show(null)} />
        ))}

      {scanOpen && (
        <BarcodeLookup
          onFound={(id) => {
            setScanOpen(false)
            show(String(id), manage ? undefined : 'view')
          }}
          onClose={() => setScanOpen(false)}
        />
      )}
    </Page>
  )
}

function BarcodeLookup({ onFound, onClose }: { onFound: (id: number) => void; onClose: () => void }) {
  const [code, setCode] = useState('')
  const [err, setErr] = useState('')
  const [go, busy] = useSubmit(async () => {
    const clean = code.trim()
    if (!clean) return setErr('请输入或扫描套餐条码')
    setErr('')
    try {
      const kit = await api<Row>('GET', '/product-kits/barcode' + query({ barcode: clean }))
      onFound(kit.id)
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : '查找失败')
    }
  })

  return (
    <Sheet
      title="按条码查找套餐"
      small
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            取消
          </button>
          <button className="btn main" disabled={busy} onClick={() => go()}>
            {busy ? '查找中…' : '查找'}
          </button>
        </>
      }
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          go()
        }}
      >
        <Field label="套餐条码" must>
          <Text value={code} maxLength={40} autoFocus placeholder="扫码枪扫描或输入条码后回车" onChange={setCode} />
        </Field>
        {err && (
          <div className="note-bar bad" role="alert" style={{ borderRadius: 8 }}>
            {err}
          </div>
        )}
      </form>
    </Sheet>
  )
}

function KitCard({ id, canExpand, canManage, onEdit, onClose }: { id: number; canExpand: boolean; canManage: boolean; onEdit: () => void; onClose: () => void }) {
  const { data: kit, error } = useGet<Row>(`/product-kits/${id}`, undefined, { keep: false })
  const small = useNarrow()
  const [tier, setTier] = useState<'trade' | 'retail'>('trade')
  const [sets, setSets] = useState('1')
  const [expanded, setExpanded] = useState<Row | null>(null)
  const [expandErr, setExpandErr] = useState('')

  const [runExpand, busy] = useSubmit(async () => {
    setExpandErr('')
    try {
      const res = await post<Row>(`/product-kits/${id}/expand`, { price_type: tier, sets: sets || '1' })
      setExpanded(res)
    } catch (e) {
      setExpanded(null)
      setExpandErr(e instanceof ApiError ? e.message : '展开失败')
    }
  })

  return (
    <Sheet
      title={kit ? kit.name : '商品套餐'}
      wide
      onClose={onClose}
      foot={
        <>
          {canManage && kit && (
            <button className="btn" onClick={onEdit}>
              编辑套餐
            </button>
          )}
          <span className="push" />
          <button className="btn main" onClick={onClose}>
            关闭
          </button>
        </>
      }
    >
      {error ? (
        <Empty text={error.message} />
      ) : !kit ? (
        <Loading />
      ) : (
        <div className="stack">
          <dl className="facts" style={{ padding: 0 }}>
            <div>
              <dt>套餐编号</dt>
              <dd>{kit.code}</dd>
            </div>
            <div>
              <dt>条码</dt>
              <dd>{kit.barcode || '无'}</dd>
            </div>
            <div>
              <dt>分类</dt>
              <dd>{kit.category_name || '未分类'}</dd>
            </div>
            <div>
              <dt>状态</dt>
              <dd>{statusBadge(kit)}</dd>
            </div>
            <div>
              <dt>批发价</dt>
              <dd className="n">
                {big(kit.trade_price).gt(0) ? price(kit.trade_price) : '未设'}
                <small className="mute">（原价 {money(kit.trade_list_total)}）</small>
              </dd>
            </div>
            <div>
              <dt>零售价</dt>
              <dd className="n">
                {big(kit.retail_price).gt(0) ? price(kit.retail_price) : '未设'}
                <small className="mute">（原价 {money(kit.retail_list_total)}）</small>
              </dd>
            </div>
            {kit.note && (
              <div className="wide">
                <dt>备注</dt>
                <dd>{kit.note}</dd>
              </div>
            )}
          </dl>

          <div>
            <h3 style={{ marginBottom: 8 }}>套餐组成（基本单位）</h3>
            {small ? (
              <div className="card">
                {(kit.items as Row[]).map((x) => (
                  <div className="m-line" key={x.product}>
                    <div className="line">
                      <b>
                        {x.name} {!x.active && <Badge tone="bad">已停用</Badge>}
                      </b>
                      <span className="strong n">
                        {qty(x.qty)} {x.unit}
                      </span>
                    </div>
                    <div className="line soft">
                      <small>{[x.spec, x.code].filter(Boolean).join(' · ') || '—'}</small>
                      <small className="n">
                        批 {price(x.trade_price)} / 零 {price(x.retail_price)} · 库存 {qty(x.stock)}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="table-box card">
                <table className="dense">
                  <thead>
                    <tr>
                      <th>商品</th>
                      <th>基本单位</th>
                      <th className="r">每套数量</th>
                      <th className="r">批发标价</th>
                      <th className="r">零售标价</th>
                      <th className="r">可用库存</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(kit.items as Row[]).map((x) => (
                      <tr key={x.product}>
                        <td>
                          {x.name} {!x.active && <Badge tone="bad">已停用</Badge>}
                          <span className="sub">{[x.spec, x.code].filter(Boolean).join(' · ')}</span>
                        </td>
                        <td>{x.unit}</td>
                        <td className="r strong">{qty(x.qty)}</td>
                        <td className="r">{price(x.trade_price)}</td>
                        <td className="r">{price(x.retail_price)}</td>
                        <td className="r">{qty(x.stock)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {canExpand && kit.usable && (
            <div className="card pad stack">
              <h3>销售开单展开试算</h3>
              <div className="row">
                <Pick
                  aria-label="价格档位"
                  value={tier}
                  onChange={(v) => {
                    setTier(v as 'trade' | 'retail')
                    setExpanded(null)
                    setExpandErr('')
                  }}
                  options={[
                    ['trade', '按批发价'],
                    ['retail', '按零售价'],
                  ]}
                />
                <span style={{ width: 108 }}>
                  <Num
                    places={0}
                    aria-label="套数"
                    placeholder="套数"
                    value={sets}
                    onChange={(v) => {
                      setSets(v)
                      setExpanded(null)
                      setExpandErr('')
                    }}
                  />
                </span>
                <span className="soft">套</span>
                <button type="button" className="btn main" disabled={busy} onClick={() => runExpand()}>
                  {busy ? '计算中…' : '试算展开'}
                </button>
              </div>
              {expandErr && (
                <div className="note-bar bad" role="alert" style={{ borderRadius: 8 }}>
                  {expandErr}
                </div>
              )}
              {expanded && (
                <div className="stack">
                  <div className="sums" style={{ padding: '6px 0', borderBottom: 'none' }}>
                    <span>
                      展开总金额 <b>{money(expanded.total)}</b>
                    </span>
                    <span>
                      原标价合计 <b>{money(expanded.list_total)}</b>
                    </span>
                    <span>
                      共 <b>{expanded.items.length}</b> 条开单明细
                    </span>
                  </div>
                  {small ? (
                    <div className="card">
                      {(expanded.items as Row[]).map((x) => (
                        <div className="m-line" key={x.n}>
                          <div className="line">
                            <b>{x.name}</b>
                            <span className="amount">{money(x.amount)}</span>
                          </div>
                          <div className="line soft">
                            <small>
                              {qty(x.qty)} {x.unit} × {price(x.price)}
                            </small>
                            <small className="ell">{x.note}</small>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="table-box card">
                      <table className="dense">
                        <thead>
                          <tr>
                            <th>商品</th>
                            <th className="r">展开数量</th>
                            <th className="r">分摊单价</th>
                            <th className="r">行金额</th>
                            <th>开单备注</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(expanded.items as Row[]).map((x) => (
                            <tr key={x.n}>
                              <td>
                                {x.name}
                                <span className="sub">{x.spec}</span>
                              </td>
                              <td className="r">
                                {qty(x.qty)} {x.unit}
                              </td>
                              <td className="r">{price(x.price)}</td>
                              <td className="r strong">{money(x.amount)}</td>
                              <td className="soft">{x.note}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Sheet>
  )
}

function KitForm({ id, category, onClose }: { id?: number; category?: number; onClose: () => void }) {
  const { data, error, isFetchedAfterMount } = useGet<Row>(id ? `/product-kits/${id}` : null, undefined, { fresh: true })
  if (id && !(data && isFetchedAfterMount)) {
    return (
      <Sheet title="商品套餐" wide onClose={onClose}>
        {error ? <Empty text={error.message} /> : <Loading />}
      </Sheet>
    )
  }
  return <KitEdit kit={data} category={category} onClose={onClose} />
}

const EMPTY_KIT = { code: '', name: '', barcode: '', category: '', trade_price: '', retail_price: '', note: '' }

function KitEdit({ kit, category, onClose }: { kit?: Row; category?: number; onClose: () => void }) {
  const small = useNarrow()
  const num = (x: unknown) => (big(x as string).gt(0) ? plain(x as string) : '')
  const [f, setF] = useState(
    kit
      ? {
          code: String(kit.code ?? ''),
          name: String(kit.name ?? ''),
          barcode: String(kit.barcode ?? ''),
          category: kit.category ? String(kit.category) : '',
          trade_price: num(kit.trade_price),
          retail_price: num(kit.retail_price),
          note: String(kit.note ?? ''),
        }
      : { ...EMPTY_KIT, category: category ? String(category) : '' },
  )
  const [active, setActive] = useState<boolean>(kit?.active ?? true)
  const [version] = useState<number | undefined>(kit?.version)
  const [items, setItems] = useState<KitItem[]>(
    (kit?.items ?? []).map((x: Row) => ({
      product: x.product,
      code: x.code ?? '',
      name: x.name ?? '',
      spec: x.spec ?? '',
      unit: x.unit ?? '个',
      qty: plain(x.qty),
      trade_price: plain(x.trade_price),
      retail_price: plain(x.retail_price),
      min_price: plain(x.min_price),
      active: !!x.active,
    })),
  )
  const groups = useGet('/categories')
  const same = useSame<Row>()
  const set = (k: keyof typeof f) => (v: string) => setF((o) => ({ ...o, [k]: v }))

  const addProduct = (p: Row) => {
    setItems((prev) => {
      const idx = prev.findIndex((x) => x.product === p.id)
      if (idx >= 0) {
        toast(`“${p.name}”已在组成里，已将数量 +1`)
        return prev.map((x, i) => (i === idx ? { ...x, qty: big(x.qty || 0).plus(1).toString() } : x))
      }
      return [
        ...prev,
        {
          product: p.id,
          code: p.code ?? '',
          name: p.name ?? '',
          spec: p.spec ?? '',
          unit: p.unit ?? '个',
          qty: '1',
          trade_price: plain(p.trade_price),
          retail_price: plain(p.retail_price),
          min_price: plain(p.min_price),
          active: p.active ?? true,
        },
      ]
    })
  }

  const scanProduct = async (code: string) => {
    const res = await api<Row>('GET', '/products' + query({ code, size: 5 }))
    const hit = (res.rows as Row[])[0]
    if (!hit) {
      toast('没有找到对应条码的商品', 'bad')
      return false
    }
    addProduct(hit)
    return true
  }

  const totals = useMemo(() => {
    let trade = big(0)
    let retail = big(0)
    let minSum = big(0)
    for (const x of items) {
      const q = big(x.qty)
      trade = trade.plus(q.times(big(x.trade_price)))
      retail = retail.plus(q.times(big(x.retail_price)))
      minSum = minSum.plus(q.times(big(x.min_price)))
    }
    return { trade, retail, minSum }
  }, [items])

  const catOptions = ((groups.data?.rows ?? []) as Row[]).map((c) => [c.id, c.name] as const)
  const pickerGroups = ((groups.data?.rows ?? []) as Row[]).filter((c) => c.products > 0).map((c) => [c.id, c.name] as const)

  const save = async () => {
    if (!f.name.trim()) throw new Error('请填写套餐名称')
    if (!items.length) throw new Error('请至少添加一个组成商品')
    if (items.some((x) => big(x.qty).lte(0))) throw new Error('每个组成商品的数量都要大于 0')
    if (active && items.some((x) => !x.active)) throw new Error('组成里有已停用的商品，请先移除或停用套餐')

    const payload = {
      code: f.code.trim(),
      name: f.name.trim(),
      barcode: f.barcode.trim(),
      category: f.category ? Number(f.category) : null,
      trade_price: plain(f.trade_price),
      retail_price: plain(f.retail_price),
      note: f.note,
      active,
      items: items.map((x) => ({ product: x.product, qty: plain(x.qty) })),
    }
    if (kit) {
      await put(`/product-kits/${kit.id}`, { ...payload, version })
    } else {
      const body = same([JSON.stringify(payload)], () => ({ ...payload, key: newKey() }))
      await post('/product-kits', body)
    }
    toast('已保存')
  }

  return (
    <FormSheet
      title={kit ? kit.name : '新建商品套餐'}
      wide
      onClose={onClose}
      onSave={save}
      more={
        kit && (
          <label className="check">
            <input type="checkbox" checked={!active} onChange={(e) => setActive(!e.target.checked)} />
            停用
          </label>
        )
      }
    >
      <div className="wide grid three">
        <Field label="套餐名称" must>
          <Text value={f.name} maxLength={100} autoFocus={!kit} onChange={set('name')} />
        </Field>
        <Field label="套餐编号" hint={kit ? undefined : '不填会自动编'}>
          <Text value={f.code} maxLength={40} onChange={set('code')} />
        </Field>
        <Field label="条码" hint="不能与商品条码重复">
          <Text value={f.barcode} maxLength={40} placeholder="可用扫码枪扫" onChange={set('barcode')} onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()} />
        </Field>
        <Field label="分类">
          <Pick value={f.category} empty="未分类" onChange={set('category')} options={catOptions} />
        </Field>
        <Field label="批发价" hint={`原批发合计 ${money(totals.trade.toString())}`}>
          <Num places={4} value={f.trade_price} onChange={set('trade_price')} />
        </Field>
        <Field label="零售价" hint={`原零售合计 ${money(totals.retail.toString())}`}>
          <Num places={4} value={f.retail_price} onChange={set('retail_price')} />
        </Field>
      </div>

      <div className="wide stack">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h3>组成商品（按基本单位）</h3>
          <span className="mute" style={{ fontSize: 12.5 }}>
            共 {items.length} 项{totals.minSum.gt(0) ? ` · 最低价合计 ${money(totals.minSum.toString())}` : ''}
          </span>
        </div>

        <Combo
          text=""
          placeholder="搜索或扫码添加商品（按名称、编号、条码、拼音）"
          title="添加组成商品"
          keep
          groups={small ? pickerGroups : undefined}
          load={(q, { size, group }) => ['/products', { q, category: group || undefined, size }]}
          show={(p) => (
            <div className="opt">
              <span>
                <b>{p.name}</b>
                <small>{[p.spec, p.code, p.unit].filter(Boolean).join(' · ')}</small>
              </span>
              <span className="side-info">
                批 {price(p.trade_price)} / 零 {price(p.retail_price)}
              </span>
            </div>
          )}
          onPick={addProduct}
          onEnter={scanProduct}
        />

        {items.length > 0 &&
          (small ? (
            <div className="card">
              {items.map((x, i) => (
                <div className="m-line" key={x.product}>
                  <div className="line">
                    <b>
                      {x.name} {!x.active && <Badge tone="bad">已停用</Badge>}
                    </b>
                    <button type="button" className="icon-btn" aria-label={`移除 ${x.name}`} onClick={() => setItems(items.filter((_, n) => n !== i))}>
                      <Trash2 size={16} />
                    </button>
                  </div>
                  <div className="line soft">
                    <small>{[x.spec, x.code].filter(Boolean).join(' · ') || '—'}</small>
                    <small className="n">
                      批 {price(x.trade_price)} / 零 {price(x.retail_price)}
                    </small>
                  </div>
                  <div className="row">
                    <span className="soft">每套数量</span>
                    <Num places={6} value={x.qty} onChange={(v) => setItems(items.map((row, n) => (n === i ? { ...row, qty: v } : row)))} />
                    <span>{x.unit}</span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="table-box card">
              <table className="dense">
                <thead>
                  <tr>
                    <th>商品</th>
                    <th>基本单位</th>
                    <th className="r" style={{ width: 130 }}>
                      每套数量
                    </th>
                    <th className="r">批发标价</th>
                    <th className="r">零售标价</th>
                    <th style={{ width: 44 }} />
                  </tr>
                </thead>
                <tbody>
                  {items.map((x, i) => (
                    <tr key={x.product}>
                      <td>
                        {x.name} {!x.active && <Badge tone="bad">已停用</Badge>}
                        <span className="sub">{[x.spec, x.code].filter(Boolean).join(' · ')}</span>
                      </td>
                      <td>{x.unit}</td>
                      <td className="r">
                        <Num places={6} value={x.qty} onChange={(v) => setItems(items.map((row, n) => (n === i ? { ...row, qty: v } : row)))} />
                      </td>
                      <td className="r">{price(x.trade_price)}</td>
                      <td className="r">{price(x.retail_price)}</td>
                      <td>
                        <button type="button" className="icon-btn" aria-label={`移除 ${x.name}`} onClick={() => setItems(items.filter((_, n) => n !== i))}>
                          <Trash2 size={16} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </div>

      <Field label="备注" wide>
        <Text value={f.note} maxLength={500} onChange={set('note')} />
      </Field>
    </FormSheet>
  )
}

export default ProductKits
