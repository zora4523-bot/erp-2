"""Verify the stored software SPP rasters independently against the actual package and release source."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile


def records(file):
    rows={}
    for line in file.read_text(encoding='utf-8').splitlines():
        value,name=line.split('  ',1)
        assert name not in rows and not Path(name).is_absolute() and '..' not in Path(name).parts
        rows[name]=value
    return rows


def audit_paper(folder, record):
    from PIL import Image
    name=record['name']
    width=384 if name.startswith('r58-') else 576
    stride=width//8
    height=record['count']*32
    assert record['count']>4 and record['width']==width and record['height']==height
    assert record['status']==499 and record['reads']==['GET'] and record['closed']==1
    stream=(folder/(name+'.dat')).read_bytes()
    page=folder/(name+'.png')
    assert sha256(stream).hexdigest()==record['stream'] and sha256(page.read_bytes()).hexdigest()==record['png']
    length=stride*32+8
    header=bytes([29,118,48,0,stride,0,32,0])
    assert len(stream)==record['bytes']==record['count']*length+3 and stream[-3:]==bytes([10,10,10])
    with Image.open(page) as image:
        assert image.size==(width,height)
        bitmap=image.convert('RGBA').tobytes()
    black=0
    for i in range(record['count']):
        a=i*length
        assert stream[a:a+8]==header
        for line in range(32):
            start=a+8+line*stride
            pos=(i*32+line)*width*4
            # Compare every pixel, including row order and the most significant bit on the left.
            dots=stream[start:start+stride]
            expected=bytearray()
            for word in dots:
                black+=word.bit_count()
                for bit in range(7,-1,-1):
                    v=0 if word&(1<<bit) else 255
                    expected.extend((v,v,v,255))
            assert bitmap[pos:pos+4*width]==expected
        assert not any(stream[a+8:a+8+stride]) and not any(stream[a+length-stride:a+length])
    assert 0<black==record['black']<record['pixels']==width*height
    return {k:record[k] for k in ('text','stream','png','bytes','pixels','black','count')}


def verify(base, version, package, source):
    folder=base/'tests'/('thermal'+version)
    copies=records(folder/'server2.sha256')
    expected={'browserthermal.json','inputs.sha256','lab.log','result.log'}
    names={size+'-'+kind for size in ['r58','r80'] for kind in ['amounts','hidden']}
    expected.update(name+ext for name in names for ext in ['.png','.dat'])
    assert set(copies)==expected
    for name,value in copies.items():
        assert sha256((folder/name).read_bytes()).hexdigest()==value,name
    report=json.loads((folder/'browserthermal.json').read_text(encoding='utf-8'))
    assert not report['failures'] and report['chinese']['distinct']==20 and report['chinese']['minimumInk']>50
    sample=report['tickets']
    assert sample['before']==sample['after']==dict(stock=14,total=273.69,receivable=273.69,printed=0)
    inputs=records(folder/'inputs.sha256')
    raw='entry/src/main/resources/rawfile/'
    common={'entry/src/main/ets/'+name+'.ets' for name in ['core/Ticket','core/Policy','core/Routes','device/Printer']}
    assert set(sample['source'])==common|{raw+'app.css',raw+'app.js'}
    assert set(inputs)==set(sample['source'])|{'tests/'+name+'.mjs' for name in ['ticket_pixels','browser','runtime','fixture','glyphs']}
    assert all(inputs[name]==value for name,value in sample['source'].items())
    with ZipFile(package) as hap, ZipFile(source) as code:
        for name,value in inputs.items():
            buf=hap.read(name.removeprefix('entry/src/main/')) if name.startswith(raw) else code.read('erp-2/apps/harmony/'+name)
            assert sha256(buf).hexdigest()==value,name
    rows=sample['rendered']
    assert len(rows)==4 and {x['name'] for x in rows}==names
    values={row['name']:audit_paper(folder,row) for row in rows}
    for width in ('r58','r80'):
        shown=values[width+'-amounts']
        hidden=values[width+'-hidden']
        assert shown['count']>hidden['count'] and shown['text']!=hidden['text']
    return values


def both(root,primary,expanded):
    def run(archive,version,hap,source):
        return verify(archive,version,archive/'build'/(hap+'-lab-unsigned.hap'),source)
    main=run(root,'43','43',primary)
    other=run(root/'扩展联调','11','exp11',expanded)
    assert main==other
    print('PASS 2 packages, 8 software receipts,',2*sum(r['pixels'] for r in main.values()),
          'pixels, identical text hashes, strip bytes and PNGs on the same synthetic sale')
    return main


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive',type=Path)
    cli.add_argument('primary',type=Path)
    cli.add_argument('expanded',type=Path)
    args=cli.parse_args()
    if not __debug__:
        cli.error('Enable assertions')
    both(args.archive,args.primary,args.expanded)
