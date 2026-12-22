import { asset } from '@kit.AssetStoreKit'
import { userAuth } from '@kit.UserAuthenticationKit'
import { util } from '@kit.ArkTS'
import { BusinessError } from '@kit.BasicServicesKit'
import { ORIGIN } from '../core/Target'

export const KEY = 'device'
export const TEMP_KEY = 'candidate'
export const TASK = 'reminder'
export const SESSION = 'session'

function bytes(value: string): Uint8Array {
  return util.TextEncoder.create().encodeInto(value)
}

function params(name: string): asset.AssetMap {
  const query: asset.AssetMap = new Map()
  query.set(asset.Tag.ALIAS, bytes('erp2/' + name + '/' + ORIGIN))
  return query
}

export function methods(): userAuth.UserAuthType[] {
  const available: userAuth.UserAuthType[] = []
  for (const kind of [userAuth.UserAuthType.FACE, userAuth.UserAuthType.FINGERPRINT]) {
    try {
      userAuth.getAvailableStatus(kind, userAuth.AuthTrustLevel.ATL2)
      available.push(kind)
    } catch {}
  }
  return available
}

export async function store(name: string, value: string, label: string): Promise<void> {
  const record = params(name)
  record.set(asset.Tag.SECRET, bytes(value))
  record.set(asset.Tag.DATA_LABEL_NORMAL_1, bytes(label))
  record.set(asset.Tag.ACCESSIBILITY, (name === KEY || name === TEMP_KEY || name === SESSION) ? asset.Accessibility.DEVICE_UNLOCKED : asset.Accessibility.DEVICE_FIRST_UNLOCKED)
  record.set(asset.Tag.CONFLICT_RESOLUTION, asset.ConflictResolution.OVERWRITE)
  if (name === KEY || name === TEMP_KEY) {
    record.set(asset.Tag.AUTH_TYPE, asset.AuthType.ANY)
  }
  if (name === KEY || name === TEMP_KEY || name === SESSION) record.set(asset.Tag.REQUIRE_PASSWORD_SET, true)
  try { await asset.add(record) }
  catch { throw new Error('安全存储写入失败') }
}

export async function forget(name: string): Promise<void> {
  try { await asset.remove(params(name)) }
  catch (e) { if ((e as BusinessError).code !== asset.ErrorCode.NOT_FOUND) throw new Error('安全存储不可用') }
}

export async function label(name: string): Promise<string> {
  try {
    const query = params(name)
    query.set(asset.Tag.RETURN_TYPE, asset.ReturnType.ATTRIBUTES)
    const records = await asset.query(query)
    if (records.length === 0) return ''
    return util.TextDecoder.create().decodeToString(records[0].get(asset.Tag.DATA_LABEL_NORMAL_1) as Uint8Array)
  } catch (e) {
    if ((name === TASK || name === SESSION) && (e as BusinessError).code !== asset.ErrorCode.NOT_FOUND) throw new Error('请检查系统安全存储')
    return ''
  }
}

function authenticate(challenge: Uint8Array): Promise<Uint8Array> {
  return new Promise<Uint8Array>((resolve, reject) => {
    const auth = userAuth.getUserAuthInstance({
      challenge: challenge, authType: methods(), authTrustLevel: userAuth.AuthTrustLevel.ATL2
    }, { title: '确认本人登录 ERP 2' })
    const handler: userAuth.IAuthCallback = {
      onResult: (result: userAuth.UserAuthResult) => {
        auth.off('result')
        if (result.result === userAuth.UserAuthResultCode.SUCCESS && result.token) resolve(result.token)
        else reject(new Error('认证取消或未通过，请用密码登录'))
      }
    }
    auth.on('result', handler)
    auth.start()
  })
}

export async function read(name: string): Promise<string> {
  const query = params(name)
  const handle: asset.AssetMap = new Map()
  try {
    if (name === KEY || name === TEMP_KEY) {
      const challenge = await asset.preQuery(query)
      handle.set(asset.Tag.AUTH_CHALLENGE, challenge)
      query.set(asset.Tag.AUTH_TOKEN, await authenticate(challenge))
      query.set(asset.Tag.AUTH_CHALLENGE, challenge)
    }
    query.set(asset.Tag.RETURN_TYPE, asset.ReturnType.ALL)
    const record = (await asset.query(query))[0]
    return util.TextDecoder.create().decodeToString(record.get(asset.Tag.SECRET) as Uint8Array)
  } catch {
    throw new Error('无法读取本机授权')
  } finally {
    try { if (handle.size > 0) await asset.postQuery(handle) }
    catch { throw new Error('本机认证结束失败') }
  }
}
