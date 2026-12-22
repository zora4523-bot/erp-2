"""Real lab HAP. Approve an order, sell, collect, return and refund. Reconcile via a separate reader."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import secrets
import time
from uuid import uuid4

from device import Driver
from device_roles import request

SHOP = '鸿蒙流水实测'
CUSTOMER = '验收客户'
PRODUCT = '验收商品'
AMOUNT = Decimal('45.75')


class Reader:
    def __init__(self):
        self.user = dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),password='A'+secrets.token_hex(7))
        self.token = request('signup',dict(**self.user,company=SHOP,name='测试店长'))['token']
        self.company = request('me',None,self.token)['company']['id']
        self.states = []

    def api(self,path,data=None):
        return request(path,data,self.token,self.company)

    def prepare(self):
        warehouse = self.api('warehouses')['rows'][0]['id']
        self.party = self.api('parties',dict(kind='customer',name=CUSTOMER))['id']
        self.product = self.api('products',dict(name=PRODUCT,unit='箱',trade_price='15.25',retail_price='15.25',
                                opening=[dict(warehouse=warehouse,qty='17',price='3.40')]))['id']
        self.order = self.api('docs',dict(key=str(uuid4()),type='sale_order',warehouse=warehouse,party=self.party,
                               approve=False,lines=[dict(product=self.product,qty='3',price='15.25')]))['id']
        assert self.api('docs/'+str(self.order))['status'] == 'draft'

    def verify(self, stage, qty, due, cash, kind=None, paid=False):
        stock = self.api('products/'+str(self.product))['stocks']
        units = sum(Decimal(s['qty']) for s in stock)
        party = Decimal(self.api('parties/'+str(self.party))['balance'])
        funds = sum(Decimal(f['balance']) for f in self.api('funds')['rows'])
        assert (units,party,funds) == (qty,due,cash), (stage,units,party,funds)
        row = dict(stage=stage,stock=str(units),receivable=str(party),funds=str(funds))
        if kind:
            docs = self.api('docs?type='+kind)['rows']
            assert len(docs) == 1
            doc = self.api('docs/'+str(docs[0]['id']))
            assert doc['status'] == 'done' and Decimal(doc['total']) == AMOUNT
            assert doc['printed'] == 0 and Decimal(doc['open']) == (0 if paid else AMOUNT)
            row.update(type=kind,total=str(doc['total']),settled=paid,prints=0)
        self.states.append(row)
        print('PASS',row,flush=True)

    def close(self):
        request('logout',{},self.token)


def pay(driver, title, key, save):
    driver.press(driver.wait(title,'button'))
    driver.wait(save,'button')
    driver.wait(str(AMOUNT),'textField')
    driver.record(key+'-confirm',title)
    driver.press(driver.find(save,'button'))
    for _ in range(12):
        driver.refresh()
        if driver.find('打印','link') and not driver.find(title,'button'):
            driver.record(key+'-done','已核对付款状态')
            return
        time.sleep(0.25)
    raise RuntimeError('Payment card did not close')


def trade(driver, reader):
    reader.prepare()
    reader.verify('seed',17,0,0)
    driver.sign_in(**reader.user,company=SHOP)
    driver.menu()
    driver.press(driver.link('销售订单'))
    driver.wait('销售订单','heading')
    driver.press(driver.wait(CUSTOMER))
    driver.wait('审核','button')
    driver.record('draft','审核')
    driver.press(driver.find('审核','button'))
    driver.wait('转成销售单','link')
    driver.record('approved','转成销售单')
    assert reader.api('docs/'+str(reader.order))['status'] == 'done'
    reader.verify('approved',17,0,0)
    driver.press(driver.find('转成销售单','link'))
    driver.wait('保存销售单','button')
    driver.record('sale-new','保存销售单')
    driver.press(driver.find('保存销售单','button'))
    driver.wait('收款','button')
    driver.record('sale','收款')
    reader.verify('sale',14,AMOUNT,0,'sale')
    pay(driver,'收款','receipt','保存并审核')
    reader.verify('receipt',14,0,AMOUNT,'sale',True)
    driver.press(driver.wait('打印','link'))
    driver.wait('系统打印','button')
    driver.record('preview','系统打印')
    driver.press(driver.wait('关闭','button'))
    driver.press(driver.wait('退货','link'))
    driver.wait('保存退货单','button')
    driver.record('return-new','保存退货单')
    driver.press(driver.find('保存退货单','button'))
    driver.wait('退款','button')
    driver.record('return','退款')
    reader.verify('return',17,-AMOUNT,AMOUNT,'sale_return')
    pay(driver,'退款','refund','保存')
    reader.verify('refund',17,0,0,'sale_return',True)
    assert reader.api('docs?type=sale')['rows'][0]['printed'] == 0
    driver.menu()
    for _ in range(8):
        if driver.find('退出登录','button'):
            break
        driver.scroll()
    driver.logout()
    driver.save(True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hdc', default='hdc')
    parser.add_argument('--target', required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--screens', action='store_true')
    args = parser.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        parser.error('Use an isolated local emulator and enable assertions')
    driver = Driver(args)
    driver.prepare()
    driver.wait('注册试用','button')
    reader = Reader()
    try:
        trade(driver,reader)
    finally:
        reader.close()
        (driver.out / 'ledger.json').write_text(json.dumps(reader.states,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    main()
