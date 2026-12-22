"""Measure the release renderer on an idle loopback phone emulator. Run in a Windows-mounted directory.

Only accepts a compilation rehearsal produced by prepare.mjs release --compile-only. This dedicated
package cannot contact the service. It shows a local configuration error page. Never replace an
existing application. Remove only this test install, provided its Bundle Manager time is unchanged.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import time
from uuid import uuid4
import zipfile

from frames import brightness
from installation import command, update_time

VERIFY = 'com.erp2.harmony.integration.verify'


def validate(hap, proof):
    data = json.loads(proof.read_text(encoding='utf-8'))
    if (data['sha256'] != hashlib.sha256(hap.read_bytes()).hexdigest() or data['signatureChecked']
            or data['origin'] != 'https://erp.example.org' or data['profile']['bundleName'] != VERIFY):
        raise ValueError('Expected the matching compile-only package receipt')
    with zipfile.ZipFile(hap) as z:
        app = json.loads(z.read('module.json'))['app']
        if app['bundleName'] != VERIFY or app.get('debug',False) or app['buildMode'] != 'release':
            raise ValueError('Wrong package or mode')
        abc = z.read('ets/modules.abc')
        if (b'ERP2Probe' in abc or b'127.0.0.1:18084' in abc
                or hashlib.sha256(abc).hexdigest() != data['abc_sha256']):
            raise ValueError('Unexpected bytecode')
    return data['sha256']


def sample(hdc, seq):
    tmp = '/data/local/tmp/erp2-verify-' + uuid4().hex
    # The first run really is the first launch after installation. No stored session or system prompt.
    cmd = f"""aa force-stop {VERIFY}
sleep 0.5
t=$(date +%s%3N)
aa start -b {VERIFY} -a EntryAbility -W
i=0
while [ "$i" -lt 45 ]; do
  if uitest dumpLayout -b {VERIFY} -p {tmp}.json >/dev/null && grep -q '未配置正式版 HTTPS 服务' {tmp}.json &&
      grep -q '重新连接' {tmp}.json; then
    echo "Ready: $(($(date +%s%3N)-t))"
    break
  fi
  i=$((i+1))
  sleep 0.1
done
rm -f {tmp}.json"""
    response = hdc('shell', cmd)
    cold = 'StartMode: Cold' in response
    row = {'launch':seq, 'cold':cold}
    for label in ('TotalTime','Ready'):
        hit = re.search(label + r': (\d+)',response)
        row[label] = int(hit[1]) if hit else None

    def capture(name):
        try:
            hdc('shell','uitest screenCap -p ' + tmp + '.png')
            hdc('file','recv',tmp+'.png',name)
            return brightness(Path(name))
        finally:
            hdc('shell','rm -f ' + tmp + '.png')

    first = f'launch-{seq:02d}.png'
    row['frame'] = frame = capture(first)
    visible = frame['black'] < 0.20 and frame['ink'] > 0.001
    row['passed'] = bool(cold and row['Ready'] and row['TotalTime'] and visible)
    if not visible:
        time.sleep(1.5)
        row['after1500ms'] = capture(f'late-{seq:02d}.png')
    if row['passed'] and seq > 1 and seq % 10:
        Path(first).unlink()
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hdc', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--hap', type=Path, required=True)
    parser.add_argument('--samples', type=int, choices=range(1,51), default=50)
    opts = parser.parse_args()
    hap = opts.hap.resolve()
    proof = hap.with_suffix('.json')
    out = opts.out.resolve()
    sha = validate(hap,proof)
    def hdc(*args):
        return command(opts.hdc,opts.target,*args)

    if hdc('shell','param get const.product.model').strip() != 'emulator':
        parser.error('Dedicated emulator required')
    def installed():
        return update_time(opts.hdc,opts.target,VERIFY)

    if installed() or out.exists():
        parser.error('Package or output already present. No change made.')
    out.mkdir()
    src = str(hap)
    if src.startswith('/mnt/') and opts.hdc.endswith('.exe'):
        src = subprocess.check_output(['wslpath','-w',src],text=True).strip()
    os.chdir(out)
    log = Path('render.json')
    result = dict(package=VERIFY, installInputSha256=sha, units='ms', samples=[], removed=False,
                  surface='Local configuration error before network. No login or session.')
    if 'install bundle successfully' not in hdc('install',src).lower():
        raise RuntimeError('Emulator refused installation')
    stamp = installed()
    if not stamp:
        raise RuntimeError('No install time')
    result['updateTime'] = stamp
    try:
        if sha != validate(hap,proof):
            raise RuntimeError('File changed while installing')
        for seq in range(1, opts.samples+1):
            row = sample(hdc, seq)
            result['samples'].append(row)
            print(seq, row['Ready'], row['frame']['black'], row['passed'], flush=True)
            if not row['Ready'] and seq <= 2:
                raise RuntimeError('Missing rehearsal screen')
        durations = sorted(row['Ready'] for row in result['samples'] if row['Ready'])
        result.update(p50=statistics.median(durations), p95=durations[math.ceil(len(durations)*0.95)-1],
                      maximum=max(durations), successful=sum(row['passed'] for row in result['samples']))
        print('Visible, p50/p95, max',result['successful'],result['p50'],result['p95'],result['maximum'])
        if result['successful'] != opts.samples:
            raise RuntimeError('At least one screen was missing or dark')
    finally:
        try:
            if installed() != stamp:
                raise RuntimeError('Installation changed. Skipping cleanup.')
            hdc('shell','aa force-stop ' + VERIFY)
            result['removed'] = 'uninstall bundle successfully' in hdc('uninstall',VERIFY).lower() and not installed()
            if not result['removed']:
                raise RuntimeError('Check rehearsal uninstallation')
        finally:
            log.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    main()
