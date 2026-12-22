"""Extra physical-UI paths for the integration lab. Each exercise has a fresh synthetic identity."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from device import Driver
from device_recovery import logout
from device_retail import Till, CUSTOMER, PRODUCT, SHOP
from installation import receipt

VALUE = Decimal('37.50')
PART = Decimal('12.25')
REDEEM = Decimal('5')
BILL = 'HM20261222'


class Register(Till):
    def seed(self, case):
        self.prepare()
        self.case=case
        self.warehouse=self.api('warehouses')['rows'][0]['id']
        order=dict(type='sale',party=self.party,warehouse=self.warehouse,key=str(uuid4()),
                   lines=[dict(product=self.product,qty='3',price='12.50')])
        if case=='rewards':
            self.api('retail/checkout',dict(**order,paid=str(VALUE),paid_fund=self.api('funds')['rows'][0]['id']))
        else:
            self.sale=self.api('docs',dict(**order,approve=True))['id']
        # Independent fixture session and device session share only this temporary company.
        self.check('seed')

    def check(self, stage):
        paid=self.case=='rewards'
        sale=VALUE if paid else Decimal(0)
        used=stage=='redeemed'
        billed=PART if stage=='registered' else Decimal(0)
        funds=sum(Decimal(r['balance']) for r in self.api('funds')['rows'])
        due=Decimal(self.api('parties/'+str(self.party))['balance'])
        points=Decimal(self.api('retail/points/'+str(self.party))['points'])
        stock=sum(Decimal(x['qty']) for x in self.api('products/'+str(self.product))['stocks'])
        observed=(stock,due,funds,points)
        assert observed==(17-int(used),VALUE-sale,sale,sale-REDEEM*used), (stage,observed)
        row=dict(stage=stage,stock=str(stock),due=str(due),funds=str(funds),points=str(points))
        if not paid:
            summary=self.api('invoices/summary?side=sales&party='+str(self.party))['rows']
            assert len(summary)==1 and Decimal(summary[0]['invoiced'])==billed,(stage,billed)
            row['invoiced']=str(summary[0]['invoiced'])
            order=self.api('docs/'+str(self.sale))
            assert order['status']=='done' and order['printed']==0 and Decimal(order['total'])==VALUE
        else:
            assert len(self.api('retail/tickets')['rows'])==1
            if stage=='redeemed':
                records=self.api('exchanges')['rows']
                assert len(records)==1
                self.redeemed=records[0]['id']
            if stage in ('redeemed','void','logout'):
                actual=self.api('exchanges/'+str(self.redeemed))['status']
                assert actual==('done' if used else 'void')
                row['status']=actual
        self.states.append(row)
        print('RECONCILED',row,flush=True)

    def exercise_seed(self):
        if self.case=='rewards':
            row=self.api('exchanges',dict(key=str(uuid4()),warehouse=self.warehouse,party=self.party,
                        approve=True,lines=[dict(product=self.product,qty='1',unit_points=str(REDEEM))]))
            self.check('redeemed')
            self.api('exchanges/'+str(row['id'])+'/act',{'do':'void'})
            self.check('void')
        else:
            row=self.api('invoices',dict(key=str(uuid4()),side='sales',party=self.party,no=BILL,
                        items=[dict(doc=self.sale,amount=str(PART))]))
            self.check('registered')
            self.api('invoices/void',dict(ids=[row['id']]))
            self.check('reversed')


def check_fixtures():
    import http.client
    conn=http.client.HTTPConnection('127.0.0.1',18084,timeout=4)
    try:
        conn.request('GET','/api/open',headers={'X-ERP-Platform':'harmony','X-ERP-Version':'1.0.0'})
        res=conn.getresponse()
        assert res.status==200 and res.getheader('X-ERP-Fixture')=='harmony-disposable'
        assert json.load(res)['harmony']==1
    finally:
        conn.close()
    for case in ['invoice','rewards']:
        register=Register()
        try:
            register.seed(case)
            register.exercise_seed()
        finally:
            register.close()
    print('PASS lab fixtures, no device action')


class Clerk(Driver):
    def locate(self, labels, kinds=(), *, field=None, allow_multiple=False):
        for _ in range(9):
            self.refresh()
            if self.area:
                matches=[]
                for name,kind,box in self.nodes:
                    if kinds and kind not in kinds:
                        continue
                    x,t,r,b=box
                    if b-t<17 or r-x<17 or not (self.area[1]<(t+b)//2<self.area[3]):
                        continue
                    if any(s==name or (hasattr(s,'fullmatch') and s.fullmatch(name)) for s in labels):
                        matches.append(box)
                if field and matches:
                    anchor=matches[-1]
                    low=anchor[1]
                    boxes=sorted((box for _,kind,box in self.nodes if kind=='textField' and box[1]>=low and
                                 box[3]-box[1]>26 and box[1]-low<260 and box[3]<=self.area[3]),
                                 key=lambda b:(b[1],abs(b[0]-anchor[0])))
                    if boxes:
                        return boxes[0]
                if not field and (len(matches)==1 or (matches and allow_multiple)):
                    return matches[-1]
            time.sleep(.3)
        raise RuntimeError('No unambiguous visible control '+str(labels[0]))

    def tap(self, name, kind='button'):
        self.press(self.locate([name],[kind] if kind else [],allow_multiple=True))

    def fill(self, box, value):
        if not re.fullmatch('[0-9A-Z.]+',value):
            raise ValueError('Only fixture numbers and codes')
        self.press(box,value)
        self.key_back()
        self.wait(value,'textField')

    def invoicing(self, book):
        self.press(self.link('开票登记'))
        self.tap('销售单开票')
        checkbox=self.locate([re.compile(r'选择单据.*'), ''],['checkBox','checkbox','CheckBox'])
        self.press(checkbox)
        self.wait('批量登记销售发票','button')
        self.record('selection','选择一张待开销售单')
        self.tap('批量登记销售发票')
        self.wait('确认登记','button')
        self.fill(self.locate(['发票号','发票号 *','发票号*'],field=True), BILL)
        self.fill(self.locate(['37.50','37.5'],['textField']),str(PART))
        self.record('partial','只登记部分金额')
        self.tap('确认登记')
        self.wait('登记历史','button')
        book.check('registered')
        self.tap('登记历史')
        self.tap(BILL,None)
        self.wait('撤销这条登记','button')
        self.record('receipt','登记历史')
        self.tap('撤销这条登记')
        self.wait('确认撤销','button')
        self.record('confirm','二次确认')
        self.tap('确认撤销')
        self.wait('销售单开票','button')
        time.sleep(.4)
        book.check('reversed')
        self.record('reversed','撤销不影响单据和应收')

    def select_reward(self):
        # Mobile Combo(keep) joins name and stock into a single accessible button.
        # Require one full match and close the picker before editing the underlying form.
        title='搜索商品添加（基本单位）'
        self.tap(title)
        self.wait(title,'heading')
        self.press(self.locate([PRODUCT+' 库存 17 瓶'],['button']))
        self.wait(title,'heading')
        self.press(self.locate(['关闭'],['button']))
        self.wait('新开积分兑换单','heading')
        self.wait(PRODUCT)
        self.wait('基本单位：瓶 · 库存 17')
        self.wait('1','textField')
        self.wait('保存并审核','button')

    def rewards(self, book):
        self.press(self.link('积分兑换'))
        self.tap('新开')
        self.tap('选择客户')
        self.tap(CUSTOMER,None)
        self.select_reward()
        self.fill(self.locate(['每单位积分'],field=True),'5')
        self.record('draft','商品与积分')
        self.tap('保存并审核')
        self.wait('作废','button')
        book.check('redeemed')
        self.record('redeemed','兑换已审核')
        self.tap('作废')
        self.wait('作废这张兑换单？')
        self.record('confirm','退回库存和积分前二次确认')
        self.tap('作废')
        time.sleep(.8)
        book.check('void')
        self.refresh()
        self.record('void','已作废')
        if self.find('复制到新单','button'):
            self.key_back()
        self.wait('积分兑换','heading')


def run(opts):
    if not receipt(opts.hdc,opts.target):
        raise RuntimeError('A current lab installation receipt is required')
    d=Clerk(opts)
    if d.out.exists():
        raise RuntimeError('Use an empty, new directory')
    d.prepare()
    d.wait('注册试用','button')
    if any(name for name,kind,box in d.nodes if kind=='textField'):
        raise RuntimeError('Expected a clean sign-in page')
    reg=Register()
    try:
        reg.seed(opts.case)
        d.sign_in(**reg.user,company=SHOP)
        d.menu()
        if opts.case=='invoice':
            d.invoicing(reg)
        else:
            d.rewards(reg)
        logout(d)
        reg.check('logout')
        d.record('logout','退出后复查')
        d.save(True)
    finally:
        reg.close()
        (d.out/'ledger.json').write_text(json.dumps(reg.states,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case',choices=['invoice','rewards','check'])
    parser.add_argument('--hdc')
    parser.add_argument('--target')
    parser.add_argument('--out',type=Path)
    opts=parser.parse_args()
    if not __debug__:
        parser.error('Enable assertions')
    if opts.case=='check':
        check_fixtures()
    else:
        if not (opts.hdc and opts.out and re.fullmatch(r'127\.0\.0\.1:\d+',opts.target or '')):
            parser.error('Use hdc, a local test emulator and a new folder')
        opts.screens=True
        run(opts)
