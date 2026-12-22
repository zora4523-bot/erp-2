/** 只在本机的几样：草稿、设置、打包配置、存文件和读文件 */
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync, rmSync, symlinkSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { crypto, folder, load, meOf } from './fake.mjs'

const { Drafts } = load('draft'), { Store } = load('store'), { readConfig, older } = load('config'), { identityOf } = load('session')
const files = load('files')

// ---------- 草稿 ----------

const who = identityOf(meOf()), MIN = 60_000
const draft = (more = {}) => ({ kind: 'sale', store: 'draft:sale', content: JSON.stringify({ key: 'k', head: { party: 1, attachments: ['x'] }, lines: [{ qty: '1' }], scans: [], ...more }) })
function held() {
  const at = { steady: 0, wall: Date.parse('2026-12-01') }, d = new Drafts(() => ({ ...at }))
  d.update(draft(), who)
  return { d, at }
}

test('锁屏后重新登录：同一个人、同样的权限才还，只还一次，附件不留', () => {
  const { d } = held()
  assert.equal(d.info(who), null)           // 没锁过屏，不问
  d.seal()
  assert.equal(d.info(null), null)          // 还没选好企业
  assert.deepEqual([d.info(who).kind, d.info(who).lines], ['sale', 1])
  assert.ok(!d.take(structuredClone(who)).content.includes('attachments'))
  assert.equal(d.take(who), null)
})

test('九项里变了任何一项都不还，而且当场毁掉', () => {
  const me = (company, member) => identityOf(meOf(7, { company: { ...meOf().company, ...company, member: { ...meOf().company.member, ...member } } }))
  for (const other of [{ ...who, account: 2 }, me({ id: 8 }), me({ generation: 4 }), me({ warehouses: [1] }), me({ warehouses: null }), me({}, { role: 'sales' }), me({}, { perms: ['a'] }), me({}, { see_cost: false }), me({}, { own_only: true }), me({}, { scopes: { customers: [1] } })]) {
    const { d } = held()
    d.seal()
    assert.equal(d.take(other), null, JSON.stringify(other))
    assert.equal(d.take(who), null)
  }
  const { d } = held()
  d.seal()
  assert.ok(d.take(me({ warehouses: [1, 2] }, { perms: ['a', 'b'] })))       // 只是顺序不同
})

test('过了 30 分钟、改过系统时间都不还', () => {
  for (const [steady, wall, ok] of [[29 * MIN, 29 * MIN, true], [31 * MIN, 31 * MIN, false], [5 * MIN, 120 * MIN, false], [31 * MIN, 0, false], [5 * MIN, -5 * MIN, false]]) {
    const { d, at } = held()
    d.seal()
    at.steady += steady, at.wall += wall
    assert.equal(!!d.take(who), ok, `${steady} ${wall}`)
  }
})

test('正在提交的那份不还，免得开两次；被回绝了可以还', () => {
  const a = held().d
  a.sent(), a.seal()
  assert.equal(a.take(who), null)
  const b = held().d
  b.sent(), b.back(), b.seal()
  assert.ok(b.take(who))
  // 提交到一半锁屏，结果随后才到：没存上就能接着写，存上了就不再问
  for (const [end, ok] of [['back', true], ['done', false]]) {
    const { d } = held()
    d.sent(), d.seal()
    assert.equal(d.info(who), null)
    d[end]()
    assert.equal(!!d.take(who), ok, end)
  }
})

test('锁屏以后旧窗口迟到的内容不算；太大、不是货单的不收', () => {
  const { d } = held()
  d.seal()
  d.update(draft({ lines: [] }), who)
  d.clear()
  assert.equal(d.info(who).lines, 1)
  const e = new Drafts()
  for (const bad of [draft({ lines: Array(501).fill({}) }), draft({ evil: 1 }), { ...draft(), kind: 'ticket' }, { ...draft(), store: 'token' }, { ...draft(), content: '[' }, { ...draft(), content: `{"lines":[],"key":"${'x'.repeat(2 << 20)}"}` }, { ...draft(), more: 1 }]) assert.throws(() => e.update(bad, who))
  assert.throws(() => e.update(draft(), null))
})

// ---------- 设置和配置 ----------

test('设置：只收名单里的，加密存盘，坏了当没有', (t) => {
  const dir = folder(t), a = new Store(dir, crypto)
  a.setPref('s', 'paper', 'r80')
  a.setPref('s', 'layout:7', '{}')
  a.setPref('s', 'layout:7', null)
  for (const [k, v] of [['token', 'x'], ['draft:sale', 'x'], ['paper', 'x'.repeat(20000)], ['paper', 1], [1, 'x']]) assert.throws(() => a.setPref('s', k, v))
  assert.throws(() => a.setPref('', 'paper', 'a4'))
  const p = a.addPair('HP', 'v1', 'a4')
  a.addPair('HP', 'v2', 'a4')
  assert.ok(!readFileSync(join(dir, 'settings.bin'), 'utf8').includes('paper'))
  const b = new Store(dir, crypto)
  assert.deepEqual([b.prefs('s'), b.prefs('other')], [{ paper: 'r80' }, {}])
  assert.equal(b.pairs.length, 1)
  b.dropPair(p.id), b.dropPair(b.pairs[0].id)
  assert.equal(b.pairs.length, 0)
  writeFileSync(join(dir, 'settings.bin'), 'bad')
  assert.deepEqual(new Store(dir, crypto).prefs('s'), {})
})

test('打包配置：正式包必须 HTTPS，运行参数换不了服务器；测试包只能换到本机', () => {
  const ok = { channel: 'release', server: 'https://erp.example', update: 'https://erp.example/w/erp.appinstaller', version: '1.0.0' }
  assert.equal(readConfig(['--server=http://127.0.0.1:9000'], ok).server, 'https://erp.example')
  for (const bad of [{ server: 'http://127.0.0.1:8000' }, { server: '' }, { channel: 'dev' }, { version: '1.0' }, { version: '0.1.0' }, { version: '1.0.65536' }, { update: 'http://erp.example' }, { update: 'https://' }]) assert.throws(() => readConfig([], { ...ok, ...bad }), JSON.stringify(bad))
  const lab = { ...ok, channel: 'test', server: 'http://127.0.0.1:8000' }
  assert.equal(readConfig(['--server=http://127.0.0.1:9000'], lab).server, 'http://127.0.0.1:9000')
  for (const bad of ['http://evil.example', 'https://evil.example', 'http://127.0.0.1:9000/x', 'http://127.0.0.1.evil.example:80']) assert.throws(() => readConfig(['--server=' + bad], lab), bad)
  assert.deepEqual([older('1.0.9', '1.0.10'), older('1.0.0', '1.0.0'), older('2.0.0', '1.9.9')], [true, false, false])
})

// ---------- 文件 ----------

test('文件名：保留名、藏着的程序后缀、尾部的点和空格都不行，中文和日期里的点可以', () => {
  for (const ok of ['商品资料.xlsx', '对账 2026.12.01-2026.12.31.xlsx', 'v1.2.xlsx']) assert.equal(files.nameProblem(ok, 'xlsx'), '', ok)
  for (const bad of ['CON.xlsx', 'com1.2026.xlsx', 'lpt¹.xlsx', '工资.exe.xlsx', '宏.xlsm.xlsx', 'a:b.xlsx', 'a/b.xlsx', '..\\a.xlsx', ' a.xlsx', 'a .xlsx', 'a..xlsx', '.xlsx', 'a.xls', 'a.xlsx ', 'x'.repeat(200) + '.xlsx']) assert.ok(files.nameProblem(bad, 'xlsx'), bad)
  assert.equal(files.safeName('甲/乙:对账单.xlsx', 'xlsx'), '乙_对账单.xlsx')
  assert.equal(files.safeName('CON', 'xlsx'), '导出.xlsx')
})

test('位置：只收本机磁盘，网络位置、数据流、相对路径不收', () => {
  assert.equal(files.pathProblem('C:\\Users\\店员\\桌面\\a.xlsx'), '')
  for (const bad of ['\\\\nas\\share\\a.xlsx', '\\\\?\\C:\\a.xlsx', '//nas/a.xlsx', 'a.xlsx', 'C:a.xlsx', 'C:\\a.xlsx:evil', 'C:\\a\\..\\b.xlsx', 'C:\\a.\\b.xlsx']) assert.ok(files.pathProblem(bad), bad)
})

test('存文件：内容完整才出现，已有的一个字节都不动，暂存的不留下', (t) => {
  const dir = folder(t), vault = new files.Vault(join(dir, 'v')), out = join(dir, '资料.xlsx'), bytes = Buffer.from('new content')
  const put = (v) => { const s = v.stage(bytes); try { v.publish(s, out, bytes) } finally { v.drop(s) } }
  put(vault)
  assert.deepEqual(readFileSync(out), bytes)
  writeFileSync(out, 'mine')
  assert.throws(() => put(vault), files.Taken)
  assert.equal(readFileSync(out, 'utf8'), 'mine')
  assert.deepEqual(readdirSync(join(dir, 'v')), [])
  vault.stage(bytes)
  writeFileSync(join(dir, 'v', 'other.txt'), 'x')
  new files.Vault(join(dir, 'v'))
  assert.deepEqual(readdirSync(join(dir, 'v')), ['other.txt'])
})

test('写到一半断了：删掉自己刚建的那个；删不掉或盘不在了要说清楚，别让人拿半截文件去用', (t) => {
  const dir = folder(t), bytes = Buffer.from('x'.repeat(3 << 20)), usb = join(dir, 'usb'), out = join(usb, '资料.xlsx')
  mkdirSync(usb)
  // 链接不了（跨盘），抄过去以后内容对不上
  class Bad extends files.Vault { whole(target, b) { assert.equal(super.whole(target, b), true); assert.equal(super.whole(target, Buffer.concat([b, b])), false); this.then?.(); return false } }
  const vault = new Bad(join(dir, 'v')), staged = join(dir, 'gone', 'x')
  const put = () => { const s = vault.stage(bytes); try { vault.copy(s, out, bytes) } finally { vault.drop(s) } }
  assert.throws(put, /已经删掉/)
  assert.equal(existsSync(out), false)
  vault.then = () => rmSync(usb, { recursive: true })
  assert.throws(put, /可能留着半个“资料.xlsx”/)
  assert.equal(existsSync(staged), false)
})

test('OneDrive 的同步文件夹认得出来', () => {
  const env = { OneDrive: 'C:\\Users\\店员\\OneDrive', OneDriveCommercial: 'D:\\OneDrive - 公司' }
  for (const yes of ['C:\\Users\\店员\\OneDrive', 'c:\\users\\店员\\onedrive\\桌面', 'D:\\OneDrive - 公司\\报表']) assert.equal(files.cloudFolder(yes, env), true, yes)
  for (const no of ['C:\\Users\\店员\\OneDrive2', 'C:\\Users\\店员\\文档', 'D:\\']) assert.equal(files.cloudFolder(no, env), false, no)
  assert.equal(files.cloudFolder('C:\\a', {}), false)
})

test('联接和符号链接的文件夹露出原形（按 Windows 的规矩查）', (t) => {
  const dir = folder(t), real = join(dir, 'real'), link = join(dir, 'link')
  mkdirSync(real)
  symlinkSync(real, link, 'junction')
  assert.ok(files.folderProblem(link, true))
  assert.ok(files.folderProblem(join(dir, 'none')))
  if (process.platform === 'win32') assert.equal(files.folderProblem(real), '')
})

test('选进来的文件只看内容：图片三种，工作簿要完整', () => {
  const buf = (b) => { const u = new Uint8Array(b); return u.buffer }
  const png = readFileSync(new URL('../assets/tray.png', import.meta.url)), webp = Buffer.from('UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA', 'base64')
  const jpeg = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0, 16]), Buffer.from('JFIF'), Buffer.alloc(120), Buffer.from([0xff, 0xd9])])
  assert.equal(files.checkUpload('upload', { name: '假的.jpg', bytes: buf(png) }), 'image/png')
  assert.deepEqual([webp, jpeg].map((b) => files.imageType(b)), ['image/webp', 'image/jpeg'])
  // 只有开头像、没有尺寸、没有结尾的都不算
  for (const bad of [Buffer.concat([png.subarray(0, 8), Buffer.alloc(100)]), png.subarray(0, png.length - 12), jpeg.subarray(0, -2), webp.subarray(0, 30)]) assert.equal(files.imageType(bad), '')
  for (const bad of [Buffer.from('<svg onload=alert(1)>'.padEnd(40)), Buffer.from('GIF89a'.padEnd(40)), Buffer.concat([png, Buffer.alloc(2 << 20)]), Buffer.alloc(0)]) assert.throws(() => files.checkUpload('upload', { name: 'a.png', bytes: buf(bad) }))
  const index = Buffer.from('....[Content_Types].xml....xl/workbook.xml....'), end = Buffer.alloc(22)
  end.writeUInt32LE(0x06054b50), end.writeUInt32LE(index.length, 12), end.writeUInt32LE(104, 16)
  const head = Buffer.alloc(104)
  head.writeUInt32LE(0x04034b50)
  const book = Buffer.concat([head, index, end])
  assert.equal(files.checkUpload('import', { name: 'a.xlsx', bytes: buf(book) }), files.XLSX)
  for (const bad of [book.subarray(0, 120), Buffer.concat([head, Buffer.alloc(index.length), end]), Buffer.from('id,name\n'.repeat(50))]) assert.throws(() => files.checkUpload('import', { name: 'a.xlsx', bytes: buf(bad) }))
  assert.ok(!existsSync('a.xlsx'))
})
