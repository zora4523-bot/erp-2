"""Read-only, offline check of this milestone's private archive against this source tree."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
from zipfile import ZipFile

from acceptance import APP, ROOT, SNAPSHOT, cold_samples, digest, package, read, rehearsal

PRIMARY = ['01-plan','01b-plan','02-core','02b-core','03-final','03b-final']
EXTENDED = ['04-extended','04b-extended']


def check_reviews(archive, expanded=False):
    root = archive/'review'
    reference = APP/'review'
    if expanded:
        reference /= 'integration'
    verified = read(root/'verified.json')
    assert [r['checkpoint'] for r in verified] == (EXTENDED if expanded else PRIMARY)
    for record in verified:
        name = record['checkpoint']
        path = root/name
        request = path/'input.txt'
        assert request.stat().st_size == record['bytes'] and digest(request) == record['input_sha256']
        assert digest(path/'response.json') == record['response_sha256']
        out = read(path/'response.json')
        assert out['status']=='SUCCESS' and len(out['response'])==record['chars']>0
        assert out['response'] == (path/'review.md').read_text(encoding='utf-8')
        for file in ('review.md','run.json'):
            assert digest(path/file)==digest(reference/name/file), name
        details = read(path/'run.json')
        assert details['model']=='gemini-4-neon-xhigh' and details['exit']==0
        assert dict(**details,chars=len(out['response']),markdown_sha256=digest(path/'review.md')) == record
    print('PASS Gemini', len(verified), 'input, response and source records')


def check_manifest(base):
    expected = {}
    manifest=base/'SHA256SUMS'
    assert not manifest.is_symlink() and manifest.is_file()
    for line in manifest.read_text(encoding='utf-8').splitlines():
        value,name = line.split('  ',1)
        assert re.fullmatch('[a-f0-9]{64}', value) and name not in expected, name
        expected[name]=value
    # The private archive may be on a shared drive. Use file types from directory
    # entries instead of making multiple extra stat calls per network file.
    found = set()
    folders=[base]
    while folders:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                if entry.name.startswith('.'):
                    continue
                path=Path(entry.path)
                assert not entry.is_symlink(), path
                if entry.is_dir(follow_symlinks=False):
                    folders.append(path)
                elif path!=manifest:
                    assert entry.is_file(follow_symlinks=False), path
                    found.add(path.relative_to(base).as_posix())
    assert found==set(expected) and found, sorted(found.symmetric_difference(expected))[:5]
    def verify(name):
        assert digest(base/name)==expected[name], name
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(verify,sorted(found)))
    print('PASS SHA256SUMS', len(found), 'files')


def check_source(archive, expanded):
    folder = archive/'source'
    base = 'erp2-harmony-integration' if expanded else 'erp2-harmony'
    source = folder/(base+'-source.zip')
    log = (folder/'verification.txt').read_text(encoding='utf-8')
    assert digest(source) in log and digest(folder/(base+'.patch')) in log
    smoke = (archive/'tests/source-smoke.log').read_text(encoding='utf-8')
    assert digest(source) in smoke and 'PASS clean ' in smoke and 'PASS independent Web build byte matches' in smoke
    with ZipFile(source) as z:
        assert len(z.namelist()) == len(set(z.namelist())) and z.testzip() is None
        checked=set()
        for line in (folder/'source.sha256').read_text(encoding='utf-8').splitlines():
            value,name=line.split('  ',1)
            assert name not in checked and hashlib.sha256(z.read('erp-2/'+name)).hexdigest()==value,name
            checked.add(name)
        assert len(checked)>100
        if expanded:
            for line in (archive/'tests/terminal-faults11.sha256').read_text().splitlines():
                value,relative=line.split('  ',1)
                assert hashlib.sha256(z.read('erp-2/apps/harmony/'+relative)).hexdigest()==value
                assert relative+': OK' in (archive/'tests/terminal-faults11-server2.log').read_text().splitlines()
            for file in ('terminal-faults11.log','terminal-faults11-server2.log'):
                records=(archive/'tests'/file).read_text()
                for step in ('insert','delete'):
                    for mode in ('throw','reject'):
                        assert f'✔ Journal legacy preference {step} {mode} preserves data' in records
                assert 'ℹ pass 4' in records and 'ℹ fail 0' in records
            guard=(archive/'tests/vision11-guard.log').read_text(encoding='utf-8').splitlines()
            expected=['device_order_vision.py','check_order_images.py','watch_order.py','order.swift']
            for name,line in zip(expected,guard[:4],strict=True):
                assert line==hashlib.sha256(z.read('erp-2/apps/harmony/tests/'+name)).hexdigest()+'  '+name
            assert guard.count('PASS 10 synthetic order frames and 8 pre-touch checks')==2
            assert guard.count('PASS 14 image guard checks')==2
            assert sum(row.startswith('PASS rejected ') for row in guard)==28
            assert z.read('erp-2/apps/harmony/README.md')==(APP/'review/integration/README.md').read_bytes()
        else:
            # Include every delivered OINK page and data table in the comparison.
            docs = list((archive/'docs/content').rglob('harmony*.md'))
            tables = [p for p in (archive/'docs/static/harmony').rglob('*') if p.is_file() and not p.name.startswith('.')]
            assert len(docs)==5 and len(tables)==26
            for item in docs+tables:
                relative=item.relative_to(archive)
                assert z.read('erp-2/'+relative.as_posix())==item.read_bytes()==(ROOT/relative).read_bytes()
            assert (archive/'功能与权限对照.html').read_bytes()==(SNAPSHOT.parent/'lookup.html').read_bytes()
    print('PASS',base,'ZIP and patch',len(checked),'source records')
    return source


def check_rebuild(archive, source, tag, release):
    from compare_hap import compare
    stage=archive/'tests'/('rebuild'+tag)
    first=archive/'build'/(tag+('-verify' if release else '-lab')+'-unsigned.hap')
    second=stage/'recompiled.hap'
    info=read(stage/'comparison.json')
    log=(stage/'compile.log').read_text(encoding='utf-8')
    assert info['source']==digest(source) and info['source'] in log
    assert info['inputCount']==47 and len(re.findall('^.*: OK$',log,re.M))==47
    assert info['manifest']==digest(archive/'baseline'/('device'+tag+'.sha256'))
    assert info['log']==digest(stage/'compile.log') and not info['changes']
    assert all(text in log for text in ('TYPE CHECK SUCCESSFUL','BUILD SUCCESSFUL','No signingConfig found'))
    assert package(second,'release' if release else 'debug')['sha256']==info['new']
    verified=compare(first,second)
    assert info['original']==verified['originalSha256'] and info['new']==verified['rebuiltSha256']
    assert verified==read(stage/'checked.json')
    assert info['entries']=={k:dict(original=d,new=d) for k,d in verified['members'].items()}
    assert verified['sameMembers']==(20 if release else 21)
    print('PASS',tag,'repeat Hvigor build',verified['sameMembers'],'members and ZIP timestamps')


def check_dependencies(archive, source):
    """Prove which X automation changed before rewards and during the package-picker check."""
    import ast
    tests=archive/'tests'
    before=tests/'diagnostics'
    register=before/'failed-rewards11/before.py'
    terminal=before/'failed-terminal11c/before.py'
    assert digest(register)=='405c53dc0ffd0291d7a902f04c1a3c440616b82e853cb95e83757a70969559ba'
    assert digest(terminal)=='5c59cb97069eeb5636e83885b07d783e26df9455bff342c42096ceaf2096ea07'
    with ZipFile(source) as package:
        def tree(name):
            return ast.parse(package.read('erp-2/apps/harmony/tests/device_'+name+'.py'))
        def invoice_only(module):
            clerk,=[item for item in module.body if isinstance(item,ast.ClassDef) and item.name=='Clerk']
            clerk.body=[m for m in clerk.body if m.name not in ('rewards','select_reward')]
            return ast.dump(module)
        # The original normal editor scenario ran before the optional screenshot reader.
        # Compare the actual executed statements after resolving just that mode and the
        # pre-existing "reply fault" condition. The independent balance check never moves.
        old=ast.parse((before/'failed-postcommit11c/before.py').read_bytes())
        for replies in (False,True):
            class Paths(ast.NodeTransformer):
                def visit_If(self, node):
                    cond=ast.unparse(node.test)
                    choices={"getattr(driver.opts, 'visual', False)":False,
                             'visual':False,'not visual':True,'driver.opts.test_replies':replies}
                    if cond not in choices:
                        return self.generic_visit(node)
                    return self.visit(ast.Module(body=(node.body if choices[cond] else node.orelse),
                                                type_ignores=[])).body

                def visit_Assign(self, node):
                    if ast.unparse(node)=='visual = None':
                        return None
                    return self.generic_visit(node)

            def order_path(module):
                import copy
                fn,=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name=='exercise']
                return ast.dump(Paths().visit(copy.deepcopy(fn)))
            assert order_path(old)==order_path(tree('editor'))
        print('PASS normal editor and accessibility-based 503 checks match earlier driver')
        assert invoice_only(ast.parse(register.read_bytes()))==invoice_only(tree('register'))
        imports=[node for node in ast.walk(tree('bundle')) if isinstance(node,ast.ImportFrom)
                 and node.module=='device_terminal']
        assert [[name.name for name in node.names] for node in imports]==[['SHOP']]
        def constant(module):
            shop,=[ast.literal_eval(x.value) for x in module.body if isinstance(x,ast.Assign)
                   and any(isinstance(name,ast.Name) and name.id=='SHOP' for name in x.targets)]
            return shop
        assert constant(ast.parse(terminal.read_bytes()))==constant(tree('terminal'))=='本机偏好验证店'
        assert (tests/'terminal11-guard.log').read_text(encoding='utf-8').splitlines().count('OK')==2
    print('PASS earlier test scripts, unchanged invoice logic and shop used by the draft picker')


def check_staged(archive, source, version):
    required = {'tests/device_limits.py','tests/device_media.py','tests/device_notice.py','tests/device_update.py','tests/device_import.py','tests/device_export.py','tests/lab.py',
                'tests/rollout.py','tests/installation.py','tools/accept-device-wsl.sh','tools/run-lab-wsl.sh'}
    if version=='11':
        check_dependencies(archive,source)
    name = 'hdc'+version
    rows=(archive/'baseline'/(name+'.sha256')).read_text(encoding='utf-8').splitlines()
    found=[]
    with ZipFile(source) as z:
        for row in rows:
            expected,path=row.split('  ',1)
            assert path not in found and hashlib.sha256(z.read('erp-2/apps/harmony/'+path)).hexdigest()==expected,path
            found.append(path)
    log=(archive/'environment'/(name+'-check.txt')).read_text(encoding='utf-8').splitlines()
    assert log==[f+': OK' for f in found] and required<=set(found)
    print('PASS',name,len(rows),'device test inputs match source ZIP and staging')


def check_transfer(tests, version, trial, parts):
    expected = {}
    seen = set()
    for index in tests.glob('server2-'+version+'-*.json'):
        data=read(index)
        assert data['matched']==len(data['files']) and not seen.intersection(data['parts'])
        seen.update(data['parts'])
        for item in data['files'].values():
            name=item['path']
            assert not Path(name).is_absolute() and '..' not in Path(name).parts and name not in expected
            expected[name]=item
    assert seen==set(parts)
    for stage in parts:
        prefix=stage+(trial if stage=='render' else version)
        members={(p.relative_to(tests)).as_posix() for p in (tests/prefix).rglob('*')
                 if p.is_file() and not p.name.startswith('.')}
        assert members and members=={name for name in expected if name.startswith(prefix+'/')},prefix

    def recheck(name):
        item=expected[name]
        assert (tests/name).stat().st_size==item['bytes'] and digest(tests/name)==item['sha256'],name

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(recheck, sorted(expected)))
    print('PASS',version,len(expected),'emulator files and logs match transfer records')


def check_diagnostics(archive, expanded=False):
    """Keep failed attempts separate from the complete samples. Replay their original images."""
    from extra_evidence import brightness, visible
    tests=archive/'tests'
    folder=tests/'diagnostics'
    version='11' if expanded else '43'
    if expanded:
        # The original UI tree failed on a real, visible 500-row order. No attempt
        # below reached PUT. Preserve the change in the PLUS touch highlight as well.
        from PIL import Image
        for attempt,point in [('', '修改销售订单'),('b','增加'),('c','修改销售订单'),('d','Frame changed before input')]:
            name='postcommit11'+attempt
            dest=folder/('failed-'+name)
            log=(dest/(name+'.log')).read_text(encoding='utf-8')
            assert point in log.splitlines()[-1]
            rows=[s for s in (dest/'lab.log').read_text().splitlines() if s.startswith('ORDER_REPLY ')]
            assert rows[:2]==['ORDER_REPLY GET 200 503','ORDER_REPLY GET 200 200']
            assert rows[2:] and set(rows[2:])=={'ORDER_REPLY GET 200 200'}
            data=read(dest/name/'device.json')
            assert data['install']==read(tests/'candidate11/install.json') and not data['completed']
            assert visible(brightness(dest/name/'draft.jpeg'))
        assert digest(folder/'failed-postcommit11c/before.py')=='cc8e562140e2c2bbc9048adb2d9bae5062417dfefe4622ff4ceaf19848f92c9d'
        assert digest(dest/'before.py')=='bc2e6e7a1e83d61320b273529da39d29b59016156dd4b3bdce0f0ccf51b259cd'
        for part,active in [('qty5',True),('qty5-touch',False)]:
            with Image.open(dest/name/'vision'/(part+'.jpeg')) as frame:
                r,g,b=frame.convert('RGB').getpixel((605,1568))
                assert (r<210 and b>230) if active else min(r,g,b)>240
        print('PASS four interrupted 500-row editor runs, all before saving')
        from order_observer import verify_history
        interrupted=folder/'failed-postcommit11e'
        data=read(interrupted/'postcommit11e/device.json')
        assert not data['completed'] and data['checks'][-1]['screen']=='reconcile'
        assert digest(interrupted/'before.py')=='5ca7f25775f66e05735901c4abaf1c7232807a1f678c13bc361c4990583924b2'
        trace=[[fields[1],int(fields[2]),int(fields[3])]
               for line in (interrupted/'lab.log').read_text().splitlines()
               if line.startswith('ORDER_REPLY ') for fields in [line.split()]]
        verify_history(trace)
        assert (interrupted/'postcommit11e.log').read_text().endswith('AssertionError: Frame changed before input\n')
        early=read(interrupted/'postcommit11e/vision/reconcile.json')
        assert early['sha256']==digest(interrupted/'postcommit11e/reconcile.jpeg')
        assert any('Test service temporarily unavailable' in item['text'] for item in early['labels'])
        assert any('提交结果待核对' in item['text'] for item in early['labels'])
        assert visible(brightness(interrupted/'postcommit11e/vision/reconcile-touch.jpeg'))
        print('PASS interrupted after single write and preserved warning')
        earlier=folder/'raw-11/candidate11'
        for name in ['companyb','companyc']:
            lines=(earlier/(name+'.log')).read_text(encoding='utf-8').splitlines()
            assert lines[-1].endswith('Unexpected app state: 重新加载')
        for name in ['coldd','colde']:
            fault=read(earlier/(name+'.json'))
            assert fault==dict(samples=[],fault='Login absent',iteration=1)
        incomplete=read(folder/'failed-terminal11/terminal11/device.json')
        assert not incomplete['completed'] and [s['screen'] for s in incomplete['checks']]==['vendor','stored','separate','staff']
        assert incomplete['install']==read(tests/'candidate11/install.json')
        log=(folder/'failed-terminal11/terminal11.log').read_text(encoding='utf-8')
        assert 'PASS ledger changed manager restricted True' in log and 'Unexpected app state: 重新加载' in log
        label=(folder/'failed-rewards11/controls.txt').read_text(encoding='utf-8')
        assert "('测试鲜奶 库存 17 瓶', 'button'" in label and "('每单位积分', 'staticText'" in label
        assert (tests/'rewards11-guard.log').read_text(encoding='utf-8').splitlines().count('OK')==2
        print('PASS retained two interrupted company checks, two cold attempts with no sample, terminal restart and rewards control')
    else:
        observations=read(folder/'probe43/offline.json')
        assert observations['install']==read(tests/'candidate43/install.json')
        assert [s['visible'] for s in observations['samples']]==[True,False,True,True,True,True]
        for n,row in enumerate(observations['samples'],1):
            frame=brightness(folder/'probe43'/f'offline-{n}.jpeg')
            assert row==dict(iteration=n,visible=visible(frame),**frame)
        print('PASS independent six offline samples, including one dark screen')
        from rollout import history
        earlier=folder/'failed-update43j'
        assert digest(earlier/'before.py')=='0d216825ed1b2b2c49e0ab4e23dc1b788d0dfb1b431fc66bbd027c5ab232fc00'
        seq=history((earlier/'update43j/service.log').read_text(encoding='utf-8'))
        assert seq[-3:]==['low POST logout 200','low GET open 200','low POST logout 200']
        assert 'Expected both the second device login' in (earlier/'update43j.log').read_text(encoding='utf-8')
        paired=folder/'twin43'
        twin=read(paired/'samples.json')
        assert twin['install']==observations['install'] and len(twin['samples'])==12
        for seq,entry in enumerate(twin['samples'],1):
            assert entry['n']==seq and entry['mode']=='ABBA'[(seq-1)%4]
            assert entry['sync']>0 and 0<entry['ready']<entry['first']['ms']<entry['second']['ms']
            for key,kind in [('first','snapshot.jpeg'),('second','uitest.png')]:
                capture=entry[key]
                assert capture['file']==f'{seq:02}-'+kind
                frame=brightness(paired/capture['file'])
                assert all(capture[k]==value for k,value in frame.items())
                assert visible(frame)==capture['visible']==(seq>2)
        print('PASS 12 offline launches, 24 frames. Both methods found the same two dark screens')
    incidents={}
    for category in ['limits','update']:
        for dest in sorted(folder.glob('failed-'+category+version+'*')):
            stem=dest.name.removeprefix('failed-')
            last=(dest/(stem+'.log')).read_text(encoding='utf-8').strip().splitlines()[-1]
            denied=re.fullmatch(r'RuntimeError: Blank or dark frame: (\w+\.jpeg)',last)
            if denied:
                incidents[stem]=denied[1]
                frame=brightness(dest/stem/denied[1])
                assert not visible(frame) and frame['black']>=.2
            elif last=='RuntimeError: Unexpected app state: 重新加载':
                incidents[stem]='recovery'
            else:
                incidents[stem]='other'
            partial=dest/stem/'device.json'
            if partial.exists():
                assert not read(partial)['completed']
    minimum={'limits11':'recovery','update11':'cold.jpeg'} if expanded else {
        'limits43':'recovery','limits43b':'consent.jpeg','limits43c':'recovery',
        'update43':'cold.jpeg','update43d':'recovery','update43g':'cold.jpeg','update43h':'recovery','update43i':'cold.jpeg',
        **{'update43'+x:'offline.jpeg' for x in 'bcef'}}
    assert minimum.items()<=incidents.items()
    print('PASS',version,'earlier incomplete runs',incidents)


def check_launcher(archive, expanded):
    from extra_evidence import brightness, visible
    version,port,picture,files=('11','18084','900-launch11.jpeg',59) if expanded else ('43','18082','901-launch43.jpeg',25)
    tests=archive/'tests'
    script=(archive/('启动扩展联调.command' if expanded else '启动测试机2.command')).read_text(encoding='utf-8')
    log=(tests/('launch'+version+'.log')).read_text(encoding='utf-8')
    proof=(tests/('launcher'+version+'.txt')).read_text(encoding='utf-8')
    install=tests/('candidate'+version)/'install.json'
    receipt=read(install)
    assert digest(install) in script and receipt['installInputSha256'] in script
    assert 'StrictHostKeyChecking=yes' in script and '--check' in script
    assert str(receipt['updateTime']) in script and 'erp2_end_lease' in script
    assert 'Started '+receipt['bundle']+' on '+receipt['target'] in log
    assert 'PASS launcher syntax '+str(files)+' server files '+version in proof
    assert 'PASS emulator trusted page and clean login '+receipt['bundle']+' '+str(receipt['updateTime']) in proof
    assert proof.count('{"signup":true,"harmony":1}')==2
    assert 'x-erp-fixture: harmony-disposable' in proof and 'HTTP/1.1 200 OK' in proof
    actual=brightness(archive/'screens'/picture)
    assert visible(actual) and picture in proof and actual['sha256'] in proof
    assert 'PASS visible login and server capture SHA-256' in proof
    pid,=re.findall(r'Started server process \[(\d+)\]',log)
    for fragment in ['PASS lab process '+pid+' stopped','No WSL listener on '+port,
                     'reverse mapping absent','PASS temporary database destroyed, lab port and forwarding released']:
        assert fragment in proof.split('HTTP/1.1 200 OK')[-1],fragment
    start,stop=re.findall(r'^(\d+) (start|destroy) ([0-9a-f]{64})$',proof,re.M)
    assert int(start[0])<int(stop[0]) and start[1]=='start' and stop[1]=='destroy' and start[2]==stop[2]
    print('PASS',version,'real launcher, empty login, HTTP over WSL and Windows, shutdown and database disposal')


def check_device(archive, expanded):
    check_launcher(archive,expanded)
    from gallery import render
    from extra_evidence import brightness
    tests=archive/'tests'
    version,trial=('11','12') if expanded else ('43','42')
    tests_log=(tests/('picker'+version+'-ui.log')).read_text(encoding='utf-8')
    assert re.findall(r'^Ran (\d+) tests in .*\n\nOK$',tests_log,re.M)==['7' if expanded else '6','5']
    assert 'test_single_selection_local_browse' in tests_log
    assert (tests/('history'+version+'-guard.log')).read_text(encoding='utf-8').splitlines().count('OK')==2
    alert_log=(tests/('alerts'+version+'-server2.log')).read_text(encoding='utf-8')
    for group,frame in [('import','limit'),('limits','no-camera')]+([('bundle','limit')] if expanded else []):
        expected=digest(tests/(group+version)/(frame+'.jpeg'))
        assert re.search('PASS '+group+version+'[a-z]* '+frame+' '+expected+' logout correctly negative',alert_log)

    parts=['candidate','render','import','export','postcommit','update','media','notice','limits']
    if expanded:
        parts.extend(['invoice','rewards','terminal','bundle','delayed'])
    check_transfer(tests,version,trial,parts)
    check_diagnostics(archive, expanded)
    log=(tests/('update'+version+'.log')).read_text(encoding='utf-8').splitlines()
    assert log.count('Confirmed aa StartMode: Cold')==3
    assert 'PASS offline / reconnect / active and cold 426 / two sign-ins / no posting / mapping removed' in log
    pacing=[s.split()[-1] for s in log if s.startswith('Returned to Home for 5 seconds after ')]
    assert pacing in ([],['active','cold'])
    print('PASS',version,'3 cold starts, 426 after resume and cold launch. Five-second Home pauses',pacing)
    assert (tests/('system'+version+'.csv')).is_file()
    negatives=(tests/('negative'+version+'.txt')).read_text(encoding='utf-8').splitlines()
    assert len(negatives)==19 and all(s.startswith('PASS rejected copy '+version+' ') for s in negatives[:-1])
    assert negatives[-1]=='PASS 18 supplementary evidence checks '+version
    from rollout import history
    fixture=tests/('updateSelf'+version)
    assert history((fixture/'service.log').read_text(encoding='utf-8'))==read(fixture/'events.json')
    name='candidate'+version
    out=tests/name
    record=read(SNAPSHOT.parent/'expanded/checks.json' if expanded else SNAPSHOT)
    lab=record['hap' if expanded else 'lab']
    release=record['releaseRehearsal']
    for meta,mode in [(lab,'debug'),(release,'release')]:
        checked=package(archive/'build'/meta['file'],mode)
        assert all(checked[key]==meta[key] for key in ('sha256','bytes','file'))
    install=read(out/'install.json')
    assert read(out/'cold.json')['install']==install and install['installInputSha256']==lab['sha256']
    cold=cold_samples(out/'cold.json',lab['sha256'] if expanded else lab['file'])
    assert cold['samples']==cold['visible']==50
    assert cold==(record['device']['cold'] if expanded else record['cold'])
    trial_dir=tests/('render'+trial)
    report=rehearsal(trial_dir,release,expanded=expanded)
    assert report['visible']==report['samples']==50
    for key in ('readyMs','visible','samples','reportSha256'):
        assert record['offlineRendering'][key]==report[key]
    defaults=read(trial_dir/'render.json')['samples']
    for n in [1,10,20,30,40,50]:
        assert brightness(trial_dir/f'launch-{n:02d}.png')==defaults[n-1]['frame']
    directories=['menus','roles','trade','editor','company','recovery']+(['retail'] if expanded else [])
    for group in directories:
        frames=read(out/group/'frames.json')
        actual={p.name for p in (out/group).glob('*.jpeg')}
        assert actual==set(frames) and all(brightness(out/group/n)==frames[n] for n in actual),group
    # Rebuild only in memory. This also recomputes workbook, receipt, PSS and independent ledger checks.
    page,count,artifact=render(archive,name,expanded,tests/'additional.json')
    assert artifact==lab['file'] and count==(182 if expanded else 133)
    assert page==(archive/'设备验收图册.html').read_text(encoding='utf-8')
    if expanded:
        assert 'tests/postcommit11/vision/qty5.jpeg' in page
        assert page.count('tests/postcommit11/vision/')==6
    assert page.count('"witness": [')>=6 and '补充画面' in page
    assert (tests/'gallery-check.txt').read_text(encoding='utf-8').count(f' {count} screens')==3
    print('PASS',artifact,count,'frames, installation and cold starts')


def check_huawei(archive):
    from urllib.parse import urlsplit
    docs=(archive/'docs/content').rglob('harmony*.md')
    urls={url for article in docs for url in re.findall(r'\]\((https://developer\.huawei\.com/[^)\s]+)\)',article.read_text(encoding='utf-8'))}
    with (archive/'environment/huawei-pages.csv').open(encoding='utf-8-sig',newline='') as f:
        refs=list(csv.DictReader(f))
    assert len(urls)==len(refs)==50 and urls=={r['华为官方链接'] for r in refs}
    for row in refs:
        first=urlsplit(row['华为官方链接'])
        dest=urlsplit(row['最终路径'])
        assert dest.hostname=='developer.huawei.com' and dest.scheme=='https' and row['HTTP']=='200'
        assert first.path.rstrip('/').split('/')[-1].lower()==dest.path.rstrip('/').split('/')[-1].lower()
        assert row['页面一级标题'].strip() and row['访问时间 UTC'].endswith('Z')
    sdk=archive/'docs/static/harmony/sdk.csv'
    with sdk.open(encoding='utf-8-sig',newline='') as f:
        entries=list(csv.reader(f))[1:]
    assert len(entries)==180 and max(int(r[2]) for r in entries)==18
    assert any(r[1]=='RdbStore.executeSql' and r[2]=='9' for r in entries)
    print('PASS',len(urls),'official document headings and',len(entries),'SDK records')


def check_reader(root):
    from handbook import CHECKLIST, FILENAME, Links, form, inventory, PAGES, receipts
    contents=(root/FILENAME).read_text(encoding='utf-8')
    assert receipts(root) in contents
    assert form() in contents and digest(CHECKLIST)==digest(root/'真机验收单.md')
    for expanded in (False,True):
        assert inventory(root,expanded) in contents
    links=Links()
    links.feed(contents)
    links.close()
    for name,_ in PAGES.values():
        assert name in links.ids and any(key.startswith(name+'/') for key in links.ids)
    assert all(item[1:] in links.ids for item in links.refs if item.startswith('#'))
    for file in (root/'README.md',root/'扩展联调/README.md',root/'docs/工程复验.md',root/'review/README.md'):
        for name in re.findall(r'\]\(([^)]+)\)',file.read_text(encoding='utf-8')):
            if not name.startswith('http'):
                path=(file.parent/name.split('#')[0]).resolve()
                assert path.is_relative_to(root) and path.exists(),name
    log=(root/'tests/handbook.txt').read_text(encoding='utf-8')
    assert log.count('navigation, 5 articles')==4 and '4 rejected samples and print, no network' in log
    assert '29 complete printed hardware checks' in log
    print('PASS offline navigation, both package summaries and blank field checklist')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    cli=parser.add_mutually_exclusive_group()
    cli.add_argument('--manifest-only',action='store_true',help='No external packages required')
    cli.add_argument('--reviews-only',action='store_true')
    cli.add_argument('--before-manifest',action='store_true',help='For the archive author prior to sealing')
    args=parser.parse_args()
    if not __debug__:
        parser.error('Assertions required')
    root=args.archive.resolve()
    integration=root/'扩展联调'
    if args.manifest_only:
        return check_manifest(root)
    for folder,expanded in ((root,False),(integration,True)):
        check_reviews(folder,expanded)
    if args.reviews_only:
        return
    if not args.before_manifest:
        check_manifest(root)
    from audit_reruns import audit
    from mobile_contract import validate
    validate(read(root/'baseline/native-mobile.json'),read(root/'build/43-lab-unsigned.json'))
    check_huawei(root)
    sources=[check_source(x,x==integration) for x in (root,integration)]
    for i,(archive,pair) in enumerate(((root,('43','42')),(integration,('exp11','exp12')))):
        check_staged(archive,sources[i],'11' if i else '43')
        for mode,tag in enumerate(pair):
            check_rebuild(archive,sources[i],tag,bool(mode))
    from check_thermal import both
    both(root,*sources)
    assert audit(root,*sources)==read(root/'tests/recheck-supplement.json')
    check_device(root,False)
    check_device(integration,True)
    check_reader(root)
    print('PASS two test builds and two offline rehearsals. No physical device attestation.')


if __name__=='__main__':
    main()
