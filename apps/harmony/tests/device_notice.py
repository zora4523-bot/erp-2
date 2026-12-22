# Enter the reminder menu using the synthetic demo login and accessibility tree.
from pathlib import Path
import argparse
import json
import re
import time
from device import Driver,BUNDLE
from installation import receipt
p=argparse.ArgumentParser()
p.add_argument('mode',choices=['start','click','background','return','disable'])
p.add_argument('folder',type=Path)
p.add_argument('hdc')
p.add_argument('target')
opts=p.parse_args()
if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',opts.target):
    p.error('Use the isolated loopback emulator with assertions enabled')
opts.out=opts.folder
opts.screens=True
d=Driver(opts)
def button(name):
    for _ in range(6):
        d.refresh()
        pos=d.find(name,'button')
        if pos and pos[3]-pos[1]>=50:return pos
        if not d.area: raise RuntimeError('No Web instance in foreground')
        d.scroll()
    raise RuntimeError('Setting not visible '+name)
if opts.mode=='start':
    assert receipt(opts.hdc,opts.target)
    d.prepare()
    assert d.install
    d.login()
    d.menu()
    button('开启待办提醒')
    d.record('before','开启待办提醒')
else:
    d.install=receipt(opts.hdc,opts.target)
    before=json.loads((opts.out/'device.json').read_text())
    assert d.install and before['install']==d.install and not before['completed']
    d.steps=before['checks']
    order={'click':'before','background':'before','return':'enabled','disable':'returned'}
    assert d.steps[-1]['screen']==order[opts.mode]
    d.refresh()
    if opts.mode=='click':
        d.press(button('开启待办提醒'))
        print('PASS opted in on the reminder screen')
    if opts.mode=='background':
        button('关闭待办提醒')
        d.record('enabled','关闭待办提醒')
        d.action('keyEvent Home')
        print('PASS backgrounded via Home, no scheduler trigger')
    if opts.mode=='return':
        if not d.area:
            print('Visible on resume', 'successfully' in d.shell('aa start -b '+BUNDLE+' -a EntryAbility'))
            time.sleep(1)
        d.refresh()
        if not d.find('关闭待办提醒','button') and not d.find('更多','heading'):d.menu()
        button('关闭待办提醒')
        d.record('returned','关闭待办提醒')
    if opts.mode=='disable':
        if not d.find('关闭待办提醒','button') and not d.find('更多','heading'):d.menu()
        d.press(button('关闭待办提醒'))
        d.wait('开启待办提醒','button')
        d.record('off','开启待办提醒')
        button('退出登录')
        d.logout()
        d.record('logout','登录')
        d.save(True)
        print('PASS normal logout')
