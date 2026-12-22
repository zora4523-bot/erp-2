"""Exercise additional evidence checks with altered temporary copies. No access to the emulator."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from extra_evidence import media, notice, postcommit, read, audit_rollout  # noqa: E402


def exercise(source, serial):
    count=0

    def reject(kind, operation):
        nonlocal count
        try:
            operation()
        except (AssertionError,ValueError):
            print('PASS rejected copy',serial,kind)
            count+=1
        else:
            raise RuntimeError('Accepted altered evidence: '+kind)

    def copy(name, files):
        folder=root/(name+serial)
        folder.mkdir()
        for file in files:
            shutil.copyfile(source/folder.name/file,folder/file)
        return folder

    def altered(path, operation, edits):
        original=read(path)
        operation()
        for label,change in edits.items():
            fake=deepcopy(original)
            change(fake)
            path.write_text(json.dumps(fake))
            reject(label,operation)
        path.write_text(json.dumps(original))
        operation()

    with TemporaryDirectory(prefix='erp-2-supplement-') as temp:
        root=Path(temp)
        img=copy('media',['readback.jpg','ledger.json'])
        altered(img/'ledger.json',lambda:media(img),{
            'scan count':lambda x: [x[k].update(scannedQty='1') for k in ('saved','after')],
            'extra posting':lambda x: [x[k].update(serverDocs=2) for k in ('saved','after')],
            'printed a draft':lambda x: [x[k].update(prints=1) for k in ('saved','after')],
            'wrong image digest':lambda x:x['image'].update(sha256='0'*64),
        })
        shutil.copyfile(source/img.name/'reopened.jpeg',img/'readback.jpg')
        reject('not the sample JPEG',lambda:media(img))
        rem=copy('notice',['receipt.json'])
        log='candidate'+serial+'-lab.log'
        shutil.copyfile(source/log,root/log)
        altered(rem/'receipt.json',lambda:notice(rem,serial),{
            'wrong edition':lambda x:x.update(port='18084' if serial=='43' else '18082'),
            'uncleared draft':lambda x:x.update(final=x['after']),
            'fixture self-test':lambda x:x.update(checkOnly=True),
            'reversed timeline':lambda x:x.update(added=x['armed']),
        })
        (root/log).write_text('')
        reject('missing service log events',lambda:notice(rem,serial))
        ack=copy('postcommit',['ledger.json','service.log'])
        altered(ack/'ledger.json',lambda:postcommit(ack),{
            'wrong version':lambda x:x['after'].update(version=3),
            'wrong final total':lambda x:x['after'].update(total='1500'),
            'no retry evidence':lambda x:x.update(replies=[]),
        })
        (ack/'service.log').write_text('')
        reject('no live order response trace',lambda:postcommit(ack))
        gate=copy('update',['update.json','service.log'])
        text=(gate/'service.log').read_text()
        result=read(gate/'update.json')
        audit_rollout(result,text)
        for event in ('high GET me 426','high POST logout 200','high GET open 426'):
            reject('omitted '+event,lambda:audit_rollout(result,text.replace('ROLLOUT '+event,'')))
        result['counts'][-1]['qty']='16'
        reject('stock change during update',lambda:audit_rollout(result,text))
    assert count==18
    print('PASS',count,'supplementary evidence checks',serial)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path,help='Edition archive with a tests folder')
    p.add_argument('--expanded',action='store_true')
    args=p.parse_args()
    if not __debug__:
        p.error('Assertions are required')
    exercise(args.folder/'tests','11' if args.expanded else '43')
