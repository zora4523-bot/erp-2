"""Validate the draft-only vendor upload in an isolated integration lab.
No scripts, signing, publishing, selecting by index, or requests to an external server.
"""
import argparse
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

from draft_sample import LIMIT, sample
from device import Driver
from warning_frame import warning
from device_export import DIRECTORY
from device_import import choose_local, digest, matches
from device_roles import fixture_vendor, request
from device_terminal import SHOP
from installation import receipt

LAB = '127.0.0.1'
PORT = 18084


def draw_version():
    return '.'.join(str(6000 + secrets.randbelow(3000)) for _ in range(3))


def read_state(token, item, expected):
    rows=request('vendor/bundles',None,token)['rows']
    assert all(r['state']=='draft' and not r['companies'] for r in rows)
    single=[r for r in rows if r['version']==item['version']]
    if expected:
        assert len(single)==1
        row=single[0]
        assert row['size']==item['textBytes'] and row['api']==2 and not row['signed']
    else:
        assert not single
    return 'draft' if expected else 'absent'


def check_http(token):
    versions=set()
    for size,status in ((LIMIT+1,413),(LIMIT,200)):
        data, item = sample(draw_version(),size)
        assert item['version'] not in versions
        versions.add(item['version'])
        assert read_state(token,item,False)=='absent'
        # Use only the public test identity and this short-lived lab's own server.
        conn=http.client.HTTPConnection(LAB,PORT,timeout=60)
        try:
            headers={'x-erp':'1','x-erp-app':'1','x-erp-platform':'harmony','x-erp-version':'1.0.0',
                     'authorization':'Bearer '+token, 'content-type':'application/zip'}
            conn.request('POST','/api/vendor/bundles',body=data,headers=headers)
            reply=conn.getresponse()
            assert reply.getheader('X-ERP-Fixture')=='harmony-disposable' and reply.status==status,reply.status
            body=json.load(reply)
            if status==200:
                assert body==dict(version=item['version'])
        finally:
            conn.close()
        print('PASS isolated HTTP',size,status,item['sha256'],read_state(token,item,status==200),flush=True)


@contextmanager
def stage(driver, size):
    path=driver.out/('Z'+secrets.token_hex(4)+'.zip')
    dest=DIRECTORY+path.name
    assert not path.exists() and driver.shell('test ! -e '+dest+' && echo new')=='new'
    raw, item = sample(draw_version(),size)
    with path.open('xb') as f:
        f.write(raw)
    driver.hdc('file','send',subprocess.check_output(['wslpath','-w',path],text=True).strip(),dest)
    if not matches(driver,dest,item['sha256']):
        raise RuntimeError('Wrong draft file after transfer')
    try:
        yield dict(**item,filename=path.name)
    finally:
        if matches(driver,dest,item['sha256']):
            driver.shell('rm -f '+dest)
        if driver.shell('test ! -e '+dest+' && echo gone')!='gone':
            raise RuntimeError('Draft file changed during the exercise')
        # Recreate from the version and exact length on audit. Keep only the device evidence.
        if digest(path.read_bytes())==item['sha256']:
            path.unlink()


def choose(driver, item):
    driver.press(driver.wait('选择并上传','button'))
    choose_local(driver,item)


def exercise(driver, token, opts):
    demo=(Path(__file__).resolve().parents[2]/'server/erp/demo.py').read_text(encoding='utf-8')
    phone=re.search(r"VALUES \('(\d+)', '[^']+', \$1, true\)",demo)[1]
    password=re.search(r'await create_company\("\d+", "([A-Za-z0-9]+)"',demo)[1]
    me=request('me',None,token)
    assert me['account']['vendor'] and not me['invites']
    if me['companies']:
        assert len(me['companies'])==1 and me['company']['name']==SHOP
        driver.sign_in(phone,password,SHOP)
        driver.menu()
        driver.press(driver.link('厂商后台'))
    else:
        driver.sign_in(phone,password,'厂商后台')
    driver.press(driver.wait('页面版本','button'))
    driver.press(driver.wait('上传页面','button'))
    driver.wait('选择并上传','button')
    driver.record('open','只在独立环境登记草稿')
    with stage(driver,LIMIT+1) as large:
        read_state(token,large,False)
        choose(driver,large)
        warning(driver,'limit','选择并上传','请选择 30 MB 以内的页面包')
        assert read_state(token,large,False)=='absent'
    memory=driver.out/'memory.json'
    seconds=90
    sampler=[sys.executable,'-u',str(Path(__file__).with_name('memory.py')),'--hdc',opts.hdc,'--target',opts.target,
             '--seconds',str(seconds),'--out',str(memory),'--renderer']
    with stage(driver,LIMIT) as exact, subprocess.Popen(sampler,stdout=subprocess.PIPE,text=True) as proc:
        assert read_state(token,exact,False)=='absent'
        try:
            if not proc.stdout.readline().startswith('Baseline ready.'):
                raise RuntimeError('Sampler did not attach to both processes')
            started=int(driver.shell('date +%s%3N'))
            choose(driver,exact)
            for _ in range(90):
                driver.refresh()
                if driver.find(exact['version']) and driver.find('草稿') and not driver.find('选择并上传'):
                    break
                time.sleep(.3)
            else:
                raise RuntimeError('Draft not confirmed on device')
            finished=int(driver.shell('date +%s%3N'))
            driver.record('draft','三十 MiB 正好，状态为草稿')
            assert read_state(token,exact,True)=='draft'
            proc.communicate(timeout=seconds+25)
            assert proc.returncode==0 and memory.is_file()
        finally:
            if proc.poll() is None:
                proc.terminate()
    # Never open the row or press pilot/publish.
    driver.press(driver.wait('退出','button'))
    driver.wait('注册试用','button')
    status=[read_state(token,large,False),read_state(token,exact,True)]
    driver.record('logout','退出后独立确认只有一份新增草稿')
    driver.save(True)
    data=dict(oversize=large,accepted=exact,states=status,startMs=started,finishMs=finished,elapsedMs=finished-started)
    (driver.out/'receipt.json').write_text(json.dumps(data,indent=2)+'\n')
    print('PASS draft only, exact limit accepted and one byte larger refused, no active version')


def main(opts):
    assert request('open',None)['harmony']==1
    token=fixture_vendor()
    try:
        if opts.check:
            return check_http(token)
        if not receipt(opts.hdc, opts.target):
            raise RuntimeError('Requires the lab installation receipt')
        driver=Driver(opts)
        if driver.out.exists() or not re.fullmatch('/mnt/[a-z]/.+',str(driver.out)):
            raise RuntimeError('Use a new test output directory')
        driver.prepare()
        driver.wait('注册试用','button')
        if any(label for label,kind,_ in driver.nodes if kind=='textField'):
            raise RuntimeError('Expected a clean sign in')
        exercise(driver,token,opts)
    finally:
        request('logout',{},token)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--hdc')
    parser.add_argument('--target')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if not __debug__ or (not args.check and not (args.hdc and args.target and args.out)):
        parser.error('Choose --check or a lab device and keep Python assertions on')
    args.screens=True
    main(args)
