import { rmSync, writeFileSync, mkdirSync, readFileSync, copyFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { build } from 'vite'
import { createPackage } from '@electron/asar'

const pkg = JSON.parse(readFileSync('package.json', 'utf8'))
const app = resolve('dist/app')
rmSync(app, {recursive:true, force:true})
rmSync('dist/app.asar', {force:true})
mkdirSync(app, { recursive: true })
execFileSync(process.execPath, ['node_modules/typescript/bin/tsc', '-p', 'tsconfig.json'], { stdio: 'inherit' })
rmSync('dist/app/ui.js')
await build({
  base: './', configFile: false, publicDir: false,
  build: { target: 'chrome140', outDir: 'dist/app/ui', emptyOutDir: true,
    rolldownOptions: { output: {entryFileNames: 'screen.js', assetFileNames: 'screen.[ext]'} } }
})
const { name, version, license } = pkg
writeFileSync('dist/app/package.json', JSON.stringify({name, version, license, main:'main.js'}))
mkdirSync('dist/app/licenses')
for (const dep of ['react', 'react-dom', 'scheduler', 'lucide-react']) {
  copyFileSync('node_modules/' + dep + '/LICENSE', 'dist/app/licenses/' + dep + '.txt')
}
copyFileSync('../../LICENSES/Apache-2.0.txt', 'dist/app/licenses/ERP2.txt')
await createPackage(app, 'dist/app.asar')
console.log('app.asar SHA-256',createHash('sha256').update(readFileSync('dist/app.asar')).digest('hex'))
