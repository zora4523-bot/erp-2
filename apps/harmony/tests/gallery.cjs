const { chromium } = require('playwright'), {pathToFileURL} = require('node:url'), assert=require('node:assert/strict')
const {resolve,join} = require('node:path')
const {mkdirSync} = require('node:fs')
const file=resolve(process.argv[2])
const expanded=process.argv.includes('--expanded'), additional=process.argv.includes('--extra')
const out=process.env.ERP_HARMONY_OUT
if(out)mkdirSync(out,{recursive:true})
;(async()=>{
 const browser = await chromium.launch(process.env.ERP_BROWSER?{channel:process.env.ERP_BROWSER}:{})
 try{
  const page=await browser.newPage()
  const errs=[],remote=[]
  page.on('pageerror',e=>errs.push(e.message));page.on('requestfailed',r=>errs.push('load failure: '+r.url().split('/').at(-1)))
  page.on('request',r=>{if(!r.url().startsWith('file:'))remote.push(r.url().slice(0,25))})
  await page.goto(pathToFileURL(file).href);page.setDefaultTimeout(4000)
  const load=()=>page.evaluate(async()=>{const el=document.querySelector('#shot');await el.decode();if(el.naturalWidth!==1316||el.naturalHeight!==2832||document.documentElement.scrollWidth>innerWidth)throw Error('size mismatch')})
  for(const [w,h] of [[1280,830],[768,1024],[360,760]]){
   await page.setViewportSize({width:w,height:h})
   let count=0, witnessed=0
   const groups=additional?(expanded?19:13):(expanded?7:6)
   assert.equal(await page.locator('nav button').count(),groups)
   for(let i=0;i<groups;i++){
    if(w<=620) {
     assert.equal(await page.locator('#group option').count(),groups)
     await page.locator('#group').selectOption({index:i})
     await page.locator('#position').focus()
    }else await page.locator('nav button').nth(i).click()
    const steps=page.locator('aside button'),n=await steps.count()
    for(let j=0;j<n;j++){
     if(j)await page.keyboard.press('ArrowRight')
     await load()
     count++
     if(additional){
      const pictures=await page.locator('#witness a').evaluateAll(async links=>Promise.all(links.map(async a=>{
       const img=new Image()
       img.src=a.href
       await img.decode()
       return [a.getAttribute('href'),a.title,a.target,a.rel,img.naturalWidth,img.naturalHeight]
      })))
      for(const [href,title,target,rel,width,height] of pictures){
       if(href.startsWith('tests/postcommit')){
         assert.ok(expanded)
         assert.match(href,/^tests\/postcommit\d+\/vision\/(?:qty[2-5]|guard|resume)\.jpeg$/)
         assert.match(title,/^逐步截图 · SHA-256 [0-9a-f]{64}$/)
       }else{
         assert.match(href,/^screens\/[0-9]{3}-[a-zA-Z0-9_-]+\.jpeg$/)
         assert.match(title,/Z · SHA-256 [0-9a-f]{64}$/)
       }
       assert.deepEqual([target,rel,width,height],['_blank','noopener',1316,2832])
      }
      witnessed+=pictures.length
     }
     assert.match(new URL(page.url()).hash,/^#[a-zA-Z]+\/[a-zA-Z0-9_-]+$/)
     assert.equal(await page.locator('#position').innerText(),(j+1)+' / '+n)
     if(expanded&&i===0&&j===4)assert.match(await page.locator('#steps').innerText(),/18 瓶[\s\S]*25\.00[\s\S]*25(?:\.0+)? 分/)
     if(expanded&&i===0&&j===6)assert.match(await page.locator('#steps').innerText(),/19 瓶[\s\S]*12\.50[\s\S]*12\.50* 分/)
     if(additional&&i===groups-4&&j===6)assert.match(await page.locator('#note').innerText(),/取消.*45\.75 元草稿，打印 0 次/)
     if(additional&&i===groups-3&&j===4)assert.match(await page.locator('#note').innerText(),/一行两瓶.*17 瓶.*961/)
     if(additional&&i===groups-2&&j===5)assert.match(await page.locator('#note').innerText(),/作废草稿后计数复原/)
     if(additional&&i===groups-1&&j===3)assert.match(await page.locator('#note').innerText(),/1\.1\.0.*426.*17 箱/)
     if(additional&&expanded&&i===14&&j===2)assert.match(await page.locator('#note').innerText(),/30 MiB/)
     if(additional&&expanded&&i===10&&j===2)assert.match(await page.locator('#steps').innerText(),/已登记\s*12\.25 元/)
     if(additional&&expanded&&i===11&&j===1)assert.match(await page.locator('#steps').innerText(),/16(?:\.0+)? 瓶[\s\S]*32\.5(?:0+)? 分/)
     if(additional&&i===(expanded?8:7)&&j===3)assert.match(await page.locator('#note').innerText(),/5,000 行/)
     if(i===(expanded?1:0)&&j===3){
      assert.match(await page.locator('#steps').innerText(),/14 箱[\s\S]*45\.75/)
      if(out)await page.screenshot({path:join(out,'gallery-'+w+'.png')})
     }
    }
    assert.ok(await page.locator('#next').isDisabled())
    await page.keyboard.press('ArrowLeft')
    assert.equal(await page.locator('#position').innerText(),(n-1)+' / '+n)
   }
   if(additional){
    assert.ok(witnessed>=9)
    console.log('PASS',w,witnessed,'supplementary screenshots loaded')
   }
   assert.equal(count,additional?(expanded?182:133):(expanded?106:87));console.log('PASS',w+'x'+h,count,'screens and navigation, amount, size and viewport')
  }
  await page.goto(pathToFileURL(file).href+'#trade/sale')
  await load()
  assert.equal(await page.locator('h1').innerText(),'销售单已生效')
  assert.equal(await page.locator('#position').innerText(),'4 / 11')
  await page.reload()
  await load()
  assert.equal(await page.locator('#position').innerText(),'4 / 11')
  await page.locator('summary').click()
  const digest=await page.locator('#image').innerText()
  assert.match(digest,/[a-f0-9]{64}$/)
  assert.match(digest,/trade\/sale\.jpeg/)
  await page.emulateMedia({media:'print'})
  assert.equal(await page.locator('#group').isVisible(),false)
  assert.equal(await page.locator('#shot').isVisible(),true)
  if(out)await page.pdf({path:join(out,'gallery-single.pdf'),preferCSSPageSize:true,printBackground:true})
  console.log('PASS deep link, reload, print media')
  assert.deepEqual(errs,[]);assert.deepEqual(remote,[]);console.log('PASS no runtime error or network request')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
