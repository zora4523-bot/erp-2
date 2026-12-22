// An independent snapshot of the seven ERP 2 role defaults, distinct from the third-party reference.
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { runtime, req, sys, parse, project } from './runtime.mjs'
import { fixture, fresh, fromLab } from './fixture.mjs'
const all = 'print.cloud cash.approve doc.assign sale.view sale.edit sale.approve buy.view buy.edit buy.approve stock.view stock.edit stock.approve cash.view cash.edit product.edit customer.edit supplier.edit price.edit price.low credit.over report.view setting.edit member.edit log.view'
const presets = {
  owner:all,admin:all,
  manager:'sale.view sale.edit sale.approve buy.view buy.edit stock.view stock.edit stock.approve cash.view cash.edit customer.edit price.edit report.view',
  sales:'sale.view sale.edit customer.edit stock.view',
  buyer:'buy.view buy.edit stock.view product.edit supplier.edit price.edit',
  keeper:'stock.view stock.edit sale.view buy.view',
  finance:'sale.view buy.view stock.view cash.view cash.edit cash.approve report.view'
}
export const roles = Object.keys(presets)
export async function shopWithRoles() {
  // The lab grants 30 trial seats. Operator endpoints live in a separate service.
  const owner = fresh()
  const root = await fixture(owner,'岗位测试')
  const users = {owner}
  try {
    for (const role of roles.slice(1)) {
      const staff = fresh()
      await root.call('/members','POST',{...staff,role,name:'岗位'+role})
      users[role] = staff
    }
    return {users,root}
  } catch (e) { await root.close(); throw e }
}
export function expected(role) {
  const permissions = presets[role].split(' ').sort()
  const cost = ['owner','admin','buyer','finance'].includes(role)
  const own = role === 'sales'
  const can = name => permissions.includes(name)
  const links = ['/products','/messages','/pair','/devices','/directory','/organization']
  if (can('sale.view')) links.push('/docs/sale','/docs/sale_order','/docs/sale_return')
  if (can('buy.view')) links.push('/docs/purchase','/docs/purchase_order','/docs/purchase_return')
  if (can('sale.view') || can('customer.edit') || can('cash.view')) links.push('/parties/customer')
  if (can('buy.view') || can('supplier.edit') || can('cash.view')) links.push('/parties/supplier')
  if (can('stock.view')) links.push('/stock','/stock/lots','/stock/serials','/docs/assemble','/docs/disassemble','/labels','/docs/count','/docs/transfer','/docs/stock_in','/docs/stock_out')
  if (can('stock.edit')) links.push('/opening')
  if (can('cash.view')) links.push('/cash','/funds','/vouchers','/balances')
  if (can('log.view')) links.push('/logs')
  if (can('member.edit')) links.push('/members')
  if (can('setting.edit')) links.push('/settings','/numbering')
  if (role === 'owner') links.push('/books','/service')
  if (can('report.view')) {
    links.push('/reports/sales')
    if (!own) links.push('/reports/flow')
    if (cost) links.push('/reports/purchases')
    if (!own && cost && can('cash.view')) links.push('/reports/profit')
  }
  if (can('cash.view')) links.push('/funds/transfers')
  const sell = can('sale.view'), retail = sell && can('sale.edit'), trade = sell || (cost && can('buy.view'))
  if (sell) links.push('/retail','/retail/returns')
  if (retail && can('stock.view') && can('stock.edit')) links.push('/exchange')
  if (retail || (!own && can('product.edit') && can('price.edit'))) links.push('/product-kits')
  if (can('cash.view') && trade) links.push('/invoices')
  if (can('report.view')) {
    if (trade) links.push('/reports/orders')
    if (sell && can('buy.view') && cost) links.push('/reports/compare')
    if (sell) links.push('/reports/commission')
    if (!own && can('stock.view')) links.push('/reports/inventory')
  }
  // 维护价格表要两项权限和整个企业的范围，其余能看客户的岗位只有适用价查询。
  if (can('sale.view') || can('sale.edit') || can('customer.edit')) links.push('/customer-prices')
  return {permissions,cost,own,can,links:links.sort()}
}
async function audit(root,users) {
  const results = {}
  await root.call('/settings','PUT',{auto_approve:false,choose_preparer:true})
  const warehouse = (await root.call('/warehouses')).rows[0].id
  const party = (await root.call('/parties','POST',{name:'客户',kind:'customer'})).id
  const supplier = (await root.call('/parties','POST',{name:'供应商',kind:'supplier'})).id
  const product = (await root.call('/products','POST',{name:'商品',unit:'盒',buy_price:'2',retail_price:'8',min_price:'4',opening:[{warehouse,qty:'90',price:'2'}]})).id
  const fund = (await root.call('/funds')).rows[0].id
  const form = (type,price='8') => ({key:crypto.randomUUID(),type,warehouse,approve:false,lines:[{product,qty:'1',price}],
    ...({sale:{party},purchase:{party:supplier},stock_in:{reason:'opening'}}[type])})
  for (const role of roles) {
    const {run,port} = runtime(fromLab)
    const {permissions,cost,own,can,links} = expected(role)
    const checks = {}
    const verify = async (permission, url, method='GET', body, status=can(permission) ? 200 : 403) => {
      const res = await run(req(url,method,body))
      const data = parse(res)
      assert.equal(res.status,status,[role,permission,res.status,data?.error].join(' '))
      if (status === 409) assert.equal(data.code,'low')
      checks[permission] = {allowed:can(permission),status}
      return data
    }
    try {
      assert.equal((await run(sys('hello'))).status,200)
      assert.equal((await run(req('/login','POST',users[role]))).status,200)
      const {company} = parse(await run(req('/me')))
      const {member} = company
      assert.equal(company.id,root.id)
      assert.equal(member.role,role)
      assert.deepEqual(member.perms.slice().sort(),permissions)
      assert.equal(member.see_cost,cost)
      assert.equal(member.own_only,own)
      const actual = parse(await run(req('/products/'+product)))
      assert.equal(Object.hasOwn(actual,'buy_price'),cost)
      const when = '?since='+company.today+'&until='+company.today
      for (const [group,type] of [['sale','sale'],['buy','purchase'],['stock','stock_in']]) {
        await verify(group+'.view','/docs?type='+type)
        const draft = await verify(group+'.edit','/docs','POST',form(type))
        const ref = draft.id || (await root.call('/docs','POST',form(type))).id
        await verify(group+'.approve','/docs/'+ref+'/act','POST',{do:'approve'})
      }
      await verify('cash.view','/cash')
      const receipt = {type:'receive',party,funds:[{fund,amount:'1'}],approve:false}
      await verify('cash.edit','/vouchers','POST',{...receipt,key:crypto.randomUUID()})
      // A direct receipt is effective at once and takes the approval right as well.
      assert.equal((await run(req('/cash','POST',{key:crypto.randomUUID(),type:'receive',party,funds:[{fund,amount:'1'}]}))).status,can('cash.edit') && can('cash.approve') ? 200 : 403)
      const voucher = (await root.call('/vouchers','POST',{...receipt,key:crypto.randomUUID()})).id
      await verify('cash.approve','/vouchers/'+voucher+'/act','POST',{do:'approve'})
      await verify('print.cloud','/print/jobs')
      await verify('doc.assign','/docs','POST',{...form('sale'),prepared_by:root.account},can('doc.assign') ? 200 : 403)
      await verify('product.edit','/products','POST',{name:'商品'+role,unit:'件'})
      for (const kind of ['customer','supplier']) await verify(kind+'.edit','/parties','POST',{kind,name:kind+role})
      await verify('price.edit','/docs','POST',form('sale','7'),can('sale.edit') && can('price.edit') ? 200 : 403)
      if (role === 'buyer') {
        const purchase = await run(req('/docs','POST',{...form('purchase','7'),discount:'1'}))
        assert.equal(purchase.status,200)
        const detail = parse(await run(req('/docs/'+parse(purchase).id)))
        assert.equal(Number(detail.total),6)
      }
      await verify('price.low','/docs','POST',form('sale','1'),can('price.low') ? 200 : can('price.edit') && can('sale.edit') ? 409 : 403)
      await verify('credit.over','/parties','POST',{kind:'customer',name:'限额'+role,credit_limit:'75'})
      const report = await verify('report.view','/reports/sales'+when)
      if (can('report.view')) {
        assert.ok(report.rows.length > 0)
        for (const row of [report,...report.rows]) for (const field of ['cost','profit']) assert.equal(Object.hasOwn(row,field),cost)
      }
      await verify('setting.edit','/settings','PUT',{print_title:'测试企业'})
      await verify('member.edit','/members','POST',{...fresh(),name:'新成员'+role,role:'sales'})
      await verify('log.view','/logs')
      assert.deepEqual(Object.keys(checks).sort(),all.split(' ').sort())
      const reports = {}
      for (const name of ['purchases','profit','flow']) {
        const allowed = links.includes('/reports/'+name)
        const {status} = await run(req('/reports/'+name+when))
        assert.equal(status,allowed ? 200 : 403)
        reports['/reports/'+name] = {allowed,status}
      }
      const extension={}
      for (const [path,allowed] of [
        ['/transfers',can('cash.view')],['/retail/tickets',can('sale.view')],['/retail/picks?warehouse='+warehouse,can('sale.view')],
        ['/exchanges',links.includes('/exchange')],['/product-kits',links.includes('/product-kits')],
        ['/product-kits?active=false',!own&&can('product.edit')&&can('price.edit')],
        ['/products/batch/items',can('product.edit')&&!own],['/invoices?side=sales',can('cash.view')&&can('sale.view')],
        ['/reports/orders'+when,can('report.view')&&can('sale.view')],['/reports/compare'+when,links.includes('/reports/compare')],
        ['/reports/inventory'+when,links.includes('/reports/inventory')],['/reports/commission'+when,links.includes('/reports/commission')],
        ['/reports/sales-activity'+when,can('report.view')],['/customer-prices/tiers',!own && can('price.edit') && can('customer.edit')]
      ]){
        const reply=await run(req(path))
        const label=path.startsWith('/product-kits?')?'/product-kits?active=false':path.split('?')[0]
        assert.equal(reply.status,allowed?200:403,role+' '+label+' '+reply.status)
        extension[label]={allowed,status:reply.status}
      }
      assert.equal((await run(req('/logout','POST',{}))).status,200)
      results[role] = {cost,own,checks,reports,extension,links}
      console.log('PASS',role,Object.keys(checks).length,'permission scenarios')
    } finally { port.close() }
  }
  return results
}
if (import.meta.main) {
  const out = process.env.ERP_HARMONY_OUT || join(project,'.stage/results')
  mkdirSync(out,{recursive:true})
  const {root,users} = await shopWithRoles()
  try {
    const results = await audit(root,users)
    const summary = {suite:'Role defaults, actions and price visibility, Session/Transport with SDK doubles and real server',roles:results}
    writeFileSync(join(out,'roles.json'), JSON.stringify(summary,null,2)+'\n')
    console.log('PASS',roles.length,'roles ×',all.split(' ').length,'permissions, plus 3 report gates and 15 integration controls per role')
  } finally { await root.close() }
}
