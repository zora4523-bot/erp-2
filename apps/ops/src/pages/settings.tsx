import { History, Pencil, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { ApiError, useGet } from '../api'
import { time } from '../format'
import type { VendorConfigHistoryRow, VendorConfigItem, VendorPaged } from '../types'
import { Badge, Empty, Field, FormSheet, Loading, Page, Pager, Sheet, Text, toast } from '../ui'
import {
  conflictMessage,
  getVendorConfigMeta,
  updateVendorConfig,
  validateConfigUpdate,
  vendorConfigHistoryPath,
  vendorConfigPath,
} from '../vendorApi'

export function SettingsPage() {
  const data = useGet<{ rows: VendorConfigItem[] }>(vendorConfigPath())
  const items = data.data?.rows ?? []
  // 仅保存正在编辑/查看的配置键，从最新列表中实时读取 version，避免 409 后卡在旧快照
  const [editingKey, setEditingKey] = useState<string | null>(null)
  const [historyKey, setHistoryKey] = useState<string | null>(null)

  const editing = editingKey ? (items.find((x) => x.key === editingKey) ?? null) : null
  const historyOf = historyKey ? (items.find((x) => x.key === historyKey) ?? null) : null

  return (
    <Page
      title="软件配置"
      sub={<Badge>白名单配置</Badge>}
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
          {items.map((item) => {
            const meta = getVendorConfigMeta(item.key)
            return (
              <article key={item.key} className="v-config-card">
                <div className="v-config-meta">
                  <div className="v-config-head">
                    <b>{meta.label}</b>
                    {meta.label !== item.key && <span className="v-config-key">{item.key}</span>}
                    <Badge>v{item.version}</Badge>
                  </div>
                  {meta.description && (
                    <p className="soft" style={{ fontSize: 13, marginTop: 4 }}>
                      {meta.description}
                    </p>
                  )}
                  <div className="v-config-val">{item.value === '' ? '（空）' : item.value}</div>
                  <div className="v-sub" style={{ marginTop: 6 }}>
                    {item.updated_at ? `最近更新：${time(item.updated_at)}` : '使用默认值'}
                    {item.updated_by_name ? ` · 操作人：${item.updated_by_name}` : ''}
                  </div>
                </div>
                <div className="v-config-actions">
                  <button type="button" className="btn" onClick={() => setHistoryKey(item.key)}>
                    <History size={15} />
                    <span>历史记录</span>
                  </button>
                  <button type="button" className="btn main" onClick={() => setEditingKey(item.key)}>
                    <Pencil size={15} />
                    <span>编辑</span>
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}

      {editing && (
        <ConfigEditSheet
          item={editing}
          onConflict={async () => {
            await data.refetch()
          }}
          onClose={() => setEditingKey(null)}
        />
      )}

      {historyOf && (
        <ConfigHistorySheet
          item={historyOf}
          onClose={() => setHistoryKey(null)}
        />
      )}
    </Page>
  )
}

function ConfigEditSheet({
  item,
  onConflict,
  onClose,
}: {
  item: VendorConfigItem
  onConflict: () => Promise<void>
  onClose: () => void
}) {
  const meta = getVendorConfigMeta(item.key)
  const [value, setValue] = useState(item.value)
  const [reason, setReason] = useState('')
  const [conflict, setConflict] = useState<string | null>(null)

  return (
    <FormSheet
      title={`编辑配置 — ${meta.label}`}
      save="保存配置"
      onClose={onClose}
      onSave={async () => {
        const payload = { value, version: item.version, reason: reason.trim() }
        const err = validateConfigUpdate(payload)
        if (err) throw new Error(err)
        try {
          await updateVendorConfig(item.key, payload)
          setConflict(null)
          toast(`${meta.label}已更新，客户页面最多 5 分钟后看到`)
        } catch (e) {
          if (e instanceof ApiError && e.status === 409) {
            const msg = conflictMessage(e.message)
            setConflict(msg)
            toast(msg, 'bad')
            await onConflict()
            return false
          }
          throw e
        }
      }}
    >
      {conflict && (
        <div className="wide v-banner-bad" role="alert">
          <span>
            {conflict}（当前最新：v{item.version}，值：{item.value === '' ? '（空）' : item.value}）
          </span>
        </div>
      )}

      <p className="wide soft">
        配置键：<span className="v-mono">{item.key}</span> · 当前版本：v{item.version}
      </p>
      {meta.description && <p className="wide soft">{meta.description}</p>}

      <Field label="配置值" wide>
        {meta.multiline ? (
          <textarea
            className="input"
            maxLength={meta.maxLength}
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        ) : (
          <Text value={value} maxLength={meta.maxLength} onChange={setValue} />
        )}
      </Field>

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
  const meta = getVendorConfigMeta(item.key)
  const [page, setPage] = useState(1)
  const q = useGet<VendorPaged<VendorConfigHistoryRow>>(
    vendorConfigHistoryPath(item.key, page),
    undefined,
    { keep: false },
  )
  const rows = q.data?.rows ?? []

  return (
    <Sheet
      title={`变更历史 — ${meta.label}`}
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
                  <td className="soft" style={{ whiteSpace: 'nowrap' }}>{time(h.at)}</td>
                  <td className="v-mono soft v-long pre">
                    {h.old_value ?? '—'} → {h.new_value}
                  </td>
                  <td>{h.actor_name || (h.actor != null ? `ID ${h.actor}` : '—')}</td>
                  <td className="v-long">{h.reason || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pager page={q.data.page} size={q.data.size} count={q.data.count} onPage={setPage} />
        </div>
      )}
    </Sheet>
  )
}
