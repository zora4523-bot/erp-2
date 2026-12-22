/**
 * 没提交的货单，只留在主进程内存里一份，锁屏、休眠或窗口崩溃后能接着写。
 * 最多留 30 分钟；换人、换企业、权限有任何变化都不还给页面。退出程序就没了，不写磁盘。
 */
import type { Draft, DraftInfo } from './contract'
import { exact, Refused, text } from './ops'
import { same, type Identity } from './session'

export const KINDS = ['sale', 'sale_order', 'sale_return', 'purchase', 'purchase_order', 'purchase_return', 'transfer', 'count', 'stock_in', 'stock_out', 'assemble', 'disassemble']
const LIFE = 30 * 60_000
const MAX = 2 * 1024 * 1024

type Clock = () => { steady: number; wall: number }
const clock: Clock = () => ({ steady: performance.now(), wall: Date.now() })

export class Drafts {
  private held: (Draft & { who: Identity; at: ReturnType<Clock>; lines: number }) | null = null
  private sending = false
  /** 锁屏以后要重新登录、逐项核对过才能取，取一次就没了 */
  private sealed: ReturnType<Clock> | null = null

  constructor(private readonly now: Clock = clock) {}

  update(input: unknown, who: Identity | null) {
    if (this.sealed) return         // 旧窗口迟到的内容
    const d = exact(input, ['kind', 'store', 'content'], '草稿')
    const kind = text(d.kind, 30), store = text(d.store, 300), content = d.content
    if (!who || !KINDS.includes(kind) || !store.startsWith('draft:') || typeof content !== 'string') throw new Refused('草稿不对')
    this.held = null
    if (Buffer.byteLength(content) > MAX) throw new Refused('这张单太大，本机暂存不下，请及时存草稿')
    let body: any
    try { body = JSON.parse(content) } catch { throw new Refused('草稿不对') }
    exact(body, ['key', 'head', 'lines', 'scans'], '草稿')
    if (!Array.isArray(body.lines) || body.lines.length > 500) throw new Refused('这张单超过 500 行，本机暂存不下，请及时存草稿')
    if (body.head) delete body.head.attachments
    this.held = { kind, store, content: JSON.stringify(body), who, at: this.now(), lines: body.lines.length }
    this.sending = false
  }

  clear() { if (!this.sealed) this.drop() }
  drop() {
    this.held = null
    this.sealed = null
    this.sending = false
  }

  /** 正在提交的那份不能再还给页面，免得同一张单开两次；被明确回绝了才放回来。锁屏以后才回来的结果也一样算 */
  sent() { this.sending = true }
  back() { this.sending = false }
  done() { if (this.sending) this.drop() }

  /** 锁屏、休眠、窗口崩溃。没有可留的就算了 */
  seal() {
    if (this.held) this.sealed ??= this.now()
  }

  /** 两只钟取走得多的；墙上时间倒退过说明被改了，也不算数 */
  private expired(): boolean {
    const now = this.now(), steady = now.steady - this.sealed!.steady, wall = now.wall - this.sealed!.wall
    return wall < -1000 || Math.max(steady, wall) > LIFE
  }

  private valid(who: Identity | null): boolean {
    if (!this.held || !this.sealed || this.sending) return false
    if (!who && !this.expired()) return false         // 还没选好企业，先留着
    if (this.expired() || !who || !same(who, this.held.who)) {
      this.drop()
      return false
    }
    return true
  }

  info(who: Identity | null): DraftInfo | null {
    return this.valid(who) ? { kind: this.held!.kind, lines: this.held!.lines, at: new Date(this.held!.at.wall).toISOString() } : null
  }

  take(who: Identity | null): Draft | null {
    if (!this.valid(who)) return null
    const { kind, store, content } = this.held!
    this.drop()
    return { kind, store, content }
  }
}
