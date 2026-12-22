// Read all declared menus with actual preset users against two clients on one synthetic ledger.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fresh } from './fixture.mjs'
import { project } from './runtime.mjs'
import { roles, shopWithRoles, expected } from './roles.mjs'
import { sample, seed, controlPage, controlFiles, digest, sha, origin } from './parity.mjs'

async function options(page) {
  return page.locator('.shell > .main').evaluate(root => {
    const state=[]
    for (const button of root.querySelectorAll('button')) {
      if (!button.getClientRects().length || getComputedStyle(button).visibility==='hidden') continue
      if (button.closest('.h-view,.h-scan,.h-preview,.h-identity')) continue
      const title=button.innerText.replace(/\s+/g,'')
      if (!title || (button.matches('.cat-list .new') && title==='管理分类')) continue
      state.push([title,button.disabled,button.getAttribute('aria-disabled')])
    }
    return state
  })
}

export async function compareStaff(ui) {
  const files=await controlFiles()
  const out={control:Object.fromEntries(Array.from(files,([k,v])=>[k,sha(v)])),
    hybrid:Object.fromEntries(['app.js','app.css'].map(name=>[name,sha(readFileSync(join(project,'entry/src/main/resources/rawfile',name)))])),
    menu:{},rows:[]}
  const {users,root}=await shopWithRoles()
  const widths=[[390,844],[1366,900]]
  try {
    const {check,sale}=await seed(root,fresh())
    out.before=await check()
    for(const role of roles) {
      const policy=expected(role)
      const paths=['/',...policy.links]
      out.menu[role]=paths
      assert.equal(new Set(paths).size,paths.length)
      for(const [width,height] of widths) {
        const mobile=width<600,errors=[]
        await ui.start(width,height)
        await ui.login(users[role])
        const web=await controlPage(ui.browser,{width,height},files,users[role],errors)
        try {
          for(const path of paths) {
            console.log('OPEN',role,width,path)
            if(path!=='/') {
              if(mobile) await ui.menu()
              await Promise.all([ui.link(path),web.goto(origin+path)])
            }
            await Promise.all([ui.settled(),web.waitForLoadState('networkidle')])
            const inspect=async (page,hybrid)=>{
              const data=await sample(page,path,mobile,hybrid,'岗位测试')
              const buttons=await options(page)
              assert.ok(data.text.length>=2&&!/没有这个页面|服务器响应异常|暂时无法|请重新登录|系统出错/.test(data.text))
              if (path==='/stock') {
                assert.ok(data.text.includes('同账咖啡杯')&&data.text.includes('84'))
                if (!policy.cost) assert.ok(!data.text.includes('库存金额')&&!data.text.includes('4.64'))
              }
              if(policy.own&&path==='/docs/sale') assert.ok(!data.text.includes(sale.no))
              return {...data,buttons}
            }
            const [a,b]=await Promise.all([inspect(web,false),inspect(ui.page,true)])
            assert.deepEqual(errors,[])
            assert.ok(a.extras.every(t=>path==='/retail'&&t==='独立窗口'))
            assert.ok(b.extras.every(t=>['扫码','卡片','表格','管理分类','员工身份','经营概览'].includes(t)))
            if (path==='/products'&&mobile) assert.equal(b.extras.includes('管理分类'),policy.can('product.edit'))
            if(a.text!==b.text) {
              let pos=0
              while(pos<Math.min(a.text.length,b.text.length)&&a.text[pos]===b.text[pos]) pos++
              const near=v=>v.slice(Math.max(0,pos-6),pos+18).replace(/\d{7,}/g,'#')
              throw Error('visible text mismatch '+pos+' '+near(a.text)+' / '+near(b.text))
            }
            assert.deepEqual(b.controls,a.controls,'inputs and choices')
            assert.deepEqual(b.buttons,a.buttons,'action labels and enabled state')
            const sign=v=>digest([v.text,v.controls,v.buttons])
            assert.equal(sign(a),sign(b))
            out.rows.push({role,width,height,path,characters:a.text.length,fields:a.controls.length,
              actions:a.buttons.length,extras:b.extras,browserOnly:a.extras,control:sign(a),hybrid:sign(b)})
          }
          assert.deepEqual(errors,[])
        } finally {
          await web.context().request.post(origin+'/api/logout',{headers:{'X-ERP':'1'},data:{}}).then(r=>assert.equal(r.status(),200))
          await web.close()
          await ui.lab.session.net.api('POST','/logout',ui.lab.session.token)
        }
      }
    }
    assert.equal(out.rows.length,widths.length*roles.reduce((n,role)=>n+expected(role).links.length+1,0))
    out.after=await check()
    assert.deepEqual(out.after,out.before)
    ui.mark(out.rows.length+' role, viewport and route comparisons, original Web and HAP assets')
  } finally {
    await root.close()
    writeFileSync(join(ui.path,'staff.json'),JSON.stringify(out,null,2)+'\n')
  }
}
