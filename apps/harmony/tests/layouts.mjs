// Run explicitly against the HAP resources and an isolated ERP lab. The viewport excludes native bars.
// This is a browser hit test. It neither taps a control nor substitutes for OS keyboard or screen-reader testing.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fresh, fixture } from './fixture.mjs'
import { project } from './runtime.mjs'
import { expected } from './roles.mjs'
import { seed, sha } from './parity.mjs'

function inspectContent() {
  const root = document.querySelector('.shell > .main, .login, .more-grid')
  if (!root) throw new Error('No visible page root')
  const actions = root.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[role=button]')
  const faults = []
  let targets=0
  const canHit = (node) => {
    const r=node.getBoundingClientRect()
    const x1=Math.max(0,r.left),x2=Math.min(innerWidth,r.right)
    const y1=Math.max(0,r.top),y2=Math.min(innerHeight,r.bottom)
    if (x2 - x1 < 3 || y2 - y1 < 3) return false
    for(const dx of [.5,.18,.82]) for(const dy of [.5,.18,.82]) {
      const hit=document.elementFromPoint(x1+(x2-x1)*dx,y1+(y2-y1)*dy)
      if(hit && (node.contains(hit) || (hit.closest('label')?.control === node))) return true
    }
    return false
  }
  for(const node of actions) {
    const r=node.getBoundingClientRect(), style=getComputedStyle(node)
    if (r.width<4 || r.height<4 || style.visibility!=='visible' || style.pointerEvents==='none' || style.opacity==='0') continue
    if (node.matches('input[type=hidden],input[type=file]') || node.closest('[hidden],[inert],[aria-hidden=true]')) continue
    targets++
    if(canHit(node)) continue
    let hit=false
    for(const edge of ['center','end','start']) {
      node.scrollIntoView({block:edge,inline:'center',behavior:'instant'})
      if(canHit(node)) {hit=true;break}
    }
    if(!hit) {
      const b=node.getBoundingClientRect()
      faults.push({element:node.localName,kind:node.getAttribute('type')||'',css:node.className,
        region:node.parentElement.className,box:[b.x,b.y,b.width,b.height].map(Math.round)})
    }
  }
  return {targets,faults,overflow:document.documentElement.scrollWidth - innerWidth,
    width:innerWidth,height:innerHeight,root:root.className}
}

export async function checkLayouts(ui) {
  const sizes=[[320,540],[390,325],[600,780],[760,300],[899,680],[900,680],[1024,690],[1366,800]]
  const routeList=['/', '/more', ...expected('owner').links]
  const result={sizes,routeList,rows:[],hybrid:Object.fromEntries(['app.js','app.css'].map(name=>
    [name,sha(readFileSync(join(project,'entry/src/main/resources/rawfile',name)))]))}
  const owner=fresh(),api=await fixture(owner,'鸿蒙可视区验证')
  let failures=0
  try {
    const {check}=await seed(api,fresh())
    result.before=await check()
    await ui.start(390,844)
    const page=ui.page
    for(const route of ['/login',...routeList]) {
      console.log('OPEN',route)
      if(route==='/') await ui.login(owner)
      if(!['/','/login'].includes(route)) {
        await ui.menu()
        if(route!=='/more') await ui.link(route)
      }
      await ui.settled()
      for(const [width,height] of sizes) {
        await page.setViewportSize({width,height})
        await page.evaluate(()=>new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))))
        await ui.settled().catch(e=>{if(!e.message.startsWith('Viewport overflow')) throw e})
        const row = await page.evaluate(inspectContent)
        assert.equal(row.width,width)
        assert.equal(row.height,height)
        result.rows.push({route,...row})
        if(row.overflow>2 || row.faults.length) {
          failures++
          console.log('INSPECT',route,width,row.overflow,row.faults.length,JSON.stringify(row.faults[0]||{}))
          if(failures<=6) await ui.shot('viewport-'+failures)
        }
      }
      await page.setViewportSize({width:390,height:844})
      await ui.settled()
    }
    assert.equal(result.rows.length,(routeList.length+1)*sizes.length)
    await ui.lab.session.net.api('POST','/logout',ui.lab.session.token)
    result.after=await check()
    assert.deepEqual(result.before,result.after)
    assert.equal(failures,0,'Inspect clipping or unreachable controls')
    ui.mark(result.rows.length+' layout checks, '+result.rows.reduce((n,row)=>n+row.targets,0)+' visible control hit tests, ledger unchanged')
  } finally {
    await api.close()
    writeFileSync(join(ui.path,'layouts.json'),JSON.stringify(result,null,2)+'\n')
  }
}
