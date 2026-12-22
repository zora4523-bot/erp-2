// Grant and isolation checks use only the local, disposable synthetic fixture and the real ERP ACLs.
import assert from 'node:assert/strict'
import {randomUUID as key} from 'node:crypto'
import {execFileSync} from 'node:child_process'
import {join} from 'node:path'
import {writeFileSync,mkdtempSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {fixture,fresh,fromLab} from './fixture.mjs'
import {runtime,req,sys,parse} from './runtime.mjs'
import {expected,roles,shopWithRoles} from './roles.mjs'
import {canonical} from './extra-routes.mjs'
import {workbook} from './expanded.mjs'

const {users,root}=await shopWithRoles()
const outsider=fresh()
const empty=await fixture(outsider,'另一测试企业')
const out=process.env.ERP_HARMONY_OUT, scratch=mkdtempSync(join(tmpdir(),'erp2-harmony-roles-'))
const results={exports:[],denied:[],isolated:[],correspondence:[]}
const denied=results.denied,isolated=results.isolated
const add=(path,body)=>root.call(path,'POST',body)
const header='鸿蒙甲店限定'
const errors=[]
async function session(user,tenant,task){
  const lab=runtime(fromLab,{chooseFile:true})
  try{
    assert.equal((await lab.run(sys('hello'))).status,200)
    assert.equal((await lab.run(req('/login','POST',user))).status,200)
    const who=parse(await lab.run(req('/me')))
    assert.equal(who.company.id,tenant.id)
    await task(lab)
  }finally{
    await lab.run(req('/logout','POST',{}))
    lab.port.close()
  }
}
try{
  const w=(await root.call('/warehouses')).rows[0].id
  const [first,second]=(await root.call('/funds')).rows
  const fund=first.id,other=second?.id||(await add('/funds',{name:'备用收银'})).id
  const today=(await root.call('/me')).company.today
  const span='?since='+today+'&until='+today
  await root.call('/settings','PUT',{points_rate:'1',auto_approve:true})
  const party=(await add('/parties',{name:header+'客户',kind:'customer'})).id
  const product=async i=>(await add('/products',{name:header+'商品'+i,unit:'件',buy_price:'4',retail_price:'10',
    trade_price:'10',opening:[{warehouse:w,qty:'50',price:'4'}]})).id
  const p=await product(1),q=await product(2)
  const category=(await add('/categories',{name:'展示柜'})).id
  const line={product:p,qty:'3',price:'10'}
  const pos={key:key(),party,type:'sale',warehouse:w,lines:[line],paid:'30',paid_fund:fund}
  const sale=await add('/retail/checkout',pos)
  const refund={key:key(),src:sale.id,lines:[{src_line:1,qty:'1'}],paid_fund:fund,paid:'10'}
  const redeem={key:key(),party,warehouse:w,approve:true,lines:[{product:p,qty:'1',unit_points:'3'}]}
  const exchange=await add('/exchanges',redeem)
  const move=await add('/cash',{key:key(),type:'move',funds:[{fund,amount:'1'},{fund:other,amount:'1'}]})
  const order={type:'sale',party,warehouse:w,key:key(),approve:true,lines:[{product:q,qty:'2',price:'10'}]}
  const source=await add('/docs',order)
  const bill={key:key(),side:'sales',party,no:'TEST-INVOICE-ONE',items:[{doc:source.id,amount:'10'}]}
  const invoice=await add('/invoices',bill)
  const commission={key:key(),basis:'sales',rate:'5',effective_from:today}
  const plan=await add('/commission/plans',commission)
  const kitBody={name:header+'组合',trade_price:'19',retail_price:'20',items:[{product:p,qty:'1'},{product:q,qty:'1'}]}
  const kit='/product-kits/'+(await add('/product-kits',kitBody)).id
  const version=(await root.call(kit)).version
  const tier=(await add('/customer-prices/tiers',{name:header+'价格'})).id
  const level='/customer-prices/tiers/'+tier
  const cut={products:[p],base:'retail',mode:'discounted',rate:'85'}
  const preview=await add(level+'/discount/preview',cut)
  const discount={key:key(),tier_version:preview.tier.version,base:preview.base,mode:preview.mode,rate:preview.rate,
    items:preview.rows.map(r=>({product:r.product,product_version:r.product_version,item_version:r.item_version,
      old_price:r.old_price,old_mode:r.old_mode,expected_price:r.new_price}))}
  const batch={action:'category',category,items:[{id:p,version:(await root.call('/products/'+p)).version}]}
  const imports={line:'/line-import/preview?type=sale&warehouse='+w+'&party='+party,refund:'/return-import/preview?src='+sale.id}
  const books={}
  await session(users.owner,root,async({run,state})=>{
    for(const [name,route] of [['line','/line-import/template?type=sale'],['refund','/return-import/template?src='+sale.id]]){
      state.writes=[]
      assert.equal((await run(req(route,'GET','','save'))).status,200)
      books[name]=workbook(Buffer.concat(state.writes),name==='line'?'line':'return','6912345678901')
    }
  })
  const read=async()=>{
    const funds=await root.call('/funds')
    return {money:funds.rows.map(t=>[t.id,t.balance]),stock:(await root.call('/products/'+p)).stocks,
      points:(await root.call('/retail/points/'+party)).points,balance:(await root.call('/parties/'+party)).balance,
      invoice:(await root.call('/invoices/summary?side=sales&party='+party)).rows[0].invoiced,
      kits:(await root.call(kit)).version,category:(await root.call('/products/'+p)).category,
      members:(await root.call('/customer-prices/customers?tier='+tier)).count,
      price:(await root.call('/customer-prices/items?tier='+tier+'&configured=true')).count,
      plans:(await root.call('/commission/plans')).rows.length}
  }
  const before=await read()
  // Checkout 30, redemption -3, and the ordinary sale of 20 on the shared points ledger.
  assert.equal(Number(before.points),47)
  assert.equal(Number(before.invoice),10)
  assert.equal(Number(before.balance),20)
  assert.equal(before.members,0)
  assert.equal(before.price,0)
  const matrix={
    buyer:[['/retail/checkout',{...pos,key:key()}],['/retail/return/preview',refund],['/retail/return',refund],
      [imports.line,books.line,'import'],[imports.refund,books.refund,'import'],
      [kit+'/expand',{price_type:'retail',sets:'1',warehouse:w}]],
    sales:[['/exchanges',{...redeem,key:key()}],['/exchanges/'+exchange.id+'/act',{do:'void'}],
      ['/invoices',{...bill,key:key(),no:'TEST-INVOICE-TWO'}],['/invoices/void',{ids:[invoice.id]}],
      ['/commission/plans',{...commission,key:key()}],['/commission/plans/'+plan.id+'/disable',{effective_to:today,rev:plan.rev}],
      ['/products/batch/preview',batch],['/products/batch/apply',{...batch,key:key()}],
      ['/product-kits',{...kitBody,name:'另一套餐'}],[kit,{...kitBody,version,name:'新组合'},'PUT'],
      [kit+'/status',{version,active:false}],[kit+'/remove',{version,confirm:true}],
      ['/customer-prices/tiers',{name:'另一价格'}],[level,{name:'新价',active:true,version:1,sort:1},'PUT'],
      ['/customer-prices/customers/'+party,{tier},'PUT'],['/customer-prices/customers/batch',{parties:[party],tier}],
      [level+'/items',{items:[{product:p,price:'8',mode:'price'}]},'PUT'],[level+'/items/'+p,undefined,'DELETE'],
      [level+'/discount/preview',cut],[level+'/discount/apply',discount]],
    admin:[[kit+'/remove',{version,confirm:true}]],
    keeper:[['/retail/checkout',{...pos,key:key()}],['/retail/return',refund]],
    finance:[['/retail/checkout',{...pos,key:key()}],['/commission/plans',{...commission,key:key()}]],
    manager:[['/commission/plans/'+plan.id+'/disable',{effective_to:today,rev:plan.rev}],['/products/batch/preview',batch]]
  }
  const reject=async(lab,role,[path,body,code='POST'],target,expected)=>{
    const method=code==='import'?'POST':code
    if(code==='import')lab.state.input=body
    const start=lab.state.urls.length
    const answer=await lab.run(req(path,method,code==='import'?'':body,code==='import'?'import':'api'))
    const label=canonical(method+' '+path.split('?')[0])
    const trace={role,action:label,status:answer.status}
    assert.ok(!answer.payload?.includes(header),'unexpected tenant label')
    assert.equal(lab.state.urls.length-start,1,'must reach ERP once: '+label)
    if(!expected.includes(answer.status)){
      errors.push(trace)
      console.error('CHECK',role,label,answer.status,parse(answer).error?.slice(0,35))
    }else target.push(trace)
  }
  for(const role of roles){
    const {can,cost,own,links}=expected(role)
    const sales=can('sale.view'),report=can('report.view'),cash=can('cash.view')
    const exports={retail:sales,exchanges:links.includes('/exchange'),cash,commission:report&&sales,
      compare:links.includes('/reports/compare'),'fund-moves':cash,funds:cash,inventory:links.includes('/reports/inventory'),
      orders:report&&sales,profit:links.includes('/reports/profit'),'sales-activity':report,
      'stock-moves':can('stock.view'),transfers:cash}
    await session(users[role],root,async lab=>{
      for(const check of matrix[role]||[])await reject(lab,role,check,denied,[403])
      for(const [name,allowed] of Object.entries(exports)){
        const path=(['retail','exchanges'].includes(name)?'/'+name+'/export':'/export/'+name)+(name==='funds'?'':span)
        lab.state.writes=[];lab.state.synced=false
        const answer=await lab.run(req(path,'GET','','save'))
        assert.equal(answer.status,allowed?200:403,role+' '+path+' '+answer.status)
        assert.equal(lab.state.synced,allowed)
        assert.equal(lab.state.writes.length>0,allowed)
        if(allowed){
          const saved=Buffer.concat(lab.state.writes)
          assert.equal(saved.readUInt32LE(0),0x04034b50)
          writeFileSync(join(scratch,role+'_'+name+'.xlsx'),saved)
        }
        results.exports.push({role,name,cost,own,status:answer.status,allowed})
      }
      console.log('PASS export grants',role,Object.keys(exports).length,'denied changes',matrix[role]?.length||0)
    })
  }
  const foreignChecks=[
    [kit,undefined,'GET'],[kit+'/status',{version,active:false}],[kit+'/expand',{price_type:'retail',sets:'1',warehouse:w}],
    ['/exchanges/'+exchange.id,undefined,'GET'],['/exchanges/'+exchange.id+'/act',{do:'void'}],
    ['/transfers/'+move.id,undefined,'GET'],['/invoices/'+invoice.id,undefined,'GET'],
    ['/invoices/void',{ids:[invoice.id]}],['/invoices',{...bill,key:key()}],
    ['/customer-prices/customers/batch',{parties:[party],tier}],[level+'/items',{items:[{product:p,price:'8',mode:'price'}]},'PUT'],
    [level+'/discount/preview',cut],[level+'/discount/apply',discount],
    ['/retail/return/preview',refund],['/retail/return',refund],['/retail/checkout',{...pos,key:key()}],
    ['/exchanges',{...redeem,key:key()}],['/commission/plans/'+plan.id+'/disable',{effective_to:today,rev:plan.rev}],
    ['/products/batch/apply',{...batch,key:key()}],[imports.refund,books.refund,'import']
  ]
  await session(outsider,empty,async lab=>{
    for(const check of foreignChecks)await reject(lab,'otherCompany',check,isolated,[403,404,409,422])
    for(const path of ['/retail/tickets','/exchanges','/transfers','/invoices?side=sales','/product-kits','/customer-prices/tiers']){
      const answer=await lab.run(req(path))
      assert.equal(answer.status,200)
      assert.deepEqual(parse(answer).rows,[])
      results.correspondence.push(path.split('?')[0])
    }
  })
  const after=await read()
  assert.deepEqual(after,before)
  const summary=execFileSync(process.env.ERP_PYTHON||'python3',['-c',`
import sys,json,openpyxl,pathlib
root=pathlib.Path(sys.argv[1])
exports=json.load(sys.stdin)
count=0
for item in exports:
    if not item['allowed']: continue
    role,name=item['role'],item['name']
    book=openpyxl.load_workbook(root/(role+'_'+name+'.xlsx'),read_only=True)
    try:
        rows=list(book.active.values)
        assert rows and max(map(len,rows[:4]))>1,(role,name)
        if not item['cost'] and name in ('retail','commission','sales-activity','inventory','stock-moves'):
            assert not any('成本' in str(x) or '毛利' in str(x) for r in rows[:4] for x in r),(role,name)
        if item['own'] and name=='retail':
            assert not any('鸿蒙甲店限定' in str(x) for r in rows for x in r)
        if not item['own'] and name=='retail':
            assert any('鸿蒙甲店限定' in str(x) for r in rows for x in r)
        count+=1
    finally: book.close()
print(count)`,scratch],{input:JSON.stringify(results.exports),encoding:'utf8'})
  assert.deepEqual(errors,[])
  results.workbooks=Number(summary)
  assert.equal(results.workbooks,results.exports.filter(t=>t.allowed).length)
  results.ledger={before,after}
  writeFileSync(join(out,'boundaries.json'),JSON.stringify(results,null,2)+'\n')
  console.log('PASS',results.exports.length,'export actions',results.workbooks,'workbooks',denied.length,
    'denied writes/previews',isolated.length,'foreign IDs, 6 empty views and unchanged balance/stock/credit/points')
}finally{
  rmSync(scratch,{recursive:true,force:true})
  await empty.close()
  await root.close()
}
