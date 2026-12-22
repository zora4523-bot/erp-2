// 主动让桥返回、关闭事件与连续按键交错。操作仅限内置合成样单。
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'

const ui=fileURLToPath(new URL('../../dist/app/ui/',import.meta.url))
const version=JSON.parse(readFileSync(new URL('../../package.json',import.meta.url))).version
const browser=await chromium.launch(process.env.ERP2_BROWSER?{executablePath:process.env.ERP2_BROWSER}:{channel:'msedge'})
try {
  const page=await browser.newPage({serviceWorkers:'block'})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(5000)
  await page.route('**/*',route=>{
    const url=new URL(route.request().url())
    const item=url.pathname.slice(1)
    if (url.origin!=='http://127.0.0.1' || !['index.html','screen.css','screen.js'].includes(item)) return route.abort()
    return route.fulfill({path:join(ui,item)})
  })
  await page.addInitScript(()=>{
    const pending=[],printed=[],commits=[]
    window.mock={pending,printed,commits}
    window.erpSample=Object.freeze({
      preview:()=>new Promise(resolve=>pending.push(id=>resolve({id,message:'预览就绪'}))),
      dismiss:async()=>{},
      system:async id=>{ printed.push(id); return '已取消打印。' }
    })
    window.addEventListener('sample-ready',e=>{
      const print=document.querySelector('#print')
      commits.push({id:e.detail,disabled:print.disabled,busy:print.dataset.busy,ready:print.dataset.ready})
    })
  })
  await page.goto('http://127.0.0.1/index.html')
  const preview=page.locator('#preview'), print=page.locator('#print')
  const next=async id=>page.evaluate(id=>window.mock.pending.shift()(id),id)
  const close=async id=>page.evaluate(id=>window.dispatchEvent(new CustomEvent('sample-closed',{detail:id})),id)
  const settle=async()=>page.waitForFunction(()=>!document.querySelector('#preview').disabled)
  await preview.click()
  await close('early')
  await next('early')
  await settle()
  assert.ok(await print.isDisabled(),'closed before reply')
  await page.evaluate(()=>{
    for(let i=0;i<3;i++) window.dispatchEvent(new KeyboardEvent('keydown',{ctrlKey:true,key:'p',bubbles:true}))
  })
  assert.equal(await page.evaluate(()=>window.mock.pending.length),1,'shortcut coalescing')
  await close('early')
  await next('second')
  await settle()
  assert.ok(await print.isEnabled())
  await close('early')
  assert.ok(await print.isEnabled(),'stale dismissal disabled newer sheet')
  await preview.click()
  assert.ok(await print.isDisabled(),'busy')
  await close('second')
  await next('third')
  await settle()
  assert.ok(await print.isEnabled())
  await page.locator('#prices').click()
  assert.ok(await print.isDisabled(),'edit did not cancel')
  await preview.click()
  await next('fourth')
  await settle()
  await print.evaluate(b=>{b.click();b.click()})
  await settle()
  assert.ok(await print.isDisabled(),'print result not consumed')
  const result=await page.evaluate(()=>({printed:window.mock.printed,commits:window.mock.commits}))
  assert.deepEqual(result.printed,['fourth'])
  assert.deepEqual(result.commits,['second','third','fourth'].map(id=>({id,disabled:false,busy:'false',ready:'true'})))
  const combined=await page.evaluate(async()=>{
    const qty=()=>Number(document.querySelector('#count').textContent)
    const button=document.querySelector('.examples button')
    const remove=document.querySelector('tr[data-id="1"] button[aria-label^="减少"]')
    const start=qty()
    button.click()
    remove.click()
    await new Promise(r=>requestAnimationFrame(()=>r()))
    return {start,after:qty()}
  })
  assert.deepEqual(combined,{start:7,after:7})
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({version,browser:browser.version(),mockBridge:true,combined,...result,ok:true},null,2))
} finally { await browser.close() }
