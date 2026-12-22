// 从设备原始文件独立复算。缺样、跨版本、错误的进程树或超预算均返回非零。
// node scripts/measure.mjs <证据目录> [--before-idle]
import { readFileSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { resource } from './resource.mjs'
import { verifyBoot } from './boot.mjs'
import assert from 'node:assert/strict'
const dir=process.argv[2]??'dist/evidence'
const before=process.argv[3]==='--before-idle'
assert.ok(process.argv.length<4 || (before && process.argv.length===4))
const json=file=>JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,''))
const load=name=>json(join(dir,name+'.json'))
const info=existsSync(join(dir,'package-info.json')) ? load('package-info') : json(join(dir,'..','package-info.json'))
for(const hash of [info.asar,info.msix,info.lock,info.runtime]) assert.match(hash,/^[a-f0-9]{64}$/)
assert.ok(Number.isSafeInteger(info.bytes)&&info.bytes>0)
const seen=new Set()
let signer
function runs(mode,count=1) {
  const rows=load(mode)
  assert.ok(Array.isArray(rows))
  assert.equal(rows.length,count,mode)
  for(const row of rows) {
    assert.match(row.run,/^[a-f0-9]{32}$/)
    assert.ok(!seen.has(row.run),'duplicate run')
    seen.add(row.run)
    verifyBoot(row)
    assert.equal(row.electron,'45.8.2')
    assert.deepEqual(row.identity,{packageFullName:'ERP2.Windows.Stage1_'+info.version+'.0_x64__7v1p1gn2kqzh8',
      publisher:'CN=ERP2 Windows Stage1 Lab',executable:'ERP2Lab.exe',matchesInstallLocation:true})
    assert.match(row.signer,/^[0-9a-f]{40}$/i)
    signer??=row.signer
    assert.equal(row.signer,signer)
    for (const [field,value] of Object.entries({ok:true,mode,packaged:true,store:true,version:info.version,
      platform:'win32',arch:'x64',msix:info.msix,asar:info.asar})) assert.equal(row[field],value,mode+' '+field)
  }
  return rows
}
function stats(readings,n) {
  assert.ok(Array.isArray(readings)&&readings.length===n)
  assert.ok(readings.every(v=>Number.isFinite(v)&&v>0))
  const sorted=readings.toSorted((a,b)=>a-b)
  return {n,min:sorted[0],median:(sorted[(n-1)>>1]+sorted[n>>1])/2,p95:sorted[Math.ceil(n*.95)-1],max:sorted[n-1]}
}
const [check]=runs('check')
assert.deepEqual(check.qty,[53,52])
assert.equal(check.secondSignals,1)
assert.deepEqual(check.keyEvents,{down:12,up:12,input:12})
assert.ok(check.pasteAfterComposition===true && check.rescanAfterChoice===true)
assert.deepEqual(check.choiceCleanup,['escape','cancel','select'].map(action=>({action,left:'',open:false,qty:action==='select'?108:107})))
assert.equal(check.previewRoundTrip,true)
assert.equal(check.closeInvalidatesPreview,true)
assert.equal(check.paperCleared,7)
assert.equal(check.paperIsolated,true)
assert.equal(check.resetSizeAndZoom,true)
assert.deepEqual(check.samples.map(s=>s.name),['a4','triple','r80','r58','statement','hidden','many'])
assert.equal(check.reuseRevokesOldId,true)
assert.equal(check.destroyedAtEnd,true)
for (const k of ['imeEventSuppressed','scanWhileChoosingSuppressed','fullWidthDigits','repeatedKeySuppressed']) assert.equal(check[k],true)
assert.ok(check.twoScansMs>0 && check.twoScansMs<1000)
assert.match(runs('missing')[0].missingBridge,/缺少 Windows 设备接口/)
const print={}
for (const mode of ['direct','directmany','directhidden','directstatement','system','confirm','pdfcancel']){
  const direct=mode.startsWith('direct')
  const [r]=runs(mode)
  assert.equal(r.disposedAfterSubmit,true)
  assert.ok(Number.isFinite(r.printMs) && r.printMs>0)
  assert.ok(Math.abs(Date.parse(r.resolvedAt)-Date.parse(r.submittedAt)-r.printMs)<1000)
  if(!direct) assert.ok(r.printMs>=45000)
  else {
    assert.equal(r.queue,'Microsoft Print To PDF')
    assert.ok(r.printMs<30000)
  }
  assert.deepEqual(r.sheet,{paper:mode==='directstatement'?'statement':'a4',
    prices:mode!=='directhidden',rows:mode==='directmany'?100:4})
  if(mode==='pdfcancel'){
    assert.equal(r.observationOnly,true)
    assert.ok(['accepted','cancelled','unknown'].includes(r.print))
  } else assert.equal(r.print,mode==='system'?'cancelled':'accepted')
  print[mode]={callback:r.print,ms:r.printMs}
}
const late=load('late')
assert.equal(late.version,info.version)
assert.equal(late.platform,'win32')
assert.ok(late.simulatedDriver && late.realClock && late.ok)
assert.deepEqual(late.events.map(e=>e.name),['submit','settled','late-callback'])
assert.equal(late.events[1].value,'unknown')
assert.ok(late.events[1].ms>=29900 && late.events[1].ms<35000 && late.events[2].ms>=40000)
const browser=load('browser')
assert.equal(browser.asar,info.asar)
assert.equal(browser.version,info.version)
for (const file of ['index.html','screen.js','screen.css']) assert.match(browser.assets[file],/^[0-9a-f]{64}$/)
assert.equal(browser.compareWith,check.run)
assert.deepEqual(browser.dimensions,check.dimensions)
assert.deepEqual(browser.qty,check.qty)
assert.equal(browser.warmups,5)
assert.ok(browser.ok && browser.mockBridge && !browser.service && browser.platform==='win32')
const cold=stats(runs('cold',10).map(r=>r.startToUsableMs),10)
const scan=stats(check.scanMs,100)
const reference=stats(browser.scanMs,100)
const renderer=stats(check.rendererMs,100)
const browserRenderer=stats(browser.rendererMs,100)
const memory=resource('memory',runs('memory')[0])
const previews=resource('windows',runs('windows')[0])
const idle=before?null:resource('idle',runs('idle')[0])
const msixMiB=info.bytes/1048576
const within={size:msixMiB<=150,cold:cold.median<=3000,scan:scan.p95<=300,
  renderer:renderer.p95<=300,private:memory.privateMiB[0]<=450,after100:memory.deltaPct<=20,
  after100Commit:memory.commitDeltaPct<=20,after100Handles:memory.trend.ok,
  previews:previews.deltaPct<=20,previewCommit:previews.commitDeltaPct<=20,previewHandles:previews.trend.ok,
  ...(idle?{tray:idle.deltaPct<=20,trayCommit:idle.commitDeltaPct<=20,trayHandles:idle.trend.ok}:{})}
console.log(JSON.stringify({scope:'synthetic-only',version:info.version,msix:info.msix,msixMiB,cold,scan,reference,renderer,browserRenderer,
  twoScansMs:check.twoScansMs,print,memory,previews,idle,within,requiresReview:['handles','physical devices','target images','business workload']},null,2))
if(!Object.values(within).every(Boolean)) process.exitCode=1
