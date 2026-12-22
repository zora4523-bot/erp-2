"""Verify Chromium print previews, independently of the page that produced them.

Requires pypdf, Pillow and the Poppler pdftoppm executable. Run in the matching project.
These checks do not exercise ArkWeb's PrintTask or any printer hardware.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from PIL import Image
from pypdf import PdfReader


def verify(value, label):
    if not value:
        raise ValueError(label)


def sha(src):
    return hashlib.sha256(src).hexdigest()


def render(pdf, count):
    """Check every sheet, including trailing white space even with 'print backgrounds' enabled."""
    with tempfile.TemporaryDirectory(prefix='erp2-render-') as target:
        location = Path(target)
        subprocess.run(['pdftoppm','-gray','-r','72',str(pdf),str(location/'sheet')],check=True)
        frames = sorted(location.glob('sheet-*.pgm'))
        verify(len(frames) == count, pdf.name+' rendered pages')
        output = []
        for number, path in enumerate(frames,1):
            with Image.open(path) as frame:
                histogram = frame.histogram()
                pixels = frame.width * frame.height
                # Exclude the CSS background colour in unused space. Low coverage is normal at glyph edges.
                paper = histogram[255] / pixels
                old_fill = sum(histogram[243:247]) / pixels
                dark = sum(histogram[:160])
                bounds = frame.point(lambda p: 255 if p < 200 else 0).getbbox()
                label = f'{pdf.name} page {number}'
                verify(bounds and dark > 100 and paper > .60, label+' blank, solid or dark')
                verify(old_fill < .025, label+' shaded paper')
                verify(min(bounds[0],bounds[1],frame.width-bounds[2],frame.height-bounds[3]) >= 2,
                       label+' ink at page edge')
                output.append(dict(whitePercent=round(paper*100,2),darkPixels=dark,
                                   lightGreyPercent=round(old_fill*100,3)))
        return output


def check_file(path, expected):
    raw = path.read_bytes()
    verify(path.name == expected['file'] and len(raw) == expected['bytes'] and
           sha(raw) == expected['sha256'], path.name+' file digest')
    paper, kind, money = expected['paper'], expected['kind'], expected['prices']
    width,height = {'a4':(210,297),'triple':(241,140),'r58':(58,0),'r80':(80,0)}[paper]
    pages = PdfReader(path).pages
    rows = []
    dimensions = []
    label = path.stem
    for p in pages:
        mm = [float(x)*25.4/72 for x in (p.mediabox.width,p.mediabox.height)]
        verify(abs(mm[0]-width)<.6 and (not height or abs(mm[1]-height)<.6),label+' paper')
        dimensions.append([round(i,2) for i in mm])
        text = re.sub(r'\s+','',p.extract_text())
        verify(text and '系统打印' not in text and '打印价格' not in text and '蓝牙小票' not in text and
               '关闭' not in text and '已打印' not in text, label+' toolbar or empty')
        rows.append(text)
    body = ''.join(rows)
    verify('鸿蒙印前核对' in body and '验收客户' in body, label+' Chinese header')
    if kind == 'order':
        verify(body.count('金桂乌龙茶') == 500 and '45,615.00' in body and
               '未审核' in body and '销售订单' in body, label+' long order')
        if height:
            verify(len(pages)>1 and all('商品名称' in t for t in rows), label+' repeating header')
            verify(re.findall(r'Z\d{3}',body) == [f'Z{n:03}' for n in range(1,501)], label+' row IDs')
        else:
            verify(len(pages)==1 and '共500种500件' in body, label+' continuous PDF roll')
    elif kind == 'sale':
        verify(len(pages)==1 and body.count('金桂乌龙茶') == 1 and '销售单' in body and '印前样张' in body,
               label+' single product')
        for item in ['91.23','273.69','累计欠款','未结','应收']:
            verify((item in body) == money, label+' price visibility')
        if height:
            verify(('单价' in body)==money and ('金额' in body)==money, label+' price columns')
    else:
        verify(len(pages)==1 and '对账单' in body and '期末应收' in body and '273.69' in body, label+' statement')
    metrics = render(path,len(rows))
    return dict(file=path.name,pages=len(pages),firstPageMm=dimensions[0],sha256=sha(raw),
                productOccurrences=body.count('金桂乌龙茶'),minimumWhitePercent=min(m['whitePercent'] for m in metrics),
                highestLightGreyPercent=max(m['lightGreyPercent'] for m in metrics),
                minimumDarkPixels=min(m['darkPixels'] for m in metrics))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--hap', type=Path, help='Corresponding lab HAP. Check bundled CSS and JS against local build.')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    meta = json.loads((args.directory/'browserproofs.json').read_text())
    verify(not meta['failures'] and meta['chinese']['distinct'] == 20, 'browser/glyph test')
    record = meta['prints']
    verify(record['before'] == record['after'] ==
           dict(sale='done',order='draft',salePrints=0,orderPrints=0,saleTotal=273.69,orderTotal=45615,
                stock=14,receivable=273.69), 'independent ledger')
    papers = ('a4','triple','r58','r80')
    wanted = {(kind,paper,True) for kind in ('sale','order') for paper in papers}
    wanted |= {('sale',p,False) for p in papers} | {('statement','a4',True)}
    files = record['files']
    verify(len(files) == len(wanted) == 13, 'sets')
    output = []
    for item in files:
        wanted.remove((item['kind'],item['paper'],item['prices']))
        name = item['kind']+'-'+item['paper']+('-visible.pdf' if item['prices'] else '-hidden.pdf')
        output.append(check_file(args.directory/name,item))
    total = sum(f['pages'] for f in output)
    proof = dict(scenario=record['scope'],pages=total,files=output,ledger=record['after'])
    if args.hap:
        raw = Path(__file__).resolve().parents[1]/'entry/src/main/resources/rawfile'
        with zipfile.ZipFile(args.hap) as z:
            for file in ('app.css','app.js','index.html'):
                verify(z.read('resources/rawfile/'+file) == (raw/file).read_bytes(), 'wrong HAP '+file)
        proof['hapSha256'] = sha(args.hap.read_bytes())
    if args.out:
        args.out.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    print('PASS 13 PDFs,',total,'rendered pages, 4 sizes, 500 rows, prices on/off, statement and unchanged ledger')


if __name__ == '__main__':
    main()
