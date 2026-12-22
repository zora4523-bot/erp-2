/**
 * 存文件和读文件的规矩。只新建，从不覆盖；内容先完整写进本机暂存区，核对过再放到用户选的位置。
 * 用户选的完整路径不回传给页面。
 */
import { closeSync, constants, copyFileSync, existsSync, fsyncSync, linkSync, lstatSync, mkdirSync, openSync, readdirSync, readSync, realpathSync, rmSync, statSync, writeSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { basename, dirname, join, win32 } from 'node:path'
import { Refused, text } from './ops'

const MiB = 1024 * 1024
export const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const RESERVED = /^(con|prn|aux|nul|clock\$|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])$/i
const RISKY = /\.(exe|com|bat|cmd|scr|pif|js|jse|vbs|vbe|wsf|wsh|ps1|msi|msix|appx|appinstaller|lnk|url|hta|cpl|jar|reg|dll|xlsm|xlsb|xls|html?)\s*$/i

/** 文件名对不对。日期、版本里的点可以有，藏着第二个可执行后缀的不行 */
export function nameProblem(name: string, ext: string): string {
  if (!name.toLowerCase().endsWith('.' + ext)) return `文件名要以 .${ext} 结尾`
  const stem = name.slice(0, -ext.length - 1)
  if (!stem.trim() || name.length > 200) return '文件名太短或太长'
  if (/[<>:"/\\|?*\u0000-\u001f]/.test(name)) return '文件名里有不能用的字符'
  if (/^[ ]|[ .]$/.test(stem) || /[ .]$/.test(name)) return '文件名开头或结尾不能有空格和点'
  if (RESERVED.test(stem.split('.')[0].trim())) return '这个名字是 Windows 保留的，请换一个'
  if (RISKY.test(stem)) return '文件名里不能带其他程序的后缀'
  return ''
}

/** 路径能不能存。只收本机磁盘上的普通文件夹 */
export function pathProblem(path: string): string {
  if (/^[\\/]{2}/.test(path)) return '请选本机磁盘上的文件夹，不能直接存到网络位置'
  if (!/^[a-z]:[\\/]/i.test(path)) return '请选本机磁盘上的文件夹'
  if (path.slice(2).includes(':')) return '文件位置不对，请重新选择'
  if (win32.normalize(path) !== path.replace(/\//g, '\\') || path.split(/[\\/]/).slice(1).some((x) => /[ .]$/.test(x))) return '文件位置不对，请重新选择'
  return ''
}

/** 文件夹真实在哪里。映射的网络盘、联接和符号链接解析以后会露出原形 */
export function folderProblem(folder: string, windows = process.platform === 'win32'): string {
  let real: string
  try { real = realpathSync.native(folder) } catch { return '找不到这个文件夹，请重新选择' }
  if (windows && (/^[\\/]{2}/.test(real) || real.toLowerCase() !== win32.resolve(folder).toLowerCase())) return '这个文件夹连到了别处，请选本机磁盘上的普通文件夹'
  for (let at = folder, up = dirname(at); windows && at !== up; at = up, up = dirname(at)) if (lstatSync(at).isSymbolicLink()) return '这个文件夹连到了别处，请选本机磁盘上的普通文件夹'
  return statSync(folder).isDirectory() ? '' : '请选一个文件夹'
}

/** 在不在 OneDrive 的同步文件夹里。位置由 OneDrive 自己写在环境变量里 */
export function cloudFolder(folder: string, env: NodeJS.ProcessEnv = process.env): boolean {
  const at = win32.resolve(folder).toLowerCase() + '\\'
  return ['OneDrive', 'OneDriveCommercial', 'OneDriveConsumer'].some((k) => !!env[k] && at.startsWith(win32.resolve(env[k]!).toLowerCase() + '\\'))
}

export class Taken extends Error { constructor() { super('这个位置已经有同名文件，原来的文件没有动。请换个名字') } }

/** 登记过的暂存文件夹。启动时清掉上次留下的 */
export class Vault {
  constructor(private readonly dir: string) {
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    for (const f of readdirSync(dir)) if (/^export-[0-9a-f-]{36}\.tmp$/.test(f)) rmSync(join(dir, f), { force: true })
  }

  /** 写好、刷盘、关上，返回暂存文件 */
  stage(bytes: Uint8Array): string {
    const file = join(this.dir, `export-${randomUUID()}.tmp`)
    const fd = openSync(file, 'wx', 0o600)
    try {
      writeAll(fd, bytes)
      fsyncSync(fd)
    } catch (e) {
      closeSync(fd)
      rmSync(file, { force: true })
      throw e
    }
    closeSync(fd)
    return file
  }

  /**
   * 放到用户选的位置。同一块盘用硬链接一步到位，别人看不到写了一半的文件，也盖不掉已有的；
   * 别的盘、U 盘做不了链接，就独占新建再抄过去，抄完核对，不对就只删自己刚建的那个。
   */
  publish(staged: string, target: string, bytes: Uint8Array) {
    try {
      linkSync(staged, target)
      return
    } catch (e) {
      const code = (e as NodeJS.ErrnoException).code
      if (code === 'EEXIST') throw new Taken()
      if (!['EXDEV', 'EPERM', 'ENOTSUP', 'EOPNOTSUPP', 'ENOSYS', 'EISDIR', 'EINVAL', 'UNKNOWN', 'EACCES'].includes(code ?? '')) throw e
    }
    this.copy(staged, target, bytes)
  }

  /** 跨盘：暂存文件由 drop 统一删 */
  copy(staged: string, target: string, bytes: Uint8Array) {
    try {
      copyFileSync(staged, target, constants.COPYFILE_EXCL)
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code === 'EEXIST') throw new Taken()
      this.undo(target)
      throw e
    }
    try {
      const fd = openSync(target, 'r+')
      try { fsyncSync(fd) } finally { closeSync(fd) }
      if (!this.whole(target, bytes)) throw new Error('写到那个位置的内容不完整，已经删掉，请换个位置再试')
    } catch (e) {
      this.undo(target)
      throw e
    }
  }

  /** 边读边比，不把几十兆的文件再整份读进内存 */
  protected whole(target: string, bytes: Uint8Array): boolean {
    const fd = openSync(target, 'r'), part = Buffer.allocUnsafe(MiB)
    try {
      for (let at = 0; ;) {
        const n = readSync(fd, part)
        if (!n) return at === bytes.byteLength
        if (at + n > bytes.byteLength || part.compare(bytes, at, at + n, 0, n)) return false
        at += n
      }
    } finally { closeSync(fd) }
  }

  /** 写到一半断了（盘满、U 盘拔了）：删掉自己刚建的那个。删不掉就说清楚，别让人拿半截文件去用 */
  private undo(target: string) {
    try { rmSync(target, { force: true }) } catch { /* 下面再看还在不在 */ }
    let left = true
    try { left = existsSync(target) } catch { /* 查不了就当还在 */ }
    if (left || !existsSync(dirname(target))) throw new Error(`没有存完整，那个位置可能留着半个“${basename(target)}”，请删掉它，换个位置再试`)
  }

  drop(staged: string) { rmSync(staged, { force: true }) }
}

export function writeAll(fd: number, bytes: Uint8Array) {
  for (let at = 0; at < bytes.byteLength;) at += writeSync(fd, bytes, at, Math.min(MiB, bytes.byteLength - at))
}

/** 真的是工作簿：压缩包开头，里面有 Excel 必有的两个文件，结尾也完整 */
export function isWorkbook(bytes: Uint8Array): boolean {
  const b = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  if (b.length < 100 || b.readUInt32LE(0) !== 0x04034b50) return false
  const end = b.lastIndexOf(Buffer.from([0x50, 0x4b, 5, 6]))
  if (end < 0 || end + 22 > b.length) return false
  const from = b.readUInt32LE(end + 16), size = b.readUInt32LE(end + 12)
  if (from + size > end) return false
  const index = b.subarray(from, from + size)
  return index.includes('[Content_Types].xml') && index.includes('xl/workbook.xml')
}

/** 是哪种图片。只看头、尺寸和结尾，挡住明显不是图片的；真正解码在页面的沙箱里，主进程不解 */
export function imageType(bytes: Uint8Array): string {
  const b = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength), ascii = (from: number, to: number) => b.toString('latin1', from, to)
  if (b.length > 56 && b.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))) return ascii(12, 16) === 'IHDR' && b.readUInt32BE(16) > 0 && b.readUInt32BE(20) > 0 && b.lastIndexOf('IEND') > 32 ? 'image/png' : ''
  if (b.length > 100 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return b.lastIndexOf(Buffer.from([0xff, 0xd9])) > 2 ? 'image/jpeg' : ''
  if (b.length > 24 && ascii(0, 4) === 'RIFF' && ascii(8, 12) === 'WEBP') return b.readUInt32LE(4) + 8 <= b.length && /^VP8[ LX]$/.test(ascii(12, 16)) ? 'image/webp' : ''
  return ''
}

/** 页面交来的文件：只看内容，不信文件名和页面说的类型。返回该用的类型 */
export function checkUpload(kind: string, file: { name: unknown; bytes: unknown }): string {
  text(file?.name, 300, '文件名')
  if (!(file.bytes instanceof ArrayBuffer) || !file.bytes.byteLength) throw new Refused('文件是空的，请重新选择')
  const bytes = new Uint8Array(file.bytes)
  if (kind === 'upload') {
    const type = imageType(bytes)
    if (!type) throw new Refused('只能上传 JPEG、PNG 或 WebP 图片')
    if (bytes.byteLength > 2 * MiB) throw new Refused('图片太大，请选 2 MB 以内的')
    return type
  }
  if (bytes.byteLength > 8 * MiB) throw new Refused('文件太大，最多 8 MB，请分成几份导入')
  if (!isWorkbook(bytes)) throw new Refused('这不是 .xlsx 工作簿，请另存为 .xlsx 后再选')
  return XLSX
}

/** 给另存为对话框的默认名字：去掉不能用的字符 */
export function safeName(name: string, ext: string): string {
  const stem = basename(name).replace(new RegExp(`\\.${ext}$`, 'i'), '').replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/[ .]+$/, '').trim().slice(0, 100)
  const out = `${stem || '导出'}.${ext}`
  return nameProblem(out, ext) ? `导出.${ext}` : out
}
