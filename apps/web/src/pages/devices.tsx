import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { device, input, radio, type LinkState, type Peer, type Transport } from '../android'
import { api, ApiError, newKey, post, put, refresh, useGet, type Row } from '../api'
import { desktop, prefs } from '../desktop'
import { time } from '../format'
import { KINDS } from '../kinds'
import { initialPda, planFor, readOption, useBarcode, usePeripheralKey, type PrinterPlan } from '../peripherals'
import { type Settings, useMe } from '../session'
import { ask, Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Sheet, Text, Toggle, toast, useSame, useSubmit } from '../ui'

const PrinterPairs = lazy(() => import('./desktop-print').then((m) => ({ default: m.PrinterPairs })))

function Handheld() {
  const key = usePeripheralKey() + 'pda'
  const [config, set] = useState(() => readOption(key, initialPda)),
    [value, show] = useState('')
  const [saved, commit] = useState(config)
  useBarcode(show, true, false, saved)
  const [save, busy] = useSubmit(async () => {
    await input!.listen(config)
    prefs.setItem(key, JSON.stringify(config))
    commit(config)
    show('')
    toast(config.enabled ? '已启用，请扫描测试' : '已关闭')
  })
  return (
    <section className="card pad stack">
      <h2>手持机 · PDA</h2>
      <Toggle
        on={config.enabled}
        onChange={(enabled) => set({ ...config, enabled })}
        label="接收前台扫码广播"
        hint="按设备的扫描设置填写。只在扫码页和测试页接收，核对商品后再保存。"
      />
      {config.enabled && (
        <div className="grid">
          <Field wide label="广播动作 Action" hint="请在手持机中设置自定义动作，不使用 android. 或 com.android. 开头的系统名称">
            <Text placeholder="例如 com.vendor.SCAN" value={config.action} onChange={(action) => set({ ...config, action })} />
          </Field>
          <Field label="结果字段 Extra">
            <Text placeholder="例如 barcode" value={config.extra} onChange={(extra) => set({ ...config, extra })} />
          </Field>
          <Field label="字节编码">
            <Pick
              options={[
                ['UTF-8', 'UTF-8'],
                ['GB18030', 'GBK / GB18030'],
              ]}
              value={config.encoding}
              onChange={(encoding) => set({ ...config, encoding })}
            />
          </Field>
        </div>
      )}
      <div className="row">
        <button className="btn" disabled={busy} onClick={() => save()}>
          保存扫码设置
        </button>
        <span className="soft wrap" aria-live="polite">
          {value && '收到 ' + value}
        </span>
      </div>
    </section>
  )
}

const available = (s: LinkState, peer?: Peer) => peer && s.connected && s.transport === peer.transport && s.address === peer.address
type Options = { plan: PrinterPlan; update: (change: Partial<PrinterPlan>) => void }

async function disconnect() {
  try {
    await radio?.disconnect()
    return true
  } catch {
    toast('断开失败，请检查系统蓝牙状态', 'bad')
    return false
  }
}

function Bluetooth({ plan, update }: Options) {
  const [transport, choose] = useState<Transport>(plan.peer?.transport ?? 'classic')
  const [peers, setPeers] = useState<Peer[]>(),
    [status, mark] = useState<LinkState>({ connected: false })
  const current = useRef('')
  useEffect(() => {
    const h = radio!.addListener('status', mark)
    void radio!.status().then(mark).catch(() => {})
    return () => {
      void h.then((value) => value.remove())
      const operation = current.current
      current.current = ''
      if (operation) void radio!.disconnect({ operation }).catch(() => {})
    }
  }, [])
  const connected = available(status, plan.peer)
  const active: Peer | undefined = status.connected && status.address && status.transport
    ? { address: status.address, name: status.name || status.address, transport: status.transport }
    : undefined
  const [work, running] = useSubmit(async (action: 'scan' | 'test' | Peer) => {
    if (action === 'test') {
      const test =
        plan.protocol === 'escpos'
          ? '\x1b@\x1c&\x1d!\x00ERP2 / ESC-POS TEST 123\n\n\n\n'
          : plan.protocol === 'tspl'
            ? 'SIZE 50 mm,35 mm\r\nCLS\r\nTEXT 12,10,"3",0,1,1,"ERP2 TEST 123"\r\nPRINT 1,1\r\n'
            : '^XA^FO24,24^A0N,32,24^FDERP2 TEST 123^FS^XZ'
      await transmit(plan, btoa(test))
      toast('已发送测试页，请检查纸张和内容')
      return
    }
    const operation = (current.current = newKey())
    try {
      if (action === 'scan') {
        if (active && !(await ask({ title: '断开当前设备并重新搜索？', body: active.name, ok: '断开并搜索' }))) return
        if (current.current !== operation) return
        setPeers(undefined)
        const result = await radio!.discover({ transport, operation })
        if (operation === current.current) setPeers(result.devices)
        return
      }
      const next = available(status, action) ? await radio!.status() : await radio!.connect({ ...action, operation })
      if (operation !== current.current) return
      if (!available(next, action)) throw new ApiError(422, '连接已断开，请重新连接')
      choose(action.transport)
      const saved = available(next, plan.peer) && plan.channel && next.channels?.includes(plan.channel)
      update({ peer: action, channel: saved ? plan.channel : next.channels?.length === 1 ? next.channels[0] : undefined })
      mark(next)
    } catch (error) {
      if (operation === current.current) toast(error instanceof Error ? error.message : '蓝牙操作未完成', 'bad')
    } finally {
      if (current.current === operation) current.current = ''
    }
  })
  const [acknowledge] = useSubmit(() => radio!.acknowledge())
  const busy = running || !!status.busy
  return (
    <div className="group wide stack">
      {active && !connected && (
        <div className="line">
          <span>已连接 {active.name} · {active.transport === 'ble' ? 'BLE' : '串口'}</span>
          <button className="btn" disabled={busy} onClick={() => work(active)}>使用当前连接</button>
        </div>
      )}
      {status.interrupted && (
        <p className="bad" role="alert">
          上次传输被中断，请先核对出纸，避免重复打印。
          <button type="button" className="link" onClick={() => acknowledge()}>已核对</button>
        </p>
      )}
      <div className="row">
        <Pick
          aria-label="蓝牙类型"
          value={transport}
          onChange={(v) => {
            choose(v as Transport)
            setPeers(undefined)
          }}
          disabled={busy}
          options={[
            ['classic', '经典蓝牙 · 串口'],
            ['ble', '低功耗蓝牙 · BLE'],
          ]}
        />
        <button className="btn" disabled={busy} onClick={() => work('scan')}>
          {busy ? '操作中…' : '发现设备'}
        </button>
        {(busy || status.connected) && (
          <button className="link" onClick={() => disconnect()}>
            {status.sending ? '停止发送' : busy ? '取消连接或搜索' : '断开'}
          </button>
        )}
      </div>
      <Field label="传输模式" hint="串口每 256 字节一包，BLE 每 20 字节一包。缺字时请降低发送速度。">
        <Pick
          value={plan.pacing}
          options={[
            [0, '极速 · 连续发送'],
            [10, '兼容 · 间隔 10 毫秒'],
            [30, '慢速 · 间隔 30 毫秒'],
          ]}
          onChange={(v) => update({ pacing: Number(v) as PrinterPlan['pacing'] })}
        />
      </Field>
      {(peers || plan.peer) && (
        <button
          className="link"
          disabled={busy}
          onClick={async () => {
            if (!(await disconnect())) return
            setPeers(undefined)
            mark({ connected: false })
            update({ peer: undefined, channel: undefined })
          }}
        >
          重置设备列表
        </button>
      )}
      <p className="soft">
        请开启蓝牙和打印机。Android 11 及以下发现新设备需要系统位置权限，新系统需要附近设备权限。连接异常时先断开其他手机，再核对设备协议。
      </p>
      <details>
        <summary>连接与出纸排查</summary>
        <p>经典蓝牙可先在系统蓝牙设置完成配对。BLE 打印机请选择低功耗蓝牙，按设备说明选择打印通道。</p>
        <p>未发现时检查附近设备权限，旧系统还需打开位置服务。断开其他设备的占用后重新搜索。</p>
        <p>先发送测试页。乱码时核对指令集、中文字体和纸宽，缺字时改为兼容或慢速。发送中断后先核对出纸，避免重打。</p>
      </details>
      {plan.peer && (
        <div className="row">
          <Badge tone={connected ? 'ok' : 'mute'}>{connected ? '已连接' : '未连接'}</Badge>
          <b>{plan.peer.name}</b>
          {plan.peer.address}
          {connected ? (
            <button className="btn" disabled={busy || (status.transport === 'ble' && !plan.channel)} onClick={() => work('test')}>
              测试打印
            </button>
          ) : (
            <button className="btn" disabled={busy} onClick={() => work(plan.peer!)}>
              连接所选设备
            </button>
          )}
        </div>
      )}
      {connected && status.transport === 'ble' && (
        <Field label="写入通道" hint="请核对设备说明中的服务和写入通道">
          <Pick
            value={plan.channel}
            empty="请选择写入通道"
            options={(status.channels ?? []).map((id) => [
              id,
              id
                .split('/')
                .map((uuid) => uuid.replace(/-0000-1000-8000-00805f9b34fb$/, ''))
                .join(' / '),
            ])}
            onChange={(channel) => update({ channel })}
          />
        </Field>
      )}
      {peers && !peers.length && <p className="soft">未发现可用打印机，请检查是否可被搜索或先在系统中配对。</p>}
      {peers?.map((p) => (
        <div className="line" key={p.address}>
          <span>
            {p.name}
            {p.paired && ' · 已配对'}
            <small className="sub">{p.address}</small>
          </span>
          <button className="btn" disabled={busy || !!(connected && available(status, p))} onClick={() => work(p)}>
            {available(status, p) ? (connected ? '已连接' : '选用') : '连接'}
          </button>
        </div>
      ))}
    </div>
  )
}

async function transmit(plan: PrinterPlan, data: string) {
  const { peer, channel } = plan
  if (!peer || !radio) throw new ApiError(422, '请先配对蓝牙打印机')
  let state = await radio.status()
  if (!available(state, peer)) state = await radio.connect(peer)
  if (peer.transport === 'ble' && (!channel || !state.channels?.includes(channel))) throw new ApiError(422, '请连接设备并选择正确的写入通道')
  await radio.send({ address: peer.address, transport: peer.transport, channel, data, pacing: plan.pacing })
}

function Boxes() {
  const { can } = useMe()
  const { data, error } = useGet('/print/boxes', undefined, { every: 20000 })
  const [pair, set] = useState(''),
    [name, rename] = useState('')
  const [change, busy] = useSubmit(async (id?: number) => {
    if (id) {
      if (!(await ask({ title: '停用这台盒子？', body: '确认没有正在发送的任务后再停用。', ok: '停用', danger: true }))) return
      await post(`/print/boxes/${id}/disable`)
    } else {
      await post('/print/boxes', { pair, name })
      set('')
      rename('')
    }
    await refresh()
    toast(id ? '已停用' : '已绑定')
  })
  const [scan, scanning] = useSubmit(async () => {
    const p = await device?.scan({ maxLength: 160 })
    if (p?.code) set(p.code)
  })
  return (
    <section className="card pad stack">
      <h2>云打印盒子</h2>
      {error && <p className="bad">{error.message}</p>}
      {data?.rows.map((v: Row) => (
        <div className="line" key={v.id}>
          <span>
            <Badge tone={v.online ? 'ok' : 'mute'}>{v.online ? '在线' : '离线'}</Badge> {v.name}{' '}
            <small className="soft">{v.seen && time(v.seen)}</small>
          </span>
          {can('setting.edit') && (
            <button className="link" disabled={busy} onClick={() => change(v.id)}>
              停用
            </button>
          )}
        </div>
      ))}
      {can('setting.edit') && (
        <details className="group">
          <summary>绑定接收端</summary>
          <div className="stack">
            <p className="soft">在电脑上启动本企业的打印接收程序，扫描或输入首次运行时生成的配对码。</p>
            <Field label="设备名">
              <Text value={name} maxLength={50} onChange={rename} />
            </Field>
            <Field label="配对码">
              <Text value={pair} autoCapitalize="none" autoComplete="off" onChange={set} />
            </Field>
            <div className="row">
              {device && (
                <button className="btn" disabled={busy || scanning} onClick={() => scan()}>
                  扫码
                </button>
              )}
              <button className="btn main" disabled={!name || !pair || busy || scanning} onClick={() => change()}>
                绑定
              </button>
            </div>
          </div>
        </details>
      )}
    </section>
  )
}

const STATES: Record<string, string> = {
  queued: '排队中',
  claimed: '已领取',
  sent: '已发送',
  failed: '失败',
  expired: '未领取过期',
  unknown: '回执未知',
}
function Jobs({ doc }: { doc?: number }) {
  const [page, go] = useState(1),
    [version, tick] = useState(0),
    same = useSame<string>()
  const { data, error, refetch } = useGet<Row>(
    '/print/jobs',
    { page, doc },
    { keep: false, every: (v) => (v?.rows.some((r: Row) => ['queued', 'claimed'].includes(r.state)) ? 3500 : false) },
  )
  const [repeat, pending] = useSubmit(async (r: Row) => {
    if (!(await ask({ title: '确认再次发送？', body: `原任务 #${r.id}，${r.name}，共 ${r.copies} 份。请先检查实际出纸，避免重复。`, ok: '重打' })))
      return
    await post(`/print/jobs/${r.id}/repeat`, { key: same([r.id, version], newKey) })
    tick(version + 1)
    toast('已提交重打')
    await refetch()
  })
  return (
    <section className="card">
      <h2>
        {doc ? '本单云打印记录' : '云打印记录'}
        <button className="link" onClick={() => refetch()}>
          刷新
        </button>
      </h2>
      {error && <p>{error.message}</p>}
      {data && !data.count && <Empty text="暂无任务" />}
      {data?.rows.map((r: Row) => (
        <div key={r.id} className="card-row">
          <div className="line">
            <span>
              #{r.id} {r.name} · {r.copies} 份
            </span>
            <Badge tone={r.state === 'sent' ? 'ok' : 'warn'}>{STATES[r.state]}</Badge>
          </div>
          <div className="line">
            <small className="soft">
              {time(r.created_at)} · {r.protocol.toUpperCase()} {r.note}
            </small>
            {r.state !== 'queued' && r.state !== 'claimed' && (
              <button className="btn tiny" disabled={pending} onClick={() => repeat(r)}>
                重打
              </button>
            )}
          </div>
        </div>
      ))}
      {data && <Pager page={page} count={data.count} size={data.size} onPage={go} />}
      <div className="card-row soft">已发送仅表示接收端交给了打印设备。回执未知时，请核对实际出纸后再决定是否重打。</div>
    </section>
  )
}

const PRINTER_TYPES: [string, string][] = [
  ...Object.entries(KINDS)
    .filter(([k]) => k !== 'debt')
    .map(([k, v]): [string, string] => [k, v.name]),
  ['label', '商品标签'],
]
export const PAPERS: [string, string][] = [
  ['a4', 'A4 纸'],
  ['triple', '三联单 241×140'],
  ['r80', '小票 80 毫米'],
  ['r58', '小票 58 毫米'],
]

function validLayout(settings: Settings, name: string) {
  return !name || !!settings.labels?.some((v) => v.name === name)
}

export function LabelPicker({ value, select, mm = '' }: { value: string; select: (name: string) => void; mm?: string }) {
  const { settings } = useMe()
  const missing = !validLayout(settings, value)
  const options: [string, string][] = (settings.labels ?? []).map((v) => [v.name, v.name + ' · ' + v.width + '×' + v.height + mm])
  if (missing) options.unshift([value, value + '（已失效）'])
  return (
    <>
      <Pick value={value} empty={'标准 · 50×35' + mm} options={options} onChange={select} />
      {missing && <small className="bad" role="alert">标签模板已变更，请重新选择。</small>}
    </>
  )
}

function Configuration({ labels, plan, update, sending = false }: Options & { labels: boolean; sending?: boolean }) {
  const { can, settings } = useMe()
  const { data, error } = useGet(plan.mode === 'cloud' && can('print.cloud') ? '/print/boxes' : null, undefined, { every: 15000, keep: false })
  const modes: [string, string][] = []
  if (!labels && !sending) modes.push(['system', '系统打印'])
  if (radio) modes.push(['bluetooth', '蓝牙直连'])
  if (can('print.cloud') && !desktop) modes.push(['cloud', '云打印盒子'])
  return (
    <div className="grid">
      {!!modes.length && (
        <Field label="打印方式">
          <Pick
            value={plan.mode}
            options={modes}
            onChange={(mode) =>
              update({ mode: mode as PrinterPlan['mode'], ...(!labels && mode !== 'system' && !plan.paper.startsWith('r') && { paper: 'r80' }) })
            }
          />
        </Field>
      )}
      {labels ? (
        <>
          <Field label="指令集">
            <Pick
              value={plan.protocol}
              onChange={(v) => update({ protocol: v as PrinterPlan['protocol'] })}
              options={[
                ['tspl', 'TSPL · 中文 GBK'],
                ['zpl', 'ZPL · UTF-8'],
              ]}
            />
          </Field>
          <Field label="标签模板" wide>
            <LabelPicker value={plan.layout} select={(layout) => update({ layout })} mm=" mm" />
          </Field>
        </>
      ) : (
        <>
          <Field label={plan.mode === 'system' ? '纸张' : '纸张 · ESC/POS'}>
            <Pick value={plan.paper} onChange={(paper) => update({ paper })} options={plan.mode === 'system' ? PAPERS : PAPERS.slice(-2)} />
          </Field>
          <Field label="字体">
            <Pick
              value={plan.font}
              options={[
                [1, '标准'],
                [2, '大字'],
              ]}
              onChange={(v) => update({ font: v === '2' ? 2 : 1 })}
            />
          </Field>
          <Field label="模板">
            <Pick
              value={plan.template}
              options={[
                ['standard', '标准明细'],
                ['simple', '精简'],
              ]}
              onChange={(v) => update({ template: v === 'simple' ? v : 'standard' })}
            />
          </Field>
          {!sending && (
            <>
              {!!settings.headings?.length && (
                <Field label="常用抬头">
                  <Pick
                    value={plan.title}
                    empty="跟随企业设置"
                    options={settings.headings.map((h) => [h.title, h.title])}
                    onChange={(title) => update({ title, footer: '' })}
                  />
                </Field>
              )}
              <Field label="默认抬头">
                <Text maxLength={80} value={plan.title} onChange={(title) => update({ title })} placeholder="跟随企业设置" />
              </Field>
              <Field wide label="业务页脚">
                <Text maxLength={300} value={plan.footer} onChange={(footer) => update({ footer })} placeholder="跟随抬头备注或企业页脚" />
              </Field>
            </>
          )}
          <div className="wide">
            <Toggle
              label="合并显示商品属性"
              hint="将颜色、尺寸等属性附在对应单品下"
              on={plan.attributes}
              onChange={(attributes) => update({ attributes })}
            />
          </div>
          <div className="wide">
            <Toggle label="服装尺码横排" hint="按商品的尺码或尺寸属性汇总，并保留原始明细" on={plan.sizes} onChange={(sizes) => update({ sizes })} />
          </div>
        </>
      )}
      {plan.mode === 'bluetooth' && radio && <Bluetooth plan={plan} update={update} />}
      {plan.mode === 'cloud' && (
        <Field wide label="接收端" hint={error?.message ?? '请在扫码与打印里绑定并启动接收端。'}>
          <Pick
            value={data?.rows.some((r: Row) => r.online && r.id === plan.box) ? plan.box : ''}
            empty={plan.box && data ? '所选盒子不在线，请重选' : '选择在线盒子'}
            options={(data?.rows ?? []).filter((r: Row) => r.online).map((r: Row) => [r.id, r.name])}
            onChange={(v) => update({ box: Number(v) || undefined })}
          />
        </Field>
      )}
    </div>
  )
}

function DefaultPrinter({ type }: { type: string }) {
  const key = usePeripheralKey()
  const { can, settings } = useMe()
  const [plan, set] = useState(() => {
    const p = planFor(key, type)
    if ((p.mode === 'cloud' && (desktop || !can('print.cloud'))) || (p.mode === 'bluetooth' && !radio)) {
      p.mode = type !== 'label' ? 'system' : radio ? 'bluetooth' : 'cloud'
    }
    return p
  })
  const [save, saving] = useSubmit(async () => {
    if (plan.mode === 'bluetooth' && !plan.peer) throw new ApiError(422, '请先选择并连接设备')
    if (plan.mode === 'bluetooth' && plan.peer?.transport === 'ble' && !plan.channel) throw new ApiError(422, '请选择 BLE 写入通道')
    if (plan.mode === 'cloud') {
      if (!plan.box || !(await api('GET', '/print/boxes')).rows.some((v: Row) => v.id === plan.box && v.online))
        throw new ApiError(422, '请选择在线的打印盒子')
    }
    prefs.setItem(key + type, JSON.stringify(plan))
    toast('已保存该业务在本机的打印设置')
  })
  if (type === 'label' && !radio && !can('print.cloud')) return <p>请使用安卓蓝牙或取得云打印权限。</p>
  return (
    <>
      <Configuration labels={type === 'label'} plan={plan} update={(change) => set((prev) => ({ ...prev, ...change }))} />
      <div className="row">
        <button className="btn main" disabled={saving || (type === 'label' && !validLayout(settings, plan.layout))} onClick={() => save()}>
          保存为此业务的默认值
        </button>
        <button
          className="btn"
          onClick={async () => {
            if (!(await ask({ title: '还原此业务的打印设置？', ok: '还原' }))) return
            prefs.removeItem(key + type)
            set(planFor(key, type))
            toast('已还原本机设置')
          }}
        >
          还原默认
        </button>
      </div>
    </>
  )
}

export default function Devices() {
  const { can } = useMe()
  const [type, set] = useState('sale')
  const [editing, edit] = useState(false)
  return (
    <Page back title="扫码与打印">
      <section className="card pad stack">
        <div className="row">
          <h2>默认打印设置</h2>
          <Pick aria-label="业务类型" value={type} options={desktop ? PRINTER_TYPES.filter(([k]) => k !== 'label') : PRINTER_TYPES} onChange={set} />
        </div>
        <DefaultPrinter key={type} type={type} />
        {can('setting.edit') && (
          <button className="link" onClick={() => edit(true)}>
            维护常用抬头
          </button>
        )}
        {editing && <Headings onClose={() => edit(false)} />}
        {!desktop && can('stock.view') && (
          <p>
            <Link to="/labels">选择商品打印标签</Link>
          </p>
        )}
      </section>
      {desktop && <Suspense fallback={<Loading />}><PrinterPairs /></Suspense>}
      {!desktop && (can('print.cloud') || can('setting.edit')) && <Boxes />}
      {!desktop && can('print.cloud') && <Jobs />}
      {input && <Handheld />}
    </Page>
  )
}

type SendProps = { type: string; options: Row; onPrinted?: () => Promise<void>; onClose: () => void }
export function SendSheet({ type, options, onPrinted, onClose }: SendProps) {
  const key = usePeripheralKey(),
    { can, settings } = useMe()
  const labels = type === 'label'
  const [plan, set] = useState(() => {
    const p = planFor(key, type)
    if (p.mode === 'system' || (p.mode === 'bluetooth' && !radio) || (p.mode === 'cloud' && !can('print.cloud')))
      p.mode = radio ? 'bluetooth' : 'cloud'
    if (labels) p.layout = options.layout
    else {
      p.template = options.template ?? p.template
      if (options.paper?.startsWith('r')) p.paper = options.paper
    }
    if (!p.paper.startsWith('r')) p.paper = 'r80'
    return p
  })
  const [version, tick] = useState(0),
    same = useSame<string>()
  const [send, busy] = useSubmit(async () => {
    const cloud = plan.mode === 'cloud'
    if (cloud && !plan.box) throw new ApiError(422, '请选择在线盒子')
    if (!cloud && !plan.peer) throw new ApiError(422, '请连接蓝牙打印机')
    if (!cloud && plan.peer?.transport === 'ble' && !plan.channel) throw new ApiError(422, '请连接设备并选择 BLE 写入通道')
    const request = {
      ...options,
      width: plan.paper === 'r58' ? 32 : 48,
      font: plan.font,
      protocol: plan.protocol,
      layout: plan.layout,
      template: plan.template,
      sizes: plan.sizes,
      attributes: plan.attributes,
    }
    const preview = await post('/print/render', request).catch(async (error) => {
      if (labels && error.status === 422) await refresh()
      throw error
    })
    if (
      !(await ask({
        title: `确认打印 ${preview.copies} 份？`,
        body: (
          <>
            {`${cloud ? '云打印盒子 #' + plan.box : plan.peer!.name} · ${labels ? plan.layout || '标准' : plan.paper === 'r58' ? '58 毫米' : '80 毫米'} · ${plan.protocol.toUpperCase()} · ${preview.bytes} 字节。请核对纸张和出纸设备。`}
            {preview.text && <pre style={{ maxHeight: '40vh', overflow: 'auto', textAlign: 'left', fontSize: 12 }}>{preview.text}</pre>}
          </>
        ),
        ok: '发送',
      }))
    )
      return
    if (cloud) {
      const job = await post('/print/jobs', {
        ...request,
        box: plan.box,
        preview: preview.fingerprint,
        key: same([JSON.stringify(request), plan.box, preview.fingerprint, version], newKey),
      })
      tick(version + 1)
      toast(`任务 #${job.id} 已提交，请核对回执`)
      await refresh()
    } else {
      await transmit(plan, preview.data)
      if (await ask({ title: '数据已发送，实际出纸了吗？', body: '未确认时先检查打印机，避免重复打印。', ok: '确认已出纸', no: '暂不确认' })) {
        await onPrinted?.()
        onClose()
      }
    }
  })
  return (
    <Sheet
      title={labels ? '发送商品标签' : '发送小票'}
      wide
      onClose={() => {
        if (!busy) onClose()
      }}
      foot={
        <>
          {busy && plan.mode === 'bluetooth' && (
            <button className="btn" onClick={() => disconnect()}>
              停止连接或发送
            </button>
          )}
          <button className="btn main" disabled={busy || (labels && !validLayout(settings, plan.layout))} onClick={() => send()}>
            {busy ? '处理中…' : '核对份数并发送'}
          </button>
        </>
      }
    >
      <div className="stack">
        <fieldset className="print-options" disabled={busy}>
          <Configuration labels={labels} sending plan={plan} update={(change) => set((prev) => ({ ...prev, ...change }))} />
        </fieldset>
        {can('print.cloud') && <Jobs doc={options.doc} />}
      </div>
    </Sheet>
  )
}

function Headings({ onClose }: { onClose: () => void }) {
  const { settings } = useMe()
  type Heading = NonNullable<Settings['headings']>[number]
  const [list, set] = useState<Heading[]>(settings.headings ?? [])
  const change = (index: number, patch: Partial<Heading>) => set(list.map((r, i) => (i === index ? { ...r, ...patch } : r)))
  return (
    <FormSheet title="常用抬头" onClose={onClose} onSave={() => put('/settings', { headings: list.map((x) => ({ ...x, title: x.title.trim() })) })}>
      {list.map((v, i) => (
        <div className="wide group stack" key={i}>
          <Field label="抬头名称" must>
            <Text value={v.title} maxLength={80} onChange={(title) => change(i, { title })} />
          </Field>
          <Field label="打印地址">
            <Text value={v.address} maxLength={200} onChange={(address) => change(i, { address })} />
          </Field>
          <Field label="抬头备注">
            <Text value={v.note} maxLength={300} onChange={(note) => change(i, { note })} />
          </Field>
          <button className="link bad-text" type="button" onClick={() => set(list.filter((_, j) => j !== i))}>
            移除此抬头
          </button>
        </div>
      ))}
      <button className="btn wide" disabled={list.length >= 25} type="button" onClick={() => set([...list, { title: '', address: '', note: '' }])}>
        添加抬头
      </button>
    </FormSheet>
  )
}
