"""Verify native crash recovery and identity isolation in a real lab install, without posting a document."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import secrets
import time

from device import Driver, BUNDLE
from device_roles import request

PRODUCT = '恢复验收商品'
TITLE = '新开其他入库单'
RESTORED = '已恢复上次没保存的内容。'


class Store:
    def __init__(self, name):
        self.name = name
        self.user = dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),password='A'+secrets.token_hex(7))
        self.token = request('signup', dict(**self.user,company=name,name='恢复核对'))['token']
        self.company = request('me',None,self.token)['company']['id']

    def fetch(self, path, body=None):
        return request(path,body,self.token,self.company)

    def verify(self):
        docs = self.fetch('docs?type=stock_in')['rows']
        stock = self.fetch('stock')['rows']
        units = sum(Decimal(r['qty']) for r in stock)
        # Product opening inventory is itself a posted stock_in record. No draft or new posting may appear.
        for row in docs:
            assert row['reason'] == 'opening' and row['status'] == 'done'
            assert Decimal(row['qty']) == 17 and Decimal(row['total']) == Decimal('81.60')
        return dict(serverDocs=len(docs),qty=str(units))

    def close(self):
        request('logout',{},self.token)


def enter_new(driver, store):
    driver.sign_in(**store.user,company=store.name)
    driver.menu()
    driver.press(driver.link('其他入库'))
    driver.wait('其他入库单','heading')
    driver.press(driver.wait('新开','link'))
    driver.wait(TITLE,'heading')
    driver.wait('存草稿','button')


def logout(driver):
    driver.menu()
    for _ in range(6):
        if driver.find('退出登录','button'):
            break
        driver.scroll()
    driver.logout()


def check_empty(driver):
    driver.wait(TITLE,'heading')
    assert not any(RESTORED in label or PRODUCT in label or label == '重新开一张' for label,_,_ in driver.nodes)


def product(driver):
    for _ in range(10):
        driver.refresh()
        for label,_,box in driver.nodes:
            if PRODUCT in label and box[3] - box[1] > 16:
                return box
        time.sleep(0.3)
    raise RuntimeError('Missing test product')


def exercise(driver, owner, other):
    warehouse = owner.fetch('warehouses')['rows'][0]['id']
    owner.fetch('products',dict(name=PRODUCT,unit='箱',buy_price='4.80',
                                 opening=[dict(warehouse=warehouse,qty='17',price='4.80')]))
    ledger = []
    def verify(stage):
        a,b = owner.verify(),other.verify()
        assert (a['serverDocs'],b['serverDocs']) == (1,0)
        assert (Decimal(a['qty']),Decimal(b['qty'])) == (17,0)
        ledger.append(dict(stage=stage,original=a,other=b))

    verify('before')
    enter_new(driver,owner)
    check_empty(driver)
    driver.press(driver.wait('＋ 添加商品'))
    driver.wait('添加商品')
    driver.press(product(driver))
    driver.key_back()
    driver.wait(TITLE,'heading')
    product(driver)
    time.sleep(1.0)
    driver.record('unsaved','有一行的本机新单')
    verify('unsaved')

    driver.shell('aa force-stop '+BUNDLE)
    time.sleep(0.7)
    if 'successfully' not in driver.shell('aa start -b '+BUNDLE+' -a EntryAbility'):
        raise RuntimeError('Failed to restart lab app')
    driver.wait('注册试用','button')
    assert not driver.find('更多','Text')
    driver.record('restarted','终止进程后仍须登录')
    enter_new(driver,other)
    check_empty(driver)
    driver.record('isolated','另一账号和企业看不到旧草稿')
    driver.key_back()
    driver.wait('其他入库单','heading')
    logout(driver)
    verify('isolated')

    enter_new(driver,owner)
    driver.wait('重新开一张','button')
    assert any(RESTORED in label for label,_,_ in driver.nodes)
    product(driver)
    driver.record('restored','原账号恢复商品和单据')
    driver.key_back()
    driver.wait('继续编辑','button')
    driver.wait('放弃','button')
    driver.record('guard','系统返回前提示未保存')
    driver.press(driver.find('继续编辑','button'))
    driver.wait(TITLE,'heading')
    product(driver)
    driver.record('editing','继续编辑仍保留原商品')
    verify('restored')
    driver.key_back()
    driver.press(driver.wait('放弃','button'))
    driver.wait('其他入库单','heading')
    driver.record('discarded','放弃后回到单据列表')
    driver.press(driver.wait('新开','link'))
    check_empty(driver)
    driver.record('empty','重开无恢复提示和旧行')
    driver.key_back()
    driver.wait('其他入库单','heading')
    logout(driver)
    driver.record('logout','回到登录页')
    verify('after')
    (driver.out/'ledger.json').write_text(json.dumps(ledger,indent=2)+'\n',encoding='utf-8')
    driver.save(True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--hdc', default='hdc')
    p.add_argument('--target', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--screens', action='store_true')
    args = p.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        p.error('Use the designated local emulator with assertions enabled')
    driver = Driver(args)
    driver.prepare()
    driver.wait('注册试用','button')
    owner = Store('原单验收店')
    try:
        other = Store('另一验收店')
        try:
            assert owner.company != other.company
            exercise(driver,owner,other)
        finally:
            other.close()
    finally:
        owner.close()


if __name__ == '__main__':
    main()
