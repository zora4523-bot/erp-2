// Windows x64 · 仅生成本机测试 MSIX。签名使用 Windows 证书存储，不导入或导出密钥。
import assert from 'node:assert/strict'
import { extractFile } from '@electron/asar'
import { createHash } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync, rmSync, copyFileSync, renameSync, readdirSync, statSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'
import { deflateSync, crc32 } from 'node:zlib'

const digest = file => createHash('sha256').update(readFileSync(file)).digest('hex')
const env = process.env
assert.equal(process.platform,'win32')
assert.equal(process.arch,'x64')
const sdk = resolve(env.ERP2_SDK_BIN)
const input = resolve(env.ERP2_ELECTRON_ZIP)
const thumb = env.ERP2_TEST_CERT
const pkg = JSON.parse(readFileSync('package.json'))
const manifest = readFileSync('packaging/AppxManifest.xml','utf8')
assert.ok(manifest.includes('Version="'+pkg.version+'.0"') && /^1[.]0[.][0-9]+$/.test(pkg.version))
assert.equal(pkg.devDependencies.electron,'45.8.2')
const original=digest('dist/app.asar')
execFileSync(process.execPath,['scripts/build.mjs'],{stdio:'inherit',windowsHide:true})
assert.equal(digest('dist/app.asar'), original, 'Build changed. Rerun win:check before signing.')
assert.deepEqual(JSON.parse(extractFile('dist/app.asar','package.json')), {
  name:pkg.name, version:pkg.version, license:pkg.license, main:'main.js'
}, 'Rebuild app.asar before packaging')
assert.equal(digest(input),'995589212d0daceb6e37e828dcc565765c343aba9bf2b7acbc4f912c8b1be3b3')
assert.match(thumb ?? '', /^[A-Fa-f0-9]{40}$/)
const staging = resolve('dist/package')
const outfile = resolve('dist/ERP2-Windows-Lab-'+pkg.version+'-x64.msix')
function run(cmd,args) { execFileSync(cmd,args,{stdio:'inherit',windowsHide:true}) }
rmSync(staging,{recursive:true,force:true})
mkdirSync(staging,{recursive:true})
run('tar.exe',['-xf',input,'-C',staging])
assert.equal(readFileSync(join(staging,'version'),'utf8').trim().replace(/^v/,''),'45.8.2')
renameSync(join(staging,'electron.exe'),join(staging,'ERP2Lab.exe'))
rmSync(join(staging,'resources','default_app.asar'),{force:true})
for (const f of readdirSync(join(staging,'locales'))) {
  if (!['zh-CN.pak','zh-TW.pak','en-US.pak'].includes(f)) rmSync(join(staging,'locales',f))
}
copyFileSync('dist/app.asar',join(staging,'resources/app.asar'))
copyFileSync('packaging/AppxManifest.xml',join(staging,'AppxManifest.xml'))
mkdirSync(join(staging,'Assets'),{recursive:true})

function uint(n){const b=Buffer.alloc(4);b.writeUInt32BE(n);return b}
function chunk(type,body) {
  const data=Buffer.concat([Buffer.from(type),body])
  return Buffer.concat([uint(body.length),data,uint(crc32(data))])
}
function tile(n) {
  const image=Buffer.alloc(n*(1+n*3))
  for(let y=0;y<n;y++)for(let x=0;x<n;x++) {
    const dx=Math.abs((x+.5)/n-.5),dy=Math.abs((y+.5)/n-.5)
    const lit=Math.max(dx,dy)<.34&&(Math.max(dx,dy)>.28||Math.min(dx,dy)<.026)
    image.writeUIntBE(lit ? 0x8debc9 : 0x122f37,y*(1+n*3)+1+x*3,3)
  }
  const header=Buffer.concat([uint(n),uint(n),Buffer.from([8,2,0,0,0])])
  return Buffer.concat([Buffer.from('89504e470d0a1a0a','hex'),chunk('IHDR',header),chunk('IDAT',deflateSync(image)),chunk('IEND',Buffer.alloc(0))])
}
for(const [name,n] of Object.entries({Store:50,Tile:150,Icon:44}))
  writeFileSync(join(staging,'Assets',name+'.png'),tile(n))

run(join(sdk,'makeappx.exe'),['pack','/d',staging,'/p',outfile,'/o'])
run(join(sdk,'signtool.exe'),['sign','/fd','SHA256','/sha1',thumb,'/s','My',outfile])
run(join(sdk,'signtool.exe'),['verify','/pa','/v',outfile])
const info={ version:pkg.version, runtime:digest(input), lock:digest('package-lock.json'),
  arch:process.arch, asar:digest('dist/app.asar'), msix:digest(outfile), bytes:statSync(outfile).size }
writeFileSync('dist/package-info.json',JSON.stringify(info,null,2))
console.log(info)
const limit=150*1048576
if (info.bytes>=limit*0.95) console.warn('MSIX exceeds 95% of 150 MiB budget, remaining bytes',limit-info.bytes)
assert.ok(info.bytes<=limit,'test MSIX exceeds 150 MiB budget')
