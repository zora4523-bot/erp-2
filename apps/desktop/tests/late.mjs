// 使用真实计时器和受控回调验证超时路径，无打印机、网络和交易副作用。
import assert from 'node:assert/strict'
import { setTimeout as wait } from 'node:timers/promises'
import { writeFileSync, mkdirSync, readFileSync } from 'node:fs'
import { dispatch } from '../dist/app/domain.js'

const t = performance.now()
const events=[]
const log = (name, data) => events.push({name, ms:performance.now()-t, ...data})
let count=0, driver
const result = dispatch('direct', cb=>{
  count++
  driver=cb
  log('submit',{})
}, new AbortController().signal)
const task = result.then(value=>{log('settled',{value});return value})
await wait(Math.max(0,40_010 - (performance.now()-t)))
log('late-callback',{success:true})
driver(true,'')
assert.equal(await task,'unknown')
await wait(100)
assert.equal(count,1)
assert.equal(events.length,3)
assert.equal(events[1].name,'settled')
assert.ok(events[1].ms>=29_900 && events[1].ms<35_000)
assert.ok(events[2].ms>=40_000)
assert.equal(await result,'unknown')
mkdirSync('dist/evidence',{recursive:true})
const info = {version:JSON.parse(readFileSync('package.json')).version,platform:process.platform,
  node:process.versions.node, simulatedDriver:true, realClock:true, events, ok:true}
writeFileSync('dist/evidence/late.json',JSON.stringify(info,null,2))
console.log(info)
