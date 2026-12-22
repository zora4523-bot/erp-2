/** 仅用于技术验证版，固定样例和输出目录。普通启动不采集、不触发回放。 */
import { app, BrowserWindow, Menu, Tray } from 'electron'
import { strict as assert } from 'node:assert'
import { appendFileSync, existsSync, mkdirSync, renameSync, watch, writeFileSync } from 'node:fs'
import { execFileSync, spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { setTimeout as pause } from 'node:timers/promises'
import { type Sample, type PrintMode, type PrintResult, sampleRows, installScanProbe } from './domain'

export function checkOptions(args: string[]) {
  const match = args.map(a => /^--sample=(cold|check|missing|memory|windows|system|confirm|pdfcancel|direct|directmany|directhidden|directstatement|idle|observe)-([0-9a-f]{32})$/.exec(a)).find(Boolean)
  return match ? { mode:match[1], run:match[2] } : undefined
}
type Options = NonNullable<ReturnType<typeof checkOptions>>
type Host = {
  win:BrowserWindow; started:number; second:() => number
  preview:(input:unknown, show:boolean) => Promise<{win:BrowserWindow;id:string;width:number;height:number}>
  submit:(id:string, mode:PrintMode, queue?:string) => Promise<PrintResult>
  revoke:() => void; discard:() => void; cleared:() => Promise<void>; state:() => WindowState
}

type WindowState = {
  id:string|null; viewId:number|null; busy:boolean; printing:boolean; generation:number; visible:boolean; windows:number
}
function runFolder(opt:Options) {
  const folder=join(homedir(),'ERP2-Sample-Results',opt.run)
  mkdirSync(folder,{recursive:true})
  return folder
}

// 身份查询或无桥渲染卡住时，外层仍可读取已完成的步骤。
export function progress(opt:Options|undefined, stage:string) {
  if (opt && ['check','missing','cold'].includes(opt.mode)) {
    const data={mode:opt.mode,run:opt.run,pid:process.pid,stage,at:new Date().toISOString(),ms:performance.now()}
    appendFileSync(join(runFolder(opt),'boot.jsonl'),JSON.stringify(data)+'\n')
  }
}

/** 仅供主动启动的样单观察模式使用。按序号报告固定字段，不接受脚本、文件名或业务操作。 */
export function observe(opt:Options,win:BrowserWindow,state:()=>WindowState) {
  const folder=runFolder(opt)
  const file=(name:string)=>join(folder,name)
  const save=(name:string,v:unknown)=>{
    writeFileSync(file(name+'.partial'),JSON.stringify(v),{flag:'wx'})
    renameSync(file(name+'.partial'),file(name+'.json'))
  }
  let last=0, running=false, stopped=false
  async function snapshot(seq:number) {
    const before=state()
    const at=new Date().toISOString()
    try {
      const query=win.webContents.executeJavaScript(`(() => {
        const b=document.querySelector('#print'), p=document.querySelector('#preview')
        return { ready:b.dataset.ready==='true', busy:b.dataset.busy==='true',
          disabled:b.disabled, aria:b.getAttribute('aria-disabled'), previewDisabled:p.disabled,
          status:document.querySelector('#status').textContent, focused:document.hasFocus(), time:new Date().toISOString() }
      })()`)
      let timer:NodeJS.Timeout|undefined
      const deadline=new Promise<never>((_,reject)=>{
        timer=setTimeout(()=>reject(new Error('读取页面超时')),1800)
      })
      const dom=await Promise.race([query,deadline]).finally(()=>clearTimeout(timer))
      save('pair-'+seq,{seq,at,before,dom,after:state(),finished:new Date().toISOString()})
    } catch (error) {
      const reason=error instanceof Error ? error.message.slice(0,240) : '预览观察失败'
      save('fault-'+seq,{seq,at,before,after:state(),reason})
    }
  }
  // 观察指令只允许连续编号。即使系统合并或漏发通知，仍能顺序读完留在磁盘上的请求。
  async function drain() {
    if (running || stopped) return
    running=true
    try {
      while(!stopped && last<9999 && existsSync(file('inspect-'+(last+1)))) await snapshot(++last)
    } finally { running=false }
  }
  const reader=watch(folder,(_event,name)=>{
    if (!name || name.startsWith('inspect-')) void drain()
  })
  reader.on('error',()=>reader.close())
  const timer=setInterval(()=>void drain(),125)
  win.once('closed',()=>{ stopped=true; clearInterval(timer); reader.close() })
  save('observer',{pid:process.pid,version:app.getVersion(),packaged:app.isPackaged,store:!!process.windowsStore,
    run:opt.run,at:new Date().toISOString()})
}


function windowsPS(expression:string) {
  return execFileSync('powershell.exe', ['-NoProfile','-NonInteractive','-Command',
    "$ErrorActionPreference='Stop';" + expression], { windowsHide:true, encoding:'utf8', timeout:25_000 }).trim()
}

function installedIdentity() {
  // 在操作计时结束后独立读实际安装目录和当前 Appx 注册，避免把查包耗时算入冷启动。
  const reg = JSON.parse(windowsPS(`$x=@(Get-AppxPackage -Name ERP2.Windows.Stage1)
    if($x.Count -ne 1){throw 'missing registration'}
    $x[0] | Select-Object PackageFullName,Publisher,InstallLocation,Status | ConvertTo-Json -Compress`))
  assert.equal(process.execPath.toLowerCase(),join(reg.InstallLocation,'ERP2Lab.exe').toLowerCase())
  assert.equal(basename(dirname(process.execPath)).toLowerCase(),reg.PackageFullName.toLowerCase())
  assert.equal(reg.Publisher, 'CN=ERP2 Windows Stage1 Lab')
  assert.ok(reg.PackageFullName.startsWith('ERP2.Windows.Stage1_' + app.getVersion() + '.0_x64__'))
  return {packageFullName:reg.PackageFullName,publisher:reg.Publisher,
    executable:basename(process.execPath),matchesInstallLocation:true}
}

function memory() {
  const ids = app.getAppMetrics().map(p => p.pid)
  const rows: {Id:number;Private:number;Commit:number;Handles:number}[] = JSON.parse(windowsPS(
    `$p=@(${ids.join(',')}); $rows=@(Get-CimInstance Win32_PerfRawData_PerfProc_Process |
    Where-Object { $p -contains $_.IDProcess } |
    Select-Object @{n='Id';e={$_.IDProcess}},@{n='Private';e={[long]$_.WorkingSetPrivate}},@{n='Commit';e={[long]$_.PrivateBytes}},@{n='Handles';e={$_.HandleCount}});
    ConvertTo-Json -Compress -InputObject $rows`))
  assert.ok(rows.some(r => r.Id === process.pid && r.Private > 0))
  assert.ok(rows.every(r => Number.isSafeInteger(r.Commit) && r.Commit > 0))
  return {ids,rows,missed:ids.filter(id => !rows.some(r => r.Id === id)),time:new Date().toISOString(),
    handles:rows.reduce((n,r) => n + r.Handles,0),
    commitMiB:rows.reduce((n,r) => n + r.Commit,0) / 1048576,
    privateMiB:rows.reduce((n,r) => n + r.Private,0) / 1048576}
}

export async function runChecks(options: Options, h: Host) {
  const {win, preview, revoke, submit} = h
  const wc = win.webContents
  const {mode,run} = options
  const folder = runFolder(options)
  const save = (file:string, bytes:Buffer | string) => writeFileSync(join(folder,file),bytes,{flag:'wx'})
  const data: Record<string, unknown> = {
    mode, run, version:app.getVersion(), pid:process.pid, electron:process.versions.electron,
    node:process.versions.node, platform:process.platform, arch:process.arch,
    packaged:app.isPackaged, store:!!process.windowsStore, sessionName:process.env.SESSIONNAME ?? null
  }
  const evaluate = (js:string) => wc.executeJavaScript(js)
  const frames = () => evaluate('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))')
  const a4:Sample = {paper:'a4',rows:sampleRows(),prices:true}
  const driverSheets: Record<string,Sample> = {
    direct:a4, directhidden:{...a4,prices:false}, directstatement:{...a4,paper:'statement'},
    directmany:{...a4,rows:Array.from({length:100},(_,i) => ({id:i+1,qty:1}))}
  }
  const direct=Object.hasOwn(driverSheets,mode)
  try {
    if (mode === 'missing') {
      await frames()
      assert.equal(await evaluate('typeof window.erpSample'),'undefined')
      assert.equal(await evaluate("document.querySelector('#barcode')"),null)
      const msg = await evaluate("document.querySelector('[role=alert]')?.textContent")
      assert.match(msg,/缺少 Windows 设备接口/)
      assert.equal(await evaluate('localStorage.length + sessionStorage.length'),0)
      data.missingBridge = msg
      data.noBarcode=true
      data.emptyStorage=true
      progress(options,'blocked')
      save('missing.png',(await wc.capturePage()).toPNG())
      progress(options,'screenshot')
      progress(options,'query-identity')
      data.identity=installedIdentity()
      progress(options,'verified')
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
      let childError: Error|undefined
      another.once('error', e=>{ childError=e })
      try {
        for (let i=0;i<120 && !childError && (!h.second() || another.exitCode===null);i++) await pause(100)
        if (childError) throw childError
        data.secondExit=another.exitCode
        data.secondSignals=h.second()
        assert.equal(another.exitCode,0,'second instance did not exit cleanly')
        assert.equal(h.second(),1)
        assert.equal(BrowserWindow.getAllWindows().length,1)
        progress(options,'second-exited')
      } finally {
        if (another.pid && another.exitCode===null) {
          another.kill()
          for (let i=0;i<40 && another.exitCode===null;i++) await pause(50)
        }
      }
      win.focus()
      await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click();document.querySelector('#barcode').focus()")
      await frames()
      const type = (code: string) => {
        for (const ch of code) {
          // 全角文本的物理按键仍按 ASCII 键位回放。
          const keyCode=ch.normalize('NFKC')
          wc.sendInputEvent({type:'keyDown',keyCode})
          wc.sendInputEvent({type:'char',keyCode:ch})
          wc.sendInputEvent({type:'keyUp',keyCode})
        }
      }
      const key = (keyCode:string) => {
        wc.sendInputEvent({type:'keyDown',keyCode})
        wc.sendInputEvent({type:'keyUp',keyCode})
      }
      await evaluate(`(() => {
        const field=document.querySelector('#barcode')
        const events=window.testKeys={down:0,up:0,input:0}
        for (const [event,kind] of [['keydown','down'],['keyup','up'],['input','input']]) {
          field.addEventListener(event,e=>{if(event==='input'||e.key.length===1) events[kind]++})
        }
      })()`)
      // 验证两次快速扫描同一数字条码均会累加，不以时间去重。
      const t0=performance.now()
      for (let n=0;n<2;n++) {
        type('000001')
        key('Enter')
      }
      await frames()
      data.twoScansMs=performance.now()-t0
      assert.ok(Number(data.twoScansMs)<1000)
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'2')
      await evaluate("document.querySelector('#clear').click();document.querySelector('#confirm').click();document.querySelector('#barcode').focus()")
      await frames()
      data.keyEvents=await evaluate('window.testKeys')
      assert.deepEqual(data.keyEvents,{down:12,up:12,input:12})
      await evaluate('(' + installScanProbe.toString() + ')()')
      const samples: number[] = []
      for (let i=0;i<105;i++) {
        const code = i % 2 === 0 ? '000001' : 'A104'
        type(code)
        const before = performance.now()
        key('Enter')
        await frames()
        const count = await evaluate("Number(document.querySelector('#count').textContent)")
        if (i>=5) samples.push(performance.now() - before)
        assert.equal(count,i+1,'native key sequence')
      }
      data.scanMs=samples
      await frames()
      const readings: {ms:number;qty:number}[]=await evaluate('window.finishScanMeasurement()')
      assert.equal(readings.length,105)
      assert.ok(readings.every((r,i)=>r.qty===i+1 && r.ms>0))
      data.rendererMs=readings.slice(5).map(r=>r.ms)
      data.qty=await evaluate("[...document.querySelectorAll('tbody b')].map(e=>Number(e.innerText))")
      assert.deepEqual(data.qty,[53,52])
      await evaluate("document.querySelector('#barcode').dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));document.querySelector('#barcode').value='000001';document.querySelector('#barcode').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,isComposing:true}));document.querySelector('#barcode').dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}))")
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      data.imeEventSuppressed=true
      type('DUP')
      key('Enter')
      await frames()
      assert.equal(await evaluate("document.querySelectorAll('.choices button').length"),3)
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      type('000001')
      key('Enter')
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'105')
      assert.equal(await evaluate("document.querySelectorAll('.choices button').length"),3)
      data.scanWhileChoosingSuppressed=true
      await evaluate("document.querySelector('.choices button:last-child').click()")
      await frames()
      type('０００００１')
      key('Enter')
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'106')
      data.fullWidthDigits=true
      await evaluate("const input=document.querySelector('#barcode');input.value='000001';input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,repeat:true}));input.value=''")
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'106')
      data.repeatedKeySuppressed=true

      // 模拟结束组字后立刻粘贴，避免读取或改写测试机的系统剪贴板。
      await evaluate(`(() => {
        const e=document.querySelector('#barcode')
        e.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}))
        e.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,isComposing:true}))
        e.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:''}))
        e.dispatchEvent(new ClipboardEvent('paste',{bubbles:true}))
        e.value='000001'
        e.dispatchEvent(new InputEvent('input',{inputType:'insertFromPaste',data:e.value,bubbles:true}))
      })()`)
      key('Enter')
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'107')
      data.pasteAfterComposition=true
      const choices=[]
      for (const action of ['escape','cancel','select']) {
        type('DUP')
        key('Enter')
        await frames()
        assert.equal(await evaluate("document.querySelectorAll('.choices button').length"),3)
        type('000')
        await frames()
        assert.equal(await evaluate("document.querySelector('#barcode').value"),'000')
        if(action==='escape') key('Escape')
        else await evaluate("document.querySelector('.choices button:"+(action==='cancel'?'last':'first')+"-child').click()")
        await frames()
        const state=await evaluate("({left:document.querySelector('#barcode').value,open:!!document.querySelector('.choices'),qty:Number(document.querySelector('#count').textContent)})")
        assert.deepEqual(state,{left:'',open:false,qty:action==='select'?108:107})
        choices.push({action,...state})
      }
      type('A104')
      key('Enter')
      await frames()
      assert.equal(await evaluate("document.querySelector('#count').textContent"),'109')
      data.choiceCleanup=choices
      data.rescanAfterChoice=true
      await frames()
      await evaluate("document.querySelector('#load').click()")
      await frames()
      data.printers=(await wc.getPrintersAsync()).map(q => ({name:q.name}))
      const reports: unknown[]=[]
      const papers:Record<string,Sample> = {a4, triple:{...a4,paper:'triple'}, r80:{...a4,paper:'r80'},
        r58:{...a4,paper:'r58'}, statement:driverSheets.directstatement,hidden:driverSheets.directhidden,
        many:driverSheets.directmany}
      for (const [name,sample] of Object.entries(papers)) {
        const v = await preview(sample,false)
        const pw = v.win.webContents
        assert.notEqual(pw.session,wc.session)
        assert.notEqual(pw.getOSProcessId(),wc.getOSProcessId())
        assert.equal(v.win.getTitle(),name==='statement'?'ERP 2 · 客户对账单样张':'ERP 2 · 销售单样张')
        if(name==='triple') {
          assert.equal(pw.getZoomLevel(),0)
          assert.deepEqual(v.win.getSize(),[980,760])
        }
        assert.equal(await pw.executeJavaScript("typeof window.erpSample"),'undefined')
        const layout = await pw.executeJavaScript("({overflow:document.querySelector('table').scrollWidth-document.querySelector('main').clientWidth,rows:document.querySelectorAll('tbody tr').length})")
        assert.ok(layout.overflow<=0)
        const rule=await pw.executeJavaScript('document.styleSheets[0].cssRules[0].cssText')
        assert.ok(rule.includes(v.width+'mm') && rule.includes(v.height+'mm'), rule)
        if (!sample.prices) assert.ok(await pw.executeJavaScript("!/价格|金额|单价|¥|107[.]60/.test(document.body.textContent)"))
        const pdf = await pw.printToPDF({preferCSSPageSize:true, printBackground:false})
        save(name+'.pdf',pdf)
        reports.push({name, w:v.width, h:v.height, bytes:pdf.length, layout, rule})
        if(name==='a4') { v.win.setSize(800,625); pw.setZoomLevel(0.5) }
        revoke()
        await h.cleared()
        assert.equal(h.state().id,null)
        assert.ok(!v.win.isVisible())
        assert.equal(await pw.executeJavaScript("document.body.childElementCount===0 && document.styleSheets.length===0"),true)
        await assert.rejects(submit(v.id,'system'))
      }
      assert.equal(BrowserWindow.getAllWindows().length,2)
      data.paperCleared=reports.length
      data.paperIsolated=true
      data.resetSizeAndZoom=true
      data.samples=reports
      const ipcResult = await evaluate("window.erpSample.preview({paper:'a4',prices:true,rows:[{id:1,qty:1}]})")
      assert.ok(ipcResult.id)
      await evaluate("window.erpSample.dismiss()")
      assert.equal(h.state().id,null)
      assert.equal(h.state().visible,false)
      data.previewRoundTrip=true
      await evaluate("document.querySelector('#preview').click()")
      for (let i=0;i<80 && await evaluate("document.querySelector('#print').disabled");i++) await pause(50)
      assert.equal(await evaluate("document.querySelector('#print').disabled"),false)
      for (let i=0;i<80 && !h.state().visible;i++) await pause(50)
      assert.equal(h.state().visible,true,'ready did not show preview')
      const firstId=h.state().id!
      const firstHost=h.state().viewId!
      BrowserWindow.fromId(firstHost)!.close()
      await h.cleared()
      await frames()
      assert.equal(await evaluate("document.querySelector('#print').disabled"),true)
      assert.equal(h.state().id,null)
      assert.equal(h.state().visible,false)
      data.closeInvalidatesPreview=true
      await evaluate("document.querySelector('#preview').click()")
      for (let i=0;i<80 && !h.state().visible;i++) await pause(50)
      const secondView=h.state()
      assert.ok(secondView.id && secondView.id!==firstId && secondView.visible)
      assert.equal(secondView.viewId,firstHost)
      await assert.rejects(submit(firstId,'system'))
      await evaluate("document.querySelector('#prices').click()")
      for (let i=0;i<80 && h.state().visible;i++) await pause(50)
      await h.cleared()
      await frames()
      assert.equal(h.state().id,null)
      await assert.rejects(submit(secondView.id,'system'))
      assert.equal(await evaluate("document.querySelector('#print').disabled"),true)
      data.reuseRevokesOldId=true
      h.discard()
      assert.equal(BrowserWindow.getAllWindows().length,1)
      data.destroyedAtEnd=true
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
    if (mode === 'windows') {
      // 每次撤销旧句柄、擦除文档。保留唯一只读空窗，独立记录最后销毁后的读数。
      const entry=memory()
      let host=0, renderer=0, cleared=0
      let previous=''
      const cycle=async () => {
        const view=await preview(a4,false)
        if (!host) host=view.win.id
        assert.equal(view.win.id,host)
        if (!renderer) renderer=view.win.webContents.getOSProcessId()
        assert.ok(renderer>0 && renderer!==wc.getOSProcessId())
        assert.equal(view.win.webContents.getOSProcessId(),renderer)
        assert.notEqual(view.id,previous)
        previous=view.id
        revoke()
        await h.cleared()
        assert.equal(h.state().id,null)
        assert.ok(!view.win.isDestroyed() && !view.win.isVisible())
        assert.equal(await view.win.webContents.executeJavaScript("!document.body.childElementCount && !document.styleSheets.length"),true)
        assert.equal(BrowserWindow.getAllWindows().length,2)
        cleared++
      }
      for (let i=0;i<5;i++) await cycle()
      await pause(60000)
      const marks=[memory()]
      for(let i=1;i<=100;i++) {
        await cycle()
        if (i%25===0) {
          await pause(1500)
          marks.push(memory())
        }
      }
      await pause(60000)
      marks.push(memory())
      h.discard()
      assert.equal(BrowserWindow.getAllWindows().length,1)
      await pause(5000)
      const released=memory()
      Object.assign(data, {marks,warmups:5,repetitions:100,workload:'open-revoke-a4-preview',
        viewer:{host,renderer,rootRenderer:wc.getOSProcessId(),cleared,entry,released,destroyed:true}})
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
    if (mode === 'system' || mode === 'confirm' || mode === 'pdfcancel' || direct) {
      const sample=direct?driverSheets[mode]:a4
      const v=await preview(sample,true)
      data.sheet={paper:sample.paper,prices:sample.prices,rows:sample.rows.length}
      const queue='ERP2-Lab-'+run
      if (direct) {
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
      data.print=await submit(v.id,direct?'direct':'system',queue)
      data.resolvedAt=new Date().toISOString()
      data.printMs=performance.now()-t
      assert.equal(v.win.isDestroyed(),true)
      assert.equal(h.state().viewId,null)
      assert.equal(h.state().id,null)
      data.disposedAfterSubmit=true
      // PDF 保存框取消的回调因驱动而异。只记录实际回调，另核对操作时间、文件和队列。
      if (mode==='pdfcancel') data.observationOnly=true
      else if (mode!=='system') assert.equal(data.print,'accepted')
      else assert.equal(data.print,'cancelled')
      if(!direct) assert.ok(Number(data.printMs)>=45000,'wait at least 45 s before answering')
    }
    progress(options,'query-identity')
    data.identity=installedIdentity()
    progress(options,'verified')
    data.ok=true
  } catch (e) {
    progress(options,'error')
    data.ok=false
    data.message=e instanceof Error ? e.message : String(e)
    data.body=await evaluate("document.body.innerText.slice(0,600)").catch(()=>null)
    save('error.png',(await wc.capturePage()).toPNG())
    throw e
  } finally {
    save('result.json',JSON.stringify(data,null,2))
  }
}
