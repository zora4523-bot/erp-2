import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  ALL_OPS_PERMISSIONS,
  COMPANY_ACTION_PERMISSIONS,
  COMPANY_SUB_KIND_LABELS,
  OPS_ROLE_LABELS,
  OPS_SECTION_PATHS,
  OPS_SECTION_PERMISSIONS,
  accountCompanyRole,
  activeDeviceCount,
  companyScopeToParams,
  conflictMessage,
  describeAuditChange,
  firstAllowedSection,
  getVendorConfigMeta,
  hasOpsPermission,
  isAccountLocked,
  maskPhone,
  opsLoginPath,
  opsLogoutPath,
  opsMePath,
  opsSectionFromPath,
  parsePilotCompanies,
  resolveCompanyPurpose,
  resolveCompanySubKind,
  validateBundleTransition,
  validateCompanyAction,
  validateConfigUpdate,
  vendorAccountOpPath,
  vendorAccountPath,
  vendorAccountsPath,
  vendorAuditPath,
  vendorBundlePath,
  vendorBundlesPath,
  vendorCompaniesPath,
  vendorCompanyActionPath,
  vendorCompanyLedgerPath,
  vendorCompanyPath,
  vendorConfigHistoryPath,
  vendorConfigItemPath,
  vendorConfigPath,
  vendorOverviewPath,
  vendorPasswordPath,
} from '../src/vendorApi.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const opsDir = path.resolve(here, '../src')
const webSrcDir = path.resolve(here, '../../web/src')

test('运营后台接口路径严格对齐契约', () => {
  assert.equal(opsMePath(), '/ops/me')
  assert.equal(opsLoginPath(), '/ops/login')
  assert.equal(opsLogoutPath(), '/ops/logout')

  assert.equal(vendorOverviewPath(), '/vendor/overview')
  assert.equal(
    vendorCompaniesPath({ q: ' 测试 ', page: 2, size: 10 }),
    '/vendor/companies?q=%E6%B5%8B%E8%AF%95&page=2&size=10',
  )
  assert.equal(
    vendorCompaniesPath({ purpose: 'customer', page: 1, size: 20 }),
    '/vendor/companies?purpose=customer&page=1&size=20',
  )
  assert.equal(
    vendorCompaniesPath({ sub_kind: 'trial', q: '演示', page: 1, size: 20 }),
    '/vendor/companies?q=%E6%BC%94%E7%A4%BA&sub_kind=trial&page=1&size=20',
  )
  assert.equal(vendorCompanyPath(42), '/vendor/companies/42')
  assert.equal(vendorCompanyActionPath(42), '/vendor/companies/42/action')
  assert.equal(vendorCompanyLedgerPath(42), '/vendor/companies/42/ledger')

  assert.equal(
    vendorAccountsPath({ q: '138', disabled: '1', page: 3, size: 20 }),
    '/vendor/accounts?q=138&disabled=1&page=3&size=20',
  )
  assert.equal(vendorAccountPath(7), '/vendor/accounts/7')
  assert.equal(vendorAccountOpPath(7, 'name'), '/vendor/accounts/7/name')
  assert.equal(vendorAccountOpPath(7, 'disable'), '/vendor/accounts/7/disable')
  assert.equal(vendorAccountOpPath(7, 'revoke'), '/vendor/accounts/7/revoke')
  assert.equal(vendorAccountOpPath(7, 'unlock'), '/vendor/accounts/7/unlock')
  assert.equal(vendorPasswordPath(), '/vendor/password')

  assert.equal(vendorBundlesPath(), '/vendor/bundles')
  assert.equal(vendorBundlePath('2026.12.22-1'), '/vendor/bundles/2026.12.22-1')

  assert.equal(
    vendorAuditPath({ q: '续期', action: 'renew', company: '42', account: '7', page: 1, size: 20 }),
    '/vendor/audit?q=%E7%BB%AD%E6%9C%9F&action=renew&company=42&account=7&page=1&size=20',
  )

  assert.equal(vendorConfigPath(), '/vendor/config')
  assert.equal(vendorConfigItemPath('signup.enabled'), '/vendor/config/signup.enabled')
  assert.equal(vendorConfigHistoryPath('signup.enabled'), '/vendor/config/signup.enabled/history')
})

test('独立运营后台路由不包含 /vendor 前缀且不包含搜索参数', () => {
  assert.deepEqual(OPS_SECTION_PATHS, {
    overview: '/overview',
    companies: '/companies',
    sandbox: '/sandbox',
    accounts: '/accounts',
    bundles: '/bundles',
    audit: '/audit',
    settings: '/settings',
  })
  assert.equal(opsSectionFromPath('/overview'), 'overview')
  assert.equal(opsSectionFromPath('/companies'), 'companies')
  assert.equal(opsSectionFromPath('/sandbox/'), 'sandbox')
  assert.equal(opsSectionFromPath('/accounts'), 'accounts')
  assert.equal(opsSectionFromPath('/bundles'), 'bundles')
  assert.equal(opsSectionFromPath('/audit'), 'audit')
  assert.equal(opsSectionFromPath('/settings'), 'settings')
  assert.equal(opsSectionFromPath('/unknown'), 'overview')
})

test('运营角色与权限矩阵对齐后端 ops_auth.py', () => {
  assert.deepEqual(Object.keys(OPS_ROLE_LABELS).sort(), ['admin', 'finance', 'release', 'support'])
  assert.deepEqual([...ALL_OPS_PERMISSIONS].sort(), [
    'account.disable',
    'account.manage',
    'audit.read',
    'bundle.manage',
    'company.billing',
    'company.create',
    'company.freeze',
    'company.note',
    'company.read',
    'config.manage',
  ])

  assert.deepEqual(OPS_SECTION_PERMISSIONS, {
    overview: 'company.read',
    companies: 'company.read',
    sandbox: 'company.read',
    accounts: 'account.manage',
    bundles: 'bundle.manage',
    audit: 'audit.read',
    settings: 'config.manage',
  })

  assert.equal(COMPANY_ACTION_PERMISSIONS.note, 'company.note')
  assert.equal(COMPANY_ACTION_PERMISSIONS.renew, 'company.billing')
  assert.equal(COMPANY_ACTION_PERMISSIONS.seats, 'company.billing')
  assert.equal(COMPANY_ACTION_PERMISSIONS.plan, 'company.billing')
  assert.equal(COMPANY_ACTION_PERMISSIONS.sub_kind, 'company.billing')
  assert.equal(COMPANY_ACTION_PERMISSIONS.purpose, 'company.billing')
  assert.equal(COMPANY_ACTION_PERMISSIONS.freeze, 'company.freeze')
  assert.equal(COMPANY_ACTION_PERMISSIONS.unfreeze, 'company.freeze')

  assert.equal(hasOpsPermission(['company.read', 'bundle.manage'], 'bundle.manage'), true)
  assert.equal(hasOpsPermission(['company.read'], 'config.manage'), false)
  assert.equal(firstAllowedSection(['bundle.manage']), 'bundles')
  assert.equal(firstAllowedSection(['audit.read']), 'audit')
  assert.equal(firstAllowedSection([]), null)
})

test('服务端企业筛选参数与 sub_kind（不含 internal）准确', () => {
  assert.deepEqual(Object.keys(COMPANY_SUB_KIND_LABELS).sort(), ['gift', 'paid', 'trial'])
  assert.equal('internal' in COMPANY_SUB_KIND_LABELS, false)

  assert.deepEqual(companyScopeToParams('all'), {})
  assert.deepEqual(companyScopeToParams('customer'), { purpose: 'customer' })
  assert.deepEqual(companyScopeToParams('test'), { purpose: 'test' })
  assert.deepEqual(companyScopeToParams('demo'), { purpose: 'demo' })
  assert.deepEqual(companyScopeToParams('trial'), { sub_kind: 'trial' })

  assert.equal(resolveCompanyPurpose({ purpose: 'demo', trial: false }), 'demo')
  assert.equal(resolveCompanyPurpose({ purpose: 'customer', trial: true }), 'customer')
  assert.equal(resolveCompanySubKind({ sub_kind: 'gift', trial: false }), 'gift')
  assert.equal(resolveCompanySubKind({ sub_kind: 'trial', trial: true }), 'trial')
})

test('手机号脱敏与锁定判断正确', () => {
  assert.equal(maskPhone('13812345678'), '138****5678')
  assert.equal(maskPhone('138****5678'), '138****5678')
  assert.equal(maskPhone('12345'), '12345')
  assert.equal(maskPhone(''), '')

  const now = Date.parse('2026-12-22T00:00:00Z')
  assert.equal(isAccountLocked(null, now), false)
  assert.equal(isAccountLocked('2026-12-21T23:59:59Z', now), false)
  assert.equal(isAccountLocked('2026-12-22T00:05:00Z', now), true)
})

test('企业独立变更动作（含 plan）与系统配置变更校验严格', () => {
  assert.equal(validateCompanyAction({ action: 'renew', version: 1, expires: '2027-12-31', reason: '客户续费' }), null)
  assert.match(validateCompanyAction({ action: 'renew', version: 1, expires: 'bad', reason: '客户续费' }) ?? '', /到期日期/)
  assert.match(validateCompanyAction({ action: 'renew', version: 1, expires: '2027-12-31', reason: '  ' }) ?? '', /变更原因/)
  assert.match(validateCompanyAction({ action: 'renew', version: 1, expires: '2001-01-01', reason: '手误' }, '2026-12-21') ?? '', /不能早于今天/)
  assert.equal(validateCompanyAction({ action: 'renew', version: 1, expires: '2026-12-21', reason: '到今天为止' }, '2026-12-21'), null)

  assert.equal(validateCompanyAction({ action: 'seats', version: 2, seats: 10, reason: '增购席位' }), null)
  assert.match(validateCompanyAction({ action: 'seats', version: 2, seats: 0, reason: '增购' }) ?? '', /席位/)

  assert.equal(validateCompanyAction({ action: 'plan', version: 1, plan: '专业版', reason: '升级套餐' }), null)
  assert.match(validateCompanyAction({ action: 'plan', version: 1, plan: '  ', reason: '升级套餐' }) ?? '', /套餐/)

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

test('页面版本（bundles）状态流转校验与撤回不要求原因', () => {
  assert.deepEqual(parsePilotCompanies('1, 2，3 4'), { companies: [1, 2, 3, 4], error: null })
  assert.match(parsePilotCompanies('').error ?? '', /至少一家/)
  assert.match(parsePilotCompanies('1, abc').error ?? '', /数字/)

  assert.equal(validateBundleTransition('pilot', '10, 20', '').error, null)
  assert.match(validateBundleTransition('pilot', '', '').error ?? '', /至少一家/)

  assert.match(validateBundleTransition('live', '', '').error ?? '', /原因/)
  assert.equal(validateBundleTransition('live', '', '试点完成全量发布').error, null)

  // withdrawn 与 draft 不要求原因，也不校验试点企业编号
  assert.equal(validateBundleTransition('withdrawn', 'bad-input', '').error, null)
  assert.equal(validateBundleTransition('draft', 'bad-input', '').error, null)
})

test('后端真实字段契约夹具与 409 提示信息', () => {
  assert.equal(getVendorConfigMeta('signup.enabled').label, '允许自助注册')
  assert.equal(getVendorConfigMeta('unknown.key').label, 'unknown.key')
  assert.match(conflictMessage('版本冲突'), /已被别人修改/)
  assert.match(conflictMessage(''), /已被别人修改/)
  assert.equal(conflictMessage('数据已被别人修改，请刷新'), '数据已被别人修改，请刷新')
})

// 以下样例照抄后端真实回复的结构，后端侧由 test_ops_integration.py 守住同样的形状
test('账号详情的设备是数组，只数未撤销的', () => {
  const device = { id: 1, name: '测试手机', created_at: '2026-12-21T10:00:00+08:00', used_at: null, revoked_at: null }
  assert.equal(activeDeviceCount([]), 0)
  assert.equal(activeDeviceCount([device, { ...device, id: 2, revoked_at: '2026-12-21T11:00:00+08:00' }]), 1)
  assert.equal(accountCompanyRole({ is_owner: true, joined: true }), '老板')
  assert.equal(accountCompanyRole({ is_owner: false, joined: true }), '员工')
  assert.equal(accountCompanyRole({ is_owner: false, joined: false }), '待加入')
})

test('审计前后值是对象，显示成可读的改动', () => {
  const before = { id: 7, seats: 5, expires: '2027-01-01', frozen: false, note: '', trial: false, version: 1 }
  assert.deepEqual(describeAuditChange(before, { ...before, seats: 9, frozen: true, version: 2 }), [
    '席位：5 → 9',
    '暂停：否 → 是',
    '版本：1 → 2',
  ])
  assert.deepEqual(describeAuditChange(null, { temp: true }), ['临时密码：是'])
  assert.deepEqual(
    describeAuditChange({ key: 'notice', value: '', version: 1 }, { key: 'notice', value: '停机', version: 2 }),
    ['配置键：notice', '值：（空） → 停机', '版本：1 → 2'],
  )
  assert.deepEqual(
    describeAuditChange(
      { version: '1.0.1', state: 'draft', companies: [], note: '' },
      { version: '1.0.1', state: 'pilot', companies: [3, 5], note: '' },
    ),
    ['版本：1.0.1', '状态：draft → pilot', '试点企业：（空） → 3、5'],
  )
  assert.deepEqual(describeAuditChange(null, null), [])
  assert.equal(describeAuditChange({ x: { a: 1 } }, { x: { a: 2 } }).join().includes('[object Object]'), false)
})

test('独立 ops 前端隔离与静态安全审计', () => {
  assert.equal(existsSync(path.join(webSrcDir, 'vendor')), false, 'apps/web/src/vendor 应已删除')

  const files = [
    'api.ts',
    'auth.tsx',
    'format.ts',
    'layout.tsx',
    'main.tsx',
    'types.ts',
    'ui.tsx',
    'vendorApi.ts',
    'pages/login.tsx',
    'pages/overview.tsx',
    'pages/companies.tsx',
    'pages/accounts.tsx',
    'pages/bundles.tsx',
    'pages/audit.tsx',
    'pages/settings.tsx',
  ]
  for (const rel of files) {
    const src = readFileSync(path.join(opsDir, rel), 'utf8')
    assert.equal(src.includes('Record<string, any>'), false, `${rel} 不应包含 Record<string, any>`)
    assert.equal(/\buseFilters\b/.test(src), false, `${rel} 不应使用 useFilters 写 URL`)
    assert.equal(/\buseSearchParams\b/.test(src), false, `${rel} 不应使用 useSearchParams 写 URL`)
    assert.equal(/history\.(pushState|replaceState)/.test(src), false, `${rel} 不应写入浏览器 URL`)
    assert.equal(src.includes("'internal'"), false, `${rel} 不应包含 internal sub_kind`)
    assert.equal(src.includes('matchesCompanyScope'), false, `${rel} 不应包含前端分页过滤 matchesCompanyScope`)
    assert.equal(/capacitor|Capacitor/i.test(src), false, `${rel} 不应引用 Capacitor`)
    assert.equal(/\bnative\b/.test(src), false, `${rel} 不应引用 native`)
    assert.equal(src.includes('apps/web'), false, `${rel} 不应引用 apps/web`)
    assert.equal(/localStorage|sessionStorage/.test(src), false, `${rel} 不应使用本地存储保存凭证或输入`)
    assert.equal(/Authorization.*Bearer/i.test(src), false, `${rel} 不应发送 Authorization: Bearer`)
  }

  const layoutSrc = readFileSync(path.join(opsDir, 'layout.tsx'), 'utf8')
  for (const label of ['运营概览', '企业管理', '测试与试用', '用户管理', '页面版本', '操作审计', '软件配置']) {
    assert.equal(layoutSrc.includes(label), true, `菜单应包含 ${label}`)
  }

  const accountsSrc = readFileSync(path.join(opsDir, 'pages/accounts.tsx'), 'utf8')
  assert.equal(/\bcompanies_count\b|\bsessions_count\b/.test(accountsSrc), false)

  const auditSrc = readFileSync(path.join(opsDir, 'pages/audit.tsx'), 'utf8')
  assert.equal(/\bactor_id\b|\bcompany_id\b|\baccount_id\b/.test(auditSrc), false)
  assert.equal(auditSrc.includes('企业编号'), true)
  assert.equal(auditSrc.includes('账号编号'), true)

  const settingsSrc = readFileSync(path.join(opsDir, 'pages/settings.tsx'), 'utf8')
  assert.equal(/\bupdated_by\b/.test(settingsSrc.replaceAll('updated_by_name', '')), false)
  assert.equal(/\bactor_id\b/.test(settingsSrc), false)
})
