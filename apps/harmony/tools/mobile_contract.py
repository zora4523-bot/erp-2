"""Inventory the fixed iOS and Android Web bridge contracts. Static coverage is distinct from runtime acceptance."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


APP=Path(__file__).resolve().parents[1]
ROOT=APP.parents[1]
MAIN='497e011e85a8f917454105b23d9bf34906836d1e'
MOBILE='5278e390590105dde59a27a3bfb5328b32954da4'
INTERFACES={'android.ts':['Device','Printer'],'native.ts':['BarsPlugin','FaceLoginPlugin']}
MAPPING={
    'Device.restore': ('device/Retention.ets','async restore(', '启用保持登录后核对账号与企业'),
    'Device.store': ('device/Retention.ets','await store(SESSION', '原生 ASSET 和本次安装的有效期记录'),
    'Device.scan': ('core/Session.ets','scanBarcode.startScanForResult(', 'Scan Kit，支持相册或手输'),
    'Device.createFile': ('device/Files.ets','DocumentSaveOptions()', '系统选择保存位置'),
    'Device.writeFile': ('device/Files.ets','fs.write(file.fd, part)', '原生分块写入和短写处理'),
    'Device.cancelFile': ('device/Files.ets','已取消保存', '取消、不完整写入和迟到响应分开处理'),
    'Device.reminders': ('device/Reminders.ets','async function setReminders(', '按账号企业授权，系统调度'),
    'Printer.print': ('device/Printer.ets','async submit(', '系统打印回执和已配对小票机'),
    'BarsPlugin.setTabs': ('pages/Index.ets','ForEach(this.bar.items', 'ArkUI 底栏'),
    'BarsPlugin.setPage': ('core/Port.ets',"'bar'", 'ArkUI 显隐，标题和业务按钮由 React 提供'),
    'BarsPlugin.addListener': ('pages/Index.ets',"this.port?.event('back')", '返回键、底栏事件'),
    'FaceLoginPlugin.check': ('device/Vault.ets','function methods(', '系统认证可用性'),
    'FaceLoginPlugin.save': ('device/Vault.ets','async function store(', '系统保护设备凭证'),
    'FaceLoginPlugin.load': ('device/Vault.ets','async function read(', '认证后按用途读取'),
    'FaceLoginPlugin.remove': ('device/Vault.ets','async function forget(', '清除快捷登录凭证'),
    'FaceLoginPlugin.savePassword': ('web/pages/login.tsx','autoComplete="username"', '交由系统自动填充，未主动持久化明文密码'),
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT)


def sources():
    prefix='apps/web/src/'
    def tree(rev):
        return {f.removeprefix(prefix):git('show',rev+':'+f)
                for f in git('ls-tree','-r','--name-only',rev,'--',prefix).decode().splitlines()}
    stock,mobile=tree(MAIN),tree(MOBILE)
    assert set(stock)<=set(mobile)
    assert all((ROOT/prefix/f).read_bytes()==v for f,v in stock.items())
    names=sorted(k for k,v in mobile.items() if stock.get(k)!=v)
    assert len(names)==19 and len(stock)==21
    declarations={}
    for f,interfaces in INTERFACES.items():
        text=mobile[f].decode()
        for label in interfaces:
            block=re.search(r'^interface '+label+r' \{\n(.*?)^\}',text,re.S|re.M)[1]
            for part in block.splitlines():
                if not part.strip():
                    continue
                name=re.match(r'^\s*([a-zA-Z]+)\(',part)[1]
                key=label+'.'+name
                assert key not in declarations
                declarations[key]=dict(source=f,line=text[:text.index(part)].count('\n')+1)
    assert set(declarations)==set(MAPPING)
    for key,(path,anchor,note) in MAPPING.items():
        target=APP/('.stage/src/'+path[4:] if path.startswith('web/') else 'entry/src/main/ets/'+path)
        body=target.read_bytes()
        text=body.decode()
        assert anchor in text,(key,anchor)
        declarations[key].update(target=target.relative_to(APP).as_posix(),lineInTarget=text[:text.index(anchor)].count('\n')+1,
                                 sha256=sha(body),scope=note)
    original={k:sha(v) for k,v in stock.items()}
    stage={k:sha((APP/'.stage/src'/k).read_bytes()) for k in stock}
    changes={f:dict(mobile=sha(mobile[f]),original=original.get(f),harmony=stage.get(f)) for f in names}
    current=APP/'entry/src/main/resources/rawfile'
    assets={name:sha((current/name).read_bytes()) for name in ('app.js','app.css')}
    return dict(main=MAIN,mobile=MOBILE,interfaces=declarations,changes=changes,original=original,stage=stage,assets=assets)


def validate(record, lab):
    assert record['main']==MAIN and record['mobile']==MOBILE
    assert set(record['interfaces'])==set(MAPPING) and len(record['changes'])==19
    assert len(record['original'])==21 and record['stage'].keys()==record['original'].keys()
    assert all(record['assets'][name]==lab['rawfile_sha256'][name] for name in ('app.js','app.css'))
    for key,(target,_,scope) in MAPPING.items():
        row=record['interfaces'][key]
        assert row['scope']==scope and row['line']>0 and row['lineInTarget']>0
        if not target.startswith('web/'):
            path=APP/'entry/src/main/ets'/target
            assert sha(path.read_bytes())==row['sha256'] and row['target']==path.relative_to(APP).as_posix()
        else:
            assert row['sha256']==record['stage'][target[4:]]
    for f,value in record['original'].items():
        assert sha((ROOT/'apps/web/src'/f).read_bytes())==value
    print('PASS',len(record['interfaces']),'mobile methods, 19 upstream deltas, 21 original Web files and 2 matching HAP assets')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path,help='inspect_hap.py JSON from the main debug package')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if not __debug__:
        parser.error('Enable assertions')
    evidence=sources()
    validate(evidence,json.loads(args.report.read_text(encoding='utf-8')))
    if args.out:
        args.out.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
