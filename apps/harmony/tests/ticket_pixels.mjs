// Software check only. Never connect a radio, request a printer or mark a real document printed.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { readFileSync, writeFileSync } from 'node:fs'
import { project, native } from './runtime.mjs'
import { fixture, fresh } from './fixture.mjs'

const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const files = ['entry/src/main/resources/rawfile/app.js', 'entry/src/main/resources/rawfile/app.css',
  native+'device/Printer.ets', native+'core/Ticket.ets', native+'core/Policy.ets',native+'core/Routes.ets']
const resolve = createRequire(new URL('../../web/package.json',import.meta.url)).resolve

async function device(browser) {
  const { build } = await import(pathToFileURL(resolve('rolldown')).href)
  const { output } = await build({
    input:join(project,native+'device/Printer.ets'), moduleTypes:{'.ets':'ts'},
    resolve:{extensions:['.ets','.ts']},external:name=>name.startsWith('@kit.'),
    write:false, output:{format:'cjs'},
  })
  assert.equal(output.length,1)
  const blank=await browser.newPage()
  try {
    await blank.route('**/*', r=>r.abort())
    await blank.evaluate(()=>{
      const kit={
        LengthMetricsUnit:{PX:0},
        abilityAccessCtrl:{createAtManager:()=>({requestPermissionsFromUser:async()=>({authResults:[0]})})},
        connection:{getPairedDevices:()=>['test-only'],getRemoteDeviceName:()=> 'Mock'},
        socket:{SppType:{SPP_RFCOMM:1},sppConnect:(id,opts,cb)=>{
          if(id!=='test-only'||!opts.secure)throw new Error('Unexpected device')
          cb(null,7)
        },sppCloseClientSocket:()=>{window.closedCount++},sppWriteAsync:async (id,buf)=>{
          if(id!==7)throw new Error('Missing connection')
          window.writes.push(new Uint8Array(buf))
        }}
      }
      window.platformKit=kit
      window.TestCanvas=class {
        constructor(width,height,_settings,unit){
          if(unit!==0||![384,576].includes(width)||height!==32)throw new Error('Unexpected dimensions')
          const ctx=new OffscreenCanvas(width,height).getContext('2d',{willReadFrequently:true})
          const paint=ctx.fillText.bind(ctx),copy=ctx.getImageData.bind(ctx)
          ctx.fillText=(line,x,y)=>{
            window.sourceLines.push(line)
            if(ctx.measureText(line).width>width-4)throw new Error('Line too wide')
            paint(line,x,y)
          }
          ctx.getImageData=(...args)=>{
            const data=copy(...args)
            window.original.push(data)
            return data
          }
          return ctx
        }
      }
    })
    await blank.addScriptTag({content:
      '(()=>{const exports={},require=()=>window.platformKit,OffscreenCanvasRenderingContext2D=window.TestCanvas,'+
      'RenderingContextSettings=class{};\n'+output[0].code+'\nwindow.TestPrinter=exports.Printer})()'})
    assert.equal(await blank.evaluate(()=>typeof window.TestPrinter),'function')
    return blank
  } catch(error) { await blank.close();throw error }
}

async function decode(blank, job, name, path) {
  const data=await blank.evaluate(async job=>{
    window.writes=[]
    window.original=[]
    window.sourceLines=[]
    window.closedCount=0
    const prompt={showActionMenu:async()=>({index:0}),showDialog:async()=>({index:0})}
    const printer=new window.TestPrinter({},{getPromptAction:()=>prompt},{})
    const reads=[]
    const response=await printer.submit(JSON.stringify(job),{api:async method=>{
      reads.push(method)
      return {status:200}
    }},'',1,()=>true)
    // The user did not confirm paper delivery. The software simulation never counts a print.
    if(response.status!==499 || reads.join('')!=='GET'||window.closedCount!==1)throw new Error('Confirmation or close failed')
    const width=job.paper==='r58'?384:576
    const chunks=window.writes
    const count=chunks.length-1
    if(count<4||count!==window.original.length||count!==window.sourceLines.length||
       String(chunks[count])!=='10,10,10')throw new Error('Missing strip or feed')
    if(window.sourceLines.join('')!==job.text.replace(/[\x00-\x09\x0b-\x1f\x7f]/g,' ').replaceAll('\n',''))
      throw new Error('Lost text at a line boundary')
    const out=document.createElement('canvas')
    out.width=width
    out.height=count*32
    const ctx=out.getContext('2d')
    let black=0, pixels=0, longest=0
    for(let row=0;row<count;row++){
      const buffer=chunks[row],src=window.original[row].data
      if(buffer.length!==8+width*4||String(buffer.slice(0,8))!=='29,118,48,0,'+width/8+',0,32,0')throw new Error('Broken raster header')
      const result=ctx.createImageData(width,32)
      let ink=0
      for(let i=0;i<width*32;i++){
        const marked=Boolean(buffer[8+Math.floor(i/8)]&(1<<(7-i%8)))
        const expected=src[4*i+3]>127&&src[4*i]<140
        if(marked!==expected)throw new Error('Mismatched dot')
        if(marked){
          if(i%width===0 || i%width===width-1 || i<width || i>=31*width)throw new Error('Ink on the edge')
          ++ink
        }
        const v=marked?0:255
        result.data.set([v,v,v,255],4*i)
        pixels++
      }
      if(window.sourceLines[row].trim()&&!ink)throw new Error('Non-empty line printed blank')
      longest=Math.max(longest,window.sourceLines[row].length)
      black+=ink
      ctx.putImageData(result,0,row*32)
    }
    return {width,height:out.height,count,black,pixels,longest,status:response.status,reads,closed:window.closedCount,
      bitmap:out.toDataURL().split(',')[1],parts:chunks.map(c=>btoa(String.fromCharCode(...c)))}
  },job)
  const {bitmap,parts,...report}=data
  const png=Buffer.from(bitmap,'base64'),stream=Buffer.concat(parts.map(x=>Buffer.from(x,'base64')))
  writeFileSync(join(path,name+'.png'),png)
  writeFileSync(join(path,name+'.dat'),stream)
  return {...report,name,png:sha(png),stream:sha(stream),bytes:stream.length,text:sha(job.text)}
}

export async function checkTicket(ui) {
  const user=fresh(), client=await fixture(user,'鸿蒙小票验收')
  const rendered=[]
  let blank
  try {
    const warehouse=(await client.call('/warehouses')).rows[0].id
    const party=(await client.call('/parties','POST',{kind:'customer',name:'测试客户'})).id
    const product=(await client.call('/products','POST',{name:'金桂乌龙茶',spec:'礼盒装',unit:'盒',retail_price:'91.23',
      opening:[{warehouse,qty:'17',price:'20'}]})).id
    const doc=await client.call('/docs','POST',{type:'sale',key:crypto.randomUUID(),warehouse,party,approve:true,
      lines:[{product,qty:'3',price:'91.23'}],note:'小票核对，请勿结算。长行换行标记ABCDEFG123456789末尾'})
    async function check(){
      const bill=await client.call('/docs/'+doc.id)
      const inventory=await client.call('/products/'+product)
      const balance=await client.call('/parties/'+party)
      const values={stock:Number(inventory.stocks[0].qty),total:Number(bill.total),receivable:Number(balance.balance),printed:bill.printed}
      assert.deepEqual(values,{stock:14,total:273.69,receivable:273.69,printed:0})
      return values
    }
    const before=await check()
    await ui.start()
    await ui.login(user)
    await ui.navigate('/docs/sale')
    await ui.link('/doc/'+doc.id)
    await ui.visible('打印次数')
    await ui.link('/print/doc/'+doc.id)
    await ui.visible('已打印 0 次')
    const page=ui.page, printer=ui.lab.session.printer, original=printer.submit.bind(printer)
    ui.expected.add(403)
    const captured=[]
    printer.submit=async (json,...args)=>{
      captured.push(JSON.parse(json))
      return original(json,...args)
    }
    blank=await device(ui.browser)
    for(const paper of ['r58','r80']) for(const prices of [true,false]) {
      await page.getByLabel('纸张').selectOption(paper)
      await page.getByLabel('打印价格',{exact:true}).setChecked(prices)
      await page.getByLabel('打印当前累计欠款').check()
      await page.locator('.paper.'+paper).waitFor()
      await ui.settled()
      const btn=ui.button('蓝牙小票')
      await btn.click()
      await ui.visible('请允许蓝牙访问或使用系统打印')
      await ui.settled()
      assert.equal(captured.length,1)
      const job=captured.pop()
      assert.equal(job.ref,doc.id)
      assert.equal(job.paper,paper)
      assert.equal(job.mode,'spp')
      for(const text of ['金桂乌龙茶','鸿蒙小票验收','测试客户','ABCDEFG123456789末尾'])assert.ok(job.text.includes(text),text)
      for(const text of ['91.23','273.69'])assert.equal(job.text.includes(text),prices)
      const name=paper+(prices?'-amounts':'-hidden')
      rendered.push(await decode(blank,job,name,ui.path))
      ui.mark(name+' receipt from packaged page, no Bluetooth, complete GS v 0 bitmap, no confirmation')
    }
    const after=await check()
    assert.deepEqual(before,after)
    return {method:'Browser canvas, physical printer and OS APIs substituted. No Bluetooth I/O.',
      source:Object.fromEntries(files.map(f=>[f,sha(readFileSync(join(project,f)))])),before,after,rendered}
  } finally {
    if(blank)await blank.close()
    await client.close()
  }
}
