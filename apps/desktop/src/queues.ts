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
  "Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver|ForEach-Object{$v[$_.Name]=[string]$_.DriverVersion}",
  "ConvertTo-Json -Compress -InputObject @(Get-CimInstance -ClassName Win32_Printer|ForEach-Object{[pscustomobject]@{name=$_.Name;driver=$_.DriverName;version=$v[$_.DriverName];port=$_.PortName;state=$_.PrinterState;offline=$_.WorkOffline}})",
].join(';')

/** 暂停、出错、卡纸、缺纸、纸有问题、离线、不可用、要人处理、开盖 */
const BAD = 0x1 | 0x2 | 0x8 | 0x10 | 0x40 | 0x80 | 0x1000 | 0x100000 | 0x400000

export function parse(out: string): Map<string, Detail> {
  const rows = JSON.parse(out)
  if (!Array.isArray(rows)) throw new Error('打印服务的答复看不懂')
  return new Map(rows.filter((r) => typeof r?.name === 'string' && typeof r.driver === 'string' && typeof r.port === 'string').map((r) => [
    r.name, { driver: JSON.stringify([r.driver, r.version ?? '', r.port]), ready: Number.isInteger(r.state) && !(r.state & BAD) && r.offline !== true },
  ]))
}

/** 名字 → 驱动和状态。不是 Windows 时返回 null */
export async function details(): Promise<Map<string, Detail> | null> {
  if (process.platform !== 'win32') return null
  const shell = join(process.env.SystemRoot ?? 'C:\\Windows', 'System32\\WindowsPowerShell\\v1.0\\powershell.exe')
  const out = await new Promise<string>((ok, no) => execFile(shell, ['-NoProfile', '-NonInteractive', '-Command', SCRIPT], { encoding: 'utf8', windowsHide: true, timeout: 15_000, maxBuffer: 4 * 1024 * 1024 }, (e, text) => (e ? no(e) : ok(text))))
  return parse(out)
}
