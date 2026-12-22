// In the opt-in disposable lab, create exactly one unposted test document AFTER a foreground
// count read. Never calls WorkScheduler or a notification API. Only the test fixture may be used.
import assert from 'node:assert/strict'
import {closeSync,existsSync,fstatSync,openSync,readFileSync,readSync,writeFileSync} from 'node:fs'
import {randomUUID} from 'node:crypto'
import {setTimeout as wait} from 'node:timers/promises'
import {demo, fixture} from './fixture.mjs'

const [mode, receipt, logfile] = process.argv.slice(2)
if (!receipt || !['arm','retire','check'].includes(mode) || mode !== 'retire' && !logfile) {
  throw Error('Usage: node tests/notice_probe.mjs arm|check NEW_RECEIPT SERVICE_LOG or retire RECEIPT')
}
const label = '回环待办验收 '
const clock = () => new Date().toISOString()
const shop = await fixture(demo)
const counts = async () => (await shop.call('/home/reminders')).counts['/docs/stock_in?status=draft'] ?? 0
const save = data => writeFileSync(receipt,JSON.stringify(data,null,2)+'\n',{mode:0o600})
const verify = async record => {
  assert.equal(record.port,process.env.ERP_LAB_PORT)
  assert.match(record.tag,/^回环待办验收 [0-9a-f-]{36}$/)
  assert.ok(Number.isSafeInteger(record.id) && record.id > 0)
  const doc = await shop.call('/docs/'+record.id)
  assert.equal(doc.note,record.tag)
  assert.equal(doc.type,'stock_in')
  assert.equal(doc.status,'draft')
  assert.equal(doc.printed,0)
}
const retire = async () => {
  const record = JSON.parse(readFileSync(receipt,'utf8'))
  await verify(record)
  await shop.call('/docs/'+record.id+'/act','POST',{do:'void'})
  assert.equal((await shop.call('/docs/'+record.id)).status,'void')
  const value = await counts()
  assert.equal(value,record.before)
  save({...record,retired:clock(),final:value})
  console.log(clock(),'VOID owned synthetic draft; baseline restored',value)
}

async function arm(selfTest) {
  assert.ok(!existsSync(receipt),'Use a fresh receipt. Do not overwrite an existing test.')
  const warehouse = (await shop.call('/warehouses')).rows[0].id
  const product = (await shop.call('/products')).rows[0].id
  const before = await counts()
  const file = openSync(logfile,'r')
  try {
    const offset = fstatSync(file).size
    const buffer = Buffer.alloc(32768)
    const marker = /(\S+) REMINDER_CHECK interactive 200\r?\n/
    const key = randomUUID(), tag = label + key
    const record = {tag,port:process.env.ERP_LAB_PORT,before,checkOnly:selfTest,armed:clock()}
    writeFileSync(receipt,JSON.stringify(record,null,2)+'\n',{flag:'wx',mode:0o600})
    console.log(record.armed,selfTest?'SELF-CHECK only':'ARMED for operator opt-in','drafts',before)
    if (selfTest) await counts()
    const until = Date.now() + 120000
    while (Date.now() < until) {
      const n = readSync(file,buffer,0,buffer.length,offset)
      if (!n) { await wait(20); continue }
      const changes = buffer.toString('utf8',0,n)
      const hit = marker.exec(changes)
      if (!hit) { await wait(20); continue }
      const result = await shop.call('/docs','POST',{type:'stock_in',reason:'opening',key,
        warehouse,approve:false,note:tag,lines:[{product,qty:'1',price:'1'}]})
      const created = {...record,foreground:hit[1],id:result.id,added:clock()}
      save(created)
      await verify(created)
      const after = await counts()
      assert.equal(after,before+1)
      console.log(hit[1],'observed foreground baseline,',created.added,'created draft; counts',before,'->',after)
      save({...created,after})
      return
    }
    throw Error('No new interactive count read observed. No draft created.')
  } finally { closeSync(file) }
}

try {
  if (mode === 'retire') await retire()
  else {
    await arm(mode === 'check')
    if (mode === 'check') await retire()
  }
} finally { await shop.close() }
