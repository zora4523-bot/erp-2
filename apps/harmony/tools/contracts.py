"""Compare tested methods with three immutable ERP 2 OpenAPI snapshots. Run from a full source clone."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
SOURCE = 'docs/static/openapi/app.json'
OUT = ROOT / 'docs/static/harmony'
MAIN = '497e011e85a8f917454105b23d9bf34906836d1e'
MOBILE = '5278e390590105dde59a27a3bfb5328b32954da4'
LATER = 'b060b9772cb56c8f13df519081c05be8775e68e8'


CHECKPOINT = 'dce6159aea8742806e1093effb8333532ab3b836'


def spec(rev):
    return (ROOT / SOURCE).read_bytes() if not rev else subprocess.check_output(['git','show',rev+':'+SOURCE],cwd=ROOT)


def methods(schema):
    return {method.upper()+' '+path:entry for path,item in schema['paths'].items()
            for method,entry in item.items() if method in ('get','post','put','patch','delete')}


def protocol(entry):
    return {k:v for k,v in entry.items() if k not in ('description','summary')}


def main():
    sources = {rev:spec(rev) for rev in [MAIN,MOBILE,LATER,'']}
    assert spec(CHECKPOINT) == sources[LATER], 'Distribution contract drift'
    schemas = {rev:json.loads(value) for rev,value in sources.items()}
    base, mobile, later, current = [methods(s) for s in schemas.values()]
    assert len(base) == 75 and len(mobile) == 79 and len(current) == 81 and len(later) == 84
    assert base.keys() < mobile.keys() < current.keys()
    assert base.keys() < mobile.keys() < later.keys()
    assert {name:current[name] for name in base} == base
    for rev in (MAIN,MOBILE):
        for key, content in schemas[rev]['components']['schemas'].items():
            assert schemas['']['components']['schemas'][key] == content, key
    assert all(protocol(current[k]) == protocol(op) for k,op in mobile.items())
    assert {k for k in current if current[k] != mobile.get(k) and k in mobile} == {
        'POST /api/login/device','POST /api/devices','DELETE /api/devices/{ref}'}
    assert current.keys()-mobile.keys() == {'POST /api/reminders','DELETE /api/reminders'}
    with (OUT/'endpoints.csv').open(encoding='utf-8-sig') as stream:
        reader = csv.reader(stream)
        next(reader)
        tested = {k.replace(' /',' /api/',1):int(count) for k,_,_,count,_ in reader}
    assert set(current) == set(tested) and min(tested.values()) >= 1
    with (OUT/'contracts.csv').open('w',encoding='utf-8-sig',newline='') as output:
        rows = csv.writer(output,lineterminator='\n')
        rows.writerow(['方法和路径','主线 497e011','移动 5278e39','分发分支 b060b97 / dce6159','本次工程','对齐状态','联调 HTTP 200 次数'])
        for name in sorted(current.keys()|later.keys()):
            if name in base:
                note = '主线声明一致'
            elif name in mobile:
                note = '移动声明一致' if mobile[name] == current[name] else '移动请求响应一致，改为跨端描述'
            elif name in current:
                note = '只读待办授权管理'
            else:
                note = '后续远程页面发布分支，未并入本主线'
            rows.writerow([name,*['是' if name in group else '否' for group in [base,mobile,later,current]],
                           note,tested.get(name,'')])
    for rev,source in sources.items():
        print(rev or 'working-tree',len(methods(schemas[rev])),sha256(source).hexdigest())
    print(CHECKPOINT,'same as',LATER)
    print('PASS 75 unchanged main operations, 79 mobile contracts, 81 HTTP successes; 5 later distribution endpoints tracked separately')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    main()
