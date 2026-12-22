"""Check no-lock, no-camera and cancelled print paths in the dedicated emulator.
No real printers. An operator must cancel the privacy panel and deny any optional
request for Bluetooth access. Never choose a device or agree to new terms.
"""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from device import Driver
from warning_frame import warning
from device_media import PRODUCT, open_product
from device_recovery import Store, logout
from installation import receipt


def confirm(d, name, instruction):
    target = d.out/(name+'.ok')
    assert not target.exists()
    print('WAIT',instruction,'then create',target.name,flush=True)
    deadline=time.monotonic()+240
    while not target.is_file():
        if time.monotonic()>deadline:
            raise TimeoutError('No operator confirmation')
        time.sleep(.35)


def message(d, words, duration=10):
    deadline=time.monotonic()+duration
    while time.monotonic()<deadline:
        d.refresh()
        if d.area:
            for label,_,_ in d.nodes:
                if any(word in label for word in words):
                    return label
        time.sleep(.25)
    raise RuntimeError('Expected a device limitation or cancellation message')


def exercise(d, owner):
    shelf = owner.fetch('warehouses')['rows'][0]['id']
    product = owner.fetch('products',dict(name=PRODUCT,unit='瓶',buy_price='4.80',
        opening=[dict(warehouse=shelf,qty='17',price='4.80')]))['id']
    party = owner.fetch('parties',dict(kind='customer',name='设备测试客户'))['id']
    order = owner.fetch('docs',dict(type='sale_order',warehouse=shelf,party=party,key=str(uuid4()),
        approve=False,lines=[dict(product=product,qty='3',price='15.25')]))['id']
    states=[]
    def verify(stage):
        view=owner.verify()
        assert view['serverDocs']==1 and Decimal(view['qty'])==17
        saved=owner.fetch('docs/'+str(order))
        assert saved['status']=='draft' and saved['printed']==0 and Decimal(saved['total'])==Decimal('45.75')
        assert owner.fetch('products')['rows'][0]['image'] is None
        states.append(dict(stage=stage,printed=saved['printed'],status=saved['status'],total=str(saved['total']),
                           qty=view['qty'],image=False))
        (d.out/'ledger.json').write_text(json.dumps(states,indent=2)+'\n',encoding='utf-8')

    verify('before')
    d.sign_in(**owner.user,company=owner.name)
    d.menu()
    for _ in range(9):
        b=d.find('保持登录','button')
        if b and b[3]-b[1]>=50:
            break
        d.scroll()
    d.press(d.wait('保持登录','button'))
    d.wait('在这台设备保持登录？')
    d.record('consent','保持登录前询问同意')
    d.press(d.wait('确定','button'))
    message(d,('无法保持登录',))
    assert d.find('保持登录','button') and not d.find('取消保持登录','button')
    d.record('no-lock','未开启保持登录，提示锁屏或安全存储限制')
    d.press(d.wait('首页','Text'))
    d.menu()
    d.press(d.link('商品'))
    open_product(d,'上传图片')
    d.press(d.wait('拍照','button'))
    warning(d,'no-camera','上传图片','系统相机未能完成拍照，可从相册选图')
    d.press(d.wait('取消','button'))
    d.wait('商品','heading')
    verify('camera')

    d.menu()
    d.press(d.link('销售订单'))
    d.wait('销售订单','heading')
    d.press(d.wait('设备测试客户'))
    d.press(d.wait('打印','link'))
    d.wait('系统打印','button')
    d.record('preview','订单打印预览，未记次')
    d.press(d.wait('系统打印','button'))
    confirm(d,'cancelled','Cancel system print in its privacy panel and return to the app')
    d.wait('系统打印','button')
    if d.find('停止等待','button'):
        d.press(d.find('停止等待','button'))
        message(d,('未记次',))
    d.wait('关闭','button')
    verify('cancel')
    d.record('cancelled','关闭打印后可继续操作，服务器记次为零')
    confirm(d,'slip','Select the 58 mm paper size in the preview, without printing')
    d.wait('蓝牙小票','button')
    d.record('slip','切换到小票，显示蓝牙打印入口')
    print('WAIT deny Bluetooth permission if requested. Do not select any printer.',flush=True)
    d.press(d.wait('蓝牙小票','button'))
    msg=message(d,('请允许蓝牙访问','请先在系统设置中配对','未连接蓝牙小票机','已取消选择打印机'),120)
    d.record('bluetooth',next(word for word in ('请允许蓝牙访问','请先在系统设置中配对','未连接蓝牙小票机','已取消选择打印机') if word in msg))
    verify('bluetooth')
    d.press(d.wait('关闭','button'))
    d.wait('打印','link')
    logout(d)
    verify('logout')
    d.record('logout','退出后复读订单，草稿未过账，未记次')
    d.save(True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--hdc',default='hdc')
    p.add_argument('--target',required=True)
    p.add_argument('--out',required=True,type=Path)
    args=p.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        p.error('Dedicated local emulator and assertions required')
    assert receipt(args.hdc,args.target)
    args.screens=True
    d=Driver(args)
    d.prepare()
    d.wait('注册试用','button')
    owner=Store('设备限制复验')
    try:
        exercise(d,owner)
    finally:
        owner.close()


if __name__=='__main__':
    main()
