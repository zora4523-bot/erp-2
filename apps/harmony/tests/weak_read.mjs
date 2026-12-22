// Replay a dropped read and an interrupted update inside a genuine, synthetic 500-line order.
// Real business requests and database reads, synthetic timing. The SDK shim delays only one response.
import assert from 'node:assert/strict'
import {setTimeout as wait} from 'node:timers/promises'
import {fresh,fixture,fromLab} from './fixture.mjs'
import {response} from './runtime.mjs'

// Also exercise the same Web asset with actual HTTP 503 replies in a separate opt-in test service.
async function checkOrderReply(ui,shop,path,order,before,snapshot) {
  assert.deepEqual(await shop.observeOrder(path,'start'),[])
  ui.expected.add(503)
  await ui.link('/doc/'+order.id)
  const edit=ui.page.locator('a[href$="/edit"]').first()
  await edit.waitFor({timeout:30000})
  await ui.settled()
  assert.deepEqual(await shop.observeOrder(path,'status'),[['GET',200,503],['GET',200,200]])
  await ui.shot('service-read-recovered')
  await edit.click()
  await ui.page.waitForFunction(()=>document.querySelectorAll('.m-line').length===500)
  await ui.settled()
  for(let i=2;i<=6;i++){
    await ui.page.locator('.m-line button[aria-label="增加"]').first().click()
    assert.equal(await ui.page.locator('.m-line .stepper input').first().inputValue(),String(i))
  }
  await ui.button('存草稿').click()
  await ui.visible('提交结果待核对')
  await ui.shot('service-check-required')
  await wait(2200)
  const replies=await shop.observeOrder(path,'status')
  assert.deepEqual(replies.filter(r=>r[0]==='PUT'),[['PUT',200,503]])
  const after=await snapshot(6,2)
  await ui.button('知道了，先去核对').click()
  await ui.settled()
  await ui.event('back')
  await ui.button('放弃').click()
  await ui.page.getByRole('link',{name:'修改',exact:true}).first().waitFor()
  await ui.settled()
  await ui.shot('service-after-discard')
  const final=await shop.observeOrder(path,'status')
  assert.deepEqual(final.filter(r=>r[0]==='PUT'),[['PUT',200,503]])
  assert.deepEqual(await snapshot(6,2),after)
  ui.mark('real HTTP 503 after successful order read and edit, single commit and independent readback')
  return {before,after,replies,final}
}

export async function checkWeakLink(ui,server=false) {
  const user=fresh(), shop=await fixture(user,'弱网复读')
  try {
    const warehouse=(await shop.call('/warehouses')).rows[0].id
    const party=(await shop.call('/parties?kind=customer')).rows[0].id
    const product=(await shop.call('/products','POST',{name:'弱网饮料',unit:'瓶',retail_price:'3',
      opening:[{warehouse,qty:'17',price:'1.50'}]})).id
    const lines=Array.from({length:500},(_,i)=>({product,qty:'1',price:'3',note:'核对'+i}))
    const order=await shop.call('/docs','POST',{type:'sale_order',key:crypto.randomUUID(),warehouse,party,approve:false,lines})
    const path='/docs/'+order.id
    const snapshot=async (qty,version)=>{
      const doc=await shop.call(path)
      assert.equal(doc.status,'draft')
      assert.equal(Number(doc.printed),0)
      assert.equal(doc.lines.length,500)
      for (const [index,line] of doc.lines.entries()) {
        assert.equal(line.product,product)
        assert.equal(line.note,lines[index].note)
        assert.equal(Number(line.qty),index ? 1 : qty)
      }
      assert.equal(doc.version,version)
      const stock=(await shop.call('/products/'+product)).stocks.reduce((sum,item)=>sum+Number(item.qty),0)
      const due=Number((await shop.call('/parties/'+party)).balance)
      const total=Number(doc.total)
      assert.deepEqual([stock,due,total],[17,0,3*(499+qty)])
      assert.equal((await shop.call('/docs?type=sale_order')).rows.length,1)
      return {lines:doc.lines.length,qty,total,stock,due,version}
    }
    const before=await snapshot(1,1)
    await ui.start()
    await ui.login(user)
    await ui.navigate('/docs/sale_order')
    if(server) return await checkOrderReply(ui,shop,path,order,before,snapshot)
    const reads=[]
    ui.faults.set('GET '+path,async(r,url)=>{
      const reply=await fromLab(r,url)
      reads.push(reply.statusCode)
      if (reads.length===1) {
        await wait(15003)
        throw Error('Test shim: no reply to first read')
      }
      return reply
    })
    const begin=performance.now()
    await ui.link('/doc/'+order.id)
    const page=ui.page
    const edit=page.locator('a[href$="/edit"]').first()
    await edit.waitFor({timeout:40000})
    const elapsedMs=Math.round(performance.now()-begin)
    assert.deepEqual(reads,[200,200])
    assert.ok(elapsedMs>=15003)
    ui.faults.delete('GET '+path)
    await ui.settled()
    await ui.shot('retry-detail')
    ui.mark('late 500-line read: dropped first reply, one automatic read, draft visible')
    await edit.click()
    await page.waitForFunction(()=>document.querySelectorAll('.m-line').length===500)
    await ui.settled()
    const first=page.locator('.m-line .stepper input').first()
    await page.locator('.m-line button[aria-label="增加"]').first().click()
    await ui.settled()
    assert.equal(await first.inputValue(),'2')
    let failedReads=0
    ui.expected.add(503)
    ui.faults.set('GET /me',()=>{failedReads++;return response(503,{error:'测试会话暂时无法刷新'})})
    await ui.event('resume')
    const offline=page.locator('.h-offline')
    await offline.waitFor()
    for(let i=0;i<80 && failedReads<3;i++) await wait(100)
    await wait(750)
    assert.equal(failedReads,3)
    assert.equal(await first.inputValue(),'2')
    await offline.waitFor()
    await ui.shot('stale-editor')
    assert.deepEqual(await snapshot(1,1),before)
    ui.faults.delete('GET /me')
    ui.expected.delete(503)
    await offline.click()
    await offline.waitFor({state:'hidden'})
    await ui.settled()
    assert.equal(await first.inputValue(),'2')
    assert.equal(await page.locator('.m-line').count(),500)
    assert.deepEqual(await snapshot(1,1),before)
    ui.mark('three failed foreground reads and manual refresh: all lines retained, no write')
    const updates=[]
    ui.faults.set('PUT '+path,async(r,url)=>{
      const result=await fromLab(r,url)
      updates.push(result.statusCode)
      throw Error('Test shim: drop update acknowledgement')
    })
    await ui.button('存草稿').click()
    await ui.visible('提交结果待核对')
    await wait(2200)
    assert.deepEqual(updates,[200])
    await ui.shot('uncertain-update')
    const after=await snapshot(2,2)
    await ui.button('知道了，先去核对').click()
    await ui.settled()
    assert.deepEqual(updates,[200])
    assert.deepEqual(await snapshot(2,2),after)
    ui.mark('dropped acknowledgement after PUT: single update, stock and receivable unchanged')
    return {timing:'simulated loss after a real successful reply',delayMs:15003,elapsedMs,
      reads,failedReads,updates,before,after}
  } finally { await shop.close() }
}
