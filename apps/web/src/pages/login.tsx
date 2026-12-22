import { FingerprintPattern, ScanFace } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { ApiError, client, post, useGet } from '../api'
import { left, offerFace } from '../face'
import { face, faceLogin, noBars, platform, rememberPassword, server, serverEditable, setServer, type FaceKind } from '../native'
import type { Me } from '../session'
import { changeCompany, leave } from '../shell'
import { Notice, Support, useAgreement, useInfo } from '../support'
import { Field, Text, useSubmit } from '../ui'

const ComputerLogin = lazy(() => import('./computer-login'))
/**
 * 登录后整页重新打开，不在登录页里跳：服务器上有新页面时，网页直接拿到新的（服务器按这家企业给），
 * App 打开时也会换上已下载好的新页面。登录前只知道全部发布的版本，登录后才知道这家企业在不在试点里
 */
const enter = async () => {
  left.clear()
  client.clear()
  location.href = '/'
}

let tried = false      // 打开 App 时自动弹一次刷脸或指纹，只弹这一次

export function Login() {
  useEffect(noBars, [])      // 手机 App 的登录页不要原生导航栏和标签栏
  const [qr, setQr] = useState(false)
  const [remember, setRemember] = useState(() => localStorage.getItem('login:autofill') !== 'off')
  const [join, setJoin] = useState(false), [f, setF] = useState({ phone: face.get()?.phone ?? '', password: '', name: '', company: '' }), [wrong, setWrong] = useState(''), [busy, setBusy] = useState(false)
  const [kind, setKind] = useState<FaceKind | null>(null), device = kind && !join ? face.get() : null
  const { name: app } = useInfo(), legal = useAgreement()
  useEffect(() => void (document.title = app), [app])
  const [address, setAddress] = useState(server()), [checked, setChecked] = useState(server())
  // 测试包改了服务器地址，就去新地址问一下开不开放注册
  const open = useGet(serverEditable && !checked ? null : '/open', serverEditable ? { at: checked } : undefined)
  const check = () => (setServer(address), setChecked(server()))
  const set = (k: keyof typeof f) => (v: string) => (setF({ ...f, [k]: v }), setWrong(''))
  /** 协议同意了才往下做，没同意就提示 */
  const agreed = async () => {
    setBusy(true)
    const stop = await legal.agree()
    setBusy(false)
    setWrong(stop)
    return !stop
  }
  const go = async (e: React.FormEvent) => {
    e.preventDefault()
    if (serverEditable) setServer(address)
    if (!(await agreed())) return
    setBusy(true)
    try {
      await post(join ? '/signup' : '/login', join ? f : { phone: f.phone, password: f.password })
    } catch (x) {
      setWrong((x as Error).message)
      setBusy(false)
      return
    }
    if (join || remember) await rememberPassword(f.phone, f.password)      // iPhone 弹出“存储密码”
    await offerFace(f.phone).catch(() => {})         // 问要不要开刷脸或指纹登录
    await enter()
  }
  // 刷脸或指纹登录：取出设备钥匙，换一个登录
  const byFace = async (kind: FaceKind) => {
    if (!(await agreed())) return
    const k = await face.unlock('登录' + app), name = faceLogin(kind)
    if (k === 'canceled') return
    if (k === 'missing') {
      await face.forget()
      return setWrong(`${name}已经失效（可能重新录过${kind === 'face' ? '面容' : '指纹'}），请用密码登录，登录后可以重新开启`)
    }
    if (k === 'failed') return setWrong(`这次没能用${name}，请再试一次或用密码登录`)
    setBusy(true)
    try {
      await post('/login/device', k)
      await enter()
    } catch (x) {
      if (x instanceof ApiError && x.status === 401) await face.forget()      // 服务器上已经作废了：关掉过、改过密码
      setWrong((x as Error).message)
      setBusy(false)
    }
  }
  useEffect(() => void face.kind().then(setKind), [])
  useEffect(() => {
    // 打开 App 发现登录过期了，直接弹刷脸或指纹；自己点了“退出登录”的不弹，等他自己点按钮。协议还没同意的也不弹
    if (kind && legal.clear && face.get() && !tried && !left.get()) {
      tried = true
      void byFace(kind)
    }
  }, [kind, legal.clear]) // eslint-disable-line
  if (qr) return <Suspense fallback={<div className="center-page">正在打开扫码登录…</div>}><ComputerLogin onBack={() => setQr(false)} /></Suspense>
  return (
    <div className="login">
      <form onSubmit={go}>
        <Notice />
        <div className="logo"><img src="/icon.svg" alt="" /><div><h1>{app}</h1><span className="mute">{join ? '注册后可以免费试用' : '进货、销售、库存、收付款'}</span></div></div>
        {join && <><Field label="企业名称"><Text value={f.company} onChange={set('company')} placeholder="例如：王记批发部" autoFocus required /></Field><Field label="你的名字"><Text value={f.name} onChange={set('name')} autoComplete="name" required /></Field></>}
        {serverEditable && <Field label="服务器地址" hint={platform === 'ios' ? '请输入 HTTPS 地址，模拟器调试可用 http://127.0.0.1:8000' : platform === 'android' ? '本机调试用 http://127.0.0.1:8000' : '测试用，例如 http://192.168.1.5:8000'}><Text value={address} onChange={(v) => (setAddress(v), setWrong(''))} onBlur={check} disabled={busy} inputMode="url" autoCapitalize="none" autoCorrect="off" required /></Field>}
        <Field label="手机号"><Text value={f.phone} onChange={(v) => set('phone')(v.replace(/\D/g, '').slice(0, 11))} inputMode="numeric" name="username" autoComplete={join || remember ? 'username' : 'off'} autoFocus={!join && platform !== 'ios' && platform !== 'android'} required /></Field>
        <Field label="密码" hint={join ? '至少 8 位' : undefined}><Text type="password" value={f.password} onChange={set('password')} name="password" autoComplete={join ? 'new-password' : remember ? 'current-password' : 'off'} required /></Field>
        {!join && <label className="row soft"><input type="checkbox" checked={remember} onChange={(e) => {
          setRemember(e.target.checked)
          localStorage.setItem('login:autofill', e.target.checked ? 'on' : 'off')
        }} />使用系统密码管理器记住密码</label>}
        {legal.box}
        {wrong && <p className="wrong" role="alert">{wrong}</p>}
        <button className="btn main big" disabled={busy}>{busy ? '请稍等…' : join ? '注册并进入' : '登录'}</button>
        {!join && platform === 'web' && <button type="button" className="btn" disabled={busy} onClick={async () => setQr(await agreed())}>手机扫码登录</button>}
        {kind && device && <button type="button" className="btn big" disabled={busy} onClick={() => byFace(kind)}>{kind === 'face' ? <ScanFace size={20} /> : <FingerprintPattern size={20} />}用{faceLogin(kind)}</button>}
        {open.data?.signup && <p className="swap">{join ? '已经有账号？' : '还没有账号？'}<button type="button" className="link" onClick={() => (setJoin(!join), setWrong(''))}>{join ? '去登录' : '注册试用'}</button></p>}
        <Support />
      </form>
    </div>
  )
}

/** 一个手机号在几家企业上班时，先选一家；有新的企业添加了他，在这里填加入码 */
export function Choose({ me }: { me: Me }) {
  useEffect(noBars, [])
  return (
    <div className="login"><div className="box">
      <h1>{me.companies.length ? '进入哪家企业' : '加入企业'}</h1>
      {me.companies.map((c) => <button key={c.id} className="btn big" onClick={() => changeCompany(c.id)}>{c.name}</button>)}
      {me.invites.map((c) => <Invite key={c.id} c={c} temp={me.account.temp} />)}
      {!me.companies.length && !me.invites.length && <p className="soft">这个账号还没有加入企业，请让老板在“员工和权限”里添加你的手机号。</p>}
      <button className="link" onClick={leave}>退出登录</button>
    </div></div>
  )
}

function Invite({ c, temp }: { c: { id: number; name: string }; temp: boolean }) {
  const [code, setCode] = useState(''), [password, setPassword] = useState('')
  const [go, busy] = useSubmit(async () => (await post('/join', { company: c.id, code, password: temp ? password : null }), enter()))
  return (
    <form className="invite" onSubmit={(e) => (e.preventDefault(), go())}>
      <p><b>{c.name}</b> 邀请你加入</p>
      <Field label="加入码" hint="6 位，找这家企业的老板或管理员要"><Text value={code} maxLength={6} autoComplete="off" autoCapitalize="characters" required onChange={(v) => setCode(v.toUpperCase())} /></Field>
      {temp && <Field label="换一个新密码" hint="你现在的密码是别人设的。至少 8 位"><Text type="password" value={password} minLength={8} autoComplete="new-password" required onChange={setPassword} /></Field>}
      <button className="btn main" disabled={busy}>加入</button>
    </form>
  )
}

export function Blocked({ me }: { me: Me }) {
  useEffect(noBars, [])
  return (
    <div className="login"><div className="box">
      <h1>现在不能使用</h1>
      <p className="wrong">{me.blocked}</p>
      <Support />
      {(me.companies.length > 1 || me.invites.length > 0) && <a className="btn" href="/choose">换一家企业</a>}
      <button className="btn" onClick={leave}>退出登录</button>
    </div></div>
  )
}
