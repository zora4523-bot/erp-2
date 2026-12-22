import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { add, createScanGuard, PreviewRequest, dispatch, goods, identify, money, parseSample, sampleRows, sheets, sum } from '../dist/app/domain.js'
import { pageRule, renderPaper } from '../dist/app/paper.js'

test('已关闭的预览即使迟到也不能启用打印',()=>{
  const ticket=new PreviewRequest()
  const first=ticket.begin()
  ticket.close('a')
  assert.equal(ticket.accept(first,'a'),false)
  assert.equal(ticket.accept(first,'a'),false)
  const second=ticket.begin()
  ticket.close('a')
  assert.equal(ticket.accept(second,'b'),true)
  assert.equal(ticket.accept(second,'b'),false)
})
test('被取代或编辑撤销的预览不能确认下一次请求',()=>{
  const ticket=new PreviewRequest()
  const first=ticket.begin()
  const second=ticket.begin()
  assert.equal(ticket.accept(first,'a'),false)
  assert.equal(ticket.accept(second,'b'),true)
  const third=ticket.begin()
  ticket.cancel()
  assert.equal(ticket.accept(third,'c'),false)
  assert.equal(ticket.accept(ticket.begin(),''),false)
})

const example = { paper:'a4', prices:true, rows:sampleRows() }

test('组字和迟到的组字输入不能误加，新粘贴可以立即重扫', () => {
  const ticks = []
  const guard = createScanGuard(cb => ticks.push(cb))
  guard.start()
  assert.ok(guard.rejectEnter(false))
  assert.equal(guard.freshInput(false,'insertFromPaste'),false)
  guard.finish()
  assert.equal(guard.freshInput(false,'insertFromComposition'),false)
  assert.ok(guard.rejectEnter(false))
  assert.ok(guard.freshInput(false,'insertFromPaste'))
  assert.deepEqual(identify('000001', guard.rejectEnter(false)).ids,[1])
  ticks.shift()()
  assert.equal(guard.rejectEnter(false),false)
})
test('前一次组字的定时清理不取消下一次保护', () => {
  const ticks = []
  const guard = createScanGuard(cb => ticks.push(cb))
  guard.start()
  guard.finish()
  guard.start()
  guard.finish()
  ticks.shift()()
  assert.ok(guard.rejectEnter(false))
  ticks.shift()()
  assert.equal(guard.rejectEnter(false), false)
  assert.ok(guard.rejectEnter(true))
})
test('重码选择、取消、Esc 共用清空入口，下一枪不拼接残码', () => {
  const guard = createScanGuard()
  const entry = {value:'000'}
  guard.clear(entry)
  assert.equal(entry.value,'')
  entry.value += 'A104'
  assert.deepEqual(identify(entry.value,guard.rejectEnter(false)).ids,[4])
})
test('万条商品及保留前导零', () => {
  assert.equal(goods.length,10000)
  assert.deepEqual(identify('010000').ids,[10000])
  assert.deepEqual(identify('000001').ids,[1])
  assert.deepEqual(identify('1').ids,[])
})
test('全角英数字、组合输入、控制符与超长编码', () => {
  assert.deepEqual(identify('Ａ１０４').ids,[4])
  for (const input of ['A104\n','', '1'.repeat(41), '00 01', '¥', '故障']) assert.equal(identify(input).ids.length,0)
  assert.equal(identify('000001',true).ids.length,0)
})
test('重码返回候选，不自动入单', () => assert.deepEqual(identify('DUP').ids,[1,5]))
test('100 次连扫与两枪同品', () => {
  let rows=[]
  for(let i=0;i<100;i++) rows=add(rows,1)
  assert.deepEqual(rows,[{id:1,qty:100}])
  assert.equal(sum(add(add([],1),1)),400)
})
test('按分计算并保持原单不变', () => {
  const next=add(example.rows,1)
  assert.equal(money(sum(example.rows)), '107.60')
  assert.equal(money(sum(next)), '109.60')
  assert.equal(money(100001), '1,000.01')
})
test('数量、重复行、单据行数上限及独立副本', () => {
  const full=Array.from({length:500},(_,i)=>({id:i+1,qty:1}))
  assert.equal(parseSample({...example,rows:full}).rows.length,500)
  assert.throws(()=>add(full,501))
  assert.throws(()=>add([{id:1,qty:9999}],1))
  for(const rows of [[],[...full,{id:501,qty:1}],[full[0],full[0]],[{id:1,qty:NaN}],[{id:1,qty:0}],[{id:1,qty:0.1}],[{id:10001,qty:1}]])
    assert.throws(()=>parseSample({...example,rows}))
  const out=parseSample(example)
  out.rows[0].qty=10
  assert.equal(example.rows[0].qty,2)
})
test('拒绝自定义纸型、外来字段和未定价对账单', () => {
  for(const mutation of [{paper:'constructor'},{paper:'html'},{paper:'statement',prices:false},
    {path:'bad'},{prices:0},{html:'extra'},{rows:[{id:1,qty:1,name:'extra'}]}])
    assert.throws(()=>parseSample({...example,...mutation}))
})
for (const [paper,sheet] of Object.entries(sheets)) {
  test(paper+' 固定纸宽与明确页高', () => {
    const sample = parseSample({...example,paper})
    const page=pageRule(sample,500)
    assert.equal(page.width,sheet.width)
    assert.equal(page.height,sheet.height || 135)
    assert.match(renderPaper(sample),/仅供测试/)
    assert.doesNotMatch(renderPaper(sample),/<script|<iframe|<img/)
  })
}
test('隐藏价格的打印载荷无金额字段、总价与单价', () => {
  const html = renderPaper({...example,prices:false})
  assert.doesNotMatch(html,/107\.60|28\.60|单价|金额|合计|¥/)
  assert.match(html,/共 7 件/)
})
test('超长卷纸不交付驱动', () => assert.throws(()=>pageRule({...example,paper:'r58'},6200)))
function fake(mode) {
  let callback, timer, delay, calls=0
  const controller=new AbortController()
  const result=dispatch(mode,done=>{callback=done;calls++},controller.signal,(fn,time)=>{
    delay=time
    timer=fn
    return ()=>{ timer=null }
  })
  return {result,delay,calls,callback,get timer(){return timer},controller}
}
test('系统框无直打倒计时，取消干净结束', async () => {
  const a=fake('system')
  assert.equal(a.timer,undefined)
  a.callback(false,'Print job canceled')
  a.callback(true,'')
  assert.equal(await a.result,'cancelled')
})
test('首个成功回调为准，重复消息不再触发动作',async()=>{
  const a=fake('system')
  a.callback(true,''); a.callback(true,''); a.callback(false,'cancelled')
  assert.equal(await a.result,'accepted'); assert.equal(a.calls,1)
})
test('直打 30 秒超时，迟到成功无效',async()=>{
  const a=fake('direct')
  assert.equal(a.delay,30000)
  a.timer(); a.callback(true,'')
  assert.equal(await a.result,'unknown')
})
test('直打提前成功后计时器释放',async()=>{
  const a=fake('direct')
  a.callback(true,'')
  assert.equal(await a.result,'accepted'); assert.equal(a.timer,null)
})
test('主动中断后不再接受迟到回调',async()=>{
  const a=fake('system')
  a.controller.abort(); a.callback(true,'')
  assert.equal(await a.result,'unknown')
})
test('驱动错误及抛错不宣称成功',async()=>{
  const a=fake('direct')
  a.callback(false,'Print job failed')
  assert.equal(await a.result,'unknown')
  assert.equal(await dispatch('direct',()=>{throw Error()},new AbortController().signal),'unknown')
})
test('预加载只使用内建 Electron，随包入口不依赖在线资源',()=>{
  const pre=readFileSync('dist/app/preload.js','utf8')
  assert.deepEqual([...pre.matchAll(/require\("([^"]+)"\)/g)].map(m=>m[1]),['electron'])
  assert.doesNotMatch(readFileSync('dist/app/ui/index.html','utf8'),/https?:|file:|script src="\/\//)
})
test('全部直接依赖固定版本，锁文件与安装清单的版本一致',async()=>{
  const pkg=JSON.parse(readFileSync('package.json'))
  const lock=JSON.parse(readFileSync('package-lock.json'))
  assert.equal(lock.version,pkg.version)
  for(const table of ['dependencies','devDependencies']){
    assert.deepEqual(lock.packages[''][table],pkg[table])
    for(const [name,v] of Object.entries(pkg[table])) {
      assert.match(v,/^\d+\.\d+\.\d+$/)
      assert.equal(lock.packages['node_modules/'+name].version,v)
    }
  }
  const {extractFile}=await import('@electron/asar')
  const inner=JSON.parse(extractFile('dist/app.asar','package.json'))
  assert.equal(inner.version,pkg.version)
  assert.equal(inner.main,'main.js')
  const xml=readFileSync('packaging/AppxManifest.xml','utf8')
  assert.ok(xml.includes('Version="'+pkg.version+'.0"'))
  assert.ok(xml.includes('ProcessorArchitecture="x64"'))
  assert.ok(xml.includes('Name="ERP2.Windows.Stage1"'))
})
test('任务在提交前撤销时不调用驱动',async()=>{
  const c=new AbortController()
  c.abort()
  let calls=0
  assert.equal(await dispatch('direct',()=>{calls++},c.signal),'unknown')
  assert.equal(calls,0)
})
test('小票不显价时同样省略分项和合计金额',()=>{
  for(const paper of ['r58','r80','triple']) {
    const html=renderPaper({...example,paper,prices:false})
    assert.doesNotMatch(html,/107\.60|28\.60|单价|金额|合计|¥|×/)
    assert.match(html,/共 7 件/)
  }
})
