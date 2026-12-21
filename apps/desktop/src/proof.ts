/** 仅用于技术验证版，固定样例和输出目录。普通启动不采集、不触发回放。 */
import { app, BrowserWindow, Menu, Tray } from 'electron'
import { strict as assert } from 'node:assert'
import { mkdirSync, writeFileSync } from 'node:fs'
import { execFileSync, spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as pause } from 'node:timers/promises'
import { type Sample, type PrintMode, type PrintResult, sampleRows } from './domain'

export function checkOptions(args: string[]) {
  const match = args.map(a => /^--sample=(cold|check|missing|memory|system|confirm|pdfcancel|direct|idle)-([0-9a-f]{32})$/.exec(a)).find(Boolean)
  return match ? { mode:match[1], run:match[2] } : undefined
}
type Options = NonNullable<ReturnType<typeof checkOptions>>
type Host = {
  win:BrowserWindow; started:number; second:() => number
  preview:(input:unknown, show:boolean) => Promise<{win:BrowserWindow;id:string;width:number;height:number}>
  submit:(id:string, mode:PrintMode, queue?:string) => Promise<PrintResult>
  revoke:() => void
}

function windowsPS(expression:string) {
  return execFileSync('powershell.exe', ['-NoProfile','-NonInteractive','-Command',
    "$ErrorActionPreference='Stop';" + expression], { windowsHide:true, encoding:'utf8', timeout:25_000 }).trim()
}

function memory() {
  const ids = app.getAppMetrics().map(p => p.pid)
  const rows: {Id:number;Private:number;Handles:number}[] = JSON.parse(windowsPS(
    `$p=@(${ids.join(',')}); $rows=@(Get-CimInstance Win32_PerfRawData_PerfProc_Process |
    Where-Object { $p -contains $_.IDProcess } |
    Select-Object @{n='Id';e={$_.IDProcess}},@{n='Private';e={[long]$_.WorkingSetPrivate}},@{n='Handles';e={$_.HandleCount}});
    ConvertTo-Json -Compress -InputObject $rows`))
  assert.ok(rows.some(r => r.Id === process.pid && r.Private > 0))
  return {ids,rows,missed:ids.filter(id => !rows.some(r => r.Id === id)),time:new Date().toISOString(),
    handles:rows.reduce((n,r) => n + r.Handles,0),
    privateMiB:rows.reduce((n,r) => n + r.Private,0) / 1048576}
}

export async function runChecks(options: Options, h: Host) {
  const {win, preview, revoke, submit} = h
  const wc = win.webContents
  const {mode,run} = options
  const folder = join(homedir(), 'ERP2-Sample-Results', run)
  mkdirSync(folder, { recursive:true })
  const save = (file:string, bytes:Buffer | string) => writeFileSync(join(folder,file),bytes,{flag:'wx'})
  const data: Record<string, unknown> = {
    mode, run, version:app.getVersion(), pid:process.pid, electron:process.versions.electron,
    node:process.versions.node, platform:process.platform, arch:process.arch,
    packaged:app.isPackaged, store:!!process.windowsStore, sessionName:process.env.SESSIONNAME ?? null
  }
  const evaluate = (js:string) => wc.executeJavaScript(js)
  const frames = () => evaluate('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))')
  const a4:Sample = {paper:'a4',rows:sampleRows(),prices:true}
  try {
    if (mode === 'missing') {
      await frames()
      assert.equal(await evaluate('typeof window.erpSample'),'undefined')
      assert.equal(await evaluate("document.querySelector('#barcode')"),null)
      const msg = await evaluate("document.querySelector('[role=alert]')?.textContent")
      assert.match(msg,/缺少 Windows 设备接口/)
      assert.equal(await evaluate('localStorage.length + sessionStorage.length'),0)
      data.missingBridge = msg
      save('missing.png',(await wc.capturePage()).toPNG())
      data.ok=true
      return
    }
    for (let i=0;i<150 && !await evaluate("!!document.querySelector('#barcode')");i++) await pause(20)
    assert.ok(await evaluate("!!document.querySelector('#barcode')"), 'sample not ready')
    await frames()
    const born = process.getCreationTime()
    assert.ok(born && born > 0)
    data.startToUsableMs = Date.now() - born
    data.mainToUsableMs = performance.now() - h.started
    data.dimensions = win.getContentSize()
    assert.equal(await evaluate("document.querySelector('#total').textContent"),'107.60')
    if (mode === 'cold') await pause(250)
    if (mode === 'check') {
      await pause(300)
      save('window.png',(await wc.capturePage()).toPNG())
      data.bridge = await evaluate("Object.keys(window.erpSample).sort()")
      assert.deepEqual(data.bridge, ['dismiss','preview','system'])
      assert.equal(await evaluate("typeof window.require + ':' + typeof window.process"), 'undefined:undefined')
      assert.equal(await evaluate("window.open('about:blank') === null"),true)
      assert.ok(await evaluate("window.erpSample.preview({paper:'a4',prices:true,rows:[{id:1,qty:2}],url:'forbidden'}).then(()=>false,()=>true)"))
      // 真的运行第二个进程，要求首实例收到唤醒，且仍只有一个窗口。
      const another = spawn(process.execPath, [], {stdio:'ignore', windowsHide:true})
      for (let i=0;i<100 && !h.second();i++) await pause(100)
      data.secondSignals = h.second()
      assert.equal(h.second(), 1)
      assert.equal(BrowserWindow.getAllWindows().length, 1)
      another.unref()
      win.focus()
      await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click();document.querySelector('#barcode').focus()")
      await frames()
      // 验证两次快速扫描同一数字条码均会累加，不以时间去重。
      const t0=performance.now()
      for (let n=0;n<2;n++) {
        for(const keyCode of '000001') wc.sendInputEvent({type:'char',keyCode})
        wc.sendInputEvent({type:'keyDown',keyCode:'Enter'})
        wc.sendInputEvent({type:'keyUp',keyCode:'Enter'})
      }
      await frames()
      data.twoScansMs=performance.now()-t0
      assert.ok(Number(data.twoScansMs)<1000)
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'2')
      await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click();document.querySelector('#barcode').focus()")
      await frames()
      const samples: number[] = []
      for (let i=0;i<105;i++) {
        const code = i % 2 === 0 ? '000001' : 'A104'
        for (const keyCode of code) wc.sendInputEvent({type:'char',keyCode})
        const before = performance.now()
        wc.sendInputEvent({type:'keyDown',keyCode:'Enter'})
        wc.sendInputEvent({type:'keyUp',keyCode:'Enter'})
        await frames()
        const count = await evaluate("Number(document.querySelector('#count').textContent)")
        if (i>=5) samples.push(performance.now() - before)
        assert.equal(count,i+1,'native key sequence')
      }
      data.scanMs=samples
      data.qty=await evaluate("[...document.querySelectorAll('tbody b')].map(e=>Number(e.innerText))")
      assert.deepEqual(data.qty,[53,52])
      await evaluate("document.querySelector('#barcode').dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));document.querySelector('#barcode').value='000001';document.querySelector('#barcode').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,isComposing:true}));document.querySelector('#barcode').dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}))")
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      data.imeEventSuppressed=true
      await evaluate("document.querySelector('#barcode').dispatchEvent(new KeyboardEvent('keydown',{key:'D',bubbles:true}))")
      await evaluate("document.querySelector('#barcode').value='DUP';document.querySelector('#barcode').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))")
      await frames()
      assert.equal(await evaluate("document.querySelectorAll('.choices button').length"),3)
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      for (const keyCode of '000001') wc.sendInputEvent({type:'char',keyCode})
      wc.sendInputEvent({type:'keyDown',keyCode:'Enter'})
      wc.sendInputEvent({type:'keyUp',keyCode:'Enter'})
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      assert.equal(await evaluate("document.querySelectorAll('.choices button').length"),3)
      data.scanWhileChoosingSuppressed=true
      await evaluate("document.querySelector('.choices button:last-child').click()")
      await frames()
      for (const keyCode of '０００００１') wc.sendInputEvent({type:'char',keyCode})
      wc.sendInputEvent({type:'keyDown',keyCode:'Enter'})
      wc.sendInputEvent({type:'keyUp',keyCode:'Enter'})
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'106')
      data.fullWidthDigits=true
      await evaluate("const input=document.querySelector('#barcode');input.value='000001';input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,repeat:true}));input.value=''")
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'106')
      data.repeatedKeySuppressed=true
      await frames()
      await evaluate("document.querySelector('#load').click()")
      await frames()
      data.printers=(await wc.getPrintersAsync()).map(q => ({name:q.name}))
      const reports: unknown[]=[]
      const papers:Record<string,Sample> = {a4, triple:{...a4,paper:'triple'}, r80:{...a4,paper:'r80'},
        r58:{...a4,paper:'r58'}, statement:{...a4,paper:'statement'},hidden:{...a4,prices:false},
        many:{...a4,rows:Array.from({length:100},(_,i) => ({id:i+1,qty:1}))}}
      for (const [name,sample] of Object.entries(papers)) {
        const v = await preview(sample,false)
        const pw = v.win.webContents
        assert.equal(await pw.executeJavaScript("typeof window.erpSample"),'undefined')
        const layout = await pw.executeJavaScript("({overflow:document.querySelector('table').scrollWidth-document.querySelector('main').clientWidth,rows:document.querySelectorAll('tbody tr').length})")
        assert.ok(layout.overflow<=0)
        const rule=await pw.executeJavaScript('document.styleSheets[0].cssRules[0].cssText')
        assert.ok(rule.includes(v.width+'mm') && rule.includes(v.height+'mm'), rule)
        if (!sample.prices) assert.ok(await pw.executeJavaScript("!/价格|金额|单价|¥|107[.]60/.test(document.body.textContent)"))
        const pdf = await pw.printToPDF({preferCSSPageSize:true, printBackground:false})
        save(name+'.pdf',pdf)
        reports.push({name, w:v.width, h:v.height, bytes:pdf.length, layout, rule})
        revoke()
        await assert.rejects(submit(v.id,'system'))
      }
      assert.equal(BrowserWindow.getAllWindows().length,1)
      data.samples=reports
      const ipcResult = await evaluate("window.erpSample.preview({paper:'a4',prices:true,rows:[{id:1,qty:1}]})")
      assert.ok(ipcResult.id)
      await evaluate("window.erpSample.dismiss()")
      assert.equal(BrowserWindow.getAllWindows().length,1)
      data.previewRoundTrip=true
      await evaluate("document.querySelector('#preview').click()")
      for (let i=0;i<80 && await evaluate("document.querySelector('#print').disabled");i++) await pause(50)
      assert.equal(await evaluate("document.querySelector('#print').disabled"),false)
      revoke()
      await frames()
      assert.equal(await evaluate("document.querySelector('#print').disabled"),true)
      data.closeInvalidatesPreview=true
      data.memory=memory()
    }
    if (mode === 'memory') {
      for(let i=0;i<5;i++) {
        await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click()")
        await frames()
        await evaluate("document.querySelector('#load').click()")
        await frames()
      }
      data.warmups=5
      await pause(60000)
      const marks=[memory()]
      for (let i=1;i<=100;i++) {
        await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click()")
        await frames()
        assert.equal(await evaluate("document.querySelector('#count').textContent"),'0')
        await evaluate("document.querySelector('#load').click()")
        await frames()
        assert.equal(await evaluate("document.querySelector('#count').textContent"),'7')
        if (i%25===0) marks.push(memory())
      }
      await pause(60000)
      marks.push(memory())
      data.marks=marks
      data.repetitions=100
      data.workload='clear-reload-synthetic-sale'
    }
    if (mode === 'idle') {
      const icon = await app.getFileIcon(process.execPath, {size:'small'})
      const tray = new Tray(icon)
      tray.setToolTip('ERP 2 · 八小时托盘资源测试')
      tray.setContextMenu(Menu.buildFromTemplate([{label:'结束测试并退出',click:()=>app.quit()}]))
      win.hide()
      try {
        await pause(60000)
        const t=performance.now()
        const marks=[memory()]
        save('point-0.json',JSON.stringify(marks[0]))
        for (let i=1;i<=16;i++) {
          await pause(Math.max(0,i*1800000 - (performance.now()-t)))
          assert.ok(!tray.isDestroyed() && !win.isVisible() && h.second()===0)
          marks.push(memory())
          save('point-'+i+'.json',JSON.stringify(marks.at(-1)))
        }
        data.durationMs=performance.now()-t
        data.marks=marks
        data.tray=true
        data.workload='hidden-window-no-network'
      } finally { tray.destroy() }
    }
    if (mode === 'system' || mode === 'confirm' || mode === 'pdfcancel' || mode === 'direct') {
      const v=await preview(a4,true)
      const queue='ERP2-Lab-'+run
      if (mode === 'direct') {
        const match=(await wc.getPrintersAsync()).find(p=>p.name===queue)
        assert.ok(match,'missing isolated PDF queue')
        const summary=JSON.parse(windowsPS(`Get-Printer -Name '${queue}' | Select-Object DriverName,PortName,Shared | ConvertTo-Json -Compress`))
        assert.equal(summary.DriverName,'Microsoft Print To PDF')
        assert.equal(summary.PortName,join(folder,'printed.pdf'))
        assert.equal(summary.Shared,false)
        data.queue=summary.DriverName
      }
      save('dialog-ready.json',JSON.stringify({pid:process.pid,ids:app.getAppMetrics().map(m=>m.pid)}))
      const t=performance.now()
      data.submittedAt=new Date().toISOString()
      data.print=await submit(v.id,mode==='direct'?'direct':'system',queue)
      data.resolvedAt=new Date().toISOString()
      data.printMs=performance.now()-t
      // PDF 保存框取消的回调因驱动而异。只记录实际回调，另核对操作时间、文件和队列。
      if (mode==='pdfcancel') data.observationOnly=true
      else if (mode!=='system') assert.equal(data.print,'accepted')
      else assert.equal(data.print,'cancelled')
      if(mode!=='direct') assert.ok(Number(data.printMs)>=45000,'wait at least 45 s before answering')
    }
    data.ok=true
  } catch (e) {
    data.ok=false
    data.message=e instanceof Error ? e.message : String(e)
    data.body=await evaluate("document.body.innerText.slice(0,600)").catch(()=>null)
    save('error.png',(await wc.capturePage()).toPNG())
    throw e
  } finally {
    save('result.json',JSON.stringify(data,null,2))
  }
}
