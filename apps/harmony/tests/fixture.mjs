import { randomInt, randomUUID } from 'node:crypto'
import assert from 'node:assert/strict'
import { fromLab, read } from './runtime.mjs'

const port = process.env.ERP_LAB_PORT
if (!/^[1-9]\d{3,4}$/.test(port ?? '')) throw Error('Specify ERP_LAB_PORT for tests/lab.py on loopback')
const root = 'http://127.0.0.1:' + port + '/api'
const headers = { 'x-erp': '1', 'x-erp-platform': 'harmony', 'x-erp-app': '1', 'x-erp-version': '1.0.0' }
const server = await fetch(root + '/open',{headers,redirect:'error',signal:AbortSignal.timeout(5000)})
assert.equal(server.headers.get('x-erp-fixture'),'harmony-disposable','Requires isolated tests/lab.py')
assert.equal((await server.json()).harmony,1)
export { fromLab }
const source = read('../server/erp/demo.py')
const [,phone,password] = source.match(/await create_company\("(\d+)", "([^"]+)"/)
export const demo = { phone, password }
export const vendor = { phone: source.match(/VALUES \('(\d+)', '[^']+', \$1, true\)/)[1], password }
export const sales = { phone: source.match(/\("(\d+)", "[^"]+", "sales"\)/)[1], password }
export const fresh = () => ({phone:'15' + String(randomInt(1e9)).padStart(9,'0'),password:randomUUID().slice(-12)})
export async function fixture(user, company) {
  let tenant = 0
  const request = async (path, method = 'GET', body, token = '') => {
    const h = { ...headers, ...(token ? {authorization:'Bearer ' + token} : {}), ...(tenant ? {'x-erp-company':String(tenant)} : {}) }
    if (body !== undefined) h['content-type'] = 'application/json'
    const res = await fetch(root + path,{method,headers:h,body:JSON.stringify(body),redirect:'error',signal:AbortSignal.timeout(15000)})
    assert.equal(res.headers.get('x-erp-fixture'),'harmony-disposable')
    assert.equal(res.headers.get('set-cookie'), null)
    const data = await res.json()
    if (!res.ok) throw Error(method + ' ' + path + ' → ' + res.status + ' ' + data.error)
    return data
  }
  const session = await request(company ? '/signup' : '/login','POST',company ? {...user,company,name:'回归测试'} : user)
  const call = (path,method,body) => request(path,method,body,session.token)
  const me = await call('/me')
  tenant = me.company?.id ?? 0
  const observeOrder = async (path,mode) => {
    assert.ok(/^\/docs\/[1-9]\d*$/.test(path) && ['start','status'].includes(mode))
    const res=await fetch(root+path,{redirect:'error',signal:AbortSignal.timeout(15000),
      headers:{...headers,authorization:'Bearer '+session.token,'x-erp-company':String(tenant),'x-erp-lab-observe':mode}})
    assert.equal(res.headers.get('x-erp-fixture'),'harmony-disposable')
    assert.equal(res.status,200)
    assert.equal((await res.json()).lines.length,500)
    const trace=res.headers.get('x-erp-lab-trace')
    assert.ok(trace,'Start an isolated service with LAB_EDITOR_FAULTS=1')
    return JSON.parse(trace)
  }
  return { id:tenant, account:me.account.id, call, observeOrder, close: () => call('/logout','POST',{}) }
}
export async function tenants() {
  const first = fresh(), second = fresh()
  const a = await fixture(first,'鸿蒙一店'), b = await fixture(second,'鸿蒙二店')
  try {
    const {code} = await b.call('/members','POST',{phone:first.phone,name:'跨店员工',role:'sales'})
    assert.equal(code.length,6)
    return {first,second,a:a.id,b:b.id,code}
  } finally { await a.close(); await b.close() }
}
