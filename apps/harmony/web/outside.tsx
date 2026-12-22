// 页面以外的事在鸿蒙里的替身。拨号交给系统电话；桥不传网址，外部网页只把地址给他看。
import type { ReactNode } from 'react'
import { device } from './api'
import { ask, toast } from './ui'

export const Dial = ({ number, children }: { number: string; children: ReactNode }) =>
  <button type="button" className="link" onClick={() => device('dial', number).catch((e) => toast(e.message, 'bad'))}>{children}</button>

export const WebLink = ({ href, children }: { href: string; children: ReactNode }) =>
  <button type="button" className="link" onClick={() => ask({ title: '请在浏览器里打开这个地址', body: href, ok: '知道了' })}>{children}</button>

/** 页面不能写本机存储，这类小事只在 App 打开期间记住 */
const notes = new Map<string, string>()
export const kept = (key: string) => notes.get(key) ?? null
export const keep = (key: string, value: string) => void notes.set(key, value)
