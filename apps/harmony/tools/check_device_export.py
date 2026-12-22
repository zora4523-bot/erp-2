"""Check a Windows emulator workbook, its UI, installation and aligned PSS samples off-device."""
import argparse
import json
from pathlib import Path
import re
import sys

from acceptance import digest, package, paired_export, read

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
from frames import brightness, visible  # noqa: E402
from volume import verify  # noqa: E402


def observed(timing, samples):
    start, stop, duration = (timing[k] for k in ('startMs', 'finishMs', 'elapsedMs'))
    assert all(type(n) is int and n > 0 for n in (start, stop, duration))
    assert stop - start == duration and samples[-1][0] - samples[2][0] >= duration / 1000
    return duration


def export(hap, install, folder):
    if not __debug__:
        raise ValueError('Enable assertions')
    proof = read(install)
    meta = package(hap, 'debug')
    assert proof['bundle'] in ('com.erp2.harmony.lab','com.erp2.harmony.integration.lab')
    assert meta['profile']['bundleName'] == proof['bundle'] and re.fullmatch(r'127\.0\.0\.1:\d+',proof['target'])
    assert proof['installInputSha256'] == meta['sha256'] and proof['versionCode'] == meta['profile']['versionCode']
    assert proof['updateTime'] > 0
    data = read(folder/'device.json')
    frames = read(folder/'frames.json')
    assert data['completed'] is True and data['install'] == proof and data['bundle'] == proof['bundle']
    expected = [('login','注册试用'),('export','导出到 Excel'),('saved','工作簿已保存'),('logout','登录')]
    assert len(frames) == len(expected)
    for item,(tag,title) in zip(data['checks'],expected,strict=True):
        name = tag+'.jpeg'
        assert item == dict(screen=tag,expected=title,image=name)
        pixels = brightness(folder/name)
        assert visible(pixels) and pixels == frames[name]
    stats = paired_export(folder, 'memory.json', 'volume.xlsx', proof)
    time = read(folder/'export.json')
    samples = read(folder/'memory.json')['pairedTotal']['samples']
    elapsed = observed(time, samples)
    verify((folder/'volume.xlsx').read_bytes())
    return dict(installationSha256=digest(install),hap=meta['sha256'],bundle=proof['bundle'],
                file=stats,framesSha256=digest(folder/'frames.json'),elapsedMs=elapsed,
                observation='Device clock, includes app interaction and file picker. PSS sampled on the host.')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hap',type=Path)
    parser.add_argument('installation',type=Path)
    parser.add_argument('export',type=Path)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    record = export(args.hap,args.installation,args.export)
    if args.out:
        args.out.write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
    print('PASS',record['bundle'],record['elapsedMs'],'ms including picker, paired PSS delta',
          record['file']['pairedTotal']['observedDeltaMiB'],'MiB')
