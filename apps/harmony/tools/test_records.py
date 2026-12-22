"""Require a passing set of receipts, then demonstrate rejection of damaged temporary copies.

All arguments are read-only. No requests, HDC commands or changes to a test database.
"""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

import check_integration as gate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hap', required=True, type=Path)
    parser.add_argument('--lab', required=True, type=Path)
    parser.add_argument('--scale', required=True, type=Path)
    parser.add_argument('--device', type=Path)
    parser.add_argument('--release', type=Path)
    parser.add_argument('--render', type=Path)
    opts = parser.parse_args()
    if opts.render and not opts.release:
        parser.error('Render checks require --release')
    report = gate.package(opts.hap)
    _, _, ui, _, _ = gate.browser_suite(opts.lab, report)
    gate.large_exports(opts.scale)
    if opts.device:
        gate.device_suite(opts.device, report, ui)
    if opts.release:
        release = gate.package(opts.release, True)
        if opts.render:
            gate.release_render(opts.render, release)
    print('PASS original evidence')
    rejected = []

    def refuse(label, run):
        try:
            run()
        except AssertionError:
            print('REJECT', label)
            rejected.append(label)
            return
        raise RuntimeError('Damaged copy accepted: ' + label)

    def damaged(label, file, run, *path, value):
        original = file.read_bytes()
        data = member = json.loads(original)
        for token in path[:-1]:
            member = member[token]
        assert member[path[-1]] != value, (label, 'unchanged')
        member[path[-1]] = value
        try:
            file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            refuse(label, run)
        finally:
            file.write_bytes(original)

    with tempfile.TemporaryDirectory(prefix='erp2-receipts-') as root:
        temp = Path(root)
        hap = temp/opts.hap.name
        shutil.copyfile(opts.hap, hap)
        proof = hap.with_suffix('.json')
        shutil.copyfile(opts.hap.with_suffix('.json'), proof)
        for name in ['integration','browser','roles','browserparity','concurrent','parity','browserreconciliation']:
            shutil.copyfile(opts.lab/(name+'.json'), temp/(name+'.json'))
        check = lambda: gate.browser_suite(temp, report)
        gate.package(hap)
        check()
        damaged('different HAP digest', proof, lambda: gate.package(hap), 'sha256', value='0'*64)
        damaged('mixed release and lab', proof, lambda: gate.package(hap), 'profile', 'debug', value=False)
        damaged('incorrect rawfile', proof, lambda: gate.package(hap), 'rawfile_sha256', 'app.js', value='0'*64)
        damaged('Chinese characters render as one box', temp/'browser.json', check, 'chinese', 'distinct', value=1)
        damaged('missing ink in the parity run', temp/'browserparity.json', check, 'chinese', 'minimumInk', value=0)
        damaged('missing font in reconciliation', temp/'browserreconciliation.json', check, 'chinese', 'family', value='')
        damaged('missing HTTP response', temp/'integration.json', check, 'success', 'GET /health', value=0)
        damaged('different workbook', temp/'integration.json', check, 'sheets', 0, 'route', value='/unknown')
        damaged('absent page', temp/'browser.json', check, 'routes', 2, value='/unknown')
        damaged('missing UI checks', temp/'browser.json', check, 'passed', value=['one'])
        damaged('role price change', temp/'roles.json', check, 'roles','buyer','checks','price.edit','allowed',value=False)
        damaged('supplier costs', temp/'roles.json', check, 'roles','sales','cost',value=True)
        damaged('role-specific sales override', temp/'roles.json', check,
                'roles','manager','checks','price.low','status',value=200)
        damaged('vendor permission', temp/'roles.json', check, 'roles','owner','extension','/vendor/bundles',
                value={'status':200,'allowed':True})
        damaged('mismatched visible text', temp/'parity.json', check, 'rows',0,'hybrid',value='f'*64)
        damaged('changed funds after comparison', temp/'parity.json', check, 'after','cash',value=0)
        damaged('concurrent checkout duplicated', temp/'concurrent.json', check, 'checkpoints',1,'stock',value=44)
        damaged('concurrent exchange overdraft', temp/'concurrent.json', check, 'actions',1,'statuses',value=[200,200])
        damaged('concurrent refund duplicated', temp/'concurrent.json', check, 'actions',2,'statuses',value=[200,200])
        damaged('multiple invoice voids', temp/'concurrent.json', check, 'voidCount',value=2)
        damaged('unanswered request',temp/'browser.json',check,'httpTiming','withoutResponse',value=1)
        wires = temp/'browserreconciliation.json'
        damaged('refund applied twice',wires,check,'writes',0,'observed','refunds',value=2)
        damaged('changed request on manual retry',wires,check,'writes',1,'samePayload',value=False)
        damaged('non-idempotent automatic retry',wires,check,'writes',3,'replies',value=[200,200])
        text = opts.scale.read_text(encoding='utf-8')
        copy = temp/'scale.log'
        for label, src, dest in [('wrong exported row count','"rows": 20000','"rows": 1'),
                                 ('missing limit','PASS 10001 documents rejected with 413','no check')]:
            assert src in text
            copy.write_text(text.replace(src,dest,1), encoding='utf-8')
            refuse(label,lambda:gate.large_exports(copy))
        if opts.device:
            cold = temp/'cold.json'
            shutil.copyfile(opts.device/'cold.json', cold)
            cold_check = lambda:gate.cold_samples(cold,report['sha256'])
            cold_check()
            damaged('dark login', cold, cold_check, 'samples',0,'pixels','black',value=1)
            damaged('incorrect p95', cold, cold_check, 'Interactive','p95',value=0)
            for name, options, bad in [
                ('retail', {'retail':True}, [('preview changed points',2,'points','0'),('incorrect refund',3,'funds','0')]),
                ('trade', {'trade':True}, [('preview registered a print',2,'prints',1)]),
                ('editor', {'editor':True}, [('short order saved','after','lines',499)])]:
                part = temp/name
                part.mkdir()
                for file in (opts.device/name).iterdir():
                    if file.suffix in ('.json','.jpeg') and file.is_file():
                        shutil.copyfile(file, part/file.name)
                def test_group():
                    return gate.device_run(part,report['sha256'],**options)
                test_group()
                for label, row, key, new in bad:
                    damaged(label,part/'ledger.json',test_group,row,key,value=new)
                damaged(name+' incomplete',part/'device.json',test_group,'completed',value=False)
                first = next(iter(gate.read(part/'frames.json')))
                damaged(name+' changed frame',part/'frames.json',test_group,first,'sha256',value='0'*64)
        if opts.render:
            render = temp/'render'
            render.mkdir()
            for file in opts.render.iterdir():
                if file.name=='render.json' or file.name.startswith('launch-') and file.suffix=='.png':
                    shutil.copyfile(file, render/file.name)
            confirm = lambda:gate.release_render(render, release)
            confirm()
            damaged('rehearsal left installed',render/'render.json',confirm,'removed',value=False)
            damaged('incorrect build',render/'render.json',confirm,'installInputSha256',value='0'*64)
            damaged('empty rehearsal',render/'render.json',confirm,'samples',0,'frame','ink',value=0)
    print('PASS rejected',len(rejected),'damaged copies, inputs unchanged')


if __name__ == '__main__':
    main()
