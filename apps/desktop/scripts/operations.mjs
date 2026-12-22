// 从接口文档生成桌面端允许调用的清单。用法：node scripts/operations.mjs [--check]
// 接口增减后要重新生成；分类不对会让写入漏登记，所以每一条都写进仓库，改动时看得见。
import { readFileSync, writeFileSync } from 'node:fs'

const source = new URL('../../../docs/static/openapi/app.json', import.meta.url)
const target = new URL('../src/operations.json', import.meta.url)

const any = (...list) => (op) => list.some((x) => (x instanceof RegExp ? x.test(op) : x === op))
/** 从上往下第一条命中的算数 */
const RULES = [
  // 厂商后台、网页专用的扫码登录、手机的设备钥匙和页面下发、云打印和标签，桌面端一概不给
  ['blocked', any(/ \/(vendor|ops|app|qr|devices|desktop|print)(\/|$)/, 'POST /login/device', 'POST /signup', 'GET /health')],
  // 身份由主进程的专用方法处理，经过它们才会换代次、换窗口
  ['identity', any('POST /login', 'POST /logout', 'GET /me', 'POST /choose', 'POST /join', 'POST /password')],
  ['public', any('GET /open', 'GET /public/info')],
  ['image', any('GET /files/{ref}')],
  ['upload', any('POST /files')],
  ['import', any('POST /products/import', 'POST /parties/import')],
  ['check', any('POST /line-import/preview', 'POST /return-import/preview')],       // 送工作簿去核对，不改数据
  ['export', any(/^GET .*\/(export|template)(\/|$)/)],
  // 用 POST 提问，只试算不改数据
  ['query', any('POST /customer-prices/tiers/{tier}/discount/preview', 'POST /products/batch/preview', 'POST /settings/preview', 'POST /product-kits/{ref}/expand',
    'POST /recognize', 'POST /retail/return/preview')],
  ['quiet', any('POST /content/read')],     // 标成已读，丢了也没关系，不进待核对
  ['read', any(/^GET /)],
  ['write', () => true],
]
/** 带编号的新建：结果不明时按编号去哪张表查 */
const KEYED = {
  'POST /docs': 'doc', 'POST /exchanges': 'doc', 'POST /retail/checkout': 'doc', 'POST /retail/return': 'doc',
  'POST /cash': 'cash', 'POST /wallet': 'voucher', 'POST /vouchers': 'voucher', 'POST /invoices': 'invoice',
}

/** 导出文件的默认名字；接口说明是一句话，直接当文件名太长 */
const FILES = {
  'GET /exchanges/export': '积分兑换单', 'GET /export/cash': '收付款和收支', 'GET /export/commission': '提成', 'GET /export/compare': '进销对比分析',
  'GET /export/docs': '单据', 'GET /export/fund-moves': '资金流水', 'GET /export/funds': '账户余额', 'GET /export/inventory': '进销存表',
  'GET /export/orders': '订单待交待收', 'GET /export/parties': '往来单位', 'GET /export/products': '商品', 'GET /export/profit': '经营利润',
  'GET /export/purchases': '进货统计', 'GET /export/sales': '销售统计', 'GET /export/sales-activity': '销售经营日报', 'GET /export/statement/{ref}': '对账单',
  'GET /export/stock': '库存', 'GET /export/stock-moves': '收发流水', 'GET /export/transfers': '资金调拨', 'GET /retail/export': '零售小票',
  'GET /line-import/template': '商品行导入模板', 'GET /return-import/template': '退货导入模板', 'GET /parties/template': '往来单位导入模板', 'GET /products/template': '商品导入模板',
}

const doc = JSON.parse(readFileSync(source, 'utf8'))
const out = {}
for (const [path, methods] of Object.entries(doc.paths)) {
  for (const [method, info] of Object.entries(methods)) {
    const op = `${method.toUpperCase()} ${path.replace(/^\/api/, '')}`
    const kind = RULES.find(([, hit]) => hit(op))[0]
    if (kind === 'blocked') continue
    const query = (info.parameters ?? []).filter((p) => p.in === 'query').map((p) => p.name)
    out[op] = { kind, name: info.summary, ...(query.length ? { query } : {}), ...(KEYED[op] ? { keyed: KEYED[op] } : {}), ...(kind === 'export' ? { file: FILES[op] } : {}) }
    if (kind === 'export' && !FILES[op]) throw new Error('给这个导出起个文件名：' + op)
  }
}
for (const op of Object.keys(KEYED)) if (out[op]?.kind !== 'write') throw new Error('清单里没有 ' + op)
const text = JSON.stringify(out, null, 1) + '\n'
if (process.argv.includes('--check')) {
  if (readFileSync(target, 'utf8') !== text) throw new Error('接口有变化，请运行 npm run operations 并核对 operations.json 的差异')
  console.log('接口清单与文档一致', Object.keys(out).length)
} else {
  writeFileSync(target, text)
  console.log('已写入', Object.keys(out).length, '个接口')
}
