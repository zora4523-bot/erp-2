import { goods, money, sheets, sum, type Sample } from './domain'

export const pxToMM = (pixels: number) => Math.ceil(pixels * 25.4 / 96)

/** 数据已由 parseSample 验证。所有文字来自封闭样品表，不接收 HTML、URL 或路径。 */
export function renderPaper(s: Sample) {
  const { width, height, margin } = sheets[s.paper]
  const statement = s.paper === 'statement'
  const slip = !height
  const total = money(sum(s.rows))
  const qty = s.rows.reduce((n, r) => n + r.qty, 0)
  const title = statement ? '客户对账单' : '销售单'
  const head = statement ? '<th>业务</th><th>单号</th><th>增加</th><th>减少</th><th>余额</th>' :
    slip ? '<th>商品 / 数量</th>' + (s.prices ? '<th>金额</th>' : '') :
    '<th>商品 / 单位</th><th>数量</th>' + (s.prices ? '<th>单价</th><th>金额</th>' : '')
  const rows = statement ?
    `<tr><td>期初</td><td>—</td><td>—</td><td>—</td><td>0.00</td></tr>
    <tr><td>销售</td><td>XS-001</td><td>${total}</td><td>—</td><td>${total}</td></tr>
    <tr><td>收款</td><td>SK-001</td><td>—</td><td>${total}</td><td>0.00</td></tr>` :
    s.rows.map(({id, qty}) => {
      const g = goods[id - 1]
      if (slip) return `<tr><td>${g.name.replace('250 克','<span>250 克</span>')}<br><small>${qty} ${g.unit}${s.prices ?
        ' × ' + money(g.cents) : ''}</small></td>${s.prices ? `<td>${money(g.cents * qty)}</td>` : ''}</tr>`
      return `<tr><td>${g.name} / ${g.unit}</td><td>${qty}</td>${s.prices ?
        `<td>${money(g.cents)}</td><td>${money(g.cents * qty)}</td>` : ''}</tr>`
    }).join('')
  const small = s.paper === 'r58'
  const pad = slip ? 2 : margin
  return `<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
    <title>ERP 2 · ${title}样张</title>
    <style>
    @page{size:${width}mm ${height || 200}mm;margin:0}
    *{box-sizing:border-box}html,body{margin:0;padding:0}
    html{background:#fff}body{font:${small ? '8pt' : slip ? '9pt' : '10.5pt'}/1.45 'Microsoft YaHei','SimSun',sans-serif;color:#101820}
    main{background:#fff;margin:auto;width:${width}mm;padding:${pad}mm ${margin}mm}
    h1{margin:0;font-size:1.45em;letter-spacing:.05em}h2{font-size:1.05em;margin:.5em 0}
    p{margin:.35em 0}header{text-align:${slip ? 'center' : 'left'};border-bottom:1.5px solid;padding-bottom:.45em}
    table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
    th,td{text-align:right;padding:.48em ${small ? '.12em' : '.36em'};border-bottom:1px solid #b9b9b9;white-space:nowrap;vertical-align:top}
    th{border-bottom:1.4px solid}th:first-child,td:first-child{text-align:left;white-space:normal;overflow-wrap:anywhere}
    th:first-child{width:${small ? 64 : slip ? 68 : statement ? 20 : 48}%}
    tr,footer{break-inside:avoid}footer{padding-top:.55em}
    td span{white-space:nowrap}b{font-size:1.16em}small{font-size:.92em}footer p:last-child{margin-top:1.25em;border-top:1px dashed;padding-top:.5em}
    @media print{html{background:transparent}main{width:auto;padding:0}body{margin:0}}
    </style>
    <main><header><h1>青禾商行</h1><h2>${title} · 测试样张</h2>
    <small>${statement ? '2026.12.01 — 2026.12.21' : 'XS-001　2026.12.21'}</small></header>
    <p>客户　云溪便利店</p>
    <table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>
    <footer><b>${statement ? '期末余额　¥ 0.00' : ('共 ' + qty + ' 件' + (s.prices ? '　合计 ¥ ' + total : ''))}</b>
    <p>制单　演示员</p><p>客户签字</p><p>ERP 2 · 仅供测试</p></footer></main></html>`
}

/** 测量用屏幕纸宽及真实内边距，打印换成相同的物理页边距。 */
export function pageRule(sample: Sample, measured: number) {
  const sheet = sheets[sample.paper]
  const height = sheet.height || pxToMM(measured) + 2
  if (height > 1500 || height < 30) throw new Error('样张过长或纸高异常，请拆分')
  const m = sheet.margin
  return {
    width: sheet.width, height,
    css: `@page{size:${sheet.width}mm ${height}mm;margin:${sheet.height ? m : 2}mm ${m}mm}`
  }
}
