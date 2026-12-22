// Execute the genuine Web routes in the Hybrid bundle, with independent ledger reads.
import assert from 'node:assert/strict'
import {createHash,randomBytes,randomUUID as key} from 'node:crypto'
import {fixture,fresh,fromLab} from './fixture.mjs'
import {memoryStore,response} from './runtime.mjs'
import {business,canonical} from './extra-routes.mjs'
import {workbook} from './expanded.mjs'
import {computer} from './modern.mjs'

const headings=['资金调拨记录','零售收银','零售退货','积分兑换','商品套餐','发票登记台账','订单履约统计','进销对比分析','员工提成','商品收发分析','客户等级定价']
export function journeys(ui) {
  const {start,login,menu,visible,settled,navigate,shot,link,mark,event,button}=ui
  const page=()=>ui.page
  const loc=selector=>page().locator(selector)
  const sheet=()=>loc('dialog[open]').last()
  const btn=(name,root=page())=>root.getByRole('button',{name,exact:true}).first()
  const click=async (name,root)=>{ await btn(name,root).click(); await settled() }
  const text=(name,root=page())=>root.getByText(name,{exact:true}).first()
  const seen=(...names)=>{
    const list=ui.lab.state.urls.map(canonical)
    for(const name of names) assert.ok(list.includes(name),'missing UI action '+name)
  }
  const account=async run=>{
    const user=fresh(),api=await fixture(user,'收银对账')
    try {
      const add=(path,body)=>api.call(path,'POST',body)
      const warehouse=(await api.call('/warehouses')).rows[0].id
      const funds=(await api.call('/funds')).rows
      const fund=funds[0].id
      const party=(await add('/parties',{kind:'customer',name:'到店会员'})).id
      await api.call('/settings','PUT',{points_rate:'1',auto_approve:true})
      const item=async (name,barcode)=>(await add('/products',{name,unit:'杯',barcode,retail_price:'10',trade_price:'10',
        buy_price:'4',opening:[{warehouse,qty:'80',price:'4'}]})).id
      const barcode='6912345678901',p=await item('冰咖啡',barcode),q=await item('热咖啡','6923456789012')
      const sale=async ()=>add('/docs',{type:'sale',party,warehouse,key:key(),approve:true,lines:[{product:p,qty:'2',price:'10'}]})
      const checkout=async ()=>add('/retail/checkout',{key:key(),type:'sale',party,warehouse,lines:[{product:p,qty:'3',price:'10'}],paid:'30',paid_fund:fund})
      const check=async (balance,stock,points)=>{
        const balances=(await api.call('/funds')).rows.reduce((n,r)=>n+Number(r.balance),0)
        assert.equal(balances,balance)
        assert.equal(Number((await api.call('/products/'+p)).stocks.find(v=>v.warehouse===warehouse).qty),stock)
        assert.equal(Number((await api.call('/retail/points/'+party)).points),points)
        assert.equal(Number((await api.call('/parties/'+party)).balance),0)
      }
      const boot=async (width=390,height=844,state={})=>{
        await start(width,height,false,{permission:true,chooseFile:true,...state})
        await login(user)
        ui.lab.state.barcode=barcode
      }
      await run({add,api,user,warehouse,fund,funds,party,p,q,barcode,sale,checkout,check,boot})
    } finally { await api.close() }
  }
  async function expandedPages() {
    await account(async ({boot,sale,checkout})=>{
      await sale()
      await checkout()
      await boot()
      for(const [i,path] of business.entries()){
        await navigate(path,headings[i])
        await loc('.page-title h1').filter({hasText:headings[i]}).waitFor()
        assert.equal(await page().getByText(/没有查看.*的权限|没有权限|网络连接失败/).count(),0)
        await shot('business-'+path.slice(1).replaceAll('/','-'))
      }
      mark('additional menu: 11 screens on live data with mobile layout and owner permissions')
    })
  }
  const pick=async (input,name)=>{
    await input.click()
    await loc('.combo-rows button').filter({hasText:name}).first().click()
    await settled()
  }
  const cancelPick=async (name,path)=>{
    const hits=()=>ui.lab.state.urls.filter(x=>x==='POST '+path).length
    const before=hits()
    ui.lab.state.chooseFile=false
    ui.expected.add(499)
    try{
      await click(name,sheet())
      assert.equal(hits(),before)
      assert.equal(await page().getByText(/已取消导入|已取消选图|核对失败/).count(),0)
    }finally{
      ui.lab.state.chooseFile=true
      ui.expected.delete(499)
    }
  }
  const badSelection=async (prefix,path,buttonName)=>{
    if(process.argv[2]!=='previewRecovery')return
    const state=ui.lab.state,input=state.input
    const hits=()=>state.urls.filter(x=>x==='POST '+path).length
    const dialog=sheet()
    const ready=async()=>{
      assert.equal(await dialog.locator('.'+prefix+'-preview').count(),1)
      assert.equal(await text('已选择工作簿',dialog).count(),1)
      assert.ok(await btn(buttonName+'（1 行）',dialog).isEnabled())
    }
    await ready()
    const formats=[[415,'请重新选择完整的文件'],[413,'请选择 8 MB 以内的 Excel 文件'],[422,'文件读取失败，请重新选择完整的文件']]
    for(const [status,message] of formats){
      const before=hits()
      ui.expected.add(status)
      try{
        if(status===415)state.input=Uint8Array.of(0,3,2,4,1)
        if(status===413)state.declaredSize=8*1024*1024+1
        if(status===422)state.onRead=async()=>{throw Error('synthetic picker read failure')}
        await click('重新选择 .xlsx',dialog)
      }finally{
        ui.expected.delete(status)
        state.input=input
        delete state.declaredSize
        delete state.onRead
      }
      assert.equal(hits(),before)
      assert.equal(await dialog.getByRole('alert').filter({hasText:message}).count(),1)
      assert.ok(await btn(buttonName,dialog).isDisabled())
      const oldPreview=await dialog.locator('.'+prefix+'-preview').count()
      const oldName=await text('已选择工作簿',dialog).count()
      const select=await btn('选择 .xlsx 文件',dialog).count()
      await shot(prefix+'-bad-'+status)
      await click(select?'选择 .xlsx 文件':'重新选择 .xlsx',dialog)
      await ready()
      assert.equal(await dialog.getByRole('alert').filter({hasText:message}).count(),0)
      assert.equal(hits(),before+1)
      ui.records.push({path,status,oldPreview,oldName,select,blocked:true,invalidRequests:0,restored:true})
    }
  }
  const download=async (name,path,root)=>{
    const state=ui.lab.state
    state.writes=[]
    state.synced=false
    const before=state.urls.length
    await click(name,root)
    for(let i=0;i<80&&!state.synced;i++) await new Promise(r=>setTimeout(r,100))
    await settled()
    assert.ok(state.synced && state.closed,'file was not saved: '+name)
    const bytes=Buffer.concat(state.writes)
    assert.equal(bytes.readUInt32LE(0),0x04034b50)
    assert.ok(state.urls.slice(before).includes('GET '+path),'missing export '+path)
    workbook(bytes,'check')
    return bytes
  }
  async function expandedRetail() {
    await account(async ({boot,check})=>{
      await boot()
      await navigate('/retail','零售收银')
      await pick(loc('.retail-side .combo-face').first(),'到店会员')
      await click('扫码')
      await btn('增加').waitFor()
      await click('增加')
      await click('快捷选品')
      await click('查看全部商品',sheet())
      await loc('.qg-card').filter({hasText:'冰咖啡'}).click()
      await click('完成',sheet())
      seen('GET /retail/picks')
      await shot('retail-lines')
      await click('挂单')
      await visible('取单 (1)')
      await check(0,80,0)
      await navigate('/stock')
      await navigate('/retail','零售收银')
      await click('取单 (1)')
      await click('取单',sheet())
      await visible('实收 ¥30.00')
      await shot('retail-restored')
      await click('结算')
      await check(30,77,30)
      if(await btn('暂不打印').isVisible()) await click('暂不打印')
      await click('小票记录')
      await btn('退货').waitFor()
      await shot('retail-ticket')
      await download('导出 Excel','/retail/export')
      seen('GET /retail/points/{party}','POST /retail/checkout','GET /retail/tickets')
      mark('POS scan, parked basket across navigation, checkout, ticket export and independent stock/credit/payment reconciliation')
    })
  }
  async function expandedRefund() {
    await account(async ({boot,check,checkout})=>{
      await checkout()
      await boot()
      await navigate('/retail','零售收银')
      await click('小票记录')
      await click('退货')
      const bytes=await download('下载模板','/return-import/template',sheet())
      ui.lab.state.input=workbook(bytes,'return')
      await click('导入商品',sheet())
      await click('选择 .xlsx 文件',sheet())
      await cancelPick('重新选择 .xlsx','/return-import/preview')
      await badSelection('ri','/return-import/preview','带入退货数量')
      await click('带入退货数量（1 行）',sheet())
      await check(30,77,30)
      await click('核算退款与扣分',sheet())
      await shot('retail-quote')
      await check(30,77,30)
      await click('确认退款并提交',sheet())
      await check(20,78,20)
      await shot('retail-refund')
      seen('POST /return-import/preview','POST /retail/return/preview','POST /retail/return')
      mark('import against original receipt and preview do not post, partial return restores stock, payment and points')
    })
  }
  async function expandedExports() {
    await account(async ({boot,api,add,funds,fund,sale,checkout,party,warehouse,p})=>{
      await checkout()
      await sale()
      const other=funds[1]?.id || (await add('/funds',{name:'临时周转金'})).id
      await add('/docs',{type:'sale_order',party,warehouse,key:key(),approve:true,lines:[{product:p,qty:'1',price:'10'}]})
      await add('/cash',{type:'move',key:key(),funds:[{fund,amount:'1'},{fund:other,amount:'1'}]})
      const move=(await api.call('/transfers')).rows[0]
      await boot()
      const visit=async (path,name,kind)=>{
        await navigate(path)
        await download(name,'/export/'+kind)
      }
      await visit('/cash','导出收付款和收支','cash')
      await visit('/funds','导出资金账户','funds')
      await download('导出资金流水','/export/fund-moves')
      await visit('/funds/transfers','导出资金调拨记录','transfers')
      await loc('.cards').getByText(move.no).first().click()
      await sheet().waitFor()
      await settled()
      seen('GET /transfers/{ref}')
      await shot('transfer-detail')
      await event('back')
      await sheet().waitFor({state:'hidden'})
      await navigate('/stock')
      await link('/stock/moves')
      await download('导出','/export/stock-moves')
      for(const name of ['profit','commission','compare','inventory','orders']){
        await visit('/reports/'+name,name==='orders'?'导出 Excel':'导出',name)
      }
      await navigate('/reports/sales')
      await click('按天曲线')
      await download('导出销售经营按天明细','/export/sales-activity')
      mark('11 more report and finance workbooks saved and parsed, transfer detail, daily activity chart')
    })
  }
  async function expandedImport() {
    await account(async ({boot,api,check,barcode})=>{
      await boot()
      await navigate('/docs/sale')
      await link('/docs/sale/new')
      await click('Excel 导入')
      ui.lab.state.input=workbook(await download('下载模板','/line-import/template',sheet()),'line',barcode)
      await click('选择 .xlsx 文件',sheet())
      await cancelPick('重新选择 .xlsx','/line-import/preview')
      await badSelection('li','/line-import/preview','确认导入')
      await click('确认导入（1 行）',sheet())
      await page().getByText(/1\.\s*冰咖啡/).first().waitFor()
      await check(0,80,0)
      assert.equal((await api.call('/docs?type=sale')).rows.length,0)
      seen('POST /line-import/preview')
      await shot('sale-import')
      mark('native file selector and workbook populate a sales line, no automatic accounting')
    })
  }
  const field=(label,root=sheet())=>root.locator('label.field').filter({hasText:label}).locator('input:not([type=hidden])').first()
  const closeSheets=async ()=>{
    await page().waitForFunction(()=>!document.querySelector('dialog[open]'))
    await settled()
  }
  async function expandedCommission() {
    await account(async ({boot,api,sale})=>{
      await sale()
      await boot()
      await navigate('/reports/commission')
      await click('提成方案')
      await click('新方案')
      await field('提成比例').fill('5')
      await click('保存',sheet())
      await closeSheets()
      await btn('停用').waitFor()
      const today=(await api.call('/me')).company.today
      const gain=async ()=>Number((await api.call('/reports/commission?since='+today+'&until='+today)).commission)
      assert.equal(await gain(),1)
      await shot('commission-plan')
      await click('停用')
      await click('立即停用该版本',sheet())
      await click('确认停用',sheet())
      await closeSheets()
      assert.equal(await gain(),0)
      seen('GET /commission/plans','POST /commission/plans','POST /commission/plans/{ref}/disable')
      mark('commission plan applies to existing sales and is reversed after disable')
    })
  }
  async function expandedExchange() {
    await account(async ({boot,checkout,check})=>{
      await checkout()
      await boot()
      await navigate('/exchange')
      await click('新开')
      await pick(btn('选择客户',sheet()),'到店会员')
      await click('扫码',sheet())
      await field('每单位积分').fill('3')
      await click('保存并审核',sheet())
      await btn('作废',sheet()).waitFor()
      await check(30,76,27)
      await shot('exchange-checked')
      await click('作废',sheet())
      await sheet().locator('[data-auto]').click()
      await settled()
      await check(30,77,30)
      if(await sheet().isVisible()) await event('back')
      await closeSheets()
      await click('已作废')
      await download('导出积分兑换','/exchanges/export')
      seen('POST /exchanges','GET /exchanges/{ref}','POST /exchanges/{ref}/act')
      mark('exchange by native scan, confirm reward quantities, points, reversal and workbook')
    })
  }
  async function expandedInvoice() {
    await account(async ({boot,api,sale,party})=>{
      await sale()
      await boot()
      const billed=async ()=>Number((await api.call('/invoices/summary?side=sales&party='+party)).rows[0].invoiced)
      await navigate('/invoices')
      await click('销售单开票')
      await loc('input[aria-label^="选择单据"]').first().check()
      await click('批量登记销售发票')
      await field('发票号').fill('HM-LAB-01')
      await click('确认登记',sheet())
      await closeSheets()
      assert.equal(await billed(),20)
      await click('登记历史')
      await loc('.cards').getByText('HM-LAB-01').first().click()
      await btn('撤销这条登记',sheet()).waitFor()
      await shot('invoice-sales')
      await click('撤销这条登记',sheet())
      await click('确认撤销',sheet())
      assert.equal(await billed(),0)
      seen('GET /invoices/summary','GET /invoices/docs','GET /invoices','POST /invoices','GET /invoices/{ref}','POST /invoices/void')
      mark('invoice selection and bookkeeping via history, void restores the invoiceable balance')
    })
  }
  async function loseBatch(action,verify,path,label,keyed) {
    const sent=[],statuses=[]
    const route='POST '+path
    ui.faults.set(route,async(r,url)=>{
      sent.push(JSON.parse(r.body))
      const reply=await fromLab(r,url)
      statuses.push(reply.statusCode)
      if(sent.length===1)throw Error('Discard only the first committed reply')
      return reply
    })
    try{
      await action()
      await visible('提交结果待核对')
      await page().waitForTimeout(1700)
      await settled()
      assert.deepEqual(statuses,[200])
      const result=await verify()
      await shot(label+'-uncertain')
      await click('知道了，先去核对',sheet())
      if(keyed){
        assert.ok(sent[0].key?.length>=16)
        await action()
        assert.deepEqual(sent[0],sent[1])
        assert.deepEqual(statuses,[200,200])
      }else{
        assert.equal(Object.hasOwn(sent[0],'key'),false)
        assert.equal(sent[0].parties.length,2)
        await settled()
        assert.equal(sent.length,1)
      }
      assert.deepEqual(await verify(),result)
      ui.records.push({path,first:statuses[0],automaticRepeats:0,manualRepeats:Number(keyed),sameKey:keyed,result})
      mark('lost reply: '+path+', manual checks and no automatic resubmission')
    }finally{ui.faults.delete(route)}
  }
  async function expandedBatch(lose=false) {
    await account(async ({boot,api,p,q,add})=>{
      const category=(await add('/categories',{name:'饮料'})).id
      await boot()
      await navigate('/products')
      await click('批量操作')
      await sheet().locator('label.field').filter({hasText:'目标分类'}).locator('select').selectOption({label:'饮料'})
      await sheet().getByLabel('选择 冰咖啡',{exact:true}).check()
      await click('预览变更（1）',sheet())
      await sheet().getByLabel('确认变更 冰咖啡',{exact:true}).check()
      assert.notEqual((await api.call('/products/'+p)).category,category)
      await shot('batch-preview')
      if(lose){
        const previous=(await api.call('/products/'+p)).version
        await loseBatch(()=>click('执行(1)',sheet()),async()=>{
          const item=await api.call('/products/'+p)
          assert.equal(item.category,category)
          assert.equal(item.version,previous+1)
          assert.notEqual((await api.call('/products/'+q)).category,category)
          return {before:previous,after:item.version,changed:1}
        },'/products/batch/apply','product-batch',true)
      }else await click('执行(1)',sheet())
      assert.equal((await api.call('/products/'+p)).category,category)
      assert.notEqual((await api.call('/products/'+q)).category,category)
      seen('GET /products/batch/items','POST /products/batch/preview','POST /products/batch/apply')
      mark('batch actions change only the previewed and selected product')
    })
  }
  async function expandedKits() {
    await account(async ({boot,api,barcode})=>{
      await boot()
      await navigate('/product-kits')
      await click('新建套餐')
      await field('套餐名称').fill('组合咖啡')
      await cancelPick('上传图片','/files')
      assert.equal(await field('套餐名称').inputValue(),'组合咖啡')
      await field('批发价').fill('16')
      await field('零售价').fill('18')
      const kitCode='690900000001'
      ui.lab.state.barcode=kitCode
      await click('扫码',sheet().locator('label.field').filter({hasText:'条码'}))
      assert.equal(await field('条码').inputValue(),kitCode)
      const scan=async code=>{
        ui.lab.state.barcode=code
        await sheet().getByRole('button',{name:'扫码',exact:true}).last().click()
        await settled()
      }
      await scan(barcode)
      await scan('6923456789012')
      await btn('移除 热咖啡').waitFor()
      await shot('kit-build')
      await click('保存',sheet())
      await closeSheets()
      await click('按条码找')
      ui.lab.state.barcode=kitCode
      await click('扫码',sheet())
      await click('查找',sheet())
      await field('套餐名称').fill('双杯组合')
      await click('保存',sheet())
      await closeSheets()
      const items=async ()=>(await api.call('/product-kits')).rows
      assert.equal((await items())[0].name,'双杯组合')
      await click('表格')
      await click('试算')
      await click('试算展开',sheet())
      await sheet().getByText(/展开总金额/).waitFor()
      await shot('kit-estimate')
      await event('back')
      await closeSheets()
      await click('停用')
      await sheet().locator('[data-auto]').click()
      await closeSheets()
      await click('已停用')
      const inactive=async ()=>(await api.call('/product-kits?active=false')).rows
      assert.equal((await inactive())[0].active,false)
      await click('移除')
      await click('确认移除',sheet())
      assert.equal((await inactive()).length,0)
      seen('GET /product-kits','POST /product-kits','GET /product-kits/barcode','GET /product-kits/{ref}',
        'PUT /product-kits/{ref}','POST /product-kits/{ref}/expand','POST /product-kits/{ref}/status','POST /product-kits/{ref}/remove')
      mark('kit scan, component list, pricing, barcode lookup, edit, expansion, disable and removal')
    })
  }
  async function expandedPrices(lose=false) {
    await account(async ({boot,api,p,add})=>{
      await add('/parties',{kind:'customer',name:'同行会员'})
      await boot()
      await navigate('/customer-prices')
      await click('新建等级')
      await field('等级名称').fill('联调价')
      await click('保存',sheet())
      await closeSheets()
      await click('等级')
      await field('等级名称').fill('会员价')
      await click('保存',sheet())
      await closeSheets()
      const tier=(await api.call('/customer-prices/tiers')).rows[0]
      assert.equal(tier.name,'会员价')
      const count=async ()=>(await api.call('/customer-prices/customers?tier='+tier.id)).count
      const items=async ()=>(await api.call('/customer-prices/items?tier='+tier.id+'&configured=true')).rows
      await click('客户分配')
      await click('分配客户')
      const assign=async (...names)=>{
        await sheet().locator('.combo-face').click()
        const picked=new Set()
        for(const name of names){
          picked.add(name)
          await loc('.combo-rows button').filter({hasText:name}).first().click()
          await settled()
          await sheet().getByText('选择客户（已选 '+picked.size+' 位）',{exact:true}).waitFor()
        }
        await click('关闭',sheet())
      }
      await assign('到店会员','同行会员','同行会员')
      assert.equal(await sheet().getByRole('button',{name:/移出 /}).count(),2)
      await click('移出 同行会员',sheet())
      await click('确定分配',sheet())
      await closeSheets()
      assert.equal(await count(),1)
      await click('分配客户')
      await assign('到店会员','同行会员')
      await shot('price-customers')
      assert.equal(await count(),1)
      if(lose){
        await loseBatch(()=>click('确定分配',sheet()),async()=>{
          assert.equal(await count(),2)
          return {before:1,assigned:2}
        },'/customer-prices/customers/batch','customers-batch',false)
        return
      }
      await click('确定分配',sheet())
      await closeSheets()
      assert.equal(await count(),2)
      await click('等级价格表')
      const edit=async ()=>{await loc('.cards').getByText('冰咖啡',{exact:true}).click();await sheet().waitFor()}
      await edit()
      await field('指定价').fill('8')
      await click('保存',sheet())
      await closeSheets()
      assert.equal(Number((await items())[0].price),8)
      await edit()
      await click('清除等级价',sheet())
      await closeSheets()
      assert.equal((await items()).length,0)
      await loc('.cards').getByLabel('选择 冰咖啡',{exact:true}).check()
      await click('按比例更新 (1)')
      await field('折扣百分比').fill('85')
      await sheet().locator('select[aria-label="开单填入方式"]').selectOption('discounted')
      await click('预览变更 (1)',sheet())
      await shot('price-discount')
      await click('确认(1)',sheet())
      await closeSheets()
      const list=await items()
      assert.equal(list[0].product,p)
      assert.equal(Number(list[0].price),8.5)
      await click('适用价试算')
      await pick(btn('选择客户'),'到店会员')
      await pick(btn('选择商品'),'冰咖啡')
      await shot('price-lookup')
      seen('GET /customer-prices/tiers','POST /customer-prices/tiers','PUT /customer-prices/tiers/{ref}',
        'GET /customer-prices/customers','PUT /customer-prices/customers/{party}','POST /customer-prices/customers/batch',
        'GET /customer-prices/items','PUT /customer-prices/tiers/{tier}/items','DELETE /customer-prices/tiers/{tier}/items/{product}',
        'POST /customer-prices/tiers/{tier}/discount/preview','POST /customer-prices/tiers/{tier}/discount/apply','GET /customer-prices/applicable')
      mark('membership pricing: select, deduplicate, remove, assign, batch assign, set and clear price, scoped discount, lookup')
    })
  }
  async function expandedTerminal() {
    await account(async ({boot,api})=>{
      const operator=fresh()
      await api.call('/members','POST',{...operator,name:'同店店长',role:'admin'})
      const {db,rdb}=memoryStore()
      const store={rdb}
      await boot(390,844,store)
      await navigate('/retail')
      await click('收银本机偏好')
      const name=sheet().getByLabel('本机窗口标题',{exact:true})
      await name.fill('东门收银')
      db.exec("CREATE TRIGGER full_disk BEFORE INSERT ON recent WHEN NEW.kind='pos' BEGIN SELECT RAISE(FAIL,'test'); END")
      ui.expected.add(507)
      try { await click('保存',sheet()) }
      finally { ui.expected.delete(507) }
      await sheet().getByText(/本机保存失败/).first().waitFor()
      assert.equal(await loc('.pos-local-title').count(),0)
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='pos'").get().n,0)
      db.exec('DROP TRIGGER full_disk')
      await click('保存',sheet())
      await closeSheets()
      await visible('东门收银')
      await click('扫码')
      await click('挂单')
      await visible('取单 (1)')
      await menu()
      await click('退出登录')
      await visible('注册试用')
      await login(operator)
      await navigate('/retail')
      assert.equal(await loc('.pos-local-title').count(),0)
      assert.equal(await btn('取单 (1)').count(),0)
      await menu()
      await click('退出登录')
      await visible('注册试用')
      await boot(390,844,store)
      await navigate('/retail')
      await visible('东门收银')
      assert.equal(await btn('取单 (1)').count(),0)
      await click('收银本机偏好')
      await click('恢复默认偏好',sheet())
      await click('保存',sheet())
      await closeSheets()
      assert.equal(await loc('.pos-local-title').count(),0)
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='pos'").get().n,0)
      mark('POS preferences show a storage error and retry, persist across restart only for the initial operator, clear on reset. Holds expire on logout')
    })
  }
  // Values come from the operator console. No URL crosses the bridge, so an address can only be shown.
  async function supportAndAgreement() {
    const info={app_name:'王记进销存',support_phone:'400-800-1234',support_note:'工作日 9 点到 18 点',notice:'今晚 23 点维护',
      help_url:'https://help.example.com/erp',terms_url:'https://www.example.com/terms',privacy_url:'https://www.example.com/privacy'}
    const refused=async (name,path)=>{
      await btn(name).click()
      await loc('.wrong').filter({hasText:'请先阅读并勾选同意协议'}).waitFor()
      await settled()
      assert.ok(!ui.lab.state.urls.includes('POST '+path),name+' has to wait for consent')
    }
    // Slow network and a filled-in password: nothing is sent before we know whether there is an agreement.
    let arrive
    await start(390,844,false,{info:new Promise(done=>{arrive=()=>done(info)})})
    await loc('input[autocomplete="username"]').fill('13800000000')
    await loc('input[type=password]').fill('not-sent')
    await btn('登录').click()
    await new Promise(r=>setTimeout(r,300))
    assert.equal(await loc('.agree').count(),0,'the details have not arrived')
    assert.ok(!ui.lab.state.urls.includes('POST /login'),'sign-in waits for the public details')
    arrive()
    await loc('.wrong').filter({hasText:'请先阅读并勾选同意协议'}).waitFor()
    await refused('登录','/login')
    // The first read failed: sign-in reads once more before anything is sent.
    let reads=0
    await start(390,844,false,{info:()=>++reads===1?response(500,{error:'出错了'}):response(200,info)})
    await loc('input[autocomplete="username"]').fill('13800000000')
    await loc('input[type=password]').fill('not-sent')
    await refused('登录','/login')
    assert.equal(reads,2)
    // Without a network sign-in says so. It never goes ahead without asking.
    await start(390,844,false,{info:()=>{throw Error('No network')}})
    await loc('input[autocomplete="username"]').fill('13800000000')
    await loc('input[type=password]').fill('not-sent')
    await btn('登录').click()
    await loc('.wrong').waitFor()
    await settled()
    assert.ok(!ui.lab.state.urls.includes('POST /login'),await loc('.wrong').innerText())
    // An answer that is not the public details (a hotel network's own page, a body cut short) proves nothing either.
    for(const reply of [response(200,'<html>Sign in to the network</html>','text/html'),response(302,{}),response(200,new TextEncoder().encode('{"terms_url":')),response(200,{})]) {
      await start(390,844,false,{info:()=>reply})
      await loc('input[autocomplete="username"]').fill('13800000000')
      await loc('input[type=password]').fill('not-sent')
      await btn('登录').click()
      await loc('.wrong').filter({hasText:'请检查网络后再试'}).waitFor()
      await settled()
      assert.ok(!ui.lab.state.urls.includes('POST /login'),'sign-in needs the real public details')
    }
    // The server answers but cannot read the details, or an older one knows of no agreement: nobody is locked out.
    for(const reply of [response(500,{error:'出错了'}),response(200,{app_name:'',support_phone:'',support_note:'',notice:'',help_url:''})]) {
      await start(390,844,false,{info:()=>reply})
      await login()
    }
    await start(390,844,false,{voice:true,noBio:false,info})
    await visible(info.app_name)
    await visible(info.notice)
    await loc('input[autocomplete="username"]').fill('13800000000')
    await loc('input[type=password]').fill('not-sent')
    await refused('登录','/login')
    for(const [name,address] of [['《用户协议》',info.terms_url],['《隐私政策》',info.privacy_url],['查看使用帮助',info.help_url]]) {
      await btn(name).click()
      await sheet().getByText(address,{exact:true}).waitFor()
      await btn('知道了',sheet()).click()
      await closeSheets()
    }
    assert.equal(await loc('.agree input').isChecked(),false,'reading is not consent')
    // A fingertip covers more than one point, and the browser moves a tap on plain text to a link nearby.
    const words=await loc('.agree').evaluate(row=>{
      const walk=document.createTreeWalker(row,NodeFilter.SHOW_TEXT)
      while(walk.nextNode()) if(walk.currentNode.data.startsWith('我已阅读并同意')) break
      const range=document.createRange()
      range.selectNodeContents(walk.currentNode)
      const {x,y,width,height}=range.getBoundingClientRect()
      return {x,y,width,height}
    })
    const finger=await page().context().newCDPSession(page())
    const touch=async (x,y)=>{
      await finger.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y,radiusX:12,radiusY:12}]})
      await finger.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]})
      await settled()
    }
    let ticked=false
    for(const [across,down] of [[.05,.5],[.5,.5],[.5,.95],[.95,.5],[.95,.95]]) {
      await touch(words.x+words.width*across,words.y+words.height*down)
      assert.equal(await loc('dialog[open]').count(),0,`touching the consent text at ${across}, ${down} opened an address`)
      assert.equal(await loc('.agree input').isChecked(),ticked=!ticked,`touching the consent text at ${across}, ${down}`)
    }
    const terms=await btn('《用户协议》').boundingBox()
    await touch(terms.x+terms.width/2,terms.y+terms.height/2)
    await sheet().getByText(info.terms_url,{exact:true}).waitFor()
    await btn('知道了',sheet()).click()
    await closeSheets()
    assert.equal(await loc('.agree input').isChecked(),ticked,'touching a link leaves the box alone')
    await finger.detach()
    await loc('.agree input').uncheck()
    await click(info.support_phone)
    assert.equal(ui.lab.state.dial,'4008001234')
    await shot('login-agreement')
    await loc('.agree input').check()
    await login()
    await click('关闭公告')
    await menu()
    await page().getByText(/^王记进销存 · 版本 /).waitFor()
    assert.equal(await page().getByText(info.notice,{exact:true}).count(),0)
    await click('开启快捷登录')
    await loc('dialog[open] .btn.main').last().click()
    await visible('关闭快捷登录')
    const {assets,rdb}=ui.lab.state
    await click('退出登录')
    await loc('input[type=password]').waitFor({state:'visible'})
    await settled()
    assert.equal(await loc('.agree').count(),0,'asked once while the app stays open')
    // A new process asks again, before the saved identity can be used.
    await start(390,844,false,{assets,rdb,noBio:false,info})
    await refused('指纹或面容登录','/login/device')
    await loc('.agree input').check()
    await click('指纹或面容登录')
    await visible('经营概览')
    await settled()
    mark('support details, notice and agreement: consent precedes both sign-in ways, addresses are only shown and the phone is dialled')
  }
  async function autoReceipt() {
    await account(async ({boot,api})=>{
      const secret=randomBytes(32).toString('base64url')
      const pair='erp2:print:'+api.id+':'+createHash('sha256').update(secret).digest('hex')
      const box=(await api.call('/print/boxes','POST',{name:'前台',pair})).id
      const collect=async ()=>(await computer('/print/claim',{company:api.id},secret)).job
      assert.equal(await collect(),null)
      const {db,rdb}=memoryStore()
      await boot(390,844,{rdb})
      const toggle=()=>sheet().getByRole('switch',{name:/^结算成功后自动打印小票/})
      const sell=async ()=>{
        await click('扫码')
        await btn('结算').waitFor()
        await click('结算')
        await loc('.retail-receipt').waitFor()
        await settled()
      }
      await navigate('/retail','零售收银')
      await click('收银本机偏好')
      assert.equal(await toggle().isDisabled(),true)
      await sheet().getByText(/还没有给销售单设好云打印盒子/).first().waitFor()
      await click('取消',sheet())
      await navigate('/devices','默认打印设置')
      await page().getByLabel('打印方式').first().selectOption('cloud')
      await settled()
      await page().getByLabel('接收端').selectOption(String(box))
      await click('保存为此业务的默认值')
      await navigate('/retail','零售收银')
      await click('收银本机偏好')
      await toggle().check()
      await click('保存',sheet())
      await closeSheets()
      assert.equal(JSON.parse(db.prepare("SELECT value FROM recent WHERE kind='pos'").get().value).autoPrint,true)
      await sell()
      const job=await collect()
      assert.equal(job.protocol,'escpos')
      assert.ok(Buffer.from(job.data,'base64').length>100)
      await computer('/print/ack',{company:api.id,job:job.id,success:true,note:'模拟盒子'},secret)
      assert.equal(await collect(),null,'one sale prints one receipt')
      const list=await api.call('/docs?type=sale')
      assert.equal(list.rows.length,1)
      assert.equal((await api.call('/docs/'+list.rows[0].id)).printed,1)
      await api.call('/print/boxes/'+box+'/disable','POST',{})
      ui.expected.add(409)
      try {
        await sell()
        await page().getByText(/^小票没打出来/).first().waitFor()
      } finally { ui.expected.delete(409) }
      assert.equal((await api.call('/docs?type=sale')).rows.length,2,'a missing printer never blocks a sale')
      seen('GET /print/boxes','POST /print/jobs')
      await shot('auto-receipt')
      mark('automatic receipt through a cloud box: off until configured, one job for one sale, failure keeps the sale')
    })
  }
  async function expandedLostReply() {
    await account(async ({boot,api,check})=>{
      await boot()
      await navigate('/retail')
      await pick(loc('.retail-side .combo-face').first(),'到店会员')
      await click('扫码')
      await btn('结算').waitFor()
      const keys=[]
      ui.faults.set('POST /retail/checkout',async (r,url)=>{
        keys.push(JSON.parse(r.body).key)
        const result=await fromLab(r,url)
        if(keys.length===1) throw Error('After-commit acknowledgement lost in transit')
        return result
      })
      await click('结算')
      await visible('提交结果待核对')
      await check(10,79,10)
      assert.equal(keys.length,1)
      await shot('pos-uncertain')
      await click('知道了，先去核对',sheet())
      await click('结算')
      assert.equal(keys.length,2)
      assert.ok(keys[0] && keys[0]===keys[1])
      await check(10,79,10)
      assert.equal((await api.call('/retail/tickets')).rows.length,1)
      mark('checkout with acknowledgement lost after posting: manual reconciliation prompt, unchanged key and no second stock or cash movement')
    })
  }
  // Exercise a missing success reply after a real commit. Manually submit an identical payload
  // only in these isolated tests, after a second connection has verified the ledger.
  async function reconciliation() {
    const records=ui.records
    async function lost(path,action,reconcile,label,keyed=true) {
      const sent=[], replies=[]
      const onWire='POST '+path
      ui.faults.set(onWire,async(r,url)=>{
        const data=JSON.parse(r.body)
        sent.push(data)
        const reply=await fromLab(r,url)
        replies.push(reply.statusCode)
        if(sent.length===1) throw Error('Discard the response after the lab committed')
        return reply
      })
      try {
        await action()
        await visible('提交结果待核对')
        await shot('lost-'+label)
        await page().waitForTimeout(1700)
        await settled()
        assert.deepEqual(replies,[200])
        const observed=await reconcile()
        await click('知道了，先去核对',sheet())
        if (keyed) {
          assert.ok(typeof sent[0].key==='string' && sent[0].key.length>=16)
          await action()
          assert.deepEqual(replies,[200,200])
          assert.deepEqual(sent[0],sent[1])
          assert.deepEqual(await reconcile(),observed)
          assert.equal(await text('提交结果待核对').count(),0)
        } else {
          // This action is intentionally never reissued by the UI test.
          await settled()
          assert.equal(sent.length,1)
          assert.deepEqual(await reconcile(),observed)
        }
        records.push({path,replies,manualRepeat:keyed,samePayload:keyed?sent.length===2:null,observed})
        mark(label+' successful response discarded, no automatic replay, external ledger reconciled')
      } finally { ui.faults.delete(onWire) }
    }
    await account(async ({boot,api,checkout,check})=>{
      await checkout()
      await boot()
      await navigate('/retail')
      await click('小票记录')
      await click('退货')
      await click('增加',sheet())
      await click('核算退款与扣分',sheet())
      await check(30,77,30)
      await lost('/retail/return',()=>click('确认退款并提交',sheet()),async()=>{
        await check(20,78,20)
        const list=(await api.call('/docs?type=sale_return')).rows
        assert.equal(list.length,1)
        return {refunds:list.length,stock:78,funds:20,due:0,points:20}
      },'refund')
      await btn('完成',sheet()).waitFor()
    })
    await account(async ({boot,api,checkout,check})=>{
      await checkout()
      await boot()
      await navigate('/exchange')
      await click('新开')
      await pick(btn('选择客户',sheet()),'到店会员')
      await click('扫码',sheet())
      await field('每单位积分').fill('3')
      await lost('/exchanges',()=>click('保存并审核',sheet()),async()=>{
        await check(30,76,27)
        const list=(await api.call('/exchanges')).rows
        assert.equal(list.length,1)
        return {exchanges:list.length,stock:76,funds:30,due:0,points:27}
      },'exchange')
      await btn('作废',sheet()).waitFor()
    })
    await account(async ({boot,api,sale,party})=>{
      await sale()
      await boot()
      const invoice=async value=>{
        const invoiced=Number((await api.call('/invoices/summary?side=sales&party='+party)).rows[0].invoiced)
        const due=Number((await api.call('/parties/'+party)).balance)
        assert.deepEqual([invoiced,due],[value,20])
        return {invoiced,due}
      }
      await navigate('/invoices')
      await click('销售单开票')
      await loc('input[aria-label^="选择单据"]').first().check()
      await click('批量登记销售发票')
      await field('发票号').fill('HM-LAB-NETWORK')
      await lost('/invoices',()=>click('确认登记',sheet()),()=>invoice(20),'invoice')
      await closeSheets()
      await click('登记历史')
      await loc('.cards').getByText('HM-LAB-NETWORK').first().click()
      await click('撤销这条登记',sheet())
      await lost('/invoices/void',()=>click('确认撤销',sheet()),()=>invoice(0),'void',false)
    })
    assert.equal(records.length,4)
  }
  // Pause the actual journal read so a stale POS mount cannot be hidden by a fast database.
  async function dynamicTerminal(){
    await account(async ({api})=>{
      const operator=fresh()
      await api.call('/members','POST',{...operator,name:'销售员甲',role:'sales'})
      const memory=memoryStore()
      await start(390,844,false,{rdb:memory.rdb})
      await login(operator)
      await navigate('/retail')
      await click('收银本机偏好')
      await sheet().getByLabel('本机窗口标题',{exact:true}).fill('西门收银')
      await click('保存',sheet())
      await closeSheets()
      await visible('西门收银')
      await menu()
      await click('退出登录')
      await visible('注册试用')
      await api.call('/settings','PUT',{auto_approve:false})
      const hold=Promise.withResolvers(),entered=Promise.withResolvers()
      const rdb={...memory.rdb,async getRdbStore(...args){
        const store=await memory.rdb.getRdbStore(...args)
        return {...store,async querySql(sql,params){
          if(params?.[1]==='pos'){
            entered.resolve()
            await hold.promise
          }
          return store.querySql(sql,params)
        }}
      }}
      await start(390,844,false,{rdb})
      await login(operator)
      await navigate('/retail')
      assert.equal(await button('收银台').isDisabled(),true)
      await api.call('/settings','PUT',{auto_approve:true})
      await event('resume')
      const deadline=AbortSignal.timeout(10000)
      try{
        await Promise.race([entered.promise,new Promise((_,reject)=>deadline.addEventListener('abort',()=>reject(Error('No POS read'))))])
        assert.equal(await button('收银台').isDisabled(),false)
        assert.equal(await button('收银本机偏好').count(),0)
      }finally{hold.resolve()}
      await settled()
      await click('收银台')
      await visible('西门收银')
      assert.equal(memory.db.prepare("SELECT count(*) AS n FROM recent WHERE kind='pos'").get().n,1)
      await shot('dynamic-terminal')
      mark('sales resume with auto-approval enabled waits for a delayed per-operator POS read before mounting')
    })
  }
  if(process.argv[2]==='batchReconciliation') return [async function batchReconciliation(){
    await expandedBatch(true)
    await expandedPrices(true)
    assert.equal(ui.records.length,2)
  }]
  if(process.argv[2]==='previewRecovery')return [async function previewRecovery(){
    await expandedImport()
    await expandedRefund()
    assert.equal(ui.records.length,6)
    assert.ok(ui.records.every(r=>r.oldPreview===0&&r.oldName===0&&r.select===1),'A failed replacement retained a stale workbook')
    mark('line and return previews preserved after cancel, cleared on 413/415/422 and restored only after fresh validation')
  }]
  if(process.argv[2]==='dynamicTerminal')return [dynamicTerminal]
  if(process.argv[2]==='reconciliation') return [reconciliation]
  return [supportAndAgreement,autoReceipt,expandedPages,expandedLostReply,expandedTerminal,expandedPrices,expandedKits,expandedBatch,expandedInvoice,expandedExchange,expandedCommission,expandedImport,expandedExports,expandedRefund,expandedRetail]
}
