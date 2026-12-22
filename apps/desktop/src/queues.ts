/**
 * 打印机的驱动、端口和状态。Electron 在 Windows 上只给名字，其余向系统的打印服务要。
 * 用系统自带的 PowerShell 跑一段写死的查询，不带任何外来内容；读不到就当不能直接打，不猜。
 */
import { execFile } from 'node:child_process'
import { join } from 'node:path'

export type Detail = { driver: string; ready: boolean }

export const SCRIPT = [
  "$ErrorActionPreference='Stop'",
  '[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)',
  '$v=@{}',
  // 同一个驱动可以装几种架构，排好序连起来，每次查出来都一样
  "Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver|Sort-Object Name,PrinterEnvironment|ForEach-Object{$k='k'+$_.Name;$v[$k]=[string]$v[$k]+[string]$_.PrinterEnvironment+'='+[string]$_.DriverVersion+';'}",
  "ConvertTo-Json -Compress -InputObject @(Get-CimInstance -ClassName Win32_Printer|ForEach-Object{[pscustomobject]@{name=$_.Name;driver=$_.DriverName;version=$v['k'+$_.DriverName];port=$_.PortName;state=$_.PrinterState;error=$_.DetectedErrorState;status=$_.ExtendedPrinterStatus;offline=$_.WorkOffline}})",
].join(';')

/** 暂停、出错、卡纸、缺纸、纸有问题、离线、不可用、要人处理、开盖 */
const BAD = 0x1 | 0x2 | 0x8 | 0x10 | 0x40 | 0x80 | 0x1000 | 0x100000 | 0x400000
/** 上面那个状态有的新驱动一直报 0，再看另外两个。报“未知”的很多，不能当成坏了 */
const ERRORS = new Set([4, 6, 7, 8, 9, 10, 11])          // 缺纸、没碳粉、开盖、卡纸、离线、要维修、出纸盒满
const STOPPED = new Set([6, 7, 8, 9, 11])                // 停止、离线、暂停、出错、不可用

export function parse(out: string): Map<string, Detail> {
  const rows = JSON.parse(out)
  if (!Array.isArray(rows)) throw new Error('打印服务的答复看不懂')
  // 驱动、版本、端口有一样读不出来就不算认得它，不能直接打
  return new Map(rows.filter((r) => typeof r?.name === 'string' && [r.driver, r.version, r.port].every((x) => typeof x === 'string' && x)).map((r) => [
    r.name, { driver: JSON.stringify([r.driver, r.version, r.port]), ready: Number.isInteger(r.state) && !(r.state & BAD) && !ERRORS.has(r.error) && !STOPPED.has(r.status) && r.offline !== true },
  ]))
}

/** 名字 → 驱动和状态。不是 Windows 时返回 null */
export async function details(): Promise<Map<string, Detail> | null> {
  if (process.platform !== 'win32') return null
  const shell = join(process.env.SystemRoot ?? 'C:\\Windows', 'System32\\WindowsPowerShell\\v1.0\\powershell.exe')
  const out = await new Promise<string>((ok, no) => execFile(shell, ['-NoProfile', '-NonInteractive', '-Command', SCRIPT], { encoding: 'utf8', windowsHide: true, timeout: 15_000, maxBuffer: 4 * 1024 * 1024 }, (e, text) => (e ? no(e) : ok(text))))
  return parse(out)
}
