import { QRCodeSVG } from 'qrcode.react'
import { useEffect, useState } from 'react'
import { post } from '../api'

type Pair = { ticket: string; code: string; seconds: number }

export default function ComputerLogin({ onBack }: { onBack: () => void }) {
  const [pair, setPair] = useState<Pair>(),
    [message, setMessage] = useState(''),
    [round, setRound] = useState(0)
  useEffect(() => {
    let closed = false,
      timer: number
    const start = async () => {
      try {
        const p: Pair = await post('/qr/start')
        if (closed) return
        setPair(p)
        const until = Date.now() + p.seconds * 1000
        const check = async () => {
          try {
            const r = await post('/qr/poll', { ticket: p.ticket })
            if (closed) return
            if (r.ok) return location.replace('/')
            if (r.state === 'denied') setMessage('手机已取消登录')
            else if (r.state === 'expired' || Date.now() > until) setMessage('登录码已过期')
            else timer = window.setTimeout(check, 2000)
          } catch (e) {
            if (!closed) setMessage((e as Error).message)
          }
        }
        timer = window.setTimeout(check, 1800)
      } catch (e) {
        if (!closed) setMessage((e as Error).message)
      }
    }
    timer = window.setTimeout(start, 0)
    return () => {
      closed = true
      clearTimeout(timer)
    }
  }, [round])
  return (
    <div className="login">
      <div className="box">
        <h1>手机扫码登录</h1>
        {message ? (
          <>
            <p className="wrong">{message}</p>
            <button
              className="btn"
              onClick={() => {
                setPair(undefined)
                setMessage('')
                setRound(round + 1)
              }}
            >
              重新生成
            </button>
          </>
        ) : pair ? (
          <>
            <p className="soft">在已登录的手机点「更多 → 电脑登录」，扫码后核对下方数字。{pair.seconds} 秒内有效。</p>
            <div className="pair-code">
              <QRCodeSVG value={'erp2:login:' + pair.ticket} size={192} marginSize={3} level="M" />
              <strong>{pair.code}</strong>
            </div>
            <details>
              <summary>无法扫码？</summary>
              <p className="soft">在自己的手机输入下方配对串，切勿发给他人。</p>
              <code className="wrap">{pair.ticket}</code>
            </details>
          </>
        ) : (
          <p>正在生成登录码…</p>
        )}
        <button className="link" onClick={onBack}>
          返回密码登录
        </button>
      </div>
    </div>
  )
}
