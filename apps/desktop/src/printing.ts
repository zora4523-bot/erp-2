/**
 * 打印任务。预览和打印用主进程自己取的数据，页面只能说“打哪张、怎么排”，说不了内容。
 *
 * 一次任务只有一个结局：系统接了单（accepted）、用户取消（cancelled）、说不清（unknown）。
 * 系统对话框等多久都行；指定打印机直接打的，30 秒没有回音就转人工核对，之后再来的回音不算。
 * 接了单的货单只记一次打印次数，记没记上不清楚时也转人工，不重发。
 */
import { randomUUID } from 'node:crypto'
import type { PrintJob, Reply, SheetSource, SheetView } from './contract'
import { Broken, jsonOf } from './http'
import type { Ledger } from './ledger'
import { exact, Refused, text } from './ops'
import type { Session } from './session'

export type Outcome = 'accepted' | 'cancelled' | 'unknown'
type Deadline = (fn: () => void, delay: number) => () => void

const after: Deadline = (fn, ms) => {
  const id = setTimeout(fn, ms)
  return () => clearTimeout(id)
}

/** 迟到、重复的回调和已经中断的任务都改不了结论 */
export function dispatch(mode: PrintJob['mode'], submit: (done: (ok: boolean, reason: string) => void) => void, signal: AbortSignal, later: Deadline = after): Promise<Outcome> {
  return new Promise((resolve) => {
    let settled = false, stop = () => {}
    const finish = (outcome: Outcome) => {
      if (settled) return
      settled = true
      stop()
      signal.removeEventListener('abort', interrupt)
      resolve(outcome)
    }
    const interrupt = () => finish('unknown')
    if (signal.aborted) return interrupt()
    signal.addEventListener('abort', interrupt, { once: true })
    if (mode === 'direct') stop = later(interrupt, 30_000)
    try {
      submit((ok, why) => finish(ok ? 'accepted' : /^(?:print job cancell?ed|cancell?ed)$/i.test(why) ? 'cancelled' : 'unknown'))
    } catch { interrupt() }
  })
}

export const SIZES = ['a4', 'triple', 'r80', 'r58'] as const

export function parseSource(input: unknown): SheetSource {
  const s = exact(input, ['kind', 'ref', 'view'], '打印设置')
  if (!['doc', 'statement'].includes(s.kind as string) || typeof s.ref !== 'string' || !/^\d{1,18}$/.test(s.ref)) throw new Refused('打印设置不对')
  const v = exact(s.view, ['size', 'template', 'title', 'terms', 'footer', 'prices', 'debt', 'attributes', 'sizes', 'large', 'since', 'until', 'returns'], '打印设置')
  if (!SIZES.includes(v.size as any) || !['standard', 'simple', 'contract'].includes(v.template as string)) throw new Refused('打印设置不对')
  if (s.kind === 'statement' && v.size !== 'a4') throw new Refused('对账单只能打在 A4 纸上')
  for (const k of ['prices', 'debt', 'attributes', 'sizes', 'large', 'returns']) if (typeof v[k] !== 'boolean') throw new Refused('打印设置不对')
  text(v.title, 80, '抬头'), text(v.terms, 1000, '约定条款'), text(v.footer, 500, '页脚')
  if (s.kind === 'statement' && ![v.since, v.until].every((d) => typeof d === 'string' && /^\d{4}-\d\d-\d\d$/.test(d))) throw new Refused('对账日期不对')
  return { kind: s.kind as SheetSource['kind'], ref: s.ref, view: v as unknown as SheetView }
}

const MONEY_LINE = ['price', 'amount', 'rate', 'net', 'tax', 'tax_rate', 'tax_included', 'cost']
const MONEY_DOC = ['total', 'goods', 'discount', 'fee', 'paid', 'settled', 'open', 'tax', 'deposit', 'deposit_applied', 'redeem', 'cost', 'spare', 'expenses', 'money', 'payments']
/** 不上纸、随时会变的，不拿来判断单据变没变 */
const DOC = ['id', 'type', 'no', 'date', 'status', 'party_name', 'party_phone', 'party_address', 'party_kind', 'address', 'warehouse_name', 'to_warehouse_name', 'salesman_name', 'maker_name', 'approver_name', 'reason', 'note', 'masked',
  ...MONEY_DOC.filter((k) => !['cost', 'spare', 'expenses', 'money', 'payments', 'deposit'].includes(k)), 'party_balance']
const LINE = ['n', 'code', 'name', 'spec', 'unit', 'qty', 'gift', 'note', 'attributes', 'family', 'bundle', 'batches', 'serials', 'price', 'amount', 'rate']

/** 批号只印编号，进价之类的不带过去 */
const batches = (l: any) => (Array.isArray(l.batches) ? { ...l, batches: l.batches.map((b: any) => pick(b, ['batch'])) } : l)
const pick = (from: any, keys: string[]) => Object.fromEntries(keys.filter((k) => from[k] !== undefined).map((k) => [k, from[k]]))

/** 只留要印出来的。不打印价格时，金额、单价、欠款在这里就去掉，后面的窗口根本拿不到 */
export function sheetData(kind: SheetSource['kind'], raw: any, view: SheetView): any {
  if (kind === 'statement') {
    return { ...pick(raw, ['title', 'scoped', 'start', 'end', 'paid', 'discount', 'hidden_returns']), party: pick(raw.party, ['name', 'phone', 'kind']),
      settings: pick(raw.settings ?? {}, ['print_phone', 'print_address']), rows: raw.rows.map((r: any) => pick(r, ['date', 'name', 'no', 'brief', 'note', 'amount', 'after'])) }
  }
  const doc = pick(raw, DOC) as any, lines = raw.lines.map((l: any) => batches(pick(l, LINE)))
  if (!view.prices || raw.masked) {
    for (const k of [...MONEY_DOC, 'party_balance']) delete doc[k]
    for (const l of lines) for (const k of MONEY_LINE) delete l[k]
    doc.masked = true
  }
  if (!view.debt) delete doc.party_balance
  return { ...doc, lines }
}

type Held = { id: string; source: SheetSource; generation: number; scope: string; print: string; data: any; company: any }
export type Sheet = { source: SheetSource; data: any; company: any }
export type Queue = { name: string; key: string }

type Deps = {
  session: Session
  ledger: Ledger
  /** 画到只读的纸样窗口，再交给系统。返回之前调用方已经登记过 */
  paint(sheet: Sheet): Promise<{ send(mode: PrintJob['mode'], queue: string | undefined, done: (ok: boolean, why: string) => void): void; close(): void }>
  /** 配对还作不作数：打印机还在、驱动和端口没变、纸张一致 */
  paired(pair: string, size: SheetView['size']): Promise<Queue>
  confirm(sheet: Sheet, queue: string): Promise<boolean>
  changed(): void
}

export class Printing {
  private held: Held | null = null
  private running: AbortController | null = null
  private asked = 0

  constructor(private readonly d: Deps) {}

  get active() { return this.running !== null }

  private async load(source: SheetSource): Promise<{ data: any; company: any } | Reply> {
    const { session } = this.d
    const me = await session.me()
    if (me.status !== 200) return me
    if (!me.body.company) return { status: 403, body: { error: me.body.blocked ?? '请先选择企业' } }
    const v = source.view
    const path = source.kind === 'doc' ? `/api/docs/${source.ref}` : `/api/parties/${source.ref}/statement?` + new URLSearchParams({ since: v.since, until: v.until, returns: String(v.returns) })
    const raw = await session.call({ method: 'GET', path })
    const body = jsonOf(raw)
    if (raw.status !== 200 || !body) return { status: raw.status === 200 ? 502 : raw.status, body: { error: body?.error ?? '没有取到要打印的内容' } }
    const c = me.body.company, s = c.settings
    return {
      data: sheetData(source.kind, body, v),
      company: { name: c.name, settings: pick(s, ['print_title', 'print_phone', 'print_address', 'print_foot', 'headings']) },
    }
  }

  async preview(input: unknown): Promise<Reply> {
    if (this.running) return { status: 409, body: { error: '正在打印，请稍候' } }
    const source = parseSource(input)
    this.held = null
    const turn = ++this.asked
    const got = await this.load(source)
    if (turn !== this.asked) return changed('打印设置刚改过，请看新的预览')
    if ('status' in got) return got
    const held: Held = { id: randomUUID(), source, generation: this.d.session.generation, scope: this.d.session.scope, print: JSON.stringify(got), ...got }
    this.held = held
    return { status: 200, body: { id: held.id, data: got.data, company: got.company } }
  }

  cancel(id?: unknown) {
    if (id !== undefined && this.held?.id !== id) return
    this.asked++
    this.held = null
  }

  /** 锁屏、换企业、退出：等着的任务转人工核对，之后再来的回调不算 */
  abort() {
    this.held = null
    this.running?.abort()
  }

  async submit(id: unknown, input: unknown): Promise<Reply> {
    const j = exact(input, ['mode', 'pair', 'again', 'reason'], '打印方式') as PrintJob
    if (!['system', 'direct'].includes(j.mode) || (j.mode === 'direct') !== (typeof j.pair === 'string')) throw new Refused('打印方式不对')
    if ((j.again === undefined) !== (j.reason === undefined) || (j.reason !== undefined && !['paper', 'jam', 'faint', 'other'].includes(j.reason))) throw new Refused('补打要写明原来的任务和原因')
    if (this.running) return { status: 409, body: { error: '正在打印，请稍候' } }
    const held = this.held, { session, ledger } = this.d
    if (!held || held.id !== id || held.generation !== session.generation) return changed('预览已经失效，请重新核对后再打印')
    const { source } = held, target = `/${source.kind === 'doc' ? 'docs' : 'statement'}/${source.ref}`
    // 上一次没弄清楚的先核对，补打也不例外：核对完才知道该不该再打
    const before = ledger.blocking(held.scope, 'PRINT', target)
    if (before?.op === 'PRINT') return { status: 409, body: { error: '这张上次打印的结果还没核对，请先到“待核对”里核实出纸', code: 'unsettled', pending: before.id } }
    if (before) return { status: 409, body: { error: '这张单上次提交的结果还没核对，请先到“待核对”里核实', code: 'unsettled' } }
    if (j.again !== undefined) {
      const old = ledger.get(j.again, held.scope)
      if (!old || old.op !== 'PRINT' || old.target !== target || !['done', 'resolved'].includes(old.state)) throw new Refused('补打要写明原来的任务和原因')
    }
    const stop = this.running = new AbortController()
    let task: string | undefined, paper: Awaited<ReturnType<Deps['paint']>> | undefined
    try {
      // 放行前重新取一遍：权限、单据、抬头、页脚有任何变化，都要让人先看过
      const now = await this.load(source)
      if ('status' in now) return now
      if (JSON.stringify(now) !== held.print) {
        this.held = null
        return changed('单据或抬头刚有变化，已刷新预览，请核对后再打印')
      }
      const queue = j.mode === 'direct' ? await this.d.paired(j.pair!, source.view.size) : undefined
      const sheet = { source, data: now.data, company: now.company }
      if (queue && !(await this.d.confirm(sheet, queue.name))) return { status: 200, body: { result: 'cancelled' } }
      paper = await this.d.paint(sheet)
      if (stop.signal.aborted || held.generation !== session.generation) return changed('登录状态已改变，没有打印')
      task = ledger.open({ scope: held.scope, book: session.identity!.book, op: 'PRINT', title: source.kind === 'doc' ? '打印单据' : '打印对账单', target,
        result: source.kind === 'doc' ? { id: Number(source.ref), no: now.data.no } : undefined, ...(j.again ? { again: j.again, reason: j.reason } : {}) })
      const result = await dispatch(j.mode, (done) => paper!.send(j.mode, queue?.key, done), stop.signal)
      if (result === 'cancelled') {
        ledger.close(task, 'rejected')
        return { status: 200, body: { result } }
      }
      if (result === 'unknown' || held.generation !== session.generation) {
        ledger.close(task, 'unknown')
        return { status: 200, body: { result: 'unknown', task, error: '不能确定有没有打出来，请看看打印机。已列入“待核对”' } }
      }
      if (source.kind === 'statement') {
        ledger.close(task, 'done')
        return { status: 200, body: { result, task } }
      }
      return await this.record(task, source.ref)
    } catch (e) {
      if (task) ledger.close(task, 'unknown')
      throw e
    } finally {
      paper?.close()
      this.running = null
      this.d.changed()
    }
  }

  /** 接了单的货单记一次打印次数。只发一次 */
  private async record(task: string, ref: string): Promise<Reply> {
    const { session, ledger } = this.d
    const lost = () => {
      ledger.close(task, 'unknown')
      return { status: 200, body: { result: 'accepted' as const, task, error: '已交给打印机，但没有确认打印次数。请先看出纸，再到“待核对”里核实' } }
    }
    try {
      const raw = await session.call({ method: 'POST', path: `/api/docs/${ref}/act`, body: '{"do":"printed"}', timeout: 15_000 }, { write: true })
      const doc = jsonOf(raw)
      if (raw.status !== 200 || !doc) return lost()
      ledger.close(task, 'done')
      return { status: 200, body: { result: 'accepted', task, doc } }
    } catch (e) {
      if (e instanceof Broken) return lost()
      throw e
    }
  }
}

const changed = (error: string): Reply => ({ status: 409, body: { error, code: 'changed' } })
