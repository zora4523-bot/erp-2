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
const samples=['package-info','cold','check','missing','memory','confirm','system','direct','pdfcancel','browser','late']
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
  negative('check',([r])=>{r.scanMs.pop()},'missing scan')
  negative('check',([r])=>{r.scanMs.fill(301,94)},'P95 over budget')
  negative('system',([r])=>{r.print='accepted'},'system cancellation reported as accepted')
  negative('late',r=>{r.events[1].value='accepted'},'changed timer result')
  negative('package-info',r=>{r.bytes=150*1048576+1},'MSIX over budget by one byte')
  if(!before) {
    negative('idle',([r])=>{r.marks.pop()},'missing final tray sample')
    negative('idle',([r])=>{r.marks[3].time=r.marks[2].time},'incorrect tray interval')
  }
  assert.equal(run().status,0)
} finally { rmSync(scratch,{recursive:true,force:true}) }
