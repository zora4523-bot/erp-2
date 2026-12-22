/**
 * 真的打。要一台端口指着文件的“Microsoft Print To PDF”队列：
 *   Add-PrinterPort -Name C:\\…\\print.pdf; Add-Printer -Name ERP2-Test -DriverName 'Microsoft Print To PDF' -PortName C:\\…\\print.pdf
 *   $env:ERP_PRINTER='ERP2-Test'; $env:ERP_PRINTED='C:\\…\\print.pdf'; node tests/e2e/run.mjs
 * 它能证明配对、确认、交给队列、记次数和分页这一路是通的，不能代替实体打印机。
 */
const assert = require('node:assert/strict')
const { copyFileSync, existsSync, mkdirSync, readFileSync, rmSync } = require('node:fs')
const { join } = require('node:path')

const queue = process.env.ERP_PRINTER, out = process.env.ERP_PRINTED, keep = process.env.ERP_SHOTS
const PAPERS = { a4: 'A4 纸', triple: '三联单', r80: '80 毫米', r58: '58 毫米' }

module.exports = (step, t) => {
  const { info, world, js, until, text, see, click, fill, go, rows, api, login, sleep } = t

  /** 等队列把文件写完，看页数和纸张大小（毫米） */
  async function printed(name) {
    const bytes = await until('打出文件 ' + name, () => {
      if (!existsSync(out)) return
      const b = readFileSync(out)
      return b.subarray(0, 5).toString() === '%PDF-' && b.subarray(-1024).includes('%%EOF') && b
    }, 30_000)
    if (keep) (mkdirSync(keep, { recursive: true }), copyFileSync(out, join(keep, name + '.pdf')))
    await until('文件放开', () => (rmSync(out, { force: true }), true), 10_000)
    const s = bytes.toString('latin1')
    return { pages: (s.match(/\/Type\s*\/Page\b(?!s)/g) ?? []).length, box: /\/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)/.exec(s)?.slice(1).map((n) => Math.round((n / 72) * 25.4)) }
  }
  const ready = () => until('预览好了', () => js('[...document.querySelectorAll(".print-bar .btn")].some((b) => b.innerText.startsWith("直接打印") && !b.disabled)'), 15_000)
  const paper = (size) => js(`(() => { const el = document.querySelector('.print-bar select[aria-label=纸张]'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, '${size}'); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  const count = async (id) => (await rows('SELECT printed FROM doc WHERE id = $1', id))[0].printed

  step('登录', async () => {
    rmSync(out, { force: true })
    await login()
  })

  for (const size of Object.keys(PAPERS)) {
    step(`配对 ${PAPERS[size]}：打试纸，确认以后才记下`, async () => {
      await go('/devices')
      await until('打印机列出来', () => js(`[...document.querySelectorAll('select[aria-label=打印机] option')].some((o) => o.text === ${JSON.stringify(queue)})`), 15_000)
      const id = await js(`[...document.querySelectorAll('select[aria-label=打印机] option')].find((o) => o.text === ${JSON.stringify(queue)}).value`)
      assert.ok(id && id !== queue)          // 页面拿到的是临时编号
      await fill('select[aria-label=打印机]', id)
      await fill('select[aria-label=纸张]', size)
      world.answers.push(0, 0)
      await sleep(50)
      await click('打试纸并配对')
      const p = await printed('试纸-' + size)
      console.log('  ', size, JSON.stringify(p))
      await until('配好了', () => js('document.querySelectorAll(".card.pad .badge.ok").length > ' + Object.keys(PAPERS).indexOf(size)), 15_000)
    })
  }

  step('直接打印单据：弹出确认，打一份，记一次', async () => {
    await go(`/print/doc/${info.sale}`)
    await ready()
    const boxes = world.boxes.length, was = await count(info.sale)
    world.answers.push(0)
    await click('直接打印')
    await see('已交给打印机', 30_000)
    const box = world.boxes[boxes]
    for (const w of ['甲店', queue, 'A4', '1 份']) assert.ok(box.detail.includes(w), box.detail)
    assert.equal((await printed('单据-a4')).pages, 1)
    assert.equal(await count(info.sale), was + 1)
  })

  for (const size of ['triple', 'r80', 'r58']) {
    step(`直接打印单据：${PAPERS[size]}`, async () => {
      const was = await count(info.sale)
      await paper(size)
      await sleep(400)
      await ready()
      world.answers.push(0)
      await click('直接打印')
      const p = await printed('单据-' + size)
      console.log('  ', size, JSON.stringify(p))
      await until('记了一次', async () => (await count(info.sale)) === was + 1)
    })
  }

  step('60 行的单据分页打全', async () => {
    const r = await api('POST', '/docs', { key: crypto.randomUUID(), type: 'purchase', approve: false, party: (await rows("SELECT id FROM party WHERE company = $1 AND kind = 'supplier' ORDER BY id LIMIT 1", info.a))[0].id, warehouse: (await rows('SELECT warehouse FROM doc WHERE id = $1', info.sale))[0].warehouse,
      lines: Array.from({ length: 60 }, (_, i) => ({ product: i % 2 ? info.water : info.tea, unit: '瓶', qty: String(i + 1), price: '1' })) })
    assert.ok(r.id, JSON.stringify(r))
    await go(`/print/doc/${r.id}`)
    await until('预览好了', () => js('!!document.querySelector(".paper")'), 15_000)
    await paper('a4')
    await until('60 行都在', () => js('document.querySelectorAll(".paper tbody tr").length >= 60'))
    await sleep(400)
    await ready()
    world.answers.push(0)
    await click('直接打印')
    const p = await printed('单据-60行')
    console.log('  ', JSON.stringify(p))
    assert.ok(p.pages > 1)
  })

  step('对账单', async () => {
    await go(`/print/statement/${info.customer}`)
    // 上一张的预览和按钮还在，要等到纸上真的换成对账单再打
    await until('纸上是对账单', () => js('/对账单/.test(document.querySelector(".paper")?.innerText) && !document.querySelector(".paper").innerText.includes("JH")'), 15_000)
    await ready()
    const boxes = world.boxes.length
    world.answers.push(0)
    await click('直接打印')
    const p = await printed('对账单')
    assert.match(world.boxes[boxes].message, /对账单/)
    assert.equal(p.pages, 1)          // 上一张 60 行的单是两页
    await see('已交给打印机')
  })

  step('取消配对：系统弹窗里点过才算', async () => {
    await go('/devices')
    await until('四种纸', () => js('document.querySelectorAll(".card.pad .badge.ok").length === 4'), 15_000)
    await click('取消配对')
    await sleep(500)
    assert.match(world.boxes.at(-1).message, /取消配对/)
    assert.equal(await js('document.querySelectorAll(".card.pad .badge.ok").length'), 4)
    world.answers.push(0)
    await click('取消配对')
    await until('少了一条', () => js('document.querySelectorAll(".card.pad .badge.ok").length === 3'), 15_000)
  })
}
