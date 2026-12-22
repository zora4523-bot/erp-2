"""Recompute the integration report from an inspected HAP and raw, isolated lab records."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import runpy
import statistics
import sys
import zipfile

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parents[1]
BUNDLE = 'com.erp2.harmony.integration.lab'
sys.path.insert(0, str(APP / 'tests'))
if not __debug__:
    raise SystemExit('Run acceptance checks without -O')


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def package(path, rehearsal=False):
    report = read(path.with_suffix('.json'))
    assert report['file'] == path.name and report['sha256'] == digest(path)
    target = 'com.erp2.harmony.integration.verify' if rehearsal else BUNDLE
    assert report['profile']['bundleName'] == target and report['profile']['debug'] is (not rehearsal)
    assert report['bytes'] == path.stat().st_size and not report['signatureChecked']
    assert report['origin'] == ('https://erp.example.org' if rehearsal else 'http://127.0.0.1:18084')
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None and len(set(z.namelist())) == len(z.namelist())
        header = json.loads(z.read('module.json'))
        assert all(header['app'][k] == v for k,v in report['profile'].items())
        assert header['app']['buildMode'] == ('release' if rehearsal else 'debug')
        assert (header['app']['minAPIVersion'], header['app']['targetAPIVersion']) == (50100018,60101024)
        assert sorted(r['name'] for r in header['module']['requestPermissions']) == report['permissions'] == [
            'ohos.permission.ACCESS_BIOMETRIC','ohos.permission.ACCESS_BLUETOOTH','ohos.permission.INTERNET','ohos.permission.PRINT']
        names = {s.removeprefix('resources/rawfile/') for s in z.namelist()
                 if s.startswith('resources/rawfile/') and not s.endswith('/')}
        assert len(names) == 10 and names == set(report['rawfile_sha256'])
        for name, value in report['rawfile_sha256'].items():
            assert hashlib.sha256(z.read('resources/rawfile/' + name)).hexdigest() == value
        bytecode = z.read('ets/modules.abc')
        assert hashlib.sha256(bytecode).hexdigest() == report['abc_sha256']
        assert report['origin'].encode() in bytecode
        if rehearsal:
            assert b'ERP2Probe' not in bytecode and b'127.0.0.1:18084' not in bytecode
    return report


def expectations():
    spec = read(ROOT/'docs/static/openapi/app.json')
    endpoints = {m.upper()+' '+url.removeprefix('/api') for url,methods in spec['paths'].items()
                 for m in methods if m in ('get','post','put','patch','delete')}
    assert len(endpoints) == 152
    source = (ROOT/'apps/web/src/features/business-pages.tsx').read_text(encoding='utf-8')
    new = set(re.findall("name: '[^']+', to: '([^']+)'",source))
    assert len(new) == 11
    with (APP / 'tests/menus.csv').open(encoding='utf-8-sig') as src:
        rows = list(csv.reader(src))[1:]
    assert len(rows) == 7 and {r[1] for r in rows} == {'owner','admin','sales','buyer','keeper','manager','finance'}
    main = (ROOT/'apps/web/src/main.tsx').read_text(encoding='utf-8')
    templates = set(re.findall(r'<Route path="(/[^"]+)"', main)) | new | {'/'}
    assert len(templates) == 34 and '<Route index ' in main
    from device import DOCS
    paths = {s for s in templates if ':type' not in s and ':kind' not in s}
    paths.update('/docs/' + name + suffix for name in DOCS for suffix in ('','/new'))
    paths.update(['/parties/customer','/parties/supplier','/choose'])
    assert len(paths) == 54
    return endpoints, new, {row[1]:row for row in rows}, templates, paths


def positions(roles, menus, matrix):
    assert roles.keys() == menus.keys() == matrix.keys()
    checks = {}
    # Only load the pinned, dependency-free application rules, never files supplied by the evidence folder.
    presets = runpy.run_path(str(ROOT/'apps/server/erp/rules.py'))['ROLES']
    assert set(presets) == set(roles)
    for role,row in matrix.items():
        info = roles[role]
        assert info['cost'] is (row[2]=='可见') and info['own'] is (row[3]=='本人')
        assert menus[role] == {'links':row[5].split(), 'tabs':row[4].split()}
        label, perms, cost, own = presets[role]
        assert (row[0], info['cost'], info['own']) == (label, cost, own)
        assert {p for p,entry in info['checks'].items() if entry['allowed']} == set(perms)
        assert set(info['reports']) == {'/reports/purchases','/reports/profit','/reports/flow'}
        def can(permission):
            return permission in perms
        extra = {'/transfers':can('cash.view'), '/retail/tickets':can('sale.view'), '/retail/picks':can('sale.view'),
                 '/product-kits?active=false':not own and can('product.edit') and can('price.edit'),
                 '/products/batch/items':can('product.edit') and not own, '/vendor/bundles':False,
                 '/invoices':can('cash.view') and can('sale.view'),
                 '/reports/orders':can('report.view') and can('sale.view'), '/reports/sales-activity':can('report.view'),
                 '/exchanges':'/exchange' in info['links'], '/customer-prices/tiers':not own and can('price.edit') and can('customer.edit')}
        for link in ('/product-kits','/reports/compare','/reports/inventory','/reports/commission'):
            extra[link] = link in info['links']
        assert {k:v['allowed'] for k,v in info['extension'].items()} == extra, role
        assert info['links'] == menus[role]['links']
        for group,total in [('checks',21),('reports',3),('extension',15)]:
            section = info[group]
            assert len(section) == total and section.keys() == roles['owner'][group].keys()
            for name,item in section.items():
                assert isinstance(item['allowed'],bool)
                status = 200 if item['allowed'] else 403
                if (role,name) == ('manager','price.low'):
                    status = 409
                if (role,name) == ('buyer','price.edit'):
                    status = 403
                if group == 'reports':
                    assert item['allowed'] == (name in info['links'])
                assert item['status'] == status, (role,name)
                checks[(role,group,name)] = [item['allowed'],status]
    assert len(checks) == 273
    return checks


def chinese(record):
    test = record['chinese']
    assert test['glyphs'] == '登录企业商品库存销售退货付款收银积分发票'
    assert test['distinct'] == len(set(test['glyphs'])) == 20 and test['minimumInk'] > 50
    assert test['family']
    return test['distinct']


def compare_web(path, report, new):
    parity = read(path)
    assert parity['hybrid'] == report['rawfile_sha256']['app.js']
    assert len(parity['control']) == 47 and '/index.html' in parity['control']
    assert all(k.startswith('/') and '..' not in k and re.fullmatch('[a-f0-9]{64}',v)
               for k,v in parity['control'].items())
    assert parity['before'] == parity['after'] == dict(main=81,other=3,customer=3788,supplier=1392,cash=820,printed=0)
    rows = parity['rows']
    counts = Counter((r['role'],r['width'],r['height']) for r in rows)
    assert counts == {('owner',390,844):49, ('owner',1366,900):49, ('limited',375,812):5}
    assert len({(r['role'],r['width'],r['path']) for r in rows}) == len(rows)
    assert all(r['control'] == r['hybrid'] and re.fullmatch('[0-9a-f]{64}',r['control']) for r in rows)
    keys = lambda w:{r['path'] for r in rows if r['width']==w}
    assert new <= keys(390) == keys(1366)
    assert all(r['fields'] >= 0 and r['characters'] > 0 for r in rows)
    return parity


def concurrent(folder):
    record = read(folder/'concurrent.json')
    assert record['terminals'] == 3 and record['invoiceAmounts'] == [0,15,0] and record['voidCount'] == 1
    assert record['refusals'] == {'checkout':403,'invoice':403,'changedCheckout':409}
    destinations = ['/retail/checkout','/exchanges','/retail/return','/invoices']
    for index,(item,expected) in enumerate(zip(record['actions'],destinations,strict=True)):
        assert item['path']==expected and item['sameKey'] is (index==0)
        assert item['statuses'] == ([200,200] if index==0 else [200,409])
    keys = ('stage','stock','funds','due','points')
    assert [tuple(item[key] for key in keys) for item in record['checkpoints']] == [
        ('before',50,0,0,0),('checkout',47,30,0,30),('redeem',46,30,0,10),
        ('void',47,30,0,30),('preview',47,30,0,30),('refund',49,10,0,10)]
    return digest(folder/'concurrent.json')


def reconciliation(folder):
    report = read(folder/'browserreconciliation.json')
    assert not report['failures'] and len(report['passed']) == 7
    assert report['routes'] == ['/retail','/exchange','/invoices']
    expected = [
        ('/retail/return', dict(refunds=1,stock=78,funds=20,due=0,points=20)),
        ('/exchanges', dict(exchanges=1,stock=76,funds=30,due=0,points=27)),
        ('/invoices', dict(invoiced=20,due=20)),
        ('/invoices/void', dict(invoiced=0,due=20)),
    ]
    for item,(path,values) in zip(report['writes'],expected,strict=True):
        repeat = path != '/invoices/void'
        assert item['path']==path and item['observed']==values
        assert 'POST '+path in report['calls'] and 'POST '+path not in report['successful']
        assert item['manualRepeat'] is repeat and item['samePayload'] is (True if repeat else None)
        assert item['replies']==([200,200] if repeat else [200])
    return report['writes']


def browser_suite(folder, report):
    all_api, new, matrix, templates, paths = expectations()
    internal = {'GET /health','GET /app/check','POST /app/report'}
    bridge = read(folder/'integration.json')
    assert set(bridge['success']) == all_api and all(n>0 for n in bridge['success'].values())
    assert bridge['methods'] == len(all_api)
    assert len(bridge['sheets']) == len({s['route'] for s in bridge['sheets']}) == 23
    sheets = {s[4:] for s in all_api if s.startswith('GET ') and ('/export/' in s or s.endswith(('/template','/export')))}
    assert sheets == {s['route'] for s in bridge['sheets']}
    assert all(1000 < s['bytes'] <= 24*1024*1024 for s in bridge['sheets'])
    assert len(set(bridge['passed'])) == len(bridge['passed']) == 17
    assert len(bridge['negative']) == 3
    assert dict(bridge['negative']) == {'POST /members':403,'POST /cash':422,'POST /product-kits/{ref}/expand':409}
    for f in ('browser.json','browserparity.json'):
        record = read(folder/f)
        assert record['passed'] and not record['failures']
    ui = read(folder/'browser.json')
    assert all_api - internal == set(ui['successful']) == set(ui['calls'])
    assert templates == set(ui['routeTemplates']) and len(templates) == len(ui['routeTemplates'])
    assert paths == set(ui['routes']) and len(paths) == len(ui['routes'])
    assert len(ui['passed']) == 164 and len(set(ui['passed'])) == 110
    assert len(ui['successful']) == len(ui['calls']) == 149
    assert set(map(tuple,ui['sizes'])) >= {(1366,900),(320,640),(390,844)}
    for key in ['stepper500','scanCount']:
        metric = ui['browserMetrics'][key]
        assert len(metric['ms']) == 20 and min(metric['ms']) >= 0
        assert metric['p95'] == sorted(metric['ms'])[18]
    check = positions(read(folder/'roles.json')['roles'], ui['menuByRole'], matrix)
    parity = compare_web(folder/'parity.json', report, new)
    timing = {}
    for file in ['browser','browserreconciliation','browserparity']:
        record = read(folder/(file+'.json'))
        chinese(record)
        summary = record['httpTiming']
        assert summary['count'] >= 1 and 0 <= summary['p50'] <= summary['p95'] <= summary['maximum']
        assert summary['withoutResponse'] == 0
        assert all(item['ms']>7200 and item['method'] in all_api for item in summary['over7200'])
        assert (summary['maximum']>7200) == bool(summary['over7200'])
        timing[file] = summary
    receipts = {f:digest(folder/f) for f in ('integration.json','roles.json','browser.json','browserparity.json','parity.json')}
    receipts['concurrent.json'] = concurrent(folder)
    receipts['browserreconciliation.json'] = digest(folder/'browserreconciliation.json')
    result = dict(api=len(all_api), uiEndpoints=len(ui['successful']), internal=sorted(internal),
                  bridgeChecks=len(bridge['passed']), sheets=len(bridge['sheets']), templates=len(ui['routeTemplates']),
                  paths=len(ui['routes']), uiChecks=len(ui['passed']), roles=len(matrix),
                  permissionChecks=len(check), parityRows=len(parity['rows']), controlFiles=len(parity['control']),
                  reconciledWrites=reconciliation(folder), distinctChineseGlyphs=chinese(ui),
                  httpTiming=timing, receipts=receipts)
    return result, bridge, ui, check, parity


def device_run(folder, hap, menus=None, trade=False, company=False, recovery=False, editor=False, retail=False):
    report = read(folder / 'device.json')
    from frames import brightness
    frames = read(folder / 'frames.json')
    assert report['completed'] and report['bundle'] == BUNDLE
    assert len(report['checks']) == len(frames)
    ids = [row['screen'] for row in report['checks']]
    assert len(set(ids)) == len(ids)
    assert {p.name for p in folder.glob('*.jpeg')} == set(frames)
    for row in report['checks']:
        f = row['image']
        assert row['screen']+'.jpeg' == f and Path(f).name == f
        assert row['expected'] and brightness(folder / f) == frames[f]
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
    elif retail:
        assert ids == ['picks','basket','park','resume','receipt','preview','refund','logout']
        ledger = read(folder/'ledger.json')
        expected = [('hold',0),('checkout',2),('preview',2),('refund',1)]
        for row,(stage,sold) in zip(ledger,expected,strict=True):
            amount = Decimal('12.50') * sold
            assert row['stage'] == stage
            actual = tuple(Decimal(row[k]) for k in ('stock','due','funds','points'))
            assert actual == (20-sold,0,amount,amount)
        result.update(ledger=ledger,ledgerSha256=digest(folder/'ledger.json'))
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
        from device import PAGES, DOCS
        assert len(PAGES) == 34 and len(DOCS) == 10
        assert set(ids) == ({tag for _,tag in PAGES} | {tag+'-new' for tag in DOCS}
                            | {'login','home','moves','more','logout'})
    return result


def cold_samples(path, hap):
    data = read(path)
    rows = data['samples']
    assert len(rows) >= 20 and 'fault' not in data
    for col in ('TotalTime','WaitTime','Interactive'):
        values = sorted(item[col] for item in rows)
        assert data[col] == dict(p50=statistics.median(values),p95=values[math.ceil(.95*len(rows))-1],max=max(values))
    for row in rows:
        pixels = row['pixels']
        assert pixels['visible'] is True and 0 <= pixels['black'] < .20 and .015 < pixels['blue'] <= 1
        assert min(row[name] for name in ['Interactive','TotalTime','WaitTime']) > 0
        assert row['rebuilds'] >= 0 and row['processRecovery'] >= 0
    seen = sum(row['pixels']['visible'] for row in rows)
    assert seen == len(rows)
    return dict(hap=hap, samples=len(rows),visible=seen, rebuildsInFinalProcess=sum(r.get('rebuilds',0) for r in rows),
                processRecoveries=sum(r.get('processRecovery',0) for r in rows),
                totalMs=data['TotalTime'],loginMs=data['Interactive'],sha256=digest(path))



def device_suite(folder, report, ui):
    receipt = read(folder/'install.json')
    assert receipt['installInputSha256'] == report['sha256'] and receipt['bundle'] == BUNDLE
    assert receipt['versionCode'] == report['profile']['versionCode'] and receipt['updateTime'] > 0
    assert re.fullmatch(r'127\.0\.0\.1:\d+',receipt['target'])
    groups = {}
    for group,kwargs in [('menus',{}),('roles',dict(menus=ui['menuByRole'])),('trade',dict(trade=True)),
                         ('retail',dict(retail=True)),('company',dict(company=True)),
                         ('recovery',dict(recovery=True)),('editor',dict(editor=True))]:
        assert read(folder/group/'device.json')['install'] == receipt
        checks = device_run(folder/group,report['sha256'],**kwargs)
        groups[group] = {'images':checks['screenCount'], 'run':checks['runSha256'],
                         'frames':digest(folder/group/'frames.json')}
        if 'ledgerSha256' in checks:
            groups[group]['ledger'] = checks['ledgerSha256']
        if group == 'roles':
            assert set(checks['screens']) == {role+'-'+suffix for role in ui['menuByRole'] for suffix in ('menu','end')}
    cold = folder/'cold.json'
    assert read(cold)['install'] == receipt
    startup = cold_samples(cold,report['sha256'])
    assert startup['samples'] == 50
    return dict(groups=groups,cold=startup,install=digest(folder/'install.json'),
                screenshots=sum(r['images'] for r in groups.values()))


def release_render(folder, package):
    from frames import brightness, visible
    path = folder / 'render.json'
    data = read(path)
    assert data['package'] == package['profile']['bundleName'] == 'com.erp2.harmony.integration.verify'
    assert data['installInputSha256'] == package['sha256']
    assert data['removed'] is True and data['updateTime'] > 0 and data['units'] == 'ms'
    rows = data['samples']
    assert [entry['launch'] for entry in rows] == list(range(1,51))
    for entry in rows:
        pixels = entry['frame']
        assert 0 <= pixels['black'] < .2 and .001 < pixels['ink'] <= 1
        assert pixels['height'] > 0 and pixels['width'] > 0
        assert re.fullmatch('[a-f0-9]{64}', pixels['sha256'])
        assert entry['passed'] and entry['cold'] and entry['Ready'] > 0 and entry['TotalTime'] > 0 and visible(pixels)
        if entry['launch'] == 1 or entry['launch'] % 10 == 0:
            assert brightness(folder/f"launch-{entry['launch']:02d}.png") == pixels
    times = sorted(item['Ready'] for item in rows)
    assert data['successful'] == len(times)
    assert data['p50'] == statistics.median(times) and data['p95'] == times[47] and data['maximum'] == times[-1]
    return dict(samples=len(times),visible=data['successful'],reportSha256=digest(path),
                readyMs=dict(p50=data['p50'],p95=data['p95'],max=data['maximum']),removed=True)


def large_exports(file):
    text = file.read_text(encoding='utf-8')
    assert 'PASS isolated workbook limits' in text and 'FAIL' not in text
    assert 'PASS 10001 documents rejected with 413' in text
    assert 'PASS opening balances and sales beyond 20000 movements rejected with 413' in text
    expected = {'stock':20000,'parties':20000,'docs':10000,'sales':20000,'statement':10002,
                'stock-moves':20000,'inventory':20000,'compare':20000,'sales-activity':1}
    rows = re.findall(r'(?m)^PASS ([a-z-]+) (\{.*\})$',text)
    assert len(rows) == len(expected)
    data = {k:json.loads(v) for k,v in rows}
    assert expected == {k:r['rows'] for k,r in data.items()}
    for k,values in data.items():
        count,size,seconds = re.search(r'(?m)^RECEIVED ('+re.escape(k)+r') (\d+) ([\d.]+) s$',text).groups()
        assert count==k and 0<int(size)==values['bytes']<24*1024*1024
        assert 0<float(seconds)==values['seconds']<60
        assert re.fullmatch(r'[0-9a-f]{64}',values['sha256'])
    length,digest_value = re.search(r'PASS 20000 distinct products and all literal notes (\d+) bytes ([a-f0-9]{64})',text).groups()
    seconds = re.search(r'Server export via loopback: ([\d.]+) s',text)[1]
    assert 7000000<int(length)<24*1024*1024 and 0<float(seconds)<60
    data['products'] = dict(rows=20000,seconds=float(seconds),bytes=int(length),sha256=digest_value)
    return dict(files=data, refused413=['docs','stock-moves'],log=digest(file))


def output(path, doc, bridge, ui, checks, parity):
    path.mkdir(parents=True,exist_ok=True)

    def table(name, titles, rows):
        with (path/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            writer = csv.writer(stream,lineterminator='\n')
            writer.writerow(titles.split())
            writer.writerows(rows)
    table('operations','方法 路径 传输层成功次数 页面或生命周期成功',
          [(*k.split(),count,'是' if k in ui['successful'] else '否') for k,count in sorted(bridge['success'].items())])
    table('roles','岗位 分组 权限或路径 授权 实测HTTP',
          [(role,group,name,'是' if v[0] else '否',v[1]) for (role,group,name),v in sorted(checks.items())])
    table('parity','岗位 宽 高 页面 控件数 可比内容SHA256 Web专属控件 鸿蒙专属控件',
          [(r['role'],r['width'],r['height'],r['path'],r['fields'],r['control'],'、'.join(r['browserOnly']),
            '、'.join(r['extras'])) for r in parity['rows']])
    table('routes','模板',[(r,) for r in sorted(ui['routeTemplates'])])
    table('sheets','路径 实际字节数',[(r['route'],r['bytes']) for r in bridge['sheets']])
    (path/'menus.csv').write_bytes((APP/'tests/menus.csv').read_bytes())
    doc['tables'] = {n:digest(path/n) for n in ('operations.csv','roles.csv','menus.csv','parity.csv','routes.csv','sheets.csv')}
    (path/'checks.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hap', type=Path, required=True, help='Debug integration HAP alongside the inspection JSON')
    parser.add_argument('--lab', type=Path, required=True, help='replay-server2.sh result folder')
    parser.add_argument('--cross', type=Path, required=True, help='Independent browser run, same files')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--device', type=Path, help='accept-device-wsl.sh result folder')
    mode.add_argument('--browser-only', action='store_true', help='Skip only the install and device evidence')
    parser.add_argument('--scale',type=Path,help='Optional complete scale-server2.sh log')
    parser.add_argument('--web-dist',type=Path,help='Compare the complete original Web build used for control measurements')
    parser.add_argument('--release',type=Path,help='Rehearsal HAP alongside the inspection JSON')
    parser.add_argument('--render',type=Path,help='Rehearsal output folder, requires --release')
    parser.add_argument('--out',type=Path,help='Write the aggregate and CSV tables')
    args = parser.parse_args()
    if args.render and not args.release:
        parser.error('--render requires --release')
    if args.render and not args.device:
        parser.error('--render requires --device')
    report = package(args.hap)
    lab, bridge, ui, checks, parity = browser_suite(args.lab,report)
    cross, _, other, controls, reference = browser_suite(args.cross,report)
    assert args.lab.resolve() != args.cross.resolve()
    assert lab['receipts']['integration.json'] != cross['receipts']['integration.json']
    assert checks == controls and ui['menuByRole'] == other['menuByRole']
    assert lab['reconciledWrites'] == cross['reconciledWrites']
    assert lab['receipts']['concurrent.json'] == cross['receipts']['concurrent.json']
    assert parity['control'] == reference['control']
    assert ui['passed'] == other['passed']
    assert read(args.lab/'integration.json')['passed'] == read(args.cross/'integration.json')['passed']
    shape = lambda report: {(r['role'],r['width'],r['height'],r['path']):r['fields'] for r in report['rows']}
    assert shape(parity) == shape(reference)
    assert set(ui['routeTemplates']) == set(other['routeTemplates'])
    result = dict(base='54bb35ac2a26d98dbfdad920c1722f75e2bdce52',hap=report,lab=lab,cross=cross,
                  fields=sum(row['fields'] for row in parity['rows']),device=None)
    if args.web_dist:
        files = {'/'+p.relative_to(args.web_dist).as_posix():digest(p) for p in args.web_dist.rglob('*') if p.is_file()}
        assert files == parity['control']
        result['web'] = files
    if args.release:
        release = package(args.release, rehearsal=True)
        assert release['profile']['versionCode'] == report['profile']['versionCode']
        assert release['profile']['versionName'] == report['profile']['versionName']
        result['releaseRehearsal'] = release
        if args.render:
            result['offlineRendering'] = release_render(args.render,release)
    if args.scale:
        result['scale'] = large_exports(args.scale)
    if args.device:
        result['device'] = device_suite(args.device,report,ui)
    if args.out:
        output(args.out,result,bridge,ui,checks,parity)
    print('PASS',report['file'],len(checks),'role gates,',len(ui['successful']),'UI operations,',
          len(parity['rows']),'Web comparisons,',
          str(result['device']['screenshots'])+' device screens' if args.device else 'no device check')


if __name__ == '__main__':
    main()
