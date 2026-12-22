/** 真正往外发请求的地方：用系统的代理和证书，不存 Cookie 和缓存。页面的分区连不出去，和这里互不相通。 */
import { app, session } from 'electron'
import type { Fetcher } from './http'

/**
 * Chromium 在复用的连接上还没收到答复就断开时，会自己把请求再发一遍，POST 也一样，而且不告诉我们。
 * 审核会被答“已审核”，打印会多记一次。只有全新的连接上它才不重发，所以写入单独一块分区，每次新开连接，用完就关。
 * HTTP/2 和 QUIC 把很多请求放在一条连接里，做不到这一点，整个程序都不用它们。
 */
export function prepare() {          // 要在 app ready 之前叫
  app.commandLine.appendSwitch('disable-http2')
  app.commandLine.appendSwitch('disable-quic')
}

export function transport(): Fetcher {
  const read = session.fromPartition('erp-net', { cache: false }), write = session.fromPartition('erp-send', { cache: false })
  return (url, init) => init.method === 'GET' ? read.fetch(url, init) : write.fetch(url, { ...init, headers: { ...(init.headers as Record<string, string>), Connection: 'close' } })
}
