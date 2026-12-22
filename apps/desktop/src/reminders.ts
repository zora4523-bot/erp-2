/** 待办提醒。默认关着；开了以后运行期间每 30 分钟查一次，多了才提醒，不带单号和金额。 */
import { jsonOf } from './http'
import type { Session } from './session'

const EVERY = 30 * 60_000

export class Reminders {
  private timer: NodeJS.Timeout | null = null
  private batch = 0
  private last: Record<string, number> | null = null
  private scope = ''
  private busy = false

  constructor(private readonly session: Session, private readonly show: () => void, private readonly hide: () => void, private readonly every = EVERY) {}

  get on() { return this.timer !== null }

  start(): boolean {
    const who = this.session.identity
    if (!who) return false
    this.stop()
    this.scope = `${who.account}:${who.company}`
    const mine = this.batch
    this.timer = setInterval(() => void this.check(mine), this.every)
    this.timer.unref?.()
    void this.check(mine)
    return true
  }

  /** 关掉、换企业、锁屏、退出：停下来，撤掉还挂着的通知，忘掉上次的数 */
  stop() {
    this.batch++
    if (this.timer) clearInterval(this.timer)
    this.timer = null
    this.last = null
    this.hide()
  }

  private async check(mine: number) {
    if (this.busy) return
    this.busy = true
    try {
      const raw = await this.session.call({ method: 'GET', path: '/api/home/reminders' })
      if (mine !== this.batch) return
      if ([401, 402, 403, 409, 426].includes(raw.status)) return this.stop()
      const body = raw.status === 200 ? jsonOf(raw) : undefined
      if (!body) return             // 服务器忙，等下一轮
      if (body.scope !== this.scope) return this.stop()
      const now: Record<string, number> = body.counts ?? {}, old = this.last
      this.last = now
      const more = Object.entries(now).some(([k, n]) => n > (old?.[k] ?? 0))
      if (Object.values(now).every((n) => !n)) this.hide()
      else if (more) this.show()
    } catch { /* 断网，等下一轮 */ } finally { this.busy = false }
  }
}
