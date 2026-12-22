import { useState, type FormEvent } from 'react'
import { useOpsAuth } from '../auth'
import { Field, Text } from '../ui'

const GENERIC_ERROR = '账号、密码或动态码不正确'

export function LoginPage() {
  const { login } = useOpsAuth()
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (busy) return
    const cleanPhone = phone.trim()
    const cleanCode = code.trim()
    if (!/^\d{11}$/.test(cleanPhone) || !password || !/^\d{6}$/.test(cleanCode)) {
      setError(GENERIC_ERROR)
      return
    }
    setBusy(true)
    setError('')
    try {
      await login({ phone: cleanPhone, password, code: cleanCode })
      setPassword('')
      setCode('')
    } catch (err) {
      const msg = err instanceof Error ? err.message : GENERIC_ERROR
      setError(msg || GENERIC_ERROR)
      setCode('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form onSubmit={handleSubmit} autoComplete="off">
        <div className="v-login-head">
          <span className="v-brand-mark">运</span>
          <div>
            <h1>运营后台</h1>
            <small>平台内部治理 · 双因素认证登录</small>
          </div>
        </div>

        {error && (
          <div className="wrong" role="alert">
            {error}
          </div>
        )}

        <Field label="手机号" must>
          <Text
            value={phone}
            inputMode="numeric"
            autoFocus
            autoComplete="username"
            placeholder="请输入 11 位手机号"
            onChange={(v) => setPhone(v.replace(/\D/g, '').slice(0, 11))}
          />
        </Field>

        <Field label="登录密码" must>
          <Text
            type="password"
            value={password}
            autoComplete="current-password"
            placeholder="请输入密码"
            onChange={setPassword}
          />
        </Field>

        <Field label="动态验证码（6 位）" must hint="请打开身份验证器查看当前动态码">
          <Text
            value={code}
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="6 位数字动态码"
            onChange={(v) => setCode(v.replace(/\D/g, '').slice(0, 6))}
          />
        </Field>

        <button type="submit" className="btn main big block" disabled={busy}>
          {busy ? '登录中…' : '登录'}
        </button>
      </form>
    </div>
  )
}
