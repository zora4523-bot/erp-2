/** 会改数据的操作。先登记、只发一次、结果不明就停住等核对，任何情况下都不自动重发。 */
import { randomUUID } from 'node:crypto'
import type { Reply, SentFile } from './contract'
import { Broken, jsonOf, type Raw } from './http'
import type { Entry, Ledger } from './ledger'
import { OPS, Refused, resolve, type Call } from './ops'
import { reply, type Session } from './session'

const KEY = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})$/i

/** 服务器明确回绝、整笔回滚了的。其他情况一律算结果不明 */
const definite = (raw: Raw, body: any) => raw.status >= 400 && raw.status < 500 && raw.status !== 408 && body !== undefined

type Hooks = {
  /** 货单开始提交、被明确回绝、已经出结果 */
  draft: { sent(): void; back(): void; done(): void }
  changed(): void
}

export class Writes {
  private readonly handles = new Map<string, { op: string; generation: number }>()
  private readonly flying = new Set<string>()

  constructor(private readonly session: Session, private readonly ledger: Ledger, private readonly hooks: Hooks) {}

  /** 正在路上的写入。切企业、退出、关窗口前都要等它 */
  get active() { return this.flying.size }

  begin(op: unknown): Reply {
    if (typeof op !== 'string' || !Object.hasOwn(OPS, op) || !['write', 'quiet'].includes(OPS[op].kind)) throw new Refused('没有这个操作')
    if (!this.session.identity) return { status: 401, body: { error: '请先登录' } }
    if (this.handles.size > 200) this.handles.clear()
    const handle = randomUUID()
    this.handles.set(handle, { op, generation: this.session.generation })
    return { status: 200, body: { handle } }
  }

  discard(handle: unknown) {
    if (typeof handle === 'string') this.handles.delete(handle)
  }

  async submit(handle: unknown, args: unknown): Promise<Reply> {
    const intent = typeof handle === 'string' ? this.handles.get(handle) : undefined
    if (!intent) throw new Refused('这次操作已经提交过，请刷新后核对')
    this.handles.delete(handle as string)       // 一个句柄只用一次
    if (intent.generation !== this.session.generation) throw new Refused('登录状态已改变，请重新操作')
    const call = resolve(intent.op, ['write', 'quiet'], args)
    if (call.op === 'POST /docs/{ref}/act' && call.json?.do === 'printed') throw new Refused('打印次数由打印任务记录')
    if (call.rule.kind === 'quiet') return reply(await this.session.call({ method: call.method, path: call.path, body: call.body }))
    return this.send(call, { body: call.body })
  }

  /** 送文件：图片、导入、按表核对。只有导入会改数据，要登记 */
  async upload(op: unknown, args: unknown, file: SentFile, check: (kind: string, file: SentFile) => string): Promise<Reply> {
    const call = resolve(op, ['upload', 'import', 'check'], args)
    if (call.body !== undefined) throw new Refused('内容不对')
    const type = check(call.rule.kind, file)
    const body = new Uint8Array(file.bytes)
    if (call.rule.kind === 'import') return this.send(call, { body, type, timeout: 120_000 })
    return reply(await this.session.call({ method: call.method, path: call.path, body, type, timeout: 60_000 }))
  }

  private async send(call: Call, o: { body?: string | Uint8Array<ArrayBuffer>; type?: string; timeout?: number }): Promise<Reply> {
    const who = this.session.identity, scope = this.session.scope
    if (!who) return { status: 401, body: { error: '请先登录' } }
    const key = call.rule.keyed && typeof call.json?.key === 'string' ? (call.json.key as string) : undefined
    if (call.rule.keyed && !(key && KEY.test(key))) throw new Refused('缺少单据编号，请重新打开页面')
    const lane = `${scope}|${key ?? call.op + ' ' + call.target}`
    if (this.flying.has(lane)) return { status: 409, body: { error: '上一次还没有结果，请稍候', code: 'sending' } }
    const before = this.ledger.blocking(scope, call.op, call.target, key)
    if (before) {
      const found = await this.lookup(before)
      if (found) return found
      return { status: 409, body: { error: '上一次提交还没有结果，请到“待核对”里核实后再操作', code: 'unsettled', pending: before.id } }
    }
    this.flying.add(lane)
    const doc = call.op === 'POST /docs' || call.op === 'PUT /docs/{ref}'
    let id: string | undefined
    try {
      id = this.ledger.open({
        scope, book: who.book, op: call.op, title: call.rule.name, target: call.target,
        ...(key ? { key, kind: call.rule.keyed } : {}),
      })
      if (doc) this.hooks.draft.sent()
      const entry = this.ledger.get(id, scope)!
      let raw: Raw
      try {
        raw = await this.session.call({ method: call.method, path: call.path, ...o, timeout: o.timeout ?? 60_000 }, { write: true })
      } catch (e) {
        if (!(e instanceof Broken)) throw e
        if (e.why === 'redirect') return this.finish(id, 'rejected', doc, { status: 0, body: { error: e.message } })
        return await this.unsure(entry, doc)
      }
      const body = jsonOf(raw)
      if (raw.status >= 200 && raw.status < 300 && body !== undefined) return this.finish(id, 'done', doc, reply(raw), resultOf(body))
      if (body?.code === 'repeated' && Number.isSafeInteger(body.id)) return this.finish(id, 'done', doc, reply(raw), resultOf(body))
      if (definite(raw, body)) return this.finish(id, 'rejected', doc, reply(raw))
      return await this.unsure(entry, doc)
    } finally {
      this.flying.delete(lane)
      this.hooks.changed()
    }
  }

  private finish(id: string, state: 'done' | 'rejected', doc: boolean, out: Reply, result?: Entry['result']): Reply {
    this.ledger.close(id, state, result)
    if (doc) state === 'done' ? this.hooks.draft.done() : this.hooks.draft.back()
    return out
  }

  /** 没收到能信的答复。有编号的马上查两次，查到就当这次的结果；查不到不等于没存上，留给人核对 */
  private async unsure(entry: Entry, doc: boolean): Promise<Reply> {
    this.ledger.close(entry.id, 'unknown')
    if (doc) this.hooks.draft.done()
    if (entry.kind) {
      for (const pause of [400, 1600]) {
        await new Promise((r) => setTimeout(r, pause))
        const found = await this.lookup(entry)
        if (found) return found
      }
    }
    return { status: 0, body: { error: '没有收到服务器的结果，不知道存上没有。请到“待核对”里核实，不要重复提交', code: 'unsettled', pending: entry.id } }
  }

  /** 按原编号查。只有原来那个人在原来那家企业、原来那个账套里才查；查到了就结案 */
  async lookup(entry: Entry): Promise<Reply | null> {
    if (!entry.kind || !entry.key || this.session.scope !== entry.scope || this.session.identity?.book !== entry.book) return null
    let body: any
    try {
      const raw = await this.session.call({ method: 'POST', path: '/api/desktop/lookup', body: JSON.stringify({ kind: entry.kind, key: entry.key }), timeout: 8000 })
      body = raw.status === 200 ? jsonOf(raw) : undefined
    } catch { return null }
    if (body?.state !== 'found') return null
    this.ledger.close(entry.id, 'done', resultOf(body))
    this.hooks.changed()
    return { status: 200, body: { id: body.id, no: body.no, status: body.status, repeated: true } }
  }
}

function resultOf(body: any): Entry['result'] {
  return Number.isSafeInteger(body?.id) ? { id: body.id, ...(typeof body.no === 'string' ? { no: body.no } : {}) } : undefined
}
