// Run in a private, temporary browser context. Exercises the archive only. No network or real records.
const { chromium }=require('playwright')
const { pathToFileURL }=require('node:url')
const { join,resolve }=require('node:path')
const fs=require('node:fs')
const assert=require('node:assert/strict')
const url=pathToFileURL(resolve(process.argv[2])).href
const out=process.env.ERP_HARMONY_OUT
if(out)fs.mkdirSync(out,{recursive:true})
;(async()=>{
 const browser=await chromium.launch(process.env.ERP_BROWSER?{channel:process.env.ERP_BROWSER}:{})
 const errors=[],activity=[]
 try{
  const page=await browser.newPage({locale:'zh-CN',acceptDownloads:true})
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',e=>{if(e.type()==='error')errors.push(e.text().slice(0,90))})
  await page.route('**/*',r=>{
    if(!/^(file:|blob:)/.test(r.request().url())){activity.push(r.request().url().slice(0,50));return r.abort()}
    return r.continue()
  })
  const here=q=>page.locator(q)
  const show=async key=>{
   if(await here('#choose').isVisible())await here('#choose').selectOption('#'+key)
   else await here('nav a[href="#'+key+'"]').click()
   await here('#'+key).waitFor({state:'visible'})
   await page.waitForFunction(key=>document.querySelector('nav a[aria-current]').hash==='#'+key,key)
   assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
   assert.equal(await here('h1:visible').count(),1)
   await page.waitForFunction(()=>window.scrollY===0)
   if(key==='guide'){
    const details=await here('#guide td').first().evaluate(c=>({label:c.dataset.col,style:getComputedStyle(c).display}))
    assert.ok(details.label);assert.equal(details.style,(await page.viewportSize()).width<=695?'block':'table-cell')
   }
  }
  const shot=async name=>{
   if(!out)return
   // Wait for a fresh paint after changing both the viewport and the article.
   await page.evaluate(async()=>{
    await document.fonts.ready
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))
   })
   assert.equal(await here('header').count(),1)
   if(name==='home-390'){
    await page.waitForFunction(()=>document.elementFromPoint(80, innerHeight-35).closest('.card')!==null)
   }
   await page.screenshot({path:join(out,name+'.png')})
  }
  page.setDefaultTimeout(5000)
  await page.goto(url)
  assert.deepEqual(await here('.card dd').allTextContents(),['23','81','147','34','152','273'])
  assert.equal(await here('.doc').count(),5)
  assert.ok(await here('a[href^="https://developer.huawei.com"]').count()>=50)
  const count=await here('.doc h2,.doc h3').count()
  assert.ok(count>=45)
  for(const [w,h] of [[1366,900],[840,950],[390,844],[320,600]]){
   await page.setViewportSize({width:w,height:h})
   for(const key of ['home','plan','matrix','guide','review','report','field']){
    await show(key)
    if(['home','guide','field'].includes(key)&&[390,1366].includes(w))await shot(key+'-'+w)
    if(key==='home'){
     await here('#slips summary').click()
     const raster=await here('#slips img').evaluateAll(async images=>Promise.all(images.map(async img=>{
      await img.decode()
      return [img.naturalWidth,img.naturalHeight,Math.round(img.getBoundingClientRect().width)]
     })))
     assert.deepEqual(raster.map(([w,h])=>[w,h]),[[384,544],[576,544],[384,416],[576,416]])
     assert.equal(await here('#slips a').count(),8)
     assert.ok(raster.every(([n,h,x])=>x>180&&x<=n)&&await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
     await here('#slips summary').click()
    }
    if(key==='report'){
     if(w<=880)await here('#contents').selectOption('#report/扩展联调版')
     else await here('aside a').getByText('扩展联调版',{exact:true}).click()
     await page.waitForFunction(()=>Math.abs(document.getElementById('report/扩展联调版').getBoundingClientRect().top)<64)
     assert.ok(decodeURIComponent(page.url()).endsWith('#report/扩展联调版'))
     await page.reload()
     await page.waitForFunction(()=>Math.abs(document.getElementById('report/扩展联调版').getBoundingClientRect().top)<64)
    }
   }
   console.log('PASS',w+'x'+h,'navigation, 5 articles, section link and refresh, checklist')
  }
  await page.setViewportSize({width:1200,height:900})
  assert.equal(await here('#cases .one').count(),29)
  assert.equal(await here('#labels input').count(),5)
  assert.match(await here('#summary').textContent(),/未测 29/)
  const notes=here('.one textarea'),states=here('.one select')
  await here('#labels input').nth(1).fill('合成机型')
  await states.nth(0).selectOption('通过')
  await states.nth(1).selectOption('未通过')
  await states.nth(2).selectOption('不适用')
  await notes.nth(1).fill('离线验证\n暂缺打印回执 <span>文本</span>')
  assert.equal(await here('#summary').textContent(),'未测 26　通过 1　未通过 1　不适用 1')
  await here('#filter').check()
  assert.equal(await here('.one:visible').count(),27)
  const [download]=await Promise.all([page.waitForEvent('download'),here('#save').click()])
  assert.equal(await download.failure(),null)
  const data=JSON.parse(fs.readFileSync(await download.path(),'utf8'))
  assert.equal(data.items.length,29)
  const feed=async obj=>here('#import').setInputFiles({name:'sample.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(obj))})
  for(const incorrect of [{...data,items:data.items.slice(0,28)},{...data,checklist:'other'},
     {...data,items:data.items.map((v,i)=>i!==3?v:{...v,id:'00'})},
     {...data,items:data.items.map((v,i)=>i!==4?v:{...v,state:'已发行'})}]){
   await page.evaluate(()=>document.getElementById('message').textContent='')
   await feed(incorrect)
   await here('#message').getByText(/已保留/).waitFor()
   assert.equal(await states.nth(1).inputValue(),'未通过')
  }
  await page.reload()
  await here('#field').waitFor({state:'visible'})
  assert.match(await here('#summary').textContent(),/未测 29/)
  await feed(data)
  await here('#message').getByText(/已读入 29/).waitFor()
  assert.equal(await here('#labels input').nth(1).inputValue(),'合成机型')
  assert.equal(await notes.nth(1).inputValue(),data.items[1].notes)
  assert.equal(await here('.answer span').count(),0)
  await here('#filter').check()
  await page.emulateMedia({media:'print'})
  assert.equal(await here('.one:visible').count(),29)
  assert.equal(await here('.one textarea:visible').count(),0)
  assert.equal(await here('nav:visible').count(),0)
  assert.equal(await here('.answer').nth(1).innerText(),data.items[1].notes)
  if(out)await page.pdf({path:join(out,'sample.pdf'),preferCSSPageSize:true})
  await page.emulateMedia({media:'screen'})
  await show('matrix')
  await here('#matrix a[href="#report"]').first().click()
  await here('#report').waitFor()
  if(process.argv.includes('--verify-links')){
   const targets=await page.evaluate(()=>Array.from(document.querySelectorAll('#home a'),a=>a.href)
    .filter(u=>u.startsWith('file:')&&new URL(u).pathname.endsWith('.html')&&new URL(u).pathname!==location.pathname))
   assert.equal(targets.length,11)
   for(const dest of targets){
    await page.goto(dest)
    if(decodeURIComponent(new URL(dest).pathname).endsWith('设备验收图册.html')){
     await page.evaluate(()=>document.getElementById('shot').decode())
     if(new URL(dest).hash)assert.equal(new URL(page.url()).hash,new URL(dest).hash)
     assert.equal(await here('#shot').evaluate(n=>n.naturalWidth),1316)
    }else{
     assert.ok(await here('table').count()>=1)
     if(new URL(dest).hash)assert.equal(new URL(page.url()).hash,new URL(dest).hash)
    }
   }
   console.log('PASS',targets.length,'direct links to proven steps, galleries and lookup tables')
  }
  assert.deepEqual(errors,[]);assert.deepEqual(activity,[])
  console.log('PASS',count,'sections, 29-item form, filter, local export/import, 4 rejected samples and print, no network')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
