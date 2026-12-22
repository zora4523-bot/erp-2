"""Exercise a 20,000-product export with a new disposable identity on the dedicated test emulator.

The system picker interaction is limited to the Download folder and one newly generated default
filename. It never enumerates or overwrites existing downloads. No credentials are written to disk.
Requires tests/lab.py, a matching installation receipt, openpyxl, Pillow and hdc.exe in WSL.
"""
import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from uuid import uuid4

from device import Driver
from installation import receipt
from volume import seed, verify

DIRECTORY = '/storage/media/100/local/files/Docs/Download/'


def save_target(tree, earliest, latest):
    """Return a filename and the top-right action on the dedicated phone, or fail closed."""
    labels, actions = set(), set()

    def visit(node):
        attributes = node.get('attributes', {})
        labels.add(attributes.get('text','').strip())
        bounds = tuple(map(int,re.findall(r'-?\d+',attributes.get('bounds',''))))
        if len(bounds) == 4 and str(attributes.get('enabled','true')).lower() != 'false':
            x,y,r,b = bounds
            clickable = str(attributes.get('clickable','')).lower() == 'true'
            if clickable and 1090 <= x < r <= 1316 and 138 <= y < b <= 385 and r-x > 42 and b-y > 42:
                actions.add(bounds)
        for child in node.get('children',[]):
            visit(child)
    visit(tree)
    names = [s for s in labels if re.fullmatch(r'ERP2-导出-\d{13}\.xlsx',s)]
    if (len(names) != 1 or len(actions) != 1 or 'Download' not in labels or
            not any('将文件保存至' in s and 'Download' in s for s in labels) or
            any('覆盖' in s or '替换' in s for s in labels)):
        return None
    code = int(names[0].split('-')[-1].split('.')[0])
    if earliest <= code <= latest:
        return names[0],next(iter(actions))
    return None


def picker(driver, start):
    path = '/data/local/tmp/erp2-xlsx-'+uuid4().hex+'.json'
    # Parse UI attributes in memory only. Never archive the picker layout.
    for _ in range(60):
        time.sleep(.35)
        raw = driver.shell('uitest dumpLayout -p '+path+' >/dev/null && cat '+path+'; rm -f '+path)
        try:
            tree = json.loads(raw)
        except ValueError:
            continue
        if 'ERP2-导出-' not in raw and 'ERP2-' not in raw:
            continue
        match = save_target(tree,start,int(driver.shell('date +%s%3N')))
        if match:
            filename, box = match
            remote = DIRECTORY+filename
            if driver.shell('if [ -e "'+remote+'" ]; then echo exists; fi'):
                raise RuntimeError('Refusing to select an existing file')
            driver.press(box)
            return remote
    raise RuntimeError('No unambiguous Download picker for this export. No selection made.')


def copy_export(driver, source, path):
    digest = None
    for _ in range(20):
        line = driver.shell('sha256sum "'+source+'" 2>/dev/null')
        found = re.fullmatch(r'([a-f0-9]{64})\s+'+re.escape(source),line)
        if found:
            if digest == found[1]:
                break
            digest = found[1]
        time.sleep(.5)
    else:
        raise RuntimeError('File is unavailable or still changing')
    if path.exists():
        raise FileExistsError('Choose a new results folder')
    windows = subprocess.check_output(['wslpath','-w',path], text=True).strip()
    driver.hdc('file','recv',source,windows)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise RuntimeError('Workbook changed during transfer')
    with path.with_suffix('.txt').open('x',encoding='utf-8') as f, redirect_stdout(f):
        print('emulator sha256',digest)
        verify(raw)
    print('PASS workbook',len(raw),'bytes',digest)


def run(opts):
    if not receipt(opts.hdc,opts.target):
        raise RuntimeError('Specify ERP_HARMONY_RECEIPT for the currently installed lab HAP')
    driver = Driver(opts)
    if not re.fullmatch(r'/mnt/[a-z]/.+',str(driver.out)) or driver.out.exists():
        raise ValueError('Choose a new Windows-mounted folder')
    driver.prepare()
    driver.wait('注册试用','button')
    if any(text for text,kind,_ in driver.nodes if kind=='textField'):
        raise RuntimeError('A clean lab sign-in page is required')
    driver.record('login','注册试用')
    user = '15'+str(secrets.randbelow(10**9)).zfill(9)
    password = secrets.token_hex(9)
    try:
        os.environ.update(ERP_LAB_PORT=PORT, ERP_LAB_TEST_PHONE=user, ERP_LAB_TEST_PASSWORD=password)
        seed()
    finally:
        os.environ.pop('ERP_LAB_TEST_PHONE',None)
        os.environ.pop('ERP_LAB_TEST_PASSWORD',None)
    driver.sign_in(user,password,'工作簿验证')
    driver.menu()
    driver.press(driver.link('商品'))
    driver.wait('商品','heading')
    driver.wait('新建商品','button')
    driver.press(driver.wait('导入导出'))
    action = driver.wait('导出到 Excel')
    driver.record('export','导出到 Excel')
    duration = 75
    memory = driver.out/'memory.json'
    sampler = [sys.executable,'-u',str(Path(__file__).with_name('memory.py')),'--hdc',opts.hdc,'--target',opts.target,
               '--seconds',str(duration),'--out',str(memory),'--renderer']
    with subprocess.Popen(sampler,stdout=subprocess.PIPE,text=True) as proc:
        try:
            if not proc.stdout.readline().startswith('Baseline ready.'):
                raise RuntimeError('Unable to sample both processes')
            start = int(driver.shell('date +%s%3N'))
            driver.press(action)
            remote = picker(driver,start)
            driver.wait('工作簿已保存')
            driver.record('saved','工作簿已保存')
            finished = int(driver.shell('date +%s%3N'))
            output = proc.communicate(timeout=duration+30)[0]
            if proc.returncode or not memory.is_file():
                raise RuntimeError('Sampling incomplete')
            print(output.strip())
        finally:
            if proc.poll() is None:
                proc.terminate()
    elapsed = finished-start
    observed = json.loads(memory.read_text())['pairedTotal']['samples']
    if elapsed <= 0 or observed[-1][0] - observed[2][0] < elapsed/1000:
        raise RuntimeError('Export outside sampling interval')
    copy_export(driver,remote,driver.out/'volume.xlsx')
    driver.menu()
    for _ in range(6):
        if driver.find('退出登录','button'):
            break
        driver.scroll()
    driver.logout()
    driver.record('logout','登录')
    driver.save(True)
    (driver.out/'export.json').write_text(json.dumps(dict(startMs=start,finishMs=finished,
        elapsedMs=elapsed,source='Device clock including UI input and system picker'),indent=2)+'\n')
    print('PASS device export, matching installation, logout and two process traces')


PORT = '18084'
if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--hdc',required=True)
    cli.add_argument('--target',required=True)
    cli.add_argument('--out',type=Path,required=True)
    args = cli.parse_args()
    if not __debug__ or not args.hdc.endswith('.exe'):
        cli.error('Use hdc.exe via WSL with Python assertions enabled')
    args.screens = True
    run(args)
