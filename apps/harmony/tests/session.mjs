import test from 'node:test'
import assert from 'node:assert/strict'
import { setTimeout as wait } from 'node:timers/promises'
import { memoryStore, runtime, req, sys, response, parse, native, loadModules, read } from './runtime.mjs'

const principal = (id = 20, role = 'owner') => ({
  account: { id: 7, vendor: false },
  company: id ? { id, warehouses: null, member: { role, perms: [role + '.view'], see_cost: role === 'owner', own_only: false } } : null,
})
const grant = () => crypto.randomUUID().replaceAll('-','') + crypto.randomUUID().slice(-11)
function app(handle, settings) {
  const token = grant()
  const lab = runtime(async (r,path,cfg) => {
    if (path === '/open') return response(200,{harmony:1})
    if (['/login','/signup','/login/device'].includes(path)) return response(200,{token,ok:true})
    const actual = await handle?.(path,r,cfg)
    if (actual) return actual
    return response(200,path === '/me' ? principal() : {ok:true})
  },settings)
  return {...lab,token}
}
async function login(lab) {
  const { run } = lab
  assert.equal((await run(sys('hello'))).status,200)
  const auth = await run(req('/login','POST',{}))
  assert.equal(auth.status,200)
  assert.deepEqual(parse(auth),{})
  assert.equal(auth.next,1)
  assert.equal((await run(req('/me'))).status,200)
}
const defer = () => Promise.withResolvers()
const change = req('/choose','POST',{company:30})
const post = path => req(path,'POST',{})

test('Boot, mobile version and release restrictions reject unready requests', async () => {
  const old = runtime(async () => response(200,{signup:true}))
  assert.equal((await old.run(post('/login'))).status,412)
  assert.equal((await old.run(sys('hello'))).status,412)
  assert.equal((await old.run(post('/login'))).status,412)
  for (const profile of [{DEBUG:false},{BUNDLE_NAME:'com.erp2.production'}]) {
    const wrong = runtime(() => response(200,{}),{profile})
    assert.equal((await wrong.run(sys('hello'))).status,400)
    assert.equal(wrong.state.urls.length,0)
  }
  const needs = runtime(async () => response(426,{need:'2.0.0'}))
  assert.equal((await needs.run(sys('hello'))).status,426)
})
test('A compilation-only bundle cannot contact a network even outside the build tool', async () => {
  for (const [id,origin,status] of [
    ['com.erp2.harmony.integration.verify','https://erp.example.org',400],
    ['com.erp2.harmony.integration.verify','https://erp.company.org',400],
    ['com.erp2.mobile','https://erp.example.org',400],
    ['com.erp2.mobile','https://erp.company.org',200],
  ]) {
    const lab = runtime(() => response(200,{harmony:1}), {
      profile:{DEBUG:false, BUNDLE_NAME:id},target:{LAB:false,LAB_ORIGIN:'',ORIGIN:origin,APP_ID:id}
    })
    assert.equal(lab.load(native+'core/Transport').configured(),status === 200)
    if (status !== 200) assert.equal((await lab.run(sys('hello'))).status,status)
    assert.equal(lab.state.urls.length,0)
    lab.port.close()
  }
})
test('Support phone and agreement details work before login and never carry the session', async () => {
  const seen = []
  const lab = app((path,r) => {
    if (path !== '/public/info') return
    seen.push(r.headers)
    return response(200,{terms:'https://www.example.com/terms'})
  },{voice:true})
  const { run } = lab, info = req('/public/info')
  assert.equal((await run(info)).status,412)
  assert.equal((await run(sys('hello'))).status,200)
  assert.equal(parse(await run(info)).terms,'https://www.example.com/terms')
  assert.equal((await run(sys('dial','400-800-1234'))).status,200)
  assert.equal(lab.state.dial,'4008001234')
  for (const denied of [req('/home'),sys('scan'),sys('recall',{kind:'pos',value:''})]) assert.equal((await run(denied)).status,401)
  await login(lab)
  assert.equal((await run(info)).status,200)
  assert.equal(seen.length,2)
  for (const headers of seen) assert.ok(!headers.authorization && !headers['x-erp-company'],JSON.stringify(Object.keys(headers)))
  lab.port.close()
})
test('Bearer never crosses page boundary, business data has expected enterprise, accounts do not', async () => {
  const seen = []
  const lab = app((path,r,cfg) => { seen.push({path,headers:r.headers,cfg}) })
  await login(lab)
  const { run, session, token, state } = lab
  assert.equal((await run(req('/home'))).status,200)
  assert.equal((await run(req('/vendor/companies'))).status,400)
  assert.equal((await run(req('/login/device','POST',{}))).status,400)
  assert.equal((await run(req('/devices','POST',{}))).status,400)
  assert.equal((await run(req('/docs/17/act','POST',{do:'printed'}))).status,400)
  assert.equal(seen.length,2)
  assert.equal(seen[0].headers['x-erp-company'],undefined)
  assert.equal(seen[0].headers['x-erp-book'],undefined)
  assert.equal(seen[1].headers['x-erp-company'],'20')
  assert.equal(seen[1].headers['x-erp-book'],'0')
  assert.equal(seen[1].headers['x-erp-platform'],'harmony')
  assert.equal(seen[1].headers.authorization === 'Bearer ' + token,true)
  assert.equal(seen[1].cfg.requestConfiguration.transfer.autoRedirect,false)
  assert.equal((await run(post('/logout'))).status,200)
  assert.equal(session.token,'')
  assert.equal(session.company,0)
  assert.equal((await run(req('/home'))).status,401)
  assert.equal(state.urls.filter(v => v.includes('printed')).length,0)
})
for (const ordering of ['before','after']) test('Old GET scope conflict ' + ordering + ' choose cannot own the transition', async () => {
  const get = defer(), choose = defer()
  const lab = app(path => path === '/choose' ? choose.promise : path === '/home' ? get.promise : undefined)
  await login(lab)
  const before = lab.session.epoch
  const a = lab.run(req('/home')), b = lab.run(change)
  const release = () => get.resolve(response(409,{code:'scope',error:'old company'}))
  if (ordering === 'before') { release(); assert.equal((await a).next,-1) }
  choose.resolve(response(200,{ok:true}))
  const selected = await b
  if (ordering === 'after') { release(); assert.equal((await a).next,-1) }
  assert.equal(selected.next,before + 1)
  assert.equal(selected.status,200)
  assert.equal(lab.session.token === lab.token,true)
  assert.equal(lab.session.epoch,before + 1)
  assert.equal((await lab.run(req('/home'),before)).status,400)
  assert.equal((await lab.run(req('/home'))).status,409)
  assert.equal(lab.session.token === lab.token,true)
  assert.equal(lab.session.epoch,before + 1)
})
test('Write and switch lock, uncertain switch requires fresh login, duplicate login is denied', async () => {
  const save = defer()
  const lab = app(path => {
    if (path === '/docs') return save.promise
    if (path === '/choose') throw Error('connection terminated')
  })
  await login(lab)
  const a = lab.run(post('/docs'))
  assert.equal((await lab.run(change)).status,429)
  assert.equal((await lab.run(post('/cash'))).status,429)
  save.resolve(response(200,{id:13}))
  assert.equal((await a).status,200)
  assert.equal((await lab.run(post('/login'))).status,409)
  assert.equal((await lab.run(change)).status,409)
  assert.equal(lab.session.epoch,2)
  assert.equal(lab.session.token,'')
})
test('Permission downgrade or blocked company invalidates the old view and clears writes', async () => {
  let who = principal()
  const lab = app(path => path === '/me' ? response(200,who) : undefined)
  await login(lab)
  for (const next of [principal(20,'sales'),{...principal(0),blocked:'paused'}]) {
    who = next
    const change = await lab.run(req('/me'))
    assert.equal(change.status,409)
    assert.equal(change.next,lab.session.epoch)
    assert.equal(lab.session.company,0)
    assert.equal((await lab.run(req('/me'))).status,200)
  }
  assert.equal((await lab.run(req('/docs'))).status,409)
  assert.equal((await lab.run(change)).status,200)
})
test('Short and absent responses, redirect, malformed JSON and oversized requests fail closed', async () => {
  const lab = app()
  const { Data } = lab.load(native + 'core/Transport')
  for (const [status,type,expected] of [[200,'text/html',502],[302,'application/json',502],[204,'',204],[200,'application/json',502],[0,'',0]]) {
    assert.equal(new Data(status,new ArrayBuffer(1),type).json().status,expected)
  }
  await login(lab)
  const before = lab.state.urls.length
  const huge = await lab.run(req('/cash','POST',{note:'文'.repeat(710000)}))
  assert.equal(huge.status,413)
  assert.equal(lab.state.urls.length,before)
})
test('All 25 workbook paths project list-only filters to the OpenAPI fields', async () => {
  const { permitted } = loadModules()(native + 'core/Policy')
  const workbookFields = JSON.parse(read('.stage/src/workbooks.ts').split(' = ')[1])
  const outgoing = []
  const { download } = loadModules({
    '@tanstack/react-query': { QueryClient: class {} },
    'web/workbooks': { workbookFields },
    'web/host': { send: async (...args) => { outgoing.push(args); return {status:200} }, signal() {} },
  }, { document: { querySelectorAll: () => ({ length: 0, item: () => null }) } })('web/api')
  assert.equal(Object.keys(workbookFields).length,25)
  for (const [key,fields] of Object.entries(workbookFields)) {
    const filters = Object.fromEntries([...fields,'party_name','size','page','sort','hot','active','product'].map(k => [k,'清茶 + 3']))
    await download(key.replace('{ref}','7'),filters)
    const [op,method,path,body] = outgoing.at(-1)
    assert.equal(permitted(req(path,method,body,op)),true,key)
    assert.deepEqual([...new URLSearchParams(path.split('?')[1]).keys()],fields)
  }
  await assert.rejects(download('/export/other',{}),/工作簿/)
})

test('Operator endpoints and page packages are absent, even for an operator account', async () => {
  const lab=app(p=>p==='/me'?response(200,{...principal(),account:{id:11,vendor:true}}):undefined,{chooseFile:true})
  await login(lab)
  for (const r of [req('/vendor/companies'),req('/vendor/overview'),req('/vendor/config'),req('/ops/me'),
    post('/ops/login'),post('/print/claim'),post('/print/ack'),post('/qr/start'),post('/qr/poll'),
    req('/vendor/bundles','POST','','import'),req('/vendor/bundles?note=qa1','POST','','uploadBundle')]) {
    assert.equal((await lab.run(r)).status,400,r.path)
  }
  assert.equal(lab.state.filters,undefined)
  assert.equal(lab.state.urls.some(k=>/ \/(?:vendor|ops)/.test(k)),false)
  lab.port.close()
})

test('Every business request names the ledger on screen and an archived ledger drops the old view', async () => {
  for (const code of ['book_changed','context_changed']) {
    let generation=3
    const seen=[]
    const lab=app((path,r)=>{
      seen.push([path,r.headers['x-erp-book']])
      if (path==='/me') { const who=principal(); who.company.generation=generation; return response(200,who) }
      if (path==='/docs' && r.headers['x-erp-book']!==String(generation)) return response(409,{code,error:'账套已切换'})
    })
    await login(lab)
    const {run,session}=lab, scope=session.scope
    await run(post('/docs',{key:'0123456789abcdef'}))
    assert.deepEqual(seen.at(-1),['/docs','3'])
    assert.equal(seen.find(x=>x[0]==='/me')[1],undefined)
    const draft=JSON.stringify({key:'abc',head:{},lines:[{}]})
    assert.equal((await run(sys('remember',JSON.stringify({kind:'opening',value:draft})))).status,200)
    generation=4
    const before=session.epoch
    const stopped=await run(post('/docs',{key:'0123456789abcdef'}))
    assert.equal(stopped.status,409)
    assert.equal(stopped.next,before+1)
    assert.equal(session.token===lab.token,true)
    assert.equal(session.company,0)
    assert.equal(session.net.book,'')
    assert.equal((await run(post('/docs',{key:'0123456789abcdef'}))).status,409)
    assert.equal((await run(req('/me'))).status,200)
    assert.notEqual(session.scope,scope)
    assert.equal((await run(sys('recall',JSON.stringify({kind:'opening',value:''})))).payload,'""')
    await run(post('/docs',{key:'0123456789abcdef'}))
    assert.deepEqual(seen.at(-1),['/docs','4'])
    lab.port.close()
  }
})

test('Switching identity while reading a workbook cancels the pending import before transfer', async ()=>{
  const started=defer(),resume=defer()
  const lab=app(undefined,
    {chooseFile:true,input:new Uint8Array([80,75,3,4,99]),onRead:async ()=>{started.resolve();await resume.promise}})
  await login(lab)
  const pending=lab.run(req('/exchange-import/preview?party=4&warehouse=2&remaining=10','POST','','import'))
  await Promise.race([started.promise,pending])
  assert.deepEqual(lab.state.filters,['.xlsx'])
  assert.equal((await lab.run(post('/logout'))).status,200)
  resume.resolve()
  assert.equal((await pending).status,409)
  assert.equal(lab.state.closed,true)
  assert.equal(lab.state.urls.some(k=>k.includes('-import/')),false)
  lab.port.close()
})

test('Export blocks keep callback bytes, validate only the true length and handle arbitrary boundaries',async()=>{
  const lab=app()
  const {Download}=lab.load(native+'core/Transport')
  const file=new Download(), limit=256*1024
  const source=Uint8Array.from({length:limit*2+7},(_,i)=>i%251)
  let n=0
  for(const size of [0,1,2,limit-4,limit+7,1]){
    const bytes=source.slice(n,n+size)
    file.append(bytes.buffer)
    bytes.fill(0)
    n+=size
  }
  assert.equal(file.size,source.length)
  assert.equal(file.blocks.length,3)
  for(const b of file.blocks)assert.equal(b.byteLength,limit)
  assert.deepEqual(Buffer.from(file.read(0,5)),Buffer.from(source.slice(0,5)))
  assert.deepEqual(Buffer.from(file.read(limit-1)),Buffer.from(source.slice(limit-1,limit)))
  assert.equal(file.read(limit),file.blocks[1])
  assert.equal(file.read(limit*2).byteLength,7)
  assert.equal(file.read(source.length).byteLength,0)
  assert.deepEqual(Buffer.from(file.errorBody()),Buffer.from(source))
  lab.port.close()
})
test('Exact 24 MiB, one byte over, fragmented signature, no progress and server error body',async()=>{
  const max=24*1024*1024
  const mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
  let data=new Uint8Array(max+1)
  for(let i=0;i<data.length;i+=4093)data[i]=i%251
  data.set([80,75,3,4])
  data[max-1]=192
  let body=response(200,data.subarray(0,max),mime)
  const lab=app(p=>p==='/products/template'?body:undefined,{chooseFile:true,maxWrite:256*1024})
  await login(lab)
  const run=()=>lab.run(req('/products/template','GET','','save'))
  assert.equal((await run()).status,200)
  assert.equal(lab.state.writes.length,96)
  for(const [i,part] of lab.state.writes.entries())
    assert.equal(part.compare(data.subarray(i*262144,(i+1)*262144)),0)
  lab.state.writes=[];lab.state.synced=false
  body=response(200,data,mime)
  assert.equal((await run()).status,413)
  assert.equal(lab.state.writes.length,0)
  body=response(200,data.slice(0,4),mime)
  assert.equal((await run()).status,415)
  lab.state.chunkSize=1
  body=response(200,data.slice(0,15),mime)
  lab.state.maxWrite=0
  assert.equal((await run()).status,502)
  assert.equal(lab.state.synced,false)
  assert.equal(lab.state.closed,true)
  lab.state.writes=[];lab.state.maxWrite=3
  assert.equal((await run()).status,200)
  assert.deepEqual(Buffer.concat(lab.state.writes),Buffer.from(data.slice(0,15)))
  lab.state.chunkSize=8191;lab.state.writes=[]
  const error={error:'导出失败',detail:'行'.repeat(91500)}
  body=response(403,error)
  const failed=await run()
  assert.equal(failed.status,403)
  assert.deepEqual(parse(failed),error)
  assert.equal(lab.state.writes.length,0)
  lab.port.close()
})
test('A local camera error cannot be mistaken for an uncertain server write',async()=>{
  const lab=app()
  await login(lab)
  const before=lab.state.urls.length
  const result=await lab.run(req('/files','POST','camera','photo'))
  assert.equal(result.status,422)
  assert.equal(lab.state.urls.length,before)
  lab.port.close()
})

test('File timeouts, length limits, picker cancellation and partial writes', async () => {
  const data = new Uint8Array(300000)
  data.set([80,75,3,4])
  const limits = []
  const lab = app((path,r) => {
    if (path.includes('template') || path.includes('import')) {
      limits.push(r.configuration.transfer.timeout)
      if (r.method === 'GET') return response(200,data,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
      return response(200,{count:20})
    }
  })
  await login(lab)
  const get = req('/products/template','GET','','save'), send = req('/products/import','POST','','import')
  assert.equal((await lab.run(get)).status,499)
  assert.equal(lab.state.writes.length,0)
  lab.state.chooseFile = true
  assert.equal((await lab.run(get)).status,200)
  assert.deepEqual(Buffer.concat(lab.state.writes),Buffer.from(data))
  assert.equal(lab.state.synced,true)
  lab.state.input = data
  assert.equal((await lab.run(send)).status,200)
  assert.equal(limits.length,3)
  for (const v of limits) assert.ok(v.inactivityMs >= 60000 && v.transferMs <= 120000)
  lab.state.input = new Uint8Array(8 * 1024 * 1024 + 1)
  assert.equal((await lab.run(send)).status,413)
  lab.state.input = new Uint8Array(150)
  assert.equal((await lab.run(send)).status,415)
})
test('Biometric enrollment, cancellation rollback, vault challenge cleanup and device sign in', async () => {
  let ref = 12
  const lab = app(path => path === '/devices' ? response(200,{id:ref++,secret:grant()}) : undefined)
  await login(lab)
  const {run,state,load} = lab
  const vault = load(native + 'device/Vault')
  const enrolled = await run(sys('biometric','true'))
  assert.equal(enrolled.status,200)
  assert.equal(enrolled.payload,'{}')
  assert.equal(state.released,true)
  assert.equal(await vault.label(vault.KEY),'7:12')
  state.rejectBio = true
  assert.equal((await run(sys('biometric','true'))).status,499)
  assert.equal(await vault.label(vault.KEY),'7:12')
  assert.equal(await vault.label(vault.TEMP_KEY),'')
  assert.ok(state.urls.includes('DELETE /devices/13'))
  await run(post('/logout'))
  assert.equal((await run(sys('quickLogin'))).status,499)
  state.rejectBio = false
  const quick = await run(sys('quickLogin'))
  assert.equal(quick.status,200)
  assert.equal(quick.payload,'{}')
  await run(req('/me'))
  assert.equal((await run(sys('biometric','false'))).status,200)
  assert.equal(await vault.label(vault.KEY),'')
})
test('WorkScheduler permission, job status, increase-only anonymous notice and revocation', async () => {
  let count = 2, blocked = false
  const seen = []
  const lab = app((path,r) => {
    if (path === '/home/reminders') {
      seen.push(r.headers.authorization?.split(' ')[0])
      return blocked ? response(401,{}) : response(200,{scope:'7:20',counts:{docs:count}})
    }
    if (path === '/reminders') return response(200,{token:grant()})
  })
  const {run, state, load, session} = lab
  const {checkReminders} = load(native + 'device/Reminders')
  const enabled = async () => parse(await run(sys('options'))).reminders
  const beat = () => checkReminders(session.net,() => true)
  await login(lab)
  assert.equal((await run(sys('reminders','true'))).status,403)
  assert.equal(await enabled(),false)
  state.permission = true
  const yes = await run(sys('reminders','true'))
  assert.equal(yes.status,200)
  assert.equal(yes.payload,'{}')
  assert.equal(state.tasks[0].isPersisted,true)
  assert.equal(await enabled(),true)
  const job = state.tasks.pop()
  assert.equal(await enabled(),false)
  state.tasks.push(job)
  await beat()
  assert.equal(state.notifications.length,0)
  count++
  await beat()
  assert.equal(state.notifications.length,1)
  assert.equal(state.notifications[0].text,'有新的待办事项，请登录后查看')
  assert.equal(state.note.notificationSlotType,2)
  assert.equal(state.note.wantAgent.actionType,0)
  assert.equal(state.note.wantAgent.actionFlags[0],1)
  assert.deepEqual(seen,['Bearer','Reminder','Reminder'])
  blocked = true
  await beat()
  assert.equal(state.tasks.length,0)
  assert.equal(state.assets.size,0)
  assert.equal(state.notifications.length,0)
})
test('A lost bearer leaves a restricted grant only until next sign in', async () => {
  const handle = path => path === '/home/reminders' ? response(200,{scope:'7:20',counts:{}}) :
    path === '/reminders' ? response(200,{token:grant()}) : undefined
  const original = app(handle,{permission:true})
  await login(original)
  assert.equal((await original.run(sys('reminders','true'))).status,200)
  original.port.close()
  const restored = app(handle,{assets:original.state.assets})
  await login(restored)
  const calls = restored.state.urls
  assert.ok(calls.indexOf('DELETE /reminders') > 0 && calls.indexOf('DELETE /reminders') < calls.indexOf('POST /login'))
  assert.equal(restored.state.assets.size,0)
})
test('Dial and barcode validation', async () => {
  const lab = app()
  await login(lab)
  const dial = sys('dial','(0571) 8888-0000转123')
  assert.equal((await lab.run(dial)).status,400)
  lab.state.voice = true
  assert.equal((await lab.run(dial)).status,200)
  assert.equal(lab.state.dial,'057188880000')
  assert.equal(parse(await lab.run(sys('scan'))),lab.state.barcode)
  lab.state.barcode = '\n123'
  assert.equal((await lab.run(sys('scan'))).status,400)
})
test('System print only counts confirmed success, abandoned watch never counts later', async () => {
  let printed = 0
  const lab = app((path,r) => {
    if (path.endsWith('/act') && JSON.parse(r.body).do === 'printed') printed++
  })
  await login(lab)
  const run = () => lab.run(sys('print',JSON.stringify({ref:35,mode:'system',text:'',paper:'a4'})))
  for (const state of ['fail','block','cancel']) {
    lab.state.lastPrint = state
    assert.equal((await run()).status,499)
    assert.equal(lab.state.printListeners.size,0)
  }
  assert.equal(printed,0)
  lab.state.lastPrint = 'succeed'
  assert.equal((await run()).status,200)
  assert.equal(printed,1)
  lab.state.lastPrint = 'never'
  const open = run()
  await wait(10)
  const late = lab.state.printListeners.get('succeed')
  assert.equal((await lab.run(sys('stopPrint'))).status,200)
  assert.equal((await open).status,499)
  late()
  assert.equal(lab.state.printListeners.size,0)
  assert.equal(printed,1)
})
test('Encrypted journal contract, isolated restore after process kill, expiry, explicit erasure', async () => {
  const {db,rdb,settings} = memoryStore()
  const original = app(null,{rdb})
  await login(original)
  const item = JSON.stringify({key:grant(),head:{warehouse:1},lines:[{product:1,qty:'2'}]})
  const put = (value,kind = 'sale') => sys('remember',JSON.stringify({kind,value}))
  const get = sys('recall',JSON.stringify({kind:'sale',value:''}))
  assert.equal((await original.run(put(item))).status,200)
  assert.equal((await original.run(put('content','../docs'))).status,400)
  original.port.close()
  const other = app(path => path === '/me' ? response(200,principal(21)) : undefined,{rdb})
  await login(other)
  assert.equal(parse(await other.run(get)),'')
  const same = app(null,{rdb})
  await login(same)
  assert.equal(parse(await same.run(get)),item)
  db.exec('UPDATE recent SET touched=1')
  assert.equal(parse(await same.run(get)),'')
  await same.run(put(item))
  await same.run(change)
  await wait(5)
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,0)
  assert.ok(settings.every(v => v.encrypt && v.securityLevel === 3))
  db.close()
})

test('Password changes clear only the enrolled account on a shared device', async () => {
  let account = 7
  const lab = app(path => {
    if (path === '/devices') return response(200,{id:32,secret:grant()})
    if (path === '/me') return response(200,{...principal(),account:{id:account,vendor:false}})
  })
  await login(lab)
  const vault = lab.load(native + 'device/Vault')
  assert.equal((await lab.run(sys('biometric','true'))).status,200)
  for (const [id,key] of [[9,'7:32'],[7,'']]) {
    await lab.run(post('/logout'))
    account = id
    await lab.run(post('/login'))
    await lab.run(req('/me'))
    assert.equal((await lab.run(post('/password'))).status,200)
    assert.equal(await vault.label(vault.KEY),key)
  }
})
test('Bluetooth denial and empty paired list fail before delivery or print count', async () => {
  const lab = app()
  await login(lab)
  const call = sys('print',{ref:3,mode:'spp',paper:'r58',text:'测试'})
  const denied = await lab.run(call)
  assert.equal(denied.status,403)
  assert.match(parse(denied).error,/蓝牙访问/)
  lab.state.bluetooth = true
  const empty = await lab.run(call)
  assert.equal(empty.status,400)
  assert.match(parse(empty).error,/配对/)
  assert.doesNotMatch(parse(empty).error,/出纸/)
  assert.ok(!lab.state.urls.some(url=>url.endsWith('/act')))
})

test('Retention requires explicit consent, passcode, matching account/company, encrypted marker and live identity', async () => {
  for (const end of ['logout','mismatch','change','password','expire','rejected','eraseFailed','toggle']) {
    const {db,rdb} = memoryStore()
    const original = app(null,{rdb,noPasscode:true})
    await login(original)
    const {state,run,token} = original
    assert.equal(state.assets.size,0)
    assert.equal((await run(sys('retain',true))).status,507)
    assert.equal(state.assets.size,0)
    state.noPasscode = false
    assert.equal((await run(sys('retain',true))).status,200)
    const v = [...state.assets.values()][0]
    assert.equal(v.get('REQUIRE_PASSWORD_SET'),true)
    assert.equal(v.get('ACCESSIBILITY'),1)
    assert.equal(parse(await run(sys('options'))).retain,true)
    assert.ok(!JSON.stringify(db.prepare('SELECT * FROM recent').all()).includes(token))
    original.port.close()
    await wait(2)
    if (end === 'expire') db.exec('UPDATE recent SET touched=1')
    const restored = app(path => {
      if (path === '/me' && end === 'mismatch') return response(200,principal(25))
      if (path === '/me' && end === 'rejected') return response(401,{})
    },{assets:state.assets,rdb})
    const hello = await restored.run(sys('hello'))
    assert.equal(hello.status,200)
    assert.equal(hello.payload.includes(token),false)
    if (end === 'expire') {
      assert.equal(restored.session.token,'')
      assert.equal(parse(await restored.run(req('/me'))),null)
    } else {
      assert.equal(restored.session.token,token)
      assert.equal((await restored.run(req('/home'))).status,409)
      assert.equal((await restored.run(change)).status,409)
      const me = await restored.run(req('/me'))
      assert.equal(me.status,end === 'rejected' ? 401 : end === 'mismatch' ? 409 : 200)
      if (end === 'eraseFailed') restored.state.cannotErase = true
      if (['logout','eraseFailed'].includes(end)) await restored.run(post('/logout'))
      if (end === 'toggle') await restored.run(sys('retain',false))
      if (end === 'password') await restored.run(post('/password'))
      if (end === 'change') await restored.run(change)
    }
    if (end !== 'eraseFailed') assert.equal(state.assets.size,0,end)
    restored.port.close()
    await wait(2)
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='restore'").get().n,0,end)
    const after = app(null,{assets:state.assets,rdb})
    await after.run(sys('hello'))
    assert.equal(after.session.token,'',end)
    after.port.close()
    await wait(2)
    db.close()
  }
})

test('Lab, production and bundle mismatch are not interchangeable', () => {
  const id = 'com.erp2.mobile'
  const target = { LAB:false, ORIGIN:'https://erp.company.org', APP_ID:id, LAB_ORIGIN:'' }
  const check = (next={},profile={}) => runtime(null,{target:{...target,...next},profile:{DEBUG:false,BUNDLE_NAME:id,...profile}}).load(native+'core/Transport').configured()
  assert.equal(check(),true)
  assert.equal(check({LAB:true}),false)
  assert.equal(check({LAB_ORIGIN:'http://127.0.0.1:18084'}),false)
  assert.equal(check({ORIGIN:'http://erp.company.org'}),false)
  assert.equal(check({ORIGIN:'https://erp.company.org/api'}),false)
  assert.equal(check({}, {BUNDLE_NAME:'com.erp2.harmony.integration.lab'}),false)
  assert.equal(check({}, {DEBUG:true}),false)
})

test('Paired SPP uses the selected printer, bounded raster strips and explicit confirmation', async () => {
  for (const [paper, stride] of [['r58',48],['r80',72]]) {
    const devices = Array.from({length:7},(_,i) => 'test-device-'+i)
    const lab = app(undefined,{paired:devices,bluetooth:true,choices:[5,1],confirm:true})
    await login(lab)
    const run = () => lab.run(sys('print',{ref:4,mode:'spp',paper,text:'合计 ¥44.70\n商品\x1b@'+'米'.repeat(27)}))
    const {state} = lab
    const count = () => state.urls.filter(u => u === 'POST /docs/4/act').length
    assert.equal((await run()).status,200)
    assert.equal(state.chosen,devices[6])
    assert.equal(state.connection.secure,true)
    assert.equal(state.menus[0].length,6)
    assert.equal(state.menus[1].length,2)
    assert.ok(state.lines.length >= 3 && state.lines.every(t => t.length*22 <= stride*8-4 && !t.includes('\x1b')))
    for (const data of state.strips.slice(0,-1)) {
      assert.equal(data.length,8+stride*32)
      assert.deepEqual([...data.slice(0,9)],[29,118,48,0,stride,0,32,0,128])
    }
    assert.deepEqual(Array.from(state.strips.at(-1)),[10,10,10])
    assert.equal(state.sppClosed,1)
    assert.equal(count(),1)
    state.confirm = false
    assert.equal((await run()).status,499)
    assert.equal(state.sppClosed,2)
    state.confirm = true
    state.writeError = true
    assert.equal((await run()).status,499)
    assert.equal(state.sppClosed,3)
    state.refuseSpp = true
    assert.equal((await run()).status,499)
    assert.equal(state.sppClosed,3)
    assert.equal(count(),1)
  }
})
test('Stopping a stalled ticket disconnects and a late write cannot be counted in the next job', async () => {
  const pending = defer()
  const lab = app(undefined,{paired:['printer'],bluetooth:true,confirm:true,sppPending:pending.promise})
  await login(lab)
  const run = () => lab.run(sys('print',{ref:4,mode:'spp',paper:'r80',text:'回归测试'}))
  const old = run()
  await wait(10)
  assert.equal(lab.state.strips.length,1)
  await lab.run(sys('stopPrint'))
  assert.equal((await old).status,499)
  assert.equal(lab.state.sppClosed,1)
  delete lab.state.sppPending
  assert.equal((await run()).status,200)
  pending.resolve()
  await wait(10)
  assert.equal(lab.state.sppClosed,2)
  assert.equal(lab.state.strips.length,3)
  assert.equal(lab.state.urls.filter(u => u.endsWith('/act')).length,1)
})
test('Image interception keeps MIME, limit, trust and tenant in the original request scope', async () => {
  const delayed = defer()
  const lab = app(path => {
    if (path === '/files/1') return response(200,new Uint8Array([1,2]),'image/webp')
    if (path === '/files/2') return response(200,new Uint8Array([4]),'text/html')
    if (path === '/files/3') return response(200,new Uint8Array(2*1024*1024+1),'image/png')
    if (path === '/files/4') return delayed.promise
  })
  await login(lab)
  const source = ref => lab.port.resource('resource://rawfile/photo/1/'+ref)
  const good = source(1)
  await good.ready
  assert.equal(good.code,200)
  assert.deepEqual([...new Uint8Array(good.data)],[1,2])
  assert.equal(good.type,'image/webp')
  for (const id of [2,3]) {
    const bad = source(id)
    await bad.ready
    assert.equal(bad.code,403)
    assert.equal(bad.data,'')
  }
  const stale = source(4)
  await lab.run(change)
  delayed.resolve(response(200,new Uint8Array([7]),'image/jpeg'))
  await stale.ready
  assert.equal(stale.code,403)
  assert.equal(stale.data,'')
  assert.equal(source(1).code,403)
})
test('Photo selection bounds image size and releases descriptors and maps on all paths', async () => {
  const lab = app()
  const {state} = lab
  await login(lab)
  const pick = () => lab.run(req('/files','POST','album','photo'))
  assert.equal((await pick()).status,499)
  state.photo = [83]
  state.imageSize = {width:50000,height:20000}
  assert.equal((await pick()).status,422)
  assert.ok(state.closed && state.sourceReleased)
  assert.equal(state.packerReleased,undefined)
  state.imageSize = {width:850,height:1700}
  state.orientation = '7'
  state.photo = new Uint8Array(2097153)
  assert.equal((await pick()).status,413)
  assert.equal(state.scaled.width,450)
  assert.equal(state.scaled.height,900)
  assert.deepEqual(state.flipped,[true,false])
  assert.equal(state.angle,90)
  assert.ok(state.packerReleased && state.mapReleased)
  assert.equal(state.urls.includes('POST /files'),false)
})

test('An attachment upload keeps the record kind chosen by the form', async () => {
  const sent=[]
  const lab=app((path,r)=>{ if (r.url.includes('/files')) { sent.push([path,r.method,r.headers['x-erp-book']]); return response(200,{id:5}) } })
  await login(lab)
  lab.state.photo=new Uint8Array([255,216,255])
  lab.state.imageSize={width:20,height:20}
  for (const path of ['/files?purpose=sale','/files']) {
    assert.equal((await lab.run(req(path,'POST','album','photo'))).status,200)
    assert.deepEqual(sent.pop(),[path,'POST','0'])
  }
  lab.port.close()
})

test('Logout reports partial erasure and retries a retained ASSET after the consent row is gone', async () => {
  const {db,rdb} = memoryStore()
  const lab = app(null,{rdb})
  await login(lab)
  assert.equal((await lab.run(sys('retain',true))).status,200)
  lab.state.cannotErase = true
  const partial = await lab.run(post('/logout'))
  assert.equal(partial.status,507)
  assert.equal(lab.session.token,'')
  assert.equal(partial.next,2)
  assert.equal(lab.state.assets.size,1)
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='restore'").get().n,0)
  lab.state.cannotErase = false
  assert.equal((await lab.run(post('/logout'))).status,200)
  assert.equal(lab.state.assets.size,0)
  lab.port.close()
  await wait(2)
  db.close()
})
test('Confirmed print plus changed company preserves scope conflict, resets epoch and erases consent', async () => {
  const lab = app(path=>path.endsWith('/act') ? response(409,{code:'scope'}) : undefined)
  await login(lab)
  assert.equal((await lab.run(sys('retain',true))).status,200)
  lab.state.lastPrint = 'succeed'
  const printed = await lab.run(sys('print',{ref:35,mode:'system',text:'',paper:'a4'}))
  assert.equal(printed.status,409)
  assert.equal(parse(printed).code,'scope')
  assert.match(parse(printed).error,/已打印/)
  assert.equal(printed.next,2)
  assert.equal(lab.session.token,'')
  assert.equal(lab.session.company,0)
  assert.equal(lab.state.assets.size,0)
})
const allowReminder = path => path === '/home/reminders' ? response(200,{scope:'7:20',counts:{docs:0}}) :
  path === '/reminders' ? response(200,{token:grant()}) : undefined
test('Cold upgrade can revoke a prior retained session and reminder without unlocking ERP routes', async () => {
  const {db,rdb} = memoryStore()
  const original = app(allowReminder,{rdb,permission:true})
  await login(original)
  assert.equal((await original.run(sys('retain',true))).status,200)
  assert.equal((await original.run(sys('reminders',true))).status,200)
  const value = JSON.stringify({key:grant(),head:{warehouse:1},lines:[{product:1,qty:'2'}]})
  assert.equal((await original.run(sys('remember',{kind:'sale',value}))).status,200)
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='sale'").get().n,1)
  original.port.close()
  await wait(2)
  const {assets,tasks} = original.state
  const cold = runtime((r,path) => path === '/open' ? response(426,{need:'2.0.0'}) : response(200,{}),{assets,tasks,rdb})
  assert.equal((await cold.run(sys('hello'))).status,426)
  assert.equal(cold.session.token,'')
  assert.equal(assets.size,3)
  assert.equal((await cold.run(req('/me'))).status,412)
  assert.equal((await cold.run(post('/logout'))).status,200)
  assert.equal(assets.size,0)
  assert.deepEqual(cold.state.tasks,[])
  assert.deepEqual(cold.state.urls,['GET /open','POST /logout','DELETE /reminders'])
  assert.equal((await cold.run(post('/login'))).status,412)
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,0)
  cold.port.close()
  await wait(2)
  db.close()
})
test('Logout during an export invalidates the picker and awaits journal deletion', async () => {
  const download = defer()
  const {db,rdb} = memoryStore()
  const lab = app(path => path === '/products/template' ? download.promise : undefined,{rdb})
  await login(lab)
  const value = JSON.stringify({key:grant(),head:{warehouse:1},lines:[{product:1,qty:'2'}]})
  assert.equal((await lab.run(sys('remember',{kind:'sale',value}))).status,200)
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,1)
  const out = lab.run(req('/products/template','GET','','save'))
  assert.equal((await lab.run(post('/logout'))).status,200)
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,0)
  download.resolve(response(200,{}))
  assert.equal((await out).status,409)
  lab.port.close()
  await wait(2)
  db.close()
})
test('Denied background access or foreground role change revokes the read-only grant', async () => {
  for (const code of [402,403,409,426,'role']) {
    let block = false
    const lab = app(path => {
      if (block && path === '/home/reminders') return response(code,{})
      if (block && path === '/me') return response(200,principal(20,'sales'))
      return allowReminder(path)
    },{permission:true})
    await login(lab)
    assert.equal((await lab.run(sys('reminders',true))).status,200)
    block = true
    if (code === 'role') assert.equal((await lab.run(req('/me'))).status,409)
    else await lab.load(native+'device/Reminders').checkReminders(lab.session.net,()=>true)
    assert.equal(lab.state.urls.at(-1),'DELETE /reminders')
    assert.equal(lab.state.assets.size,0)
    assert.equal(lab.state.tasks.length,0)
  }
})

test('Cancel while document verification is pending never reports a stale page or submits a job', async () => {
  const reply = defer()
  const lab = app(path => path === '/docs/35' ? reply.promise : undefined)
  await login(lab)
  const run = lab.run(sys('print',{ref:35,mode:'system',text:'',paper:'a4'}))
  assert.equal((await lab.run(sys('stopPrint'))).status,200)
  reply.resolve(response(200,{id:35}))
  const result = await run
  assert.equal(result.status,499)
  assert.match(parse(result).error,/未提交打印任务/)
  assert.equal(lab.state.printListeners.size,0)
  assert.ok(!lab.state.urls.some(url=>url.endsWith('/act')))
  assert.equal(lab.session.epoch,1)
})

test('An explicit logout retries failed erasure of the previous scope even after the identity is gone', async () => {
  const {db,rdb} = memoryStore()
  const lab = app(null,{rdb})
  await login(lab)
  const value = JSON.stringify({key:grant(),head:{warehouse:1},lines:[{product:1,qty:'2'}]})
  assert.equal((await lab.run(sys('remember',{kind:'sale',value}))).status,200)
  db.exec("CREATE TRIGGER block_erase BEFORE DELETE ON recent WHEN OLD.kind='sale' BEGIN SELECT RAISE(FAIL,'unavailable'); END;")
  assert.equal((await lab.run(post('/logout'))).status,507)
  assert.equal(lab.session.token,'')
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,1)
  db.exec('DROP TRIGGER block_erase')
  assert.equal((await lab.run(post('/logout'))).status,200)
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM recent').get().n,0)
  lab.port.close()
  await wait(2)
  db.close()
})

test('Cold erasure retries only the confirmed source/account/company, retaining paper and unrelated scopes', async () => {
  const {db,rdb} = memoryStore()
  const original = app(null,{rdb})
  await login(original)
  assert.equal((await original.run(sys('retain',true))).status,200)
  const body = JSON.stringify({key:grant(),head:{warehouse:1},lines:[{product:1,qty:'2'}]})
  assert.equal((await original.run(sys('remember',{kind:'sale',value:body}))).status,200)
  const scope = db.prepare("SELECT scope FROM recent WHERE kind='sale'").get().scope
  assert.match(scope,/\|7:false:20:/)
  const insert = db.prepare("INSERT INTO recent VALUES (?,?,?,?)")
  const keep = [scope.replace('|7:', '|17:'),scope.replace(':20:',':200:'),'other'+scope]
  for (const entry of [...keep,scope.replace(':false:',':true:'),scope+'-old']) insert.run(entry,'sale',body,Date.now())
  insert.run(scope,'paper','a4',Date.now())
  original.port.close()
  await wait(2)
  const { assets } = original.state
  const cold = runtime((r,path) => path === '/open' ? response(426,{need:'2.0.0'}) : response(200,{}),{assets,rdb})
  assert.equal((await cold.run(sys('hello'))).status,426)
  db.exec("CREATE TRIGGER block_erase BEFORE DELETE ON recent WHEN OLD.kind='sale' BEGIN SELECT RAISE(FAIL,'unavailable'); END;")
  assert.equal((await cold.run(post('/logout'))).status,507)
  assert.equal(assets.size,0)
  db.exec('DROP TRIGGER block_erase')
  assert.equal((await cold.run(post('/logout'))).status,200)
  assert.deepEqual(db.prepare("SELECT scope FROM recent WHERE kind='sale'").all().map(x=>x.scope).sort(),keep.sort())
  assert.equal(db.prepare("SELECT value FROM recent WHERE kind='paper'").get().value,'a4')
  cold.port.close()
  await wait(2)
  db.close()
})
test('Logout invalidates at once, waits for a delayed reply, and never retries', async () => {
  const request = defer()
  const lab = app(path => path === '/logout' ? request.promise : undefined)
  await login(lab)
  let done = false
  const exiting = lab.run(post('/logout')).then(msg => { done = true; return msg })
  await wait(40)
  assert.equal(lab.session.token,'')
  assert.equal(done,false)
  request.resolve(response(200,{}))
  assert.equal((await exiting).status,200)
  lab.port.close()
  assert.equal(lab.state.urls.filter(s => s === 'POST /logout').length,1)
})
test('Unresponsive logout does not hold the local session or wait for the transport timeout', { timeout:5000 }, async () => {
  const request = defer()
  const lab = app(path => path === '/logout' ? request.promise : undefined)
  await login(lab)
  const started = performance.now()
  const exiting = lab.run(post('/logout'))
  try {
    assert.equal((await exiting).status,200)
    const elapsed = performance.now() - started
    assert.ok(elapsed >= 1850 && elapsed < 4200, String(elapsed))
    assert.equal(lab.session.token,'')
    assert.equal(lab.state.urls.filter(s => s === 'POST /logout').length,1)
  } finally {
    request.resolve(response(200,{}))
    lab.port.close()
  }
})
test('Turning reminders off preserves the server upgrade floor', async () => {
  const lab = app(path => path === '/reminders' ? response(426,{code:'upgrade',need:'2.0.0'}) : undefined)
  await login(lab)
  const answer = await lab.run(sys('reminders',false))
  assert.equal(answer.status,426)
  assert.equal(parse(answer).need,'2.0.0')
  lab.port.close()
})

test('POS terminal settings are durable only for the authenticated employee and active enterprise', async () => {
  const {db,rdb,settings}=memoryStore()
  const lab=app(null,{rdb})
  await login(lab)
  const scope={server:'packaged',companyId:20,accountId:7}
  const config={v:1,title:'二号收银台',scope,defaultFundId:12,promptPrint:true,autoFocusScan:true}
  const save=value=>lab.run(sys('remember',{kind:'pos',value}))
  const expected=JSON.stringify(config)
  for(const value of [{...config,autoPrint:true},{...config,autoPrint:false},config]) {
    assert.equal((await save(JSON.stringify(value))).status,200)
    assert.equal(parse(await lab.run(sys('recall',{kind:'pos',value:''}))),JSON.stringify(value))
  }
  const bad=[{v:2},{title:'x'.repeat(41)},{title:'x\n'},{scope:{...scope,accountId:8}},
    {scope:{...scope,companyId:21}},{scope:{...scope,other:1}},{other:1},
    {defaultFundId:-1},{defaultFundId:'2'},{autoFocusScan:0},{promptPrint:'true'},{autoPrint:'true'},{autoPrint:null}]
  for(const item of bad) assert.equal((await save(JSON.stringify({...config,...item}))).status,400)
  for(const value of ['[','null','x'.repeat(2049)]) assert.equal((await save(value)).status,400)
  assert.equal((await lab.run(post('/logout'))).status,200)
  for(const [account,id,role,want] of [[7,21,'owner',''],[8,20,'owner',''],[7,20,'sales',expected],[7,20,'owner',expected]]){
    const again=app(path=>path==='/me'?response(200,{...principal(id,role),account:{id:account,vendor:false}}):undefined,{rdb})
    await login(again)
    assert.equal(parse(await again.run(sys('recall',{kind:'pos',value:''}))),want)
    if(want&&role==='owner')assert.equal((await again.run(sys('remember',{kind:'pos',value:''}))).status,200)
    await again.run(post('/logout'))
    again.port.close()
  }
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM recent WHERE kind='pos'").get().n,0)
  assert.ok(settings.every(setting=>setting.encrypt&&setting.securityLevel===3))
  lab.port.close()
})

test('Vendor terminal and old scoped settings survive role edits without crossing tenant, operator, environment or kind',async()=>{
  const {db,rdb}=memoryStore()
  const make=vendor=>app(path=>{
    if(path!=='/me')return
    const who=principal(20,vendor?'owner':'sales')
    who.company.warehouses=vendor?null:[12,15]
    who.company.generation=vendor?1:9
    who.account.vendor=vendor
    return response(200,who)
  },{rdb})
  const read=sys('recall',{kind:'pos',value:''})
  const config=title=>JSON.stringify({v:1,title,scope:{accountId:7,companyId:20,server:'packaged'},
    defaultFundId:null,promptPrint:false,autoFocusScan:true})
  const origin='http://127.0.0.1:18084|'
  const lab=make(true)
  await login(lab)
  assert.equal(parse(await lab.run(read)),'')
  const put=db.prepare('INSERT INTO recent(scope,kind,value,touched) VALUES(?,?,?,?)')
  const count=()=>db.prepare("SELECT count(*) AS n FROM recent WHERE kind='pos'").get().n
  const others=[origin+'7:false:200:admin',origin+'77:true:20:owner','https://elsewhere.invalid|7:false:20:admin']
  for(const key of others) put.run(key,'pos',config('别处'),90)
  put.run(origin+'7:false:20:sales','pos',config('旧'),50)
  put.run(origin+'7:true:20:admin','pos',config('近'),51)
  put.run(origin+'7:true:20:admin','paper','r80',51)
  assert.equal(parse(await lab.run(read)),config('近'))
  assert.equal(count(),4)
  assert.equal(db.prepare("SELECT value FROM recent WHERE kind='paper'").get().value,'r80')
  assert.equal((await lab.run(sys('remember',{kind:'pos',value:config('厂商企业')}))).status,200)
  assert.equal(parse(await lab.run(read)),config('厂商企业'))
  await lab.run(post('/logout'))
  lab.port.close()
  put.run(origin+'7:false:20:sales','pos',config('被中断的迁移'),52)
  const staff=make(false)
  await login(staff)
  assert.equal(parse(await staff.run(read)),config('厂商企业'))
  assert.equal(count(),4)
  assert.equal((await staff.run(sys('remember',{kind:'pos',value:''}))).status,200)
  assert.equal(parse(await staff.run(read)),'')
  assert.deepEqual(db.prepare("SELECT scope FROM recent WHERE kind='pos'").all().map(r=>r.scope).sort(),others.sort())
  staff.port.close()
})

test('Filtered ticket and redemption exports receive long transfer limits, ordinary reads stay short',async()=>{
  const observed=[]
  const lab=app((p,r,cfg)=>{
    if(p==='/me')return
    const transfer=(r.configuration??cfg.requestConfiguration).transfer
    const time=transfer.timeout
    observed.push([p,transfer.autoRedirect,time.connectMs,time.inactivityMs,time.transferMs])
    if(p.includes('/export?'))return response(200,Uint8Array.from([80,75,3,4,9]),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    return response(200,{rows:[]})
  },{chooseFile:true})
  await login(lab)
  const urls=['/retail/export','/exchanges/export'].map(p=>p+'?since=2026-01-01&until=2026-02-01')
  for(const p of urls)assert.equal((await lab.run(req(p,'GET','','save'))).status,200,p)
  assert.equal((await lab.run(req('/retail/tickets'))).status,200)
  assert.deepEqual(observed,[...urls.map(p=>[p,false,6000,60000,90000]),['/retail/tickets',false,6000,12000,25000]])
  lab.port.close()
})
