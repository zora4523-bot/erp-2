"""Switch roles between two generated companies. Freeze and restore only the new fixture company."""
import argparse
from pathlib import Path
import re
import secrets
import time

from device import BUNDLE, Driver
from device_roles import request, fixture_vendor

FIRST = '鸿蒙一店'
SECOND = '鸿蒙二店'


def shop(name):
    user = dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),password='A'+secrets.token_hex(7))
    token = request('signup',dict(**user,company=name,name='店长'))['token']
    enterprise = request('me',None,token)['company']
    assert enterprise['name'] == name and enterprise['member']['role'] == 'owner'
    return user,token,enterprise['id']


def select_company(driver, title):
    driver.press(driver.wait(title,'button'))
    driver.wait(title)
    driver.wait('更多','Text')


def check_access(driver, owner, tag):
    driver.menu()
    controls = set()
    for _ in range(8):
        controls.update(label for label, kind, _ in driver.nodes if kind == 'link')
        if driver.find('退出登录','button'):
            break
        l,t,r,b = driver.area
        driver.action(f'swipe {(l+r)//2} {t+(b-t)*3//4} {(l+r)//2} {t+(b-t)//3} 1200')
        time.sleep(.4)
        driver.refresh()
    assert driver.find('退出登录','button')
    assert '销售单' in controls and ('员工和权限' in controls) == owner and ('经营利润' in controls) == owner
    driver.record(tag,'店长菜单' if owner else '销售员菜单')


def exercise(driver):
    user,a,first = shop(FIRST)
    _,b,second = shop(SECOND)
    try:
        assert first != second
        invite = request('members',dict(phone=user['phone'],name='跨店职员',role='sales'),b,second)
        code = invite['code']
        assert re.fullmatch(r'[0-9A-Za-z]{6}',code)
    finally:
        request('logout',{},a)
        request('logout',{},b)
    driver.sign_in(**user,company='进入哪家企业')
    driver.wait('加入','button')
    driver.record('invite','进入哪家企业')
    fields = [rect for _,kind,rect in driver.nodes if kind == 'textField']
    assert len(fields) == 1
    driver.press(fields[0],code)
    driver.key_back()
    driver.press(driver.wait('加入','button'))
    driver.wait(SECOND)
    driver.wait('更多','Text')
    driver.record('joined','鸿蒙二店')
    check_access(driver,False,'second-menu')
    select_company(driver,FIRST)
    driver.record('owner','鸿蒙一店')
    check_access(driver,True,'first-menu')
    admin = fixture_vendor()
    def freeze(flag):
        request('vendor/companies/'+str(first),dict(frozen=flag,expires='2099-01-01',seats=5),admin,method='PUT')
    try:
        freeze(True)
        driver.action('keyEvent Home')
        time.sleep(.6)
        driver.shell('aa start -b '+BUNDLE+' -a EntryAbility')
        driver.wait('现在不能使用','heading')
        driver.wait('换一家企业','link')
        assert not driver.find('更多','Text')
        driver.record('blocked','现在不能使用')
        driver.press(driver.find('换一家企业','link'))
        driver.wait('进入哪家企业','heading')
        driver.record('choose','换一家企业')
        select_company(driver,SECOND)
        driver.record('reopened','鸿蒙二店')
        check_access(driver,False,'restored-sales')
        driver.logout()
        driver.record('logout','登录')
    finally:
        try:
            freeze(False)
        finally:
            request('logout',{},admin)
    driver.save(True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--hdc',default='hdc')
    p.add_argument('--target',required=True)
    p.add_argument('--screens',action='store_true')
    p.add_argument('--out',type=Path,required=True)
    args = p.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',args.target):
        p.error('Use an isolated local emulator and enable assertions')
    d = Driver(args)
    d.prepare()
    d.wait('注册试用','button')
    exercise(d)
