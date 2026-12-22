import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  maskPhone,
  matchesCompanyScope,
  resolveCompanyPurpose,
  resolveCompanySubKind,
  validateCompanyAction,
  validateConfigUpdate,
  vendorAccountOpPath,
  vendorAccountPath,
  vendorAccountsPath,
  vendorAuditPath,
  vendorCompaniesPath,
  vendorCompanyActionPath,
  vendorCompanyLedgerPath,
  vendorCompanyPath,
  vendorConfigHistoryPath,
  vendorConfigItemPath,
  vendorConfigPath,
  vendorOverviewPath,
  vendorPasswordPath,
} from '../src/vendor/api.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const vendorDir = path.resolve(here, '../src/vendor')

test('运营后台接口路径严格对齐契约', () => {
  assert.equal(vendorOverviewPath(), '/vendor/overview')
  assert.equal(vendorCompaniesPath({ q: ' 测试 ', page: 2, size: 10 }), '/vendor/companies?q=%E6%B5%8B%E8%AF%95&page=2&size=10')
  assert.equal(vendorCompanyPath(42), '/vendor/companies/42')
  assert.equal(vendorCompanyActionPath(42), '/vendor/companies/42/action')
  assert.equal(vendorCompanyLedgerPath(42), '/vendor/companies/42/ledger')

  assert.equal(vendorAccountsPath({ q: '138', disabled: '1', page: 3, size: 20 }), '/vendor/accounts?q=138&disabled=1&page=3&size=20')
  assert.equal(vendorAccountPath(7), '/vendor/accounts/7')
  assert.equal(vendorAccountOpPath(7, 'name'), '/vendor/accounts/7/name')
  assert.equal(vendorAccountOpPath(7, 'disable'), '/vendor/accounts/7/disable')
  assert.equal(vendorAccountOpPath(7, 'revoke'), '/vendor/accounts/7/revoke')
  assert.equal(vendorAccountOpPath(7, 'unlock'), '/vendor/accounts/7/unlock')
  assert.equal(vendorPasswordPath(), '/vendor/password')

  assert.equal(
    vendorAuditPath({ q: '续期', action: 'renew', company: '42', account: '7', page: 1, size: 20 }),
    '/vendor/audit?q=%E7%BB%AD%E6%9C%9F&action=renew&company=42&account=7&page=1&size=20',
  )

  assert.equal(vendorConfigPath(), '/vendor/config')
  assert.equal(vendorConfigItemPath('signup.enabled'), '/vendor/config/signup.enabled')
  assert.equal(vendorConfigHistoryPath('signup.enabled'), '/vendor/config/signup.enabled/history')
})

test('手机号脱敏展示正确', () => {
  assert.equal(maskPhone('13812345678'), '138****5678')
  assert.equal(maskPhone('138****5678'), '138****5678')
  assert.equal(maskPhone('12345'), '12345')
  assert.equal(maskPhone(''), '')
})

test('企业用途与测试/试用视图过滤准确', () => {
  const customer = { id: 1, name: '客户A', owner_name: '甲', phone: '13800000001', seats: 5, expires: '2027-01-01', frozen: false, note: '', trial: false, plan: '标准版', purpose: 'customer', sub_kind: 'paid', created_at: '2026-01-01' }
  const testCo = { ...customer, id: 2, name: '测试B', purpose: 'test', sub_kind: 'trial', trial: true }
  const demoCo = { ...customer, id: 3, name: '演示C', purpose: 'demo', sub_kind: 'internal', trial: false }
  const legacyTrial = { ...customer, id: 4, name: '旧试用', purpose: undefined, sub_kind: undefined, trial: true }

  assert.equal(resolveCompanyPurpose(legacyTrial), 'test')
  assert.equal(resolveCompanySubKind(legacyTrial), 'trial')

  assert.equal(matchesCompanyScope(customer, 'customer'), true)
  assert.equal(matchesCompanyScope(customer, 'sandbox'), false)
  assert.equal(matchesCompanyScope(testCo, 'sandbox'), true)
  assert.equal(matchesCompanyScope(testCo, 'test'), true)
  assert.equal(matchesCompanyScope(demoCo, 'demo'), true)
  assert.equal(matchesCompanyScope(demoCo, 'sandbox'), true)
  assert.equal(matchesCompanyScope(demoCo, 'trial'), false)
  assert.equal(matchesCompanyScope(legacyTrial, 'trial'), true)
  assert.equal(matchesCompanyScope(customer, 'all'), true)
})

test('企业独立变更动作与系统配置变更校验严格', () => {
  assert.equal(validateCompanyAction({ action: 'renew', version: 1, expires: '2027-12-31', reason: '客户续费' }), null)
  assert.match(validateCompanyAction({ action: 'renew', version: 1, expires: 'bad', reason: '客户续费' }) ?? '', /到期日期/)
  assert.match(validateCompanyAction({ action: 'renew', version: 1, expires: '2027-12-31', reason: '  ' }) ?? '', /变更原因/)

  assert.equal(validateCompanyAction({ action: 'seats', version: 2, seats: 10, reason: '增购席位' }), null)
  assert.match(validateCompanyAction({ action: 'seats', version: 2, seats: 0, reason: '增购' }) ?? '', /席位/)

  assert.equal(validateCompanyAction({ action: 'purpose', version: 0, purpose: 'demo', reason: '转为演示' }), null)
  assert.equal(validateCompanyAction({ action: 'sub_kind', version: 0, sub_kind: 'gift', reason: '赠送三个月' }), null)
  assert.equal(validateCompanyAction({ action: 'freeze', version: 1, reason: '欠费暂停' }), null)
  assert.equal(validateCompanyAction({ action: 'unfreeze', version: 1, reason: '已到账恢复' }), null)
  assert.equal(validateCompanyAction({ action: 'note', version: 1, note: 'VIP', reason: '更新备注' }), null)
  assert.match(validateCompanyAction({ action: 'note', version: -1, note: 'VIP', reason: '更新备注' }) ?? '', /版本/)

  assert.equal(validateConfigUpdate({ value: 'true', version: 3, reason: '灰度开启' }), null)
  assert.match(validateConfigUpdate({ value: 'true', version: 3, reason: '' }) ?? '', /原因/)
  assert.match(validateConfigUpdate({ value: 'true', version: -1, reason: 'ok' }) ?? '', /版本/)
})

test('运营后台源码不包含 any、URL 敏感搜索写入且包含完整菜单', () => {
  const files = [
    'types.ts',
    'api.ts',
    'layout.tsx',
    'index.tsx',
    'pages/overview.tsx',
    'pages/companies.tsx',
    'pages/accounts.tsx',
    'pages/audit.tsx',
    'pages/settings.tsx',
  ]
  for (const rel of files) {
    const src = readFileSync(path.join(vendorDir, rel), 'utf8')
    assert.equal(src.includes('Record<string, any>'), false, `${rel} 不应包含 Record<string, any>`)
    assert.equal(/\buseFilters\b/.test(src), false, `${rel} 不应使用 useFilters 写 URL`)
    assert.equal(/\buseSearchParams\b/.test(src), false, `${rel} 不应使用 useSearchParams 写 URL`)
    assert.equal(/history\.(pushState|replaceState)/.test(src), false, `${rel} 不应写入浏览器 URL`)
  }
  const layoutSrc = readFileSync(path.join(vendorDir, 'layout.tsx'), 'utf8')
  for (const label of ['运营概览', '企业管理', '测试与试用', '用户管理', '操作审计', '系统设置']) {
    assert.equal(layoutSrc.includes(label), true, `菜单应包含 ${label}`)
  }
})
