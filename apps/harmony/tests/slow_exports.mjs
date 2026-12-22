// Use tests/lab.py with LAB_DELAY_EXPORT=1. Read the actual selected timeouts out of Transport.
import assert from 'node:assert/strict'
import {randomUUID,createHash} from 'node:crypto'
import {writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {execFileSync} from 'node:child_process'
import {fixture,fresh,fromLab} from './fixture.mjs'
import {runtime,req,sys,response,parse} from './runtime.mjs'
const user=fresh(),shop=await fixture(user,'慢速工作簿')
const out=process.env.ERP_HARMONY_OUT
const observations=[]
const lab=runtime(async (r,path,config)=>{
  if(!path.includes('/export?'))return fromLab(r,path)
  const {autoRedirect,timeout}=(r.configuration??config.requestConfiguration).transfer
  assert.equal(autoRedirect,false)
  const {connectMs,transferMs,inactivityMs}=timeout
  const start=performance.now()
  const total=AbortSignal.timeout(transferMs)
  const res=await fetch('http://127.0.0.1:'+process.env.ERP_LAB_PORT+'/api'+path,{
    headers:r.headers,redirect:'error',signal:AbortSignal.any([AbortSignal.timeout(inactivityMs),total])})
  const firstMs=Math.round(performance.now()-start)
  assert.equal(res.headers.get('x-erp-fixture'),'harmony-disposable')
  const data=new Uint8Array(await res.arrayBuffer())
  observations.push({route:path.split('?')[0],connectMs,transferMs,inactivityMs,firstMs,status:res.status,
    bytes:data.length,sha256:createHash('sha256').update(data).digest('hex')})
  return response(res.status,data,res.headers.get('content-type'))
},{chooseFile:true})
try{
  const add=(path,body)=>shop.call(path,'POST',body)
  const day=(await shop.call('/me')).company.today
  const warehouse=(await shop.call('/warehouses')).rows[0].id
  const paid_fund=(await shop.call('/funds')).rows[0].id
  const party=(await add('/parties',{kind:'customer',name:'筛选核对'})).id
  await shop.call('/settings','PUT',{points_rate:'1',auto_approve:true})
  const product=(await add('/products',{name:'缓速工作簿商品',unit:'件',retail_price:'10',trade_price:'10',
    buy_price:'4',opening:[{warehouse,qty:'80',price:'4'}]})).id
  await add('/retail/checkout',{key:randomUUID(),type:'sale',party,warehouse,lines:[{product,qty:'3',price:'10'}],paid:'30',paid_fund})
  await add('/exchanges',{key:randomUUID(),party,warehouse,approve:true,lines:[{product,qty:'1',unit_points:'3'}]})
  assert.equal((await lab.run(sys('hello'))).status,200)
  assert.equal((await lab.run(req('/login','POST',user))).status,200)
  assert.equal(parse(await lab.run(req('/me'))).company.id,shop.id)
  for(const [key,path] of [['retail','/retail/tickets'],['exchanges','/exchanges']]){
    const no=(await shop.call(path)).rows[0].no
    assert.ok(no)
    const suffix='?since='+day+'&until='+day
    lab.state.writes=[];lab.state.synced=false
    const answer=await lab.run(req('/'+key+'/export'+suffix,'GET','','save'))
    assert.equal(answer.status,200)
    const row=observations.at(-1)
    assert.equal(row.status,200)
    assert.equal(row.transferMs,90000)
    assert.equal(row.inactivityMs,60000)
    assert.ok(row.firstMs>=14950 && row.firstMs<row.inactivityMs)
    assert.ok(lab.state.synced)
    const bytes=Buffer.concat(lab.state.writes)
    assert.equal(row.sha256,createHash('sha256').update(bytes).digest('hex'))
    execFileSync(process.env.ERP_PYTHON||'python3',['-c',`
import sys,io,openpyxl
book=openpyxl.load_workbook(io.BytesIO(sys.stdin.buffer.read()),read_only=True)
rows=[r for r in book.active.values if r[0]==sys.argv[1]]
assert len(rows)==1 and '筛选核对' in rows[0]
book.close()`,String(no)],{input:bytes})
    writeFileSync(join(out,key+'.xlsx'),bytes)
    console.log('PASS filtered '+key+' saved and independently read',row.status,row.firstMs+'ms',row.bytes)
  }
  assert.equal(observations.length,2)
  writeFileSync(join(out,'slow.json'),JSON.stringify(observations,null,2)+'\n')
}finally{
  await lab.run(req('/logout','POST',{}))
  lab.port.close()
  await shop.close()
}
