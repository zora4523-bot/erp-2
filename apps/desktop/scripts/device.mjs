/** 专用 Windows 测试账户。每个模式都启动新进程，失败或无证据时以非零状态退出。 */
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { spawn, execFileSync } from 'node:child_process'
import { homedir } from 'node:os'
import { basename, join, resolve } from 'node:path'
import { existsSync, mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs'
import { setTimeout as pause } from 'node:timers/promises'
const dir = join(homedir(), 'ERP2-Sample-Results')
const exe = process.env.ERP2_LAB_EXE
assert.equal(process.platform,'win32')
assert.ok(exe && basename(exe)==='ERP2Lab.exe' && existsSync(exe))
const info=JSON.parse(readFileSync('dist/package-info.json','utf8'))
const installed=join(exe,'..','resources','app.asar')
const hash=file=>createHash('sha256').update(readFileSync(file)).digest('hex')
const asar=hash(installed)
const path=resolve('dist','ERP2-Windows-Lab-'+info.version+'-x64.msix')
const msix=hash(path)
assert.equal(msix,info.msix,'signed MSIX differs')
assert.equal(asar,info.asar,'installed app.asar differs')
assert.equal(asar,hash('dist/app.asar'))
const reg=JSON.parse(execFileSync('powershell.exe',['-NoProfile','-NonInteractive','-Command',`
  $ErrorActionPreference='Stop'
  $x=@(Get-AppxPackage -Name ERP2.Windows.Stage1)
  if($x.Count -ne 1 -or $x[0].Status -ne 'Ok'){throw 'Registration not OK'}
  $sig=Get-AuthenticodeSignature -LiteralPath $env:ERP2_LAB_MSIX
  if($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -ne $x[0].Publisher){throw 'Signer mismatch'}
  $x[0] | Select-Object PackageFullName,Publisher,InstallLocation,@{n='Signer';e={$sig.SignerCertificate.Thumbprint}} |
    ConvertTo-Json -Compress`],{windowsHide:true,encoding:'utf8',env:{...process.env,ERP2_LAB_MSIX:path}}))
assert.equal(resolve(exe).toLowerCase(),join(reg.InstallLocation,'ERP2Lab.exe').toLowerCase())
assert.equal(reg.Publisher,'CN=ERP2 Windows Stage1 Lab')
assert.ok(reg.PackageFullName.startsWith('ERP2.Windows.Stage1_'+info.version+'.0_x64__'))
assert.match(reg.Signer,/^[0-9a-f]{40}$/i)
assert.equal(info.version,JSON.parse(readFileSync('package.json','utf8')).version)
const modes=process.argv.slice(2)
if (!modes.length) modes.push('check','missing','cold','memory')
function ps(script,file) {
  execFileSync('powershell.exe',['-NoProfile','-NonInteractive','-Command',"$ErrorActionPreference='Stop';"+script],{stdio:'inherit',windowsHide:true,env:{...process.env,ERP2_LAB_PDF:file}})
}
for (const mode of modes) {
  const direct=['direct','directmany','directhidden','directstatement'].includes(mode)
  assert.ok(direct || ['check','cold','memory','windows','system','confirm','pdfcancel','missing','idle'].includes(mode))
  const summary=[]
  for (let i=0;i<(mode==='cold'?10:1);i++){
    const run=randomUUID().replaceAll('-','')
    const output=join(dir,run)
    mkdirSync(output,{recursive:true})
    const queue='ERP2-Lab-'+run
    const pdf=join(output,'printed.pdf')
    const pair=`$q='${queue}';$file=$env:ERP2_LAB_PDF;`
    let child
    let portCreated=false
    const now=Date.now()
    try {
      if(direct) {
        ps(pair+`
        if((Get-Printer -Name $q -ErrorAction SilentlyContinue) -or (Test-Path $file) -or
          (Get-PrinterPort -Name $file -ErrorAction SilentlyContinue)){throw 'Test queue, port or file exists'}
        Add-PrinterPort -Name $file
        `,pdf)
        portCreated=true
        ps(pair+"Add-Printer -Name $q -DriverName 'Microsoft Print To PDF' -PortName $file -Shared:$false",pdf)
      }
      console.log(mode,run)
      const timeout=direct?60000:{cold:20000, check:100000, memory:230000, windows:360000, system:180000,confirm:180000,pdfcancel:180000,missing:20000, idle:29200000}[mode]
      child=spawn(exe,['--sample='+mode+'-'+run],{stdio:'inherit'})
      child.once('error', e=>console.error(e.message))
      const result=join(output,'result.json')
      while(!existsSync(result) && Date.now()-now<timeout) {
        if (child.exitCode!==null && Date.now()-now>3000) break
        await pause(mode==='idle'?5000:250)
      }
      assert.ok(existsSync(result),'no result: exit='+child.exitCode)
      await pause(200)
      const record=JSON.parse(readFileSync(result,'utf8'))
      assert.equal(record.run,run)
      assert.equal(record.mode,mode)
      assert.equal(record.ok,true,record.message)
      assert.equal(record.packaged,true)
      assert.equal(record.store,true,'expected installed MSIX identity')
      assert.equal(record.version,JSON.parse(readFileSync('package.json')).version)
      if(mode==='memory' || mode==='idle' || mode==='windows') {
        for(const sample of record.marks) assert.deepEqual(sample.missed,[])
      }
      assert.equal(record.electron,'45.8.2')
      assert.deepEqual(record.identity,{packageFullName:reg.PackageFullName,publisher:reg.Publisher,
        executable:'ERP2Lab.exe',matchesInstallLocation:true})
      Object.assign(record,{asar,msix,signer:reg.Signer})
      if (direct) {
        let complete=false
        for(let i=0;i<80;i++) {
          try {
            const file=readFileSync(pdf)
            complete=file.subarray(0,5).toString()==='%PDF-' && file.subarray(-1024).includes('%%EOF')
            if(complete) break
          } catch(e) {
            if(!['ENOENT','EBUSY','EACCES','EPERM'].includes(e.code)) throw e
          }
          await pause(250)
        }
        assert.ok(complete,'PDF missing, incomplete or still locked')
      }
      mkdirSync('dist/evidence',{recursive:true})
      for(const file of ['a4.pdf','statement.pdf','many.pdf','hidden.pdf','r58.pdf','r80.pdf','triple.pdf','printed.pdf','window.png','missing.png']) {
        const target=file==='printed.pdf' && direct && mode!=='direct' ? mode+'.pdf' : file
        if(existsSync(join(output,file))) copyFileSync(join(output,file),join('dist/evidence',target))
      }
      summary.push(record)
      for(let n=0;child.exitCode===null && n<80;n++) await pause(100)
      assert.equal(child.exitCode,0,'client did not exit cleanly')
      console.log(mode, i+1, 'OK', record.startToUsableMs ? record.startToUsableMs+'ms' : 'blocked as expected')
    } finally {
      if(child && child.exitCode===null) child.kill()
      if(portCreated) ps(pair+`
        $printer=Get-Printer -Name $q -ErrorAction SilentlyContinue
        if($printer -and $printer.PortName -eq $file){Remove-Printer -Name $q}
        if(Get-PrinterPort -Name $file -ErrorAction SilentlyContinue){Remove-PrinterPort -Name $file}
        if((Get-Printer -Name $q -ErrorAction SilentlyContinue) -or
          (Get-PrinterPort -Name $file -ErrorAction SilentlyContinue)){throw 'Test printer cleanup failed'}
      `,pdf)
    }
  }
  writeFileSync('dist/evidence/'+mode+'.json',JSON.stringify(summary,null,2))
}
