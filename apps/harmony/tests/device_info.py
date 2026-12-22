"""Check contact details, the agreement and dialling before sign-in, in the actual lab HAP.

Start the service with LAB_PUBLIC_INFO=1. The addresses are only shown, never opened.
"""
import argparse
from pathlib import Path
import re
import time

from device import BUNDLE
from device_recovery import Store, logout
from device_register import Clerk
from device_roles import request
from installation import receipt

ASK = '我已阅读并同意'
REFUSED = '请先阅读并勾选同意协议'


def start(d):
    if 'successfully' not in d.shell('aa start -b '+BUNDLE+' -a EntryAbility'):
        raise RuntimeError('Unable to start the verified application')
    d.wait('注册试用','button')


def fill(d, user):
    fields = [box for _,kind,box in d.nodes if kind == 'textField']
    assert len(fields) == 2
    for box, value in zip(fields,(user['phone'],user['password']),strict=True):
        d.press(box,value)
        d.key_back()


def exercise(d, store, info):
    for text in (info['app_name'],info['notice'],ASK):
        d.wait(text)
    d.record('details','登录前显示软件名称、公告、客服和协议')
    fill(d,store.user)
    d.tap('登录')
    d.wait(REFUSED)
    d.record('refused','没勾选同意，不登录')
    for title, key in (('《用户协议》','terms_url'),('《隐私政策》','privacy_url')):
        d.tap(title)
        d.wait(info[key])
        d.record(key.removesuffix('_url'),'只显示协议地址，不带出应用')
        d.tap('知道了')
    d.wait(ASK)
    d.press(d.locate([ASK]))
    d.tap('登录')
    d.wait(store.name)
    d.record('signed-in','勾选同意以后登录')
    logout(d)
    assert not d.find(ASK), 'Asked once while the app stays open'
    d.record('remembered','应用没关，不再问第二次')
    d.shell('aa force-stop '+BUNDLE)
    time.sleep(.5)
    start(d)
    d.wait(ASK)
    d.record('asked-again','重新打开应用后再问一次')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--hdc',default='hdc')
    p.add_argument('--target',required=True)
    p.add_argument('--out',required=True,type=Path)
    opts = p.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',opts.target):
        p.error('Dedicated local emulator and assertions required')
    info = request('public/info',None)
    if not all(info[k] for k in ('app_name','support_phone','notice','terms_url','privacy_url')):
        p.error('Start the lab with LAB_PUBLIC_INFO=1')
    assert receipt(opts.hdc,opts.target)
    opts.screens = True
    d = Clerk(opts)
    d.prepare()
    d.wait('注册试用','button')
    store = Store('登录前协议验收')
    try:
        exercise(d,store,info)
        store.verify()
    finally:
        store.close()
    d.save(True)


if __name__ == '__main__':
    main()
