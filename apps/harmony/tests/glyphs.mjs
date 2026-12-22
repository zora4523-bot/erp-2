// Verify that the browser actually draws Chinese with the page font. DOM text alone is insufficient.
import assert from 'node:assert/strict'
export async function chineseGlyphs(page) {
  const sample = await page.evaluate(async () => {
    await document.fonts.ready
    const glyphs = '登录企业商品库存销售退货付款收银积分发票'
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 56
    const ctx = canvas.getContext('2d', {willReadFrequently:true})
    const family = getComputedStyle(document.body).fontFamily
    const patterns = []
    let minimumInk = Infinity
    for (const ch of glyphs) {
      ctx.clearRect(0, 0, 56, 56)
      ctx.font = '40px ' + family
      ctx.fillText(ch, 4, 42)
      const mask = ctx.getImageData(0, 0, 56, 56).data.filter((_, n) => n % 4 === 3)
      minimumInk = Math.min(minimumInk, mask.filter(n => n > 128).length)
      patterns.push(String.fromCharCode(...mask))
    }
    return {glyphs, distinct: new Set(patterns).size, minimumInk, family}
  })
  assert.equal(sample.distinct, sample.glyphs.length,
    'Missing Chinese glyphs. Configure a Simplified Chinese font before capturing browser evidence.')
  assert.ok(sample.minimumInk > 50, 'Insufficient ink on Chinese test text')
  console.log('PASS browser Chinese glyphs', sample.distinct, 'minimum pixels', sample.minimumInk)
  return sample
}
