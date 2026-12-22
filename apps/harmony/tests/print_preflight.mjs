// PDF preview of the built browser page. This never submits a system or Bluetooth print job.
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {join} from 'node:path'
import {fixture, fresh} from './fixture.mjs'

export async function printProof(ui) {
  const user = fresh(), client = await fixture(user, '鸿蒙印前核对')
  const files = []
  try {
    const warehouse = (await client.call('/warehouses')).rows[0].id
    const party = (await client.call('/parties','POST',{kind:'customer',name:'验收客户'})).id
    const sku = await client.call('/products','POST',{name:'金桂乌龙茶',spec:'礼盒装',unit:'盒',
      trade_price:'91.23',retail_price:'91.23',opening:[{warehouse,qty:'17',price:'20'}]})
    const line = {product:sku.id,qty:'3',price:'91.23'}
    const sale = await client.call('/docs','POST',{type:'sale',key:crypto.randomUUID(),warehouse,party,
      approve:true,lines:[line],note:'印前样张，请勿用于结算'})
    const order = await client.call('/docs','POST',{type:'sale_order',key:crypto.randomUUID(),warehouse,party,
      approve:false,lines:Array.from({length:500},(_,i)=>({...line,qty:'1',note:'Z'+String(i+1).padStart(3,'0')}))})
    async function state() {
      const s = await client.call('/docs/'+sale.id)
      const d = await client.call('/docs/'+order.id)
      const p = await client.call('/products/'+sku.id)
      const current = {sale:s.status,order:d.status,salePrints:s.printed,orderPrints:d.printed,
        saleTotal:Number(s.total),orderTotal:Number(d.total),stock:Number(p.stocks[0].qty),
        receivable:Number((await client.call('/parties/'+party)).balance)}
      assert.deepEqual(current,{sale:'done',order:'draft',salePrints:0,orderPrints:0,
        saleTotal:273.69,orderTotal:45615,stock:14,receivable:273.69})
      return current
    }
    const before = await state()
    await ui.start()
    await ui.login(user)
    const page = ui.page
    async function open(type, ref) {
      await ui.navigate('/docs/'+type)
      await ui.link('/doc/'+ref)
      await ui.visible('打印次数')
      await ui.link('/print/doc/'+ref)
      await ui.visible('已打印 0 次')
    }
    async function preview(kind, paper, prices) {
      if (kind !== 'statement') {
        await page.getByLabel('纸张').selectOption(paper)
        await page.getByLabel('打印价格',{exact:true}).setChecked(prices)
        await page.locator('.paper.'+paper).waitFor({state:'visible'})
      }
      await ui.settled()
      await page.evaluate(() => document.fonts.ready)
      const sheet = page.locator('.paper')
      const text = await sheet.innerText()
      const count = {sale:1,order:500}[kind]
      assert.ok(text.includes('验收客户') && text.includes('鸿蒙印前核对'))
      if (count) {
        assert.equal((text.match(/金桂乌龙茶/g)||[]).length,count)
        assert.equal(text.includes('91.23'),prices)
        assert.equal(text.includes(kind==='sale'?'273.69':'45,615.00'),prices)
      }
      await page.emulateMedia({media:'print'})
      try {
        assert.equal(await page.evaluate(()=>getComputedStyle(document.documentElement).backgroundColor),'rgb(255, 255, 255)')
        assert.equal(await page.locator('.print-bar').isVisible(),false)
      } finally { await page.emulateMedia({media:null}) }
      const file = [kind,paper,prices?'visible':'hidden'].join('-')+'.pdf'
      const bytes = await page.pdf({path:join(ui.path,file),preferCSSPageSize:true,printBackground:true,displayHeaderFooter:false})
      assert.equal(bytes.subarray(0,5).toString(),'%PDF-')
      files.push({file,kind,paper,prices,bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')})
      ui.mark('PDF preview '+file)
    }
    await open('sale',sale.id)
    await page.getByLabel('打印当前累计欠款').check()
    for (const size of ['a4','triple','r58','r80']) {
      await preview('sale',size,true)
      await preview('sale',size,false)
    }
    await ui.button('关闭').click()
    await open('sale_order',order.id)
    for (const size of ['a4','triple','r58','r80']) await preview('order',size,true)
    await ui.button('关闭').click()
    await ui.navigate('/parties/customer')
    await ui.link('/party/'+party)
    await page.locator('a[href^="/print/statement/'+party+'?since="]').click()
    await ui.visible('系统打印')
    await preview('statement','a4',true)
    const after = await state()
    assert.deepEqual(before,after)
    ui.mark('preview only, no print jobs, no print count or ledger changes')
    return {scope:'Chromium CSS print simulation. No hardware jobs.',before,after,files}
  } finally { await client.close() }
}
