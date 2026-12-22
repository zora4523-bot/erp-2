import { createContext, useContext, useEffect, useId } from 'react'
import { useGet, type Row } from './api'
import { useMe } from './session'
import { Field, Pick, Text } from './ui'

/** 共用同一套带符号的人员编号，保留停用人员用于历史筛选。 */
export function useStaff(enabled = true, includeSales = true): Row[] {
  const members = useGet(enabled ? '/members' : null)
  const sales = useGet(enabled && includeSales ? '/salespeople' : null)
  if (!enabled) return []
  return [
    ...(includeSales ? sales.data?.rows ?? [] : []).map((x: Row) => ({ account: x.id, name: x.name + ' · 业务员', active: x.active })),
    ...(members.data?.rows ?? []).map((x: Row) => ({ account: x.account, name: x.name + ' · 职员', active: x.active })),
  ]
}

export function usePeople(enabled = true, current?: number | null) {
  const staff = useStaff(enabled)
  const choices: [number, string][] = staff.filter(x => x.active).map(x => [x.account, x.name])
  if (current && !choices.some(([id]) => id === current)) {
    const old = staff.find(r => r.account === current)
    choices.push([current, old ? old.name + '（已停用）' : '原经办人（当前不可选）'])
  }
  return choices
}

export function StoreField({ value, onChange }: { value?: number | null; onChange: (v: number | null) => void }) {
  const { data } = useGet('/stores')
  const limited = !!useMe().company.member.scopes?.stores
  const options = (data?.rows ?? []).filter((r: Row) => r.active || r.id === value)
  const only = limited && options.length === 1 && options[0].active ? options[0].id : null
  useEffect(() => {
    if (!value && only) onChange(only)
  }, [value, only, onChange])
  return (
    <Field label="所属门店">
      <Pick
        value={value}
        empty={limited ? value || only ? undefined : '请选择门店' : '未指定'}
        onChange={(v) => onChange(Number(v) || null)}
        options={options.map((r: Row) => [r.id, r.name + (r.active ? '' : '（已停用）')])}
      />
    </Field>
  )
}

export function useOptions() {
  const query = useGet('/directory', undefined, { stale: 60_000 })
  const enabled: Row[] = (query.data?.rows ?? []).filter((v: Row) => v.active)
  return (kind: string) => enabled.filter((v) => v.kind === kind)
}

export function Choice({
  kind,
  value,
  onChange,
  placeholder,
  maxLength = 60,
}: {
  kind: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  maxLength?: number
}) {
  const list = useId(),
    options = useOptions()(kind)
  return (
    <>
      <Text value={value} onChange={onChange} maxLength={maxLength} list={list} placeholder={placeholder} />
      <datalist id={list}>
        {options.map((x) => (
          <option key={x.id} value={x.name} />
        ))}
      </datalist>
    </>
  )
}

export function Billing({ value, update }: { value: Row; update: (v: Row) => void }) {
  return (
    <details className="group wide">
      <summary>银行与开票资料</summary>
      <div className="grid">
        {Object.entries({
          bank: '开户行',
          account_name: '账户名称',
          bank_account: '银行账号',
          tax_id: '税号',
          invoice_title: '发票抬头',
          invoice_address: '开票地址',
          invoice_phone: '开票电话',
          email: '电子邮箱',
        }).map(([k, n]) => (
          <Field key={k} label={n}>
            <Text
              value={value[k] ?? ''}
              onChange={(v) => update({ ...value, [k]: v })}
              maxLength={({ tax_id: 40, invoice_phone: 40, invoice_address: 200, bank_account: 80 } as Row)[k] ?? 100}
            />
          </Field>
        ))}
      </div>
    </details>
  )
}

export const FieldPage = createContext('')

export function requiredField(page: string, key: string) {
  return ['product', 'qty', 'warehouse', 'party', 'date', 'secondary'].includes(key) || (page === 'goods' && key === 'unit')
}

export function useFields(page?: string) {
  const { settings } = useMe()
  const inherited = useContext(FieldPage)
  const field = (key: string) => settings.fields?.[(page ?? inherited) + '.' + key] ?? settings.fields?.[key]
  return {
    label: (key: string, fallback: string) => field(key)?.label || fallback,
    visible: (key: string) => requiredField(page ?? inherited, key) || !field(key)?.hidden,
  }
}
