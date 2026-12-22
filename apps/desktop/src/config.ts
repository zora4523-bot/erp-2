/** 打包时写死的配置：连哪台服务器、哪个渠道、去哪里升级。运行时改不了。 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { checkOrigin } from './http'

export type Config = { channel: 'test' | 'release'; server: string; update: string; version: string }

/** X.Y.Z，X 从 1 起，各段不超过 65535，和安装包的版本号、服务器的下限一个写法 */
export const isVersion = (v: unknown) => typeof v === 'string' && /^[1-9]\d{0,4}(\.(0|[1-9]\d{0,4})){2}$/.test(v) && v.split('.').every((n) => Number(n) <= 65535)

export function readConfig(argv: string[], raw: any = JSON.parse(readFileSync(join(__dirname, 'config.json'), 'utf8'))): Config {
  if (!['test', 'release'].includes(raw.channel) || !isVersion(raw.version) || typeof raw.server !== 'string' || typeof raw.update !== 'string') throw new Error('安装包的配置不对，请重新安装')
  const test = raw.channel === 'test'
  let server = raw.server
  // 只有测试包能用参数换服务器，而且只许换成本机回环，给自动化测试用
  const given = test ? argv.find((a) => a.startsWith('--server='))?.slice(9) : undefined
  if (given) {
    if (!/^http:\/\/(127\.0\.0\.1|\[::1\]):\d{2,5}$/.test(given)) throw new Error('测试参数只能指向本机')
    server = given
  }
  checkOrigin(server, test)
  if (raw.update && !(URL.canParse(raw.update) && new URL(raw.update).protocol === 'https:')) throw new Error('升级地址必须是 HTTPS')
  return { channel: raw.channel, server, update: raw.update, version: raw.version }
}

/** a 比 b 旧 */
export function older(a: string, b: string): boolean {
  const x = a.split('.').map(Number), y = b.split('.').map(Number)
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] < (y[i] ?? 0)
  return false
}
