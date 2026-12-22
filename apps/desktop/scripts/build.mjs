/**
 * 打出客户端的程序部分：dist/app 可以直接用 electron 打开，dist/app.asar 是装进安装包的同一份内容。
 *
 * 连哪台服务器在这里写死，装好以后改不了：
 *   ERP_WIN_CHANNEL  test（默认）或 release
 *   ERP_WIN_SERVER   服务器根地址。正式包必须是 https；测试包默认本机 http://127.0.0.1:8000
 *   ERP_WIN_UPDATE   .appinstaller 的 https 地址，提示升级时用浏览器打开它。可以不填
 */
import { createPackage } from '@electron/asar'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { copyFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { join, resolve } from 'node:path'

const here = fileURLToPath(new URL('..', import.meta.url)), web = resolve(here, '../web'), app = join(here, 'dist/app')
const pkg = JSON.parse(readFileSync(join(here, 'package.json'), 'utf8')), env = process.env
const channel = env.ERP_WIN_CHANNEL ?? 'test', release = channel === 'release'
const config = { channel, server: env.ERP_WIN_SERVER ?? (release ? '' : 'http://127.0.0.1:8000'), update: env.ERP_WIN_UPDATE ?? '', version: pkg.version }
const node = (cwd, ...args) => execFileSync(process.execPath, args, { cwd, stdio: 'inherit', windowsHide: true, env: { ...env, VITE_SERVER: '', VITE_SERVER_EDITABLE: '', VITE_DESKTOP: '1', ERP_WINDOWS_VERSION: pkg.version, ERP_WINDOWS_OUT: join(app, 'ui') } })

rmSync(app, { recursive: true, force: true })
rmSync(app + '.asar', { force: true })
mkdirSync(app, { recursive: true })
node(here, 'node_modules/typescript/bin/tsc', '-p', 'tsconfig.json')
// 地址不合规就到此为止，用的是运行时同一段检查
createRequire(import.meta.url)(join(app, 'config.js')).readConfig([], config)
node(web, 'node_modules/typescript/bin/tsc', '--noEmit')
node(web, 'node_modules/vite/bin/vite.js', 'build', '--logLevel', 'warn')
for (const f of ['manifest.json', 'webview-error.html', 'apple-touch-icon.png', 'icon-maskable-512.png', 'icon-192.png', 'icon-512.png']) rmSync(join(app, 'ui', f), { force: true })      // 只有网页和手机用

copyFileSync(join(here, 'src/operations.json'), join(app, 'operations.json'))
for (const f of ['tray.png', 'icon.png']) copyFileSync(join(here, 'assets', f), join(app, f))
writeFileSync(join(app, 'config.json'), JSON.stringify(config))
writeFileSync(join(app, 'package.json'), JSON.stringify({ name: pkg.name, version: pkg.version, license: pkg.license, main: 'main.js' }))
mkdirSync(join(app, 'licenses'))
copyFileSync(resolve(here, '../../LICENSES/Apache-2.0.txt'), join(app, 'licenses/ERP2.txt'))
await createPackage(app, app + '.asar')
console.log(`${channel} ${pkg.version} → ${config.server}\napp.asar SHA-256 ${createHash('sha256').update(readFileSync(app + '.asar')).digest('hex')}`)
