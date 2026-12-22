/** Windows 客户端的打印：预览和打印都用主进程取的数据，页面只说打哪张、怎么排。 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { Preview, PrintJob, SheetSource, SheetView } from '../../../desktop/src/contract'
import { ApiError, type Row } from '../api'
import { desktop } from '../desktop'
import { refreshPending } from '../desktop-ui'
import { useKey } from '../native'
import { useMe } from '../session'
import { ask, Badge, Empty, Field, Loading, Pick, Sheet, toast, useSubmit } from '../ui'
import { PAPERS } from './devices'
import { useWidth } from './print'
import { DocSheet, paperClass, SIZES, StatementSheet } from './sheet'

const PRINTERS = ['desktop-printers']
const usePrinters = () => useQuery({
  queryKey: PRINTERS, staleTime: 30_000,          // 每查一次要问一遍系统的打印服务，真正打之前主进程还会再查
  queryFn: async () => {
    const r = await desktop!.output.printers()
    if (r.status !== 200) throw new ApiError(r.status, r.body.error ?? '取不到打印机')
    return r.body
  },
})

type Trouble = { task: string; unsure: boolean }
type Props = { title: string; bar: React.ReactNode; source: SheetSource; close: () => void; onPrinted?: (doc: Row) => void }

export function DeskFrame({ title, bar, source, close, onPrinted }: Props) {
  const wanted = JSON.stringify(source), first = useRef(true)
  const [shown, show] = useState<(Preview & { wanted: string }) | null>(null), [error, fail] = useState(''), [turn, again] = useState(0)
  const [trouble, setTrouble] = useState<Trouble | null>(null), [last, setLast] = useState(''), [pair, setPair] = useState('')
  useEffect(() => void (document.title = title), [title])
  useEffect(() => {      // 改了抬头、纸张、价格就重新取一份；正打着字时等他停下来
    let live = true
    const t = setTimeout(async () => {
      const r = await desktop!.output.preview(source)
      if (!live) return
      if (r.status === 200) (fail(''), show({ ...r.body, wanted }))
      else if (r.body.code !== 'changed') (show(null), fail(r.body.error || '取不到要打印的内容'))
    }, first.current ? 0 : 300)
    first.current = false
    return () => { live = false; clearTimeout(t) }
  }, [wanted, turn]) // eslint-disable-line
  useEffect(() => () => void desktop!.output.cancel(), [])

  const ready = shown?.wanted === wanted, size = source.view.size
  const pairs = usePrinters().data?.pairs.filter((p) => p.size === size) ?? [], chosen = pairs.find((p) => p.id === pair) ?? pairs.find((p) => p.ready) ?? pairs[0]
  const [send, sending] = useSubmit(async (job: PrintJob) => {
    if (!ready) throw new Error('预览还没好，请稍候')
    const r = await desktop!.output.submit(shown!.id, job), b = r.body
    void refreshPending()
    if (b.code === 'changed') again((n) => n + 1)
    if (b.code === 'unsettled' && b.pending) return setTrouble({ task: b.pending, unsure: true })
    if (r.status !== 200) throw new ApiError(r.status, b.error ?? '没有打印', b)
    if (b.result === 'cancelled') return toast('没有打印')
    if (b.result === 'unknown') return setTrouble({ task: b.task!, unsure: true })
    if (b.doc) onPrinted?.(b.doc)
    setLast(b.task ?? '')
    toast(b.error ?? '已交给打印机', b.error ? 'bad' : 'ok')
  })
  const [image, preparing] = useSubmit(async () => (await import('../paper-image')).paperImage(title, false))
  useKey('Ctrl+P', () => void send({ mode: 'system' }))
  const busy = sending || preparing, zoom = Math.min(1, (useWidth() - 24) / ((parseInt(SIZES[size].width) * 96) / 25.4))
  return <div className="print-page">
    <div className="print-bar">{bar}<span className="push" />
      <button className="btn" disabled={busy || !ready} onClick={() => image()}>{preparing ? '生成中…' : '保存图片'}</button>
      <button className="btn" disabled={sending} onClick={close}>关闭</button>
      {last && <button className="btn" disabled={busy || !ready} onClick={() => setTrouble({ task: last, unsure: false })}>没打好，补打</button>}
      {pairs.length > 1 && <Pick aria-label="直接打印用哪台" value={chosen?.id} options={pairs.map((p) => [p.id, p.name])} onChange={setPair} />}
      {chosen && <button className="btn" disabled={busy || !ready || !chosen.ready} title={chosen.ready ? '' : '打印机不在或驱动变了，请到“扫码与打印”里检查'} onClick={() => send({ mode: 'direct', pair: chosen.id })}>直接打印{pairs.length === 1 && ` · ${chosen.name}`}</button>}
      <button className="btn main" disabled={busy || !ready} onClick={() => send({ mode: 'system' })}>{sending ? '正在打印…' : '打印'}</button>
    </div>
    {error ? <Empty text={error}><button className="btn" onClick={() => again((n) => n + 1)}>重试</button></Empty> : !shown ? <Loading full />
      : <div className={'paper ' + paperClass(source.view)} style={{ zoom, width: SIZES[size].width, opacity: ready ? 1 : .5 }}>
        {source.kind === 'doc' ? <DocSheet d={shown.data} view={source.view} company={shown.company} /> : <StatementSheet s={shown.data} since={source.view.since} until={source.view.until} company={shown.company} />}
      </div>}
    {trouble && <Reprint trouble={trouble} direct={chosen?.ready ? chosen.id : ''} onClose={() => setTrouble(null)} onSend={(job) => (setTrouble(null), void send(job))} />}
  </div>
}

const REASONS: [NonNullable<PrintJob['reason']>, string][] = [['paper', '缺纸'], ['jam', '卡纸'], ['faint', '字迹不清'], ['other', '其他']]

/** 上次没弄清有没有出纸，或者打坏了。先记下看到的，再决定要不要补打 */
function Reprint({ trouble, direct, onClose, onSend }: { trouble: Trouble; direct: string; onClose: () => void; onSend: (job: PrintJob) => void }) {
  const [asking, next] = useState(trouble.unsure), [reason, set] = useState('')
  const [settle, busy] = useSubmit(async (printed: boolean) => {
    const r = await desktop!.pending.resolve(trouble.task, printed ? 'done' : 'not_done')
    if (r.status !== 200) throw new Error(r.body.error)
    void refreshPending()
    printed ? (onClose(), toast('已记下')) : next(false)
  })
  if (asking) return <Sheet small title="打出来了吗？" onClose={onClose} foot={<><button className="btn" disabled={busy} onClick={() => settle(false)}>没打出来</button><button className="btn main" disabled={busy} onClick={() => settle(true)}>打出来了</button></>}>
    <p>不能确定这张单有没有打出来。请先看看打印机和它的任务列表，再选。直接关掉的话，会留在“待核对”里。</p>
  </Sheet>
  const job = { again: trouble.task, reason: reason as PrintJob['reason'] }
  return <Sheet small title="补打一张" onClose={onClose} foot={<><button className="btn" onClick={onClose}>不补打</button>
    {direct && <button className="btn" disabled={!reason} onClick={() => onSend({ mode: 'direct', pair: direct, ...job })}>直接打印</button>}
    <button className="btn main" disabled={!reason} onClick={() => onSend({ mode: 'system', ...job })}>打印</button></>}>
    <div className="stack"><Field label="补打的原因"><Pick value={reason} empty="请选择" aria-label="补打的原因" options={REASONS} onChange={set} /></Field><p className="soft">补打会再记一次打印次数，不影响账目。</p></div>
  </Sheet>
}

/** 设备页里：把打印机和纸张配对，配好的可以不弹系统对话框直接打 */
export function PrinterPairs() {
  const { can } = useMe(), { data, error, isFetching } = usePrinters(), cache = useQueryClient(), edit = can('setting.edit')
  const [printer, pick] = useState(''), [size, setSize] = useState<SheetView['size']>('r80')
  const reload = () => cache.invalidateQueries({ queryKey: PRINTERS })
  const [pair, busy] = useSubmit(async () => {
    const r = await desktop!.output.pair(printer, size)
    void reload()
    if (r.status !== 200) throw new Error(r.body.error)
    toast(r.body.paired ? '已配对，打印时可以选“直接打印”' : '没有配对', r.body.paired ? 'ok' : 'bad')
  })
  const [drop] = useSubmit(async (id: string, name: string) => {
    if ((await ask({ title: `取消配对“${name}”？`, body: '取消后仍然可以用系统打印。', ok: '取消配对' })) !== true) return
    const r = await desktop!.output.unpair(id)
    void reload()
    if (r.status !== 200) throw new Error(r.body.error)
  })
  return <section className="card pad stack">
    <h2>直接打印</h2>
    <p className="soft">不配对也能打印，每次由 Windows 的打印对话框选打印机。常用的打印机和纸张试打过、配好对，就能一键打一份。换了驱动或端口要重新配对。</p>
    {error && <p className="bad">{error.message}</p>}
    {!data ? !error && <Loading /> : <>
      {data.pairs.map((p) => <div className="row" key={p.id}><b>{p.name}</b><span className="soft">{SIZES[p.size].name}</span>{p.ready ? <Badge tone="ok">可用</Badge> : <Badge tone="bad">不可用</Badge>}<span className="push" />{edit && <button className="link" onClick={() => drop(p.id, p.name)}>取消配对</button>}</div>)}
      {!data.pairs.length && <p className="soft">还没有配对的打印机。</p>}
      {edit ? <div className="row">
        <Pick aria-label="打印机" value={data.printers.some((p) => p.id === printer) ? printer : ''} empty={data.printers.length ? '选择打印机' : '这台电脑没有打印机'} options={data.printers.map((p) => [p.id, p.name + (p.ready ? '' : '（不可用）')])} onChange={pick} />
        <Pick aria-label="纸张" value={size} options={PAPERS} onChange={(v) => setSize(v as SheetView['size'])} />
        <button className="btn" disabled={busy || !printer} onClick={() => pair()}>打试纸并配对</button>
        <button className="link" disabled={isFetching} onClick={reload}>刷新</button>
      </div> : <p className="soft">配对打印机要有“系统设置”的权限。</p>}
    </>}
  </section>
}
