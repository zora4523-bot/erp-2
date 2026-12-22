"""Bind emulator tests to one HAP via the install input hash and Bundle Manager update time."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

BUNDLE = 'com.erp2.harmony.integration.lab'


def command(hdc, target, *args):
    if not re.fullmatch(r'127\.0\.0\.1:\d+',target):
        raise ValueError('Only the designated loopback emulator is allowed')
    return subprocess.check_output([hdc,'-t',target,*args],timeout=60,text=True,encoding='utf-8').strip()


def update_time(hdc,target,bundle=BUNDLE):
    data = command(hdc,target,'shell','bm dump -n '+bundle)
    ticks = {int(t) for t in re.findall(r'"updateTime":\s*(\d+)',data)}
    if not ticks:
        return None
    if len(ticks) != 1 or bundle not in data:
        raise RuntimeError('Inconsistent Bundle Manager information')
    return ticks.pop()


def require_emulator(hdc,target):
    if command(hdc,target,'shell','param get const.product.model') != 'emulator':
        raise RuntimeError('Only a dedicated HarmonyOS emulator can run this lab')


def receipt(hdc,target):
    require_emulator(hdc,target)
    path = os.getenv('ERP_HARMONY_RECEIPT')
    if not path:
        return None
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if (data.get('bundle') != BUNDLE or data.get('target') != target or not data.get('updateTime')
        or data['updateTime'] != update_time(hdc,target)):
        raise RuntimeError('HAP changed since the recorded install')
    return data


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--hdc',default='hdc')
    p.add_argument('--target',required=True)
    p.add_argument('--hap',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    opts = p.parse_args()
    path = opts.hap.resolve()
    if opts.out.exists():
        p.error('Select a new receipt file')
    with zipfile.ZipFile(path) as z:
        app = json.loads(z.read('module.json'))['app']
        if app.get('bundleName') != BUNDLE or app.get('buildMode') != 'debug' or not app.get('debug'):
            p.error('Requires the debug lab HAP')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    require_emulator(opts.hdc,opts.target)
    before = update_time(opts.hdc,opts.target)
    src = str(path)
    if src.startswith('/mnt/') and opts.hdc.endswith('.exe'):
        src = subprocess.check_output(['wslpath','-w',src],text=True).strip()
    output = command(opts.hdc,opts.target,'install','-r',src)
    if 'install bundle successfully' not in output.lower():
        raise RuntimeError('No successful install receipt from hdc')
    after = update_time(opts.hdc,opts.target)
    if not after or after == before or digest != hashlib.sha256(path.read_bytes()).hexdigest():
        raise RuntimeError('No update or changed HAP during install')
    data = dict(bundle=BUNDLE,target=opts.target,installInputSha256=digest,updateTime=after,
                versionCode=app['versionCode'],method='hdc install -r, bm dump -n updateTime')
    opts.out.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    print('PASS installed',BUNDLE,digest,after)


if __name__ == '__main__':
    main()
