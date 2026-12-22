"""Measure lab cold starts via hdc. Run only on a test target, the lab process is stopped each iteration."""
import argparse
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import time
from installation import receipt

p = argparse.ArgumentParser()
p.add_argument('--hdc', default='hdc')
p.add_argument('--target', required=True)
p.add_argument('--samples', type=int, default=20, choices=range(1, 51))
p.add_argument('--out', type=Path, required=True)
p.add_argument('--pixels', action='store_true', help='also sample login screen pixels via Pillow')
opts = p.parse_args()
if not re.fullmatch(r'[a-zA-Z0-9_\.:-]+', opts.target):
    p.error('specify target from hdc list targets')
cmd = """aa force-stop com.erp2.harmony.integration.lab
sleep 0.5
t=$(date +%s%3N)
aa start -b com.erp2.harmony.integration.lab -a EntryAbility -W
i=0
while [ "$i" -lt 40 ]; do
  if uitest dumpLayout -b com.erp2.harmony.integration.lab -p /data/local/tmp/erp2perf.json >/dev/null && grep -q '注册试用' /data/local/tmp/erp2perf.json; then
    echo "Interactive: $(($(date +%s%3N)-t))"
    break
  fi
  i=$((i+1))
  sleep 0.1
done
rm -f /data/local/tmp/erp2perf.json
p=$(pidof com.erp2.harmony.integration.lab)
if [ -n "$p" ]; then
  log=$(hilog -z 2000 -P "$p" | grep ERP2Probe)
  echo "Rebuilds: $(echo "$log" | grep -c 'rebuild empty form')"
  echo "Bright: $(echo "$log" | grep -c 'bright initial surface')"
  echo "Restarted: $(echo "$log" | grep -c 'recovery launch')"
fi"""
hdc = [opts.hdc, '-t', opts.target]
install = receipt(opts.hdc,opts.target)
if opts.pixels:
    from PIL import Image
    import os
    from uuid import uuid4

    def check_pixels():
        name = 'erp2-login-' + uuid4().hex + '.png'
        remote = '/data/local/tmp/' + name
        try:
            subprocess.run(hdc + ['shell', 'uitest screenCap -p ' + remote], check=True, timeout=15, stdout=subprocess.DEVNULL)
            subprocess.run(hdc + ['file','recv',remote,name], check=True, timeout=15, stdout=subprocess.DEVNULL)
            with Image.open(name) as screen:
                w,h = screen.size
                pixels = screen.load()
                blue = black = total = 0
                for y in range(h//5, h*4//5, 8):
                    for x in range(w//6, w*5//6, 8):
                        r,g,b = pixels[x,y][:3]
                        blue += int(b>145 and g>54 and b-r > 85)
                        black += int(max(r,g,b)<30)
                        total += 1
                return {'blue':round(blue/total,4),'black':round(black/total,4),'visible':blue/total > .015 and black/total < .2}
        finally:
            subprocess.run(hdc + ['shell','rm -f ' + remote], timeout=8, stdout=subprocess.DEVNULL)
            if Path(name).exists():
                os.unlink(name)

rows = []
for _ in range(opts.samples):
    out = subprocess.check_output([opts.hdc, '-t', opts.target, 'shell', cmd], text=True, timeout=50, encoding='utf-8')
    if 'StartMode: Cold' not in out or 'Interactive:' not in out:
        opts.out.write_text(json.dumps({'samples':rows, 'fault':'Login absent', 'iteration':len(rows)+1}, indent=2) + '\n', encoding='utf-8')
        raise SystemExit('No cold lab login screen, check target and fixture\n' + out[:500])
    row = {key: int(re.search(key + r': (\d+)', out)[1]) for key in ('TotalTime','WaitTime','Interactive')}
    hits = re.search(r'Rebuilds: (\d+)', out)
    if hits:
        row['rebuilds'] = int(hits[1])
        row['processRecovery'] = int(re.search(r'Restarted: (\d+)', out)[1])
        row['brightStartup'] = int(re.search(r'Bright: (\d+)', out)[1])
    if opts.pixels:
        row['pixels'] = check_pixels()
        if not row['pixels']['visible']:
            time.sleep(1.5)
            row['after1500ms'] = check_pixels()
    rows.append(row)
    print(len(rows), row, flush=True)
if receipt(opts.hdc,opts.target) != install:
    raise SystemExit('HAP changed during the run')
res = dict(install=install,units='ms', method='aa -W. Interactive includes /open, router and polling for the login form via uitest.', samples=rows)
for key in ('TotalTime','WaitTime','Interactive'):
    values = sorted(r[key] for r in rows)
    res[key] = dict(p50=statistics.median(values), p95=values[math.ceil(len(rows)*0.95)-1], max=max(values))
    print(key, res[key])
opts.out.write_text(json.dumps(res, indent=2) + '\n', encoding='utf-8')
if opts.pixels and not all(row['pixels']['visible'] for row in rows):
    raise SystemExit('A login form existed but a visual check failed')
