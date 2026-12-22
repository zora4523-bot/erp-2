import assert from 'node:assert/strict'
import test from 'node:test'
import { writeDocument } from '../src/native-file.ts'

function destination(options = {}) {
  const calls = []
  return {
    calls,
    async createFile({ name }) {
      calls.push(name)
      return { ready: true }
    },
    async writeFile({ data, last }) {
      calls.push([Buffer.from(data, 'base64'), last])
    },
    async cancelFile() { calls.push('取消') },
    ...options,
  }
}

test('导出分块后原样复原，只有末块发出结束标记', async () => {
  const length = 192 * 1024
  for (const size of [1, length, length * 2, length * 2 + 1]) {
    const data = Buffer.from(Uint8Array.from({ length: size }, (_, n) => n % 256))
    const file = destination()
    await writeDocument(file, new Blob([data]), '日汇总.xlsx')
    assert.equal(file.calls.shift(), '日汇总.xlsx')
    assert.equal(file.calls.length, Math.ceil(size / length))
    assert.deepEqual(Buffer.concat(file.calls.map(([chunk]) => chunk)), data)
    assert.deepEqual(file.calls.map(([, last]) => last), file.calls.map((_, i) => i === file.calls.length - 1))
  }
})

test('未选文件或重复提交未取得写入权时，不影响已有的写入', async () => {
  const refused = destination({ async createFile() { return { ready: false } } })
  await writeDocument(refused, new Blob(['a']), '库存.xlsx')
  assert.deepEqual(refused.calls, [])
  await assert.rejects(writeDocument(refused, new Blob([]), '空.xlsx'), /空/)
  const busy = destination({ async createFile() { throw new Error('另存中') } })
  await assert.rejects(writeDocument(busy, new Blob(['a']), '库存.xlsx'), /另存中/)
  assert.deepEqual(busy.calls, [])
})

test('中间写入失败会请求清理，清理失败不覆盖原始错误', async () => {
  let cleaned = 0
  const file = destination({
    async writeFile() { throw new Error('写入失败') },
    async cancelFile() { cleaned++; throw new Error('已关闭') },
  })
  await assert.rejects(writeDocument(file, new Blob(['a']), '库存.xlsx'), /写入失败/)
  assert.equal(cleaned, 1)
})
