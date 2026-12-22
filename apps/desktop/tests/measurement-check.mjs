// 对本次设备记录制作临时副本，确认复算工具不会放行缺样、跨包或超预算结果。
// node tests/measurement-check.mjs <设备记录目录> [--before-idle]
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { mkdtempSync,rmSync,writeFileSync,copyFileSync,readFileSync,existsSync } from 'node:fs'

const root=process.argv[2]??'dist/evidence'
const before=process.argv[3]==='--before-idle'
assert.ok(process.argv.length<4 || (before && process.argv.length===4))
const script=fileURLToPath(new URL('../scripts/measure.mjs',import.meta.url))
const scratch=mkdtempSync(join(tmpdir(),'erp2-stage1-metrics-'))
const file=name=>name+'.json'
const samples=['package-info','cold','check','missing','memory','windows','confirm','system','direct','directhidden','directmany','directstatement','pdfcancel','browser','late']
if(!before) samples.push('idle')
const run=()=>spawnSync(process.execPath,[script,scratch,...(before ? ['--before-idle'] : [])],{encoding:'utf8'})
function negative(name,mutate,description) {
  const path=join(scratch,file(name))
  const original=readFileSync(path)
  const sample=JSON.parse(original.toString().replace(/^\uFEFF/,''))
  mutate(sample)
  writeFileSync(path,JSON.stringify(sample))
  assert.equal(run().status,1,'accepted invalid evidence: '+description)
  writeFileSync(path,original)
  console.log('REJECT',description)
}
function handleClimb([row]) {
  const first=row.marks[0].handles
  for (const [i,mark] of row.marks.entries()) {
    const expected=first+i
    mark.rows[0].Handles+=expected-mark.handles
    mark.handles=expected
  }
}
function commitGrowth([row]) {
  const last=row.marks.at(-1)
  const extra=Math.ceil(row.marks[0].commitMiB+1)*1048576
  last.rows[0].Commit+=extra
  last.commitMiB+=extra/1048576
}
try {
  for(const name of samples) {
    let source=join(root,file(name))
    if(name==='package-info' && !existsSync(source))source=join(root,'..',file(name))
    copyFileSync(source,join(scratch,file(name)))
  }
  const normal=run()
  assert.equal(normal.status,0,normal.stderr)
  assert.equal(JSON.parse(normal.stdout).idle===null,before)
  console.log('OK unchanged sample set')
  negative('cold',rows=>rows.pop(),'missing process start')
  negative('cold',rows=>{rows[1].run=rows[0].run},'duplicated process start')
  negative('memory',([r])=>{r.asar='0000'},'different installed build')
  negative('memory',([r])=>{r.marks[0].rows.pop()},'incomplete process set')
  negative('memory',([r])=>{r.marks[0].handles+=1},'mismatched handle sum')
  negative('memory',([r])=>{r.marks[0].rows[0].Commit++},'mismatched private bytes')
  negative('memory',commitGrowth,'private byte growth over budget')
  negative('memory',handleClimb,'continuous handle growth')
  negative('windows',handleClimb,'continuous preview handle growth')
  negative('windows',([r])=>{r.marks[2].rows[0].Commit=undefined},'missing preview commit')
  negative('check',([r])=>{r.keyEvents.down=0},'no keyDown on native path')
  negative('check',([r])=>{r.pasteAfterComposition=false},'rejected paste after composition')
  negative('check',([r])=>{r.choiceCleanup[1].left='000'},'residual duplicate-code input')
  negative('check',([r])=>{r.identity.matchesInstallLocation=false},'wrong registered path')
  negative('check',([r])=>{r.scanMs.pop()},'missing scan')
  negative('check',([r])=>{r.scanMs.fill(301,94)},'P95 over budget')
  negative('missing',([r])=>{r.boot.splice(3,1)},'missing blocked stage')
  negative('missing',([r])=>{r.noBarcode=false},'unblocked entry')
  negative('missing',([r])=>{r.emptyStorage=false},'storage written on missing bridge')
  negative('missing',([r])=>{r.timeoutMs=20000},'driver timeout below internal limit')
  negative('missing',([r])=>{r.exitCode=null},'missing process exit code')
  negative('cold',([r])=>{r.boot[2].pid++},'unrelated PID in startup trace')
  negative('cold',([r])=>{r.boot[1].ms=-10},'backwards startup clock')
  negative('check',([r])=>{r.secondExit=null},'second instance not reaped')
  negative('check',([r])=>{r.reuseRevokesOldId=false},'old print token accepted')
  negative('check',([r])=>{r.paperCleared=6},'missing paper erase')
  negative('windows',([r])=>{r.viewer.cleared--},'preview left in memory')
  negative('windows',([r])=>{r.viewer.destroyed=false},'host still open')
  negative('windows',([r])=>{r.viewer.released.ids.push(999999)},'extra process after destruction')
  negative('windows',([r])=>{r.viewer.renderer=r.viewer.rootRenderer},'renderer shared with main document')
  negative('windows',([r])=>{r.viewer.renderer=123456789},'unknown renderer')
  negative('check',([r])=>{r.paperIsolated=false},'session shared with main document')
  negative('check',([r])=>{r.resetSizeAndZoom=false},'stale preview geometry')
  negative('direct',([r])=>{r.disposedAfterSubmit=false},'submitted viewer reused')
  negative('missing',([r])=>{r.responseMs=60001;r.elapsedMs=60005},'delayed result')
  negative('directhidden',([r])=>{r.sheet.prices=true},'incorrect printed price setting')
  negative('system',([r])=>{r.print='accepted'},'system cancellation reported as accepted')
  negative('late',r=>{r.events[1].value='accepted'},'changed timer result')
  negative('package-info',r=>{r.bytes=150*1048576+1},'MSIX over budget by one byte')
  if(!before) {
    negative('idle',commitGrowth,'tray private byte growth over budget')
    negative('idle',handleClimb,'continuous tray handle growth')
    negative('idle',([r])=>{r.marks[2].ids.pop();r.marks[2].rows.pop()},'tray PID set changed')
    negative('idle',([r])=>{r.marks.pop()},'missing final tray sample')
    negative('idle',([r])=>{r.marks[3].time=r.marks[2].time},'incorrect tray interval')
  }
  assert.equal(run().status,0)
} finally { rmSync(scratch,{recursive:true,force:true}) }
