import { useEffect, useState } from 'react'
import { client, post, useGet } from '../api'
import { noBars, platform, server, serverEditable, setServer } from '../native'
import type { Me } from '../session'
import { changeCompany, leave } from '../shell'
import { Field, Text, useSubmit } from '../ui'

const enter = async () => {
  client.clear()
  location.href = '/'
}

export function Login() {
  useEffect(noBars, [])      // 手机 App 的登录页不要原生导航栏和标签栏
  const [join, setJoin] = useState(false), [f, setF] = useState({ phone: '', password: '', name: '', company: '' }), [wrong, setWrong] = useState(''), [busy, setBusy] = useState(false)
  const [address, setAddress] = useState(server()), [checked, setChecked] = useState(server())
  // 测试包改了服务器地址，就去新地址问一下开不开放注册
  const open = useGet(serverEditable && !checked ? null : '/open', serverEditable ? { at: checked } : undefined)
  const check = () => (setServer(address), setChecked(server()))
  const set = (k: keyof typeof f) => (v: string) => (setF({ ...f, [k]: v }), setWrong(''))
  const go = async (e: React.FormEvent) => {
    e.preventDefault()
    if (serverEditable) setServer(address)
    setBusy(true)
    try {
      await post(join ? '/signup' : '/login', join ? f : { phone: f.phone, password: f.password })
      await enter()
    } catch (x) {
      setWrong((x as Error).message)
      setBusy(false)
    }
  }
  return (
    <div className="login">
      <form onSubmit={go}>
        <div className="logo"><img src="/icon.svg" alt="" /><div><h1>进销存</h1><span className="mute">{join ? '注册后可以免费试用' : '进货、销售、库存、收付款'}</span></div></div>
        {join && <><Field label="企业名称"><Text value={f.company} onChange={set('company')} placeholder="例如：王记批发部" autoFocus required /></Field><Field label="你的名字"><Text value={f.name} onChange={set('name')} autoComplete="name" required /></Field></>}
        {serverEditable && <Field label="服务器地址" hint={platform === 'android' ? '本机调试用 http://127.0.0.1:8000' : '测试用，例如 http://192.168.1.5:8000'}><Text value={address} onChange={(v) => (setAddress(v), setWrong(''))} onBlur={check} disabled={busy} inputMode="url" autoCapitalize="none" autoCorrect="off" required /></Field>}
        <Field label="手机号"><Text value={f.phone} onChange={(v) => set('phone')(v.replace(/\D/g, '').slice(0, 11))} inputMode="numeric" autoComplete="username" autoFocus={!join && platform !== 'ios' && platform !== 'android'} required /></Field>
        <Field label="密码" hint={join ? '至少 8 位' : undefined}><Text type="password" value={f.password} onChange={set('password')} autoComplete={join ? 'new-password' : 'current-password'} required /></Field>
        {wrong && <p className="wrong" role="alert">{wrong}</p>}
        <button className="btn main big" disabled={busy}>{busy ? '请稍等…' : join ? '注册并进入' : '登录'}</button>
        {open.data?.signup && <p className="swap">{join ? '已经有账号？' : '还没有账号？'}<button type="button" className="link" onClick={() => (setJoin(!join), setWrong(''))}>{join ? '去登录' : '注册试用'}</button></p>}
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
      {(me.companies.length > 1 || me.invites.length > 0) && <a className="btn" href="/choose">换一家企业</a>}
      <button className="btn" onClick={leave}>退出登录</button>
    </div></div>
  )
}
