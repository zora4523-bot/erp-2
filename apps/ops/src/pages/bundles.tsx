import { RefreshCw, Upload } from 'lucide-react'
import { useState } from 'react'
import { refresh, useGet } from '../api'
import { time } from '../format'
import type { BundleState, VendorBundleRow, VendorBundlesResponse } from '../types'
import { ask, Badge, Empty, Field, FormSheet, Loading, Page, Sheet, Text, toast, useSubmit } from '../ui'
import {
  BUNDLE_PLATFORM_LABELS,
  BUNDLE_STATE_LABELS,
  updateBundle,
  uploadBundle,
  validateBundleTransition,
  vendorBundlesPath,
} from '../vendorApi'

/**
 * 远程下发的页面：传上打好、签好名的包（草稿），先发给几家企业试点，看着在用的人数和失败次数没问题再全部发布。
 * 撤回以后，正在用它的网页和 App 下一次调接口就退回别的版本。
 */
export function BundlesPage() {
  const data = useGet<VendorBundlesResponse>(vendorBundlesPath())
  const d = data.data
  const [selected, setSelected] = useState<VendorBundleRow | 'new' | null>(null)

  const using = (version: string) =>
    (d?.usage ?? [])
      .filter((u) => u.version === version)
      .map((u) => `${BUNDLE_PLATFORM_LABELS[u.platform] ?? u.platform} ${u.count}`)
      .join('，')

  const stateBadge = (r: VendorBundleRow) => {
    const info = BUNDLE_STATE_LABELS[r.state]
    return <Badge tone={info?.[1]}>{info?.[0] ?? r.state}</Badge>
  }

  return (
    <Page
      title="页面版本"
      sub={d ? <Badge>{`网页自带 ${d.dist} · 接口 ${d.api} 级 · App 最低 ${d.min || '不限'}`}</Badge> : undefined}
      actions={
        <>
          <button type="button" className="btn" onClick={() => data.refetch()} disabled={data.isFetching}>
            <RefreshCw size={15} />
            <span>刷新</span>
          </button>
          <button type="button" className="btn main" onClick={() => setSelected('new')}>
            <Upload size={15} />
            <span>上传页面</span>
          </button>
        </>
      }
    >
      <div className="card">
        {data.error ? (
          <Empty text={data.error.message}>
            <button type="button" className="btn" onClick={() => data.refetch()}>
              重试
            </button>
          </Empty>
        ) : !d ? (
          <Loading />
        ) : !d.rows.length ? (
          <Empty text="还没有上传过页面" />
        ) : (
          <div className="v-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>版本</th>
                  <th>状态</th>
                  <th>签名</th>
                  <th>服务器</th>
                  <th>要求</th>
                  <th>在用</th>
                  <th className="r">失败</th>
                  <th>上传</th>
                </tr>
              </thead>
              <tbody>
                {d.rows.map((r) => (
                  <tr key={r.version} className="tap" onClick={() => setSelected(r)}>
                    <td>
                      <b>{r.version}</b>
                      {r.note && <span className="v-sub">{r.note}</span>}
                    </td>
                    <td>
                      {stateBadge(r)}
                      {r.state === 'pilot' && (
                        <span className="v-sub">企业 {r.companies.join('、')}</span>
                      )}
                    </td>
                    <td>{r.signed ? '有' : <Badge tone="warn">没签名</Badge>}</td>
                    <td>{r.server || <span className="mute">测试包</span>}</td>
                    <td>{`外壳 ${r.min_native} · 接口 ${r.api}`}</td>
                    <td>{using(r.version) || <span className="mute">无</span>}</td>
                    <td className="r">{r.failures ? <Badge tone="bad">{r.failures}</Badge> : 0}</td>
                    <td>
                      {time(r.created_at)}
                      <span className="v-sub">{r.created_by}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {selected === 'new' ? (
        <UploadBundleSheet onClose={() => setSelected(null)} />
      ) : (
        selected && (
          <BundleDetailSheet
            bundle={selected}
            using={using(selected.version)}
            onClose={() => setSelected(null)}
          />
        )
      )}
    </Page>
  )
}

function UploadBundleSheet({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [note, setNote] = useState('')

  return (
    <FormSheet
      title="上传页面"
      save="上传"
      onClose={onClose}
      onSave={async () => {
        if (!file) throw new Error('请选择打好的页面包（.zip）')
        const r = await uploadBundle(file, note)
        toast(`已上传 ${r.version}，现在是草稿，试点或发布后才有人用`)
      }}
    >
      <p className="wide soft">用 make bundle 打包、离线签名后，选 .lab 里的 bundle-版本号.zip。</p>
      <Field label="页面包" must wide>
        <input
          className="input"
          type="file"
          accept=".zip,application/zip"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
      </Field>
      <Field label="备注" wide>
        <Text value={note} maxLength={200} placeholder="这一版改了什么" onChange={setNote} />
      </Field>
    </FormSheet>
  )
}

/** 一个版本：看详情，改状态。全部发布需确认并填写原因；撤回需危险确认，不强制要求原因。 */
function BundleDetailSheet({
  bundle,
  using,
  onClose,
}: {
  bundle: VendorBundleRow
  using: string
  onClose: () => void
}) {
  const [ids, setIds] = useState<string>((bundle.companies ?? []).join(', '))
  const [note, setNote] = useState(bundle.note ?? '')
  const [reason, setReason] = useState('')

  const [move, busy] = useSubmit(async (to: BundleState) => {
    const trimmedReason = reason.trim()
    const check = validateBundleTransition(to, ids, trimmedReason)
    if (check.error) throw new Error(check.error)

    if (
      to === 'live' &&
      !(await ask({
        title: `把 ${bundle.version} 发布给所有企业？`,
        body: '网页在换页时、App 在下次打开时换上这一版。',
        ok: '全部发布',
      }))
    ) {
      return
    }
    if (
      to === 'withdrawn' &&
      !(await ask({
        title: `撤回 ${bundle.version}？`,
        body: '正在用这一版的网页和 App 会马上退回别的版本。',
        ok: '撤回',
        danger: true,
      }))
    ) {
      return
    }

    await updateBundle(bundle.version, {
      state: to,
      note: note.trim(),
      ...(to === 'pilot' ? { companies: check.companies } : {}),
      ...(trimmedReason ? { reason: trimmedReason } : {}),
    })
    await refresh()
    toast(
      to === 'pilot'
        ? `已发给 ${check.companies.length} 家企业试点`
        : to === 'live'
          ? '已全部发布'
          : to === 'withdrawn'
            ? '已撤回'
            : '已改回草稿',
    )
    onClose()
  })

  const act = (to: BundleState, name: string, tone = '') =>
    bundle.state !== to && (
      <button type="button" className={`btn ${tone}`} disabled={busy} onClick={() => move(to)}>
        {name}
      </button>
    )

  return (
    <Sheet
      title={`页面 ${bundle.version}`}
      wide
      onClose={onClose}
      foot={
        <>
          {act('draft', '改回草稿')}
          {act('withdrawn', '撤回', 'danger')}
          <span className="push" />
          <button type="button" className="btn" disabled={busy} onClick={() => move('pilot')}>
            {bundle.state === 'pilot' ? '改试点企业' : '试点'}
          </button>
          {act('live', '全部发布', 'main')}
        </>
      }
    >
      <dl className="facts" style={{ padding: 0 }}>
        <div>
          <dt>状态</dt>
          <dd>{BUNDLE_STATE_LABELS[bundle.state]?.[0] ?? bundle.state}</dd>
        </div>
        <div>
          <dt>签名</dt>
          <dd>{bundle.signed ? '有' : '没签名'}</dd>
        </div>
        <div>
          <dt>服务器</dt>
          <dd>{bundle.server || '测试包，不限'}</dd>
        </div>
        <div>
          <dt>要求</dt>
          <dd>{`外壳 ${bundle.min_native} 级、接口 ${bundle.api} 级`}</dd>
        </div>
        <div>
          <dt>大小</dt>
          <dd>{Math.ceil(bundle.size / 1024)} KB</dd>
        </div>
        <div>
          <dt>失败</dt>
          <dd>{bundle.failures} 次</dd>
        </div>
        <div>
          <dt>在用</dt>
          <dd>{using || '没人在用'}</dd>
        </div>
        <div>
          <dt>上传</dt>
          <dd>{`${time(bundle.created_at)} ${bundle.created_by}`}</dd>
        </div>
        <div>
          <dt>最后改动</dt>
          <dd>{time(bundle.changed_at)}</dd>
        </div>
      </dl>

      <div className="grid" style={{ marginTop: 12 }}>
        <Field label="试点企业编号" wide hint="企业列表里的编号，多家用逗号隔开；撤回时不校验此栏">
          <Text value={ids} onChange={setIds} />
        </Field>
        <Field label="备注" wide>
          <Text value={note} maxLength={200} onChange={setNote} />
        </Field>
        <Field label="变更原因" wide hint="全部发布时必填；撤回、草稿或试点时选填">
          <Text
            value={reason}
            maxLength={200}
            placeholder="例如：试点 3 天无异常，全量发布"
            onChange={setReason}
          />
        </Field>
      </div>
    </Sheet>
  )
}
