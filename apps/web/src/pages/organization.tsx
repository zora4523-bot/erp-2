import { useState } from 'react'
import { Link, useLocation } from 'react-router'
import { post, put, useGet, type Row } from '../api'
import { Billing, StoreField } from '../directory'
import { useMe } from '../session'
import { Badge, Empty, Field, FormSheet, Loading, Page, Search, Text, Toggle, toast } from '../ui'
import { WarehouseForm } from './manage'
import { Categories } from './products'

const kinds: Record<string, string> = {
  unit: '计量单位',
  brand: '品牌',
  category: '商品分类',
  attribute: '商品属性',
  customer: '客户分类',
  grade: '客户等级',
  supplier: '供应商分类',
}
const org: Record<string, string> = { stores: '门店', warehouses: '仓库', members: '职员', salespeople: '业务员' }

export default function Organization() {
  const directory = useLocation().pathname === '/directory'
  const { can, company } = useMe()
  const tabs = directory ? kinds : org
  const [kind, pick] = useState(directory ? 'unit' : 'stores'),
    [q, search] = useState('')
  const [form, set] = useState<Row>(),
    [categories, category] = useState(false)
  const name = tabs[kind]
  const manage = can(
    directory
      ? kind === 'supplier'
        ? 'supplier.edit'
        : ['customer', 'grade'].includes(kind)
          ? 'customer.edit'
          : 'product.edit'
      : ['stores', 'warehouses'].includes(kind)
        ? 'setting.edit'
        : 'member.edit',
  )
  const path = kind === 'category' ? '/categories' : directory ? '/directory' : '/' + kind
  const { data, error } = useGet(path, undefined, { keep: false })
  const stores = useGet(directory ? null : '/stores')
  const labels = new Map<number, string>((stores.data?.rows ?? []).map((s: Row) => [s.id, s.name]))
  const rows = (data?.rows ?? []).filter(
    (x: Row) =>
      (!directory || kind === 'category' || x.kind === kind) &&
      [x.name, x.code, x.contact, x.phone, x.address, x.note, x.pinyin, x.options?.join(' ')].some((v) => v?.toLowerCase().includes(q.toLowerCase())),
  )
  const add = () => set({ active: true, name: '', kind, options: [] })
  const edit = manage && !['members', 'category'].includes(kind)
  return (
    <Page
      title={directory ? '基础资料' : '门店仓库与人员'}
      back
      actions={
        manage &&
        !(kind === 'stores' && company.member.scopes?.stores) &&
        !(kind === 'warehouses' && company.member.warehouse_limit) &&
        (kind === 'members' ? (
          <Link className="btn main" to="/members">
            员工和权限
          </Link>
        ) : kind === 'category' ? (
          <button className="btn" onClick={() => category(true)}>
            管理分类
          </button>
        ) : (
          <button className="btn main" onClick={add}>
            新增{name}
          </button>
        ))
      }
    >
      <section className="card">
        <div className="filters">
          {Object.entries(tabs).map(([k, n]) => (
            <button
              key={k}
              className={kind === k ? 'btn main' : 'btn'}
              onClick={() => {
                pick(k)
                search('')
              }}
            >
              {n}
            </button>
          ))}
        </div>
        <div className="filters">
          <Search value={q} onChange={search} placeholder={'搜索' + name} />
          {kind === 'salespeople' && <span className="soft">业务员用于销售归属，无登录权限。</span>}
          {directory && <span className="soft">此处维护可选名称，修改后保留旧档案中的原值。</span>}
        </div>
        {error ? (
          <Empty text={error.message} />
        ) : !data ? (
          <Loading />
        ) : !rows.length ? (
          <Empty text={'暂无匹配的' + name} />
        ) : (
          rows.map((v: Row) => (
            <button key={v.id ?? v.account} disabled={!edit} className="card-row full" onClick={() => set(v)}>
              <div className="line">
                <b>
                  {v.name} {v.is_default && <Badge tone="main">默认</Badge>}
                </b>
                {v.active === false ? <Badge>停用</Badge> : <small className="soft">{v.role_name || labels.get(v.store) || (edit && '编辑')}</small>}
              </div>
              <p className="soft">
                {[v.code, v.contact, v.phone, v.address, v.options?.join(' · '), kind === 'category' && v.products + ' 个商品']
                  .filter(Boolean)
                  .join('　')}
              </p>
            </button>
          ))
        )}
      </section>
      {form &&
        (kind === 'warehouses' ? (
          <WarehouseForm w={form.id ? form : undefined} onClose={() => set(undefined)} />
        ) : (
          <RecordForm row={form} directory={directory} name={name} path={path} onClose={() => set(undefined)} />
        ))}
      {categories && <Categories onClose={() => category(false)} />}
    </Page>
  )
}

function RecordForm({ row, directory, name, path, onClose }: { row: Row; directory: boolean; name: string; path: string; onClose: () => void }) {
  const [f, set] = useState(row),
    [options, edit] = useState(row.options?.join('，') ?? '')
  const change = (k: string) => (v: unknown) => set({ ...f, [k]: v })
  return (
    <FormSheet
      title={(row.id ? '编辑' : '新增') + name}
      onClose={onClose}
      onSave={async () => {
        const body = {
          ...f,
          options: options
            .split(/[，,、\n]+/)
            .map((v: string) => v.trim())
            .filter(Boolean),
        }
        if (row.id) await put(path + '/' + row.id, body)
        else await post(path, body)
        toast('已保存' + name)
      }}
    >
      <Field label={name + '名称'} must>
        <Text value={f.name} onChange={change('name')} maxLength={60} />
      </Field>
      {directory && f.kind === 'attribute' && (
        <Field wide label="子属性" hint="用逗号或换行分隔，如 S，M，L">
          <textarea className="input" rows={4} value={options} onChange={(e) => edit(e.target.value)} />
        </Field>
      )}
      {!directory && (
        <Field label="电话">
          <Text value={f.phone ?? ''} maxLength={40} onChange={change('phone')} />
        </Field>
      )}
      {path === '/salespeople' && <StoreField value={f.store} onChange={change('store')} />}
      {path === '/stores' && (
        <>
          <Field label="联系人">
            <Text maxLength={40} value={f.contact ?? ''} onChange={change('contact')} />
          </Field>
          <Field label="地址">
            <Text maxLength={200} value={f.address ?? ''} onChange={change('address')} />
          </Field>
          <Billing value={f} update={set} />
        </>
      )}
      {row.id && <Toggle label="在用" on={f.active} onChange={change('active')} />}
    </FormSheet>
  )
}
