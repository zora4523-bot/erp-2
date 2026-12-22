/** 本机设置：显示偏好和打印机配对，加密后存成一个文件。坏了就当没有，不影响记账。 */
import { randomUUID } from 'node:crypto'
import { closeSync, fsyncSync, mkdirSync, openSync, readFileSync, renameSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import type { SheetView } from './contract'
import { writeAll } from './files'
import type { Crypto } from './ledger'
import { Refused } from './ops'

export type SavedPair = { id: string; queue: string; driver: string; size: SheetView['size'] }
type Data = { prefs: Record<string, Record<string, string>>; pairs: SavedPair[] }

/** 页面可以记住的偏好：首页布局、打印设置、纸张、收银偏好、关掉的公告 */
const PREF = /^(paper$|notice:closed$|layout:|peripheral:|retail:pos-prefs:)/

export class Store {
  private data: Data = { prefs: {}, pairs: [] }
  private readonly file: string

  constructor(dir: string, private readonly crypto: Crypto) {
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    this.file = join(dir, 'settings.bin')
    try {
      const d = JSON.parse(crypto.decrypt(readFileSync(this.file)))
      if (d?.prefs && Array.isArray(d.pairs)) this.data = d
    } catch { /* 第一次用，或者坏了 */ }
  }

  private save() {
    const temp = this.file + '.tmp'
    rmSync(temp, { force: true })
    const fd = openSync(temp, 'wx', 0o600)
    try {
      writeAll(fd, this.crypto.encrypt(JSON.stringify(this.data)))
      fsyncSync(fd)
    } finally { closeSync(fd) }
    renameSync(temp, this.file)
  }

  prefs(scope: string): Record<string, string> { return { ...this.data.prefs[scope] } }

  setPref(scope: string, key: unknown, value: unknown) {
    if (!scope || typeof key !== 'string' || key.length > 200 || !PREF.test(key)) throw new Refused('不能保存这个设置')
    if (value !== null && (typeof value !== 'string' || value.length > 16 * 1024)) throw new Refused('设置内容太长')
    const mine = this.data.prefs[scope] ??= {}
    if (value === null) delete mine[key]
    else if (mine[key] === value) return
    else if (!(key in mine) && Object.keys(mine).length >= 200) throw new Refused('设置太多了')
    else mine[key] = value
    this.save()
  }

  get pairs() { return [...this.data.pairs] }

  addPair(queue: string, driver: string, size: SheetView['size']): SavedPair {
    const pair = { id: randomUUID(), queue, driver, size }
    this.data.pairs = [...this.data.pairs.filter((p) => !(p.queue === queue && p.size === size)), pair]
    this.save()
    return pair
  }

  dropPair(id: unknown) {
    this.data.pairs = this.data.pairs.filter((p) => p.id !== id)
    this.save()
  }
}
