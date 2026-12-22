// Full HTTP surface through the shipped bridge logic with test SDKs. /health and binary images also exercise Transport.
// Requires the disposable lab fixture and an interpreter with the server's openpyxl dependency.
import {expanded} from './expanded.mjs'
import {modern} from './modern.mjs'
import {canonical} from './extra-routes.mjs'
import assert from 'node:assert/strict'
import { excel } from './sheet.mjs'
import { randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { loadModules, memoryStore, native, parse, project, runtime } from './runtime.mjs'
import { fixture, fresh, fromLab } from './fixture.mjs'

const path = process.env.ERP_HARMONY_OUT || join(project,'.stage/results')
mkdirSync(path,{recursive:true})
const passed = []
const checked = new Map()
const failed = []
const record = title => { passed.push(title); console.log('PASS',title) }
const key = () => randomUUID()
const lab = runtime(async (r, url) => {
  const result = await fromLab(r, url)
  const main = url.split('?')[0]
  const name = canonical(r.method + ' ' + main)
  if (result.statusCode === 200) checked.set(name,(checked.get(name) ?? 0) + 1)
  else failed.push([name,result.statusCode])
  return result
}, { rdb:memoryStore().rdb, permission:true, chooseFile:true })
const { state, session, port } = lab
const { ROUTES } = lab.load(native + 'core/Routes')
let sent = 0, received = 0
const window = {
  ErpHost:{ deliver: frame => { sent++; return port.deliver(frame) } },
  dispatchEvent() {}, setTimeout, clearTimeout
}
const { send, epoch } = loadModules({}, { window })('web/host')
state.inject = script => {
  // Only decode the known fixed reply grammar, never eval response data.
  const match = script.match(/^window\.erpReply\((\d+),(\d+),(\d+),(\d+),(true|false),'([A-Za-z\d+/=]+)'\)$/)
  assert.ok(match)
  received++
  window.erpReply(...match.slice(1,5).map(Number),match[5] === 'true',match[6])
}
async function ask(op, method = '', route = '', data, expected = 200) {
  const text = data === undefined ? '' : typeof data === 'string' ? data : JSON.stringify(data)
  const reply = await send(op,method,route,text)
  assert.equal(reply.status,expected,[op,method,route.split('?')[0],reply.status,reply.data?.error || ''].join(' '))
  assert.equal(session.epoch,epoch())
  assert.ok(!reply.data?.token && !reply.data?.secret)
  return reply.data
}
const get = url => ask('api','GET',url)
const post = (url, data = {}, status) => ask('api','POST',url,data,status)
const put = (url,data,status) => ask('api','PUT',url,data,status)
const sys = (op, data) => ask(op,'','',data)
const me = () => get('/me')
const logout = () => post('/logout')
const actor = fresh()
const staff = fresh()
const sheets = []
async function save(url) {
  state.writes = []
  state.synced = false
  await ask('save','GET',url)
  assert.ok(state.synced)
  const buffer = Buffer.concat(state.writes)
  assert.equal(buffer.readUInt32LE(0),0x04034b50)
  sheets.push({route:url.split('?')[0].replace(/\/\d+$/,'/{ref}'), bytes:buffer.length})
  return buffer
}
async function main() {
  await sys('hello')
  const tools = {ask,get,put,post,save,me,logout,state,session,record,sys}
  const additional = async () => { await expanded(tools); await modern(tools) }
  if (process.argv[2]==='expanded') return additional()
  if (process.argv[2]==='modern') return modern(tools)
  assert.equal((await session.net.send('GET','/health')).status,200)
  await get('/open')
  await get('/public/info')
  await post('/signup',{...actor,company:'鸿蒙联调',name:'联调负责人'})
  const first = (await me()).company
  const today = '?since=' + first.today + '&until=' + first.today
  const other = await fixture(fresh(),'鸿蒙协作')
  let code
  try {
    code = (await other.call('/members','POST',{phone:actor.phone,name:'联调',role:'sales'})).code
  } finally { await other.close() }
  await post('/join',{company:other.id,code})
  assert.equal((await me()).company.member.role,'sales')
  const list = await get('/members')
  assert.ok(list.rows.length && list.rows.every(item => Object.keys(item).sort().join() === 'account,active,name'))
  await post('/members',{...staff,name:'受限操作',role:'keeper'},403)
  await post('/choose',{company:first.id})
  assert.equal((await me()).company.id,first.id)
  record('注册、加入、销售越权拒绝、跨企业与身份重建')
  await sys('biometric',true)
  await sys('reminders',true)
  const check = lab.load(native + 'device/Reminders').checkReminders
  await check(session.net,() => true)
  assert.equal(state.notifications.length,0)
  assert.equal((await sys('options')).reminders,true)
  await logout()
  await sys('quickLogin')
  if (!(await me()).company) await post('/choose',{company:first.id})
  assert.equal((await me()).company.id,first.id)
  await sys('biometric',false)
  assert.equal((await sys('options')).quick,false)
  record('设备密钥签发、快捷登录与撤销、只读待办及登出后清理（认证与系统任务为替身）')
  const member = await post('/members',{...staff,name:'演示店员',role:'sales'})
  await put('/members/'+member.account,{name:'演示库管',role:'keeper',active:true})
  await post('/members/'+member.account+'/password',{password:fresh().password})
  await get('/members')
  await put('/settings',{print_title:'鸿蒙测试',auto_approve:false})
  const wh = (await get('/warehouses')).rows[0].id
  const to = (await post('/warehouses',{name:'测试仓'})).id
  await put('/warehouses/'+to,{name:'测试分仓'})
  const cat = (await post('/categories',{name:'待删除'})).id
  await put('/categories/'+cat,{name:'已修改'})
  await get('/categories')
  await ask('api','DELETE','/categories/'+cat)
  record('员工、改密、设置、仓库、分类增改删')
  const pic = Uint8Array.from(Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64'))
  const file = await session.net.api('POST','/files',session.token,first.id,pic.buffer)
  assert.equal(file.status,200)
  const image = parse(file).id
  const copy = await session.net.send('GET','/files/'+image,session.token,first.id)
  assert.equal(copy.mime,'image/png')
  assert.deepEqual(new Uint8Array(copy.bytes),pic)
  const details = {name:'鸿蒙样品',unit:'杯',image,barcode:'6912345678901',retail_price:'10',buy_price:'4'}
  const product = (await post('/products',{...details,opening:[{warehouse:wh,qty:'80',price:'4'}]})).id
  const ppath = '/products/'+product
  await put(ppath,{...details,name:'鸿蒙成品',version:(await get(ppath)).version})
  const people = {}
  for (const kind of ['customer','supplier']) {
    const name = '联调' + kind
    const id = (await post('/parties',{kind,name})).id
    people[kind] = id
    const url = '/parties/'+id
    await put(url,{kind,name:name+'二',version:(await get(url)).version})
    await get('/parties?kind='+kind)
  }
  const {customer,supplier} = people
  record('文件上传及二进制比对、期初库存、商品和往来单位版本更新')
  const fund = (await get('/funds')).rows[0].id
  const extra = (await post('/funds',{name:'备用金',opening:'400'})).id
  await put('/funds/'+extra,{name:'银行'})
  await post('/funds/'+extra+'/adjust',{balance:'410',note:'点算'})
  const item = (await post('/cash-items',{kind:'income',name:'促销补贴'})).id
  await put('/cash-items/'+item,{kind:'income',name:'厂商补贴'})
  const expense = (await post('/cash-items',{kind:'expense',name:'运送支出'})).id
  await get('/cash-items')
  const line = {product,qty:'1',price:'10'}
  const doc = (type,party,fields={}) => post('/docs',{key:key(),type,warehouse:wh,party,approve:true,lines:[line],...fields})
  const order = await doc('sale_order',customer,{approve:false})
  const orderUrl = '/docs/'+order.id
  const draft = await get(orderUrl)
  assert.equal(draft.status,'draft')
  await put(orderUrl,{type:'sale_order',key:key(),party:customer,warehouse:wh,version:draft.version,lines:[line],note:'第二版'})
  for (const op of ['approve','unapprove','approve','close','reopen']) await post(orderUrl+'/act',{do:op})
  const conversion = await get(orderUrl+'/turn?to=sale')
  assert.equal(conversion.lines.length,1)
  await post(orderUrl+'/act',{do:'void'})
  const sale = await doc('sale',customer,{lines:[{...line,qty:'5'}]})
  await doc('purchase_order',supplier)
  await doc('purchase',supplier,{lines:[{...line,qty:'4',price:'4'}]})
  await doc('stock_in',null,{reason:'opening'})
  await doc('stock_out',null,{reason:'loss'})
  await doc('transfer',null,{to_warehouse:to})
  await doc('count',null,{lines:[{product,qty:'79',ago:0}]})
  await get('/docs?type=sale')
  const funds = [{fund,amount:'1.00'},{fund:extra,amount:'1.00'}]
  const cash = (type, party,more = {}) => post('/cash',{key:key(),type,party,funds,...more})
  const cashKey = key()
  const c = await cash('receive',customer,{key:cashKey})
  assert.equal((await cash('receive',customer,{key:cashKey})).id,c.id)
  const cashPath = '/cash/'+c.id
  const receipt = await get(cashPath)
  assert.equal((receipt.funds || receipt.cash?.funds).length,2)
  await post('/cash',{key:key(),type:'receive',party:customer,funds:[funds[0],funds[0]]},422)
  await post(cashPath+'/settle',{allocs:[{doc:sale.id,amount:'2'}]})
  assert.equal(Number((await get('/docs/'+sale.id)).settled),2)
  await post(cashPath+'/release')
  assert.equal(Number((await get('/docs/'+sale.id)).settled),0)
  await post(cashPath+'/void')
  await cash('pay',supplier,{auto:true})
  await doc('sale_return',customer)
  await doc('purchase_return',supplier)
  await cash('refund',customer)
  await cash('pay_back',supplier)
  await cash('income',null,{item})
  await cash('expense',null,{item:expense})
  await cash('move',null)
  await get('/cash')
  await get('/funds/moves')
  record('十类货单、修改审核与反审核、终止恢复、转单预览、七类资金、两账户拆分及去重、核销、撤销与作废')
  for (const kind of ['products','parties']) {
    const book = await save('/'+kind+'/template')
    state.input = excel(book,kind)
    const res = await ask('import','POST','/'+kind+'/import'+(kind === 'products'?'':'?kind=customer'))
    assert.equal(res.count,kind === 'products' ? 500 : 1)
  }
  const all = []
  for (let i=1; i<=5; i++) {
    const matches = await get('/products?q=HM&page='+i+'&size=100')
    all.push(...matches.rows.map(p => ({product:p.id,price:'4',qty:'1',note:'鸿蒙🌱多字节分帧'.repeat(6)})))
  }
  assert.equal(new Set(all.map(l=>l.product)).size,500)
  const packet = {type:'sale',key:key(),party:customer,warehouse:wh,approve:false,lines:all}
  const value = JSON.stringify({key:packet.key,head:{party:customer,warehouse:wh},lines:all})
  await sys('remember',{kind:'sale',value})
  assert.equal(await sys('recall',{kind:'sale',value:''}),value)
  await sys('remember',{kind:'sale',value:''})
  const before = sent
  const large = await post('/docs',packet)
  assert.ok(sent-before>1)
  assert.equal((await post('/docs',packet)).id,large.id)
  const start = received
  const detail = await get('/docs/'+large.id)
  assert.ok(received-start>1)
  assert.equal(detail.lines.length,500)
  assert.equal(detail.lines.at(-1).note,all.at(-1).note)
  record('从服务端模板导入 500 个商品及 1 家客户，500 行多字节草稿分帧、恢复、保存、同键重试与回读')
  for (const route of ['/home','/logs','/stock','/stock/moves','/parties/'+customer+'/statement'+today,
      ...['flow','profit','purchases','sales'].map(name=>'/reports/'+name+today)]) await get(route)
  for (const route of ['/docs?type=sale','/parties?kind=customer','/products','/stock','/sales'+today,'/statement/'+customer+today]) {
    const length = Number(excel(await save('/export'+route),'read'))
    assert.ok(length >= (route === '/products' ? 502 : 2))
    sheets.at(-1).rowsIncludingHeader = length
  }
  record('业务汇总、四类报表、流水、对账和 6 种导出文件逐个重读')
  const updated = {...actor,password:fresh().password}
  await post('/password',{old:actor.password,new:updated.password})
  await logout()
  await post('/login',updated)
  await me()
  await logout()
  record('本人改密与重新登录')
  await additional()
  // Operator, print box and computer side endpoints are refused by the bridge and belong to other clients.
  // The full archive is a large ZIP. It is exported from a computer.
  const foreign = k => / \/(?:vendor|ops)\b/.test(k) || ['GET /export/all','PUT /print/labels','POST /print/claim','POST /print/ack','POST /qr/start','POST /qr/poll'].includes(k)
  const missing = Object.keys(ROUTES).filter(k=>!checked.has(k) && !foreign(k))
  assert.deepEqual(missing,[])
  assert.ok(Object.keys(ROUTES).filter(foreign).every(k=>ROUTES[k].startsWith('internal|') && !checked.has(k)))
  assert.ok(!state.fault)
  const result = { suite:'ERP 2 Hybrid, actual Port/Session/Transport with SDK doubles against isolated FastAPI + PostgreSQL',
    methods:checked.size, success:Object.fromEntries([...checked].sort()), negative:failed,
    passed, sheets, frames:{sent,received}, updatedAt:new Date().toISOString() }
  writeFileSync(join(path,'integration.json'),JSON.stringify(result,null,2)+'\n')
  console.log('PASS',result.methods,'HTTP method/path templates',sent,'request frames',received,'reply frames')
}
try { await main() } finally { port.close() }
