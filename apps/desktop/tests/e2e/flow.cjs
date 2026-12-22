/** 一步一步走店里的一天。每一步都用真的服务端核对结果，不只看页面。 */
const assert = require('node:assert/strict')

module.exports = (step, t) => {
  const { info, world, js, until, text, see, gone, click, fill, press, scan, go, where, shot, rows, api, ask, login, away, sleep, powerMonitor, client } = t
  const last = (n = 1) => world.log.slice(-n)
  const docs = async () => (await rows('SELECT id, no, status, printed, total FROM doc WHERE company = $1 ORDER BY id DESC', info.a))

  /** 开一张新单：选好往来单位，按 F2 到商品框 */
  const fresh = async (kind, party) => {
    await go(`/docs/${kind}/new`)
    await until('商品框', () => js('!!document.querySelector("input[role=combobox][placeholder^=扫条码]")'))
    await t.awake()
    await js('document.querySelector("input[role=combobox]:not([placeholder^=扫条码])").click()')
    await click(party)
    await press('F2')
    await until('F2 聚焦商品框', () => js('document.activeElement?.placeholder?.startsWith("扫条码")'))
  }

  step('登录页：没有注册、扫码和服务器地址，密码错了说清楚', async () => {
    await see('登录')
    const page = await text()
    for (const w of ['注册', '扫码登录', '服务器地址', '记住密码']) assert.ok(!page.includes(w), w)
    await shot('登录')
    await fill('input[name=username]', info.phone)
    await fill('input[name=password]', 'wrong-password')
    await click('登录')
    await until('报错', () => js('!!document.querySelector("[role=alert]")'))
  })

  step('登录并选甲店，页面里没有凭证', async () => {
    await login()
    await shot('首页')
    assert.ok((await text()).includes('甲店'))
    assert.ok(world.tokens.size >= 1)
    const page = await js('JSON.stringify([{...localStorage}, {...sessionStorage}, document.cookie, document.documentElement.outerHTML])')
    for (const token of world.tokens) assert.ok(!page.includes(token))
    for (const { origin, headers } of world.log) {
      assert.equal(origin, info.server)
      assert.ok(!Object.keys(headers).some((h) => h.toLowerCase() === 'cookie'))
    }
  })

  // 下面三组互不依赖，可以各开一套服务端同时跑
  step.group('页面')
  step('每个菜单页都能打开，没有被主进程拒绝的查询', async () => {
    const paths = await js('[...document.querySelectorAll(".side nav a")].map((a) => a.pathname + a.search)')
    assert.ok(paths.length > 30, String(paths.length))
    for (const p of ['/pending', '/devices']) assert.ok(paths.includes(p), p)
    for (const p of ['/pair', '/labels']) assert.ok(!paths.includes(p), p)
    const more = [`/doc/${info.sale}`, `/party/${info.customer}`, `/print/doc/${info.sale}`, `/print/statement/${info.customer}`, '/stock/moves', '/docs/sale?status=draft&since=2026-01-01&until=2026-12-31&pay=open', '/docs/count/new', '/docs/transfer/new', '/more',
      ...['sale', 'sale_order', 'sale_return', 'purchase', 'purchase_order', 'purchase_return', 'assemble', 'disassemble', 'stock_in', 'stock_out'].map((k) => `/docs/${k}/new`), `/docs/sale_return/new?src=${info.sale}`, `/docs/sale/new?copy=${info.sale}`]
    const bad = []
    for (const p of [...paths, ...more]) {
      const from = world.replies.length
      await go(p)
      await until('页面稳定 ' + p, async () => {
        const n = world.replies.length
        await sleep(90)
        return n === world.replies.length && !(await js('!!document.querySelector(".loading, .center-page .spin")'))
      })
      const wrong = world.replies.slice(from).filter((r) => r.status === 0 || r.status >= 400), body = await text()
      if (wrong.length) bad.push([p, ...wrong.map((r) => r.what + ' ' + JSON.stringify(r.args) + ' ' + r.status + ' ' + r.error)])
      if (/没有这项|没有这个页面|出错/.test(body)) bad.push([p, body.slice(0, 200)])
    }
    assert.deepEqual(bad, [])
    await go('/')
  })

  step('窗口缩小、系统放大到 200%：菜单和主按钮都够得着，不左右滚动', async () => {
    const win = client().root(), old = win.getBounds()
    try {
      for (const [w, h, name] of [[1366, 720, '1366×768'], [1280, 672, '1080p 150%'], [960, 492, '1080p 200%'], [720, 480, '最小窗口']]) {
        win.setContentSize(w, h)
        await until('窗口变成 ' + name, () => js(`innerWidth === ${w} && innerHeight === ${h}`))
        for (const path of ['/', '/products', `/doc/${info.sale}`, '/docs/sale/new', `/print/doc/${info.sale}`, '/retail']) {
          await go(path)
          await until(path + ' 打开', async () => (await where()) === path && (await js('!document.querySelector(".spin") && document.body.innerText.length > 40')))
          await sleep(250)
          const wide = await js('document.documentElement.scrollWidth - innerWidth')
          assert.ok(wide <= 0, `${name} ${path} 横着多出 ${wide}`)
          // 每个主按钮滚过去以后都要整个落在窗口里，而且没被别的东西盖住
          const lost = await js(`[...document.querySelectorAll('.btn.main, .side a.primary, .side .btn')].filter((b) => b.getClientRects().length && !b.closest('[aria-hidden=true]')).filter((b) => {
            b.scrollIntoView({ block: 'center', inline: 'center' })
            const r = b.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
            return r.x < 0 || r.y < 0 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1 || !(b.contains(hit) || hit?.contains(b))
          }).map((b) => b.innerText.trim() + ' ' + JSON.stringify(b.getBoundingClientRect()))`)
          assert.deepEqual(lost, [], name + ' ' + path)
          if (w <= 960) await t.shot(name.replace(/[^\w\u4e00-\u9fff]/g, '') + path.replace(/\W+/g, '-'))
        }
      }
    } finally {
      win.setBounds(old)
      await go('/')
    }
  })

  step.group('单据')
  step('扫码开单：两次扫码累加，Ctrl+S 只存草稿', async () => {
    await fresh('sale', '张记小店')
    await scan('6901234567892')
    await scan('6901234567892')
    await scan('6909876543210')
    await until('两行、第一行 2 瓶', () => js('(() => { const q = [...document.querySelectorAll("[data-cell$=\':qty\']")].map((e) => e.value); return q.join() === "2,1" })()'))
    await shot('开单')
    const before = (await docs()).length
    await press('s', { ctrl: true })
    await until('存成草稿', async () => /^\/doc\/\d+/.test(await where()))
    const [d, ...rest] = await docs()
    assert.equal(rest.length, before)
    assert.equal(d.status, 'draft')
    assert.equal(Number(d.total), 2 * 2 + 4)
    const post = world.log.filter((l) => l.what === 'POST /api/docs')
    assert.equal(post.length, 1)
  })

  step('审核、打印一次、取消不计数、反审核', async () => {
    const id = (await docs())[0].id
    await click('审核')
    await until('已审核', async () => (await docs())[0].status === 'done')
    await press('p', { ctrl: true })
    await until('打印页', async () => (await where()) === `/print/doc/${id}`)
    await until('预览好了', () => js('!!document.querySelector(".paper") && [...document.querySelectorAll(".print-bar .btn.main")].some((b) => b.innerText === "打印" && !b.disabled)'))
    await shot('打印预览')
    world.printing = { ok: false, why: 'Print job canceled', wait: 50 }
    await click('打印')
    await see('没有打印')
    assert.equal((await docs())[0].printed, 0)
    world.printing = { ok: true, why: '', wait: 50 }
    await click('打印')
    await see('已交给打印机')
    await until('记了一次', async () => (await docs())[0].printed === 1)
    assert.equal(world.prints.length, 2)
    assert.equal(world.prints[1].page, 'erpapp://paper/paper.html')
    assert.equal(world.prints[1].options.silent, false)
    assert.ok((await world.prints[1].sheet).includes('矿泉水'))
    await press('Escape')
    await until('回到单据', async () => (await where()).startsWith(`/doc/${id}`))
    await see('1 次')
    await click('更多')
    await click('反审核')
    await click('反审核')
    await until('退回草稿', async () => (await docs())[0].status === 'draft')
    assert.deepEqual(await ask({ do: 'check', company: info.a }), [])
  })

  step('打印结果说不清：先核对再补打，补打再记一次', async () => {
    const id = info.sale, printed = async () => (await rows('SELECT printed FROM doc WHERE id = $1', id))[0].printed, was = await printed()
    await go(`/print/doc/${id}`)
    await until('预览好了', () => js('[...document.querySelectorAll(".print-bar .btn.main")].some((b) => b.innerText === "打印" && !b.disabled)'))
    world.printing = { ok: false, why: 'Failed to print', wait: 30 }
    await click('打印')
    await see('打出来了吗？')
    assert.equal(await printed(), was)
    await click('没打出来')
    await see('补打一张')
    await fill('dialog select', 'jam')
    world.printing = { ok: true, why: '', wait: 30 }
    await click('打印')
    await until('记了一次', async () => (await printed()) === was + 1)
    await go('/pending')
    await see('没有要核对的')
  })

  step('不打印价格：纸样窗口拿不到金额', async () => {
    await go(`/print/doc/${info.sale}`)
    await until('预览好了', () => js('[...document.querySelectorAll(".print-bar .btn.main")].some((b) => b.innerText === "打印" && !b.disabled)'))
    await js('[...document.querySelectorAll(".print-bar label")].find((l) => l.innerText.includes("打印价格")).click()')
    await sleep(500)
    await until('预览好了', () => js('[...document.querySelectorAll(".print-bar .btn.main")].some((b) => b.innerText === "打印" && !b.disabled)'))
    const reply = await js('document.querySelector(".paper").innerText')
    assert.ok(!/单价|金额|合计.*元|14/.test(reply.replace(/单号.*/g, '').replace(/日期.*/g, '')), reply)
    const n = world.prints.length
    await click('打印')
    await until('交了打印', () => world.prints.length === n + 1)
    assert.ok(!(await world.prints.at(-1).sheet).includes('单价'))
  })

  step('保存时断网但其实存上了：自动按原编号查到，只有一张', async () => {
    const before = (await docs()).length
    await fresh('sale', '散客')
    await scan('6901234567892')
    await until('有一行', () => js('document.querySelectorAll("[data-cell$=\':qty\']").length === 1'))
    world.faults.push({ on: 'POST /api/docs', how: 'lost', times: 1 })
    await press('s', { ctrl: true })
    await until('打开了那张单', async () => /^\/doc\/\d+/.test(await where()))
    assert.equal((await docs()).length, before + 1)
    assert.equal(world.log.filter((l) => l.what === 'POST /api/docs').length, 2)
  })

  step('保存后一直没有结果：进待核对，重点一次不会重复，网好了能查到', async () => {
    const before = (await docs()).length, sent = () => world.log.filter((l) => l.what === 'POST /api/docs').length, was = sent()
    await fresh('sale', '散客')
    await scan('6901234567892')
    await until('有一行', () => js('document.querySelectorAll("[data-cell$=\':qty\']").length === 1'))
    world.faults.push({ on: 'POST /api/docs', how: 'lost', times: 1 }, { on: 'POST /api/desktop/lookup', how: 'offline', times: 3 })
    await press('s', { ctrl: true })
    await see('不知道存上没有', 8000)
    await sleep(100)
    await press('s', { ctrl: true })
    await see('请到“待核对”里核实后再操作')
    assert.equal(sent(), was + 1)
    await js('document.querySelector(".side a[href=\\"/pending\\"]").click()')
    await see('不知道结果')
    await shot('待核对')
    await click('查有没有存上')
    await see('没有要核对的')
    assert.equal((await docs()).length, before + 1)
    await js('localStorage.clear()')
  })

  step.group('会话')
  step('锁屏：窗口马上换掉、服务器上的登录作废，回来重新登录能接着写', async () => {
    await fresh('purchase', '大河批发')
    await scan('6909876543210')
    await until('有一行', () => js('document.querySelectorAll("[data-cell$=\':qty\']").length === 1'))
    await sleep(500)
    const id = client().root().id, token = [...world.tokens].at(-1)
    powerMonitor.emit('lock-screen')
    await away(id)
    await see('电脑锁屏或休眠过')
    await shot('锁屏后')
    await until('服务器上也退出了', async () => (await fetch(info.server + '/api/me', { headers: { 'X-ERP': '1', 'X-ERP-App': 'windows', 'X-ERP-Version': '1.0.0', Authorization: 'Bearer ' + token } })).status === 401)
    assert.ok(!(await text()).includes('绿茶'))
    await login()
    await see('接着写上次的单吗？')
    await click('接着写')
    await until('回到进货单', async () => (await where()) === '/docs/purchase/new')
    await see('已恢复上次没保存的内容')
    assert.equal(await js('document.querySelectorAll("[data-cell$=\':qty\']").length'), 1)
  })

  step('没保存就换企业：先问，留下就不换；不要了才换，换完看不到甲店', async () => {
    const id = client().root().id
    await click('甲店')
    await click('乙店')
    await see('这张单还没保存')
    await click('继续写')
    await sleep(300)
    assert.equal(client().root().id, id)
    assert.ok((await where()).startsWith('/docs/purchase/new'))
    await click('甲店')
    await click('乙店')
    await see('这张单还没保存')
    await click('不要了')
    await away(id)
    await see('首页')
    const page = await text()
    assert.ok(page.includes('乙店') && !page.includes('甲店'))
    await go('/products')
    await see('乙店的货')
    assert.ok(!(await text()).includes('矿泉水'))
    const ids = client().root().id
    await click('乙店')
    await click('甲店')
    await away(ids)
    await see('首页')
  })

  step('导出：存成 Excel，不覆盖同名文件，取消不算错', async () => {
    await go('/products')
    await see('矿泉水')
    const path = t.join(t.box, '商品资料.xlsx')
    world.savePaths.push(undefined)
    await click('导入导出')
    await click('导出')
    await until('弹过另存为', () => world.saves.length === 1)
    assert.match(JSON.stringify(world.saves[0]), /商品 20\d\d/, '默认文件名：' + JSON.stringify(world.saves[0]))
    world.savePaths.push(path)
    await click('导入导出')
    await click('导出')
    await until('文件存好', () => t.existsSync(path))
    const bytes = t.readFileSync(path)
    assert.equal(bytes.subarray(0, 2).toString(), 'PK')
    const other = t.join(t.box, '商品资料 (2).xlsx')
    world.savePaths.push(path, other)
    await click('导入导出')
    await click('导出')
    await until('换了名字', () => t.existsSync(other))
    assert.deepEqual(t.readFileSync(path), bytes)
    assert.ok(world.boxes.some((b) => /同名文件/.test(b.message)))
  })

  step('选过的纸张，重新登录以后还记得', async () => {
    const paper = 'document.querySelector(".print-bar select[aria-label=纸张]")'
    await go(`/print/doc/${info.sale}`)
    await until('纸张', () => js('!!' + paper))
    const size = (await js(paper + '.value')) === 'r80' ? 'r58' : 'r80'
    await fill('.print-bar select[aria-label=纸张]', size)
    await sleep(400)
    const id = client().root().id
    await js('localStorage.clear()')
    powerMonitor.emit('lock-screen')
    await away(id)
    await login()
    await js('[...document.querySelectorAll("dialog[open] button")].find((b) => b.innerText === "不要了")?.click()')
    await go(`/print/doc/${info.sale}`)
    await until('还是那种纸', () => js(paper + '?.value === ' + JSON.stringify(size)))
  })

  step('断网时核对不了身份就遮住，恢复后内容还在', async () => {
    await fresh('sale', '散客')
    await scan('6901234567892')
    await until('有一行', () => js('document.querySelectorAll("[data-cell$=\':qty\']").length === 1'))
    world.faults.push({ on: 'GET /api/me', how: 'offline', times: 4 })
    await sleep(10_100)
    await js('dispatchEvent(new Event("focus"))')
    await see('连不上服务器', 8000)
    assert.ok(!(await text()).includes('矿泉水'))
    await gone('连不上服务器', 15_000)
    assert.equal(await js('document.querySelectorAll("[data-cell$=\':qty\']").length'), 1)
    await js('localStorage.clear()')
  })

  step('退出登录：有没写完的单先问，走了以后回到登录页', async () => {
    const id = client().root().id
    await js('document.querySelector(".who").click()')
    await click('退出登录')
    await see('这张单还没保存')
    await click('不要了')
    await away(id)
    await see('登录')
    assert.ok(!(await text()).includes('接着写'))
  })

  step('销售员登录：看不到的菜单和接口都没有', async () => {
    await login(info.sales)
    const page = await text()
    for (const w of ['经营利润', '员工和权限', '系统设置']) assert.ok(!page.includes(w), w)
    await go('/products')
    await see('矿泉水')
    assert.ok(!(await text()).includes('成本'))
  })

  step('版本太旧：停在升级页', async () => {
    world.faults.length = 0
    const { Http } = require('../../dist/app/http.js')
    const send = Http.prototype.send
    Http.prototype.send = async function (o) {
      return o.path === '/api/home' ? { status: 426, type: 'application/json', name: '', bytes: new Uint8Array(Buffer.from('{"error":"请升级","code":"upgrade","need":"9.0.0"}')) } : send.call(this, o)
    }
    await go('/more')
    await go('/')
    await see('请升级客户端')
    assert.ok((await text()).includes('9.0.0'))
    Http.prototype.send = send
  })
}
