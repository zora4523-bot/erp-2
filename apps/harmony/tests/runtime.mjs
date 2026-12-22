import { DatabaseSync } from 'node:sqlite'
// Runs the project sources directly. TypeScript transpilation is for tests, never an ArkTS compiler substitute.
import { readFileSync } from 'node:fs'
import { dirname, join, normalize, posix } from 'node:path'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
const resolveWeb = createRequire(new URL('../../web/package.json', import.meta.url)).resolve
const { build } = await import(pathToFileURL(resolveWeb('rolldown')).href)

export const project = dirname(dirname(fileURLToPath(import.meta.url)))
export const read = path => readFileSync(join(project, path), 'utf8')
export const native = 'entry/src/main/ets/'
export const entry = 'resource://rawfile/index.html'
const compiled = new Map()
await Promise.all([
  ...['Routes','Policy','Port','Transport','Session','Ticket'].map(k => 'core/' + k),
  ...['Vault','Reminders','Files','Printer','Journal','Retention'].map(k => 'device/' + k), 'web/host', 'web/api',
].map(async name => {
  const web = name.startsWith('web/'), key = web ? name : native + name
  const {output} = await build({
    input: join(project,key + (web ? '.ts' : '.ets')), moduleTypes: { '.ets': 'ts' },
    external: (_id, importer) => !!importer, write: false, output: { format: 'cjs' },
  })
  compiled.set(key, output[0].code)
}))

// A closed test loader. Only code in this app and injected SDK doubles are reachable.
export function loadModules(kits = {}, globals = {}) {
  const modules = new Map()
  const load = name => {
    if (Object.hasOwn(kits, name)) return kits[name]
    if (modules.has(name)) return modules.get(name)
    if (!/^(?:entry\/src\/main\/ets\/(?:core|device|entryability)|web)\/\w+$/.test(name)) throw Error('Unstubbed SDK module ' + name)
    if (!compiled.has(name)) throw Error('No test source ' + name)
    const exports = {}
    modules.set(name, exports)
    const require = path => load(path.startsWith('.') ? posix.join(posix.dirname(name), path) : path)
    runInNewContext(compiled.get(name), {
      exports, require, JSON, Error, Uint8Array, Uint8ClampedArray, ArrayBuffer, TextDecoder, TextEncoder, atob, btoa,
      setTimeout, clearTimeout, setInterval, clearInterval, URLSearchParams, console, crypto, CustomEvent, ...globals,
    }, { filename: normalize(name) })
    return exports
  }
  return load
}

export const req = (path, method = 'GET', body, op = 'api') => ({
  method, path, op, body: body === undefined ? '' : typeof body === 'string' ? body : JSON.stringify(body),
})
export const sys = (op, body) => req('', '', body, op)
export const parse = r => JSON.parse(r.payload)
const util = {
  TextEncoder: { create: () => ({ encodeInto: text => new TextEncoder().encode(text) }) },
  TextDecoder: { create: () => ({ decodeToString: b => new TextDecoder().decode(b) }) },
  Base64Helper: class { encodeToStringSync(b) { return Buffer.from(b).toString('base64') } },
}
class Request {
  constructor(url, method, headers, body) { Object.assign(this, { url, method, headers, body }) }
}
export function response(status, value, type = 'application/json') {
  const data = value instanceof Uint8Array ? value : new TextEncoder().encode(JSON.stringify(value))
  return { statusCode: status, headers: { 'content-type': type }, data }
}
const tags = ['ALIAS','SECRET','DATA_LABEL_NORMAL_1','ACCESSIBILITY','CONFLICT_RESOLUTION','AUTH_TYPE',
  'REQUIRE_PASSWORD_SET','RETURN_TYPE','AUTH_TOKEN','AUTH_CHALLENGE']
const alias = q => new TextDecoder().decode(q.get('ALIAS'))
export function runtime(exchange, initial = {}) {
  const state = {
    assets: new Map(), bar: [], ready: false, notifications: [], permission: false, tasks: [], writes: [], urls: [],
    tab: entry, replies: [], events: [], lastPrint: 'cancel', printListeners: new Map(), barcode: '6920000002055',
    ...initial
  }
  const rcp = {
    Request, createSession: config => ({
      cancel() {}, close() {},
      async fetch(r) {
        if (!r.url.startsWith('http://127.0.0.1:18084/api/')) throw Error('Unexpected request')
        const path = r.url.slice('http://127.0.0.1:18084/api'.length)
        state.urls.push(r.method + ' ' + path.split('?')[0])
        const { data, ...res } = await exchange(r, path, config)
        const limit=state.chunkSize??8191
        for (let i = 0; i < data.length; i += limit) r.destination(data.slice(i,i+limit).buffer)
        return res
      }
    })
  }
  const task = {
    on(name, fn) { state.printListeners.set(name,fn) },
    off(name) { state.printListeners.delete(name) },
  }
  const print = { print: async () => {
    setTimeout(() => state.printListeners.get(state.lastPrint)?.(), 5)
    return task
  } }
  const workScheduler = {
    NetworkType: { NETWORK_TYPE_ANY: 0 },
    startWork: job => { if (state.failSchedule) throw Error('schedule'); state.tasks.push(job) },
    stopWork: () => { state.tasks = [] },
    async getWorkStatus(id) { return state.tasks.find(x => x.workId === id) },
  }
  const asset = {
    Tag: Object.fromEntries(tags.map(t => [t,t])), Accessibility: { DEVICE_UNLOCKED: 1, DEVICE_FIRST_UNLOCKED: 2 },
    ErrorCode: { NOT_FOUND: 404 }, ConflictResolution: { OVERWRITE: 1 }, AuthType: { ANY: 1, NONE: 0 },
    ReturnType: { ATTRIBUTES: 0, ALL: 1 },
    async query(q) {
      if (state.storageDown) throw Error('asset')
      const v = state.assets.get(alias(q))
      if (!v) throw { code: 404 }
      if (q.get('RETURN_TYPE') && v.has('AUTH_TYPE') && v.get('AUTH_TYPE') && !q.has('AUTH_TOKEN')) throw Error('user auth required')
      return [v]
    },
    async remove(q) { if (state.cannotErase) throw Error(); state.assets.delete(alias(q)) },
    async add(q) {
      if (state.noPasscode && q.get('REQUIRE_PASSWORD_SET')) throw Error('passcode')
      state.assets.set(alias(q), q)
    },
    async preQuery() { return new Uint8Array(32) },
    async postQuery() { state.released = true },
  }
  const userAuth = {
    UserAuthResultCode: { SUCCESS: 12500000 }, UserAuthType: { FACE: 2, FINGERPRINT: 4 }, AuthTrustLevel: { ATL2: 2 },
    getAvailableStatus() { if (state.noBio) throw Error('disabled') },
    getUserAuthInstance() {
      let listener
      return { on(_, handler) { listener = handler }, off() {}, start() {
        listener.onResult({ result: state.rejectBio ? 1 : 12500000, token: new Uint8Array(16) })
      } }
    }
  }
  const notificationManager = {
    SlotType: { SERVICE_INFORMATION: 2 }, ContentType: { NOTIFICATION_CONTENT_BASIC_TEXT: 1 }, isNotificationEnabled: async () => state.permission,
    async requestEnableNotification() {}, async cancel() { state.notifications = [] },
    async publish(note) { state.note = note; state.notifications.push(note.content.normal) }
  }
  const picker = {
    DocumentSaveOptions: class {}, DocumentSelectOptions: class {},
    DocumentViewPicker: class {
      async save() { return state.chooseFile ? ['file://output'] : [] }
      async select(options) { state.filters = [...options.fileSuffixFilters]; return state.chooseFile ? ['file://input'] : [] }
    }
  }
  const fileIo = {
    OpenMode: { READ_ONLY: 0, WRITE_ONLY: 1, TRUNC: 2 },
    async open() { state.cursor = 0; return { fd: 2 } }, async close() { state.closed = true }, async fsync() { state.synced = true },
    async stat() { return { size: state.declaredSize ?? state.input.length } }, async read(_,target) {
      if (state.onRead) await state.onRead()
      const next = state.input.subarray(state.cursor,state.cursor + Math.min(target.byteLength, state.maxRead || 7001))
      new Uint8Array(target).set(next); state.cursor += next.byteLength
      return next.length
    },
    async write(_,data) { const n = Math.min(data.byteLength, state.maxWrite??8192); state.writes.push(Buffer.from(data.slice(0, n))); return n }
  }
  class WebResourceResponse {
    ready = Promise.resolve()
    setResponseIsReady(v) {
      if (!v) this.ready = new Promise(resolve => { this.done = resolve })
      else this.done()
    }
    setResponseCode(code) { this.code = code }
    setResponseHeader(headers) { this.headers = headers }
    setResponseData(data) { this.data = data }
    setResponseMimeType(mime) { this.type = mime }
    setReasonMessage() {}
  }
  const photoAccessHelper = {
    PhotoSelectOptions: class {}, PhotoViewMIMETypes: { IMAGE_TYPE: 1 },
    PhotoViewPicker: class { async select() { return {photoUris:state.photo ? ['file://selected'] : []} } }
  }
  // Simulate image source and encoder separately. Input is a serialized fixture, no device data.
  const image = {
    PropertyKey: {ORIENTATION:0},
    createImageSource: () => ({
      getImageInfo: async () => ({size:state.imageSize || {width:1800,height:900}}),
      getImageProperty: async () => state.orientation || '1',
      createPixelMap: async opts => {
        state.scaled = opts.desiredSize
        return {flip: async (x,y) => {state.flipped=[x,y]}, rotate: async angle => {state.angle=angle},
          release: async () => {state.mapReleased=true}}
      },
      release: async () => {state.sourceReleased=true}
    }),
    createImagePacker: () => ({
      packToData: async (_map,opts) => {state.encoding=opts;return Uint8Array.from(state.photo).buffer},
      release: async () => {state.packerReleased=true}
    })
  }
  const socket = {
    SppType:{SPP_RFCOMM:1},
    sppConnect(id,options,callback) {
      state.chosen = id
      state.connection = options
      callback(state.refuseSpp ? Error('refused') : undefined, 7)
    },
    async sppWriteAsync(fd,bytes) {
      state.strips ??= []
      state.strips.push(new Uint8Array(bytes))
      if (state.sppPending) await state.sppPending
      if (state.writeError) throw Error('write')
    },
    sppCloseClientSocket() { state.sppClosed = (state.sppClosed || 0) + 1 },
  }
  class Canvas {
    measureText(line) { return {width:Array.from(line).length * 22} }
    fillRect() {}
    fillText(line) { state.lines ??= []; state.lines.push(line) }
    getImageData(_x,_y,w,h) {
      const data = new Uint8ClampedArray(w*h*4).fill(255)
      data.fill(0,0,3)
      return {data}
    }
  }
  const ui = {getPromptAction:()=>({
    async showActionMenu({buttons}) {
      state.menus ??= []
      state.menus.push(buttons.map(b => b.text))
      return {index:state.choices?.shift() ?? 0}
    },
    async showDialog() { return { index:state.confirm ? 1 : 0 } },
  })}
  const load = loadModules({
    [native + 'core/Target']: { LAB: true, APP_ID:'com.erp2.harmony.integration.lab', ORIGIN: 'http://127.0.0.1:18084', LAB_ORIGIN:'http://127.0.0.1:18084', ...state.target },
    BuildProfile: { DEBUG: true, BUNDLE_NAME: 'com.erp2.harmony.integration.lab', VERSION_NAME: '1.0.0', ...state.profile },
    '@kit.RemoteCommunicationKit': { rcp }, '@kit.ArkTS': { util }, '@kit.ArkData': { relationalStore: state.rdb || memoryStore().rdb },
    '@kit.AbilityKit': {
      abilityAccessCtrl: { createAtManager: () => ({ requestPermissionsFromUser: async () => ({authResults:[state.bluetooth ? 0 : -1]}) }) },
      wantAgent: { OperationType: { START_ABILITY: 0 }, WantAgentFlags: { CONSTANT_FLAG: 1 }, getWantAgent: async v => v } }, '@kit.ArkWeb': {},
    '@kit.AssetStoreKit': { asset }, '@kit.UserAuthenticationKit': { userAuth }, '@kit.TelephonyKit': { call: {
      hasVoiceCapability: () => !!state.voice, makeCall: async (_, number) => { state.dial = number }
    } },
    '@kit.BasicServicesKit': { print }, '@kit.ConnectivityKit': {
      socket, connection: {getPairedDevices: () => state.paired ?? [], getRemoteDeviceName: () => '测试设备'}
    }, '@kit.ArkUI': {LengthMetricsUnit:{PX:0}}, '@kit.CoreFileKit': { picker, fileIo },
    '@kit.NotificationKit': { notificationManager }, '@kit.BackgroundTasksKit': { workScheduler },
    '@kit.ScanKit': {
      scanCore: { ScanType: { ALL: 0 } }, scanBarcode: { startScanForResult: async () => ({ originalValue: state.barcode }) },
    },
    '@kit.CameraKit': {}, '@kit.ImageKit': { image }, '@kit.MediaLibraryKit': { photoAccessHelper },
  }, { WebResourceResponse, RenderingContextSettings: class {}, OffscreenCanvasRenderingContext2D: Canvas })
  const { Session } = load(native + 'core/Session')
  const { Port } = load(native + 'core/Port')
  const web = {
    getUrl: () => state.tab, deleteJavaScriptRegister() { state.deleted = true },
    createWebPrintDocumentAdapter() { return {} },
    async runJavaScript(script) {
      if (state.inject) return state.inject(script)
      state.replies.push(script)
    },
  }
  const session = new Session({ moveAbilityToBackground: async () => { state.minimized = true } }, ui, web)
  const port = new Port(web, session, bar => { state.bar = bar }, () => { state.ready = true }, () => { state.fault = true })
  return { port, session, web, state, load, run: (request, epoch = session.epoch) => session.run(request, epoch) }
}

// Use only a loopback fixture. The fixture is ephemeral and must opt in to UI writes.
export const fromLab = async (r, path) => {
  const port = process.env.ERP_LAB_PORT
  if (!/^[1-9]\d{3,4}$/.test(port ?? '')) throw Error('ERP_LAB_PORT required')
  const actual = await fetch('http://127.0.0.1:' + port + '/api' + path, {
    method: r.method, headers: r.headers, body: r.body, redirect: 'error', signal: AbortSignal.timeout(15000)
  })
  if (actual.headers.get('x-erp-fixture') !== 'harmony-disposable') throw Error('Unexpected service')
  return response(actual.status, new Uint8Array(await actual.arrayBuffer()), actual.headers.get('content-type') || '')
}

export function memoryStore() {
  const db = new DatabaseSync(':memory:')
  const settings = []
  const rdb = { SecurityLevel: {S3:3}, async getRdbStore(_,opts) {
    settings.push(opts)
    return {
      async executeSql(sql,args=[]) { db.prepare(sql).run(...args) },
      async querySql(sql,args=[]) {
        const row = db.prepare(sql).get(...args)
        return {goToFirstRow:() => !!row, getString:() => row.value, close() {}}
      },
      async close() {}
    }
  } }
  return { db, rdb, settings }
}
