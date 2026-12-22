"""Cross-check the two disposable deployments and the reruns made at the date boundary.

Use the primary project to check the whole archive. Read-only unless --out is supplied.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

from audit_expanded import run as audit_extensions
from acceptance import chinese, digest, package, read

ROOT = Path(__file__).resolve().parents[3]


def require(value, context):
    if not value:
        raise ValueError(context)


def lines(path):
    return path.read_text(encoding='utf-8-sig').splitlines()


def compare_server(folder, name, archive, count, suites, tests):
    refs = dict()
    for row in lines(folder/'baseline'/f'{name}-gate.sha256'):
        checksum, path = row.split()
        require(path.startswith('apps/server/') and path not in refs, path)
        refs[path] = checksum
    with ZipFile(archive) as z:
        code = [k for k in z.namelist() if k.startswith('erp-2/apps/server/') and not k.endswith('/')]
        require(len(code) == len(refs) == count, name)
        for item in code:
            require(hashlib.sha256(z.read(item)).hexdigest() == refs[item[6:]], item)
    expected = [p + ': OK' for p in refs]
    checks = lines(folder/'environment'/f'{name}-gate-check.txt')
    require(checks[1:] == expected, checks[0])
    if name == 'server41':
        runtime = [r for r in expected if '/erp/' in r or '/local.py' in r]
        for stage in ('launcher', 'checks'):
            require(lines(folder/'environment'/f'fixture-gate-{stage}.txt')[1:] == runtime, stage)
        old = {s.split()[1]:s.split()[0] for s in lines(folder/'baseline/server39.sha256')}
        require(old.keys() == refs.keys() and [k for k in refs if old[k] != refs[k]] ==
                ['apps/server/erp/config.py','apps/server/erp/demo.py','apps/server/erp/main.py',
                 'apps/server/tests/test_people.py'], 'unexpected backend delta')
    log = folder/'tests'/f'{name}-gate.log'
    text = log.read_text()
    require(text.startswith(refs['apps/server/erp/demo.py']+'  ') and 'PostgreSQL) 18.6' in text, name)
    groups = re.findall(r'^tests\.(test_\w+)$', text, re.M)
    results = re.findall(r'^Ran (\d+) tests? in [\d.]+s\n\nOK$', text, re.M)
    require(len(results) == len(groups) == len(set(groups)) == suites and sum(map(int,results)) == tests, name)
    require(not re.search(r'^(FAIL|ERROR|Traceback)',text,re.M), name)
    serial = '43' if name=='server41' else '11'
    guard_log = folder/'tests'/f'emulator-guards{serial}-server2.log'
    guards = lines(guard_log)
    require(guards[-1] == 'OK' and guards[-3].startswith('Ran 5 tests ') and
            len([v for v in guards if v.endswith(' ... ok')]) == 5 and
            any(v.startswith('test_launcher_accepts_only_exact_emulator_label ') for v in guards),'emulator guards')
    retry = lines(folder/'tests/lab-recovery.txt')
    cases = [r.split()[0] for r in retry if r.startswith('test_')]
    expected_cases = ['test_interrupt','test_no_retry_when_cleanup_fails','test_one_retry','test_stop_after_second_timeout']
    require(cases == expected_cases and retry[-1] == 'OK' and retry[-3].startswith('Ran 4 tests ') and
            sum(r == 'ok' or r.endswith(' ... ok') for r in retry) == 4 and
            sum(r.startswith('Unready lab removed.') for r in retry) == 2, 'fixture recovery')
    return dict(files=count, groups=suites, tests=tests, emulatorGuards=5, guardsSha256=digest(guard_log), labRecovery=4, logSha256=digest(log),
                manifestSha256=digest(folder/'baseline'/f'{name}-gate.sha256'))


def calendar(folder, name):
    result = {}
    for row in lines(folder/'tests'/name):
        m = re.fullmatch(r'PASS (\d{4}-\d\d-\d\d) docs (\d+) posted sales (\d+) maximum final receivable '
                         r'(\d+\.\d\d) of 8000, rerun unchanged (.+)', row)
        require(m, row)
        day, docs, sales, debt, term = m.groups()
        require(day not in result and 0 < int(sales) <= int(docs) and float(debt) <= 8000, row)
        require(term == ('valid new trial for historical date' if day == '2024-02-29' else 'original term'), row)
        result[day] = dict(docs=int(docs), postedSales=int(sales), maxDue=debt)
    require(set(result) == {f'2026-12-{d:02}' for d in (1,5,*range(16,23))} |
            {'2026-01-01','2024-02-29'}, 'calendar dates')
    require(result['2026-12-22'] == dict(docs=335,postedSales=287,maxDue='3985.34'), 'calendar rollover')
    return result


def weak(folder, name):
    root = folder/'tests'/name
    d = read(root/'browserweak.json')
    require(chinese(d) == 20, name)
    require(not d['failures'] and len(set(d['passed'])) == 4 and d['routes'] == ['/docs/sale_order'], name)
    require(len(set(d['calls'])) == 13 and set(d['calls']) - set(d['successful']) == {'PUT /docs/{ref}'}
            and len(d['successful']) == 12, 'lost write acknowledgement')
    m = d['weak']
    require(m['elapsedMs'] >= m['delayMs'] == 15003 and m['failedReads'] == 3 and
            m['reads'] == [200,200] and m['updates'] == [200], name)
    for state,qty,total in [('before',1,1500),('after',2,1503)]:
        require(m[state] == dict(lines=500,qty=qty,total=total,stock=17,due=0,version=qty), state)
    images = {}
    for screen in ('retry-detail','stale-editor','uncertain-update'):
        file = root/f'browser-{screen}.png'
        require(file.read_bytes().startswith(b'\x89PNG\r\n\x1a\n') and file.stat().st_size > 1000, screen)
        images[screen] = digest(file)
    require(len(set(images.values())) == 3, 'screens')
    return dict(elapsedMs=m['elapsedMs'], reportSha256=digest(root/'browserweak.json'), images=images)


def replay(out):
    record = out/'build/39-lab-unsigned.hap'
    package(record,'debug')
    bundle = read(record.with_suffix('.json'))
    reports = ['browser','browserparity','integration','parity','roles']
    before, after = [{k:read(out/'tests'/stage/(k+'.json')) for k in reports}
                     for stage in ['reference39','reference39b']]
    for data in [before, after]:
        ui = data['browser']
        require(not ui['failures'] and len(ui['passed']) == 114 and len(set(ui['routes'])) == 43 and
                len(set(ui['successful'])) == 80 and len(ui['routeTemplates']) == 23, 'UI')
        ui.pop('browserMetrics')
        api = data['integration']
        api.pop('updatedAt')
        require(api['methods'] == len(api['success']) == 81 and min(api['success'].values()) > 0 and
                set(api['success']) - set(ui['successful']) == {'GET /health'}, 'methods')
        require(len(api['sheets']) == 8 and api['negative'] ==
                [['POST /members',403],['POST /cash',422]], 'integration')
        for sheet in api['sheets']:
            require(sheet.pop('bytes') > 4000, sheet['route'])
        parity = data['parity']
        require(parity['hybrid'] == bundle['rawfile_sha256']['app.js'], 'HAP Web')
        require(parity['before'] == parity['after'] == dict(main=81,other=3,customer=3788,
                supplier=1392,cash=820,printed=0), 'ledger')
        require(len(parity['rows']) == 81 and sum(r['fields'] for r in parity['rows']) == 252, 'fields')
        for row in parity['rows']:
            require(row.pop('hybrid') == row.pop('control') and row['characters'] >= 2, row['path'])
    require(before == after, 'unexpected differences in captured flows')
    for tag in ('reference39c','reference39d','reference41','reference41g','reference43'):
        root = out/'tests'/tag
        latest = {k:read(root/(k+'.json')) for k in reports}
        for key in ('browser','browserparity'):
            require(chinese(latest[key]) == 20, tag)
            latest[key].pop('chinese')
        latest['browser'].pop('browserMetrics')
        latest['integration'].pop('updatedAt')
        for sheet in latest['integration']['sheets']:
            require(sheet.pop('bytes') > 4000, sheet['route'])
        for row in latest['parity']['rows']:
            require(row.pop('hybrid') == row.pop('control'), row['path'])
        require(latest == after, 'different coverage after enabling Chinese fonts')
    revised = read(out/'build/41-lab-unsigned.json')
    require([k for k,v in bundle['rawfile_sha256'].items() if revised['rawfile_sha256'][k] != v] ==
            ['app.css'], 'unexpected changes in the new Web build')
    bundle = read(out/'build/43-lab-unsigned.json')
    require(bundle['rawfile_sha256'] == revised['rawfile_sha256'], 'unexpected Web change in download patch')
    log = lines(root/'reference43.log')
    for name,checksum in bundle['rawfile_sha256'].items():
        require(checksum+'  entry/src/main/resources/rawfile/'+name in log, name)
    require('ℹ pass 45' in log and 'OK' in log, 'test suites')
    return dict(sameAssets=len(bundle['rawfile_sha256']), cjkRuns=5, distinctChineseGlyphs=20, routes=43, uiChecks=114, api=81, comparisons=81,
                fields=252, reports={k:digest(root/(k+'.json')) for k in reports})


def build_check(base, name, mode, preview=None):
    hap = base/'build'/f"{name}-{'lab' if mode == 'debug' else 'verify'}-unsigned.hap"
    info = package(hap, mode)
    files = lines(base/'baseline'/f'device{name}.sha256')
    summary = read(base/'environment'/f'{name}-comparison.json')
    expected = (['entry/src/main/resources/rawfile/app.js'] if name in ('exp11','exp12') else
                ['entry/src/main/ets/core/Transport.ets','entry/src/main/ets/device/Files.ets'])
    require(summary['currentHap'] == info['sha256'] and summary['changedWebFiles'] ==
            (['app.js'] if name in ('exp11','exp12') else []) and sorted(summary['changedSources']) == expected, name)
    require(summary['sources'] == digest(base/'baseline'/f'device{name}.sha256') and len(files)==47, name)
    if preview:
        browser = lines(base/'baseline'/f'browser{name}.sha256')
        require(len(browser) == 14 and all(row in files for row in browser[:10]), name+' lab')
        files += browser
        root = base/'tests'/preview
        proofs = read(root/'checks.json')
        require(proofs['hapSha256'] == info['sha256'] and len(proofs['files']) == 13, name+' preflight')
        require(sum(f['pages'] for f in proofs['files']) == proofs['pages'] == 52, 'preflight pages')
        for pdf in proofs['files']:
            file = pdf['file']
            require(file == Path(file).name and pdf['sha256'] == digest(root/file), 'PDF: '+file)
    else:
        evidence = lines(base/'tests'/f'{name}-distribution.txt')
        require('PASS release guards' in evidence and 'verify-app exit 1' in evidence and
                any('signature not found' in row for row in evidence), 'rehearsal policy')
    confirmed = lines(base/'environment'/f'device{name}-check.txt')[1:]
    require(confirmed == [s.split()[1]+': OK' for s in files], name+' inputs')
    return dict(hap=info['sha256'], checkedFiles=len(files), preview=preview)


def lab_replies(base, tag):
    folder=base/'tests'/('serverAck'+tag)
    proof=read(folder/'browserserverAck.json')
    record=proof['ack']
    require(not proof['failures'] and chinese(proof)==20 and 'PUT /docs/{ref}' in proof['calls'], 'Order exercise')
    require(record['before']==dict(lines=500,qty=1,total=1500,stock=17,due=0,version=1) and
            record['after']==dict(lines=500,qty=6,total=1515,stock=17,due=0,version=2), 'Readback')
    rows=[['GET',200,503],['GET',200,200],['GET',200,200],['PUT',200,503]]
    require(record['replies']==rows and record['final']==rows+[['GET',200,200]]*2, 'Unexpected network attempts')
    expected=['ORDER_REPLY '+' '.join(map(str,r)) for r in record['final']+[['GET',200,200]]]
    require([line for line in lines(folder/'lab.log') if line.startswith('ORDER_REPLY ')]==expected, 'Service trace')
    require(lines(base/'tests/receipt-scenario-tests.log')[-1]=='OK','Failed fixture self-test')
    files=lines(base/'baseline'/f'serverAck{tag}.sha256')
    require(len(files)==11 and [row.split()[1]+': OK' for row in files]==
            lines(base/'environment'/f'serverAck{tag}-check.txt'), 'Device test environment')
    return dict(record, browser=digest(folder/'browserserverAck.json'), service=digest(folder/'lab.log'))


def menu_comparisons(root, base, build, earlier, tag, count):
    roles = {r[1]:['/', *r[5].split()] for r in list(csv.reader(lines(base/'menus.csv')))[1:]}
    folder = root/'tests'/tag
    data = read(folder/'staff.json')
    check = read(folder/'browserstaff.json')
    require(len(roles)==7 and roles==data['menu'], 'Seven role menus')
    require(chinese(check)==20 and not check['failures'] and check['passed']==[
        f'{count} role, viewport and route comparisons, original Web and HAP assets'], 'Staff result')
    require(data['before']==data['after']==dict(main=81, other=3, customer=3788, supplier=1392, cash=820, printed=0),
            'Staff checks changed the ledger')
    require(read(root/'tests'/earlier/'parity.json')['control']==data['control'], 'Original Web bundle')
    file=root/'build'/f'{build}-lab-unsigned.hap'
    package_info=package(file, 'debug')
    hashes=read(file.with_suffix('.json'))['rawfile_sha256']
    require(data['hybrid']=={k:hashes[k] for k in ('app.js','app.css')}, 'Staff assets')
    sizes=((390,844),(1366,900))
    wanted={(role,w,h,link) for role,links in roles.items() for w,h in sizes for link in links}
    observed={(r['role'],r['width'],r['height'],r['path']) for r in data['rows']}
    require(wanted==observed and len(wanted)==len(data['rows'])==count, 'Missing route or repeated viewport')
    summary={}
    for role in roles:
        cells=[r for r in data['rows'] if r['role']==role]
        for r in cells:
            require(re.fullmatch('[0-9a-f]{64}',r['control']) and r['control']==r['hybrid'], 'Client mismatch')
            require(r['characters']>=2 and r['fields']>=0 and r['actions']>=0, 'Missing business view')
            require(all(v=='独立窗口' and r['path']=='/retail' for v in r['browserOnly']), 'Unexpected Web control')
            require(set(r['extras']) <= {'扫码','卡片','表格','管理分类','员工身份','经营概览'}, 'Unexpected app control')
        summary[role]=dict(comparisons=len(cells), fields=sum(r['fields'] for r in cells),
                           actions=sum(r['actions'] for r in cells))
    return dict(entries=summary, comparisons=count, fields=sum(r['fields'] for r in data['rows']),
                actions=sum(r['actions'] for r in data['rows']), hap=package_info['sha256'],
                staffSha256=digest(folder/'staff.json'), browserSha256=digest(folder/'browserstaff.json'))

def layout_checks(root, base, build, tag, n, targets):
    sizes=[[320,540],[390,325],[600,780],[760,300],[899,680],[900,680],[1024,690],[1366,800]]
    menu=next(r[5].split() for r in list(csv.reader(lines(base/'menus.csv')))[1:] if r[1]=='owner')
    path=root/'tests'/('layouts'+tag)
    data=read(path/'layouts.json')
    ui=read(path/'browserlayouts.json')
    require(data['routeList']==['/','/more',*menu] and data['sizes']==sizes,'Missing layout route or extent')
    require(data['before']==data['after']==dict(main=81, other=3, customer=3788, supplier=1392, cash=820, printed=0),
            'Layout checks changed the ledger')
    report=read(root/'build'/(build+'-lab-unsigned.json'))
    require(data['hybrid']=={key:report['rawfile_sha256'][key] for key in ('app.js','app.css')},'Layout assets')
    wanted=[(route,w,h) for route in ['/login',*data['routeList']] for w,h in sizes]
    require(len(wanted)==n and [(r['route'],r['width'],r['height']) for r in data['rows']]==wanted,'Layout rows')
    for row in data['rows']:
        require(not row['faults'] and row['targets']>0 and 0<=row['overflow']<=2, row['route']+' layout')
    require(sum(r['targets'] for r in data['rows'])==targets,'Hit count')
    require(chinese(ui)==20 and not ui['failures'] and ui['passed']==[
        f'{n} layout checks, {targets} visible control hit tests, ledger unchanged'], 'Layout exercise')
    return dict(sizes=sizes,rows=n,targets=targets,layouts=digest(path/'layouts.json'),
                browser=digest(path/'browserlayouts.json'),hap=report['sha256'])


def audit(out, primary, integration):
    require(__debug__, 'Do not run with python -O')
    more = out/'扩展联调'
    first = compare_server(out,'server41',primary,33,6,106)
    second = compare_server(more,'server54',integration,97,36,308)
    first['packages'] = [build_check(out,'43','debug','proofs43'),build_check(out,'42','release')]
    second['packages'] = [build_check(more,'exp11','debug','proofs11'),build_check(more,'exp12','release')]
    days = calendar(out,'calendar-main02.log')
    require(days == calendar(more,'calendar-ext02.log'), 'differing calendar snapshots')
    first['serviceReplies']=lab_replies(out,'43')
    second['serviceReplies']=lab_replies(more,'11')
    first['weakRead'] = weak(out,'weak43')
    second['weakRead'] = weak(more,'weak11')
    web = ROOT/'docs/static/harmony'
    first['staff'] = menu_comparisons(out,web,'43','reference43','staff43',250)
    second['staff'] = menu_comparisons(more,web/'expanded','exp11','accept16','staff11',342)
    first['layouts'] = layout_checks(out,web,'43','43',208,2074)
    second['layouts'] = layout_checks(more,web/'expanded','exp11','11',296,3246)
    second['extra'] = audit_extensions(more)
    sdk = out/'environment/api-levels-180.csv'
    rows = list(csv.reader(lines(sdk)))[1:]
    require(len(rows) == len({(r[0],r[4]) for r in rows}) == 180 and max(int(r[2]) for r in rows) == 18
            and digest(sdk) == digest(ROOT/'docs/static/harmony/sdk.csv'), 'API declaration mismatch')
    return dict(primary=first,integration=second,dates=days,replay=replay(out),sdkDeclarations=len(rows))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--primary',type=Path)
    parser.add_argument('--integration',type=Path)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    result = audit(args.archive, args.primary or args.archive/'source/erp2-harmony-source.zip',
                   args.integration or args.archive/'扩展联调/source/erp2-harmony-integration-source.zip')
    if args.out:
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('PASS both server source sets, 414 backend tests, 22 date checks, 10 emulator guards, '
          'two dropped reads and writes, two post-commit HTTP 503 replays, 592 staff comparisons, 504 layout samples, main replay, four HAPs, 26 PDFs, 91 export permissions, two delayed downloads, six 20000-row exports and 180 SDK declarations')
