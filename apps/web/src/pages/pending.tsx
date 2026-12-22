import { useState } from 'react'
import { Link } from 'react-router'
import { refresh } from '../api'
import { desktop } from '../desktop'
import { local, refreshPending, usePending } from '../desktop-ui'
import { ask, Badge, Empty, Loading, Page, Pager, Pick, Sheet, toast, useSubmit } from '../ui'
import type { Conclusion, PendingRow } from '../../../desktop/src/contract'

const STATE: Record<PendingRow['state'], [string, string]> = { unknown: ['不知道结果', 'warn'], sending: ['正在提交', ''], restored: ['账套恢复过', 'bad'] }

/** 保存、审核、打印发出去以后没收到结果的，都列在这里。只查，不补发；弄清楚以后由人记下结论 */
export default function Pending() {
  const [page, go] = useState(1), d = usePending(page), [closing, close] = useState<PendingRow>()
  const [look, busy] = useSubmit(async (r: PendingRow) => {
    const out = await desktop!.pending.lookup(r.id)
    void refreshPending()
    if (out.status !== 200) throw new Error(out.body.error)
    if (out.body.id) {
      await refresh()
      toast(`查到了，已经存上：${out.body.no}`)
    } else await ask({ title: '没有查到', body: '不代表一定没有存上，也可能是刚提交还没处理完，或者你现在看不到这张单。请过一会儿再查，或者到列表里按时间和客户核对。', ok: '知道了', tell: true })
  })
  return (
    <Page title="待核对">
      <p className="soft" style={{ marginBottom: 12 }}>断网、超时或锁屏打断的操作会留在这里。先核实有没有存上、有没有出纸，再记下结论。客户端不会替你重新提交。</p>
      {!d ? <Loading /> : !d.total ? <Empty text="没有要核对的" /> : <section className="card">
        <div className="cards">{d.rows.map((r) => <div className="card-row" key={r.id}>
          <div className="line"><b>{r.title}{r.no && ' ' + r.no}</b><Badge tone={STATE[r.state][1]}>{STATE[r.state][0]}</Badge></div>
          <div className="line soft"><span>{local(r.at)}</span></div>
          {r.state === 'restored' && <p className="soft">提交以后企业的数据恢复过，按编号查不准，请对照纸单和收付记录核对。</p>}
          <div className="row" style={{ marginTop: 8 }}>
            {r.lookup && r.state === 'unknown' && <button className="btn" disabled={busy} onClick={() => look(r)}>查有没有存上</button>}
            {r.link && <Link className="btn" to={r.link}>打开单据</Link>}
            {r.state !== 'sending' && <button className="btn" onClick={() => close(r)}>记下结论</button>}
          </div>
        </div>)}</div>
        <Pager page={page} size={50} count={d.total} onPage={go} />
      </section>}
      {closing && <Close row={closing} onClose={() => close(undefined)} />}
    </Page>
  )
}

function Close({ row, onClose }: { row: PendingRow; onClose: () => void }) {
  const print = row.title.startsWith('打印')
  const [value, set] = useState<Conclusion | ''>('')
  const [save, busy] = useSubmit(async () => {
    const r = await desktop!.pending.resolve(row.id, value as Conclusion)
    if (r.status !== 200) throw new Error(r.body.error)
    void refreshPending()
    onClose()
    toast('已记下')
  })
  return <Sheet small title="核对的结果" onClose={onClose} foot={<><button className="btn" onClick={onClose}>取消</button><button className="btn main" disabled={!value || busy} onClick={() => save()}>记下</button></>}>
    <div className="stack">
      <p>{row.title}{row.no && ' ' + row.no}</p>
      <Pick value={value} empty="请选择" aria-label="核对的结果" onChange={(v) => set(v as Conclusion)}
        options={print ? [['done', '已经打出来了'], ['not_done', '确认没有打出来'], ['handled', '已经用别的办法处理']] : [['done', '已经存上了'], ['not_done', '确认没有存上'], ['handled', '已经用别的办法处理']]} />
      <p className="soft">这里只记录结论，不会改动账目，也不会重新提交或打印。</p>
    </div>
  </Sheet>
}
