import { useLayoutEffect, useRef, useState } from 'react'
import JsBarcode from 'jsbarcode'
import { Link, useSearchParams } from 'react-router'
import { radio } from '../android'
import { put, useGet, type Row } from '../api'
import { big, money } from '../format'
import { platform } from '../native'
import { planFor, useBarcode, usePeripheralKey } from '../peripherals'
import { useMe, type Settings } from '../session'
import { Combo, Empty, Field, FormSheet, Num, Page, Pager, Pick, Search, Sheet, Text, Toggle, toast, useNarrow } from '../ui'
import { LabelPicker, SendSheet } from './devices'

type Layout = NonNullable<Settings['labels']>[number]
const names: Record<string, string> = {
  name: '商品名称',
  code: '编号',
  spec: '规格',
  brand: '品牌',
  attributes: '属性',
  location: '货位',
  retail_price: '零售价',
  trade_price: '批发价',
}
const standard: Layout = { name: '标准', width: 50, height: 35, fields: ['name', 'spec', 'retail_price'] }

function Barcode({ value }: { value: string }) {
  const svg = useRef<SVGSVGElement>(null)
  const valid = /^[A-Za-z0-9._/-]{1,40}$/.test(value)
  useLayoutEffect(() => {
    if (valid && svg.current) JsBarcode(svg.current, value, { format: 'CODE128', width: 2, height: 48, fontSize: 16, margin: 8 })
  }, [valid, value])
  return valid ? (
    <svg role="img" aria-label={'条码 ' + value} style={{ maxWidth: '100%', height: 'auto' }} ref={svg} />
  ) : (
    <p className="bad-text">请核对商品条码或编号</p>
  )
}

function Design({ onClose }: { onClose: () => void }) {
  const { settings } = useMe()
  const [layouts, set] = useState<Layout[]>(settings.labels ?? [])
  const [index, select] = useState(0)
  const item = layouts[index]
  const update = (patch: Partial<Layout>) => set(layouts.map((v, i) => (i === index ? { ...v, ...patch } : v)))
  return (
    <FormSheet
      title="标签模板"
      wide
      onClose={onClose}
      onSave={async () => {
        await put('/print/labels', layouts)
        toast('已保存标签模板')
      }}
    >
      <div className="row wide">
        {layouts.length > 0 && <Pick value={index} onChange={(v) => select(Number(v))} options={layouts.map((v, i) => [i, v.name])} />}
        <button
          className="btn"
          type="button"
          disabled={layouts.length >= 30}
          onClick={() => {
            select(layouts.length)
            set([...layouts, { ...standard, name: '模板 ' + (layouts.length + 1) }])
          }}
        >
          新建模板
        </button>
        {item && (
          <button
            className="btn warn-line"
            type="button"
            onClick={() => {
              set(layouts.filter((_, i) => i !== index))
              select(0)
            }}
          >
            移除此模板
          </button>
        )}
      </div>
      {item && (
        <>
          <Field label="模板名" wide>
            <Text value={item.name} maxLength={50} onChange={(name) => update({ name })} />
          </Field>
          <Field label="宽度（32–108 毫米）">
            <Num value={String(item.width || '')} onChange={(v) => update({ width: Number(v) })} places={0} />
          </Field>
          <Field label="高度（25–120 毫米）">
            <Num value={String(item.height || '')} onChange={(v) => update({ height: Number(v) })} places={0} />
          </Field>
          <p className="soft wide">按选中顺序排版，条码固定在最下方。当前最多可排 {Math.floor((item.height * 8 - 96) / 28)} 行文字。</p>
          <div className="picks wide">
            {Object.entries(names).map(([k, n]) => (
              <button
                type="button"
                key={k}
                aria-pressed={item.fields.includes(k)}
                onClick={() => update({ fields: item.fields.includes(k) ? item.fields.filter((x) => x !== k) : [...item.fields, k] })}
              >
                {n}
              </button>
            ))}
          </div>
          <div className="group wide">
            {item.fields.map((k) => (
              <p key={k}>{names[k]}</p>
            ))}
            <Barcode value="6901234567892" />
          </div>
        </>
      )}
    </FormSheet>
  )
}

export default function Labels() {
  const [q] = useSearchParams()
  const initial = Number(q.get('product')),
    small = useNarrow()
  const { can, settings } = useMe(),
    key = usePeripheralKey()
  const [rows, set] = useState<{ id: number; copies: string }[]>(() => (initial ? [{ id: initial, copies: '1' }] : []))
  const [warehouse, choose] = useState(''),
    [stock, byStock] = useState(false),
    [attribute, filter] = useState('')
  const [design, open] = useState(false),
    [send, show] = useState(false),
    [preview, view] = useState(false)
  const [barcode, scan] = useState('')
  const [batch, setBatch] = useState('1'),
    [page, turn] = useState(1)
  const [layout, select] = useState(() => planFor(key, 'label').layout)
  const options = settings.labels ?? []
  const template = layout ? options.find((v) => v.name === layout) : standard
  const warehouses = useGet('/warehouses', { purpose: 'stock' })
  const items = useGet(rows.length ? '/products' : null, { ids: rows.map((r) => r.id).join(','), size: 150, warehouse }, { keep: false })
  const goods = new Map<number, Row>((items.data?.rows ?? []).map((p: Row) => [p.id, p]))
  useBarcode(scan)
  const add = (p: Row) => {
    if (rows.some((r) => r.id === p.id)) toast('已经选择，可以修改份数')
    else if (rows.length >= 150) toast('一次最多 150 个单品', 'bad')
    else set([...rows, { id: p.id, copies: '1' }])
    scan('')
  }
  const variants = useGet(attribute.trim() ? '/products' : null, { attribute, size: 150 }, { keep: false })
  const addGroup = () => {
    const ids = new Set(rows.map((x) => x.id))
    const extra = (variants.data?.rows ?? []).filter((x: Row) => !ids.has(x.id))
    if (!extra.length) return toast('已选择全部匹配单品')
    if (rows.length + extra.length > 150 || variants.data!.count > 150) return toast('匹配商品较多，请缩小属性范围', 'bad')
    set([...rows, ...extra.map((p: Row) => ({ id: p.id, copies: batch || '1' }))])
  }
  const count = (r: (typeof rows)[number]) => (stock ? Math.max(0, Number(big(goods.get(r.id)?.stock).round(0, 0).toString())) : Number(r.copies))
  const total = rows.reduce((n, r) => n + count(r), 0)
  const invalid =
    goods.size !== rows.length ||
    !total ||
    total > 1000 ||
    rows.some((r) => !goods.get(r.id)?.active || !Number.isInteger(count(r)) || (!stock && !count(r)))
  const match = useGet(barcode ? '/products' : null, { code: barcode }, { keep: false })
  if (!can('stock.view')) return <Empty text="没有库存查看权限" />
  const optionsToPrint = {
    labels: rows.map((r) => ({ product: r.id, copies: stock ? 1 : Number(r.copies) })),
    warehouse: Number(warehouse) || null,
    by_stock: stock,
    layout,
  }
  return (
    <Page
      back
      title="商品标签"
      actions={
        <>
          {can('setting.edit') && platform === 'web' && !small && (
            <button className="btn" onClick={() => open(true)}>
              编辑模板
            </button>
          )}
          <Link className="btn" to="/devices">
            打印设备
          </Link>
        </>
      }
    >
      <section className="card pad stack">
        <div className="grid">
          <Field label="标签模板" hint={platform !== 'web' || small ? '在电脑网页版编辑模板' : ''}>
            <LabelPicker value={layout} select={select} />
          </Field>
          <Field label="仓库">
            <Pick empty="所有可查仓库" value={warehouse} options={warehouses.data?.rows.map((r: Row) => [r.id, r.name]) ?? []} onChange={choose} />
          </Field>
          <Field label="按属性筛选">
            <Search value={attribute} onChange={filter} placeholder="例如 蓝色" />
          </Field>
          <Field label="选单品">
            <Combo
              text=""
              placeholder="查商品、规格或条码"
              load={(q, { size }) => ['/products', { q, size, attribute }]}
              show={(p) => (
                <>
                  {p.name} {p.spec} · {p.code} <small>{Object.values(p.attributes ?? {}).join(' ')}</small>
                </>
              )}
              onPick={add}
            />
          </Field>
        </div>
        {attribute && variants.data && (
          <button className="btn" disabled={!variants.data.count} onClick={addGroup}>
            选入匹配属性的 {variants.data.count} 个单品
          </button>
        )}
        {barcode && (
          <div className="row">
            扫码 · {barcode}
            {match.data?.rows.map((p: Row) => (
              <button className="btn" key={p.id} onClick={() => add(p)}>
                添加 {p.name} {p.spec}
              </button>
            ))}
            {match.data && !match.data.count && '未找到该单品'}
          </div>
        )}
        <Toggle label="按整件库存生成" hint="不足一件的部分舍去，每次最多 1000 张" on={stock} onChange={byStock} />
        {!stock && rows.length > 0 && (
          <div className="row">
            <span>每种</span>
            <Num aria-label="统一份数" style={{ width: 80 }} places={0} value={batch} onChange={setBatch} />
            <button className="btn" disabled={!Number(batch) || Number(batch) > 1000} onClick={() => set(rows.map((r) => ({ ...r, copies: batch })))}>
              批量设置份数
            </button>
          </div>
        )}
        {rows.map((r, i) => {
          const p = goods.get(r.id)
          return (
            <div className="row" key={r.id}>
              <span style={{ flex: 1 }}>
                {p ? p.name + ' ' + p.spec : '单品 #' + r.id}
                <small className="sub">
                  {p?.barcode || p?.code} {Object.values(p?.attributes ?? {}).join(' ')}
                </small>
              </span>
              {stock && <span>{count(r)} 张</span>}
              {!stock && (
                <Num
                  aria-label="份数"
                  style={{ width: 75 }}
                  places={0}
                  value={r.copies}
                  onChange={(copies) => set(rows.map((v, j) => (j === i ? { ...v, copies } : v)))}
                />
              )}
              <button className="link" onClick={() => set(rows.filter((v) => v.id !== r.id))}>
                移除
              </button>
            </div>
          )
        })}
        {rows.length > 0 && (
          <p className={invalid ? 'bad-text' : 'soft'}>
            已选 {rows.length} 种，共 {total} 张{invalid && !items.isFetching && '。请确认单品在用，合计份数应在 1 到 1000 张之间。'}
          </p>
        )}
        <div className="row">
          <button
            className="btn"
            disabled={invalid || !template}
            onClick={() => {
              turn(1)
              view(true)
            }}
          >
            预览排版
          </button>
          {radio || can('print.cloud') ? (
            <button className="btn main" disabled={invalid || !template} onClick={() => show(true)}>
              打印所选 {rows.length} 种
            </button>
          ) : (
            <p>请使用安卓蓝牙或取得云打印权限。</p>
          )}
        </div>
      </section>
      {design && <Design onClose={() => open(false)} />}
      {preview && template && (
        <Sheet title={template.name + ' · 示意排版'} onClose={() => view(false)}>
          <p>
            {template.width} × {template.height} 毫米 · {rows.length} 种 · 共 {total} 张
          </p>
          {rows.slice((page - 1) * 8, page * 8).map((r) => {
            const p = goods.get(r.id)
            if (!p) return null
            return (
              <div className="card pad" key={p.id}>
                <span className="soft">{count(r)} 张</span>
                {template.fields.map((k) => (
                  <p key={k}>{k === 'attributes' ? Object.values(p.attributes).join(' ') : k.endsWith('_price') ? '￥' + money(p[k]) : p[k]}</p>
                ))}
                <Barcode value={p.barcode || p.code} />
              </div>
            )
          })}
          <Pager page={page} count={rows.length} size={8} onPage={turn} />
        </Sheet>
      )}
      {send && <SendSheet type="label" options={optionsToPrint} onClose={() => show(false)} />}
    </Page>
  )
}
