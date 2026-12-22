import assert from 'node:assert/strict'

// 与主进程 progress() 独立定义，缺少任何一步均不能作为成功记录。
export const bootModes = ['check','cold','missing']
export const startupLimit = 60000

export function verifyBoot(record) {
  const {mode,run,pid,exitCode,responseMs,elapsedMs,timeoutMs,boot}=record
  assert.equal(exitCode,0)
  assert.ok(Number.isInteger(pid) && pid>0)
  assert.ok(Number.isFinite(timeoutMs) && Number.isFinite(responseMs) && responseMs>0 && responseMs<timeoutMs)
  assert.ok(Number.isFinite(elapsedMs) && elapsedMs>=responseMs)
  if (!bootModes.includes(mode)) return
  assert.equal(timeoutMs,mode==='check'?100000:startupLimit)
  const special=mode==='missing'?['blocked','screenshot']:mode==='check'?['second-exited']:[]
  const expected=['start','app-ready','window-shown',...special,'query-identity','verified']
  assert.deepEqual(boot.map(b=>b.stage),expected)
  for (const [i,b] of boot.entries()) {
    assert.equal(b.mode,mode)
    assert.equal(b.run,run)
    assert.equal(b.pid,pid)
    assert.ok(Number.isFinite(b.ms) && b.ms>0 && (!i || b.ms>=boot[i-1].ms))
    assert.ok(Number.isFinite(Date.parse(b.at)) && (!i || Date.parse(b.at)>=Date.parse(boot[i-1].at)))
  }
  assert.ok(boot.at(-1).ms-boot[0].ms<=responseMs+10)
  if (mode==='check') assert.equal(record.secondExit,0)
  if (mode==='missing') {
    assert.equal(record.noBarcode,true)
    assert.equal(record.emptyStorage,true)
    assert.match(record.missingBridge,/缺少 Windows 设备接口/)
  }
}
