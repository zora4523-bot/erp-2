export interface DocumentWriter {
  createFile(o: { name: string }): Promise<{ ready: boolean }>
  writeFile(o: { data: string; last: boolean }): Promise<{ saved?: boolean } | void>
  cancelFile(): Promise<void>
}

/** 每次过桥的 Base64 不超过 256 KiB，等上一段写完再读下一段。 */
export async function writeDocument(writer: DocumentWriter, blob: Blob, name: string) {
  if (!blob.size) throw new Error('服务器返回的文件为空')
  if (!(await writer.createFile({ name })).ready) return
  try {
    const size = 192 * 1024
    for (let i = 0; i < blob.size; i += size) {
      const bytes = new Uint8Array(await blob.slice(i, i + size).arrayBuffer())
      let binary = ''
      for (let j = 0; j < bytes.length; j += 8192) {
        binary += String.fromCharCode(...bytes.subarray(j, j + 8192))
      }
      await writer.writeFile({ data: btoa(binary), last: i + size >= blob.size })
    }
  } catch (error) {
    await writer.cancelFile().catch(() => {})
    throw error
  }
}
