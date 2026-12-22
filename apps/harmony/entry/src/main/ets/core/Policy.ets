import { ROUTES } from './Routes'

export const PAGE = 'resource://rawfile/index.html'
export const LIMIT = 2 * 1024 * 1024
export const BLOCK = 48 * 1024
export const VERSION = 1
export const TRANSITIONS = ['/login', '/signup', '/choose', '/join', '/logout']

export interface RequestData {
  op: string
  method: string
  path: string
  body: string
}

export interface Frame {
  v: number
  epoch: number
  id: number
  part: number
  last: boolean
  data: string
}

export class Answer {
  next: number = -1
  status: number
  payload: string
  constructor(status: number, payload: string = '{}') {
    this.status = status
    this.payload = payload
  }
}

interface Failure { error: string; code: string }
export function fail(status: number, error: string, code: string = 'local'): Answer {
  const reason: Failure = { error: error, code: code }
  return new Answer(status, JSON.stringify(reason))
}

export function positive(id: number): boolean {
  return Number.isSafeInteger(id) && id > 0
}

export function permitted(request: RequestData): boolean {
  if (!request || Object.keys(request).sort().join() !== 'body,method,op,path' ||
      typeof request.path !== 'string' || typeof request.op !== 'string' ||
      typeof request.body !== 'string' || typeof request.method !== 'string' || request.path.length > 16384 ||
      request.body.length > LIMIT || request.op === 'internal') return false
  if (request.method === '') {
    return request.path === '' && ((['recall','remember'].includes(request.op) && request.body.length <= 1024 * 1024) ||
      (['hello', 'scan', 'quickLogin', 'options', 'minimize', 'stopPrint'].includes(request.op) &&
      request.body === '') || (['reminders', 'biometric', 'retain'].includes(request.op) && ['true', 'false'].includes(request.body)) ||
      (request.op === 'dial' && /^\+?[0-9 ()（）-]{3,30}(?:[转xX][0-9]{1,6})?$/.test(request.body) &&
        /^\+?[0-9]{3,18}$/.test(request.body.split(/[转xX]/)[0].replace(/[ ()（）-]/g, ''))) ||
      (request.op === 'print' && request.body.length <= 65536))
  }
  const parts = request.path.split('?')
  const path = parts[0]
  if (parts.length > 2) return false
  // Salespeople without an account have negative references. No other path accepts a sign.
  const person = /^\/salespeople\/-[1-9]\d{0,15}$/.test(path)
  if (!person && !/^\/[a-z-]+(?:\/(?:[a-z-]+|[1-9]\d{0,15}))*$/.test(path)) return false
  let pattern = person ? '/salespeople/{ref}' : path.replace(/\/[1-9]\d*/g, path.startsWith('/members/') ? '/{account}' : '/{ref}')
  if (pattern === '/customer-prices/customers/{ref}' || pattern === '/retail/points/{ref}') {
    pattern = pattern.replace('{ref}', '{party}')
  } else if (pattern.startsWith('/customer-prices/tiers/{ref}/')) {
    pattern = pattern.replace('{ref}', '{tier}').replace('{ref}', '{product}')
  }
  const key = request.method + ' ' + pattern
  const entry = ROUTES[key]
  if (!entry) return false
  const rule = entry.split('|')
  if (rule[0] !== request.op || request.op === 'image') return false
  if (parts.length === 2) {
    const allowed = rule[1].split(',')
    const seen: string[] = []
    for (const option of parts[1].split('&')) {
      const pair = option.split('=')
      if (pair.length !== 2 || !allowed.includes(pair[0]) || !pair[0] || seen.includes(pair[0]) ||
        !/^(?:[a-zA-Z0-9*+_.-]|%[a-fA-F0-9]{2})+$/.test(pair[1])) return false
      seen.push(pair[0])
    }
  }
  // Attachments belong to one kind of record. Product photos carry no purpose.
  if (key === 'POST /files' && parts.length === 2 && !/^purpose=[a-z_]{1,20}$/.test(parts[1])) return false
  if (request.op === 'photo') return request.body === 'album' || request.body === 'camera'
  if (request.method === 'GET' || request.op !== 'api' || request.method === 'DELETE') return !request.body
  if (request.body[0] !== '{' || !request.body.endsWith('}')) return false
  try {
    const obj = JSON.parse(request.body) as Record<string, string>
    if (key === 'POST /docs/{ref}/act') {
      return Object.keys(obj).length === 1 && ['approve','unapprove','void','close','reopen'].includes(obj['do'])
    }
    return true
  } catch { return false }
}

// At most one incomplete request per page. A complete message never keeps another request's bytes.
export class Receiver {
  private id: number = 0
  private part: number = 0
  private started: number = 0
  private pending: string = ''
  private last: number = 0

  reset(): void {
    this.id = 0
    this.part = 0
    this.pending = ''
  }

  read(frame: Frame, epoch: number, now: number): string | undefined {
    if (!frame || Object.keys(frame).sort().join() !== 'data,epoch,id,last,part,v' ||
      frame.v !== VERSION || frame.epoch !== epoch || !positive(frame.id) || frame.id <= this.last ||
      typeof frame.data !== 'string' || !frame.data.length || frame.data.length > BLOCK ||
      typeof frame.last !== 'boolean' || !Number.isInteger(frame.part) || frame.part < 0 || frame.part > 96) {
      throw new Error('Invalid frame')
    }
    if (frame.part === 0) {
      this.reset()
      this.started = now
      this.id = frame.id
    }
    if (this.id !== frame.id || frame.part !== this.part || this.pending.length + frame.data.length > LIMIT + 65536 ||
      now - this.started > 10000) {
      this.reset()
      throw new Error('Invalid sequence')
    }
    this.part++
    this.pending += frame.data
    if (!frame.last) return undefined
    const result = this.pending
    this.last = frame.id
    this.reset()
    return result
  }
}

export function scopePath(epoch: number, url: string): string {
  const start = 'resource://rawfile/photo/' + epoch.toString() + '/'
  const ref = url.substring(start.length)
  return url.startsWith(start) && /^[1-9]\d{0,15}$/.test(ref) ? '/files/' + ref : ''
}
