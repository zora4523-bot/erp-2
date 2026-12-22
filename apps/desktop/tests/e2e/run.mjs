/**
 * 端到端：真的服务端、真的数据库、真的 Electron 窗口，由测试在进程里点页面、按键盘。
 * 用法：npm run build && node tests/e2e/run.mjs [只跑名字里有这个词的]
 * 服务端默认用仓库的 .venv-app 起，三组各用一套、同时跑。
 * 在 Windows 上让服务端跑在 WSL 里，把它打印的那行 JSON 放进 ERP_E2E，三组依次跑。
 */
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createInterface } from 'node:readline'
import { resolve } from 'node:path'

const here = fileURLToPath(new URL('.', import.meta.url)), root = resolve(here, '../../../..'), only = process.argv[2] ?? ''
const electron = process.env.ERP_EXE ?? createRequire(import.meta.url)('electron')

async function serve() {
  const server = spawn(process.env.ERP_PY ?? resolve(root, '.venv-app/bin/python'), ['-B', resolve(here, 'server.py')], { stdio: ['pipe', 'pipe', 'inherit'] })
  const info = await new Promise((ok, no) => {
    createInterface({ input: server.stdout }).on('line', (l) => l.startsWith('{') && ok(l))
    server.once('exit', () => no(new Error('服务端没有起来')))
  })
  return { info, stop: () => server.stdin.end() }
}
async function run(group) {
  const { info, stop } = process.env.ERP_E2E ? { info: process.env.ERP_E2E, stop: () => {} } : await serve()
  const env = { ...process.env, ERP_E2E: info, ERP_ONLY: only, ERP_GROUP: group }
  delete env.ELECTRON_RUN_AS_NODE
  const app = spawn(electron, [resolve(here, 'main.cjs')], { stdio: ['ignore', 'pipe', 'inherit'], env })
  let out = ''
  app.stdout.on('data', (d) => (group ? (out += d) : process.stdout.write(d)))          // 几组同时跑时等跑完再整段打印
  const code = await new Promise((ok) => app.on('exit', ok))
  stop()
  if (group) console.log(`【${group}】\n` + out.trimEnd())
  return code
}
const codes = await Promise.all((process.env.ERP_E2E || process.env.ERP_PERF || only ? [''] : ['页面', '单据', '会话']).map(run))
process.exitCode = codes.some((c) => c !== 0) ? 1 : 0
