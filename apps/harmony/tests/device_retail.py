"""Test retail UI on a real lab HAP against an independent ledger read."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import time

from device import Driver
from device_roles import request
from device_trade import Reader, SHOP

CUSTOMER = '收银会员'
PRODUCT = '测试鲜奶'


class Till(Reader):
    def prepare(self):
        request('settings', {'points_rate':'1','auto_approve':True},self.token,self.company,method='PUT')
        warehouse=self.api('warehouses')['rows'][0]['id']
        self.party=self.api('parties',dict(kind='customer',name=CUSTOMER))['id']
        self.product=self.api('products',dict(name=PRODUCT,unit='瓶',barcode='6912345678901',
            retail_price='12.50',trade_price='12.50',buy_price='4',
            opening=[dict(warehouse=warehouse,qty='20',price='4')]))['id']

    def reconcile(self,stage,sold):
        funds=sum(Decimal(r['balance']) for r in self.api('funds')['rows'])
        due=Decimal(self.api('parties/'+str(self.party))['balance'])
        balance=Decimal(self.api('retail/points/'+str(self.party))['points'])
        stock=sum(Decimal(x['qty']) for x in self.api('products/'+str(self.product))['stocks'])
        amount=Decimal('12.50')*sold
        assert (stock,due,funds,balance)==(20-sold,0,amount,amount), (stage,stock,due,funds,balance)
        self.states.append(dict(stage=stage,stock=str(stock),due=str(due),funds=str(funds),points=str(balance)))
        print('RECONCILED',stage,stock,due,funds,balance,flush=True)


def exercise(d,r):
    r.prepare()
    d.sign_in(**r.user,company=SHOP)

    def locate(names,kind='button',tries=9):
        for _ in range(tries):
            d.refresh()
            if d.area:
                for name in names:
                    matches=[b for t,k,b in d.nodes if (not kind or k==kind) and (name==t or (hasattr(name,'fullmatch') and name.fullmatch(t)))
                        and b[3]-b[1]>16 and b[2]-b[0]>16 and d.area[1]<(b[1]+b[3])//2<d.area[3]]
                    if matches:
                        return matches[-1]
            time.sleep(.33)
        raise RuntimeError('Expected sales control '+str(names[0]))

    def tap(name,kind='button'):
        d.press(locate([name],kind))

    d.menu()
    d.press(d.link('零售收银'))
    d.wait('零售收银','heading')
    d.press(locate(['选择客户（默认散客）：散客','选择客户（默认散客）','散客']))
    tap(CUSTOMER,None)
    tap('快捷选品')
    tap('查看全部商品')
    locate([re.compile(r'.*测试鲜奶.*',re.S)],None)
    d.record('picks','快捷选品')
    d.press(locate([re.compile(r'.*测试鲜奶.*',re.S)],None))
    tap('完成')
    tap('增加')
    d.wait('结算','button')
    d.record('basket','结算')
    tap('挂单')
    held=re.compile(r'取单\s*[(（]1[)）]')
    locate([held])
    r.reconcile('hold',0)
    d.record('park','已挂单')
    d.menu()
    d.press(d.link('零售收银'))
    tap(held)
    tap('取单')
    d.wait('结算','button')
    d.record('resume','结算')
    tap('结算')
    for _ in range(12):
        d.refresh()
        if d.find('暂不打印','button'):
            d.press(d.find('暂不打印','button'))
            break
        if not d.find('结算','button') and d.find('小票记录','button'):
            break
        time.sleep(.3)
    r.reconcile('checkout',2)
    tap('小票记录')
    d.wait('退货','button')
    d.record('receipt','退货')
    tap('退货')
    d.wait('核算退款与扣分','button')
    d.scroll()      # 屏幕较矮时，数量按钮在底部操作栏下面
    tap('增加')
    tap('核算退款与扣分')
    d.wait('重新核算','button')
    d.record('preview','重新核算')
    r.reconcile('preview',2)
    tap('确认退款并提交')
    d.wait('完成','button')
    d.record('refund','完成')
    r.reconcile('refund',1)
    tap('完成')
    d.menu()
    for _ in range(10):
        if d.find('退出登录','button'):
            break
        d.scroll()
    d.logout()
    d.record('logout','登录')
    d.save(True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--hdc', default='hdc')
    parser.add_argument('--target',required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--screens', action='store_true')
    opts=parser.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',opts.target):
        parser.error('Use a dedicated local emulator with assertions enabled')
    driver=Driver(opts)
    driver.prepare()
    driver.wait('注册试用','button')
    reader=Till()
    try:
        exercise(driver,reader)
    finally:
        reader.close()
        (driver.out/'ledger.json').write_text(json.dumps(reader.states,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
