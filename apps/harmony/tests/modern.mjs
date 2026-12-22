// Endpoints of the merged main line: ledgers, organisation, vouchers, wallet, tracking, cloud print and QR sign-in.
// Every write is read back from a real isolated tenant.
import assert from 'node:assert/strict'
import {createHash,randomBytes,randomUUID as key} from 'node:crypto'
import {fresh} from './fixture.mjs'
import {workbook} from './expanded.mjs'

// The computer side of QR sign-in never runs in the app. Call the lab directly.
export async function computer(path,body={},box='') {
  const res = await fetch('http://127.0.0.1:'+process.env.ERP_LAB_PORT+'/api'+path,{method:'POST',body:JSON.stringify(body),
    redirect:'error',headers:{'content-type':'application/json','x-erp':'1',...(box?{authorization:'Box '+box}:{})}})
  assert.equal(res.headers.get('x-erp-fixture'),'harmony-disposable')
  assert.equal(res.status,200,path)
  return res.json()
}
export async function modern({ask,get,put,post,save,me,logout,state,session,record,sys}) {
  await post('/signup',{...fresh(),company:'鸿蒙新主线联调',name:'联调负责人'})
  const {company}=await me(), today=company.today, span='since='+today+'&until='+today
  const warehouse=(await get('/warehouses')).rows[0].id
  const funds=(await get('/funds')).rows, fund=funds[0].id
  await put('/settings',{points_rate:'1',auto_approve:true})
  const field=(await post('/directory',{kind:'attribute',name:'颜色',options:['红','蓝']})).id
  await put('/directory/'+field,{kind:'attribute',name:'颜色',options:['红','蓝','绿'],active:true})
  assert.match(JSON.stringify(await get('/directory')),/绿/)
  const store=(await post('/stores',{name:'一店'})).id
  await put('/stores/'+store,{name:'一店改',active:true})
  assert.match(JSON.stringify(await get('/stores')),/一店改/)
  const person=(await post('/salespeople',{name:'业务甲',store})).id
  await put('/salespeople/'+person,{name:'业务乙',store,active:true})
  assert.match(JSON.stringify(await get('/salespeople')),/业务乙/)
  await get('/members/options?kind=employees')
  await post('/settings/preview',{prefix:'XS',digits:4,stamp:'day'})
  record('公用资料、门店、业务员增改与回读，编号预览')

  await post('/variants',{products:[
    {name:'短袖',unit:'件',attributes:{颜色:'红'},barcode:'6900000000011',retail_price:'30',trade_price:'20',buy_price:'9',opening:[{warehouse,qty:'10',price:'9'}]},
    {name:'短袖',unit:'件',attributes:{颜色:'蓝'},barcode:'6900000000028',retail_price:'30',trade_price:'20',buy_price:'9'}]})
  const shirts=(await get('/products?q='+encodeURIComponent('短袖'))).rows
  assert.equal(shirts.length,2)
  const shirt=shirts.find(x=>x.barcode==='6900000000011').id
  const milk=(await post('/products',{name:'鲜奶',unit:'盒',batched:true,shelf_days:30,buy_price:'3',retail_price:'6'})).id
  const phone=(await post('/products',{name:'手机',unit:'台',serialized:true,buy_price:'900',retail_price:'1200'})).id
  const supplier=(await post('/parties',{kind:'supplier',name:'新供货商'})).id
  const customer=(await post('/parties',{kind:'customer',name:'新客户'})).id
  const docs=(type,party,lines,rest={})=>post('/docs',{key:key(),type,party,warehouse,approve:true,lines,...rest})
  await docs('purchase',supplier,[{product:milk,qty:'5',price:'3',batch:'N1',made:today},{product:phone,qty:'2',price:'900',serials:['SN-1','SN-2']}])
  assert.match(JSON.stringify(await get('/stock/expiring?state=all')),/N1/)
  assert.equal((await get('/stock/serials?product='+phone)).rows.length,2)
  record('多规格建档，批次和串码入库并查回')

  const pixel=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')
  const upload=await session.net.api('POST','/files?purpose=sale',session.token,session.company,Uint8Array.from(pixel).buffer)
  assert.equal(upload.status,200)
  const attachment=JSON.parse(upload.payload).id
  const sale=await docs('sale',customer,[{product:shirt,qty:'2',price:'20'}],{attachments:[attachment]})
  assert.deepEqual((await get('/docs/'+sale.id)).attachments,[attachment])
  assert.equal((await session.net.send('GET','/files/'+attachment,session.token,session.company)).status,200)
  const voucher={type:'receive',party:customer,key:key(),approve:false,funds:[{fund,amount:'15'}],allocs:[{doc:sale.id,amount:'15'}],note:'先存草稿'}
  const saved=await post('/vouchers',voucher),vpath='/vouchers/'+saved.id
  const draft=await get(vpath)
  await put(vpath,{...voucher,note:'第二版',version:draft.version})
  await post(vpath+'/act',{do:'approve'})
  assert.equal((await get('/vouchers?type=receive&party='+customer)).count,1)
  assert.equal(Number((await get('/parties/'+customer+'?with_open=true')).balance),25)
  assert.ok((await get('/balances?kind=customer&'+span)).rows.some(r=>r.name==='新客户' && Object.values(r).some(v=>Number(v)===25)))
  await get('/reports/profit/sources?part=sale&'+span)
  record('附件随单、收款凭证草稿修改和审核，往来余额 40 收 15 剩 25')

  const wallet=(await post('/wallet',{key:key(),party:customer,amount:'80',bonus:'20',fund})).id
  assert.equal(Number((await get('/wallet/'+customer)).balance),100)
  await post('/wallet/'+wallet+'/void')
  assert.equal(Number((await get('/wallet/'+customer)).balance),0)
  record('储值充 80 送 20 得 100，撤销后归零')

  state.input=workbook(await save('/exchange-import/template'),'exchange','6900000000011')
  const exchange=await ask('import','POST','/exchange-import/preview?party='+customer+'&warehouse='+warehouse+'&remaining=10')
  assert.ok(Array.isArray(exchange.rows) && Array.isArray(exchange.errors))
  workbook(await save('/export/purchases?group=product&'+span),'check')
  const spare=(await post('/funds',{name:'误建账户'})).id
  await post('/funds/'+spare+'/remove')
  const spareItem=(await post('/cash-items',{kind:'expense',name:'误建项目'})).id
  await post('/cash-items/'+spareItem+'/remove')
  await post('/recognize',{text:'短袖 2 件'})
  record('兑换单表格核对、进货报表导出、删除未用账户和收支项目、文字识别')

  await put('/print/labels',{},400)
  const secret=randomBytes(32).toString('base64url')
  const pair='erp2:print:'+session.company+':'+createHash('sha256').update(secret).digest('hex')
  const box=(await post('/print/boxes',{name:'前台',pair})).id
  assert.equal((await get('/print/boxes')).rows[0].id,box)
  await computer('/print/claim',{company:session.company},secret)
  const options={doc:sale.id,protocol:'escpos',width:32}
  const preview=await post('/print/render',options)
  const job=await post('/print/jobs',{...options,box,key:key(),preview:preview.fingerprint})
  assert.ok((await get('/print/jobs?doc='+sale.id)).rows.some(r=>r.id===job.id))
  const receipt=async id=>{
    assert.equal((await computer('/print/claim',{company:session.company},secret)).job.id,id)
    await computer('/print/ack',{company:session.company,job:id,success:true,note:'模拟盒子'},secret)
  }
  // Not collected yet. A duplicate has to be refused.
  await ask('api','POST','/print/jobs/'+job.id+'/repeat',{key:key()},409)
  await receipt(job.id)
  await receipt((await post('/print/jobs/'+job.id+'/repeat',{key:key()})).id)
  await post('/print/boxes/'+box+'/disable')
  record('标签版式只能在电脑上改。云打印盒子绑定、渲染、提交、回执、补打与停用（盒子为模拟，没有连接真实打印机）')
  await get('/service')
  const news=(await post('/content',{kind:'notice',title:'盘点通知',body:'今晚盘点'})).id
  assert.equal((await get('/content?kind=notice')).rows[0].title,'盘点通知')
  await post('/content/read')
  await post('/content/'+news+'/withdraw')
  assert.equal((await get('/content?kind=notice')).rows.filter(r=>r.id===news && !r.withdrawn).length,0)
  record('企业公告发布、阅读和撤回')

  const pc=await computer('/qr/start')
  const ticket=pc.ticket
  state.barcode='erp2:login:'+ticket
  assert.equal(await sys('scan'),state.barcode)
  const info=await post('/qr/info',{ticket})
  assert.equal(info.code,pc.code)
  await post('/qr/decide',{ticket,code:info.code,approve:false})
  record('扫描电脑登录码、核对数字并拒绝')

  const before=await get('/books')
  const plan=await post('/books/preview',{mode:'keep'})
  const epoch=session.epoch, book=session.net.book
  assert.equal(book,'0')
  await post('/books/apply',{name:plan.name,challenge:plan.challenge})
  await ask('api','GET','/stock',undefined,409)
  assert.ok(session.epoch>epoch)
  assert.ok(session.token)
  const moved=(await me()).company
  assert.notEqual(session.net.book,book)
  assert.equal(String(moved.generation),session.net.book)
  assert.notEqual((await get('/books')).current,before.current)
  assert.equal((await get('/docs?type=sale')).count,0)
  await post('/docs',{key:key(),type:'stock_in',warehouse,reason:'opening',approve:true,lines:[{product:shirt,qty:'3',price:'9'}]})
  assert.equal((await get('/docs?type=stock_in')).count,1)
  record('新开账套后旧视图失效、仍保持登录，新账从零开单')
  await logout()
}
