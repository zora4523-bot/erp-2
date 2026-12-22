import test from 'node:test'
import assert from 'node:assert/strict'
import { setTimeout as wait } from 'node:timers/promises'
import { loadModules, runtime, native, entry, read, req, sys, response } from './runtime.mjs'

const load = loadModules()
const { permitted, Receiver, scopePath, BLOCK, LIMIT } = load(native + 'core/Policy')
const { validJob, strip } = load(native + 'core/Ticket')
const { ROUTES } = load(native + 'core/Routes')
const frame = (id, data, rest = {}) => ({ id, v: 1, epoch: 0, part: 0, last: true, data, ...rest })

test('OpenAPI methods, exact query allowlists and channel boundaries', () => {
  const schema = JSON.parse(read('../../docs/static/openapi/app.json'))
  const keys = []
  for (const [url, methods] of Object.entries(schema.paths)) for (const [verb, action] of Object.entries(methods)) {
    const path = url.slice(4), method = verb.toUpperCase(), key = method + ' ' + path
    keys.push(key)
    assert.ok(Object.hasOwn(ROUTES,key), key)
    const [op, query] = ROUTES[key].split('|')
    const parameters = (action.parameters ?? []).filter(p => p.in === 'query').map(p => p.name)
    assert.equal(query, parameters.join(','), key)
    const full = path.replace(/\{\w+\}/g, '17') + (query ? '?' + parameters.map(p => p + (p === 'purpose' && op === 'photo' ? '=sale' : '=1')).join('&') : '')
    const body = op === 'photo' ? 'album' : key.endsWith('/act') ? {do:'approve'} :
      op === 'api' && ['POST','PUT'].includes(method) ? {} : ''
    assert.equal(permitted(req(full,method,body,op)), !['internal','image'].includes(op), key)
    if (op !== 'api') assert.equal(permitted(req(full,method,body)), false, key)
    assert.equal(permitted(req(full + (query ? '&' : '?') + 'extra=1', method,body,op)),false,key)
  }
  assert.deepEqual(Object.keys(ROUTES).sort(),keys.sort())
  assert.equal(ROUTES['POST /login/device'],'internal|')
  assert.equal(ROUTES['POST /devices'],'internal|')
  assert.equal(ROUTES['GET /home/reminders'],'internal|')
  assert.equal(ROUTES['DELETE /reminders'],'internal|')
})
test('Path, field, frame and operation restrictions', () => {
  for (const path of [
    'https://example.invalid', '//docs', '/docs/0', '/docs/../me', '/docs/%2f', '/docs?x=1',
    '/docs?q=abc&q=abc', '/products?code=a#b', '/docs?q=%ZZ', '/docs?q=a?b','/api/me','/me?=1'
  ]) assert.equal(permitted(req(path)), false, path)
  for (const r of [
    req('/cash','POST','[]'), req('/print/labels','PUT','{}'), req('/docs/9/act','POST',{do:'printed'}), req('/docs/9/act','POST',{do:'approve',more:2}),
    req('/docs','GET','{}'), req('/docs','POST','{'.repeat(LIMIT + 1)), req('/files','POST','path','photo'), req('/files?purpose=../1','POST','album','photo'),
    sys('dial','*1#'), sys('dial','ab123'), sys('scan','no'), sys('print','x'.repeat(65537)), sys('camera'),
    {...req('/me'), token:'extra'}, req('/members/00','PUT',{}), req('/products/template','GET','','api'),
  ]) assert.equal(permitted(r), false, r.path)
  assert.equal(permitted(req('/products?q=%E8%8C%B6+12%25&size=30')),true)
  assert.equal(permitted(req('/salespeople/-4045','PUT',{})),true)
  for (const path of ['/salespeople/-0','/salespeople/--1','/docs/-7']) assert.equal(permitted(req(path,path[1]==='d'?'GET':'PUT',path[1]==='d'?undefined:{})),false,path)
  assert.equal(permitted(sys('dial','+86 0571-88888888')),true)
  for (const ref of ['','../1','1?q=2','0']) assert.equal(scopePath(2,'resource://rawfile/photo/2/' + ref),'')
  assert.equal(scopePath(2,'resource://rawfile/photo/1/9'),'')
  assert.equal(scopePath(2,'resource://rawfile/photo/2/9'),'/files/9')
})
test('Receiver rejects stale, duplicate, unordered and oversized messages', () => {
  const rx = new Receiver()
  assert.equal(rx.read(frame(1,'ab',{last:false}),0,0),undefined)
  assert.equal(rx.read(frame(1,'cd',{part:1}),0,1),'abcd')
  assert.throws(() => rx.read(frame(1,'a'),0,1))
  assert.throws(() => rx.read(frame(2,'x'.repeat(BLOCK + 1)),0,1))
  assert.throws(() => rx.read(frame(2,'y',{v:2}),0,1))
  assert.throws(() => rx.read(frame(2,'stale'),1,1))
  assert.throws(() => rx.read(frame(2,'a',{part:1}),0,1))
  rx.read(frame(3,'ab',{last:false}),0,1)
  assert.throws(() => rx.read(frame(3,'cd',{part:1}),0,10002))
  assert.equal(rx.read(frame(4,'done'),0,1),'done')
})
test('Bridge pins the exact document and disposes it on destruction', async () => {
  const { port, state } = runtime(async () => response(200,{harmony:1}))
  const hello = JSON.stringify(frame(1,JSON.stringify(sys('hello'))))
  for (const other of [entry + '#fragment',entry + '.html','https://example.invalid','resource://rawfile/index2.html']) {
    state.tab = other
    assert.equal(port.deliver(hello),false)
  }
  state.tab = entry
  assert.equal(port.deliver(hello),true)
  assert.equal(port.deliver(hello),false)
  await wait(15)
  assert.equal(state.ready,true)
  assert.equal(state.replies.length,1)
  assert.match(state.replies[0], /^window\.erpReply\(1,0,200,0,true,'e30='\)$/)
  port.close()
  assert.equal(state.deleted,true)
  assert.equal(port.deliver(hello),false)
})
test('Response framing, separated epochs and keyed retry policy', async () => {
  const window = Object.assign(new EventTarget(), { setTimeout, clearTimeout })
  const frames = []
  window.ErpHost = { deliver(raw) { frames.push(JSON.parse(raw)); return true } }
  const { send, epoch, retryable, drafts, photoURL } = loadModules({}, { window })('web/host')
  const old = send('api','GET','/home')
  const body = '茶🍵'.repeat(32769)
  const write = send('api','POST','/docs',JSON.stringify({body}))
  const parts = frames.filter(f => f.id === 2)
  assert.ok(parts.length > 1)
  assert.equal(JSON.parse(parts.map(f => f.data).join('')).body,JSON.stringify({body}))
  parts.forEach((part,i) => {
    assert.equal(part.part,i)
    assert.equal(/[\ud800-\udbff]$/.test(part.data),false)
  })
  const stale = assert.rejects(old,/登录状态/)
  drafts.set('a','bank')
  window.erpReply(2,1,200,0,true,btoa('{}'))
  await stale
  assert.equal((await write).status,200)
  window.erpReply(1,0,200,0,true,btoa('{}'))
  assert.equal(epoch(),1)
  assert.equal(drafts.size,0)
  assert.equal(photoURL(9),'./photo/1/9')
  const broken = send('options')
  window.erpReply(3,1,200,1,true,btoa('{}'))
  await assert.rejects(broken,/响应异常/)
  const bad = send('hello')
  window.erpReply(4,1,200,0,true,'%%%')
  await assert.rejects(bad,/不完整/)
  const keyed = {key:crypto.randomUUID()}
  assert.ok(retryable('GET','/home') && retryable('POST','/cash',keyed) && retryable('POST','/docs',keyed))
  for (const path of ['/login','/docs/1/act','/cash/1/settle','/cash/1/void','/password','/files']) {
    assert.equal(retryable('POST',path,keyed),false)
  }
  assert.equal(retryable('PUT','/docs/7',keyed),false)
  assert.equal(retryable('POST','/docs',{}),false)
})
test('58/80 mm strips carry only raster data and accepted job types', () => {
  const job = {ref:7, paper:'r58', mode:'spp', text:'合计 3.14'}
  assert.ok(validJob(job))
  assert.ok(validJob({...job,paper:'a4',mode:'system',text:''}))
  for (const change of [{ref:0},{ref:-1},{mode:'other'},{paper:'a4'},{text:'x'.repeat(24001)},{address:'external'}]) {
    assert.equal(validJob({...job,...change}),false)
  }
  for (const width of [384,576]) {
    const pixels = new Uint8ClampedArray(width*32*4).fill(255)
    pixels[0] = pixels[28] = pixels[32] = 0
    const data = new Uint8Array(strip(pixels,width,32))
    assert.equal(data.length,8 + width * 4)
    assert.deepEqual(Array.from(data.slice(0,10)),[29,118,48,0,width/8,0,32,0,129,128])
    assert.throws(() => strip(pixels,width,64))
  }
})
test('Packaged app declares only the required permissions and entry surfaces', () => {
  const {module} = JSON.parse(read('entry/src/main/module.json5'))
  assert.deepEqual(module.requestPermissions.map(p => p.name).sort(),['ACCESS_BIOMETRIC','ACCESS_BLUETOOTH','INTERNET','PRINT'].map(x => 'ohos.permission.' + x))
  assert.deepEqual(module.extensionAbilities.map(x => [x.type,x.exported]),[['workScheduler',false]])
  const page = read(native + 'pages/Index.ets')
  for (const item of ['.blockNetwork(true)','.fileAccess(false)','.multiWindowAccess(false)','.domStorageAccess(false)',
    '.onRenderExited(','.onOverrideUrlLoading(','.onPermissionRequest(',"methodList: ['deliver']",'"path":"/index.html"']) {
    assert.ok(page.includes(item),item)
  }
  assert.match(read('web/index.html'),/connect-src 'none'; frame-src 'none'/)
  assert.ok(!read('web/index.html').includes('unsafe-eval'))
  assert.ok(!read('web/host.ts').includes('localStorage'))
})
