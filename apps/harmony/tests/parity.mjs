// Independent control built from apps/web, served only in a private Playwright context.
// Use the original cookie API and the Hybrid native session against the same disposable tenant.
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { business } from './extra-routes.mjs'
import { fixture, fresh } from './fixture.mjs'
import { project } from './runtime.mjs'

const sha = x => createHash('sha256').update(x).digest('hex')
const digest = object => sha(JSON.stringify(object))
const origin = 'http://127.0.0.1:'+process.env.ERP_LAB_PORT
const routes = ['sale','sale_order','sale_return','purchase','purchase_order','purchase_return','stock_in','stock_out','count','transfer']
const company = '鸿蒙同账核对'
async function controlFiles() {
  // Use all bytes from a clean "make web", including static icons and version/license files.
  // Constructing a second in-memory Vite build from a different cwd changes the chunk hashes.
  const root = join(project,'../web/dist')
  const files = new Map()
  function collect(dir, prefix) {
    for (const item of readdirSync(dir,{withFileTypes:true}).sort((a,b)=>a.name<b.name?-1:a.name>b.name?1:0)) {
      if (item.name.startsWith('.')) continue
      const path = join(dir,item.name), key = prefix+'/'+item.name
      assert.ok(!item.isSymbolicLink())
      if (item.isDirectory()) collect(path,key)
      else if (item.isFile()) files.set(key,readFileSync(path))
    }
  }
  collect(root,'')
  assert.ok(['/index.html','/icon.svg','/manifest.json','/version.json','/third-party-licenses.txt'].every(k=>files.has(k)))
  assert.ok(!files.has('/app-server.json'),'Build Web without device release settings for isolation')
  assert.equal(JSON.parse(files.get('/version.json')).version,JSON.parse(readFileSync(join(root,'../package.json'))).version)
  assert.ok(Array.from(files.keys()).some(name=>name.endsWith('.js')))
  return files
}

async function controlPage(browser, viewport, files, user, errors) {
  const page = await browser.newPage({viewport, locale:'zh-CN', timezoneId:'Asia/Shanghai'})
  page.setDefaultTimeout(7000)
  page.on('pageerror',()=>errors.push('control runtime error'))
  let beforeLogin = true
  page.on('response',res=>{
    if (beforeLogin && res.status()===401 && new URL(res.url()).pathname==='/api/me') return
    if (res.status() >= 400) errors.push('control '+res.status()+' '+new URL(res.url()).pathname)
  })
  await page.route('**/*',async route=>{
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== origin) { errors.push('unexpected external request'); return route.abort() }
    if (url.pathname.startsWith('/api/')) {
      if (request.method()!=='GET' && !['/api/login','/api/logout'].includes(url.pathname)) {
        errors.push('unexpected control write'); return route.abort()
      }
      return route.continue()
    }
    const file = request.resourceType()==='document'?'/index.html':url.pathname
    const type = {js:'text/javascript',css:'text/css',html:'text/html; charset=utf-8',svg:'image/svg+xml',png:'image/png',json:'application/json'}[file.split('.').at(-1)]
    if (!type||!files.has(file)) { errors.push('missing control asset');return route.abort() }
    return route.fulfill({contentType:type,body:files.get(file)})
  })
  await page.goto(origin)
  await page.locator('input[autocomplete="username"]').fill(user.phone)
  await page.locator('input[type=password]').fill(user.password)
  beforeLogin = false
  await page.getByRole('button',{name:'登录',exact:true}).click()
  await page.locator('.shell > .main').waitFor()
  assert.ok((await page.context().cookies(origin)).some(c=>c.name==='erp_session' && c.httpOnly))
  return page
}

async function seed(api, clerk) {
  const add = (path,data)=>api.call(path,'POST',data)
  const warehouse = (await api.call('/warehouses')).rows[0].id
  const other = (await add('/warehouses',{name:'第二测试仓'})).id
  const {account} = await add('/members',{...clerk,name:'主仓经手',role:'sales',see_cost:false,own_only:true,warehouses:[warehouse]})
  const {id:product} = await add('/products',{name:'同账咖啡杯',unit:'箱',buy_price:'4.64',trade_price:'11.52',
    opening:[{warehouse,qty:'80',price:'4.64'}]})
  const {id:customer} = await add('/parties',{name:'山前百货',kind:'customer'})
  const {id:supplier} = await add('/parties',{name:'河湾供货',kind:'supplier'})
  const fund = (await api.call('/funds')).rows[0].id
  const doc = (type,party,qty,price,extra={})=>add('/docs',{type,key:randomUUID(),party,warehouse,
    approve:true,lines:[{product,qty,price}],...extra})
  const sale = await doc('sale',customer,'5','11.52')
  await doc('sale_order',customer,'2','11.52',{approve:false})
  await doc('sale_return',customer,'1','11.52')
  await doc('purchase',supplier,'4','4.64')
  await doc('purchase_order',supplier,'3','4.64')
  await doc('purchase_return',supplier,'1','4.64')
  await doc('stock_in',null,'7','4.64',{reason:'opening'})
  await doc('stock_out',null,'2','4.64',{reason:'loss'})
  await doc('transfer',null,'3','4.64',{to_warehouse:other})
  await doc('count',null,'81','4.64',{lines:[{product,qty:'81',ago:0}]})
  await add('/cash',{key:randomUUID(),type:'receive',party:customer,funds:[{fund,amount:'8.20'}]})
  const money = n => Math.round(Number(n)*100)
  const check = async () => {
    const stocks = (await api.call('/products/'+product)).stocks
    const balance = async id => money((await api.call('/parties/'+id)).balance)
    const ledger = {main:Number(stocks.find(s=>s.warehouse===warehouse).qty),other:Number(stocks.find(s=>s.warehouse===other).qty),
      customer:await balance(customer),supplier:await balance(supplier),cash:(await api.call('/funds')).rows.reduce((n,s)=>n+money(s.balance),0),
      printed:(await api.call('/docs/'+sale.id)).printed}
    assert.deepEqual(ledger,{main:81,other:3,customer:3788,supplier:1392,cash:820,printed:0})
    return ledger
  }
  const limited = await fixture(clerk)
  try {
    assert.equal(limited.account,account)
    assert.deepEqual((await limited.call('/me')).company.warehouses,[warehouse])
    assert.deepEqual((await limited.call('/warehouses')).rows.map(w=>w.id),[warehouse])
    const stocks = (await limited.call('/stock')).rows
    assert.equal(Number(stocks[0].qty),81)
    assert.ok(!('cost' in stocks[0]) && !('value' in stocks[0]))
    assert.equal((await limited.call('/docs?type=sale')).rows.length,0)
    await assert.rejects(limited.call('/docs/'+sale.id),/403|404/)
  } finally { await limited.close() }
  return {sale,customer,check}
}

// Compare business text nodes and form values in page order. Exclude only extra device controls,
// the redundant mobile business heading, and visibly identified extra status labels.
async function sample(page, path, mobile, hybrid, tenant=company) {
  const selector = path.startsWith('/print/')?'.paper':'.shell > .main'
  await page.locator(selector).waitFor()
  await page.mouse.move(1,1)
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))))
  await page.waitForFunction(()=>!document.querySelector('.spin,.loading,.center-page'))
  return page.locator(selector).evaluate((root,opts)=>{
    const values = [], controls = [], extras = []
    const show = el=>el.getClientRects().length>0 && getComputedStyle(el).visibility!=='hidden'
    const clean = txt=>txt.replace(/\s+/g,'')
    for(const el of root.querySelectorAll('input,textarea,select')) {
      if(!show(el) || el.type==='hidden') continue
      if(opts.hybrid&&opts.mobile&&el.closest('.h-preview')){
        if(el.type!=='checkbox'||el.checked||el.disabled) throw Error('unexpected print preview default')
        continue
      }
      if(el.type==='password') throw Error('unexpected password input')
      controls.push([el.type,el.type==='checkbox'||el.type==='radio'?el.checked:el.value,el.disabled,
        el.options ? Array.from(el.options,opt=>[opt.value,opt.text,opt.disabled]) : null])
    }
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT)
    for(let node=walker.nextNode();node;node=walker.nextNode()){
      const el=node.parentElement
      if(!el||!show(el)||el.closest('option,script,style,textarea'))continue
      const text=clean(node.textContent)
      if(!text)continue
      if(!opts.hybrid && opts.path==='/retail' && el.closest('a[target="_blank"][href="/retail"]') && text==='独立窗口') {
        extras.push(text);continue
      }
      // 首页布局自定义只在电脑网页提供，harmony.md 已写明。
      if(!opts.hybrid && opts.path==='/' && el.closest('.page-head button') && text==='布局') {
        extras.push(text);continue
      }
      // 鸿蒙开单多一个系统相机入口；打印内容转图片分享只在网页提供。
      if(opts.hybrid && opts.path.endsWith('/new') && el.matches('button') && text==='拍照') { extras.push(text);continue }
      if(!opts.hybrid && text==='打印与分享' && el.closest('a,button')) { values.push('打印');extras.push('与分享');continue }
      if(opts.hybrid && el.closest('.h-view,.h-scan,.h-preview')){ extras.push(text); continue }
      if(opts.hybrid&&opts.mobile&&opts.path==='/products'&&text==='管理分类'&&el.matches('.cat-list .new')){
        extras.push(text);continue
      }
      if(opts.hybrid&&opts.mobile&&opts.path.startsWith('/doc/')&&el.closest('small')?.innerText.trim()==='毛利 34.40'){
        extras.push(text);continue
      }
      if(opts.hybrid&&opts.mobile&&opts.path==='/'&&el.closest('.h-identity')){
        if(text===opts.company)values.push(text)
        else extras.push('员工身份')
        continue
      }
      if(opts.hybrid&&opts.mobile&&opts.path==='/'&&text==='经营概览'){extras.push(text);continue}
      values.push(text)
    }
    return {text:values.join(''),controls,extras}
  },{path,mobile,hybrid,company:tenant})
}

export { sample, seed, controlPage, controlFiles, digest, sha, origin }

export async function checkParity(ui) {
  const files=await controlFiles(), owner=fresh(), clerk=fresh(), api=await fixture(owner,company)
  const report={control:Object.fromEntries(Array.from(files,([name,bytes])=>[name,sha(bytes)])),
    hybrid:sha(readFileSync(join(project,'entry/src/main/resources/rawfile/app.js'))),rows:[]}
  const differ=[]
  try {
    const {sale,customer,check}=await seed(api,clerk)
    report.before=await check()
    // 三个视图互不依赖，可用 ERP_PARITY_VIEW=0..2 分开并行；不设时全部跑。
    const all=[['owner',owner,390,844],['owner',owner,1366,900],['limited',clerk,375,812]], one=process.env.ERP_PARITY_VIEW
    const views=one?[all[Number(one)]]:all
    assert.ok(views[0],'Unknown parity view')
    for(const [role,user,width,height] of views){
      const mobile=width<600,errors=[]
      await ui.start(width,height)
      await ui.login(user)
      const web=await controlPage(ui.browser,{width,height},files,user,errors)
      try {
        const compare = async (path, action)=>{
          if(path!=='/') await Promise.all([action(),web.goto(origin+path)])
          await ui.settled()
          await web.locator('.shell > .main,.paper').first().waitFor()
          await web.waitForLoadState('networkidle')
          await ui.settled()
          const [a,b]=await Promise.all([sample(web,path,mobile,false),sample(ui.page,path,mobile,true)])
          const target=path.split('?')[0].replace(/\/\d+/g,'/:id')
          assert.deepEqual(errors,[])
          assert.deepEqual(a.extras,path==='/retail'?['独立窗口']:path==='/'?['布局']:/^\/(doc|party)\/\d+$/.test(path)?['与分享']:[])
          assert.equal(b.extras.includes('拍照'),path.endsWith('/new'))
          assert.ok(a.text.length>=2 && !/没有这个页面|服务器响应异常|暂时无法/.test(a.text))
          if(mobile&&path.endsWith('/new')){
            const preview=/^\/docs\/(sale|purchase)(_order|_return)?\/new$/.test(path)
            assert.equal(b.extras.includes('保存后打开打印预览'),preview)
          }
          if(path==='/stock') {
            assert.ok(a.text.includes('同账咖啡杯') && a.text.includes(role==='limited'?'81':'84'))
            if(role==='limited')assert.ok(!a.text.includes('4.64')&&!a.text.includes('库存金额'))
          }
          if(['/doc/:id','/print/doc/:id'].includes(target)) assert.ok(a.text.includes('57.60'))
          if(target==='/party/:id' || target==='/print/statement/:id') assert.ok(a.text.includes('37.88'))
          assert.ok(b.extras.every(x=>['保存后打开打印预览','扫码','卡片','表格','管理分类','毛利','34.40','员工身份','经营概览','拍照'].includes(x)))
          if(path==='/products'&&mobile) assert.equal(b.extras.includes('管理分类'),role==='owner')
          if(path.startsWith('/doc/')){
            assert.ok(b.text.includes('打印次数0次'))
            if(mobile)assert.ok(b.extras.join('').includes('毛利34.40'))
          }
          if(role==='limited'){
            for(const view of [a,b]) assert.ok(!view.text.includes('第二测试仓')&&!view.text.includes(sale.no))
          }
          if(a.text!==b.text) {
            let i=0
            while(i<Math.min(a.text.length,b.text.length)&&a.text[i]===b.text[i])i++
            const part=txt=>txt.slice(Math.max(0,i-7),i+25).replace(/\d{8,}/g,'#')
            console.log('DIFF',role,target,width,'at',i,part(a.text),'/',part(b.text))
            differ.push(role+' '+target+' '+width)
            return
          }
          assert.deepEqual(b.controls,a.controls,target+' form state')
          const sig = data=>digest([data.text,data.controls])
          assert.equal(sig(a),sig(b))
          report.rows.push({role,width,height,path:target,characters:a.text.length,fields:a.controls.length,
            extras:b.extras,browserOnly:a.extras,control:sig(a),hybrid:sig(b)})
          console.log('MATCH',role,width,target,a.text.length,a.controls.length)
        }
        const enter=async path=>{if(mobile) await ui.menu();await ui.link(path)}
        const paths=role==='owner'?['/',...routes.map(k=>'/docs/'+k),'/products','/stock','/parties/customer','/parties/supplier',
          '/cash','/funds','/reports/sales','/reports/purchases','/reports/profit','/reports/flow','/members','/settings','/logs',...business]:
          ['/','/products','/stock','/docs/sale','/parties/customer']
        for(const path of paths) {
          await compare(path,()=>enter(path))
          if(role==='owner'&&path.startsWith('/docs/')) {
            await compare(path+'/new',async()=>{
              await ui.link(path+'/new')
              await ui.page.locator('.add-line').waitFor()
              await web.locator('.add-line').waitFor()
            })
            if(await ui.page.evaluate(()=>document.activeElement.matches('input,textarea,[contenteditable]'))){
              await ui.event('back')
              await ui.page.locator('.add-line').waitFor()
              assert.equal(await ui.page.evaluate(()=>document.activeElement.matches('input,textarea,[contenteditable]')),false)
            }
            await ui.event('back')
            await ui.page.locator('.add-line').waitFor({state:'hidden'})
            await ui.page.locator('.main a[href="'+path+'/new"]').first().waitFor()
            await ui.settled()
          }
        }
        if(role==='owner'){
          await enter('/docs/sale')
          await compare('/doc/'+sale.id,()=>ui.link('/doc/'+sale.id))
          await compare('/print/doc/'+sale.id,()=>ui.link('/print/doc/'+sale.id))
          await ui.button('关闭').click()
          await ui.settled()
          await enter('/parties/customer')
          await compare('/party/'+customer,()=>ui.link('/party/'+customer))
          const link=ui.page.locator('a[href^="/print/statement/"]').first()
          const ref=await link.getAttribute('href')
          await compare(ref,()=>link.click())
        }
        assert.deepEqual(errors,[])
      }finally {
        await web.context().request.post(origin+'/api/logout',{headers:{'X-ERP':'1'},data:{}}).then(res=>assert.equal(res.status(),200))
        await web.close()
        await ui.lab.session.net.api('POST','/logout',ui.lab.session.token)
      }
    }
    assert.deepEqual(differ,[],'Pages must read the same as the Web')
    assert.equal(report.rows.length,views.reduce((n,[role])=>n+(role==='owner'?38+business.length:5),0))
    report.after=await check()
    assert.deepEqual(report.before,report.after)
    ui.mark(report.rows.length+' rendered comparisons against the unmodified Web bundle, equal controls, amounts and permissions')
  }finally{
    await api.close()
    writeFileSync(join(ui.path,'parity.json'),JSON.stringify(report,null,2)+'\n')
  }
}
