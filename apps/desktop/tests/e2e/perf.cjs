/** 粗测：扫码到加行、反复开关单据以后的内存和句柄。ERP_PERF=1 时跑，只打印数字，超出预算才算不过。 */
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { app } = require('electron')

const BUDGET = { scan: 300, own: 100, memory: 450, growth: 1.2 }          // 毫秒、毫秒、MiB、倍数，来自计划第 8 节。own 是扣掉网络以后客户端自己的，给店里的网络留 200
const p95 = (list) => [...list].sort((a, b) => a - b)[Math.ceil(0.95 * list.length) - 1]
const mid = (list) => Math.round([...list].sort((a, b) => a - b)[list.length >> 1])

module.exports = (step, t) => {
  const { info, js, until, scan, press, click, go, awake, login, sleep } = t
  const pids = () => app.getAppMetrics().map((m) => m.pid)
  function use() {
    const all = app.getAppMetrics(), mb = (k) => Math.round(all.reduce((n, m) => n + (m.memory[k] ?? 0), 0) / 1024)
    const out = { processes: all.length, workingSet: mb('workingSetSize'), privateBytes: mb('privateBytes') }
    if (process.platform === 'win32') {
      const [set, handles] = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', `$i=@(${pids()});$r=Get-CimInstance Win32_PerfRawData_PerfProc_Process|?{$_.IDProcess -in $i};($r|Measure-Object WorkingSetPrivate -Sum).Sum;($r|Measure-Object HandleCount -Sum).Sum`], { encoding: 'utf8', windowsHide: true }).trim().split(/\s+/).map(Number)
      Object.assign(out, { privateWorkingSet: Math.round(set / 1048576), handles })
    }
    return out
  }

  /** 静置到连着两次读数差不到 1%，最多等一分钟。比死等一个固定时间准，也快 */
  async function rest() {
    await go('/')
    let was = use()
    for (const end = Date.now() + 60_000; Date.now() < end;) {
      await sleep(4000)
      const now = use(), key = now.privateWorkingSet === undefined ? 'privateBytes' : 'privateWorkingSet'
      if (Math.abs(now[key] - was[key]) <= Math.max(2, was[key] * 0.01)) return now
      was = now
    }
    return was
  }
  const key = process.platform === 'win32' ? 'privateWorkingSet' : 'privateBytes'
  function steady(base, end) {
    if (process.platform !== 'win32') return
    assert.ok(end[key] <= BUDGET.memory && end[key] <= base[key] * BUDGET.growth, '内存超过预算')
    assert.ok(end.handles <= base.handles * 1.1, '句柄一直在涨')
    assert.equal(end.processes, base.processes, '有进程没退')
  }

  step('登录', () => login())

  step('扫码到加行', async () => {
    // 记下每一枪真正花在网络上的时间。测试机离服务器远、会抖，不扣掉就分不清是谁慢
    const { Http } = require('../../dist/app/http.js'), send = Http.prototype.send, spent = [], now = () => performance.timeOrigin + performance.now()
    Http.prototype.send = async function (o) { const at = now(); try { return await send.call(this, o) } finally { spent.push([at, now()]) } }
    const wire = (from, to) => spent.map(([a, b]) => [Math.max(a, from), Math.min(b, to)]).sort((a, b) => a[0] - b[0]).reduce(([sum, end], [a, b]) => [sum + Math.max(0, b - Math.max(a, end)), Math.max(end, b)], [0, 0])[0]
    await go('/docs/sale/new')
    await until('商品框', () => js('!!document.querySelector("input[role=combobox][placeholder^=扫条码]")'))
    await awake()
    await js('document.querySelector("input[role=combobox]:not([placeholder^=扫条码])").click()')
    await click('散客')
    await press('F2')
    const took = [], own = []
    for (let i = 0; i < 55; i++) {
      const code = i % 2 ? '6901234567892' : '6909876543210'
      // 从回车到数量变了。窗口可能被别的窗口挡住，不能靠 requestAnimationFrame
      await js(`(() => {
        const sum = () => [...document.querySelectorAll('[data-cell$=":qty"]')].reduce((n, e) => n + Number(e.value), 0), was = sum()
        let hit
        addEventListener('keydown', function on(e) { if (e.key === 'Enter') (hit = performance.now(), removeEventListener('keydown', on, true)) }, true)
        window.seen = new Promise((ok) => { const w = new MutationObserver(() => { if (sum() > was) (w.disconnect(), ok([hit, performance.now()].map((t) => performance.timeOrigin + t))) }); w.observe(document.body, { subtree: true, childList: true, attributes: true }) })
      })()`)
      spent.length = 0
      await scan(code)
      const [from, to] = await js('window.seen')
      took.push(to - from), own.push(to - from - wire(from, to))
    }
    Http.prototype.send = send
    const [all, mine] = [took, own].map((l) => l.slice(5))          // 前 5 次预热
    console.log(`   扫码 50 次：中位 ${mid(all)} 毫秒，P95 ${Math.round(p95(all))} 毫秒；扣掉网络，客户端自己中位 ${mid(mine)} 毫秒，P95 ${Math.round(p95(mine))} 毫秒`)
    await js('localStorage.clear()')
    assert.ok(p95(mine) <= BUDGET.own, '超过预算')
    if (p95(all) > BUDGET.scan) console.log(`   加上网络超过了 ${BUDGET.scan} 毫秒，要在离服务器近的地方再量`)
  })

  step('开关单据 100 次以后', async () => {
    const turn = async () => {
      await go(`/doc/${info.sale}`)
      await until('单据', () => js('document.body.innerText.includes("打印次数")'))
      await sleep(60)
      await go('/docs/purchase')
      await until('列表', () => js('document.body.innerText.includes("大河批发")'))
      await sleep(60)
    }
    for (let i = 0; i < 10; i++) await turn()
    const base = await rest()
    console.log('   预热后静置', JSON.stringify(base))
    for (let i = 0; i < 100; i++) await turn()
    const end = await rest()
    console.log('   100 次后静置', JSON.stringify(end))
    steady(base, end)
  })

  // 每打一次就新开、关掉一个纸样窗口；每换一次企业就把整个业务窗口换掉。两样都不能攒下东西
  step('打印窗口开关 150 次、业务窗口换 20 次以后', async () => {
    const view = { size: 'a4', template: 'standard', title: '', terms: '', footer: '', prices: true, debt: false, attributes: false, sizes: false, large: false, since: '', until: '', returns: false }
    const print = (n) => js(`(async () => { for (let i = 0; i < ${n}; i++) {
      const p = await erpDesktop.output.preview(${JSON.stringify({ kind: 'doc', ref: String(info.sale), view })}), r = await erpDesktop.output.submit(p.body.id, { mode: 'system' })
      if (r.body.result !== 'accepted') throw new Error(JSON.stringify(r))
    } })()`)
    const swap = async (company) => {
      const id = t.client().root().id
      await js(`void erpDesktop.session.choose(${company})`)
      await t.away(id)
      await t.see('首页')
    }
    await print(10)
    await swap(info.b), await swap(info.a)
    const all = [await rest()]
    console.log('   预热后静置', JSON.stringify(all[0]))
    for (let round = 0; round < 2; round++) {          // 分两轮，看得出是一次性的还是一直涨
      await print(75)
      for (let i = 0; i < 5; i++) (await swap(info.b), await swap(info.a))
      all.push(await rest())
      console.log(`   第 ${round + 1} 轮后静置`, JSON.stringify(all.at(-1)))
    }
    steady(all[0], all[2])
    assert.equal(t.BrowserWindow.getAllWindows().length, 1)
    // 第一阶段出过的毛病：反复操作再静置一会儿，打印按钮一直不能点
    await sleep(60_000)
    await go(`/print/doc/${info.sale}`)
    const at = performance.now(), ready = '[...document.querySelectorAll(".print-bar .btn.main")].find((b) => b.innerText === "打印" && !b.disabled)'
    await until('打印按钮能点', () => js(`!!${ready}`))
    const n = t.world.prints.length
    await js(`${ready}.click()`)
    await until('交了打印', () => t.world.prints.length === n + 1)
    console.log(`   又静置 60 秒，打开打印页到交给打印机 ${Math.round(performance.now() - at)} 毫秒`)
  })
}
