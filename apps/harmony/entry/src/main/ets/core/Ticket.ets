export interface Job {
  ref: number
  paper: string
  text: string
  mode: string
}
export function validJob(job: Job): boolean {
  return !!job && Object.keys(job).sort().join() === 'mode,paper,ref,text' &&
    Number.isSafeInteger(job.ref) && job.ref >= 0 && ['a4','triple','r58','r80'].includes(job.paper) &&
    typeof job.text === 'string' && ((job.mode === 'system' && job.text === '') ||
    (job.mode === 'spp' && job.ref > 0 && job.paper.startsWith('r') && job.text.length > 0 && job.text.length <= 24000))
}

// Each 32-dot strip is a separate GS v 0 image. Text never becomes a printer command.
export function strip(rgba: Uint8ClampedArray, width: number, height: number): ArrayBuffer {
  const stride = width / 8
  if ((width !== 384 && width !== 576) || height !== 32 || rgba.length !== width * height * 4) {
    throw new Error('小票像素格式错误')
  }
  const result = new Uint8Array(8 + stride * height)
  result.set([29, 118, 48, 0, stride, 0, height, 0])
  for (let pixel = 0; pixel < width * height; pixel++) {
    if (rgba[pixel * 4 + 3] > 127 && rgba[pixel * 4] < 140) {
      result[8 + (pixel >> 3)] |= 128 >> (pixel & 7)
    }
  }
  return result.buffer as ArrayBuffer
}
