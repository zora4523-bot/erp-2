/** 专用 Windows 测试账户。每个模式都启动新进程，失败或无证据时以非零状态退出。 */
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { spawn, execFileSync } from 'node:child_process'
import { homedir } from 'node:os'
import { basename, join } from 'node:path'
import { existsSync, mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs'
import { setTimeout as pause } from 'node:timers/promises'
const dir = join(homedir(), 'ERP2-Sample-Results')
const exe = process.env.ERP2_LAB_EXE
assert.equal(process.platform,'win32')
assert.ok(exe && basename(exe)==='ERP2Lab.exe' && existsSync(exe))
const info=JSON.parse(readFileSync('dist/package-info.json','utf8'))
const installed=join(exe,'..','resources','app.asar')
assert.equal(createHash('sha256').update(readFileSync(installed)).digest('hex'),info.asar,'installed app.asar differs')
assert.equal(info.version,JSON.parse(readFileSync('package.json','utf8')).version)
const modes=process.argv.slice(2)
if (!modes.length) modes.push('check','missing','cold','memory')
function ps(script) {
  execFileSync('powershell.exe',['-NoProfile','-NonInteractive','-Command',"$ErrorActionPreference='Stop';"+script],{stdio:'inherit',windowsHide:true})
}
for (const mode of modes) {
  assert.ok(['check','cold','memory','direct','system','confirm','pdfcancel','missing','idle'].includes(mode))
  const summary=[]
  for (let i=0;i<(mode==='cold'?10:1);i++){
    const run=randomUUID().replaceAll('-','')
    const output=join(dir,run)
    mkdirSync(output,{recursive:true})
    const queue='ERP2-Lab-'+run
    const pair=`$q='${queue}';$file=Join-Path $env:USERPROFILE 'ERP2-Sample-Results\\${run}\\printed.pdf';`
    let child
    const now=Date.now()
    try {
      if(mode==='direct') {
        ps(pair+`
        if((Get-Printer -Name $q -ErrorAction SilentlyContinue) -or (Test-Path $file)){throw 'Test queue or file exists'}
        Add-PrinterPort -Name $file
        Add-Printer -Name $q -DriverName 'Microsoft Print To PDF' -PortName $file -Shared:$false
        `)
      }
      console.log(mode,run)
      const timeout={cold:20000, check:100000, memory:230000, system:180000,confirm:180000,pdfcancel:180000,missing:20000, direct:60000, idle:29200000}[mode]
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
      if(mode==='memory' || mode==='idle') {
        for(const sample of record.marks) assert.deepEqual(sample.missed,[])
      }
      assert.equal(record.electron,'45.8.2')
      record.asar=info.asar
      record.msix=info.msix
      if (mode==='direct') {
        const pdf=join(output,'printed.pdf')
        for(let i=0;i<80;i++) {
          if (existsSync(pdf) && readFileSync(pdf).includes('%%EOF')) break
          await pause(250)
        }
        assert.ok(readFileSync(pdf).includes('%%EOF'))
      }
      mkdirSync('dist/evidence',{recursive:true})
      for(const file of ['a4.pdf','statement.pdf','many.pdf','hidden.pdf','r58.pdf','r80.pdf','triple.pdf','printed.pdf','window.png','missing.png']) {
        if(existsSync(join(output,file))) copyFileSync(join(output,file),join('dist/evidence',file))
      }
      summary.push(record)
      for(let n=0;child.exitCode===null && n<80;n++) await pause(100)
      assert.equal(child.exitCode,0,'client did not exit cleanly')
      console.log(mode, i+1, 'OK', record.startToUsableMs ? record.startToUsableMs+'ms' : 'blocked as expected')
    } finally {
      if(child && child.exitCode===null) child.kill()
      if(mode==='direct') ps(pair+`
        $printer=Get-Printer -Name $q -ErrorAction SilentlyContinue
        if($printer -and $printer.PortName -eq $file){Remove-Printer -Name $q}
        if(Get-PrinterPort -Name $file -ErrorAction SilentlyContinue){Remove-PrinterPort -Name $file}
        if(Get-Printer -Name $q -ErrorAction SilentlyContinue){throw 'Test printer cleanup failed'}
      `)
    }
  }
  writeFileSync('dist/evidence/'+mode+'.json',JSON.stringify(summary,null,2))
}
