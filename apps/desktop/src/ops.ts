/** 页面能点名的业务接口。清单由 scripts/operations.mjs 从接口文档生成，不在清单里的一律拒绝。 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Args } from './contract'

export type Kind = 'read' | 'query' | 'quiet' | 'write' | 'export' | 'image' | 'upload' | 'import' | 'check' | 'public' | 'identity'
export type Op = { kind: Kind; name: string; query?: string[]; keyed?: string; file?: string }

export const OPS: Record<string, Op> = JSON.parse(readFileSync(join(__dirname, 'operations.json'), 'utf8'))

/** 本机拒绝：没有发到服务器 */
export class Refused extends Error {
  constructor(message: string, readonly code = 'refused') { super(message) }
}

const MiB = 1024 * 1024
const LIMIT = { control: 16 * 1024, body: 2 * MiB }

function plainObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

/** 多出来的字段一律拒绝，免得以后悄悄多出一条通道 */
export function exact(value: unknown, allowed: string[], what = '参数'): Record<string, unknown> {
  if (!plainObject(value) || Object.keys(value).some((k) => !allowed.includes(k))) throw new Refused(what + '不对')
  return value
}

export function text(value: unknown, max: number, what = '参数'): string {
  if (typeof value !== 'string' || value.length > max) throw new Refused(what + '不对')
  return value
}

export type Call = { op: string; rule: Op; method: string; path: string; body?: string; json?: any; target: string }

/** 把“点名 + 参数”换成真正的请求。path 只许编号，query 只许文档里写过的条件 */
export function resolve(op: unknown, kinds: Kind[], input: unknown): Call {
  if (typeof op !== 'string' || !Object.hasOwn(OPS, op)) throw new Refused('没有这个操作')
  const rule = OPS[op]
  if (!kinds.includes(rule.kind)) throw new Refused('不能这样使用这个操作')
  const { path = {}, query = {}, body } = exact(input ?? {}, ['path', 'query', 'body']) as Args
  const [method, template] = op.split(' ')
  const names = [...template.matchAll(/\{(\w+)\}/g)].map((m) => m[1])
  exact(path, names, '编号')
  exact(query, rule.query ?? [], '查询条件')
  const target = template.replace(/\{(\w+)\}/g, (_, name: string) => {
    const v = path[name]
    if (typeof v !== 'string' || !/^[0-9A-Za-z_-]{1,64}$/.test(v)) throw new Refused('编号不对')
    return v
  })
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) params.set(k, text(v, LIMIT.control, '查询条件'))
  const search = params.toString()
  if (search.length > LIMIT.control) throw new Refused('查询条件太长')
  let json: any
  if (body !== undefined) {
    if (method === 'GET' || typeof body !== 'string') throw new Refused('内容不对')
    if (Buffer.byteLength(body) > LIMIT.body) throw new Refused('内容太大，请分批保存')
    try { json = JSON.parse(body) } catch { throw new Refused('内容不对') }
    if (!plainObject(json)) throw new Refused('内容不对')
    if (Array.isArray(json.lines) && json.lines.length > 500) throw new Refused('每张单最多 500 行，请分批开单')
  }
  return { op, rule, method, path: '/api' + target + (search ? '?' + search : ''), body: json === undefined ? undefined : JSON.stringify(json), json, target }
}
