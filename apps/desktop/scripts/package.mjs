/**
 * 生成签名的 x64 MSIX，只能在 Windows 上跑。每次都重新构建，不用现成的 dist/app。
 *
 *   npm run win:package    测试包 ERP2.Windows.Test，可以和正式版同时装
 *   npm run win:release    正式包 ERP2.Windows，另外生成 .appinstaller
 *
 *   ERP_WIN_SERVER       服务器根地址。正式包必填 HTTPS
 *   ERP_WIN_UPDATE       .appinstaller 以后放在哪里（https://…/ERP2.appinstaller）。正式包必填，安装包和它放一起
 *   ERP_WIN_CERT         签名证书的指纹，证书在“当前用户\个人”里。私钥不进这个脚本
 *   ERP_WIN_PUBLISHER    证书的主题，和清单里的发布者必须一字不差。以后换证书也不能变，变了就覆盖不了旧版
 *   ERP_WIN_TIMESTAMP    RFC 3161 时间戳服务地址。正式包必填，没有它证书到期后安装包就失效
 *   ERP_WIN_SDK          makeappx、signtool 所在目录。不填就找本机装的 Windows SDK
 *   ERP_WIN_ELECTRON_ZIP 官方 Electron 压缩包。不填就下载，两种都核对摘要
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { copyFileSync, cpSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { downloadArtifact } from '@electron/get'
import { flipFuses, FuseV1Options as F, FuseVersion } from '@electron/fuses'

const LIMIT = 150 * 1024 * 1024
const env = process.env, release = process.argv.includes('--release')
const here = fileURLToPath(new URL('..', import.meta.url)), dist = join(here, 'dist'), staging = join(dist, 'package')
const read = (f) => JSON.parse(readFileSync(join(here, f), 'utf8'))
const digest = (f) => createHash('sha256').update(readFileSync(f)).digest('hex')
const run = (cmd, args, more = {}) => execFileSync(cmd, args, { cwd: here, stdio: 'inherit', windowsHide: true, ...more })
const need = (name, why) => { if (!env[name]) throw new Error(`请先设置 ${name}：${why}`); return env[name] }

assert.ok(process.platform === 'win32' && process.arch === 'x64', '只能在 x64 的 Windows 上打包')
const { version } = read('package.json'), electron = read('package.json').devDependencies.electron
const cert = need('ERP_WIN_CERT', '签名证书的指纹')
assert.match(cert, /^[0-9a-f]{40}$/i, '证书指纹是 40 位十六进制')
const publisher = release ? need('ERP_WIN_PUBLISHER', '签名证书的主题') : (env.ERP_WIN_PUBLISHER ?? 'CN=ERP2 Windows Test')
const server = release ? need('ERP_WIN_SERVER', '正式服务器的 HTTPS 根地址') : env.ERP_WIN_SERVER
const update = release ? need('ERP_WIN_UPDATE', '.appinstaller 的 HTTPS 地址') : env.ERP_WIN_UPDATE
const stamp = release ? need('ERP_WIN_TIMESTAMP', 'RFC 3161 时间戳服务地址') : env.ERP_WIN_TIMESTAMP
if (update) assert.ok(URL.canParse(update) && new URL(update).protocol === 'https:' && new URL(update).href === update && update.endsWith('.appinstaller'), 'ERP_WIN_UPDATE 要写成 https://…/名字.appinstaller')
assert.ok(/^[1-9]\d{0,4}(\.(0|[1-9]\d{0,4})){2}$/.test(version) && version.split('.').every((n) => n <= 65535), '版本号要写成 1.2.3，每段不超过 65535')
const id = release ? 'ERP2.Windows' : 'ERP2.Windows.Test', name = release ? '进销存' : '进销存 测试版'

let commit = env.ERP_WIN_COMMIT ?? ''
try {
  commit = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: here, encoding: 'utf8' }).trim()
  const dirty = execFileSync('git', ['status', '--porcelain'], { cwd: here, encoding: 'utf8' }).trim()
  if (dirty) assert.ok(!release, '正式包只能从提交过的代码打')
  if (dirty) commit += '+'
} catch (e) { if (release) throw e }

const sdk = env.ERP_WIN_SDK ?? (() => {
  const base = join(env['ProgramFiles(x86)'] ?? '', 'Windows Kits/10/bin')
  const all = existsSync(base) ? readdirSync(base).filter((v) => existsSync(join(base, v, 'x64/makeappx.exe'))).sort((a, b) => a.localeCompare(b, 'en', { numeric: true })) : []
  assert.ok(all.length, '没有找到 Windows SDK，请安装，或用 ERP_WIN_SDK 指明 makeappx 所在目录')
  return join(base, all.at(-1), 'x64')
})()

const zipName = `electron-v${electron}-win32-x64.zip`, sums = read('node_modules/electron/checksums.json')
const zip = env.ERP_WIN_ELECTRON_ZIP ? resolve(env.ERP_WIN_ELECTRON_ZIP) : await downloadArtifact({ version: electron, artifactName: 'electron', platform: 'win32', arch: 'x64', checksums: sums })
assert.equal(digest(zip), sums[zipName], 'Electron 压缩包和官方摘要对不上')

run(process.execPath, ['scripts/build.mjs'], { env: { ...env, ERP_WIN_CHANNEL: release ? 'release' : 'test', ...(server ? { ERP_WIN_SERVER: server } : {}), ERP_WIN_UPDATE: update ?? '' } })

// ---------- 摆好安装内容 ----------

rmSync(staging, { recursive: true, force: true })
mkdirSync(staging, { recursive: true })
run(join(env.SystemRoot ?? 'C:\\Windows', 'System32/tar.exe'), ['-xf', zip, '-C', staging])
assert.equal(readFileSync(join(staging, 'version'), 'utf8').trim().replace(/^v/, ''), electron)
rmSync(join(staging, 'resources/default_app.asar'), { force: true })
for (const f of readdirSync(join(staging, 'locales'))) if (!['zh-CN.pak', 'zh-TW.pak', 'en-US.pak'].includes(f)) rmSync(join(staging, 'locales', f))
copyFileSync(join(dist, 'app.asar'), join(staging, 'resources/app.asar'))
const exe = join(staging, 'ERP2.exe')
renameSync(join(staging, 'electron.exe'), exe)
// 装好以后不能再当 Node 用、不能调试、只认安装包里的程序
await flipFuses(exe, {
  version: FuseVersion.V1,
  [F.RunAsNode]: false, [F.EnableNodeOptionsEnvironmentVariable]: false, [F.EnableNodeCliInspectArguments]: false,
  [F.OnlyLoadAppFromAsar]: true, [F.GrantFileProtocolExtraPrivileges]: false,
})
cpSync(join(here, 'assets'), join(staging, 'Assets'), { recursive: true, filter: (f) => !f.endsWith('tray.png') })
const xml = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c])
const fill = (file, values) => readFileSync(join(here, 'packaging', file), 'utf8').replace(/\{(\w+)\}/g, (_, k) => { assert.ok(values[k], k); return xml(values[k]) })
writeFileSync(join(staging, 'AppxManifest.xml'), fill('AppxManifest.xml', { id, publisher, name, version: version + '.0' }))

// ---------- 打包、签名、核对 ----------

const file = `${release ? 'ERP2' : 'ERP2-Test'}-${version}-x64.msix`, msix = join(dist, file)
run(join(sdk, 'makeappx.exe'), ['pack', '/d', staging, '/p', msix, '/o'], { stdio: ['ignore', 'ignore', 'inherit'] })
run(join(sdk, 'signtool.exe'), ['sign', '/fd', 'SHA256', '/sha1', cert, '/s', 'My', ...(stamp ? ['/tr', stamp, '/td', 'SHA256'] : []), msix])
run(join(sdk, 'signtool.exe'), ['verify', '/pa', ...(release ? ['/tw'] : []), msix])
rmSync(staging, { recursive: true, force: true })
if (update) writeFileSync(join(dist, update.split('/').at(-1)), fill('ERP2.appinstaller', { id, publisher, version: version + '.0', update, msix: new URL(file, update).href }))

const info = { version, channel: release ? 'release' : 'test', server: read('dist/app/config.json').server, commit, electron, electronZip: digest(zip), lock: digest(join(here, 'package-lock.json')), webLock: digest(join(here, '../web/package-lock.json')), asar: digest(join(dist, 'app.asar')), msix: digest(msix), bytes: statSync(msix).size }
writeFileSync(join(dist, 'package-info.json'), JSON.stringify(info, null, 2))
console.log(info, `\n${msix}（${(info.bytes / 1048576).toFixed(1)} MiB）`)
assert.ok(info.bytes <= LIMIT, '安装包超过 150 MiB')
if (info.bytes > LIMIT * 0.95) console.warn(`注意：离 150 MiB 的上限只剩 ${((LIMIT - info.bytes) / 1048576).toFixed(1)} MiB`)
