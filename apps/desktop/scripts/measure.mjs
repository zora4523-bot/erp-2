// 从设备原始文件独立复算。缺样、跨版本、错误的进程树或超预算均返回非零。
// node scripts/measure.mjs <证据目录> [--before-idle]
import { readFileSync, existsSync } from 'node:fs'
import { join } from 'node:path'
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
function runs(mode,count=1) {
  const rows=load(mode)
  assert.ok(Array.isArray(rows))
  assert.equal(rows.length,count,mode)
  for(const row of rows) {
    assert.match(row.run,/^[a-f0-9]{32}$/)
    assert.ok(!seen.has(row.run),'duplicate run')
    seen.add(row.run)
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
function resource(mode) {
  const [data]=runs(mode)
  const idle=mode==='idle'
  const marks=data.marks
  assert.equal(marks.length,idle ? 17 : 6)
  const times=marks.map(m=>Date.parse(m.time))
  for (const [i,mark] of marks.entries()){
    assert.deepEqual(mark.missed,[])
    assert.ok(mark.ids.includes(data.pid))
    assert.equal(new Set(mark.ids).size,mark.ids.length)
    assert.deepEqual([...mark.ids].sort(),mark.rows.map(r=>r.Id).sort())
    assert.ok(mark.rows.every(r=>Number.isSafeInteger(r.Handles) && r.Handles>=0 && Number.isSafeInteger(r.Private) && r.Private>=0))
    assert.equal(mark.rows.reduce((n,r)=>n+r.Handles,0),mark.handles)
    assert.equal(mark.rows.reduce((n,r)=>n+r.Private,0)/1048576,mark.privateMiB)
    assert.ok(mark.privateMiB>0 && mark.handles>0)
    assert.ok(Number.isFinite(times[i]) && (!i || times[i]>times[i-1]))
    if(idle) assert.ok(Math.abs(times[i]-times[0]-i*1800000)<15000,'invalid 30-minute sample')
  }
  if (idle) {
    assert.equal(data.tray,true)
    assert.ok(data.durationMs>=28800000 && data.durationMs<28815000)
    assert.equal(data.workload,'hidden-window-no-network')
  } else {
    assert.equal(data.repetitions,100)
    assert.equal(data.warmups,5)
    assert.equal(data.workload,'clear-reload-synthetic-sale')
    assert.ok(times.at(-1)-times.at(-2)>=59950)
  }
  const privateMiB=marks.map(m=>m.privateMiB)
  const handles=marks.map(m=>m.handles)
  return {privateMiB,handles,deltaPct:100*(privateMiB.at(-1)/privateMiB[0]-1),handleDelta:handles.at(-1)-handles[0],
    times:marks.map(m=>m.time),elapsedMs:times.at(-1)-times[0]}
}
const [check]=runs('check')
assert.deepEqual(check.qty,[53,52])
assert.equal(check.secondSignals,1)
assert.equal(check.previewRoundTrip,true)
assert.equal(check.closeInvalidatesPreview,true)
for (const k of ['imeEventSuppressed','scanWhileChoosingSuppressed','fullWidthDigits','repeatedKeySuppressed']) assert.equal(check[k],true)
assert.ok(check.twoScansMs>0 && check.twoScansMs<1000)
assert.match(runs('missing')[0].missingBridge,/缺少 Windows 设备接口/)
const print={}
for (const mode of ['direct','system','confirm','pdfcancel']){
  const [r]=runs(mode)
  assert.ok(Number.isFinite(r.printMs) && r.printMs>0)
  assert.ok(Math.abs(Date.parse(r.resolvedAt)-Date.parse(r.submittedAt)-r.printMs)<1000)
  if(mode!=='direct') assert.ok(r.printMs>=45000)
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
assert.equal(browser.compareWith,check.run)
assert.deepEqual(browser.dimensions,check.dimensions)
assert.deepEqual(browser.qty,check.qty)
assert.equal(browser.warmups,5)
assert.ok(browser.ok && browser.mockBridge && !browser.service && browser.platform==='win32')
const cold=stats(runs('cold',10).map(r=>r.startToUsableMs),10)
const scan=stats(check.scanMs,100)
const reference=stats(browser.scanMs,100)
const memory=resource('memory')
const idle=before?null:resource('idle')
const msixMiB=info.bytes/1048576
const within={size:msixMiB<=150,cold:cold.median<=3000,scan:scan.p95<=300,
  private:memory.privateMiB[0]<=450,after100:memory.deltaPct<=20,...(idle?{tray:idle.deltaPct<=20}:{})}
console.log(JSON.stringify({scope:'synthetic-only',version:info.version,msix:info.msix,msixMiB,cold,scan,reference,
  twoScansMs:check.twoScansMs,print,memory,idle,within,requiresReview:['handles','physical devices','target images','business workload']},null,2))
if(!Object.values(within).every(Boolean)) process.exitCode=1
