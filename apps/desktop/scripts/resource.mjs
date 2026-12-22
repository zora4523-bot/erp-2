import assert from 'node:assert/strict'

// 以下是工程复核线，不替代规划中的私有工作集口径。原始曲线另交人工复核。
// 拦截明显净增、连续攀升和起始回落后的小幅持续爬升，允许短暂尖峰与回落。
export function handleTrend(values) {
  assert.ok([6,17].includes(values.length))
  assert.ok(values.every(v=>Number.isSafeInteger(v) && v>0))
  const delta=values.at(-1)-values[0]
  const baseline=values.length===17?Math.min(values[0],values[1]):values[0]
  const adjustedDelta=values.at(-1)-baseline
  const limit=Math.max(16,Math.ceil(baseline*.02))
  const changes=values.slice(1).map((v,i)=>v-values[i])
  const sustained=changes.some((_,i)=>{
    const tail=changes.slice(i)
    return tail.every(v=>v>=0) && tail.filter(v=>v>0).length>=3 && values.at(-1)-values[i]>=6
  })
  const recent=values.length===6?values:values.slice(1)
  const gains=recent.slice(1).filter((v,i)=>v>recent[i]).length
  // 全程小步持续上升也不放行。孤立的三次 +1 由持续时长和净增量区分。
  const staircase=recent.every((v,i)=>!i || v>=recent[i-1]) && gains>=Math.ceil((recent.length-1)/2)
  const rising=recent.at(-1)>recent[0] && gains>=Math.ceil((recent.length-1)*.75)
  return {delta,baseline,adjustedDelta,limit,sustained,staircase,rising,
    ok:adjustedDelta<=limit && !sustained && !staircase && !rising}
}

function verifyPoint(mark,pid) {
  assert.deepEqual(mark.missed,[])
  assert.ok(mark.ids.includes(pid))
  assert.equal(new Set(mark.ids).size,mark.ids.length)
  assert.deepEqual(mark.ids.toSorted(),mark.rows.map(r=>r.Id).sort())
  for (const r of mark.rows) {
    for(const x of [r.Id,r.Handles,r.Commit]) assert.ok(Number.isSafeInteger(x) && x>0)
    assert.ok(Number.isSafeInteger(r.Private) && r.Private>=0)
  }
  const total=key=>mark.rows.reduce((n,r)=>n+r[key],0)
  assert.equal(total('Handles'),mark.handles)
  assert.equal(total('Private')/1048576,mark.privateMiB)
  assert.equal(total('Commit')/1048576,mark.commitMiB)
  assert.ok(mark.privateMiB>0 && mark.handles>0 && mark.commitMiB>0)
}

export function resource(mode,data) {
  const idle=mode==='idle'
  const marks=data.marks
  assert.equal(marks.length,idle ? 17 : 6)
  const times=marks.map(m=>Date.parse(m.time))
  for (const [i,mark] of marks.entries()){
    verifyPoint(mark,data.pid)
    if(idle) assert.deepEqual(mark.ids.toSorted(),marks[0].ids.toSorted(),'tray process IDs changed')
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
    assert.equal(data.workload,mode==='windows'?'open-revoke-a4-preview':'clear-reload-synthetic-sale')
    assert.ok(times.at(-1)-times.at(-2)>=59950)
  }
  if (mode==='windows') {
    const {host,renderer,rootRenderer,cleared,destroyed,entry,released}=data.viewer
    for(const id of [host,renderer,rootRenderer]) assert.ok(Number.isSafeInteger(id) && id>0)
    assert.equal(new Set([data.pid,renderer,rootRenderer]).size,3)
    assert.equal(destroyed,true)
    assert.equal(cleared,data.warmups+data.repetitions)
    for (const m of [entry,released]) {
      verifyPoint(m,data.pid)
      assert.ok(m.ids.includes(rootRenderer))
      assert.ok(!m.ids.includes(renderer),'expected viewer absent outside preview lifetime')
    }
    for (const m of marks) {
      assert.ok(m.ids.includes(renderer) && m.ids.includes(rootRenderer))
      assert.deepEqual(m.ids.toSorted(),marks[0].ids.toSorted(),'process set changed during reuse')
    }
    assert.ok(Date.parse(entry.time)<times[0] && Date.parse(released.time)>times.at(-1))
  }
  const privateMiB=marks.map(m=>m.privateMiB)
  const commitMiB=marks.map(m=>m.commitMiB)
  const handles=marks.map(m=>m.handles)
  const growth=series=>100*(series.at(-1)-series[0])/series[0]
  const trend=handleTrend(handles)
  return {privateMiB,commitMiB,handles,deltaPct:growth(privateMiB),commitDeltaPct:growth(commitMiB),
    handleDelta:trend.delta,trend,times:marks.map(m=>m.time),elapsedMs:times.at(-1)-times[0]}
}
