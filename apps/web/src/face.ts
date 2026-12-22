/**
 * 刷脸和指纹登录的开启、关闭、续上。取钥匙和本机记录的事在 native.ts 的 face 里，这里管和服务器打交道的步骤。
 * 只有手机 App 里有；网页、Windows 和用不了的手机上 face.kind() 是 null，这里的事都不会发生。
 */
import { api, post } from './api'
import { face, faceLogin, server, type FaceKind } from './native'
import { ask, toast } from './ui'

type Key = { id: number; secret: string }

/** 开启：服务器发钥匙、存在本机，再刷一次脸或指纹确认真能用（iPhone 第一次会先弹出系统的“允许使用面容 ID”）。没过就撤销 */
export async function turnOnFace(phone: string, kind: FaceKind): Promise<boolean> {
  await turnOffFace()      // 这台手机上原来开给谁的都先撤掉，一台服务器只留一个
  try {
    const k = await post<Key>('/devices', { name: await face.name() })
    await face.turnOn({ id: k.id, phone }, k.secret)
  } catch (e) {
    toast((e as Error).message, 'bad')
    await face.forget()
    return false
  }
  if (typeof (await face.unlock(`验证一下，以后用${faceLogin(kind)}`)) === 'object') return true
  await turnOffFace()
  return false
}

/** 关闭：本机删掉，服务器上也作废。服务器那边没成功也不要紧：钥匙已经删了，没人拿得到 */
export async function turnOffFace() {
  const d = face.get()
  if (!d) return
  await face.forget()
  await api('DELETE', `/devices/${d.id}`).catch(() => {})
}

/** 自己改了密码：服务器把所有设备钥匙都作废了，这台手机原来开着的就换一把新的，接着能用 */
export async function renewFace(phone: string) {
  const d = face.get()
  if (!d || d.phone !== phone) return
  await face.forget()
  try {
    const k = await post<Key>('/devices', { name: await face.name() })
    await face.turnOn({ id: k.id, phone }, k.secret)
  } catch {
    await face.forget()
  }
}

const NO = 'erp.face-no'

/** 密码登录以后问一句要不要开。说过“不用了”的账号不再问，想开可以去“更多”里开 */
export async function offerFace(phone: string) {
  const kind = await face.kind()
  if (!kind || face.get()?.phone === phone) return
  const no: string[] = JSON.parse(localStorage.getItem(NO) ?? '[]')
  const me = `${server()}|${phone}`
  if (no.includes(me)) return
  const name = faceLogin(kind)
  const yes = await ask({ title: `下次用${name}？`, body: `不用再输密码，${kind === 'face' ? '看一眼手机' : '按一下指纹'}就能进来。随时可以在“更多”里关掉。`, ok: '开启', no: '不用了' })
  if (yes !== true) return localStorage.setItem(NO, JSON.stringify([...no, me]))
  if (await turnOnFace(phone, kind)) toast(`已开启${name}`)
}

/** 本次打开 App 后主动退出过：登录页就不自动弹刷脸或指纹，等他自己点 */
const LEFT = 'erp.left'
export const left = {
  mark: () => sessionStorage.setItem(LEFT, '1'),
  clear: () => sessionStorage.removeItem(LEFT),
  get: () => sessionStorage.getItem(LEFT) === '1',
}
