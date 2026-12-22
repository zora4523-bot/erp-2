// Extra integration snapshot only. Every assertion uses a real isolated tenant.
// APIs for the other native clients' page check/report are transport tests, never a JS capability.
import assert from 'node:assert/strict'
import {randomInt,randomUUID as key} from 'node:crypto'
import {execFileSync} from 'node:child_process'
import {fileURLToPath} from 'node:url'
import {fresh,vendor} from './fixture.mjs'

const py = (source,params=[],input) => execFileSync(process.env.ERP_PYTHON || 'python3',
  ['-c',source,...params],{input,timeout:30000})
export function draftBundle() {
  const version = [randomInt(2000,9000),randomInt(1,9999),randomInt(1,9999)].join('.')
  const bytes = py(String.raw`
import sys,tempfile
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from bundle import pack
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp)/'disabled'
    (folder/'assets').mkdir(parents=True)
    (folder/'index.html').write_text('<p>non-executable test fixture</p>')
    (folder/'assets/index-lab.js').write_text('// no script')
    out=Path(tmp)/'lab.zip'
    pack(folder,out,version=sys.argv[2],min_native=1,api=2)
    sys.stdout.buffer.write(out.read_bytes())
`,[fileURLToPath(new URL('../../../tools',import.meta.url)),version])
  return {version,bytes}
}
export function workbook(input,kind,barcode='') {
  return py(String.raw`
import sys,io,openpyxl
wb=openpyxl.load_workbook(io.BytesIO(sys.stdin.buffer.read()))
ws=wb.active
if sys.argv[1]=='line':
    cols=[cell.value for cell in ws[2]]
    assert '商品编号或条码*' in cols and '数量*' in cols
    ws.delete_rows(3,ws.max_row)
    ws.append([sys.argv[2],1,None,'10','鸿蒙整行回导'])
elif sys.argv[1]=='return':
    def locate(label):
        for row in ws:
            for cell in row:
                if cell.value==label:
                    return cell
        raise AssertionError(label)
    title=locate('本次退货数量*')
    line=locate('原单行号*')
    row=next(i for i in range(title.row+1,ws.max_row+1) if str(ws.cell(i,line.column).value)=='1')
    ws.cell(row,title.column).value=1
else:
    assert ws.max_row and ws.max_column>1
    print(ws.max_row)
    sys.exit(0)
wb.save(sys.stdout.buffer)
`,[kind,barcode],input)
}
export async function expanded({ask,get,put,post,save,me,logout,state,session,record}) {
  await post('/signup',{...fresh(),company:'鸿蒙扩展联调',name:'联调负责人'})
  const today=(await me()).company.today, span='?since='+today+'&until='+today
  const warehouse=(await get('/warehouses')).rows[0].id
  const [first,second]=(await get('/funds')).rows
  const fund=first.id,other=second?.id || (await post('/funds',{name:'独立收银备用'})).id
  await put('/settings',{points_rate:'1',auto_approve:true})
  const customer=async name=>(await post('/parties',{kind:'customer',name})).id
  const party=await customer('零售客户'),member=await customer('等级客户')
  const item=async (name,barcode)=>(await post('/products',{name,unit:'杯',barcode,retail_price:'10',trade_price:'10',
    buy_price:'4',opening:[{warehouse,qty:'80',price:'4'}]})).id
  const barcode='6912345678901',p=await item('冰咖啡',barcode),q=await item('热咖啡','6923456789012')
  const stock=async id=>Number((await get('/products/'+id)).stocks.find(x=>x.warehouse===warehouse).qty)
  const points=async ()=>Number((await get('/retail/points/'+party)).points)
  const cash=async ()=>Number((await get('/funds')).rows.find(r=>r.id===fund).balance)
  const verify=async (balance,count,credit)=>{
    assert.equal(await cash(),balance)
    assert.equal(await stock(p),count)
    assert.equal(await points(),credit)
    assert.equal(Number((await get('/parties/'+party)).balance),0)
  }
  const category=(await post('/categories',{name:'饮料'})).id
  const batch={action:'category',category,items:[{id:p,version:(await get('/products/'+p)).version}]}
  await get('/products/batch/items')
  await post('/products/batch/preview',batch)
  const apply={...batch,key:key()}
  await post('/products/batch/apply',apply)
  await post('/products/batch/apply',apply)
  assert.equal((await get('/products/'+p)).category,category)
  record('批量设置分类的预览、重试和实际分类回读')
  const root='/customer-prices',tiers=root+'/tiers'
  const tier=(await post(tiers,{name:'渠道',sort:1})).id,base=tiers+'/'+tier
  await put(base,{name:'渠道一',active:true,sort:1,version:1})
  assert.equal((await get(tiers)).rows[0].name,'渠道一')
  await put(root+'/customers/'+member,{tier})
  await post(root+'/customers/batch',{parties:[member],tier})
  assert.equal((await get(root+'/customers?tier='+tier)).count,1)
  await put(base+'/items',{items:[{product:p,price:'8',mode:'price'}]})
  await get(root+'/applicable?party='+member+'&product='+p)
  await ask('api','DELETE',base+'/items/'+p)
  const prev=await post(base+'/discount/preview',{products:[p],base:'retail',mode:'discounted',rate:'85'})
  assert.equal(Number(prev.rows[0].new_price),8.5)
  const discount={key:key(),tier_version:prev.tier.version,base:prev.base,mode:prev.mode,rate:prev.rate,
    items:prev.rows.map(r=>({product:r.product,product_version:r.product_version,item_version:r.item_version,
      old_price:r.old_price,old_mode:r.old_mode,expected_price:r.new_price}))}
  await post(base+'/discount/apply',discount)
  await post(base+'/discount/apply',discount)
  const rows=(await get(root+'/items?tier='+tier+'&configured=true')).rows
  assert.equal(rows.length,1)
  assert.equal(Number(rows[0].price),8.5)
  record('客户绑定、等级价、删除、批量折扣预览与幂等应用后价格 8.50')
  const kits='/product-kits'
  const body={name:'冷热组合',barcode:'690900000001',trade_price:'28',retail_price:'30',items:[{product:p,qty:'2'},{product:q,qty:'1'}]}
  const created=await post(kits,body),kit=kits+'/'+created.id
  await get(kits)
  await get(kits+'/barcode?barcode='+body.barcode)
  await put(kit,{...body,name:'组合装',version:(await get(kit)).version})
  const detail=await get(kit)
  assert.equal(detail.name,'组合装')
  const lines=await post(kit+'/expand',{price_type:'retail',sets:'1',warehouse})
  assert.equal(Number(lines.total),30)
  const disabled=await post(kit+'/status',{active:false,version:detail.version})
  await post(kit+'/expand',{price_type:'retail',sets:'1',warehouse},409)
  await post(kit+'/remove',{version:disabled.version,confirm:true})
  assert.equal((await get(kits)).rows.length,0)
  record('套餐条码、编辑、展开合计、停用后拒绝展开及删除')
  const plan=await post('/commission/plans',{key:key(),basis:'sales',rate:'5',effective_from:today})
  await get('/commission/plans')
  await verify(0,80,0)
  const checkout={key:key(),type:'sale',party,warehouse,lines:[{product:p,qty:'3',price:'10'}],paid:'30',paid_fund:fund}
  await get('/retail/picks?warehouse='+warehouse+'&party='+party)
  const ticket=await post('/retail/checkout',checkout)
  assert.equal((await post('/retail/checkout',checkout)).id,ticket.id)
  await verify(30,77,30)
  assert.equal((await get('/retail/tickets')).rows[0].id,ticket.id)
  const redeem={key:key(),party,warehouse,approve:true,lines:[{product:p,qty:'1',unit_points:'3'}]}
  const x=await post('/exchanges',redeem),exchange='/exchanges/'+x.id
  assert.equal((await post('/exchanges',redeem)).id,x.id)
  assert.equal((await get('/exchanges')).rows[0].id,x.id)
  await get(exchange)
  await verify(30,76,27)
  await post(exchange+'/act',{do:'void'})
  await verify(30,77,30)
  record('零售同键复提、积分兑换和作废逐步核对库存、余额、应收、积分')
  state.input=workbook(await save('/line-import/template?type=sale'),'line',barcode)
  const check=await ask('import','POST','/line-import/preview?type=sale&warehouse='+warehouse+'&party='+party)
  assert.deepEqual(check.errors,[])
  assert.equal(check.rows[0].product.id,p)
  state.input=workbook(await save('/return-import/template?src='+ticket.id),'return')
  const back=await ask('import','POST','/return-import/preview?src='+ticket.id)
  assert.deepEqual(back.errors,[])
  assert.equal(back.rows.length,1)
  await verify(30,77,30)
  const refund={key:key(),src:ticket.id,lines:[{src_line:1,qty:'1'}],paid_fund:fund}
  const quote=await post('/retail/return/preview',refund)
  assert.equal(Number(quote.points),-10)
  refund.paid=quote.paid
  const refundDoc=await post('/retail/return',refund)
  assert.equal((await post('/retail/return',refund)).id,refundDoc.id)
  await verify(20,78,20)
  record('开单及退货模板真实往返、预览零写入、按原单退款和积分冲回')
  const sale=await post('/docs',{type:'sale',party:member,warehouse,key:key(),approve:true,lines:[{product:q,qty:'2',price:'10'}]})
  const invoices='/invoices'
  const summary=async ()=>Number((await get(invoices+'/summary?side=sales&party='+member)).rows[0].invoiced)
  await get(invoices+'/docs?side=sales&party='+member)
  assert.equal(await summary(),0)
  const bill={key:key(),side:'sales',party:member,no:'HM-001',items:[{doc:sale.id,amount:'10'}]}
  const invoice=await post(invoices,bill)
  assert.equal((await post(invoices,bill)).id,invoice.id)
  assert.equal(await summary(),10)
  await get(invoices+'?side=sales')
  await get(invoices+'/'+invoice.id)
  await post(invoices+'/void',{ids:[invoice.id]})
  assert.equal(await summary(),0)
  record('开票登记幂等、单据与汇总回读、作废复原')
  const move=await post('/cash',{key:key(),type:'move',funds:[{fund,amount:'1'},{fund:other,amount:'1'}]})
  await get('/transfers')
  await get('/transfers/'+move.id)
  await verify(19,78,20)
  const plans=await get('/reports/commission'+span)
  assert.equal(Number(plans.net_sales),40)
  assert.equal(Number(plans.commission),2)
  for(const route of ['compare','inventory','orders','sales-activity']) await get('/reports/'+route+span)
  for(const kind of ['cash','commission','compare','fund-moves','funds','inventory','orders','profit','sales-activity','stock-moves','transfers']) {
    workbook(await save('/export/'+kind+(kind==='funds'?'':span)),'check')
  }
  for(const path of ['/exchanges/export','/retail/export']) workbook(await save(path+span),'check')
  await post('/commission/plans/'+plan.id+'/disable',{effective_to:today,rev:plan.rev})
  record('资金调拨、净销售 40、提成 2、五类报表及十三种扩展导出逐份重读')
  await logout()
  await post('/login',vendor)
  assert.ok((await me()).account.vendor)
  const {version,bytes}=draftBundle()
  state.input=bytes
  await ask('uploadBundle','POST','/vendor/bundles')
  await put('/vendor/bundles/'+version,{state:'draft',note:'校验，不上线'})
  assert.equal((await get('/vendor/bundles')).rows.find(b=>b.version===version).state,'draft')
  await logout()
  record('厂商测试页面包上传、修改及列表读取，仅限草稿')
  await ask('api','GET','/app/check?version='+version,undefined,400)
  await ask('api','POST','/app/report',{},400)
  assert.equal((await session.net.api('GET','/app/check?version='+version)).status,200)
  assert.equal((await session.net.api('POST','/app/report','',0,JSON.stringify({version,reason:'test only'}))).status,200)
  record('其他平台的检查和上报仅经测试 Transport 访问，实际 JSBridge 均拒绝')
}
