import type { ReactNode } from 'react'

/** 页面以外的事：拨号、用浏览器打开网址、在这台设备上记一笔。鸿蒙有自己的同名文件 */
export const Dial = ({ number, children }: { number: string; children: ReactNode }) => <a href={`tel:${number}`}>{children}</a>

export const WebLink = ({ href, children }: { href: string; children: ReactNode }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>

export const kept = (key: string) => localStorage.getItem(key)
export const keep = (key: string, value: string) => localStorage.setItem(key, value)
