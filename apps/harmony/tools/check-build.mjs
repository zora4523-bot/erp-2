import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const read = file => readFileSync(join(root,file),'utf8')
const mode = process.argv[2]
const compileOnly = process.argv[3] === '--compile-only'
assert.ok(process.argv.length === 3 || (compileOnly && mode === 'release' && process.argv.length === 4))
assert.ok(mode === 'debug' || mode === 'release', 'Build mode is required')
const profile = JSON.parse(read('AppScope/app.json5')).app
const target = read('entry/src/main/ets/core/Target.ets')
const match = /^export const ORIGIN = '([^'\r\n]+)'\r?\nexport const LAB = (true|false)\r?\nexport const APP_ID = '([^'\r\n]+)'\r?\nexport const LAB_ORIGIN: string = '([^'\r\n]*)'\r?\n?$/.exec(target)
assert.ok(match, 'Run tools/prepare.mjs before building')
const [,origin,debug,bundle,labOrigin] = match
assert.equal(profile.bundleName,bundle)
assert.equal(labOrigin,mode === 'debug' ? 'http://127.0.0.1:18084' : '')
assert.equal(profile.icon,'$media:app_layered_image')
assert.equal(debug === 'true',mode === 'debug','Never ship a lab build')
assert.match(profile.bundleName,/^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*){2,}$/)
assert.ok(profile.bundleName.length <= 128)
if (mode === 'debug') {
  assert.equal(origin,'http://127.0.0.1:18084')
  assert.equal(profile.bundleName,'com.erp2.harmony.integration.lab')
} else {
  assert.ok(!profile.bundleName.endsWith('.lab'))
  assert.match(origin,/^https:\/\/(?=.{4,180}$)(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(:[1-9]\d{0,4})?$/)
  const url = new URL(origin)
  assert.equal(origin,url.origin)
  assert.ok(!['.local','.invalid','.test','.localhost'].some(v => url.hostname.endsWith(v)))
  if (compileOnly) {
    assert.equal(url.hostname,'erp.example.org')
    assert.equal(bundle,'com.erp2.harmony.integration.verify')
    console.warn('Compilation rehearsal only. This package cannot be distributed.')
  } else {
    assert.ok(!/(^|[.])example([.]|$)/i.test(url.hostname) && !url.hostname.endsWith('.example'),
      'Release cannot target an example domain')
    assert.ok(!/[.](verify|lab|test|example|debug)($|[.])/i.test(bundle),'Placeholder bundle id is not releasable')
  }
}
const guard = read('entry/src/main/ets/pages/Startup.ets')
if (mode === 'debug') assert.equal(guard, read('entry/src/lab/ets/Startup.ets'))
else assert.ok(!/snapshot|@kit.ArkUI|ERP2Probe/.test(guard))
const dir = 'entry/src/main/resources/rawfile/'
assert.deepEqual(readdirSync(join(root,dir)).filter(name => name !== '.DS_Store').sort(),[
  'app.css','app.js','icon.svg','index.html','tab-cash.svg','tab-docs.svg','tab-home.svg',
  'tab-more.svg','tab-products.svg','tab-stock.svg',
])
const html = read(dir + 'index.html')
assert.match(html,/connect-src 'none'/)
assert.match(html,/frame-src 'none'/)
assert.match(html,/script defer src="\.\/app\.js"/)
const js = read(dir + 'app.js')
for (const word of ['localStorage','window.print(','window.open(','href:"tel:','type:"file"','http://127.0.0.1:18084']) {
  assert.ok(!js.includes(word),'Browser code in bundle: ' + word)
}
// The router library includes a guarded optional view transition storage path. ArkWeb DOM storage is disabled.
for (const required of ['ErpHost','erpReply','erpEvent','quickLogin','scan','reminders','remember','保持登录','开源组件','lucide-react','react-router']) {
  assert.ok(js.includes(required),'Missing entry point: ' + required)
}
assert.equal(read('entry/src/main/ets/pages/Index.ets').includes('.domStorageAccess(false)'),true)
console.log('Target and package policy OK',mode,profile.bundleName,Buffer.byteLength(js),'JS bytes')
