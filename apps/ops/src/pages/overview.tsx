import { AlertTriangle, RefreshCw } from 'lucide-react'
import { useGet } from '../api'
import { useOpsAuth } from '../auth'
import type { CompanyStatus, OpsSection, VendorOverview } from '../types'
import { Badge, Empty, Loading, Page, Stat } from '../ui'
import { OPS_SECTION_PERMISSIONS, vendorOverviewPath } from '../vendorApi'

export function OverviewPage({ onNavigate }: { onNavigate: (section: OpsSection, status?: CompanyStatus) => void }) {
  const { can } = useOpsAuth()
  const q = useGet<VendorOverview>(vendorOverviewPath())
  const d = q.data

  const allQuickLinks: { section: OpsSection; label: string; main?: boolean }[] = [
    { section: 'companies', label: '企业管理', main: true },
    { section: 'sandbox', label: '测试与试用' },
    { section: 'ledger', label: '变更台账' },
    { section: 'accounts', label: '用户管理' },
    { section: 'bundles', label: '页面版本' },
    { section: 'audit', label: '操作审计' },
    { section: 'settings', label: '软件配置' },
  ]
  const quickLinks = allQuickLinks.filter((item) => can(OPS_SECTION_PERMISSIONS[item.section]))

  return (
    <Page
      title="运营概览"
      sub={d ? <Badge>{d.today}</Badge> : undefined}
      actions={
        <button type="button" className="btn" onClick={() => q.refetch()} disabled={q.isFetching}>
          <RefreshCw size={15} />
          <span>刷新数据</span>
        </button>
      }
    >
      {q.error ? (
        <Empty text={q.error.message}>
          <button type="button" className="btn" onClick={() => q.refetch()}>
            重试
          </button>
        </Empty>
      ) : !d ? (
        <Loading />
      ) : (
        <>
          {d.opening_stuck > 0 && (
            <div className="v-banner-bad" role="alert">
              <span className="row">
                <AlertTriangle size={16} />
                <span>发现 {d.opening_stuck} 家企业开通没完成。点进企业详情按“重新完成开通”，或让老板重新登录一次。</span>
              </span>
              {can('company.read') && (
                <button type="button" className="btn tiny danger" onClick={() => onNavigate('companies', 'stuck')}>
                  查看企业
                </button>
              )}
            </div>
          )}
          {d.expiring_7d > 0 && (
            <div className="v-banner-warn" role="status">
              <span>未来 7 天内有 {d.expiring_7d} 家企业即将到期，请注意及时跟进续期。</span>
              {can('company.read') && (
                <button type="button" className="btn tiny" onClick={() => onNavigate('companies', 'expiring')}>
                  查看企业
                </button>
              )}
            </div>
          )}

          <section className="v-kpi-group">
            <h2 className="v-kpi-title">
              正式客户与订阅状态
              <Badge tone="ok">客户视图</Badge>
            </h2>
            <div className="v-kpi-grid v-kpi-grid-5">
              <Stat label="正式客户数" value={d.customer_companies} sub={`总企业 ${d.total_companies}`} />
              <Stat label="正常使用中" value={d.active_companies} tone="ok-text" />
              <div className={d.expiring_7d > 0 ? 'v-kpi-warn' : ''} style={{ borderRadius: 'var(--r)' }}>
                <Stat label="7 天内到期" value={d.expiring_7d} tone={d.expiring_7d > 0 ? 'bad-text' : undefined} />
              </div>
              <Stat label="已到期企业" value={d.expired_companies} tone={d.expired_companies > 0 ? 'bad-text' : undefined} />
              <Stat label="已暂停企业" value={d.frozen_companies} tone={d.frozen_companies > 0 ? 'bad-text' : undefined} />
            </div>
          </section>

          <section className="v-kpi-group">
            <h2 className="v-kpi-title">
              测试、演示与异常状态
              <Badge tone="warn">隔离与异常</Badge>
            </h2>
            <div className="v-kpi-grid v-kpi-grid-5">
              <Stat label="测试企业" value={d.test_companies} sub="内部验证用途" />
              <Stat label="演示企业" value={d.demo_companies} sub="销售演示用途" />
              <Stat label="试用中企业" value={d.trial_companies} sub="trial 标记" />
              <div className={d.opening_stuck > 0 ? 'v-kpi-alert' : ''} style={{ borderRadius: 'var(--r)' }}>
                <Stat
                  label="开通异常 (卡住)"
                  value={d.opening_stuck}
                  tone={d.opening_stuck > 0 ? 'bad-text' : 'ok-text'}
                  sub={d.opening_stuck > 0 ? '点上面的提醒处理' : '当前无异常'}
                />
              </div>
            </div>
          </section>

          <section className="v-kpi-group">
            <h2 className="v-kpi-title">
              账号与在线会话
              <Badge>平台安全</Badge>
            </h2>
            <div className="v-kpi-grid v-kpi-grid-5">
              <Stat label="总账号数" value={d.total_accounts} />
              <Stat label="运营管理员" value={d.vendor_accounts} sub="vendor 权限" />
              <Stat
                label="已封禁账号"
                value={d.disabled_accounts}
                tone={d.disabled_accounts > 0 ? 'bad-text' : undefined}
              />
              <Stat label="活跃会话数" value={d.active_sessions} sub="当前有效登录态" />
            </div>
          </section>

          {quickLinks.length > 0 && (
            <section className="card">
              <h3 style={{ marginBottom: 10 }}>快捷入口</h3>
              <div className="row">
                {quickLinks.map((item) => (
                  <button
                    key={item.section}
                    type="button"
                    className={`btn ${item.main ? 'main' : ''}`}
                    onClick={() => onNavigate(item.section)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </Page>
  )
}
