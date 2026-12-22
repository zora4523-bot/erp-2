import { History, Pencil, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useGet } from '../../api'
import { time } from '../../format'
import { Badge, Empty, Field, FormSheet, Loading, Page, Sheet, Text, Toggle, toast } from '../../ui'
import {
  updateVendorConfig,
  validateConfigUpdate,
  vendorConfigHistoryPath,
  vendorConfigPath,
} from '../api'
import type { VendorConfigHistoryRow, VendorConfigItem } from '../types'

function normalizeConfigList(
  raw: { rows?: VendorConfigItem[]; items?: VendorConfigItem[] } | VendorConfigItem[] | undefined,
): VendorConfigItem[] {
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  return raw.rows ?? raw.items ?? []
}

function normalizeHistoryList(
  raw: { rows?: VendorConfigHistoryRow[] } | VendorConfigHistoryRow[] | undefined,
): VendorConfigHistoryRow[] {
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  return raw.rows ?? []
}

export function SettingsPage() {
  const data = useGet<{ rows?: VendorConfigItem[]; items?: VendorConfigItem[] } | VendorConfigItem[]>(
    vendorConfigPath(),
  )
  const items = normalizeConfigList(data.data)
  const [editing, setEditing] = useState<VendorConfigItem | null>(null)
  const [historyOf, setHistoryOf] = useState<VendorConfigItem | null>(null)

  return (
    <Page
      title="系统设置"
      sub={<Badge>5 项白名单配置</Badge>}
      actions={
        <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
          <RefreshCw size={15} />
          <span>刷新</span>
        </button>
      }
    >
      {data.error ? (
        <Empty text={data.error.message}>
          <button type="button" className="btn" onClick={() => data.refetch()}>
            重试
          </button>
        </Empty>
      ) : !data.data ? (
        <Loading />
      ) : !items.length ? (
        <Empty text="暂无可编辑的白名单配置项" />
      ) : (
        <div className="v-config-list">
          {items.map((item) => (
            <article key={item.key} className="v-config-card">
              <div className="v-config-meta">
                <div>
                  <b>{item.label || item.key}</b>
                  <span className="v-config-key">{item.key}</span>
                  <span style={{ marginLeft: 8 }}>
                    <Badge>v{item.version}</Badge>
                  </span>
                </div>
                {item.description && (
                  <p className="soft" style={{ fontSize: 13, marginTop: 4 }}>
                    {item.description}
                  </p>
                )}
                <div className="v-config-val">{item.value === '' ? '（空）' : item.value}</div>
                <div className="v-sub" style={{ marginTop: 6 }}>
                  {item.updated_at ? `最近更新：${time(item.updated_at)}` : '使用默认值'}
                  {item.updated_by ? ` · 操作人：${item.updated_by}` : ''}
                </div>
              </div>
              <div className="v-config-actions">
                <button type="button" className="btn" onClick={() => setHistoryOf(item)}>
                  <History size={15} />
                  <span>历史记录</span>
                </button>
                <button type="button" className="btn main" onClick={() => setEditing(item)}>
                  <Pencil size={15} />
                  <span>编辑</span>
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {editing && (
        <ConfigEditSheet
          item={editing}
          onClose={() => setEditing(null)}
        />
      )}

      {historyOf && (
        <ConfigHistorySheet
          item={historyOf}
          onClose={() => setHistoryOf(null)}
        />
      )}
    </Page>
  )
}

function ConfigEditSheet({ item, onClose }: { item: VendorConfigItem; onClose: () => void }) {
  const isBool = item.value_type === 'boolean'
  const [value, setValue] = useState(item.value)
  const [reason, setReason] = useState('')

  return (
    <FormSheet
      title={`编辑配置 — ${item.label || item.key}`}
      save="保存配置"
      onClose={onClose}
      onSave={async () => {
        const payload = { value, version: item.version, reason: reason.trim() }
        const err = validateConfigUpdate(payload)
        if (err) throw new Error(err)
        await updateVendorConfig(item.key, payload)
        toast(`配置 ${item.key} 已更新`)
      }}
    >
      <p className="wide soft">
        配置键：<span className="v-mono">{item.key}</span> · 当前版本：v{item.version}
      </p>
      {item.description && <p className="wide soft">{item.description}</p>}

      {isBool ? (
        <div className="wide">
          <Toggle
            label="启用此配置"
            hint="保存后立即按新值生效"
            on={value === 'true' || value === '1'}
            onChange={(on) => setValue(on ? 'true' : 'false')}
          />
        </div>
      ) : (
        <Field label="配置值" wide>
          {item.value_type === 'json' ? (
            <textarea
              className="input v-mono"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          ) : (
            <Text value={value} onChange={setValue} />
          )}
        </Field>
      )}

      <Field label="变更原因" must wide hint="将写入配置变更历史与操作审计">
        <Text
          value={reason}
          maxLength={200}
          placeholder="请填写本次修改原因"
          onChange={setReason}
        />
      </Field>
    </FormSheet>
  )
}

function ConfigHistorySheet({ item, onClose }: { item: VendorConfigItem; onClose: () => void }) {
  const q = useGet<{ rows?: VendorConfigHistoryRow[] } | VendorConfigHistoryRow[]>(
    vendorConfigHistoryPath(item.key),
    undefined,
    { keep: false },
  )
  const rows = normalizeHistoryList(q.data)

  return (
    <Sheet
      title={`变更历史 — ${item.label || item.key}`}
      wide
      onClose={onClose}
      foot={
        <>
          <span className="v-mono soft">{item.key}</span>
          <span className="push" />
          <button type="button" className="btn" onClick={onClose}>
            关闭
          </button>
        </>
      }
    >
      {q.error ? (
        <Empty text={q.error.message}>
          <button type="button" className="btn" onClick={() => q.refetch()}>
            重试
          </button>
        </Empty>
      ) : !q.data ? (
        <Loading />
      ) : !rows.length ? (
        <Empty text="暂无变更历史" />
      ) : (
        <div className="v-table-wrap">
          <table>
            <thead>
              <tr>
                <th>版本</th>
                <th>时间</th>
                <th>旧值 → 新值</th>
                <th>操作人</th>
                <th>原因</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.id}>
                  <td><Badge>v{h.version}</Badge></td>
                  <td className="soft" style={{ whiteSpace: 'nowrap' }}>{time(h.created_at)}</td>
                  <td className="v-mono soft">
                    {h.old_value ?? '—'} → {h.new_value}
                  </td>
                  <td>{h.actor_name || (h.actor_id != null ? `ID ${h.actor_id}` : '—')}</td>
                  <td>{h.reason || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Sheet>
  )
}
