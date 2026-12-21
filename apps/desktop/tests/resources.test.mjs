import test from 'node:test'
import assert from 'node:assert/strict'
import { handleTrend, resource } from '../scripts/resource.mjs'

test('句柄复核允许短暂尖峰，拒绝小幅单调攀升和净增超线', () => {
  assert.ok(handleTrend([2334,2347,2341,2334,2347,2340]).ok)
  assert.ok(handleTrend([500,500,500,500,500,500]).ok)
  assert.ok(!handleTrend([500,501,502,503,504,505]).ok)
  assert.ok(!handleTrend([500,500,501,501,502,503]).ok)
  assert.ok(!handleTrend([500,498,507,498,501,517]).ok)
  assert.ok(!handleTrend([500,510,509,511,514,517]).ok)
})
test('托盘首点过后仍须拦截长时间缓慢爬升及较大净增', () => {
  const flat=Array.from({length:17},(_,i)=>2328+(i%2))
  assert.ok(handleTrend(flat).ok)
  const climb=flat.map((_,i)=>i===0?2343:2328+i)
  assert.ok(!handleTrend(climb).ok)
  const jump=flat.with(16,2401)
  assert.ok(!handleTrend(jump).ok)
})

test('连续操作句柄阶梯式上涨后只持平，仍判定异常', () => {
  const trend=handleTrend([2334,2344,2344,2354,2364,2364])
  assert.ok(trend.sustained && !trend.ok)
})
test('托盘启动回落不能抵消后续每小时的增长', () => {
  const trend=handleTrend([2343,2328,2328,2334,2334,2340,2340,2346,2346,2352,2352,2358,2358,2364,2364,2370,2370])
  assert.equal(trend.delta,27)
  assert.equal(trend.adjustedDelta,42)
  assert.ok(trend.sustained && !trend.ok)
})
test('托盘全程净降，末尾小幅波动不误判为持续上升', () => {
  const series=[2343,...Array(12).fill(2328),2327,2328,2329,2330]
  assert.ok(handleTrend(series).ok)
  assert.ok(!handleTrend(series.with(16,2378)).ok)
})

function fixture() {
  return {pid:1,tray:true,workload:'hidden-window-no-network',durationMs:28800000,
    marks:Array.from({length:17},(_,i)=>({
      ids:[1,2],missed:[],time:new Date(1800000*i).toISOString(),handles:550,privateMiB:10,commitMiB:20,
      rows:[{Id:1,Private:6*1048576,Commit:15*1048576,Handles:350},
        {Id:2,Private:4*1048576,Commit:5*1048576,Handles:200}]
    }))}
}
test('驻留工作集回落也保留私有字节增幅和逐点计数', () => {
  const src=fixture(), last=src.marks.at(-1)
  last.rows[0].Private=1*1048576
  last.rows[0].Commit=20*1048576
  last.privateMiB=5
  last.commitMiB=25
  const m=resource('idle',src)
  assert.equal(m.deltaPct,-50)
  assert.equal(m.commitDeltaPct,25)
  assert.equal(m.commitMiB.length,17)
})
test('复核拒绝漏采提交内存、加总不符和偷偷替换的进程', () => {
  for (const change of [
    p=>{delete p.rows[0].Commit},p=>{p.commitMiB++},
    p=>{p.ids[1]=3;p.rows[1].Id=3},p=>{p.handles++}
  ]) {
    const src=fixture()
    change(src.marks[9])
    assert.throws(()=>resource('idle',src))
  }
})
