// Verify the actual offline file, including direct links. No external fonts or network.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { join, resolve } = require('node:path')
const { pathToFileURL } = require('node:url')
const { mkdirSync } = require('node:fs')

async function main() {
  const file = process.argv[2] || join(__dirname,'../../../docs/static/harmony/lookup.html')
  const target = pathToFileURL(resolve(file)).href
  const out = process.env.ERP_HARMONY_OUT
  if (out) mkdirSync(out,{recursive:true})
  const browser = await chromium.launch(process.env.ERP_BROWSER ? {channel:process.env.ERP_BROWSER} : {})
  try {
    const page = await browser.newPage({locale:'zh-CN'})
    page.setDefaultTimeout(4500)
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',r=>{
      if(r.request().url().split('#')[0] === target) return r.continue()
      errors.push('External request')
      return r.abort()
    })
    await page.goto(target)
    const tables = await page.locator('#data').evaluate(e=>JSON.parse(e.textContent))
    assert.equal(tables.length,23)
    const counts = Object.fromEntries(tables.map(t=>[t.key,t.rows.length]))
    for (const [key,n] of Object.entries({functions:55, pages:190, actions:202, contracts:86, menus:7,
      'expanded-functions':55,'expanded-contracts':152,'expanded-roles':273,'expanded-parity':103,
      'expanded-sheets':23,'expanded-menus':7,'expanded-routes':34,'expanded-operations':152})) {
      assert.equal(counts[key],n,key)
    }
    async function go(key) {
      await page.evaluate(hash=>{location.hash=hash},key)
      await page.waitForFunction(k=>document.querySelector('#picker').value===k,key.split('/')[0])
    }
    const count = async n=>assert.equal(await page.locator('tbody tr').count(),n)
    for (const width of [1366,1024,768,390,320]) {
      await page.setViewportSize({width,height:860})
      for (const t of tables) {
        await go(t.key)
        await count(t.rows.length)
        const proof = await page.evaluate(()=>{
          const node = k=>document.querySelector(k)
          const chosen = node('nav a[aria-current]')
          const columns = Array.from(document.querySelectorAll('thead th'),s=>s.textContent)
          const screen = document.documentElement
          const choice = node('#picker')
          const first = Array.from(document.querySelectorAll('tbody tr:first-child td'),s=>s.textContent)
          const entry=chosen.getBoundingClientRect(),nav=node('nav').getBoundingClientRect()
          return {title:node('h1').innerText,columns,first,active:chosen.hash,vertical:screen.scrollHeight-screen.clientHeight,
            selected:entry.top>=nav.top-1 && entry.bottom<=nav.bottom+1,
            small:!!choice.offsetWidth,scroll:screen.scrollWidth-screen.clientWidth}
        })
        assert.equal(proof.title,t.title)
        assert.deepEqual(proof.columns,t.labels)
        assert.deepEqual(proof.first,t.rows[0])
        assert.equal(proof.active,'#'+t.key)
        assert.equal(proof.small,width<=940)
        if(width>940) {
          assert.ok(proof.selected,'Current item outside visible navigation '+t.key)
          assert.ok(proof.vertical<2,'Desktop toolbar should stay visible while scrolling rows '+t.key)
        }
        assert.ok(proof.scroll<2,t.key+' '+width+' overflow '+proof.scroll)
        if(t.key==='expanded-functions' && out) await page.screenshot({path:join(out,'table-'+width+'.png')})
      }
      console.log('PASS',width,tables.length,'tables, all headings, first-row contents and widths')
    }
    await page.setViewportSize({width:1366,height:900})
    await go('expanded-functions')
    await page.getByRole('button',{name:/缺项/}).click()
    await count(7)
    await page.getByRole('button',{name:/部分/}).click()
    await count(28)
    await page.getByRole('searchbox').fill('F06 兑换')
    await count(1)
    await page.locator('tbody a').first().click()
    await page.waitForFunction(()=>location.hash==='#functions/F06' && document.querySelector('input').value==='F06')
    await count(1)
    await page.locator('tbody a').first().click()
    await page.waitForFunction(()=>document.querySelector('#picker').value==='pages')
    await count(tables.find(t=>t.key==='pages').rows.filter(r=>r[2]==='F06').length)
    await go('documents')
    const rule = page.locator('tbody a').first()
    const [begin,end] = (await rule.textContent()).split('–').map(n=>parseInt(n.slice(1)))
    await rule.click()
    await page.waitForFunction(()=>document.querySelector('#picker').value==='actions')
    await count(1+(end||begin)-begin)
    await go('expanded-contracts')
    await page.locator('#filter select').selectOption('否')
    await count(71)
    await page.getByRole('searchbox').fill('never-match-test-value')
    await count(0)
    await page.locator('#clear').click()
    await count(152)
    await go('expanded-roles')
    await page.locator('#filter select').selectOption('sales')
    await count(39)
    await page.emulateMedia({media:'print'})
    for (const k of ['nav','#picker','#print','.search','#filter']) assert.ok(!await page.locator(k).isVisible(),k)
    assert.ok(await page.locator('thead').isVisible())
    assert.deepEqual(errors,[])
    console.log('PASS filters, primary and integration jumps, row ranges, search reset, print layout and offline loading')
  } finally { await browser.close() }
}

main().catch(e=>{ console.error(e); process.exitCode=1 })
