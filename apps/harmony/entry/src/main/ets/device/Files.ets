import { common } from '@kit.AbilityKit'
import { fileIo as fs, picker } from '@kit.CoreFileKit'
import { photoAccessHelper } from '@kit.MediaLibraryKit'
import { camera, cameraPicker } from '@kit.CameraKit'
import { image } from '@kit.ImageKit'
import { Answer, fail } from '../core/Policy'
import { Download, Transport } from '../core/Transport'

const MB = 1024 * 1024
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

function zipHeader(buffer: ArrayBuffer): boolean {
  const data = new Uint8Array(buffer)
  return data.length > 4 && data[0] === 80 && data[1] === 75 && data[2] === 3 && data[3] === 4
}

async function jpeg(uri: string): Promise<ArrayBuffer> {
  try {
    const file = await fs.open(uri, fs.OpenMode.READ_ONLY)
    try {
      const source = image.createImageSource(file.fd)
      try {
        const size = (await source.getImageInfo()).size
        if (size.width * size.height > 100000000) throw new Error('照片尺寸过大')
        const scale = Math.min(1, 900 / Math.max(size.width, size.height))
        const orientation = await source.getImageProperty(image.PropertyKey.ORIENTATION).catch((): string => '')
        const map = await source.createPixelMap({
          editable: true,
          desiredSize: { width: Math.max(1, Math.round(size.width * scale)), height: Math.max(1, Math.round(size.height * scale)) }
        })
        try {
          // Apply EXIF before re-encoding without location or other source metadata.
          if (['2','Top-right','5','Left-top','7','Right-bottom'].includes(orientation)) await map.flip(true, false)
          if (['4','Bottom-left'].includes(orientation)) await map.flip(false, true)
          if (['3','Bottom-right'].includes(orientation)) await map.rotate(180)
          if (['6','Right-top','7','Right-bottom'].includes(orientation)) await map.rotate(90)
          if (['8','Left-bottom','5','Left-top'].includes(orientation)) await map.rotate(270)
          const packer = image.createImagePacker()
          try { return await packer.packToData(map, { format: 'image/jpeg', quality: 82 }) }
          finally { await packer.release() }
        } finally { await map.release() }
      } finally { await source.release() }
    } finally { await fs.close(file) }
  } catch { throw new Error('请换用其他照片') }
}

export class Files {
  private context: common.UIAbilityContext
  constructor(context: common.UIAbilityContext) { this.context = context }

  async photo(source: string, transport: Transport, token: string, company: number, current: () => boolean): Promise<Answer> {
    try {
      let uri = ''
      if (source === 'camera') {
        try {
          const capture = await cameraPicker.pick(this.context, [cameraPicker.PickerMediaType.PHOTO],
            { cameraPosition: camera.CameraPosition.CAMERA_POSITION_BACK })
          if (capture.resultCode === 0) uri = capture.resultUri
        } catch { return fail(422, '系统相机未能完成拍照，可从相册选图') }
      } else {
        const options = new photoAccessHelper.PhotoSelectOptions()
        options.MIMEType = photoAccessHelper.PhotoViewMIMETypes.IMAGE_TYPE
        options.maxSelectNumber = 1
        const chosen = await new photoAccessHelper.PhotoViewPicker().select(options)
        uri = chosen.photoUris[0]
      }
      if (!uri || !current()) return fail(499, '已取消选图')
      const body = await jpeg(uri)
      if (!current()) return fail(409, '登录状态已变更')
      if (!body.byteLength || body.byteLength > 2 * MB) return fail(413, '图片过大，请换一张')
      return transport.api('POST', '/files', token, company, body)
    } catch { return fail(422, '选图或解码失败，请换用其他照片') }
  }

  async importSheet(path: string, transport: Transport, token: string, company: number, current: () => boolean): Promise<Answer> {
    try {
      const bundle = path === '/vendor/bundles' || path.startsWith('/vendor/bundles?')
      const options = new picker.DocumentSelectOptions()
      options.maxSelectNumber = 1
      options.fileSuffixFilters = [bundle ? '.zip' : '.xlsx']
      const selected = await new picker.DocumentViewPicker(this.context).select(options)
      if (!current() || selected.length !== 1) return fail(499, '已取消导入')
      const file = await fs.open(selected[0], fs.OpenMode.READ_ONLY)
      let data: ArrayBuffer
      try {
        const size = (await fs.stat(file.fd)).size
        if (size <= 0 || size > (bundle ? 30 : 8) * MB) return fail(413, bundle ? '请选择 30 MB 以内的页面包' : '请选择 8 MB 以内的 Excel 文件')
        data = new ArrayBuffer(size)
        const target = new Uint8Array(data)
        let offset = 0
        while (offset < size && current()) {
          const part = new ArrayBuffer(Math.min(size - offset, 256 * 1024))
          const count = await fs.read(file.fd, part)
          if (count <= 0) break
          target.set(new Uint8Array(part, 0, count), offset)
          offset += count
        }
        if (offset !== size || !zipHeader(data)) return fail(415, '请重新选择完整的文件')
      } finally { await fs.close(file) }
      if (!current()) return fail(409, '登录状态已变更')
      return transport.api('POST', path, token, company, data)
    } catch { return fail(422, '文件读取失败，请重新选择完整的文件') }
  }

  async save(path: string, transport: Transport, token: string, company: number, current: () => boolean): Promise<Answer> {
    try {
      const download = new Download()
      const data = await transport.send('GET', path, token, company, undefined, 24 * MB, false, download)
      if (data.status !== 200) return data.json()
      if (!current()) return fail(409, '登录状态已变更')
      if (data.mime !== XLSX || !zipHeader(download.read(0, 5))) return fail(415, '工作簿为空或格式错误')
      const options = new picker.DocumentSaveOptions()
      const title = path.includes('/template') ? '导入模板' : '导出'
      options.newFileNames = ['ERP2-' + title + '-' + Date.now().toString() + '.xlsx']
      const uris = await new picker.DocumentViewPicker(this.context).save(options)
      if (!current() || uris.length !== 1) return fail(499, '已取消保存')
      const file = await fs.open(uris[0], fs.OpenMode.WRITE_ONLY | fs.OpenMode.TRUNC)
      try {
        let start = 0
        let limit = 256 * 1024
        while (start < download.size && current()) {
          const part = download.read(start, limit)
          const written = await fs.write(file.fd, part)
          if (written <= 0 || written > part.byteLength) break
          limit = written < part.byteLength ? written : Math.min(256 * 1024, limit * 2)
          start += written
        }
        if (start !== download.size) return fail(502, '文件写入中断，请删除不完整的副本再导出')
        await fs.fsync(file.fd)
      } finally { await fs.close(file) }
      return new Answer(200)
    } catch { return fail(502, '保存未完成，请检查可用空间和目标文件') }
  }
}
