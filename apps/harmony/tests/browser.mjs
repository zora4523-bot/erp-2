// Playwright against the built IIFE and real ephemeral FastAPI/PostgreSQL over loopback.
// Actual Port/Session/Transport source. Only OS bindings and the connection to the test lab are replaced.
import { createRequire } from 'node:module'
import { createServer } from 'node:http'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {canonical, business} from './extra-routes.mjs'
import assert from 'node:assert/strict'
import { setTimeout as pause } from 'node:timers/promises'
import { once } from 'node:events'
import { memoryStore, runtime, project, read, response } from './runtime.mjs'
import { demo, sales, fixture, tenants, fromLab, fresh } from './fixture.mjs'
import { journeys } from './journeys.mjs'
import { workflows } from './workflows.mjs'
import { shopWithRoles, expected as grants, roles } from './roles.mjs'
import { chineseGlyphs } from './glyphs.mjs'
const { chromium } = createRequire(import.meta.url)('playwright')
const path = process.env.ERP_HARMONY_OUT || join(project,'.stage/results')
mkdirSync(path,{recursive:true})
const spec = JSON.parse(read('../../docs/static/openapi/app.json'))
// 页面操作还没走到的接口，由 integration.mjs 逐项联调。补上页面步骤后从这里删掉，不要往里加来绕过失败。
const pageGaps = [
  'GET /exchange-import/template','GET /export/purchases','GET /members/options','GET /reports/profit/sources','GET /wallet/{ref}',
  'POST /books/apply','POST /books/preview','POST /cash-items/{ref}/remove','POST /cash/{ref}/release','POST /cash/{ref}/settle',
  'POST /cash/{ref}/void','POST /content','POST /content/read','POST /content/{ref}/withdraw','POST /directory',
  'POST /exchange-import/preview','POST /funds/{ref}/remove','POST /print/boxes','POST /print/boxes/{ref}/disable',
  'POST /print/jobs/{ref}/repeat','POST /print/render','POST /qr/decide','POST /qr/info','POST /recognize','POST /salespeople',
  'POST /settings/preview','POST /stores','POST /variants','POST /wallet','POST /wallet/{ref}/void','PUT /directory/{ref}',
  'PUT /salespeople/{ref}','PUT /stores/{ref}','PUT /vouchers/{ref}',
]
const raw = join(project,'entry/src/main/resources/rawfile')
const mime = { html:'text/html; charset=utf-8', css:'text/css', js:'text/javascript', svg:'image/svg+xml' }
const server = createServer((req,res) => {
  const file = req.url === '/' ? 'index.html' : req.url.slice(1)
  if (!['index.html','icon.svg','app.css','app.js'].includes(file)) { res.writeHead(404); res.end(); return }
  res.setHeader('content-type',mime[file.split('.').at(-1)])
  res.end(readFileSync(join(raw,file)))
})
server.listen(0,'127.0.0.1')
await once(server,'listening')
const base = 'http://127.0.0.1:' + server.address().port
const result = { suite:'Hybrid Web + native logic, SDK test doubles and real lab API', passed:[], failures:[], routes:[], calls:[], sizes:[] }
const observed = new Set(), successful = new Set()
const timings = []
// This runner has a 15 s HTTP timeout. Keep a separate tally of waits over the original 7.2 s
// harness limit and let the request itself finish or reject. No change to production retry policy.
const transportBudget = 15_000
const mark = what => { console.log('PASS',what); result.passed.push(what) }
let browser, page, lab, errors, faults, bars, exchanges, expected, streams
async function shot(name) {
  if (!page || page.isClosed()) return
  await page.screenshot({path:join(path,'browser-' + name + '.png'),animations:'disabled',timeout:5000})
}
async function settled() {
  await page.waitForFunction(() => !document.querySelector('.spin,.loading,.center-page:not(.h-start)'))
  const until = performance.now() + transportBudget + 1_000
  while (performance.now() < until) {
    if (lab.port.sending === 0 && exchanges.active === 0) { await pause(70); if (!lab.port.sending && !exchanges.active) break }
    await pause(60)
  }
  assert.equal(exchanges.active,0,'All API calls should settle')
  assert.equal(lab.port.sending,0,'All bridge replies should settle')
  assert.deepEqual(errors,[])
  assert.equal(await page.locator('body').getByText(/Unexpected Application Error|请等待身份核对完成|请求无效|请求处理失败|服务器响应异常|没有这个页面/).count(),0)
  assert.equal(page.url(),base + '/')
  assert.equal(await page.evaluate(() => !!document.cookie || localStorage.length > 0),false)
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  assert.ok(overflow < 3,'Viewport overflow by ' + overflow)
}
const visible = text => page.getByText(text,{exact:true}).first().waitFor({state:'visible'})
const button = text => page.getByRole('button',{name:text,exact:true}).first()
const event = async (name) => {
  if (name !== 'back' && name !== 'resume') {
    for (let i = 0; i < 60 && !lab.state.bar.items?.includes(name); i++) await pause(50)
    assert.ok(lab.state.bar.items?.includes(name),'Missing native tab ' + name)
  }
  lab.port.event(name)
  await pause(100)
}
const link = async href => {
  const found = page.locator('a[href="' + href + '"]').first()
  await found.waitFor({state:'visible'})
  await found.click()
  await pause(80)
}
async function checkpoint(route, title) {
  if (title) await visible(title)
  await settled()
  if (!result.routes.includes(route)) result.routes.push(route)
  mark('route ' + route)
}
function decode(script) {
  const p = script.match(/^window\.erpReply\((\d+),(\d+),(\d+),(\d+),(true|false),'([A-Za-z0-9+/=]+)'\)$/)
  if (!p) return
  const [,id,epoch,status,part,last,data] = p
  const list = streams.get(id) || []
  assert.equal(+part,list.length)
  list.push(data)
  streams.set(id,list)
  if (last !== 'true') return
  const json = Buffer.from(list.join(''),'base64').toString()
  if (lab.session.token && json.includes(lab.session.token)) errors.push('Unexpected native token in web response')
  if (/"(?:secret|token)"\s*:/.test(json)) errors.push('Unexpected private field in web response')
  if (+status >= 400 && !expected.has(+status)) errors.push('unexpected reply ' + status + ' ' + JSON.parse(json).error + ' at epoch ' + epoch)
  streams.delete(id)
}
async function start(width=390,height=844, bootUpgrade=false, recovery=null) {
  if (lab) lab.port.close()
  if (page) await page.close()
  errors = []; faults = new Map(); bars = []; exchanges = {active:0}; expected = new Set(); streams = new Map()
  const local = exchanges
  const tab = await browser.newPage({viewport:{width,height}, locale:'zh-CN', timezoneId:'Asia/Shanghai'})
  page = tab
  result.sizes.push([width,height])
  tab.setDefaultTimeout(transportBudget+1_000)
  tab.on('pageerror',e => { if (tab === page) errors.push(e.message.slice(0,130)) })
  tab.on('request',r => { if (!r.url().startsWith(base + '/')) errors.push('unexpected external request') })
  lab = runtime(async (r,url) => {
    const k = r.method + ' ' + url.split('?')[0]
    const variant = canonical(k)
    observed.add(variant)
    const trigger = faults.get(k)
    if (trigger) return trigger(r,url)
    local.active++
    const began = performance.now()
    let status = 0
    try {
      const res = await fromLab(r,url)
      status = res.statusCode
      if (res.statusCode === 200) successful.add(variant)
      if (tab === page && res.statusCode >= 400 && !expected.has(res.statusCode)) errors.push(k + ' returned ' + res.statusCode)
      return res
    } finally {
      local.active--
      const ms = Math.round(performance.now()-began)
      timings.push({method:variant,ms,status})
      if (ms>7200 || !status) console.log('NETWORK',variant,status,ms,'ms')
    }
  }, {
    noBio: true, rdb: memoryStore().rdb, ...recovery,
    inject: async script => {
      if (tab !== page || tab.isClosed()) return
      try { decode(script); await tab.evaluate(script) } catch (e) { if (tab === page && !tab.isClosed()) errors.push(e.message.slice(0,150)) }
    }
  })
  const mobile = lab
  await tab.route('**/photo/**', async route => {
    const source = new URL(route.request().url())
    if (source.origin !== base) return route.abort()
    const response = mobile.port.resource('resource://rawfile' + source.pathname + source.search)
    await response.ready
    assert.ok(response.headers.some(h => h.headerKey === 'Cache-Control' && h.headerValue === 'no-store'))
    return route.fulfill({status:response.code, contentType:response.type || 'text/plain', body:Buffer.from(response.data),
      headers: {'cache-control':'no-store'}})
  })
  const notify = lab.port.toolbar
  lab.port.toolbar = value => { bars.push(Array.from(value.items)); notify(value) }
  await tab.exposeFunction('labFrame', message => { if (!mobile.port.deliver(message)) errors.push('frame rejected') })
  await tab.addInitScript(() => {
    window.ErpHost = {deliver: msg => { void window.labFrame(msg); return true }}
  })
  const late = recovery?.info instanceof Promise      // the reply is still on its way when the page opens
  if (typeof recovery?.info === 'function') {
    expected.add(500).add(502)      // the shell reports a page, a redirect or a body cut short as 502
    faults.set('GET /public/info', recovery.info)
  } else if (recovery?.info) faults.set('GET /public/info', async () => response(200,await recovery.info))
  if (bootUpgrade) {
    expected.add(426)
    faults.set('GET /open', () => response(426,{need:'3.0.0',error:'请更新'}))
  }
  await tab.goto(base)
  result.chinese ||= await chineseGlyphs(tab)
  if (bootUpgrade) await visible('请升级 ERP 2')
  else if ([...(recovery?.assets?.keys() || [])].some(k => k.startsWith('erp2/session/'))) { await visible('经营概览'); await settled() }
  else { await visible('登录'); if (!late) await settled() }
}
async function login(user=demo) {
  await page.locator('input[autocomplete="username"]').fill(user.phone)
  await page.locator('input[type=password]').fill(user.password)
  await button('登录').click()
  await page.locator('input[type=password]').waitFor({state:'hidden'})
  await settled()
}
const menu = async () => {
  await event('more')
  await page.locator('.more-grid a').first().waitFor()
  await settled()
}
async function navigate(path, title) {
  await menu()
  await link(path)
  await checkpoint(path,title)
  assert.equal(await page.evaluate(() => window.scrollY),0,'new screen starts at top: ' + path)
}
const kinds = ['sale','sale_order','sale_return','purchase','purchase_order','purchase_return','count','transfer','stock_in','stock_out']
async function mobileOwner() {
  await start()
  await shot('login')
  await button('关于与数据使用').click()
  await visible('开源组件')
  await page.locator('details summary').filter({hasText:'react-router '}).click()
  assert.ok((await page.locator('details[open] pre').innerText()).length > 300)
  await shot('about')
  await event('back')
  await page.locator('dialog[open]').waitFor({state:'hidden'})
  await login()
  await checkpoint('/','经营概览')
  await shot('home')
  const count = bars.length
  await menu()
  await checkpoint('/more','员工和权限')
  assert.ok(bars.slice(count).every(xs => xs.length > 0))
  mark('no empty intermediate bar on tab change')
  for (const kind of kinds) {
    await navigate('/docs/' + kind)
    await page.locator('.title-pick').waitFor()
    await link('/docs/' + kind + '/new')
    await page.locator('.add-line').waitFor()
    await checkpoint('/docs/' + kind + '/new')
    if (kind === 'sale') await shot('sale')
    await event('back')
    await page.locator('.title-pick').waitFor()
  }
  await navigate('/docs/sale')
  const salesLink = page.locator('.card-row[href^="/doc/"]').first()
  await salesLink.click()
  await checkpoint('/doc/:id','打印')
  await shot('details')
  await page.locator('a[href$="/edit"]').first().click()
  await page.locator('.add-line').waitFor()
  await checkpoint('/doc/:id/edit')
  await event('back')
  if (await button('放弃').isVisible()) await button('放弃').click()
  await page.locator('a[href^="/print/doc/"]').click()
  await checkpoint('/print/doc/:id','系统打印')
  await shot('print')
  await page.getByLabel('纸张').selectOption('r58')
  await visible('蓝牙小票')
  await button('关闭').click()
  await navigate('/parties/supplier')
  await navigate('/parties/customer')
  await page.locator('.card-row[href^="/party/"]').first().click()
  await checkpoint('/party/:id','Excel')
  await page.locator('a[href^="/print/statement/"]').first().click()
  await checkpoint('/print/statement/:id','系统打印')
  await button('关闭').click()
  await navigate('/products','新建商品')
  await button('扫码').click()
  await page.waitForFunction(() => Array.from(document.querySelectorAll('input')).some(i=>i.value==='6920000002055'))
  await settled()
  await shot('products')
  mark('product scan filter')
  await navigate('/stock','出入流水')
  await link('/stock/moves')
  await checkpoint('/stock/moves')
  for (const path of ['/cash','/funds','/reports/sales','/reports/purchases','/reports/profit','/reports/flow','/members','/settings','/logs']) {
    await navigate(path)
    if (['/cash','/reports/sales','/settings'].includes(path)) await shot(path.slice(1).replace('/','-'))
  }
  mark('menu targets open at top, including settings below the fold')
  await event('create')
  await visible('开什么单')
  await page.waitForFunction(() => !!document.querySelector('dialog[open]'))
  await settled()
  assert.equal(lab.state.bar.items.length,0)
  await event('back')
  await page.locator('dialog[open]').waitFor({state:'hidden'})
  await settled()
  await event('create')
  await link('/docs/count/new')
  await page.locator('.add-line').waitFor()
  // 没开快扫时，盘点每扫一次都要确认。
  await button('扫码').click()
  await button('确认加入').click()
  await page.locator('.m-line').waitFor()
  await button('扫码').click()
  await button('确认加入').click()
  await page.waitForFunction(()=>!document.querySelector('dialog[open]'))
  await settled()
  const qty = await page.locator('.m-line input').first().inputValue()
  assert.equal(qty,'2')
  await event('back')
  await visible('单据还没保存')
  await button('继续编辑').click()
  await settled()
  await shot('count-draft')
  let tries = 0, firstKey
  faults.set('POST /docs',async (r,url) => {
    const data = JSON.parse(r.body)
    tries++
    if (tries === 1) {
      firstKey = data.key
      const posted = await fromLab(r,url)
      if (posted.statusCode !== 200) errors.push('initial save ' + posted.statusCode)
      throw Error('lab dropped ACK')
    }
    if (firstKey !== data.key) errors.push('idempotency key changed')
    return fromLab(r,url)
  })
  await button('存草稿').click()
  await visible('打印')
  await settled()
  assert.equal(tries,2)
  assert.ok(firstKey.length >= 16)
  const docs = await lab.session.net.api('GET','/docs?type=count&size=25',lab.session.token,lab.session.company)
  const rows = JSON.parse(docs.payload).rows
  assert.equal(rows[0].status,'draft')
  assert.equal(rows[0].qty,'2')
  assert.equal(rows.filter(x => x.no === rows[0].no).length,1)
  mark('two scans, back guard and lost save reply with same-key recovery')
  await menu()
  await button('退出登录').click()
  await visible('登录')
  assert.equal(lab.session.token,'')
  assert.equal(lab.state.bar.items.length,0)
  await settled()
  mark('local logout clears viewport and tabs')
}
async function accounts() {
  await start()
  await login(sales)
  await menu()
  assert.equal(await page.locator('a[href="/members"],a[href="/reports/profit"],a[href="/funds"]').count(),0)
  expected.add(403)
  const denied = await lab.session.run({op:'api',method:'GET',path:'/reports/profit?since=2026-01-01&until=2026-01-31',body:''},lab.session.epoch)
  assert.equal(denied.status,403)
  await shot('sales-only')
  mark('sales menu and API refuse profit report')
  await start()
  const data = await tenants()
  await login(data.first)
  await checkpoint('/choose','进入哪家企业')
  await shot('choose')
  await page.locator('.invite input').first().fill(data.code)
  await button('加入').click()
  await visible('经营概览')
  await settled()
  assert.equal(lab.session.company,data.b)
  await menu()
  assert.equal(await page.locator('a[href="/members"]').count(),0)
  await button('鸿蒙一店').click()
  await visible('经营概览')
  await settled()
  assert.equal(lab.session.company,data.a)
  await menu()
  await visible('员工和权限')
  // 冻结企业在单独部署的运营后台里操作，鸿蒙包和进销存服务都不带这些接口。
  await button('鸿蒙二店').click()
  await visible('经营概览')
  await settled()
  assert.equal(lab.session.company,data.b)
  mark('invitation, join, company switch both ways')
}
async function desktop() {
  await start(1366,900)
  await login()
  await page.locator('.side').waitFor()
  await settled()
  await shot('desktop-home')
  await link('/reports/profit')
  await settled()
  await shot('desktop-profit')
  await link('/docs/sale')
  await link('/docs/sale/new')
  await page.locator('.add-line').waitFor()
  await settled()
  await shot('desktop-sale')
  assert.equal(lab.state.bar.items?.length ?? lab.state.bar.length,0)
  mark('tablet width navigation, profit and editor')
}
async function resilience() {
  await start(390,844,true)
  assert.equal(await button('退出登录').count(),0)
  assert.deepEqual(errors,[])
  assert.deepEqual(lab.state.urls,['GET /open'])
  await shot('upgrade-boot')
  await button('清除登录和待办提醒').click()
  await visible('已在本机退出登录')
  assert.equal(await button('清除登录和待办提醒').count(),0)
  assert.deepEqual(errors,[])
  await shot('upgrade-cold-clear')
  await start()
  await login()
  await navigate('/settings','开单规则')
  let updates = 0
  faults.set('PUT /settings',() => { updates++; return response(503,{error:'服务维护中'}) })
  expected.add(503)
  await page.locator('form.grid').getByRole('button',{name:'保存',exact:true}).click()
  await visible('提交结果待核对')
  await shot('uncertain')
  await button('知道了，先去核对').click()
  await page.locator('.h-offline').waitFor()
  await page.locator('.h-offline').click()
  await page.locator('.h-offline').waitFor({state:'hidden'})
  await settled()
  assert.equal(updates,1)
  mark('503 non-idempotent settings write prompts reconciliation without automatic replay')
  expected.add(426)
  faults.set('GET /me',() => response(426,{need:'3.0.0',error:'请更新'}))
  await event('resume')
  await visible('请升级 ERP 2')
  await button('退出登录').click()
  await visible('已在本机退出登录')
  assert.equal(await button('退出登录').count(),0)
  assert.equal(lab.session.token,'')
  assert.deepEqual(errors,[])
  await shot('upgrade-out')
  mark('426 on cold start and during session, local exit with visible feedback')
  await start()
  await login()
  expected.add(401)
  faults.set('GET /me',() => response(401,{error:'会话失效'}))
  await event('resume')
  await visible('登录')
  await settled()
  assert.equal(lab.session.token,'')
  assert.equal(lab.state.bar.items.length,0)
  assert.equal(await page.getByText('经营概览',{exact:true}).count(),0)
  mark('foreground 401 clears protected data, tabs and native session')
}
async function restart() {
  await start()
  await login()
  await menu()
  await button('保持登录').click()
  await visible('在这台设备保持登录？')
  await page.locator('dialog[open] .btn.main').last().click()
  await visible('取消保持登录')
  const oldCompany = lab.session.company
  const state = {assets:lab.state.assets,rdb:lab.state.rdb}
  assert.equal(state.assets.size,1)
  await start(390,844,false,state)
  assert.equal(lab.session.company,oldCompany)
  assert.equal(lab.state.urls.includes('POST /login'),false)
  assert.ok(lab.state.urls.indexOf('GET /me') < lab.state.urls.indexOf('GET /home'))
  await menu()
  await button('退出登录').click()
  await visible('登录')
  await settled()
  assert.equal(state.assets.size,0)
  await start(390,844,false,state)
  assert.equal(lab.session.token,'')
  mark('explicit protected session restore across restart, server identity rechecked and logout persists')
}
async function speed() {
  const acct = fresh()
  const shop = await fixture(acct,'页面测速店')
  let doc
  try {
    const warehouse = (await shop.call('/warehouses')).rows[0].id
    const party = (await shop.call('/parties?kind=customer')).rows[0].id
    const product = (await shop.call('/products','POST',{name:'测试物品',unit:'瓶',retail_price:'3',barcode:'6920000002055'})).id
    doc = await shop.call('/docs','POST',{type:'sale_order',key:crypto.randomUUID(),warehouse,party,approve:false,
      lines:Array.from({length:500},(_,i)=>({product,qty:'1',price:'3',note:'独立行'+i}))})
  } finally { await shop.close() }
  await start()
  await login(acct)
  await navigate('/docs/sale_order')
  await link('/doc/'+doc.id)
  await visible('打印')
  const t = performance.now()
  await page.locator('a[href$="/edit"]').first().click()
  await page.waitForFunction(()=>document.querySelectorAll('.m-line').length===500)
  const edit = Math.round(performance.now()-t)
  await settled()
  await shot('500-rows')
  const measure = async scan => page.evaluate(async scanning => {
    const read = () => Number(document.querySelector('.m-line .stepper input')?.value || 0)
    const values = []
    const frame = () => new Promise(resolve=>requestAnimationFrame(resolve))
    for (let i=0;i<20;i++) {
      const control = document.querySelector(scanning ? 'button.h-scan' : '.m-line button[aria-label="增加"]')
      const initial = read()
      const ts = performance.now()
      control.click()
      do {
        if (performance.now()-ts>5000) throw Error('UI response timeout')
        await frame()
      } while (read() !== initial+1)
      await frame()
      values.push(Math.round(performance.now()-ts))
      await new Promise(r=>setTimeout(r,70))
    }
    return values
  },scan)
  const inputs = await measure(false)
  assert.equal(await page.locator('.m-line .stepper input').first().inputValue(),'21')
  await start()
  await login(acct)
  await navigate('/docs/stock_in')
  await link('/docs/stock_in/new')
  await page.locator('button.h-scan').waitFor()
  const scans = await measure(true)
  await settled()
  assert.equal(await page.locator('.m-line .stepper input').first().inputValue(),'20')
  const stats = values => ({p95:[...values].sort((a,b)=>a-b)[18],ms:values})
  result.browserMetrics = {openEditorMs:edit,stepper500:stats(inputs),scanStockIn:stats(scans)}
  console.log('500-line edit load ms',edit,'stepper p95',stats(inputs).p95,'simulated scan p95',stats(scans).p95)
  mark('20 quantity edits over 500 sale order rows and 20 cumulative stock-in scans with SDK doubles')
}
async function printFlow() {
  const user = fresh()
  const operator = await fixture(user,'打印计次店')
  try {
    const warehouse = (await operator.call('/warehouses')).rows[0].id
    const party = (await operator.call('/parties?kind=customer')).rows[0].id
    const product = (await operator.call('/products','POST',{name:'测印商品',unit:'个',retail_price:'91.23'})).id
    const doc = await operator.call('/docs','POST',{type:'sale_order',key:crypto.randomUUID(),party,warehouse,approve:false,lines:[{product,qty:'1',price:'91.23',note:'分两次发货'}]})
    await start()
    await login(user)
    await navigate('/docs/sale_order')
    await link('/doc/'+doc.id)
    await visible('打印次数')
    await page.locator('a[href^="/print/doc/"]').first().click()
    await visible('已打印 0 次')
    await page.getByLabel('纸张').selectOption('r58')
    for (const template of ['simple','standard']) {
      await page.getByLabel('版式').selectOption(template)
      await page.locator('.paper.slip').getByText('分两次发货',{exact:true}).waitFor()
    }
    await page.getByText('打印价格',{exact:true}).click()
    await settled()
    const base = lab.session.printer.submit.bind(lab.session.printer)
    let slip
    lab.session.printer.submit = async (data,...ctx) => {
      const job = JSON.parse(data)
      if (job.mode === 'spp') slip = job.text
      return base(data,...ctx)
    }
    expected.add(403)
    await button('蓝牙小票').click()
    await visible('请允许蓝牙访问或使用系统打印')
    assert.ok(slip.includes('测印商品') && slip.includes('分两次发货') && !slip.includes('91.23') && slip.includes('-----'))
    await settled()
    lab.state.lastPrint = 'never'
    expected.add(499)
    await button('系统打印').click()
    await visible('停止等待')
    await event('back')
    await visible('停止等待')
    await button('停止等待').click()
    await visible('关闭')
    await settled()
    assert.equal((await operator.call('/docs/'+doc.id)).printed,0)
    lab.state.lastPrint = 'succeed'
    await button('系统打印').click()
    await visible('已打印 1 次')
    await settled()
    await button('关闭').click()
    await visible('打印次数')
    await visible('1 次')
    assert.equal((await operator.call('/docs/'+doc.id)).printed,1)
    await shot('printed-confirmed')
    mark('SPP denial omits hidden prices, interrupted print uncounted, confirmed SDK callback counted once')
  } finally { await operator.close() }
}
async function menus() {
  const {root,users} = await shopWithRoles()
  await root.close()
  result.menuByRole = {}
  for (const role of roles) {
    await start(375,812)
    await login(users[role])
    const tabs = Array.from(lab.state.bar.items)
    const {links,can} = grants(role)
    const create = ['sale','buy','stock'].some(k=>can(k+'.edit'))
    assert.deepEqual(tabs,['home','docs',create?'create':'products','stock','more'])
    await menu()
    const visible = await page.locator('.more-grid:not(.h-devices) a').evaluateAll(list=>list.map(x=>x.getAttribute('href')).sort())
    assert.deepEqual(visible,links,role+' allowed entries')
    result.menuByRole[role]={links:visible,tabs}
    await shot('menu-'+role)
    await button('退出登录').click()
    await page.locator('input[type=password]').waitFor({state:'visible'})
  }
  mark('all seven roles match allowed navigation and native tab sets')
}
/** 老板的每个菜单都打开一遍：不报错、不横向溢出，接口没有被拒绝。 */
async function everyMenu() {
  await start()
  await login()
  await menu()
  const links = await page.locator('.more-grid:not(.h-devices) a').evaluateAll(list=>list.map(x=>x.getAttribute('href')))
  assert.deepEqual([...links].sort(),[...grants('owner').links].sort())
  for (const target of links) {
    await navigate(target)
    const text = await page.locator('body').innerText()
    assert.ok(!/请求无效|没有这个页面|响应异常|出错/.test(text),target)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)<=0,target+' overflow')
    // 期初库存直接进开单页，没有底栏，先按系统返回。
    if (!lab.state.bar.items?.includes('more')) await event('back')
  }
  await shot('every-menu')
  mark('all ' + links.length + ' owner menu pages open without errors or sideways overflow')
}
async function main() {
  browser = await chromium.launch({
    ...(process.env.ERP_BROWSER ? {channel:process.env.ERP_BROWSER} : {}),headless:true,
  })
  const controls = {
    start, login, menu, event, visible, button, settled, navigate, shot, link, mark,
    get page() { return page }, get lab() { return lab }, get expected() { return expected },
    get faults() { return faults },
    get records() { return result.writes ??= [] },
  }
  const extra = [...workflows(controls),...journeys(controls)]
  const groups = [mobileOwner,accounts,desktop,resilience,restart,speed,printFlow,menus,everyMenu,...extra]
  if (process.argv[2] === 'thermal') groups.push(async function thermal() {
    const {checkTicket} = await import('./ticket_pixels.mjs')
    result.tickets = await checkTicket({browser,start,login,navigate,link,settled,button,visible,mark,path,
      get page(){return page},get lab(){return lab},get expected(){return expected}})
  })
  if (process.argv[2] === 'proofs') groups.push(async function proofs() {
    const {printProof} = await import('./print_preflight.mjs')
    result.prints = await printProof({start,login,navigate,link,settled,button,visible,mark,path,
      get page(){return page}})
  })
  if (process.argv[2] === 'serverAck') groups.push(async function serverAck() {
    const {checkWeakLink} = await import('./weak_read.mjs')
    result.ack = await checkWeakLink({start,login,navigate,link,settled,shot,event,button,visible,mark,
      get page(){return page},get expected(){return expected}},true)
  })
  if (process.argv[2] === 'weak') groups.push(async function weak() {
    const {checkWeakLink} = await import('./weak_read.mjs')
    result.weak = await checkWeakLink({start,login,navigate,link,settled,shot,event,button,visible,mark,
      get page(){return page},get faults(){return faults},get expected(){return expected}})
  })
  if (process.argv[2] === 'layouts') groups.push(async function layouts() {
    const {checkLayouts} = await import('./layouts.mjs')
    await checkLayouts({start,login,menu,link,settled,mark,path,shot,
      get page(){return page},get lab(){return lab}})
  })
  if (process.argv[2] === 'staff') groups.push(async function staff() {
    const {compareStaff} = await import('./staff.mjs')
    await compareStaff({browser,start,login,menu,link,settled,mark,path,
      get page(){return page},get lab(){return lab}})
  })
  if (process.argv[2] === 'parity') groups.push(async function parity() {
    const {checkParity} = await import('./parity.mjs')
    await checkParity({browser, start, login, menu, event, link, button, settled, mark, path,
      get page(){ return page },get lab(){ return lab }})
  })
  assert.ok(!process.argv[2] || groups.some(t => t.name === process.argv[2]),'Unknown test group')
  for (const group of groups) {
    if (process.argv[2] && process.argv[2] !== group.name) continue
    try { await group() }
    catch (err) {
      result.failures.push(group.name)
      console.error('FAIL',group.name,err.message.slice(0,420),errors?.slice(-4),lab?.state.urls.slice(-5))
      console.error(err.stack.split('\n').find(v => /workflows\.mjs:|browser\.mjs:|parity\.mjs:|staff\.mjs:|layouts\.mjs:|weak_read\.mjs:|print_preflight\.mjs:|journeys\.mjs:/.test(v)))
      await shot('failed-' + group.name).catch(() => {})
    }
  }
  if (!process.argv[2] && !result.failures.length) {
    const routes = read('../web/src/main.tsx').matchAll(/<Route (?:index|path="(\/[^"]*)")/g)
    const unique = new Set([...Array.from(routes,m=>m[1] ?? '/'),...business])
    for (const route of unique) {
      const re = new RegExp('^' + route.replace(/:\w+/g,'[^/]+') + '$')
      assert.ok(result.routes.some(r => re.test(r)), 'Unvisited page: ' + route)
    }
    result.routeTemplates = [...unique]
    mark('all ' + unique.size + ' upstream route templates')
  }
  result.calls = Array.from(observed).sort()
  result.successful = Array.from(successful).sort()
  for (const key of result.calls) {
    const [method,url] = key.split(' ')
    assert.ok(spec.paths['/api' + url]?.[method.toLowerCase()],key)
  }
  if (!process.argv[2] && !result.failures.length) {
    const routes = Array.from(read('entry/src/main/ets/core/Routes.ets').matchAll(/^  '([A-Z]+ \/[^']*)': '([^']*)'/gm))
      .filter(m=>!m[2].startsWith('internal|')).map(m=>m[1])
    const gaps = routes.filter(k=>!result.successful.includes(k)).sort()
    result.notReachedByPages = gaps
    assert.ok(routes.length > 180 && result.successful.every(k=>spec.paths['/api'+k.split(' ')[1]]))
    assert.deepEqual(gaps,pageGaps,'Endpoints reached by pages changed')
    mark('received HTTP 200 on ' + (routes.length-gaps.length) + ' of ' + routes.length + ' app endpoints through the pages')
  }
  if (process.argv[2] === 'parity') console.log('Parity API variants:',result.calls.length)
  else console.log('Checked paths:',result.routes.length,'API variants:',result.calls.length)
  if (result.failures.length) process.exitCode = 1
}
try { await main() }
finally {
  if(timings.length) {
    const ordered=timings.map(r=>r.ms).sort((a,b)=>a-b)
    result.httpTiming={count:ordered.length,p50:ordered[Math.ceil(.50*ordered.length)-1],
      p95:ordered[Math.ceil(.95*ordered.length)-1],maximum:ordered.at(-1),
      over7200:timings.filter(row=>row.ms>7200),withoutResponse:timings.filter(row=>!row.status).length}
    console.log('Loopback HTTP excluding programmed interruptions, count/p50/p95/max (ms)/no response',
      result.httpTiming.count,result.httpTiming.p50,result.httpTiming.p95,result.httpTiming.maximum,result.httpTiming.withoutResponse)
  }
  writeFileSync(join(path,'browser' + (process.argv[2] || '') + '.json'),JSON.stringify(result,null,2) + '\n')
  lab?.port.close()
  await browser?.close()
  server.close()
}
