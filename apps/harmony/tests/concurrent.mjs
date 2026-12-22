// Simultaneous UI actions from independent sessions. No shared native in-flight flag or in-memory cache.
import assert from 'node:assert/strict'
import {randomUUID} from 'node:crypto'
import {mkdirSync,writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {runtime,loadModules,project} from './runtime.mjs'
import {fresh,fixture,fromLab} from './fixture.mjs'

async function terminal(user,company) {
  const {state,session,port}=runtime(fromLab)
  const window={ErpHost:{deliver:frame=>port.deliver(frame)},dispatchEvent(){},setTimeout,clearTimeout}
  const {send,epoch}=loadModules({},{window})('web/host')
  state.inject=script=>{
    const m=script.match(/^window\.erpReply\((\d+),(\d+),(\d+),(\d+),(true|false),'([A-Za-z\d+/=]+)'\)$/)
    assert.ok(m)
    window.erpReply(...m.slice(1,5).map(Number),m[5]==='true',m[6])
  }
  async function ask(path,data) {
    const result=await send('api',data===undefined?'GET':'POST',path,data===undefined?'':JSON.stringify(data))
    assert.equal(epoch(),session.epoch)
    assert.ok(!result.data?.token && !result.data?.secret)
    return result
  }
  assert.equal((await send('hello','','','')).status,200)
  assert.equal((await ask('/login',user)).status,200)
  assert.equal((await ask('/me')).data.company.id,company)
  return {ask,close:async()=>{try{assert.equal((await ask('/logout',{})).status,200)}finally{port.close()}}}
}

const operator=fresh(), other=fresh()
const observer=await fixture(operator,'双端并发')
const terminals=[]
const actions=[], checkpoints=[]
const add=(path,body)=>observer.call(path,'POST',body)
const read=path=>observer.call(path)
const directory=process.env.ERP_HARMONY_OUT||join(project,'.stage/results')
try {
  await add('/members',{...other,name:'采购职员',role:'buyer'})
  await observer.call('/settings','PUT',{points_rate:'1',auto_approve:true})
  const warehouse=(await read('/warehouses')).rows[0].id
  const fund=(await read('/funds')).rows[0].id
  const party=(await add('/parties',{name:'核对会员',kind:'customer'})).id
  const product=(await add('/products',{name:'核对商品',unit:'个',retail_price:'10',trade_price:'10',
    opening:[{warehouse,qty:'50',price:'4'}]})).id
  for (const identity of [operator,operator,other]) terminals.push(await terminal(identity,observer.id))
  const [a,b,buyer]=terminals
  const race=async(path,left,right,same=false)=>{
    const replies=await Promise.all([a.ask(path,left),b.ask(path,right)])
    const statuses=replies.map(r=>r.status).sort()
    assert.deepEqual(statuses,same?[200,200]:[200,409],path+' '+statuses)
    if(same)assert.equal(replies[0].data.id,replies[1].data.id)
    const won=replies.findIndex(v=>v.status===200)
    const id=replies[won].data.id
    assert.ok(Number.isSafeInteger(id)&&id>0)
    actions.push({path,sameKey:same,statuses})
    return {id,accepted:[left,right][won]}
  }
  const check=async(stage,qty,money,points)=>{
    const goods=(await read('/products/'+product)).stocks.find(row=>row.warehouse===warehouse)
    const paid=(await read('/funds')).rows.find(row=>row.id===fund)
    const member=await read('/parties/'+party)
    const available=await read('/retail/points/'+party)
    const observed=[goods.qty,paid.balance,member.balance,available.points].map(Number)
    assert.deepEqual(observed,[qty,money,0,points],stage)
    checkpoints.push({stage,stock:observed[0],funds:observed[1],due:observed[2],points:observed[3]})
    console.log('PASS',stage,observed.join('/'))
  }
  const sale={key:randomUUID(),party,warehouse,type:'sale',lines:[{product,qty:'3',price:'10'}],paid:'30',paid_fund:fund}
  const path='/retail/checkout'
  assert.equal((await buyer.ask(path,sale)).status,403)
  await check('before',50,0,0)
  const ticket=await race(path,sale,sale,true)
  assert.equal((await a.ask(path,{...sale,note:'换备注'})).status,409)
  assert.equal((await read('/retail/tickets')).rows.length,1)
  await check('checkout',47,30,30)
  const exchange=()=>({key:randomUUID(),party,warehouse,approve:true,lines:[{product,qty:'1',unit_points:'20'}]})
  const redeem=await race('/exchanges',exchange(),exchange())
  assert.equal((await b.ask('/exchanges',redeem.accepted)).data.id,redeem.id)
  await check('redeem',46,30,10)
  assert.equal((await a.ask('/exchanges/'+redeem.id+'/act',{do:'void'})).status,200)
  await check('void',47,30,30)
  const refund=()=>({key:randomUUID(),src:ticket.id,lines:[{src_line:1,qty:'2'}],paid_fund:fund,paid:'20'})
  const quote=await a.ask('/retail/return/preview',refund())
  assert.equal(quote.status,200)
  assert.equal(Number(quote.data.points),-20)
  await check('preview',47,30,30)
  const back=await race('/retail/return',refund(),refund())
  assert.equal((await b.ask('/retail/return',back.accepted)).data.id,back.id)
  await check('refund',49,10,10)

  const doc=await add('/docs',{type:'sale',party,warehouse,key:randomUUID(),approve:true,lines:[{product,qty:'2',price:'10'}]})
  const bill=no=>({key:randomUUID(),side:'sales',party,no,items:[{doc:doc.id,amount:'15'}]})
  const invoiced=async()=>Number((await read('/invoices/summary?side=sales&party='+party)).rows[0].invoiced)
  assert.equal((await buyer.ask('/invoices',bill('HM-0'))).status,403)
  const invoice=await race('/invoices',bill('HM-A'),bill('HM-B'))
  assert.equal((await b.ask('/invoices',invoice.accepted)).data.id,invoice.id)
  assert.equal(await invoiced(),15)
  const reversed=await Promise.all([a,b].map(t=>t.ask('/invoices/void',{ids:[invoice.id]})))
  assert.deepEqual(reversed.map(r=>r.status),[200,200])
  assert.equal(reversed.reduce((n,r)=>n+r.data.count,0),1)
  assert.equal(await invoiced(),0)
  assert.equal(Number((await read('/parties/'+party)).balance),20)
  console.log('PASS invoice amount 0→15→0, one void, unpaid customer balance 20')
  assert.equal(actions.length,4)
} finally {
  await Promise.all([...terminals.map(t=>t.close()),observer.close()])
}
mkdirSync(directory,{recursive:true})
const record={source:'Independent Port/Session/Transport instances, system doubles, isolated FastAPI and PostgreSQL',
  terminals:3,actions,checkpoints,refusals:{checkout:403,invoice:403,changedCheckout:409},invoiceAmounts:[0,15,0],voidCount:1}
writeFileSync(join(directory,'concurrent.json'),JSON.stringify(record,null,2)+'\n')
console.log('PASS 3 sessions, 4 race pairs and a concurrent reversal')
