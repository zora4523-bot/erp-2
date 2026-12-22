import { useState } from 'react'
import { Link, useLocation } from 'react-router'
import { ScanLine } from 'lucide-react'
import { device } from '../android'
import { download, post, refresh, useGet, type Row } from '../api'
import { time } from '../format'
import { inApp } from '../native'
import { useMe } from '../session'
import { safeLink } from '../info'
import { Support } from '../support'
import { ask, Badge, Empty, Field, FormSheet, Loading, Page, Pager, Pick, Sheet, Text, toast, Toggle, useSubmit } from '../ui'

export default function Portal() {
  const { pathname } = useLocation()
  const { company } = useMe()
  if (pathname === '/messages') return <Messages />
  if (pathname === '/pair') return <Phone />
  if (company.member.role !== 'owner') return <Empty text="仅老板可查看" />
  if (pathname === '/service') return <Service />
  return <Books />
}

function Phone() {
  const { company, account } = useMe()
  const [ticket, setTicket] = useState(''),
    [info, setInfo] = useState<Row>()
  const [check, pending] = useSubmit(async (scan: boolean) => {
    const code = scan ? (await device?.scan({ maxLength: 160 }))?.code : ticket
    if (scan && !code) return
    const id = (code ?? '').trim().replace(/^erp2:login:/, '')
    if (!/^[\w-]{32}$/.test(id)) throw new Error('请扫描电脑登录页的二维码，或输入 32 位配对串')
    setInfo({ ...(await post('/qr/info', { ticket: id })), ticket: id })
  })
  const [decide, busy] = useSubmit(async (approve: boolean) => {
    if (!info) return
    if (approve && !(await ask({ title: '允许这台电脑使用你的账号？', body: '请确保是本人操作，确认电脑上的数字为 ' + info.code, ok: '允许登录' })))
      return
    await post('/qr/decide', { ticket: info.ticket, code: info.code, approve })
    setInfo(undefined)
    setTicket('')
    toast(approve ? '已确认，请回到电脑继续' : '已拒绝这次登录')
  })
  return (
    <Page back title="电脑登录">
      <section className="card pad stack">
        <h2>
          {company.name} · {company.member.name}
        </h2>
        {info ? (
          <>
            <p>核对电脑上的 6 位数字</p>
            <div className="pair-code">
              <strong>{info.code}</strong>
            </div>
            <p className="soft wrap">请求设备 · {info.agent}</p>
            <p>只允许自己正在使用的电脑登录。确认后电脑将获得当前账号权限。</p>
            <div className="row">
              <button disabled={busy} className="btn" onClick={() => decide(false)}>
                取消登录
              </button>
              <button className="btn main" disabled={busy || account.vendor || account.temp} onClick={() => decide(true)}>
                确认是我
              </button>
            </div>
            {(account.temp || account.vendor) && <p className="soft">临时密码和厂商账号不能授权登录。</p>}
            <button className="link" disabled={busy} onClick={() => setInfo(undefined)}>
              重新配对
            </button>
          </>
        ) : (
          <>
            <p className="soft">打开电脑网页登录页，点「手机扫码登录」。请勿扫描别人转发的登录码。</p>
            {device && (
              <button className="btn main big block" disabled={pending} onClick={() => check(true)}>
                <ScanLine size={18} />
                扫描电脑登录码
              </button>
            )}
            <Field label="手动配对串">
              <Text autoCapitalize="none" autoComplete="off" value={ticket} onChange={setTicket} placeholder="电脑登录页的 32 位配对串" />
            </Field>
            <button className="btn" disabled={!ticket || pending} onClick={() => check(false)}>
              核对登录请求
            </button>
          </>
        )}
      </section>
    </Page>
  )
}

const CONTENT = { notice: '消息', guide: '行业教程', article: '文章', video: '视频', web: '网页' }
const guides = [
  {
    title: '批发 · 从预订到分批交货',
    body: '## 先开销售订单\n选择客户、送货地址和商品，登记定金。审核后在订单里点转销售。\n## 分批发货\n只填本次发货量，核对本次抵扣的定金和实收。剩余数量可以下次再发。',
  },
  {
    title: '生鲜 · 按生产批次出库',
    body: '## 建档与入库\n给商品开启批次管理，填保质期。进货时录入生产日期和批号。\n## 货架检查\n在批次与效期里按仓库筛临期商品，销售时核对实际发出的批次。',
  },
  {
    title: '零售 · 每天交班对账',
    body: '## 交班前\n先核对未审核的单据，再到**资金账户**按今天和账户查收支。\n## 有差异时\n打开流水的来源，核对退货、退款、收款账户和优惠。',
  },
]
function mediaAddress(value?: string) {
  // 旧文章里可能存有浏览器无法解析的网址，保留正文。
  const safe = safeLink(value ?? '')
  return safe ? new URL(safe) : undefined
}

function Article({ item }: { item: Row }) {
  const url = mediaAddress(item.url)
  const [failed, setFailed] = useState(false)
  return (
    <article className="article wrap">
      {item.body
        ?.split('\n')
        .map((line: string, i: number) =>
          line.startsWith('## ') ? (
            <h3 key={i}>{line.slice(3)}</h3>
          ) : (
            <p key={i}>
              {line
                .split(/(\*\*[^*]+\*\*)/g)
                .map((part, j) => (part.startsWith('**') && part.endsWith('**') ? <strong key={j}>{part.slice(2, -2)}</strong> : part))}
            </p>
          ),
        )}
      {item.url && !url && <p className="bad">内容地址无效，请联系发布人。</p>}
      {url && (item.kind === 'video' ? (
        <>
          <video controls playsInline preload="metadata" src={url.href} onError={() => setFailed(true)} />
          {failed && <p className="bad">视频无法播放，请检查网络或联系发布人核对文件格式。</p>}
        </>
      ) : (
        <>
          <p className="soft">{url.hostname} · 如果网站禁止内嵌或需要执行脚本，可能无法显示。</p>
          <iframe title={item.title} sandbox="" referrerPolicy="no-referrer" src={url.href} />
        </>
      ))}
    </article>
  )
}

function Messages() {
  const { can } = useMe()
  const [kind, setKind] = useState('notice'),
    [page, setPage] = useState(1),
    [current, show] = useState<Row>()
  const [f, edit] = useState<Row>()
  const { data, error } = useGet('/content', { kind, page }, { keep: false })
  const manage = can('setting.edit')
  const [apply, busy] = useSubmit(async (id?: number) => {
    if (id && !(await ask({ title: '撤下这条内容？', body: '全体员工都将看不到这条内容。', ok: '撤下', danger: true }))) return
    await post(id ? `/content/${id}/withdraw` : '/content/read')
    if (id && data?.rows.length === 1) setPage(Math.max(1, page - 1))
    show(undefined)
    await refresh()
    toast(id ? '已撤下' : '消息已全部读完')
  })
  const row = (v: Row) => (
    <button key={v.id ?? v.title} className="card-row tap row-between full" onClick={() => show(v)}>
      <span className="wrap">
        {v.unread && <Badge tone="main">未读</Badge>} {v.title}
      </span>
      <small className="mute">{v.at ? time(v.at) : '入门'}</small>
    </button>
  )
  return (
    <Page
      back
      title="消息与帮助"
      actions={
        <>
          {!!data?.unread && (
            <button className="btn" disabled={busy} onClick={() => apply()}>
              全部已读 ({data.unread})
            </button>
          )}
          {manage && (
            <button className="btn main" onClick={() => edit({ kind, title: '', body: '', url: '' })}>
              发布
            </button>
          )}
        </>
      }
    >
      <Support className="card pad" />
      <div className="card">
        <div className="filters">
          {Object.entries(CONTENT).map(([k, name]) => (
            <button
              className={k === kind ? 'btn main' : 'btn'}
              key={k}
              onClick={() => {
                setKind(k)
                setPage(1)
              }}
            >
              {name}
            </button>
          ))}
        </div>
        {kind === 'guide' && page === 1 && guides.map(row)}
        {error ? (
          <Empty text={error.message} />
        ) : !data ? (
          <Loading />
        ) : (
          <>
            {data.rows.map(row)}
            {!data.count && kind !== 'guide' && <Empty text="企业还没有发布此类内容" />}
            <Pager {...data} onPage={setPage} />
          </>
        )}
      </div>
      {current && (
        <Sheet
          title={current.title}
          onClose={() => show(undefined)}
          foot={
            manage &&
            current.id && (
              <button className="btn warn-line" disabled={busy} onClick={() => apply(current.id)}>
                撤下
              </button>
            )
          }
        >
          <Article key={current.id} item={current} />
        </Sheet>
      )}
      {f && (
        <FormSheet
          title="发布给本企业全体员工"
          wide
          save="发布"
          onClose={() => edit(undefined)}
          onSave={async () => {
            await post('/content', f)
            setKind(f.kind)
            setPage(1)
            toast('发布成功')
          }}
        >
          <Field label="栏目">
            <Pick value={f.kind} onChange={(kind) => edit({ ...f, kind, url: '' })} options={Object.entries(CONTENT)} />
          </Field>
          <Field label="标题" must>
            <Text maxLength={100} value={f.title} onChange={(title) => edit({ ...f, title })} />
          </Field>
          {['video', 'web'].includes(f.kind) && (
            <Field label="HTTPS 网址" wide must>
              <Text inputMode="url" value={f.url} onChange={(url) => edit({ ...f, url })} />
            </Field>
          )}
          <Field label="内容" wide hint="行首 ## 加空格表示小标题，**文字** 表示加粗">
            <textarea className="input" rows={7} maxLength={12000} value={f.body} onChange={(e) => edit({ ...f, body: e.target.value })} />
          </Field>
        </FormSheet>
      )}
    </Page>
  )
}

function Service() {
  const { data, error } = useGet('/service')
  return (
    <Page back title="会员服务">
      {error ? (
        <Empty text={error.message} />
      ) : !data ? (
        <Loading />
      ) : (
        <>
        <section className="card pad stack">
          <h2>
            {data.name} <Badge tone="main">{data.trial ? '试用' : '正式'}</Badge>
          </h2>
          <div className="line">
            <span>{data.plan}</span>
            <b>{data.seats} 个账号</b>
          </div>
          <div className="line">
            <span>有效期至 {data.expires}</span>
            <b>剩余 {data.remaining} 天</b>
          </div>
          <p className="soft">调整套餐、增购账号或续期，请联系服务商。续期后重新进入企业查看生效日期。</p>
          <Support />
          <Link to="/members">查看员工和权限</Link>
        </section>
        <Leaving />
        </>
      )}
    </Page>
  )
}

/** 把数据带走，和不用以后怎么注销 */
function Leaving() {
  const [files, setFiles] = useState(true)
  const [pack, busy] = useSubmit(async () => {
    await download('/export/all', { files: files ? 1 : 0 })
    toast('已导出，请到浏览器的下载里查看')
  })
  return (
    <>
      <section className="card pad stack">
        <h2>导出全部数据</h2>
        <p className="soft">商品、往来单位、库存、单据、收付款、凭证和操作记录各存一张表格，用 Excel 或 WPS 就能打开，打成一个压缩包。归档过的账套也在里面。</p>
        {inApp ? (
          <p>压缩包比较大，请用电脑浏览器登录后在这里导出。</p>
        ) : (
          <>
            <Toggle label="带上图片和附件" on={files} disabled={busy} onChange={setFiles} />
            <button className="btn main" disabled={busy} onClick={() => pack()}>{busy ? '正在打包，请不要关闭页面…' : '导出全部数据'}</button>
          </>
        )}
      </section>
      <section className="card pad stack">
        <h2>注销企业</h2>
        <p className="soft">不再使用时，请先导出数据，再联系客服申请注销。核对身份后 15 个工作日内处理：业务数据、图片和只属于这家企业的员工账号全部清除，不能恢复。法律要求留存的记录除外。</p>
        <p className="soft">员工只想注销自己的账号，也请联系客服，单据上的经手人姓名会保留。</p>
      </section>
    </>
  )
}

const counts = (r: Row) => `${r.products} 种商品 · ${r.parties} 家往来单位 · ${r.documents} 张单据 · ${r.payments} 笔收付 · ${r.vouchers} 张凭证`
function Books() {
  const { data, error } = useGet('/books', undefined, { fresh: true })
  const [plan, setPlan] = useState<Row>(),
    [name, setName] = useState('')
  const [preview, waiting] = useSubmit(async (mode: string, target?: number) => {
    const next = await post('/books/preview', { mode, target })
    setName('')
    setPlan(next)
  })
  const [apply, busy] = useSubmit(async () => {
    if (!plan || name !== plan.name) return
    if (
      !(await ask({
        title: '确认归档当前账套并切换？',
        body: '这会影响整家企业。请先确认其他人已停止开单，旧草稿不能带入。',
        ok: '确认切换',
        danger: true,
      }))
    )
      return
    await post('/books/apply', { name, challenge: plan.challenge })
    location.replace('/')
  })
  return (
    <Page back title="初始化与恢复">
      {error ? (
        <Empty text={error.message} />
      ) : !data ? (
        <Loading />
      ) : (
        <>
          <section className="card pad stack">
            <h2>当前账套 #{data.current}</h2>
            <p>{counts(data.rows[0].totals)}</p>
            <p className="soft">
              新账套保留往来单位、仓库、资金账户资料、组织、模板和设置。库存、欠款、储值、积分及账户余额从零开始，旧账套完整归档。恢复会归档当前账套并切换到原账。
            </p>
            <div className="row">
              <button className="btn" disabled={waiting} onClick={() => preview('keep')}>
                保留商品新开
              </button>
              <button className="btn warn-line" disabled={waiting} onClick={() => preview('all')}>
                重建商品新开
              </button>
            </div>
          </section>
          <section className="card">
            <h2>可恢复的归档</h2>
            {data.rows.length === 1 && <Empty text="暂无归档" />}
            {data.rows.slice(1).map((r: Row) => (
              <div className="card-row" key={r.id}>
                <div className="line">
                  <b>
                    账套 #{r.id} · 归档于 {r.archived_at?.slice(0, 16).replace('T', ' ')}
                  </b>
                  <button className="btn" disabled={waiting} onClick={() => preview('restore', r.id)}>
                    恢复
                  </button>
                </div>
                <p className="soft">{counts(r.totals)}</p>
              </div>
            ))}
          </section>
        </>
      )}
      {plan && (
        <Sheet
          title={plan.mode === 'restore' ? '恢复账套 #' + plan.target : plan.mode === 'keep' ? '保留商品新开' : '重建商品新开'}
          onClose={() => setPlan(undefined)}
          foot={
            <button className="btn danger" disabled={busy || name !== plan.name} onClick={() => apply()}>
              核对并继续
            </button>
          }
        >
          <div className="stack">
            <p>本次将归档 {counts(plan.totals)}。</p>
            <p>
              3 分钟内输入「<b>{plan.name}</b>」确认。
            </p>
            <Field label="完整企业名称">
              <Text value={name} onChange={setName} autoComplete="off" />
            </Field>
          </div>
        </Sheet>
      )}
    </Page>
  )
}
