import { Scan } from '../mobile'
import { Download, ImagePlus, Package, Pencil, Plus, Trash2, Upload } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, ApiError, download, post, put, refresh, useFile, useGet, type Row } from '../api'
import { big, money, packed, plain, price, qty } from '../format'
import { Choice, useFields } from '../directory'
import { useBarcode } from '../peripherals'
import { Variants, variants, override, type Axes, type Extras } from './variants'
import { useMe } from '../session'
import { ask, Toggle, Badge, Empty, Field, FormSheet, List, Loading, Menu, Num, Page, Pick, Search, Sheet, Text, toast, useFilters, useNarrow, useSubmit } from '../ui'

export function Thumb({ id }: { id: number | null }) {
  const src = useFile(id)
  return id ? <img className="thumb" src={src} alt="" loading="lazy" /> : <span className="thumb"><Package size={18} /></span>
}

function Photo({ id }: { id: number }) {
  return <img src={useFile(id)} alt="商品图片" />
}

const ProductBatch = lazy(() => import('../features/product-batch'))

export function Products() {
  const { can, cost, whole } = useMe(), small = useNarrow(), [params, setParams] = useSearchParams()
  const [f, set, page] = useFilters({ q:'',category:'',active:'1',brand:'',location:'',attribute:'' })
  useBarcode((q) => set({ q }))
  const filters = { ...f, active: f.active === '1' ? undefined : 'false' }
  const data = useGet('/products', { ...filters, page, size:30 }), groups = useGet('/categories')
  const [load, setLoad] = useState(false), [groupForm, setGroupForm] = useState(false)
  const open = params.get('open'), change = can('product.edit')
  const [batch, setBatch] = useState(false)
  const canBatch = change && whole
  const show = (id: string | null) => setParams((p) => (id ? p.set('open', id) : p.delete('open'), p), { replace: !id })
  const [save] = useSubmit(() => download('/export/products', filters))
  const cats: Row[] = groups.data?.rows ?? []
  return (
    <Page title="商品" actions={<>
      {canBatch && <button className="btn" aria-label="批量操作" onClick={() => setBatch(true)}>{small ? '批量' : '批量操作'}</button>}
      <Menu button={<><Download size={16} />{small ? '' : '导入导出'}</>} label="导入导出">{(close) => <>{change && <button onClick={() => (close(), setLoad(true))}><Upload size={16} />从 Excel 导入</button>}<button onClick={() => (close(), save())}><Download size={16} />导出到 Excel</button></>}</Menu>
      {change && <button className="btn main" onClick={() => show('new')}><Plus size={16} />新建商品</button>}</>}>
      {canBatch && batch && <Suspense fallback={<Loading />}><ProductBatch onClose={() => setBatch(false)} /></Suspense>}
      <div className="split">
        <div className="card cat-list">
          <button className={f.category ? '' : 'on'} onClick={() => set({ category: '' })}>全部商品</button>
          {cats.map((c) => <button key={c.id} className={f.category === String(c.id) ? 'on' : ''} onClick={() => set({ category: String(c.id) })}><span className="ell">{c.name}</span><small>{c.products}</small></button>)}
          {change && <button className="new link" onClick={() => setGroupForm(true)}>管理分类</button>}
        </div>
        <div className="card">
          <div className="filters"><Search value={f.q} onChange={(q) => set({ q })} placeholder="搜名称、编号、条码、拼音首字母" /><Scan onCode={(q) => set({ q })} /><div className="chips"><button className={`chip ${f.active === '1' ? 'on' : ''}`} onClick={() => set({ active: '1' })}>在用</button><button className={`chip ${f.active === '1' ? '' : 'on'}`} onClick={() => set({ active: '0' })}>已停用</button></div></div>
          <details className="group">
            <summary>品牌、属性和货位</summary>
            <div className="grid three">{Object.entries({ brand:'品牌',attribute:'属性',location:'货位' }).map(([k,n]) => <Field key={k} label={n}>
              <Text value={f[k as keyof typeof f]} onChange={(v) => set({ [k]:v })} /></Field>)}</div>
          </details>
          <List data={data} onRow={(r) => show(String(r.id))} onPage={(n) => set({ page: String(n) })} empty={f.q || f.category ? '没有找到商品' : '还没有商品'}
            emptyAction={change && f.q ? <button className="btn" onClick={() => show('new')}>按搜索内容新建商品</button> : change && !f.category && <span className="row"><button className="btn main" onClick={() => show('new')}>新建第一个商品</button><button className="btn" onClick={() => setLoad(true)}>从 Excel 导入</button></span>}
            columns={[
              { title: '商品', show: (r) => <div className="with-thumb"><Thumb id={r.image} /><div>{r.name}<span className="sub">{[r.spec, r.code, r.barcode].filter(Boolean).join(' · ')}</span></div></div> },
              { title: '分类', show: (r) => r.category_name },
              { title: '单位', show: (r) => <>{r.unit}{r.units.map((u: Row) => <span className="sub" key={u.name}>1{u.name} = {qty(u.factor)}{r.unit}</span>)}</> },
              { title: '库存', num: true, hide: !can('stock.view'), show: (r) => r.stock == null ? '—' : <span className={big(r.low_stock).gt(0) && big(r.stock).lt(r.low_stock) ? 'bad-text strong' : 'strong'}>{packed(r.stock, r.unit, r.units)}</span> },
              { title: '进价', num: true, hide: !cost, show: (r) => price(r.buy_price) }, { title: '批发价', num: true, show: (r) => price(r.trade_price) }, { title: '零售价', num: true, show: (r) => price(r.retail_price) },
            ]}
            card={(r) => <div className="with-thumb"><Thumb id={r.image} /><div style={{ flex: 1, minWidth: 0 }}><div className="line"><b className="ell">{r.name}</b><span className="amount">{price(r.trade_price)}</span></div><div className="line soft"><small className="ell">{[r.spec, r.code].filter(Boolean).join(' · ')}</small>{r.stock != null && <small className={big(r.low_stock).gt(0) && big(r.stock).lt(r.low_stock) ? 'bad-text' : ''}>库存 {packed(r.stock, r.unit, r.units)}</small>}</div></div></div>} />
        </div>
      </div>
      {open && (change ? <ProductForm key={open} name={open === 'new' ? f.q : undefined} id={open === 'new' ? undefined : Number(open.replace('copy-',''))} copy={open.startsWith('copy-')} onCopy={() => show('copy-' + open)} category={f.category ? Number(f.category) : undefined} onClose={() => show(null)} /> : open !== 'new' && <ProductCard id={Number(open)} onClose={() => show(null)} />)}
      {load && <Import title="从 Excel 导入商品" path="/products" onClose={() => setLoad(false)} />}
      {groupForm && <Categories onClose={() => setGroupForm(false)} />}
    </Page>
  )
}

/** 只能看不能改的人点开商品看到的 */
function ProductCard({ id, onClose }: { id: number; onClose: () => void }) {
  const { data: p, error } = useGet<Row>(`/products/${id}`, undefined, { keep: false })
  return <Sheet title={p?.name ?? '商品'} onClose={onClose}>{error ? <Empty text={error.message} /> : !p ? <Loading /> : <><dl className="facts" style={{ padding: 0 }}>
    <div><dt>编号</dt><dd>{p.code}</dd></div><div><dt>规格</dt><dd>{p.spec || '无'}</dd></div><div><dt>批发价</dt><dd>{price(p.trade_price)}</dd></div><div><dt>零售价</dt><dd>{price(p.retail_price)}</dd></div></dl><ProductLinks p={p} /><Stocks p={p} /></>}</Sheet>
}

const Stocks = ({ p }: { p: Row }) => p.total == null ? null : <div className="wide"><h3 style={{ margin: '8px 0 4px' }}>库存</h3>{p.stocks.map((s: Row) => <div className="sum-line" key={s.warehouse} style={{ minHeight: 28 }}><span>{s.name}</span><span className="n">{packed(s.qty, p.unit, p.units)}</span></div>)}
  {p.cost !== undefined && big(p.total).gt(0) && p.value !== undefined && <div className="sum-line" style={{ minHeight: 28 }}><span>平均成本 {price(p.cost)}</span><span className="n">库存金额 {money(p.value)}</span></div>}</div>

function ProductLinks({ p, onCopy }: { p:Row; onCopy?:() => void }) {
  const { can } = useMe()
  return <div className="wide row">
    {onCopy && <button type="button" className="btn" onClick={onCopy}>复制建档</button>}
    {can('sale.view') && <Link to={'/docs/sale?product='+p.id}>历史销售</Link>}
    {can('buy.view') && <Link to={'/docs/purchase?product='+p.id}>历史进货</Link>}
    {can('stock.view') && <Link to={'/labels?product='+p.id}>打印标签</Link>}
  </div>
}

type Unit = { name: string; factor: string; barcode: string; buy_price: string; trade_price: string; retail_price: string }
const EMPTY = { name: '', code: '', spec: '', category: '', brand:'', location:'', secondary_unit:'', sale_unit:'', buy_unit:'', unit: '个', barcode: '', buy_price: '', trade_price: '', retail_price: '', min_price: '', low_stock: '', note: '' }

export function ProductForm({ id, copy, onCopy, name, category, onClose, onDone }: { id?: number; copy?:boolean; onCopy?:()=>void; name?: string; category?: number; onClose: () => void; onDone?: (id: number) => void }) {
  const { data, error, isFetchedAfterMount } = useGet<Row>(id ? `/products/${id}` : null, undefined, { fresh: true })
  if (id && !(data && isFetchedAfterMount)) return <Sheet title="商品" wide onClose={onClose}>{error ? <Empty text={error.message} /> : <Loading />}</Sheet>
  const seed = copy && data ? { ...data,code:'',barcode:'',family:'',used:false,version:undefined,active:true,units:data.units.map((u:Row) => ({ ...u,barcode:'' })) } : data
  return <ProductEdit seed={seed} existing={!!id && !copy} onCopy={onCopy} name={name} category={category} onClose={onClose} onDone={onDone} />
}

function ProductEdit({ seed, existing, onCopy, name, category, onClose, onDone }: { seed?:Row; existing:boolean; onCopy?:()=>void; name?: string; category?: number; onClose: () => void; onDone?: (id: number) => void }) {
  const p = existing ? seed : undefined
  const { label, visible } = useFields('goods')
  const { cost, can, settings } = useMe(), scan = /^\d{8,14}$/.test(name ?? '')
  const directOpening = can('stock.edit') && (settings.auto_approve || can('stock.approve'))
  const num = (x: unknown) => (big(x as string).gt(0) ? plain(x as string) : '')
  const [f, setF] = useState(seed ? { ...EMPTY, ...Object.fromEntries(Object.keys(EMPTY).map((k) => [k, /price|stock/.test(k) ? num(seed[k]) : String(seed[k] ?? '')])) as typeof EMPTY } : { ...EMPTY,low_stock: num(settings.low_stock), name: scan ? '' : name ?? '', barcode: scan ? name! : '', category: category ? String(category) : '' })
  const [units, setUnits] = useState<Unit[]>((seed?.units ?? []).map((u: Row) => ({ name: u.name, factor: plain(u.factor), barcode: u.barcode, buy_price: num(u.buy_price), trade_price: num(u.trade_price), retail_price: num(u.retail_price) })))
  const [version] = useState(p?.version), [active, setActive] = useState(p?.active ?? true), [image, setImage] = useState<number | null>(seed?.image ?? null), [open, setOpen] = useState({ qty: '', price: '', warehouse: '' })
  const [batched,batch] = useState<boolean>(seed?.batched ?? false), [serialized,serial] = useState<boolean>(seed?.serialized ?? false)
  const [shelf,days] = useState(String(seed?.shelf_days ?? ''))
  const [axes,choices] = useState<Axes>(() => Object.fromEntries(Object.entries(seed?.attributes ?? {}).map(([k,v]) => [k,[String(v)]])))
  const [extras,change] = useState<Extras>({})
  const items = variants(axes,f.spec,extras)
  const multiple = !items || items.length > 1
  const tracked = batched || serialized || !!f.secondary_unit
  const homes = useGet(p ? null : '/warehouses'), groups = useGet('/categories'), [group, setGroup] = useState<string | null>(null)
  const set = (k: keyof typeof f) => (v: string) => setF((o) => ({ ...o, [k]: v }))
  const edit = (i: number, x: Partial<Unit>) => setUnits(units.map((u, n) => (n === i ? { ...u, ...x } : u)))
  const picker = useRef<HTMLInputElement>(null)
  const [upload, loading] = useSubmit(async (file: File) => setImage((await api('POST', '/files', await shrink(file))).id))
  const warehouse = open.warehouse || homes.data?.rows[0]?.id
  const save = async () => {
    if (loading) throw new Error('商品图片正在上传，请稍等')
    if (!f.name.trim()) throw new Error('请填商品名称')
    if (units.some((u) => !u.name.trim() || big(u.factor).lte(0))) throw new Error('大单位要填名称和换算倍数')
    if (!p && cost && big(open.qty).gt(0) && !big(open.price || f.buy_price).gt(0) &&
        !await ask({ title:'没有填写期初成本', body:'按零成本入库会影响利润。请确认后再保存。', ok:'确认零成本入库' })) return false
    let cat = f.category ? Number(f.category) : null
    if (group?.trim()) {      // 先把分类建好记下来，后面保存商品失败了再点一次也不会重复建
      cat = (await post('/categories', { name: group })).id
      setF((o) => ({ ...o, category: String(cat) }))
      setGroup(null)
    }
    if (!items) throw new Error('一次最多生成 100 个单品，请减少选项')
    if (multiple && f.code.trim()) throw new Error('请清空共用商品编号，在各单品中分别填写或批量生成')
    if (multiple && (f.barcode || units.some((u) => u.barcode))) throw new Error('请清空共用条码，在各单品中分别填写条码')
    if ((multiple || tracked) && big(open.qty).gt(0)) throw new Error('请清空简易期初，在期初库存单按单品填写')
    const body = {
      ...f, batched, serialized, shelf_days:batched && shelf ? Number(shelf) : null, attributes:items[0].attributes, version, category: cat, image, active, buy_price: cost ? plain(f.buy_price) : null, trade_price: plain(f.trade_price), retail_price: plain(f.retail_price), min_price: plain(f.min_price), low_stock: plain(f.low_stock),
      units: units.map((u) => ({ ...u, buy_price: plain(u.buy_price), trade_price: plain(u.trade_price), retail_price: plain(u.retail_price) })),
      opening: !p && directOpening && big(open.qty).gt(0) ? [{ warehouse: Number(warehouse), qty: plain(open.qty), price: plain(open.price || f.buy_price) }] : [],
    }
    if (multiple) {
      const result = await post('/variants',{ products:items.map(({ attributes,spec,code,units:prices }) => {
        const base = override({ ...f,name:f.unit },prices,true)
        return { ...body,attributes,spec,code,...base,buy_price:cost ? base.buy_price : null,
          units:body.units.map((u) => ({ ...u,...override(u,prices) })) }
      }) })
      toast('已生成 ' + result.ids.length + ' 个单品')
      onDone?.(result.ids[0])
      return
    }
    const r = p ? await put(`/products/${p.id}`, body) : await post('/products', body)
    toast('已保存')
    onDone?.(r.id)
  }
  return (
    <FormSheet title={p ? p.name : '新建商品'} wide onClose={onClose} onSave={save} more={p && <label className="check"><input type="checkbox" checked={!active} onChange={(e) => setActive(!e.target.checked)} />停用</label>}>
      {p && <ProductLinks p={p} onCopy={onCopy} />}
      <div className="wide grid three">
        <Field label={label('product','商品名称')} must><Text value={f.name} maxLength={100} autoFocus={!p} onChange={set('name')} /></Field>
        {visible('spec') && <Field label={label('spec','规格')}><Text value={f.spec} maxLength={100} placeholder="例如 550ml" onChange={set('spec')} /></Field>}
        {visible('barcode') && <Field label={label('barcode','条码')}><div className="barcode-input"><Text value={f.barcode} maxLength={40} placeholder="可以用扫码枪扫" onChange={set('barcode')} onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()} /><Scan onCode={set('barcode')} /></div></Field>}
        <Field label="分类">{group === null ? <span className="row" style={{ flexWrap: 'nowrap' }}><Pick value={f.category} empty="未分类" onChange={set('category')} options={(groups.data?.rows ?? []).map((c: Row) => [c.id, c.name])} /><button type="button" className="icon-btn" aria-label="新建分类" onClick={() => setGroup('')}><Plus size={17} /></button></span> : <Text value={group} autoFocus placeholder="新分类的名字" maxLength={40} onChange={setGroup} />}</Field>
        {visible('brand') && <Field label={label('brand','品牌')}><Choice kind="brand" value={f.brand} maxLength={40} onChange={set('brand')} /></Field>}
        {visible('location') && <Field label={label('location','货位')}><Text value={f.location} maxLength={80} onChange={set('location')} /></Field>}
        <Field label="商品编号" hint={p ? undefined : '不填会自动编'}><Text value={f.code} maxLength={40} onChange={set('code')} /></Field>
      </div>
      <div className="wide grid four">
        <Field label={label('unit','基本单位')} must hint={p?.used ? '开过单，不能改' : undefined}>{p?.used ? <Text value={f.unit} disabled onChange={set('unit')} /> : <Choice kind="unit" value={f.unit} maxLength={10} onChange={set('unit')} />}</Field>
        {cost && <Field label="进价"><Num places={settings.price_decimals ?? 4} value={f.buy_price} onChange={set('buy_price')} /></Field>}
        <Field label="批发价"><Num places={settings.price_decimals ?? 4} value={f.trade_price} onChange={set('trade_price')} /></Field>
        <Field label="零售价"><Num places={settings.price_decimals ?? 4} value={f.retail_price} onChange={set('retail_price')} /></Field>
        <Field label="最低售价" hint="不填表示不限"><Num places={settings.price_decimals ?? 4} value={f.min_price} onChange={set('min_price')} /></Field>
        <Field label="库存下限" hint="少于它就提醒"><Num places={8} value={f.low_stock} onChange={set('low_stock')} /></Field>
      </div>
      <div className="wide units">
        {units.map((u, i) => (
          <div className="unit-row" key={i}>
            <Field label="大单位"><Text value={u.name} maxLength={10} placeholder="箱" onChange={(v) => edit(i, { name: v })} /></Field>
            <Field label={`等于几${f.unit}`}><Num places={6} value={u.factor} onChange={(factor) => edit(i, { factor })} /></Field>
            <Field label="条码"><div className="barcode-input"><Text value={u.barcode} maxLength={40} onChange={(barcode) => edit(i, { barcode })} onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()} /><Scan onCode={(barcode) => edit(i, { barcode })} /></div></Field>
            {cost && <Field label="进价"><Num places={settings.price_decimals ?? 4} value={u.buy_price} placeholder={big(f.buy_price).times(big(u.factor)).round(settings.price_decimals ?? 4).toFixed()} onChange={(buy_price) => edit(i, { buy_price })} /></Field>}
            <Field label="批发价"><Num places={settings.price_decimals ?? 4} value={u.trade_price} placeholder={big(f.trade_price).times(big(u.factor)).round(settings.price_decimals ?? 4).toFixed()} onChange={(trade_price) => edit(i, { trade_price })} /></Field>
            <Field label="零售价"><Num places={settings.price_decimals ?? 4} value={u.retail_price} placeholder={big(f.retail_price).times(big(u.factor)).round(settings.price_decimals ?? 4).toFixed()} onChange={(retail_price) => edit(i, { retail_price })} /></Field>
            <button type="button" className="icon-btn" aria-label="删除这个单位" onClick={() => setUnits(units.filter((_, n) => n !== i))}><Trash2 size={16} /></button>
          </div>
        ))}
        {units.length < 3 && <div><button type="button" className="btn tiny" onClick={() => setUnits([...units, { name: units.length ? '' : '箱', factor: '', barcode: '', buy_price: '', trade_price: '', retail_price: '' }])}><Plus size={14} />添加大单位</button> <span className="mute">例如 1 箱 = 24 瓶。价格不填就按倍数算。</span></div>}
      </div>
      {!!units.length && (['sale_unit','buy_unit'] as const).map((key) => <Field key={key} label={key === 'sale_unit' ? '默认销售单位' : '默认进货单位'}>
        <Pick empty="跟随企业设置" value={f[key]} options={[f.unit,...units.map((u) => u.name)].filter(Boolean).map((v) => [v,v])} onChange={set(key)} /></Field>)}
      <Variants axes={axes} change={choices} extras={extras} edit={change} spec={f.spec} existing={existing} barcode={visible('barcode')} prices={[{ ...f,name:f.unit },...units]} />
      <div className="group grid wide">
        <Toggle label="按批次管理" on={batched} disabled={p?.used || !batched && settings.batch_enabled === false} onChange={batch} />
        <Toggle label="按串码管理" on={serialized} disabled={p?.used || !serialized && settings.serial_enabled === false} onChange={serial} />
        {batched && <Field label="保质期天数" hint={(p?.batched ? p.require_expiry : settings.require_expiry) === false ? '留空可只按批次管理' : '入库需填到期日，或用生产日期和保质期推算'}><Num places={0} value={shelf} onChange={days} /></Field>}
        <Field label="独立副数量单位" hint="如件数之外再记重量，开过单后不可改"><Text maxLength={10} disabled={p?.used || settings.secondary_enabled === false && !p?.secondary_unit} value={f.secondary_unit} onChange={set('secondary_unit')} /></Field>
      </div>
      {!p && can('stock.edit') && (tracked || multiple || !directOpening) && <p className="soft wide">建档后请在「期初库存」填写各单品数量、成本和追溯信息。</p>}
      {!p && directOpening && ((!tracked && !multiple) || !!open.qty) && <div className="wide grid three">
        <Field label="期初库存" hint={`现在手上有多少${f.unit}`}><Num places={settings.qty_decimals ?? 6} value={open.qty} onChange={(v) => setOpen({ ...open, qty: v })} /></Field>
        {cost && <Field label="期初成本单价" hint="不填就用进价"><Num places={settings.price_decimals ?? 4} value={open.price} placeholder={f.buy_price} onChange={(v) => setOpen({ ...open, price: v })} /></Field>}
        <Field label="放在哪个仓库"><Pick value={warehouse} onChange={(v) => setOpen({ ...open, warehouse: v })} options={(homes.data?.rows ?? []).filter((w:Row) => w.active).map((w: Row) => [w.id, w.name])} /></Field>
      </div>}
      <div className="photo"><button type="button" aria-label="选择图片" onClick={() => picker.current?.click()}>{image ? <Photo id={image} /> : <span className="blank"><ImagePlus size={22} /></span>}</button>
        <span><button type="button" className="btn tiny" disabled={loading} onClick={() => picker.current?.click()}>{loading ? '上传中…' : image ? '换一张' : '上传图片'}</button>{image && <button type="button" className="btn tiny" style={{ marginLeft: 6 }} onClick={() => setImage(null)}>删除</button>}</span>
        <input ref={picker} hidden type="file" accept="image/*" onChange={(e) => e.target.files?.[0] && (upload(e.target.files[0]), (e.target.value = ''))} /></div>
      {visible('note') && <Field label={label('note','备注')}><Text value={f.note} maxLength={500} onChange={set('note')} /></Field>}
      {p && <Stocks p={p} />}
    </FormSheet>
  )
}

/** 手机拍的照片先缩到 900 像素再传 */
export async function shrink(file: File): Promise<Blob> {
  const img = await createImageBitmap(file).catch(() => null)
  if (!img) throw new Error('打不开这张图片，请换 JPG 或 PNG')
  const k = Math.min(1, 900 / Math.max(img.width, img.height)), c = document.createElement('canvas')
  c.width = Math.round(img.width * k)
  c.height = Math.round(img.height * k)
  const g = c.getContext('2d')!
  g.fillStyle = '#fff'
  g.fillRect(0, 0, c.width, c.height)
  g.drawImage(img, 0, 0, c.width, c.height)
  return new Promise((ok, bad) => c.toBlob((b) => (b ? ok(b) : bad(new Error('图片处理失败'))), 'image/jpeg', 0.82))
}

export function Import({ title, path, kind, onClose }: { title: string; path: string; kind?: string; onClose: () => void }) {
  const [bad, setBad] = useState<string[]>([]), input = useRef<HTMLInputElement>(null)
  const [send, busy] = useSubmit(async (file: File) => {
    setBad([])
    try {
      const r = await api('POST', `${path}/import${kind ? `?kind=${kind}` : ''}`, file)
      await refresh()
      toast(`导入了 ${r.count} 条`)
      onClose()
    } catch (e) {
      if (e instanceof ApiError && e.body.rows) return setBad(e.body.rows)
      throw e
    }
  })
  const [get] = useSubmit(() => download(`${path}/template`))
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="steps" style={{ counterReset: 's' }}>
        <div className="line"><span>1. 下载模板，按表头填好</span><button className="btn tiny" onClick={() => get()}><Download size={14} />下载模板</button></div>
        <div className="line"><span>2. 选填好的文件导入</span><button className="btn main tiny" disabled={busy} onClick={() => input.current?.click()}><Upload size={14} />{busy ? '导入中…' : '选择文件'}</button></div>
        <input ref={input} hidden type="file" accept=".xlsx" onChange={(e) => e.target.files?.[0] && (send(e.target.files[0]), (e.target.value = ''))} />
        <p className="mute">一次最多 5000 行。有一行不对就整批不导入，改好再传。</p>
        {bad.length > 0 && <div className="note-bar bad" role="alert" style={{ borderRadius: 8 }}><b>有 {bad.length} 处要改：</b>{bad.slice(0, 30).map((b) => <div key={b}>{b}</div>)}{bad.length > 30 && <div>……</div>}</div>}
      </div>
    </Sheet>
  )
}

export function Categories({ onClose }: { onClose: () => void }) {
  const { data } = useGet('/categories'), [name, setName] = useState(''), [on, setOn] = useState<Row | null>(null)
  const [run, busy] = useSubmit(async (f: () => Promise<unknown>) => (await f(), await refresh(), setName(''), setOn(null)))
  useEffect(() => setName(on?.name ?? ''), [on])
  return (
    <Sheet title="商品分类" onClose={onClose}>
      <form className="row" style={{ flexWrap: 'nowrap', marginBottom: 10 }} onSubmit={(e) => (e.preventDefault(), name.trim() && run(() => (on ? put(`/categories/${on.id}`, { name, sort: on.sort }) : post('/categories', { name, sort: data?.rows.length ?? 0 }))))}><Text value={name} placeholder={on ? '新名字' : '新分类的名字'} maxLength={40} onChange={setName} /><button className="btn main" disabled={busy}>{on ? '改名' : '添加'}</button></form>
      {(data?.rows ?? []).map((c: Row) => <div className="sum-line" key={c.id}><span style={{ color: 'inherit' }}>{c.name} <Badge>{c.products}</Badge></span><span><button className="icon-btn" aria-label={`改名 ${c.name}`} onClick={() => setOn(c)}><Pencil size={15} /></button><button className="icon-btn" aria-label={`删除 ${c.name}`} onClick={() => run(() => api('DELETE', `/categories/${c.id}`))}><Trash2 size={15} /></button></span></div>)}
    </Sheet>
  )
}
