"""Sample lab main and (optionally) ArkWeb renderer processes. Start just before triggering an export in the emulator."""
import argparse
import json
from pathlib import Path
import re
import statistics
import subprocess
import time

from installation import receipt

p = argparse.ArgumentParser()
p.add_argument('--hdc', default='hdc')
p.add_argument('--target', required=True)
p.add_argument('--seconds', type=int, default=90, choices=range(10, 241))
p.add_argument('--out', type=Path, required=True)
p.add_argument('--renderer',action='store_true',help='Require a stable ArkWeb renderer and record it separately')
opts = p.parse_args()
if not re.fullmatch(r'[a-zA-Z0-9_.:-]+', opts.target):
    p.error('Specify the lab target from hdc list targets')


def run(cmd):
    return subprocess.check_output([opts.hdc, '-t', opts.target, 'shell', cmd],
                                   text=True, timeout=10, encoding='utf-8').strip()


install = receipt(opts.hdc, opts.target)
pid_cmd = 'pidof com.erp2.harmony.integration.lab'
pid = run(pid_cmd)
if not pid.isdecimal() or int(pid) <= 1:
    raise RuntimeError('Lab process not found')
render_cmd = pid_cmd + ':render'
render = run(render_cmd) if opts.renderer else None
if opts.renderer and (not render.isdecimal() or int(render) <= 1 or render == pid):
    raise RuntimeError('Expected one active lab renderer')
start = time.monotonic()
samples = []
render_samples = []
combined = []
while time.monotonic() - start < opts.seconds:
    text = run('if [ "$(' + pid_cmd + ')" = "' + pid + '" ]; then hidumper --mem ' + pid + '; fi')
    match = re.search(r'^\s*Total\s+(\d+)\s+', text, re.M)
    if not match or 'Pss' not in text:
        raise SystemExit('No PSS or app changed process. Sample invalid.')
    if render:
        extra = run('if [ "$(' + render_cmd + ')" = "' + render + '" ]; then hidumper --mem ' + render + '; fi')
        pss = re.search(r'^\s*Total\s+(\d+)\s+',extra,re.M)
        if not pss or 'Pss' not in extra:
            raise SystemExit('Lab renderer changed, discard the measurement')
    elapsed = round(time.monotonic() - start, 3)
    if render:
        render_samples.append([elapsed,int(pss[1])])
        combined.append([elapsed,int(match[1])+int(pss[1])])
    samples.append([elapsed, int(match[1])])
    if len(samples) == 3:
        print('Baseline ready. Trigger export now.', flush=True)
    time.sleep(0.25)
if len(samples) < 6:
    raise SystemExit('Insufficient samples')
base = statistics.median(row[1] for row in samples[:3])
peak = max(row[1] for row in samples)
meta = dict(process='com.erp2.harmony.integration.lab', method='hdc shell hidumper --mem PID, Total PSS KiB, first three median',
            baselineKiB=base, peakKiB=peak, observedDeltaMiB=round((peak-base)/1024,2), count=len(samples))
record = dict(**meta,samples=samples)
if install:
    if receipt(opts.hdc, opts.target) != install:
        raise RuntimeError('HAP installation changed during sampling')
    record['install'] = install
if render:
    for key, series in [('renderer',render_samples),('pairedTotal',combined)]:
        first = statistics.median(row[1] for row in series[:3])
        highest = max(row[1] for row in series)
        summary = dict(baselineKiB=first,peakKiB=highest,observedDeltaMiB=round((highest-first)/1024,2))
        record[key] = dict(**summary,samples=series)
        print(key,json.dumps(summary))
opts.out.write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
print(json.dumps(meta))
