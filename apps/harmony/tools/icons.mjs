// Export ERP 2's own vector mark into Huawei's two launcher layers. Run only when the Web icon changes.
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
const { chromium } = createRequire(import.meta.url)('playwright')
const mark = readFileSync(new URL('../../web/public/icon.svg',import.meta.url),'utf8')
const fill = mark.match(/<rect[^>]+ fill="(#[0-9a-fA-F]{6})"/)?.[1]
if (!fill || mark.includes('href') || !mark.includes('viewBox="0 0 32 32"')) throw new Error('Review the new Web mark before exporting')
const browser = await chromium.launch({headless:true,...(process.env.ERP_BROWSER ? {channel:process.env.ERP_BROWSER} : {})})
try {
  const page = await browser.newPage({viewport:{width:512,height:512}})
  for (const layer of ['background','foreground']) {
    const canvas = layer === 'background' ? '<div style="width:100vw;height:100vh;background:'+fill+'"></div>' :
      mark.replace(/<rect[^>]+\/>/,'')
    await page.setContent('<style>body{margin:0}svg{display:block;width:100%;height:100%}</style>'+canvas)
    await page.screenshot({path:fileURLToPath(new URL('../AppScope/resources/base/media/'+layer+'.png',import.meta.url)),omitBackground:true})
  }
} finally { await browser.close() }
