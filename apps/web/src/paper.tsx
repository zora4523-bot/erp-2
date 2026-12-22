/**
 * Windows 客户端的纸样窗口。没有桥，不查接口，只把主进程给的数据排出来，量好纸长再交给打印机。
 * 主进程调 erpPaper(sheet)，得到纸的宽、高（毫米）和内容有没有超出纸宽。
 */
import { useLayoutEffect } from 'react'
import { createRoot } from 'react-dom/client'
import type { SheetSource } from '../../desktop/src/contract'
import { DocSheet, pageCss, paperClass, SIZES, StatementSheet, type Firm } from './pages/sheet'
import './style.css'

type Sheet = { source: SheetSource; data: any; company: Firm }

const root = createRoot(document.getElementById('root')!)

function Sample({ size }: { size: string }) {
  const width = parseInt(SIZES[size].width)
  return <>
    <h1>打印测试</h1>
    <p>{SIZES[size].name}</p>
    <div style={{ border: '1px solid #000', height: '12mm', display: 'grid', placeItems: 'center' }}>四边的框都要完整</div>
    <div style={{ display: 'flex', justifyContent: 'space-between', borderTop: '1px solid #000', marginTop: 8 }}>{Array.from({ length: Math.floor(width / 10) }, (_, i) => <span key={i} style={{ borderLeft: '1px solid #000', width: 0, height: i % 5 ? 6 : 12 }} />)}</div>
    <p>中文和数字：进货 销售 库存 0123456789 ¥1,234.56</p>
    <p>English ABC abc -_/#()</p>
    <hr />
    <p className="foot">这一行下面不应再有内容</p>
  </>
}

function Page({ sheet, drawn }: { sheet: Sheet; drawn: () => void }) {
  useLayoutEffect(drawn, []) // eslint-disable-line
  const { source: { kind, view }, data, company } = sheet
  return <div className="print-page"><div className={'paper ' + paperClass(view)}>
    {(view.template as string) === 'sample' ? <Sample size={view.size} /> : kind === 'doc' ? <DocSheet d={data} view={view} company={company} /> : <StatementSheet s={data} since={view.since} until={view.until} company={company} />}
  </div></div>
}

Object.assign(window, {
  async erpPaper(sheet: Sheet) {
    const { size } = sheet.source.view
    const css = document.head.appendChild(document.createElement('style'))
    css.textContent = pageCss(size, 200)
    await new Promise<void>((drawn) => root.render(<Page sheet={sheet} drawn={drawn} />))
    await document.fonts.ready
    const paper = document.querySelector<HTMLElement>('.paper')!
    const height = Math.ceil((paper.offsetHeight * 25.4) / 96) + 4
    css.textContent = pageCss(size, height)
    return { width: parseInt(SIZES[size].width), height: size === 'triple' ? 140 : height, fits: paper.scrollWidth <= paper.clientWidth + 1 }
  },
})
