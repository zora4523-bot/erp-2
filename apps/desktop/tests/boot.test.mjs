import test from 'node:test'
import assert from 'node:assert/strict'
import { verifyBoot } from '../scripts/boot.mjs'

function record(mode='missing') {
  const value={mode,run:'test-run',pid:42}
  const special={missing:['blocked','screenshot'],check:['second-exited'],cold:[]}
  const steps=['start','app-ready','window-shown',...special[mode],'query-identity','verified']
  const boot=steps.map((stage,i)=>({...value,stage,at:new Date(1000+i*30).toISOString(),ms:30*i+1}))
  return {...value,exitCode:0,responseMs:300,elapsedMs:400,timeoutMs:mode==='check'?100000:60000,
    noBarcode:true,emptyStorage:true,missingBridge:'缺少 Windows 设备接口',secondExit:0,boot}
}
test('启动、缺桥和第二实例使用独立阶段清单',()=>{
  for (const mode of ['cold','check','missing']) verifyBoot(record(mode))
  verifyBoot({...record(),responseMs:59990,elapsedMs:60360})
  const check=record('check')
  check.secondExit=null
  assert.throws(()=>verifyBoot(check))
})
test('逐步拒绝丢失阶段、错误进程、时间倒挂、非零退出和错误页开放输入',()=>{
  for (const change of [
    r=>r.boot.splice(3,1), r=>r.boot.reverse(), r=>{r.boot[1].pid++},
    r=>{r.boot[2].ms=1}, r=>{r.boot[1].at='x'}, r=>{r.boot[1].run='previous'},
    r=>{r.exitCode=1}, r=>{r.responseMs=60001;r.elapsedMs=60002}, r=>{r.elapsedMs=120}, r=>{r.timeoutMs=20000},
    r=>{r.noBarcode=false}, r=>{r.emptyStorage=false}
  ]) {
    const row=record()
    change(row)
    assert.throws(()=>verifyBoot(row))
  }
})
