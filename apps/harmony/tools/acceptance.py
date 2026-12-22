"""Publish small, anonymized metrics only after comparing actual lab records, packages and their hashes."""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import zipfile

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parents[1]
SNAPSHOT = ROOT / 'docs/static/harmony/checks.json'


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def package(path, mode):
    report = read(path.with_suffix('.json'))
    assert report['file'] == path.name and report['sha256'] == digest(path)
    assert report['bytes'] == path.stat().st_size and report['profile']['buildMode'] == mode
    assert report['profile']['debug'] is (mode == 'debug')
    assert not report['signatureChecked']
    with zipfile.ZipFile(path) as z:
        for name, value in report['rawfile_sha256'].items():
            assert hashlib.sha256(z.read('resources/rawfile/' + name)).hexdigest() == value
        assert hashlib.sha256(z.read('ets/modules.abc')).hexdigest() == report['abc_sha256']
    return {key:report[key] for key in ('file','profile','sha256','bytes','signatureChecked','permissions')}


def device_run(folder, hap, menus=None, trade=False, company=False, recovery=False, editor=False):
    report = read(folder / 'device.json')
    frames = read(folder / 'frames.json')
    assert report['completed'] and report['bundle'] == 'com.erp2.harmony.lab'
    assert len(report['checks']) == len(frames)
    ids = [row['screen'] for row in report['checks']]
    for row in report['checks']:
        f = row['image']
        assert row['screen']+'.jpeg' == f and Path(f).name == f
        assert digest(folder / f) == frames[f]['sha256']
        assert frames[f]['black'] < .20 and frames[f]['ink'] > .001
    result = dict(hap=hap, screens=ids, captureHashes={k:v['sha256'] for k,v in frames.items()},
                  screenCount=len(ids), runSha256=digest(folder / 'device.json'))
    if editor:
        assert ids == ['draft','editor','changed','saved','logout']
        history = read(folder/'ledger.json')
        assert 0 < history['observedOpenMs']
        assert history['before']['version'] < history['after']['version']
        for when,amount,qty in [('before',1500,1),('after',1515,6)]:
            state = history[when]
            assert state['status'] == 'draft' and state['prints'] == 0 and state['lines'] == 500
            assert Decimal(state['firstQty']) == qty and Decimal(state['total']) == amount
        result.update(order=history, ledgerSha256=digest(folder/'ledger.json'))
    elif recovery:
        assert ids == ['unsaved','restarted','isolated','restored','guard','editing','discarded','empty','logout']
        history = read(folder/'ledger.json')
        assert [item['stage'] for item in history] == ['before','unsaved','isolated','restored','after']
        for item in history:
            for key,amount in (('original',17),('other',0)):
                assert item[key]['serverDocs'] == (1 if key == 'original' else 0)
                assert Decimal(item[key]['qty']) == amount
        result.update(recoveryLedger=history, ledgerSha256=digest(folder/'ledger.json'))
    elif company:
        assert ids == ['invite','joined','second-menu','owner','first-menu','blocked','choose','reopened',
                       'restored-sales','logout']
    elif trade:
        assert ids == ['draft','approved','sale-new','sale','receipt-confirm','receipt-done','preview',
                       'return-new','return','refund-confirm','refund-done']
        ledger = read(folder / 'ledger.json')
        amount = Decimal('45.75')
        target = [('seed',17,0,0),('approved',17,0,0),('sale',14,amount,0),('receipt',14,0,amount),
                  ('return',17,-amount,amount),('refund',17,0,0)]
        assert len(ledger) == len(target)
        for row, (stage, stock, due, funds) in zip(ledger,target):
            assert row['stage'] == stage and Decimal(row['stock']) == stock
            assert Decimal(row['receivable']) == due and Decimal(row['funds']) == funds
            if stage not in ('seed','approved'):
                assert Decimal(row['total']) == amount and row['prints'] == 0
                assert row['settled'] is (stage in ('receipt','refund'))
                assert row['type'] == ('sale' if stage in ('sale','receipt') else 'sale_return')
        result.update(ledger=ledger,ledgerSha256=digest(folder/'ledger.json'))
    elif menus is not None:
        actual = read(folder / 'menus.json')
        browser = menus
        tabs = {'home':'首页','docs':'单据','create':'开单','stock':'库存','more':'更多','products':'商品','cash':'资金'}
        assert set(actual) == set(browser) and len(actual) == 7
        for role, menu in actual.items():
            assert menu['logout'] and menu['links'] == browser[role]['links']
            assert menu['tabs'] == [tabs[t] for t in browser[role]['tabs']]
        result.update(roles=actual)
    else:
        assert len(set(ids)) == len(ids) and {'login','home','settings','moves','more','logout'} <= set(ids)
        assert len(ids) >= 38 and len([tag for tag in ids if tag.endswith('-new')]) == 10
    return result


def cold_samples(path, hap):
    data = read(path)
    rows = data['samples']
    assert len(rows) >= 20 and 'fault' not in data
    for col in ('TotalTime','Interactive'):
        values = sorted(item[col] for item in rows)
        assert data[col] == dict(p50=statistics.median(values),p95=values[math.ceil(.95*len(rows))-1],max=max(values))
    for row in rows:
        pixels = row['pixels']
        assert pixels['visible'] is True and 0 <= pixels['black'] < .20 and .015 < pixels['blue'] <= 1
        assert row['Interactive'] > 0 and row['TotalTime'] > 0
    seen = sum(row['pixels']['visible'] for row in rows)
    assert seen == len(rows)
    return dict(hap=hap, samples=len(rows),visible=seen, rebuildsInFinalProcess=sum(r.get('rebuilds',0) for r in rows),
                processRecoveries=sum(r.get('processRecovery',0) for r in rows),
                totalMs=data['TotalTime'],loginMs=data['Interactive'],sha256=digest(path))


def rehearsal(folder, release, *, expanded=False):
    path = folder/'render.json'
    data = read(path)
    expected = 'com.erp2.harmony.integration.verify' if expanded else 'com.erp2.harmony.verify'
    assert data['package'] == release['profile']['bundleName'] == expected
    assert data['installInputSha256'] == release['sha256'] and data['removed']
    rows = data['samples']
    assert [row['launch'] for row in rows] == list(range(1,51))
    values = sorted(item['Ready'] for item in rows if item['Ready'])
    assert data['p50'] == statistics.median(values)
    assert data['p95'] == values[math.ceil(0.95*len(values))-1] and data['maximum'] == max(values)
    for row in rows:
        frame = row['frame']
        visible = frame['black'] < 0.2 and frame['ink'] > 0.001
        assert row['passed'] == bool(row['cold'] and row['Ready'] and row['TotalTime'] and visible)
        if row['launch'] == 1 or not row['launch']%10 or not row['passed']:
            assert digest(folder/f"launch-{row['launch']:02d}.png") == frame['sha256']
        if not visible:
            assert digest(folder/f"late-{row['launch']:02d}.png") == row['after1500ms']['sha256']
    assert data['successful'] == sum(row['passed'] for row in rows)
    return dict(file=release['file'],surface=data['surface'],samples=len(rows),
                visible=data['successful'],readyMs=dict(p50=data['p50'],p95=data['p95'],max=data['maximum']),
                reportSha256=digest(path))


def scale_results(path):
    log = path.read_text(encoding='utf-8')
    assert 'PASS 10001 documents rejected with 413' in log
    assert 'ORDERS 10000 ' in log and 'PRODUCTS ready 20000' in log
    for kind in ('products','parties'):
        assert [int(n) for n in re.findall('^IMPORT '+kind+r' (\d+) ',log,re.M)] == [1,5001,10001,15001]
    reports = {kind:json.loads(raw) for kind,raw in re.findall(r'^PASS (\w+) (\{.+\})$',log,re.M)}
    assert {k:v['rows'] for k,v in reports.items()} == dict(stock=20000,parties=20000,docs=10000,sales=20000,statement=10002)
    for item in reports.values():
        assert 0 < item['seconds'] < 90 and 0 < item['bytes'] < 24*1024*1024
        assert re.fullmatch('[0-9a-f]{64}',item['sha256'])
    return dict(reports=reports,overLimitStatus=413,sourceSha256=digest(path))


def workbook(folder):
    memory = read(folder / 'volume-memory.json')
    samples = [row[1] for row in memory['samples']]
    assert len(samples) == memory['count']
    assert max(samples) == memory['peakKiB'] and statistics.median(samples[:3]) == memory['baselineKiB']
    assert round((max(samples)-memory['baselineKiB'])/1024,2) == memory['observedDeltaMiB']
    path = folder / 'volume-emu.xlsx'
    checked = (folder / 'volume-emu.txt').read_text()
    assert str(path.stat().st_size) in checked and digest(path) in checked
    assert 'PASS 20000 distinct products and all literal notes' in checked
    return dict(bytes=path.stat().st_size,sha256=digest(path),rows=20000,
                mainProcess={k:memory[k] for k in ('peakKiB','baselineKiB','count','observedDeltaMiB')})


def paired_export(folder, memory_name, workbook_name, proof):
    path = folder / workbook_name
    checked = path.with_suffix('.txt').read_text(encoding='utf-8')
    assert 'PASS 20000 distinct products and all literal notes' in checked
    assert str(path.stat().st_size) in checked and digest(path) in checked
    assert 'emulator sha256 ' + digest(path) in checked
    return dict(rows=20000,bytes=path.stat().st_size,sha256=digest(path),
                **paired_memory(folder / memory_name, proof))


def paired_memory(path, proof):
    memory = read(path)
    assert proof and memory['install'] == proof
    assert memory['process'] == proof['bundle'] and memory['count'] >= 6
    result = dict(memorySha256=digest(path),count=memory['count'])
    processes = [('mainProcess',memory),('renderer',memory['renderer']),('pairedTotal',memory['pairedTotal'])]
    for name, data in processes:
        times = [item[0] for item in data['samples']]
        values = [item[1] for item in data['samples']]
        assert len(values) == memory['count'] and min(values) > 0
        assert times == sorted(set(times)) and times[0] > 0
        base = statistics.median(values[:3])
        peak = max(values)
        record = dict(baselineKiB=base,peakKiB=peak,observedDeltaMiB=round((peak-base)/1024,2))
        assert all(data[key] == value for key,value in record.items())
        result[name] = record
    for (tm,m), (tr,r), (tt,total) in zip(*(data['samples'] for _,data in processes),strict=True):
        assert tm == tr == tt and m+r == total
    return result


def parity_results(path, lab):
    data = read(path)
    assert data['hybrid'] == lab['rawfile_sha256']['app.js']
    assert '/index.html' in data['control'] and any(k.endswith('.js') for k in data['control'])
    assert all(re.fullmatch(r'[0-9a-f]{64}',v) for v in data['control'].values())
    assert data['before'] == data['after'] == {
        'main':81,'other':3,'customer':3788,'supplier':1392,'cash':820,'printed':0}
    rows = data['rows']
    assert len(rows) == 81
    views = {('owner',390,844):set(), ('owner',1366,900):set(), ('limited',375,812):set()}
    table = []
    for row in rows:
        role, width, height = row['role'],row['width'],row['height']
        collection = views[role,width,height]
        route = row['path']
        assert re.fullmatch(r'/[a-z/_:]*',route) and route not in collection
        collection.add(route)
        assert row['characters'] >= 2 and row['fields'] >= 0
        assert row['control'] == row['hybrid'] and re.fullmatch(r'[0-9a-f]{64}',row['control'])
        table.append(['老板' if role=='owner' else '主仓经手人',f'{width} × {height}',route,
                      row['characters'],row['fields'],'、'.join(row['extras']),'一致',row['control']])
    phone, wide, clerk = views.values()
    assert phone == wide and len(phone) == 38 and sum(k.endswith('/new') for k in phone) == 10
    assert clerk == {'/','/products','/stock','/docs/sale','/parties/customer'}
    assert {'/reports/profit','/doc/:id','/print/doc/:id','/party/:id','/print/statement/:id'} <= phone
    with SNAPSHOT.with_name('parity.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer = csv.writer(file,lineterminator='\n')
        writer.writerow(['岗位','视口','路径','正文字符数','可见控件数','鸿蒙单列项','比较','两端相同的正文及控件 SHA-256'])
        writer.writerows(table)
    return dict(comparisons=len(rows),controls=sum(r['fields'] for r in rows),ownerRoutes=len(phone),
                restrictedRoutes=len(clerk),sourceSha256=digest(path),hybridSha256=data['hybrid'],
                ledgerQuantitiesAndCents=data['after'],webAssets=data['control'])


def chinese(record):
    test = record['chinese']
    assert test['glyphs'] == '登录企业商品库存销售退货付款收银积分发票'
    assert test['distinct'] == len(set(test['glyphs'])) == 20 and test['minimumInk'] > 50
    assert test['family']
    return test['distinct']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive',type=Path,help='Root with tests/ and build/ subdirectories')
    for arg in ('lab','release','cold','cold-build','device','device-build','server-log','lab-log'):
        parser.add_argument('--'+arg,required=True,help='Filename under tests/ or build/, including any extension')
    parser.add_argument('--rehearsal',help='Directory of tests/rehearsal.py rendering evidence')
    parser.add_argument('--reports',type=Path,default=Path('.'),help='Integration, browser and roles folder under tests/')
    parser.add_argument('--role-device',help='Subdirectory with device_roles.py results for --device-build')
    parser.add_argument('--scale',help='Log of scale.py on the same synthetic tenant')
    parser.add_argument('--receipt',help='Installation receipt in tests/, required to attest one common emulator package')
    parser.add_argument('--company-device',help='Subdirectory with device_company.py results for --device-build')
    parser.add_argument('--editor-device',help='Subdirectory with device_editor.py results for --device-build')
    parser.add_argument('--recovery-device',help='Subdirectory with device_recovery.py results for --device-build')
    parser.add_argument('--trade-device',help='Subdirectory with device_trade.py results for --device-build')
    parser.add_argument('--paired',nargs=2,metavar=('MEMORY','XLSX'),help='Paired PSS report, workbook and adjacent .txt verification in tests/')
    parser.add_argument('--parity',help='Control-Web comparison report relative to tests/')
    parser.add_argument('--upgrade',help='Both old-server migration exercises relative to tests/')
    parser.add_argument('--coexist',help='Both application orders for the alternate migration set, relative to tests/')
    args = parser.parse_args()
    if args.paired and not args.receipt:
        parser.error('--paired requires --receipt')
    if not __debug__:
        parser.error('Enable assertions')
    tests, builds = args.archive / 'tests', args.archive / 'build'
    debug, release = package(builds / args.lab,'debug'),package(builds / args.release,'release')
    for name in {args.device_build,args.cold_build}:
        package(builds / name,'debug')
    reports = tests / args.reports
    web = read(reports / 'browser.json')
    integration = read(reports / 'integration.json')
    roles = read(reports / 'roles.json')['roles']
    assert chinese(web) == chinese(read(reports / 'browserparity.json'))
    assert not web['failures'] and set(web['successful']) == set(integration['success']) - {'GET /health'}
    assert len(integration['success']) == integration['methods'] and all(integration['success'].values())
    log = (tests / args.lab_log).read_text()
    server = (tests / args.server_log).read_text()
    assert 'ℹ fail 0' in log and 'FAIL ' not in log and 'FAILED' not in server
    assert len(re.findall('^OK$',server,re.M)) == 6
    assert 'plus 3 report gates per role' in log and 'all 23 upstream route templates' in log
    assert len(roles) == 7 and all(len(row['checks']) == 21 for row in roles.values())
    with zipfile.ZipFile(builds / args.lab) as z, zipfile.ZipFile(builds / args.release) as other:
        # These builds differ only in one bundled Boolean (lab startup diagnostics and About text).
        for name in [n for n in z.namelist() if n.startswith('resources/rawfile/') and not n.endswith('/')]:
            content = z.read(name)
            if name.endswith('/app.js'):
                assert content.count(b'lab:!0,notices:') == 1
                content = content.replace(b'lab:!0,notices:',b'lab:!1,notices:')
            assert content == other.read(name), name
        for file in (APP / 'entry/src/main/resources/rawfile').iterdir():
            if file.is_file() and not file.name.startswith('.'):
                assert file.read_bytes() == z.read('resources/rawfile/'+file.name)
                if args.reports != Path('.'):
                    assert digest(file)+'  entry/src/main/resources/rawfile/'+file.name in log
    result = dict(
        dateUTC=integration['updatedAt'][:10],
        lab=debug,releaseRehearsal=release,realDevice=False,sameResourcesExceptLabFlag=True,
        suites=dict(
            server=sum(int(n) for n in re.findall(r'Ran (\d+) tests?',server)),
            sdkDeclarations=int(re.search(r'PASS (\d+) selected SDK declarations',log)[1]),
            node=int(re.search(r'ℹ pass (\d+)',log)[1]),
            httpMethods=integration['methods'],bridgeFrames=integration['frames'],
            roleActions=sum(len(row['checks']) for row in roles.values()),additionalReportChecks=3*len(roles),
            browser=dict(routeTemplates=len(web['routeTemplates']),routes=len(web['routes']),
                         operations200=len(web['successful']),distinctChineseGlyphs=chinese(web),
                         checks=web['passed'],measurements=web['browserMetrics'])),
        emulator=device_run(tests / args.device,args.device_build),
        cold=cold_samples(tests / args.cold,args.cold_build),
        volume=workbook(tests),
        testRecordSha256={n:digest(tests / n) for n in
                          (args.server_log,args.lab_log,'volume-memory.json')})
    for filename in ('browser.json','integration.json','roles.json'):
        result['testRecordSha256'][str(args.reports/filename)] = digest(reports/filename)
    if args.rehearsal:
        result['offlineRendering'] = rehearsal(tests / args.rehearsal, release)
    if args.role_device:
        result['emulatorRoles'] = device_run(tests / args.role_device,args.device_build,menus=web['menuByRole'])
    if args.trade_device:
        result['emulatorTrade'] = device_run(tests / args.trade_device,args.device_build,trade=True)
    if args.editor_device:
        result['emulatorEditor'] = device_run(tests / args.editor_device,args.device_build,editor=True)
    if args.recovery_device:
        result['emulatorRecovery'] = device_run(tests / args.recovery_device,args.device_build,recovery=True)
    if args.company_device:
        result['emulatorCompanies'] = device_run(tests / args.company_device,args.device_build,company=True)
    if args.scale:
        result['scale'] = scale_results(tests / args.scale)
    if args.receipt:
        proof = read(tests/args.receipt)
        assert proof['bundle'] == debug['profile']['bundleName']
        assert proof['installInputSha256'] == debug['sha256'] and proof['updateTime'] > 0
        assert proof['versionCode'] == debug['profile']['versionCode']
        assert args.lab == args.device_build == args.cold_build
        for extra in (args.recovery_device,args.editor_device):
            if extra:
                assert read(tests/extra/'device.json')['install'] == proof
        for name in (args.device,args.role_device,args.trade_device,args.company_device):
            assert name and read(tests/name/'device.json')['install'] == proof
        assert read(tests/args.cold)['install'] == proof
        if args.paired:
            result['pairedExport'] = paired_export(tests,*args.paired,proof)
        result['sameInstall'] = dict(hapSha256=debug['sha256'], updateTime=proof['updateTime'],
                                     method=proof['method'], receiptSha256=digest(tests/args.receipt))
    if args.upgrade:
        migration = (tests/args.upgrade).read_text()
        assert re.findall(r'^PASS (\w+) (\w+) ',migration,re.M) == [
            (version,stage) for version in ('main','mobile') for stage in ('old','updated','rollback','resume')]
        assert migration.count('same Web session, 19 units, 876.12') == 8
        assert migration.count('0003_reminder.sql') == 2 and migration.count('0002_devices.sql') == 2
        result['testRecordSha256'][args.upgrade] = digest(tests/args.upgrade)
    if args.coexist:
        record = tests/args.coexist
        data = record.read_text(encoding='utf-8')
        assert data.splitlines()[0] == 'dce6159'
        assert re.findall(r'^PASS (\w+) (\w+) ',data,re.M) == [
            (direction,stage) for direction in ('bundles_to_harmony','harmony_to_bundles')
            for stage in ('old','updated','rollback','resume')]
        assert data.count('same Web session, 19 units, 876.12') == 8
        assert data.count('0003_bundles.sql') == 2 and data.count('0003_reminder.sql') == 2
        for direction, migration in [('bundles_to_harmony','0003_reminder.sql'),
                                     ('harmony_to_bundles','0003_bundles.sql')]:
            line = next(row for row in data.splitlines() if row.startswith('PASS '+direction+' updated '))
            assert migration in line and line.count('已经是最新') == 2
        result['testRecordSha256'][args.coexist] = digest(record)
    if args.parity:
        result['parity'] = parity_results(tests/args.parity,read((builds/args.lab).with_suffix('.json')))
    SNAPSHOT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(SNAPSHOT.name,digest(SNAPSHOT),'published',result['dateUTC'])


if __name__ == '__main__':
    main()
