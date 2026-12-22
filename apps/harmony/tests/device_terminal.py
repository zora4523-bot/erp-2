"""Use the lab vendor's own synthetic shop to check POS preferences across role and process changes."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import secrets
import time

from device import BUNDLE
from device_recovery import logout
from device_register import Clerk
from device_roles import request, fixture_vendor
from installation import receipt

SHOP = '本机偏好验证店'
NAME = '收银验证员'


class Company:
    def __init__(self):
        if request('open',None)['harmony'] != 1:
            raise RuntimeError('An isolated test API is required')
        source=(Path(__file__).resolve().parents[2]/'server/erp/demo.py').read_text(encoding='utf-8')
        self.owner=dict(phone=re.search(r"VALUES \('(\d+)', '[^']+', \$1, true\)",source)[1],
                        password=re.search(r'await create_company\("\d+", "([A-Za-z0-9]+)"',source)[1])
        self.token=fixture_vendor()
        try:
            account=request('me',None,self.token)
            assert account['account']['vendor'] and not account['invites']
            if not account['companies']:
                request('vendor/companies',dict(**self.owner,name=SHOP,owner='本机收银验证',seats=12,
                                                expires='2099-12-31'),self.token)
                request('logout',{},self.token)
                self.token=fixture_vendor()
                account=request('me',None,self.token)
            assert len(account['companies']) == 1 and account['company']['name']==SHOP
            assert account['account']['vendor'] and account['company']['member']['role']=='owner'
            self.company=account['company']['id']
            self.warehouse=self.api('warehouses')['rows'][0]['id']
            self.api('settings',dict(auto_approve=True,points_rate='1'),method='PUT')
            self.staff=dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),
                            password='E'+secrets.token_hex(8))
            member=self.api('members',dict(**self.staff,name=NAME,role='admin'))
            assert not member['code']
            self.member=member['account']
            self.states=[]
            self.check('seed',False)
        except BaseException:
            self.close()
            raise

    def api(self,path,body=None,method='POST'):
        return request(path,body,self.token,self.company,method=method)

    def change(self):
        self.api('members/'+str(self.member),dict(name=NAME,role='manager',warehouses=[self.warehouse]),method='PUT')
        self.check('changed',True)

    def check(self,stage,limited):
        member=next(x for x in self.api('members')['rows'] if x['account']==self.member)
        role=member['role']
        assert role==('manager' if limited else 'admin')
        assert member['warehouses']==([self.warehouse] if limited else None)
        assert not self.api('retail/tickets')['rows'] and not self.api('exchanges')['rows']
        assert all(Decimal(x['balance'])==0 for x in self.api('funds')['rows'])
        self.states.append(dict(stage=stage,role=role,restricted=limited,vendorOwner=True,
                                tickets=0,exchanges=0,funds=0))
        print('PASS ledger',stage,role,'restricted',limited,flush=True)

    def close(self):
        request('logout',{},self.token)


def terminal(d,who):
    d.sign_in(**who,company=SHOP)
    d.menu()
    d.press(d.link('零售收银'))
    d.wait('零售收银','heading')
    d.wait('挂单','button')
    d.refresh()


def edit(d):
    d.press(d.locate(['收银本机偏好','设置'],['button']))
    d.wait('保存','button')
    return d.locate(['本机窗口标题'],field=True)


def save(d):
    d.tap('保存')
    d.wait('已保存本机偏好')
    d.wait('挂单','button')


def reset(d):
    edit(d)
    for attempt in range(5):
        for label in ('恢复默认偏好','恢复默认'):
            b=d.find(label,'button')
            if b and d.area[1] < (b[1]+b[3])//2 < d.area[3]:
                d.press(b)
                save(d)
                return
        d.scroll()
    raise RuntimeError('Could not reset the current synthetic title')


def edit_title(d, *, owner=False):
    # uitest inputText appends. A prior interrupted run can leave the lab owner's setting.
    box=edit(d)
    def title():
        labels=[label for label,kind,position in d.nodes if kind=='textField' and position==box]
        if len(labels)!=1:
            raise RuntimeError('Unconfirmed title field')
        return labels[0]
    old=title()
    if old:
        if not owner or not re.fullmatch(r'SHOP[0-9A-F]{4}',old):
            raise RuntimeError('Unexpected stored title. Leave preferences unchanged.')
        d.press(d.locate(['恢复默认偏好'],['button']))
        box=d.locate(['本机窗口标题'],field=True)
        if title():
            raise RuntimeError('Title is not empty. Do not append.')
        print('PASS previous synthetic owner title cleared in form before input')
    return box


def exercise(d, shop):
    first='SHOP'+secrets.token_hex(2).upper()
    second='DESK'+secrets.token_hex(2).upper()
    terminal(d,shop.owner)
    d.fill(edit_title(d,owner=True),first)
    d.record('vendor','厂商账号设置自有企业收银标题')
    save(d)
    d.wait(first)
    d.record('stored','保存后在收银窗口生效')
    logout(d)
    terminal(d,shop.staff)
    assert not d.find(first)
    d.record('separate','同企业其他员工看不到老板的设置')
    d.fill(edit_title(d),second)
    save(d)
    d.wait(second)
    d.record('staff','员工设置本机偏好')
    logout(d)
    shop.change()
    d.shell('aa force-stop '+BUNDLE)
    time.sleep(.5)
    if 'successfully' not in d.shell('aa start -b '+BUNDLE+' -a EntryAbility'):
        raise RuntimeError('Unable to restart the verified application')
    if d.opts.observe_reentry:
        from device_reentry import observe_empty_form
        observe_empty_form(d)
    terminal(d,shop.staff)
    d.wait(second)
    assert not d.find(first)
    d.record('reopened','换岗位、限制仓库并重启后保留本人偏好')
    reset(d)
    assert not d.find(first) and not d.find(second)
    d.record('reset','员工恢复默认')
    logout(d)
    terminal(d,shop.owner)
    d.wait(first)
    assert not d.find(second)
    d.record('retained','老板重新登录后保留原偏好')
    reset(d)
    assert not d.find(first)
    logout(d)
    shop.check('logout',True)
    d.record('logout','两人均恢复默认，账务未变化')
    (d.out/'ledger.json').write_text(json.dumps(shop.states,indent=2)+'\n')
    d.save(True)


def main(opts):
    if opts.check:
        shop=Company()
        try:
            shop.change()
            shop.check('logout',True)
            print('PASS fixture only')
        finally:
            shop.close()
        return
    if not receipt(opts.hdc,opts.target):
        raise RuntimeError('Select the installation receipt for this emulator')
    driver=Clerk(opts)
    if driver.out.exists():
        raise ValueError('Use a new folder')
    driver.prepare()
    driver.wait('注册试用','button')
    if any(label for label,kind,_ in driver.nodes if kind=='textField'):
        raise RuntimeError('Expected a clean sign-in form')
    shop=Company()
    try:
        exercise(driver,shop)
    finally:
        shop.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--observe-reentry',action='store_true',
                        help='Separately observe empty form and operator return on native recovery')
    parser.add_argument('--hdc')
    parser.add_argument('--target')
    parser.add_argument('--out',type=Path)
    opts=parser.parse_args()
    if not __debug__ or (not opts.check and not (opts.hdc and opts.target and opts.out)):
        parser.error('Use an isolated fixture and select either --check or a lab device with assertions enabled')
    opts.screens=True
    main(opts)
