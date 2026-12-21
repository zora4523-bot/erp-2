import { Pencil, Percent, Plus, Tag, Trash2, UserPlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, post, put, refresh, useGet, type Row } from '../api'
import { big, half, plain, price as showPrice, qty as showQty } from '../format'
import { useMe } from '../session'
import { Badge, Combo, Empty, Field, FormSheet, List, Loading, Num, Page, Pick, Search, Text, toast, useFilters, useNarrow, useSubmit } from '../ui'
import { TierBulkDiscountSheet, type BulkPickedProduct } from './customer-prices-bulk'

const MODE_LABEL: Record<string, string> = { price: '单价', discounted: '折后单价' }
const SOURCE_LABEL: Record<string, [string, string]> = {
  tier: ['等级价', 'main'],
  last: ['上次成交价', 'ok'],
  default: ['默认价', ''],
  none: ['未定价', 'warn'],
}

export default function CustomerPrices() {
  const { can, own, company } = useMe()
  const hasWh = company.warehouses === null || company.warehouses.length > 0
  const canManage = can('customer.edit') && can('price.edit') && !own && company.warehouses === null
  const canLookup = (can('sale.edit') || can('sale.view') || can('customer.edit')) && hasWh

  if (!canManage && !canLookup) {
    return (
      <Page title="客户等级定价">
        <Empty text="你没有查看或维护客户等级定价的权限" />
      </Page>
    )
  }
  if (!canManage) {
    return (
      <Page title="客户适用价查询">
        <ApplicableLookup />
      </Page>
    )
  }
  return <ManagePrices />
}

function ManagePrices() {
  const small = useNarrow()
  const [f, set, page] = useFilters({ tab: 'items', tier: '', q: '', category: '', only: '', scope: 'tier' })
  const tiersQ = useGet('/customer-prices/tiers', undefined, { keep: false })
  const catsQ = useGet('/categories', undefined, { keep: false })
  const [tierForm, setTierForm] = useState<Row | 'new' | null>(null)
  const [itemForm, setItemForm] = useState<Row | null>(null)
  const [assignOpen, setAssignOpen] = useState(false)
  const [bulkOpen, setBulkOpen] = useState(false)
  const [picked, setPicked] = useState<Record<number, BulkPickedProduct>>({})

  const tiers: Row[] = tiersQ.data?.rows ?? []
  const selectedId = f.tier && tiers.some((t) => String(t.id) === f.tier) ? Number(f.tier) : (tiers[0]?.id ?? null)
  const selectedTier = tiers.find((t) => t.id === selectedId) ?? null

  useEffect(() => {
    setPicked({})
    setBulkOpen(false)
  }, [selectedId])

  const pickedList = Object.values(picked)
  const pickedCount = pickedList.length

  const itemsQ = useGet(
    f.tab === 'items' && selectedId ? '/customer-prices/items' : null,
    { tier: selectedId, q: f.q, category: f.category || undefined, configured: f.only === '1' ? 'true' : undefined, page, size: 30 },
    { keep: false },
  )
  const customersQ = useGet(
    f.tab === 'customers' && selectedId ? '/customer-prices/customers' : null,
    {
      tier: f.scope === 'tier' ? selectedId : undefined,
      assigned: f.scope === 'none' ? 'no' : undefined,
      q: f.q,
      page,
      size: 30,
    },
    { keep: false },
  )

  const [assignOne, assigning] = useSubmit(async (partyId: number, tierId: number | null, label: string) => {
    await put(`/customer-prices/customers/${partyId}`, { tier: tierId })
    toast(label)
    await refresh()
  })

  const [clearItem, clearing] = useSubmit(async (tierId: number, productId: number, name: string) => {
    await api('DELETE', `/customer-prices/tiers/${tierId}/items/${productId}`)
    toast(`已清除“${name}”的等级价`)
    await refresh()
  })

  const pageRows: Row[] = itemsQ.data?.rows ?? []
  const allPagePicked = pageRows.length > 0 && pageRows.every((r) => Boolean(picked[r.product]))

  const togglePick = (r: Row) => {
    setPicked((old) => {
      if (old[r.product]) {
        const next = { ...old }
        delete next[r.product]
        return next
      }
      if (Object.keys(old).length >= 200) {
        toast('一次最多选择 200 个商品', 'bad')
        return old
      }
      return { ...old, [r.product]: { product: r.product, name: r.name, spec: r.spec, code: r.code, unit: r.unit } }
    })
  }

  const togglePagePick = () => {
    setPicked((old) => {
      const next = { ...old }
      if (allPagePicked) {
        for (const r of pageRows) delete next[r.product]
        return next
      }
      let limited = false
      for (const r of pageRows) {
        if (next[r.product]) continue
        if (Object.keys(next).length >= 200) {
          limited = true
          break
        }
        next[r.product] = { product: r.product, name: r.name, spec: r.spec, code: r.code, unit: r.unit }
      }
      if (limited) toast('一次最多选择 200 个商品，已选满上限', 'bad')
      return next
    })
  }

  if (tiersQ.error) {
    return (
      <Page title="客户等级定价">
        <Empty text={tiersQ.error.message}>
          <button className="btn" onClick={() => tiersQ.refetch()}>重试</button>
        </Empty>
      </Page>
    )
  }

  return (
    <Page
      title="客户等级定价"
      actions={
        <>
          {selectedTier && (
            <button className="btn" onClick={() => setTierForm(selectedTier)}>
              <Pencil size={15} />{small ? '等级' : '修改当前等级'}
            </button>
          )}
          <button className="btn main" onClick={() => setTierForm('new')}>
            <Plus size={16} />新建等级
          </button>
        </>
      }
    >
      {!tiersQ.data ? (
        <Loading />
      ) : !tiers.length ? (
        <div className="card">
          <Empty text="还没有客户定价等级，先建一个命名等级（如金牌客户、渠道价）">
            <button className="btn main" onClick={() => setTierForm('new')}>
              <Plus size={16} />新建第一个等级
            </button>
          </Empty>
        </div>
      ) : (
        <div className="split">
          <div className="card cat-list">
            {tiers.map((t) => (
              <button key={t.id} className={t.id === selectedId ? 'on' : ''} onClick={() => set({ tier: String(t.id), page: '' })}>
                <span className="ell">{t.name}{!t.active && '（停用）'}</span>
                <small>{t.customers}/{t.items}</small>
              </button>
            ))}
            <button className="new link" onClick={() => setTierForm('new')}>＋ 新建等级</button>
          </div>

          <div className="stack" style={{ minWidth: 0 }}>
            <div className="card">
              <div className="filters">
                <div className="chips">
                  <button className={`chip ${f.tab === 'items' ? 'on' : ''}`} onClick={() => set({ tab: 'items', q: '', page: '' })}>等级价格表</button>
                  <button className={`chip ${f.tab === 'customers' ? 'on' : ''}`} onClick={() => set({ tab: 'customers', q: '', page: '' })}>客户分配</button>
                  <button className={`chip ${f.tab === 'lookup' ? 'on' : ''}`} onClick={() => set({ tab: 'lookup', q: '', page: '' })}>适用价试算</button>
                </div>
                <span className="push" />
                {selectedTier && (
                  <span className="row" style={{ gap: 6 }}>
                    <Badge tone={selectedTier.active ? 'ok' : ''}>{selectedTier.active ? '启用中' : '已停用（自动回退默认价）'}</Badge>
                    {f.tab === 'items' && (
                      <button
                        className="btn tiny main"
                        disabled={!selectedTier.active}
                        title={selectedTier.active ? '按基本单位零售价或批发价百分比批量更新选中商品' : '已停用等级不能按比例更新折扣'}
                        onClick={() => setBulkOpen(true)}
                      >
                        <Percent size={14} />{small ? '按比例更新' : '按比例更新折扣'}{pickedCount > 0 ? ` (${pickedCount})` : ''}
                      </button>
                    )}
                    {f.tab === 'customers' && selectedTier.active && (
                      <button className="btn tiny main" onClick={() => setAssignOpen(true)}>
                        <UserPlus size={14} />分配客户
                      </button>
                    )}
                  </span>
                )}
              </div>

              {f.tab === 'items' && selectedTier && (
                <>
                  <div className="filters">
                    <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜商品名称、编号、条码、拼音" />
                    <Pick
                      aria-label="分类"
                      value={f.category}
                      empty="全部分类"
                      onChange={(category) => set({ category })}
                      options={((catsQ.data?.rows ?? []) as Row[]).map((c) => [String(c.id), c.name])}
                    />
                    <div className="chips">
                      <button className={`chip ${f.only !== '1' ? 'on' : ''}`} onClick={() => set({ only: '' })}>全部商品</button>
                      <button className={`chip ${f.only === '1' ? 'on' : ''}`} onClick={() => set({ only: '1' })}>仅看已定价</button>
                    </div>
                  </div>
                  {itemsQ.data && (
                    <div className="sums" style={{ alignItems: 'center' }}>
                      <span>当前等级 <b>{selectedTier.name}</b></span>
                      <span>共 <b>{itemsQ.data.count}</b> 种商品</span>
                      <span>已定价 <b>{itemsQ.data.configured_count}</b> 种</span>
                      {selectedTier.note && <span className="mute">{selectedTier.note}</span>}
                      <span className="push" />
                      {pageRows.length > 0 && (
                        <button type="button" className="btn tiny" onClick={togglePagePick}>
                          {allPagePicked ? '取消本页' : '全选本页'}
                        </button>
                      )}
                      {pickedCount > 0 && (
                        <>
                          <span>已选 <b>{pickedCount}</b> 项</span>
                          <button type="button" className="btn tiny" onClick={() => setPicked({})}>清空选择</button>
                        </>
                      )}
                    </div>
                  )}
                  <List
                    data={itemsQ}
                    onRow={(r) => setItemForm(r)}
                    onPage={(n) => set({ page: String(n) })}
                    empty={f.q || f.category || f.only ? '没有找到符合条件的商品' : '还没有商品'}
                    columns={[
                      {
                        title: '选',
                        width: 44,
                        show: (r) => (
                          <label className="check" style={{ minHeight: 24, justifyContent: 'center' }} onClick={(e) => e.stopPropagation()}>
                            <input
                              type="checkbox"
                              aria-label={`选择 ${r.name}`}
                              checked={Boolean(picked[r.product])}
                              onChange={() => togglePick(r)}
                            />
                          </label>
                        ),
                      },
                      {
                        title: '商品',
                        show: (r) => (
                          <>
                            {r.name}
                            <span className="sub">{[r.spec, r.code, r.category_name].filter(Boolean).join(' · ')}</span>
                          </>
                        ),
                      },
                      {
                        title: '标准价 / 最低价',
                        num: true,
                        show: (r) => (
                          <>
                            <span>批 {showPrice(r.trade_price)} / 零 {showPrice(r.retail_price)}</span>
                            <span className="sub">{big(r.min_price).gt(0) ? `最低 ${showPrice(r.min_price)}/${r.unit}` : '无最低价'}</span>
                          </>
                        ),
                      },
                      {
                        title: '等级指定价（基本单位）',
                        num: true,
                        show: (r) =>
                          r.price ? (
                            <>
                              <span className={`strong ${r.below_min ? 'bad-text' : ''}`}>{showPrice(r.price)}/{r.unit}</span>
                              <span className="sub">
                                <Badge tone={r.mode === 'discounted' ? 'main' : ''}>{MODE_LABEL[r.mode] ?? r.mode}</Badge>
                                {r.below_min && <> <Badge tone="bad">低于最低价</Badge></>}
                              </span>
                            </>
                          ) : (
                            <span className="mute">未设置</span>
                          ),
                      },
                      {
                        title: '大单位换算价',
                        show: (r) =>
                          r.units?.length ? (
                            r.units.map((u: Row) => (
                              <span className="sub" key={u.name}>
                                1{u.name}({showQty(u.factor)}{r.unit})：{u.tier_price ? showPrice(u.tier_price) : '—'}
                              </span>
                            ))
                          ) : (
                            <span className="mute">—</span>
                          ),
                      },
                      {
                        title: '操作',
                        width: 120,
                        show: (r) => (
                          <span className="row" style={{ flexWrap: 'nowrap', justifyContent: 'flex-end' }}>
                            <button className="btn tiny" onClick={() => setItemForm(r)}>{r.price ? '修改' : '定价'}</button>
                            {r.price && (
                              <button className="icon-btn" title="清除等级价" aria-label={`清除 ${r.name}`} disabled={clearing} onClick={() => clearItem(selectedTier.id, r.product, r.name)}>
                                <Trash2 size={15} />
                              </button>
                            )}
                          </span>
                        ),
                      },
                    ]}
                    card={(r) => (
                      <>
                        <div className="line">
                          <span className="row" style={{ gap: 6, flexWrap: 'nowrap', minWidth: 0 }}>
                            <label className="check" style={{ minHeight: 24 }} onClick={(e) => e.stopPropagation()}>
                              <input
                                type="checkbox"
                                aria-label={`选择 ${r.name}`}
                                checked={Boolean(picked[r.product])}
                                onChange={() => togglePick(r)}
                              />
                            </label>
                            <b className="ell">{r.name}</b>
                          </span>
                          {r.price ? (
                            <span className={`amount ${r.below_min ? 'bad-text' : ''}`}>{showPrice(r.price)}/{r.unit}</span>
                          ) : (
                            <span className="mute">未设置</span>
                          )}
                        </div>
                        <div className="line soft">
                          <small className="ell">批 {showPrice(r.trade_price)} · 零 {showPrice(r.retail_price)}{big(r.min_price).gt(0) ? ` · 底 ${showPrice(r.min_price)}` : ''}</small>
                          {r.price && <Badge tone={r.mode === 'discounted' ? 'main' : ''}>{MODE_LABEL[r.mode]}</Badge>}
                        </div>
                        {r.price && r.units?.length > 0 && (
                          <div className="line mute">
                            <small>{r.units.map((u: Row) => `1${u.name}=${showPrice(u.tier_price)}`).join(' · ')}</small>
                            {r.below_min && <Badge tone="bad">低于最低价</Badge>}
                          </div>
                        )}
                      </>
                    )}
                  />
                </>
              )}

              {f.tab === 'customers' && selectedTier && (
                <>
                  <div className="filters">
                    <Search value={f.q} onChange={(q) => set({ q })} placeholder="搜客户名称、拼音、电话、联系人" />
                    <div className="chips">
                      <button className={`chip ${f.scope === 'tier' ? 'on' : ''}`} onClick={() => set({ scope: 'tier' })}>本等级客户</button>
                      <button className={`chip ${f.scope === 'none' ? 'on' : ''}`} onClick={() => set({ scope: 'none' })}>未分配等级</button>
                      <button className={`chip ${f.scope === 'all' ? 'on' : ''}`} onClick={() => set({ scope: 'all' })}>全部客户</button>
                    </div>
                  </div>
                  <List
                    data={customersQ}
                    onPage={(n) => set({ page: String(n) })}
                    empty={f.q ? '没有找到客户' : f.scope === 'tier' ? '当前等级还没有分配客户' : '没有符合条件的客户'}
                    emptyAction={
                      f.scope === 'tier' && selectedTier.active && !f.q && (
                        <button className="btn main" onClick={() => setAssignOpen(true)}>
                          <UserPlus size={15} />分配客户到“{selectedTier.name}”
                        </button>
                      )
                    }
                    columns={[
                      {
                        title: '客户',
                        show: (r) => (
                          <>
                            {r.name}{r.is_default && <> <Badge>默认</Badge></>}
                            <span className="sub">{[r.contact, r.phone].filter(Boolean).join(' · ')}</span>
                          </>
                        ),
                      },
                      { title: '原默认价别', show: (r) => (r.level === 'retail' ? '零售价' : '批发价') },
                      { title: '业务员', show: (r) => r.salesman_name || <span className="mute">公共</span> },
                      {
                        title: '当前等级',
                        show: (r) =>
                          r.tier ? (
                            <Badge tone={r.tier_active ? 'main' : ''}>
                              {r.tier_name}{!r.tier_active && '（已停用）'}
                            </Badge>
                          ) : (
                            <span className="mute">未分配</span>
                          ),
                      },
                      {
                        title: '操作',
                        width: 150,
                        show: (r) => (
                          <span className="row" style={{ justifyContent: 'flex-end', flexWrap: 'nowrap' }}>
                            {r.tier !== selectedTier.id && selectedTier.active && (
                              <button className="btn tiny main" disabled={assigning} onClick={() => assignOne(r.party, selectedTier.id, `已将“${r.name}”分配到 ${selectedTier.name}`)}>
                                加入本等级
                              </button>
                            )}
                            {r.tier && (
                              <button className="btn tiny" disabled={assigning} onClick={() => assignOne(r.party, null, `已取消“${r.name}”的等级归属`)}>
                                移出
                              </button>
                            )}
                          </span>
                        ),
                      },
                    ]}
                    card={(r) => (
                      <>
                        <div className="line">
                          <b className="ell">{r.name}</b>
                          {r.tier ? <Badge tone={r.tier_active ? 'main' : ''}>{r.tier_name}</Badge> : <span className="mute">未分配</span>}
                        </div>
                        <div className="line soft">
                          <small>{r.level === 'retail' ? '零售价' : '批发价'}{r.salesman_name ? ` · ${r.salesman_name}` : ''}{r.phone ? ` · ${r.phone}` : ''}</small>
                          <span className="row" style={{ gap: 6 }}>
                            {r.tier !== selectedTier.id && selectedTier.active && (
                              <button className="btn tiny main" disabled={assigning} onClick={() => assignOne(r.party, selectedTier.id, `已加入 ${selectedTier.name}`)}>加入</button>
                            )}
                            {r.tier && (
                              <button className="btn tiny" disabled={assigning} onClick={() => assignOne(r.party, null, '已移出等级')}>移出</button>
                            )}
                          </span>
                        </div>
                      </>
                    )}
                  />
                </>
              )}

              {f.tab === 'lookup' && (
                <div style={{ padding: 16 }}>
                  <ApplicableLookup />
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {tierForm && (
        <TierForm
          tier={tierForm === 'new' ? undefined : tierForm}
          onClose={() => setTierForm(null)}
          onDone={(id) => set({ tier: String(id) })}
        />
      )}
      {itemForm && selectedTier && (
        <ItemPriceForm tier={selectedTier} item={itemForm} onClose={() => setItemForm(null)} />
      )}
      {assignOpen && selectedTier && (
        <AssignCustomerSheet tier={selectedTier} onClose={() => setAssignOpen(false)} />
      )}
      {bulkOpen && selectedTier && (
        <TierBulkDiscountSheet
          tier={selectedTier}
          initialProducts={pickedList}
          onClose={() => setBulkOpen(false)}
          onDone={() => setPicked({})}
        />
      )}
    </Page>
  )
}

function TierForm({ tier, onClose, onDone }: { tier?: Row; onClose: () => void; onDone?: (id: number) => void }) {
  const [name, setName] = useState(tier?.name ?? '')
  const [sort, setSort] = useState(String(tier?.sort ?? 0))
  const [note, setNote] = useState(tier?.note ?? '')
  const [active, setActive] = useState<boolean>(tier?.active ?? true)

  const save = async () => {
    if (!name.trim()) throw new Error('请填写等级名称')
    const body = { name: name.trim(), sort: Number(sort) || 0, note, active, version: tier?.version }
    const r = tier ? await put(`/customer-prices/tiers/${tier.id}`, body) : await post('/customer-prices/tiers', body)
    toast(tier ? '等级已保存' : '已新建等级')
    onDone?.(r.id)
  }

  return (
    <FormSheet
      title={tier ? `修改等级：${tier.name}` : '新建客户等级'}
      onClose={onClose}
      onSave={save}
      more={
        tier && (
          <label className="check">
            <input type="checkbox" checked={!active} onChange={(e) => setActive(!e.target.checked)} />
            停用（停用后该等级客户自动回退旧定价逻辑）
          </label>
        )
      }
    >
      <Field label="等级名称" must wide>
        <Text value={name} maxLength={40} autoFocus placeholder="例如：金牌客户、一级渠道、VIP" onChange={setName} />
      </Field>
      <Field label="排序" hint="数字越小越靠前">
        <Num places={0} minus value={sort} onChange={setSort} />
      </Field>
      <Field label="备注">
        <Text value={note} maxLength={200} placeholder="可选说明" onChange={setNote} />
      </Field>
    </FormSheet>
  )
}

function ItemPriceForm({ tier, item, onClose }: { tier: Row; item: Row; onClose: () => void }) {
  const [val, setVal] = useState(item.price ? plain(item.price) : '')
  const [mode, setMode] = useState<string>(item.mode ?? 'price')
  const [clear, clearing] = useSubmit(async () => {
    await api('DELETE', `/customer-prices/tiers/${tier.id}/items/${item.product}`)
    toast('已清除等级价')
    await refresh()
    onClose()
  })

  const save = async () => {
    if (!val || big(val).lte(0)) throw new Error('请填写大于 0 的基本单位指定价')
    await put(`/customer-prices/tiers/${tier.id}/items`, {
      items: [{ product: item.product, price: plain(val), mode }],
    })
    toast('已保存等级价')
  }

  const valid = !!val && big(val).gt(0)
  const belowMin = valid && big(item.min_price).gt(0) && big(val).lt(item.min_price)

  return (
    <FormSheet
      title={`等级定价 · ${item.name}`}
      onClose={onClose}
      onSave={save}
      more={
        item.price && (
          <button type="button" className="btn warn-line" disabled={clearing} onClick={() => clear()}>
            清除等级价
          </button>
        )
      }
    >
      <Field label="定价等级">
        <Text value={tier.name} disabled onChange={() => {}} />
      </Field>
      <Field label="参考标准价">
        <Text value={`批 ${showPrice(item.trade_price)} / 零 ${showPrice(item.retail_price)}${big(item.min_price).gt(0) ? ` / 最低 ${showPrice(item.min_price)}` : ''}`} disabled onChange={() => {}} />
      </Field>
      <Field label={`指定价（每${item.unit}）`} must hint={belowMin ? '低于商品最低售价，开单时仍需“低于最低售价开单”权限' : `按基本单位“${item.unit}”定价，大单位自动按换算倍数计算`}>
        <Num places={4} autoFocus value={val} placeholder="请输入单价" onChange={setVal} />
      </Field>
      <Field
        label="开单填入方式"
        hint={mode === 'discounted' ? '开单单价保留客户对应标准价，按指定价反算折扣 %；原价不足时自动回退为直接填单价' : '开单直接将指定价填入单价，折扣固定 100%，不重复打折'}
      >
        <Pick value={mode} onChange={setMode} options={[['price', '填为单价（折扣 100%）'], ['discounted', '填为折后单价（原价×折扣）']]} />
      </Field>
      {valid && item.units?.length > 0 && (
        <div className="wide">
          <div className="sums" style={{ border: '1px solid var(--line-2)', borderRadius: 8 }}>
            <span className="soft">大单位换算预览：</span>
            {item.units.map((u: Row) => (
              <span key={u.name}>
                1{u.name}（{showQty(u.factor)}{item.unit}）= <b>{showPrice(half(big(val).times(u.factor), 4).toString())}</b>
              </span>
            ))}
          </div>
        </div>
      )}
    </FormSheet>
  )
}

function AssignCustomerSheet({ tier, onClose }: { tier: Row; onClose: () => void }) {
  const [picked, setPicked] = useState<Row | null>(null)
  const save = async () => {
    if (!picked) throw new Error('请选择要分配的客户')
    await put(`/customer-prices/customers/${picked.id}`, { tier: tier.id })
    toast(`已将“${picked.name}”分配到 ${tier.name}`)
  }
  return (
    <FormSheet title={`分配客户到“${tier.name}”`} onClose={onClose} onSave={save} save="确定分配">
      <Field label="选择客户" must wide hint="每个客户最多属于一个定价等级，如已在其他等级会自动转移过来">
        <Combo
          text={picked?.name ?? ''}
          placeholder="搜索客户名称、拼音首字母、电话"
          load={(q, more) => ['/parties', { kind: 'customer', q, size: more.size }]}
          show={(r) => (
            <span className="opt">
              <span>{r.name}<small>{r.phone}</small></span>
              <span className="side-info">{r.level === 'retail' ? '零售价' : '批发价'}</span>
            </span>
          )}
          onPick={setPicked}
          onClear={() => setPicked(null)}
        />
      </Field>
    </FormSheet>
  )
}

function ApplicableLookup() {
  const small = useNarrow()
  const [party, setParty] = useState<Row | null>(null)
  const [product, setProduct] = useState<Row | null>(null)
  const q = useGet(
    party && product ? '/customer-prices/applicable' : null,
    party && product ? { party: party.id, product: product.id } : undefined,
    { keep: false },
  )
  const row: Row | undefined = q.data?.rows?.[0]
  const unitRows: Row[] = row ? Object.values(row.units ?? {}) : []

  return (
    <div className="stack">
      <div className="card pad">
        <div className="grid">
          <Field label="客户" must hint="只显示你有权限查看的在用客户">
            <Combo
              text={party?.name ?? ''}
              placeholder="选择客户"
              load={(term, more) => ['/parties', { kind: 'customer', q: term, size: more.size, hot: true }]}
              show={(r) => (
                <span className="opt">
                  <span>{r.name}<small>{r.phone}</small></span>
                  <span className="side-info">{r.level === 'retail' ? '零售价' : '批发价'}</span>
                </span>
              )}
              onPick={setParty}
              onClear={() => setParty(null)}
            />
          </Field>
          <Field label="商品" must hint="自动计算基本单位与全部大单位的当前适用价">
            <Combo
              text={product?.name ?? ''}
              placeholder="选择商品"
              load={(term, more) => ['/products', { q: term, size: more.size, hot: true }]}
              show={(r) => (
                <span className="opt">
                  <span>{r.name}<small>{[r.spec, r.code].filter(Boolean).join(' · ')}</small></span>
                  <span className="side-info">批 {showPrice(r.trade_price)}</span>
                </span>
              )}
              onPick={setProduct}
              onClear={() => setProduct(null)}
            />
          </Field>
        </div>
      </div>

      {!party || !product ? (
        <div className="card"><Empty text="先选一个可见客户和商品，即可查看当前适用价与大单位换算" /></div>
      ) : q.error ? (
        <div className="card">
          <Empty text={q.error.message}>
            <button className="btn" onClick={() => q.refetch()}>重试</button>
          </Empty>
        </div>
      ) : !q.data || !row ? (
        <div className="card"><Loading /></div>
      ) : (
        <div className="card">
          <div className="sums">
            <span>客户 <b>{q.data.party.name}</b>（原默认：{q.data.party.level === 'retail' ? '零售价' : '批发价'}）</span>
            <span>
              当前等级{' '}
              {q.data.tier ? <Badge tone="main"><Tag size={12} style={{ verticalAlign: -1, marginRight: 3 }} />{q.data.tier.name}</Badge> : <Badge>无启用等级</Badge>}
            </span>
          </div>
          {small ? (
            <div className="cards">
              {unitRows.map((u) => {
                const [label, tone] = SOURCE_LABEL[u.source] ?? [u.source, '']
                return (
                  <div className="card-row" key={u.unit}>
                    <div className="line">
                      <b>{u.unit}<small className="mute">（×{showQty(u.factor)}）</small></b>
                      <span className={`amount ${u.below_min ? 'bad-text' : ''}`}>{showPrice(u.net)}</span>
                    </div>
                    <div className="line soft">
                      <small>开单单价 {showPrice(u.price)} · 折扣 {plain(u.rate)}%</small>
                      <span className="row" style={{ gap: 4 }}>
                        <Badge tone={tone}>{label}</Badge>
                        {u.below_min && <Badge tone="bad">低于最低价</Badge>}
                      </span>
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="table-box">
              <table>
                <thead>
                  <tr>
                    <th>单位</th>
                    <th className="r">换算倍数</th>
                    <th>来源</th>
                    <th className="r">填入单价</th>
                    <th className="r">填入折扣 %</th>
                    <th className="r">折后单价</th>
                    <th className="r">标准价</th>
                    <th className="r">最低售价</th>
                  </tr>
                </thead>
                <tbody>
                  {unitRows.map((u) => {
                    const [label, tone] = SOURCE_LABEL[u.source] ?? [u.source, '']
                    return (
                      <tr key={u.unit}>
                        <td>{u.unit}</td>
                        <td className="r">{showQty(u.factor)}</td>
                        <td>
                          <Badge tone={tone}>{label}</Badge>
                          {u.mode && <> <Badge>{MODE_LABEL[u.mode] ?? u.mode}</Badge></>}
                          {u.below_min && <> <Badge tone="bad">低于最低价</Badge></>}
                        </td>
                        <td className="r">{showPrice(u.price)}</td>
                        <td className="r">{plain(u.rate)}%</td>
                        <td className={`r strong ${u.below_min ? 'bad-text' : ''}`}>{showPrice(u.net)}</td>
                        <td className="r soft">{showPrice(u.default_price)}</td>
                        <td className="r mute">{big(u.min_price).gt(0) ? showPrice(u.min_price) : '—'}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
