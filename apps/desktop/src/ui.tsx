import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ScanBarcode, Printer, Eye, Trash2, FileText, Store, PackageOpen, Plus, Minus, ArrowRight, X } from 'lucide-react'
import { goods, add, createScanGuard, PreviewRequest, identify, money, sum, sheets, sampleRows, type Bridge, type Line, type Sheet } from './domain'
import './ui.css'

declare global { interface Window { erpSample?: Bridge } }
const api = window.erpSample

function App() {
  const [rows, setRows] = useState<Line[]>(sampleRows)
  const [paper, setPaper] = useState<Sheet>('a4')
  const [prices, setPrices] = useState(true)
  const [choices, setChoices] = useState<number[]>([])
  const [message, setMessage] = useState('扫码或手输条码后按回车。按 F2 回到输入框。')
  const [busy, setBusy] = useState(false)
  const [ticket] = useState(() => new PreviewRequest())
  const inFlight = useRef(false)
  const [ready, setReady] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const [guard] = useState(() => createScanGuard())
  const confirmRef = useRef<HTMLDialogElement>(null)
  const latest = useRef(rows)
  const total = sum(rows)
  const count = rows.reduce((s, r) => s + r.qty, 0)
  const blocked = busy || !!choices.length

  function invalidate() {
    ticket.cancel()
    setReady('')
    void api?.dismiss().catch(() => setMessage('请先关闭旧预览。'))
  }
  function update(next: Line[]) {
    invalidate()
    latest.current = next
    setRows(next)
    setMessage('样单已更新，请重新预览。')
  }
  function scan(id: number) {
    try {
      const next = add(latest.current, id)
      update(next)
      setMessage(goods[id - 1].name + ' 已加入，当前数量 ' + next.find(r => r.id === id)!.qty)
    } catch (err) { setMessage(String(err)) }
    closeChoices()
  }
  function closeChoices() {
    guard.clear(input.current)
    setChoices([])
    input.current?.focus()
  }
  function enter(value: string, ime: boolean) {
    const res = identify(value, ime)
    if (res.error) setMessage(res.error)
    else if (res.ids.length === 1) scan(res.ids[0])
    else { setChoices(res.ids); setMessage('条码对应多个单位，请选择后再扫。') }
  }
  async function preview() {
    if (blocked || inFlight.current || !latest.current.length || !api) return
    const turn = ticket.begin()
    inFlight.current = true
    setReady('')
    setBusy(true)
    try {
      const result = await api.preview({ rows: latest.current, paper, prices })
      if (ticket.accept(turn, result.id)) {
        setReady(result.id)
        setMessage(result.message)
      } else {
        setMessage('预览已关闭，请重新预览。')
      }
    } catch {
      ticket.cancel()
      setMessage('不能生成样张，请改用宽纸或减少行数后重试。')
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  async function print() {
    if (!ready || blocked || inFlight.current || !api) return
    inFlight.current = true
    setBusy(true)
    try { setMessage(await api.system(ready)) }
    catch { setMessage('预览已失效，请重新预览。') }
    finally { inFlight.current = false; setBusy(false); setReady('') }
  }
  // 先让 React 提交就绪状态和新按钮，再请求主进程展示相同代次的只读窗口。
  useLayoutEffect(() => {
    if (ready && !blocked) window.dispatchEvent(new CustomEvent('sample-ready', {detail:ready}))
  }, [ready, blocked])
  useLayoutEffect(() => {
    const close = (e: Event) => {
      const id = (e as CustomEvent).detail
      ticket.close(id)
      setReady(previous => previous === id ? '' : previous)
    }
    window.addEventListener('sample-closed', close)
    return () => window.removeEventListener('sample-closed', close)
  }, [ticket])
  const handleShortcut = useEffectEvent((event: KeyboardEvent) => {
    if (event.key === 'Escape' && !event.isComposing && !guard.composing() && choices.length) {
      closeChoices()
      setMessage('已取消本次扫码。')
    }
    if (event.key === 'F2' || (event.ctrlKey && ['p','s'].includes(event.key.toLowerCase()))) {
      event.preventDefault()
      if (event.repeat || event.isComposing || guard.composing() || blocked || confirmRef.current?.open) return
      if (event.key === 'F2') input.current?.focus()
      if (event.key.toLowerCase() === 'p') void preview()
    }
  })
  useEffect(() => {
    const shortcut=(event: KeyboardEvent) => handleShortcut(event)
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
  return <>
    <header><div className="brand"><i/><strong>ERP 2</strong><span>Windows 技术验证</span></div>
      <div className="shop"><Store size={16}/> 青禾商行 <span className="flag">样例门店</span></div></header>
    <main>
      <div className="lead"><div><h1>销售开单</h1><p>XS-001　/　云溪便利店　/　主仓</p></div>
        <span className="note">仅使用样例数据，不记账</span></div>
      <div className="layout">
        <article>
          <div className="entry"><ScanBarcode size={23}/><input autoFocus ref={input} id="barcode" autoComplete="off" disabled={busy}
            placeholder="扫码或输码，请用英文半角" aria-label="商品条码"
            onCompositionStart={guard.start}
            onCompositionEnd={e => {
              guard.finish()
              e.currentTarget.value = ''
              setMessage('请切换英文输入法后重扫')
            }}
            onPaste={() => { guard.freshInput(false, 'insertFromPaste') }}
            onInput={e => {
              const native = e.nativeEvent as InputEvent
              if (!guard.freshInput(native.isComposing, native.inputType) && !guard.composing()) {
                e.currentTarget.value = ''
              }
            }}
            onKeyDown={e => {
              if (e.repeat && (e.key === 'Enter' || e.key.length === 1)) {
                e.preventDefault()
                return
              }
              if (e.key !== 'Enter') {
                if (e.key.length === 1) guard.freshInput(e.nativeEvent.isComposing)
                return
              }
              e.preventDefault()
              const value = e.currentTarget.value
              e.currentTarget.value = ''
              if (blocked) { setMessage('未新增商品，请选择单位后重扫。'); return }
              enter(value, guard.rejectEnter(e.nativeEvent.isComposing))
            }}/>
            <kbd>F2</kbd></div>
          <div className="examples"><span>试扫</span>{[1, 2, 3].map(id => <button disabled={blocked} key={id} onClick={() => scan(id)}>{goods[id - 1].code}</button>)}
            <button disabled={blocked} onClick={() => enter('DUP', false)}>重码</button></div>
          {!!choices.length && <div className="choices" role="group" aria-label="选择商品及单位">
            {choices.map(id => <button key={id} onClick={() => scan(id)}>{goods[id - 1].name} · {goods[id - 1].unit}</button>)}
            <button onClick={() => { closeChoices(); setMessage('已取消本次扫码。') }}>取消</button></div>}
          <div className="grid"><table><thead><tr><th>商品</th><th>单价</th><th>数量</th><th>小计</th><th/></tr></thead>
          <tbody>{rows.map(r => {
            const item = goods[r.id - 1]
            return <tr key={r.id} data-id={r.id}>
              <td><strong>{item.name}</strong><small>{item.code}　/　{item.unit}</small></td>
              <td>{money(item.cents)}</td>
              <td><div className="step">
                <button disabled={blocked || r.qty <= 1} aria-label={'减少' + item.name} onClick={() => update(latest.current.map(t => t.id === r.id && t.qty > 1 ? {...t, qty:t.qty - 1} : t))}><Minus size={13}/></button>
                <b>{r.qty}</b><button disabled={blocked} aria-label={'增加' + item.name} onClick={() => scan(r.id)}><Plus size={13}/></button>
              </div></td>
              <td>{money(r.qty * item.cents)}</td>
              <td><button className="icon" disabled={blocked} aria-label={'移除' + item.name} onClick={() => update(latest.current.filter(t => t.id !== r.id))}><X size={16}/></button></td>
            </tr>
          })}</tbody></table>
          {!rows.length && <div className="empty"><PackageOpen size={32}/>请扫描商品，或载入样单</div>}</div>
          <div className="tools"><button id="load" disabled={blocked} onClick={() => update(sampleRows())}><FileText size={15}/>载入样单</button>
          <button id="clear" disabled={blocked || !rows.length} onClick={() => confirmRef.current?.showModal()}><Trash2 size={15}/>清空</button></div>
        </article>
        <aside>
          <div className="total"><span>样单合计</span><div><small>¥</small> <b id="total">{money(total)}</b></div>
          <span><strong id="lines">{rows.length}</strong> 种商品　·　<strong id="count">{count}</strong> 件</span></div>
          <div className="controls">
            <h2><Printer size={17}/> 打印设置</h2>
            <label>纸型与样张<select id="paper" value={paper} disabled={blocked} onChange={e => {
              invalidate(); const value = e.target.value as Sheet
              setPaper(value); if (value === 'statement') setPrices(true)
            }}>
              {Object.entries(sheets).map(([k, s]) => <option value={k} key={k}>{s.name}</option>)}
            </select></label>
            <label className="check"><input id="prices" type="checkbox" checked={prices} disabled={blocked || paper === 'statement'}
              onChange={e => { invalidate(); setPrices(e.target.checked) }}/>打印价格和金额</label>
            <button className="wide" id="preview" disabled={blocked || !rows.length} onClick={preview}><Eye size={17}/>预览样张 <kbd>Ctrl P</kbd></button>
            <button className="wide primary" id="print" key={ready || 'idle'}
              data-ready={!!ready} data-busy={busy} aria-disabled={blocked || !ready} disabled={blocked || !ready} onClick={print}>系统打印 <ArrowRight size={18}/></button>
            <small>请先预览。样单打印不修改任何单据。</small>
          </div>
        </aside>
      </div>
      <div id="status" role="status">{message}</div>
      <dialog ref={confirmRef}><h2>清空本张样单？</h2><p>可以随时重新载入初始样单。</p>
        <div className="tools"><button onClick={() => confirmRef.current?.close()}>继续编辑</button>
        <button className="primary" id="confirm" onClick={() => { update([]); confirmRef.current?.close(); input.current?.focus() }}>清空样单</button></div>
      </dialog>
    </main>
  </>
}
createRoot(document.getElementById('root')!).render(api ? <App/> : <main role="alert"><h1>无法打开样单</h1><p>缺少 Windows 设备接口，已停止启动。请重新安装完整的测试包。</p></main>)
