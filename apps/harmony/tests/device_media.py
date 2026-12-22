"""Guided Scan Kit and photo picker test. Use a dedicated empty emulator album.

Use only tests/erp2-barcode.jpg from the private archive (a synthetic QR code).
The runner never reads or taps the system gallery. The operator selects the marked
sample in the system UI, verifies the return to the application and creates
first.ok, second.ok and picked.ok in the run directory when prompted. The markers
synchronize only. Actual checks read the UI, ERP and the uploaded image.
"""
import argparse
from decimal import Decimal
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import time

from PIL import Image
from device import Driver, BUNDLE
from device_recovery import Store, logout

PRODUCT = '扫码验收饮品'
CODE = '6920000002055'
# Sample centers of the 21 by 21 modules plus five white cells on every side.
SAMPLE = '97b7d688d86f0dc102029ee5e951a553dc814438d5116fbd981284bd6cf482e1'


def guide(driver, name):
    path = driver.out/(name+'.ok')
    assert not path.exists()
    print('WAIT select only the synthetic QR in the system UI, return, then create', path.name, flush=True)
    start = time.monotonic()
    while not path.is_file():
        if time.monotonic()-start > 360:
            raise TimeoutError('No confirmation within 6 minutes')
        time.sleep(.4)


def read_image(owner, ref):
    assert type(ref) is int and ref > 0
    port = int(os.environ['ERP_LAB_PORT'])
    assert port == (18084 if '.integration.' in BUNDLE else 18082)
    conn = http.client.HTTPConnection('127.0.0.1',port,timeout=20)
    try:
        conn.request('GET','/api/files/'+str(ref), headers={
            'x-erp':'1','x-erp-app':'1','x-erp-platform':'harmony','x-erp-version':'1.0.0',
            'authorization':'Bearer '+owner.token,'x-erp-company':str(owner.company)})
        res = conn.getresponse()
        assert res.status == 200 and res.getheader('X-ERP-Fixture') == 'harmony-disposable'
        assert res.getheader('Content-Type') == 'image/jpeg'
        raw = res.read(2*1024*1024+1)
        assert 0 < len(raw) <= 2*1024*1024
        return raw
    finally:
        conn.close()


def verify_image(raw):
    with Image.open(io.BytesIO(raw)) as frame:
        assert frame.format == 'JPEG' and frame.size == (640,640)
        grey = frame.convert('L')
        cells = bytes(grey.getpixel((x,y)) < 128 for y in range(20,640,20) for x in range(20,640,20))
        assert hashlib.sha256(cells).hexdigest() == SAMPLE
        return dict(sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),size=list(frame.size),
                    sampleCount=len(cells),blackSamples=sum(cells),modulesSha256=SAMPLE)


def open_product(driver, action):
    driver.wait('商品','heading')
    for _ in range(12):
        driver.refresh()
        rows = [box for label,_,box in driver.nodes if PRODUCT in label and box[3]-box[1]>16]
        if rows and not driver.find('保存','button'):
            driver.press(rows[0])
            break
        time.sleep(.25)
    else:
        raise RuntimeError('Saved product not visible')
    driver.wait('保存','button')
    for _ in range(6):
        if driver.find(action,'button'):
            return
        driver.scroll()
    raise RuntimeError('Product image action not visible')


def exercise(d, owner):
    warehouse = owner.fetch('warehouses')['rows'][0]['id']
    product = owner.fetch('products', dict(name=PRODUCT,barcode=CODE,unit='瓶',buy_price='4.80',
        opening=[dict(warehouse=warehouse,qty='17',price='4.80')]))['id']
    def item():
        row, = owner.fetch('products')['rows']
        assert row['id'] == product and row['name'] == PRODUCT and row['barcode'] == CODE
        return row['image']

    def ledger(post):
        record = owner.verify()
        assert record['serverDocs'] == 1 and Decimal(record['qty']) == 17
        docs = owner.fetch('docs?type=count')['rows']
        assert len(docs) == int(post)
        if post:
            doc = owner.fetch('docs/'+str(docs[0]['id']))
            line, = doc['lines']
            assert doc['type']=='count' and doc['status']=='draft' and doc['printed']==0
            assert line['product']==product and line['barcode']==CODE and Decimal(line['qty'])==2
            record.update(countDrafts=1,lines=1,scannedQty=str(line['qty']),prints=doc['printed'])
        return record

    assert item() is None
    checks = {'before':ledger(False)}
    d.sign_in(**owner.user,company=owner.name)
    d.menu()
    d.press(d.link('盘点'))
    d.wait('盘点单','heading')
    d.press(d.wait('新开','link'))
    d.wait('新开盘点单','heading')
    for count,stage in enumerate(('first','second'),1):
        d.press(d.wait('扫码','button'))
        guide(d,stage)
        d.press(d.wait('确认加入','button'))
        d.wait('新开盘点单','heading')
        d.wait(str(count),'textField')
        assert any(PRODUCT in name for name,_,_ in d.nodes)
        d.record(stage,'扫码累计 '+str(count)+' 瓶')
        checks[stage] = ledger(False)
    d.press(d.wait('存草稿','button'))
    d.wait('打印','link')
    checks['saved'] = ledger(True)
    d.record('draft','独立会话查到一张盘点草稿，一行两瓶，库存保持 17')
    d.menu()
    d.press(d.link('商品'))
    open_product(d,'上传图片')
    d.press(d.wait('上传图片','button'))
    guide(d,'picked')
    d.wait('换一张','button')
    d.record('picked','商品图片已回填')
    d.press(d.wait('保存','button'))
    open_product(d,'换一张')
    raw = read_image(owner,item())
    checks['image'] = verify_image(raw)
    (d.out/'readback.jpg').write_bytes(raw)
    d.record('reopened','重新打开商品，独立读取的 JPEG 与样本 961 个采样点一致')
    d.press(d.wait('取消','button'))
    d.wait('商品','heading')
    logout(d)
    checks['after'] = ledger(True)
    assert checks['saved'] == checks['after']
    d.record('logout','库存与草稿未变化，已退出')
    (d.out/'ledger.json').write_text(json.dumps(checks,indent=2)+'\n',encoding='utf-8')
    d.save(True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--hdc',default='hdc')
    p.add_argument('--target',required=True)
    p.add_argument('--out',type=Path,required=True)
    args = p.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        p.error('Dedicated local emulator and assertions required')
    args.screens = True
    d = Driver(args)
    d.prepare()
    assert d.install
    d.wait('注册试用','button')
    owner = Store('图像验收')
    try:
        exercise(d,owner)
    finally:
        owner.close()


if __name__ == '__main__':
    main()
