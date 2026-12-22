"""Open a 500-line order in the installed lab package, change a quantity and reconcile all saved rows."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from device import Driver
from device_recovery import Store, logout

N = 500
ITEM = '长单验收商品'
PARTY = '长单验收客户'


def exercise(driver, shop):
    warehouse = shop.fetch('warehouses')['rows'][0]['id']
    party = shop.fetch('parties',dict(kind='customer',name=PARTY))['id']
    product = shop.fetch('products',dict(name=ITEM,unit='瓶',retail_price='3',trade_price='3',
                         opening=[dict(warehouse=warehouse,qty='17',price='1.5')]))['id']
    rows = [dict(product=product,qty='1',price='3',note=f'逐行核对{i:03}') for i in range(N)]
    doc = shop.fetch('docs',dict(type='sale_order',key=str(uuid4()),warehouse=warehouse,
                     party=party,approve=False,lines=rows))['id']

    def verify(steps):
        listing = shop.fetch('docs?type=sale_order')['rows']
        actual = shop.fetch('docs/'+str(doc))
        assert len(listing) == 1 and actual['status'] == 'draft' and actual['printed'] == 0
        assert len(actual['lines']) == N and Decimal(actual['total']) == 3*(N+steps)
        for pos, (entry, saved) in enumerate(zip(rows,actual['lines'],strict=True)):
            assert entry['note'] == saved['note'] and entry['product'] == saved['product']
            assert Decimal(saved['qty']) == (1+steps if pos == 0 else 1)
            assert Decimal(saved['price']) == 3
        assert sum(Decimal(s['qty']) for s in shop.fetch('stock')['rows']) == 17
        assert Decimal(shop.fetch('parties/'+str(party))['balance']) == 0
        return dict(lines=len(actual['lines']),version=actual['version'],total=str(actual['total']),
                    status=actual['status'],prints=actual['printed'],firstQty=str(actual['lines'][0]['qty']))

    checks = {'before':verify(0)}
    if driver.opts.test_replies:
        from order_observer import trace, verify_history
        assert trace(shop,doc,start=True)==[]
    driver.sign_in(**shop.user,company=shop.name)
    driver.menu()
    driver.press(driver.link('销售订单'))
    driver.wait('销售订单','heading')
    driver.press(driver.wait(PARTY))
    driver.wait('修改','link')
    driver.record('draft','五百行销售订单草稿')
    started = time.monotonic()
    driver.press(driver.find('修改','link'))
    visual = None
    if getattr(driver.opts,'visual',False):
        from device_order_vision import Inspection
        visual=Inspection(driver)
        visual.edit(checks,started)
    else:
        driver.wait('修改销售订单','heading')
        driver.wait('存草稿','button')
        # Include input overhead, the driver's settling pause and OS accessibility polling.
        def wait_amount(total):
            tries, begun = 8, time.monotonic()
            while tries:
                driver.refresh()
                if driver.partial(begun):
                    continue
                tries -= 1
                # ArkWeb can expose the currency sign and the number as two adjacent text nodes.
                visible = [label.replace(',', '').replace(' ', '') for label,_,box in driver.nodes
                           if box[3] - box[1] > 16 and label.strip()]
                amount = f'¥{total}.00'
                if amount in visible or any(a == '¥' and a+b == amount for a,b in zip(visible, visible[1:])):
                    return
                time.sleep(0.25)
            raise RuntimeError('Updated order total not visible')

        wait_amount(1500)
        # 含系统读取控件和截屏的时间，不是页面本身的打开速度。partialReads 是其中读不全的次数。
        checks['observedOpenMs'] = round(1000*(time.monotonic()-started))
        checks['partialReads'] = driver.partials
        assert checks['observedOpenMs'] < 45000
        driver.record('editor','编辑页合计 1,500 元')
        for change in range(1,6):
            driver.press(driver.wait('增加','button'))
            wait_amount(1500+3*change)
        driver.record('changed','首行增加五瓶，合计 1,515 元')
        driver.press(driver.wait('存草稿','button'))
        if driver.opts.test_replies:
            driver.wait('知道了，先去核对','button')
            driver.record('reconcile','提交结果待核对')
    if driver.opts.test_replies:
        time.sleep(2)
        checks['replies'] = trace(shop,doc)
        verify_history(checks['replies'])
        saved=verify(5)
        assert saved['version']==checks['before']['version']+1
        if visual:
            visual.close()
        else:
            driver.press(driver.wait('知道了，先去核对','button'))
            driver.wait('存草稿','button')
            driver.key_back()
            driver.press(driver.wait('放弃','button'))
    if not visual:
        driver.wait('修改','link')
    checks['after'] = verify(5)
    assert checks['after']['version'] > checks['before']['version']
    assert shop.fetch('docs?type=sale')['rows'] == []
    if visual:
        visual.saved()
    else:
        driver.record('saved','逐行核对五百条备注、数量和单价')
    logout(driver)
    if driver.opts.test_replies:
        checks['atLogout']=trace(shop,doc)
        verify_history(checks['atLogout'])
        assert verify(5)==saved==checks['after']
    driver.record('logout','库存和应收未变化，已退出')
    (driver.out/'ledger.json').write_text(json.dumps(checks,indent=2)+'\n',encoding='utf-8')
    driver.save(True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--hdc', default='hdc')
    p.add_argument('--target', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--screens', action='store_true')
    p.add_argument('--test-replies',action='store_true',
                   help='Only on a separate LAB_EDITOR_FAULTS=1 service. Read and save receive a temporary 503.')
    p.add_argument('--visual',action='store_true',
                   help='Use the offline OCR companion for a 1316x2832 order screen on the isolated test emulator.')
    args = p.parse_args()
    if args.visual and not (args.screens and args.test_replies and args.hdc.endswith('.exe')):
        p.error('Visual inspection requires Windows hdc, --screens and --test-replies')
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        p.error('Use the designated local emulator with assertions enabled')
    driver = Driver(args)
    driver.prepare()
    driver.wait('注册试用','button')
    shop = Store('五百行验收店')
    try:
        exercise(driver,shop)
    finally:
        shop.close()


if __name__ == '__main__':
    main()
