/** 粗测：扫码到加行、反复开关单据以后的内存和句柄。ERP_PERF=1 时跑，只打印数字，超出预算才算不过。 */
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { app } = require('electron')

const BUDGET = { scan: 300, memory: 450, growth: 1.2 }          // 毫秒、MiB、倍数，来自计划第 8 节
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

  step('登录', () => login())

  step('扫码到加行', async () => {
    const lag = []
    for (let i = 0; i < 20; i++) { const at = performance.now(); await (await fetch(info.server + '/api/health')).text(); lag.push(performance.now() - at) }
    await go('/docs/sale/new')
    await until('商品框', () => js('!!document.querySelector("input[role=combobox][placeholder^=扫条码]")'))
    await awake()
    await js('document.querySelector("input[role=combobox]:not([placeholder^=扫条码])").click()')
    await click('散客')
    await press('F2')
    const took = []
    for (let i = 0; i < 55; i++) {
      const code = i % 2 ? '6901234567892' : '6909876543210'
      // 从回车到数量变了。窗口可能被别的窗口挡住，不能靠 requestAnimationFrame
      await js(`(() => {
        const sum = () => [...document.querySelectorAll('[data-cell$=":qty"]')].reduce((n, e) => n + Number(e.value), 0), was = sum()
        let hit
        addEventListener('keydown', function on(e) { if (e.key === 'Enter') (hit = performance.now(), removeEventListener('keydown', on, true)) }, true)
        window.seen = new Promise((ok) => { const w = new MutationObserver(() => { if (sum() > was) (w.disconnect(), ok(performance.now() - hit)) }); w.observe(document.body, { subtree: true, childList: true, attributes: true }) })
      })()`)
      await scan(code)
      took.push(await js('window.seen'))
    }
    const real = took.slice(5)          // 前 5 次预热
    console.log(`   扫码 50 次：中位 ${mid(real)} 毫秒，P95 ${Math.round(p95(real))} 毫秒；到服务器来回中位 ${mid(lag)} 毫秒，P95 ${Math.round(p95(lag))} 毫秒`)
    await js('localStorage.clear()')
    assert.ok(p95(real) <= BUDGET.scan + p95(lag), '超过预算')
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
    await go('/')
    await sleep(8000)
    const base = use()
    console.log('   预热后静置', JSON.stringify(base))
    for (let i = 0; i < 100; i++) await turn()
    await go('/')
    await sleep(8000)
    const end = use(), key = end.privateWorkingSet === undefined ? 'privateBytes' : 'privateWorkingSet'
    console.log('   100 次后静置', JSON.stringify(end))
    if (process.platform === 'win32') assert.ok(end[key] <= BUDGET.memory && end[key] <= base[key] * BUDGET.growth, '超过预算')
  })
}
