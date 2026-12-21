// 同一台机器的样例渲染层对照。独立临时浏览器配置，无业务服务、账户或打印机接口。
import { chromium } from 'playwright-core'
import { extractFile } from '@electron/asar'
import { createHash } from 'node:crypto'
import { installScanProbe } from '../../dist/app/domain.js'
import assert from 'node:assert/strict'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

const dist = fileURLToPath(new URL('../../dist/', import.meta.url))
const evidence = join(dist,'evidence')
const code = JSON.parse(readFileSync(new URL('../../package.json',import.meta.url)))
const client = JSON.parse(readFileSync(join(evidence,'check.json')))[0]
assert.equal(client.version,code.version)
const asar=join(dist,'app.asar')
const hash=bytes=>createHash('sha256').update(bytes).digest('hex')
assert.equal(hash(readFileSync(asar)),client.asar)
const assets=Object.fromEntries(['index.html','screen.js','screen.css'].map(asset=>{
  const bytes=extractFile(asar,'ui/'+asset)
  assert.ok(bytes.equals(readFileSync(join(dist,'app','ui',asset))))
  return [asset,hash(bytes)]
}))
const [width,height] = client.dimensions
const browser = await chromium.launch({
  ...(process.env.ERP2_BROWSER ? {executablePath:process.env.ERP2_BROWSER} : {channel:'msedge'}),
  headless:false
})
const result={
  platform:process.platform,version:code.version,asar:client.asar, browser:browser.version(),
  dimensions:[width,height], assets, compareWith:client.run, mockBridge:true, service:false, warmups:5,
  workload:'same synthetic renderer (not ERP web business page)', scanMs:[], widths:[]
}
try {
  mkdirSync(evidence,{recursive:true})
  const page = await browser.newPage({viewport:{width,height},serviceWorkers:'block'})
  const errors=[]
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*', route=>{
    const url=new URL(route.request().url())
    const asset=url.pathname.slice(1)
    if(url.origin!=='http://127.0.0.1' || !['index.html','screen.js','screen.css'].includes(asset)) return route.abort()
    return route.fulfill({path:join(dist,'app','ui',asset)})
  })
  await page.goto('http://127.0.0.1/index.html')
  await page.getByRole('alert').waitFor({timeout:5000})
  assert.match(await page.getByRole('alert').innerText(),/缺少 Windows 设备接口/)
  assert.equal(await page.locator('#barcode').count(),0)
  assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0)
  await page.addInitScript(()=>{
    window.erpSample = Object.freeze({
      dismiss:async()=>{}, preview:async()=>{throw Error('No printing in browser comparison')},
      system:async()=>{throw Error('No printing in browser comparison')}
    })
  })
  await page.reload()
  await page.locator('#barcode').waitFor()
  assert.equal(await page.locator('#total').textContent(),'107.60')
  await page.locator('#clear').click()
  await page.locator('#confirm').click()
  await page.locator('#barcode').focus()
  await page.evaluate(installScanProbe)
  for(let i=0;i<105;i++){
    await page.keyboard.type(i%2===0 ? '000001' : 'A104')
    const before=performance.now()
    await page.keyboard.press('Enter')
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))))
    const count=await page.evaluate(()=>Number(document.querySelector('#count').textContent))
    if (i>=5) result.scanMs.push(performance.now()-before)
    assert.equal(count,i+1)
  }
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))))
  const readings=await page.evaluate(()=>window.finishScanMeasurement())
  assert.equal(readings.length,105)
  assert.ok(readings.every((r,i)=>r.qty===i+1 && r.ms>0))
  result.rendererMs=readings.slice(5).map(r=>r.ms)
  result.qty=await page.evaluate(()=>[...document.querySelectorAll('tbody b')].map(e=>Number(e.innerText)))
  assert.deepEqual(result.qty,[53,52])
  await page.locator('#load').click()
  for(const w of [1440,810,390]) {
    await page.setViewportSize({width:w,height:855})
    await page.evaluate(()=>document.fonts.ready)
    const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)
    assert.equal(overflow,0)
    await page.screenshot({path:join(evidence,'screen-'+w+'.png'),fullPage:true})
    result.widths.push({width:w,overflow})
  }
  assert.deepEqual(errors,[])
  result.ok=true
  writeFileSync(join(evidence,'browser.json'),JSON.stringify(result,null,2))
  console.log('Same-renderer comparison, isolated browser',browser.version(),result.scanMs.length,'readings')
} finally {await browser.close()}
