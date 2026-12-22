/**
 * 发出去的每一笔写入和打印，先记在这里再动手。断网、崩溃、强杀以后，靠它知道哪些结果还没弄清楚。
 *
 * 只记操作名、编号和时间，不记单据内容、金额和客户。整个文件用当前 Windows 用户的密钥加密。
 * 写法：独占新建临时文件、刷盘、把现用的挪成前代、再换上新的。打不开、解不开、版本不认识，一律停止写入，
 * 不悄悄新建一份空的，免得把“不知道”当成“没发生过”。
 */
import { closeSync, copyFileSync, existsSync, fsyncSync, mkdirSync, openSync, readFileSync, renameSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import type { Conclusion } from './contract'
import { writeAll } from './files'

export const SCHEMA = 1
const KEEP = 7 * 86_400_000

export type Crypto = { encrypt(text: string): Buffer; decrypt(data: Buffer): string }
export type State = 'sending' | 'unknown' | 'done' | 'rejected' | 'resolved'
export type Entry = {
  id: string
  /** 服务器、账号、企业、账套代次：只给原来那个人在原来那家看 */
  scope: string
  book: string
  op: string
  title: string
  target: string
  kind?: string
  key?: string
  /** 提交内容的摘要，只用来分清“同一份再点一次”和“改过又提交” */
  digest?: string
  at: string
  state: State
  result?: { id: number; no?: string }
  conclusion?: Conclusion
  closed?: string
  /** 打印：补打时记下原任务和原因 */
  again?: string
  reason?: string
  [extra: string]: unknown          // 以后的版本加的字段，原样留着
}
type File = { schemaVersion: number; entries: Entry[]; [extra: string]: unknown }

const ALIAS: Record<string, string> = { exchanges: 'docs', wallet: 'cash' }      // 兑换单就是一张货单，储值就是一笔收款

/** 动的是哪一个：单据 9 的修改、审核、打印都算“单据 9”。没有编号的操作按操作本身算 */
export function subject(op: string, target: string): string {
  const m = /^\/(.+?)\/(\d+)(?:\/|$)/.exec(target)
  return m ? `${ALIAS[m[1]] ?? m[1]}/${m[2]}` : `${op} ${target}`
}

export class Damaged extends Error {
  constructor() { super('本机的待核对记录打不开，已停止保存和打印。请按提示处理，或联系管理员') }
}

export class Ledger {
  private data: File = { schemaVersion: SCHEMA, entries: [] }
  damaged = false
  private readonly file: string
  private readonly prev: string
  private readonly temp: string

  constructor(private readonly dir: string, private readonly crypto: Crypto, private readonly now = () => Date.now()) {
    this.file = join(dir, 'pending.bin')
    this.prev = join(dir, 'pending.prev')
    this.temp = join(dir, 'pending.tmp')
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    this.load()
  }

  private load() {
    if (!existsSync(this.file)) {
      this.damaged = existsSync(this.prev)      // 现用的没了、前代还在：上次没写完就断了，不能当成新机器
      return
    }
    try { this.data = this.read(this.file) } catch {
      this.damaged = true
      return
    }
    const from = this.now() - KEEP
    const kept = this.data.entries.filter((e) => e.state === 'unknown' || Date.parse(e.closed ?? e.at) > from)
    this.settle({ ...this.data, entries: kept })
  }

  /** 读一份，上次退出时还在路上的都算结果不明 */
  private read(file: string): File {
    const data = JSON.parse(this.crypto.decrypt(readFileSync(file))) as File
    if (data.schemaVersion !== SCHEMA || !Array.isArray(data.entries) || data.entries.some((e) => typeof e?.id !== 'string' || typeof e.scope !== 'string' || typeof e.state !== 'string')) throw new Error('格式不对')
    return { ...data, entries: data.entries.map((e) => (e.state === 'sending' ? { ...e, state: 'unknown' } : e)) }
  }

  /** 结果已经发生了，记不进磁盘也要先在内存里认下来，下次存盘时一起写。磁盘上留着的旧状态只会更保守 */
  private settle(next: File) {
    try { this.save(next) } catch { this.data = next }
  }

  private save(next: File) {
    if (this.damaged) throw new Damaged()
    const bytes = this.crypto.encrypt(JSON.stringify(next))
    rmSync(this.temp, { force: true })
    const fd = openSync(this.temp, 'wx', 0o600)
    try {
      writeAll(fd, bytes)
      fsyncSync(fd)
    } finally { closeSync(fd) }
    if (existsSync(this.file)) copyFileSync(this.file, this.prev)
    renameSync(this.temp, this.file)
    this.data = next
  }

  private changed(id: string, patch: Partial<Entry>): File {
    return { ...this.data, entries: this.data.entries.map((e) => (e.id === id ? { ...e, ...patch } : e)) }
  }

  /** 动手之前登记。没写进磁盘就抛错，调用方不许往下做 */
  open(e: Pick<Entry, 'scope' | 'book' | 'op' | 'title' | 'target'> & Partial<Entry>): string {
    const id = randomUUID()
    this.save({ ...this.data, entries: [...this.data.entries, { ...e, id, at: new Date(this.now()).toISOString(), state: 'sending' }] })
    return id
  }

  /** 出了结果。存不了盘也马上生效；程序这时被关掉，下次启动会变成待核对 */
  close(id: string, state: Exclude<State, 'sending' | 'resolved'>, result?: Entry['result']) {
    this.settle(this.changed(id, { state, ...(result ? { result } : {}), ...(state === 'unknown' ? {} : { closed: new Date(this.now()).toISOString() }) }))
  }

  /** 人下的结论要真的存住，存不了就报错 */
  resolve(id: string, conclusion: Conclusion) {
    this.save(this.changed(id, { state: 'resolved', conclusion, closed: new Date(this.now()).toISOString() }))
  }

  get(id: string, scope: string): Entry | undefined {
    return this.data.entries.find((e) => e.id === id && e.scope === scope)
  }

  /** 这家企业里还没弄清楚的 */
  unsettled(scope: string): Entry[] {
    return this.data.entries.filter((e) => e.scope === scope && (e.state === 'unknown' || e.state === 'sending'))
  }

  /** 同一个编号，或者没有编号时同一个对象，上一次是不是还没弄清楚。对这个对象做的是哪种操作都算 */
  blocking(scope: string, op: string, target: string, key?: string): Entry | undefined {
    const mine = subject(op, target)
    return this.unsettled(scope).find((e) => (key ? e.key === key : !e.key && subject(e.op, e.target) === mine))
  }

  /** 这个编号是不是还用另一份内容提交过，而且那次不能肯定没存上 */
  altered(e: Entry): boolean {
    return this.data.entries.some((x) => x.id !== e.id && x.scope === e.scope && x.key === e.key && x.digest !== e.digest && x.state !== 'rejected')
  }

  /** 打不开时由人确认：坏文件改名留着，重新开始。前一代还打得开的话，把里面没弄清楚的接过来 */
  reset() {
    this.crypto.encrypt('')         // 本机加密这会儿用不了的话先报错，文件一个都不动
    let entries: Entry[] = []
    try { entries = this.read(this.prev).entries.filter((e) => e.state === 'unknown') } catch { /* 前一代也坏了，或者没有 */ }
    const mark = new Date(this.now()).toISOString().replace(/[:.]/g, '-')
    for (const [f, tag] of [[this.file, 'bin'], [this.prev, 'prev']] as const) if (existsSync(f)) renameSync(f, join(this.dir, `damaged-${mark}.${tag}`))
    this.damaged = false
    this.save({ schemaVersion: SCHEMA, entries })
  }
}
