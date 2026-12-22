import { readFileSync, writeFileSync, cpSync, copyFileSync, readdirSync, symlinkSync, existsSync, rmSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { resolve, join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from '../../web/node_modules/vite/dist/node/index.js'

const app = dirname(dirname(fileURLToPath(import.meta.url)))
const web = resolve(app, '../web')
const stage = join(app, '.stage')
const raw = join(app, 'entry/src/main/resources/rawfile')
const lab = process.argv[2] === 'lab'
const origin = lab ? 'http://127.0.0.1:18084' : process.env.ERP_HARMONY_ORIGIN
if (!lab && (process.argv[2] !== 'release' || !origin ||
  !/^https:\/\/(?=.{4,180}$)(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(:[1-9]\d{0,4})?$/.test(origin) ||
  new URL(origin).origin !== origin || ['.local', '.invalid', '.test', '.localhost'].some(v => new URL(origin).hostname.endsWith(v)))) {
  throw Error('Specify lab, or release with a fixed ERP_HARMONY_ORIGIN (HTTPS origin only).')
}
const bundle = lab ? 'com.erp2.harmony.integration.lab' : process.env.ERP_HARMONY_BUNDLE
if (!bundle || bundle.length > 128 || !/^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*){2,}$/.test(bundle) || (!lab && bundle.endsWith('.lab'))) {
  throw Error('Release requires ERP_HARMONY_BUNDLE')
}
const main = join(app, 'entry/src/main')
const src = join(stage, 'src')
rmSync(src, { recursive: true, force: true })
cpSync(join(web, 'src'), src, { recursive: true })
// Keep the four-client updater and foreign platform bindings out of the HarmonyOS module.
for (const file of ['android.ts','ios.ts','native.ts','native-file.ts','face.ts','mobile.tsx','update.ts',
  'api.ts','paper-image.ts','peripherals.ts','pages/computer-login.tsx']) rmSync(join(src,file))
copyFileSync(join(web, 'tsconfig.json'), join(stage, 'tsconfig.json'))
if (!existsSync(join(stage, 'node_modules'))) symlinkSync(join(web, 'node_modules'), join(stage, 'node_modules'), 'junction')
execFileSync('git', ['apply', '--directory=apps/harmony/.stage/src', 'apps/harmony/web/pages.patch'], { cwd: resolve(app, '../..'), env: { ...process.env, GIT_CEILING_DIRECTORIES: resolve(app, '../../..') } })
for (const file of readdirSync(join(app, 'web'))) if (/\.(tsx?|css)$/.test(file)) copyFileSync(join(app, 'web', file), join(src, file))
// Include license texts from the exact installed production dependencies in the About sheet.
const lock = JSON.parse(readFileSync(join(web, 'package-lock.json'))).packages
const notices = []
for (const [key, pkg] of Object.entries(lock)) {
  if (!key || pkg.dev) continue
  if (!/^node_modules\/(?:@[\w.-]+\/)?[\w.-]+$/.test(key)) throw Error('Review nested dependency: ' + key)
  const dir = join(web,key), name = key.slice('node_modules/'.length)
  if (JSON.parse(readFileSync(join(dir,'package.json'))).version !== pkg.version) throw Error('Run npm ci in apps/web')
  const file = readdirSync(dir).find(v => /^(?:mit-)?licen[sc]e(?:\.md|\.txt)?$/i.test(v))
  if (!file) throw Error('License missing: ' + name)
  notices.push({name:name+' '+pkg.version, text:readFileSync(join(dir,file),'utf8').trim()})
}
const about = {version:JSON.parse(readFileSync(join(app,'AppScope/app.json5'))).app.versionName,lab,notices}
writeFileSync(join(src,'about.ts'), 'export const about = ' + JSON.stringify(about) + '\n')
const workbooks = {}
const nativeRoutes = readFileSync(join(main, 'ets/core/Routes.ets'), 'utf8')
for (const [, path, params] of nativeRoutes.matchAll(/'GET ([^']+)': 'save\|([^']*)'/g)) workbooks[path] = params ? params.split(',') : []
writeFileSync(join(src,'workbooks.ts'), 'export const workbookFields: Record<string, string[]> = ' + JSON.stringify(workbooks) + '\n')
for (const item of readdirSync(src, { recursive: true })) {
  if (!/\.tsx?$/.test(item)) continue
  const text = readFileSync(join(src, item), 'utf8')
  if (/\b(?:localStorage|sessionStorage|location\.pathname|location\.href|history\.|fetch\(|window\.open\(|window\.print\(|BrowserRouter|target="_blank"|tel:|type="file"|href="\/)/.test(text))
    throw Error('Browser-only behavior in ' + item)
}
const bin = join(web, 'node_modules/.bin/tsc')
execFileSync(bin, ['--noEmit', '-p', stage], { cwd: stage, stdio: 'inherit', shell: process.platform === 'win32' })
await build({
  root: stage, configFile: false, publicDir: false, define: { 'process.env.NODE_ENV': '"production"' },
  build: {
    rolldownOptions: {
      onwarn(warning, warn) {
        // This is one entirely client-side bundle. React Query's SSR boundary has no counterpart.
        if (warning.code === 'MODULE_LEVEL_DIRECTIVE' && warning.message.includes('use client')) return
        warn(warning)
      },
    },
    target: 'chrome99', outDir: raw, emptyOutDir: true, cssCodeSplit: false, sourcemap: false,
    lib: { entry: join(src, 'main.tsx'), formats: ['iife'], name: 'ErpApp', fileName: () => 'app.js', cssFileName: 'app' }
  }
})
copyFileSync(join(app, 'web/index.html'), join(raw, 'index.html'))
copyFileSync(join(web, 'public/icon.svg'), join(raw, 'icon.svg'))
for (const icon of readdirSync(join(app, 'web/icons'))) copyFileSync(join(app, 'web/icons', icon), join(raw, icon))
writeFileSync(join(main, 'ets/core/Target.ets'), "export const ORIGIN = '" + origin + "'\nexport const LAB = " + lab +
  "\nexport const APP_ID = '" + bundle + "'\nexport const LAB_ORIGIN: string = '" + (lab ? 'http://127.0.0.1:18084' : '') + "'\n")
// Keep the emulator-only surface check completely out of release bytecode.
const guard = join(main, 'ets/pages/Startup.ets')
if (lab) copyFileSync(join(app,'entry/src/lab/ets/Startup.ets'), guard)
else writeFileSync(guard, "import { common, Want } from '@kit.AbilityKit'\n" +
  "export function identifyLaunch(_want: Want): void {}\n" +
  "export function allowRecovery(): boolean { return false }\n" +
  "export async function blankSurface(_ctx: common.UIAbilityContext, _confirm: boolean = false): Promise<boolean> { return false }\n")
const profile = join(app, 'AppScope/app.json5')
const manifest = JSON.parse(readFileSync(profile))
manifest.app.bundleName = bundle
writeFileSync(profile, JSON.stringify(manifest, null, 2) + '\n')
execFileSync(process.execPath, [join(app,'tools/check-build.mjs'),lab ? 'debug' : 'release', ...process.argv.slice(3)], {cwd:app,stdio:'inherit'})
console.log('Prepared', bundle, readdirSync(raw).join(' '))
