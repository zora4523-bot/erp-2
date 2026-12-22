"""Reconcile the extra business checks from the isolated server 2 archive, without starting a service."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

from openpyxl import load_workbook

ROLES = ('owner','admin','manager','sales','buyer','keeper','finance')
NAMES = set('retail exchanges cash commission compare fund-moves funds inventory orders profit sales-activity stock-moves transfers'.split())
PERMITTED = dict(owner=NAMES,admin=NAMES,manager=NAMES-{'profit','compare'},finance=NAMES-{'exchanges'},
                 sales={'retail','stock-moves'},keeper={'retail','stock-moves'},buyer={'stock-moves'})


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(file):
    return json.loads(file.read_text())


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def grants(d):
    grants = d['exports']
    check(len(grants)==len(NAMES)*len(ROLES)==91,'export rows')
    check({(x['role'],x['name']) for x in grants}=={(r,n) for r in ROLES for n in NAMES},'export matrix')
    for row in grants:
        role = row['role']
        allow = row['name'] in PERMITTED[role]
        check(row['allowed']==allow and row['status']==(200 if allow else 403),'wrong export decision')
        check(row['cost']==(role in {'owner','admin','buyer','finance'}) and row['own']==(role=='sales'),'visibility')
    check(d['workbooks']==sum(x['allowed'] for x in grants)==54,'workbooks')
    denied = d['denied']
    check(Counter(x['role'] for x in denied)==dict(admin=1,manager=2,sales=20,buyer=6,keeper=2,finance=2),'role negatives')
    check(len({(x['role'],x['action']) for x in denied})==33 and all(x['status']==403 for x in denied),'denied changes')
    isolated = d['isolated']
    check(len(isolated)==len({x['action'] for x in isolated})==20,'isolation')
    for row in isolated:
        # Foreign warehouse validation can precede the lookup of a nonexistent local kit.
        check(row['role']=='otherCompany' and row['status']==(422 if row['action']=='POST /product-kits/{ref}/expand' else 404),'isolation status')
    check(set(d['correspondence'])=={'/retail/tickets','/exchanges','/transfers','/invoices','/product-kits','/customer-prices/tiers'},'foreign lists')
    ledger=d['ledger']['before']
    check(ledger==d['ledger']['after'] and (ledger['points'],ledger['balance'],ledger['invoice'])==('27','20','10'),'control ledger')
    check(sum(int(r[1]) for r in ledger['money'])==30 and ledger['stock'][0]['qty']=='46' and
          (ledger['kits'],ledger['members'],ledger['price'],ledger['plans'])==(1,0,0,1),'control totals')
    return dict(exportActions=len(grants),allowed=d['workbooks'],denied=len(grants)-d['workbooks'],
                forbiddenWritesAndPreviews=len(denied),foreignReferences=len(isolated),emptyLists=6)


def large(folder,n):
    data=read(folder/'retail-scale.json')
    rows=data['exports']
    log=(folder/'result.log').read_text()
    keys={'retail','exchanges','orders','commission','cash','transfers'}
    check(data['documents']==n and data['days']==min(n,731),'size')
    check(set(rows)==keys|{'activity'},'sheets')
    check('FAIL' not in log and 'PASS independent totals and matching sets' in log,'failed large audit')
    for kind in ('retail','order','exchange','cash'):
        check(f'STORED {kind} {n} ' in log,'seed '+kind)
    check(f'PASS stock, points and funds {6*n+64} {7*n} {9*n} {n}' in log,'seed ledger')
    for key,item in rows.items():
        check(item['rows']==(min(n,731) if key=='activity' else n),key+' rows')
        check(0 < item['seconds'] < 60 and 1024<item['bytes']<24*1024*1024, key+' budget')
        check(all(re.fullmatch('[0-9a-f]{64}',item[f]) for f in ('ids','sha256')),key+' digest')
        check('PASS '+key+' '+json.dumps(item) in log, key+' receipt')
        if n==32:
            sample=folder/(key+'.xlsx')
            check(sha(sample)==item['sha256'] and sample.stat().st_size==item['bytes'],key+' workbook')
            with ZipFile(sample) as z:
                check(z.testzip() is None,key+' container')
    for a,b in (('retail','commission'),('transfers','cash')):
        check(rows[a]['ids']==rows[b]['ids'],a+' references')
    if n==20000:
        check(len(data['overLimit'])==len(keys) and set(data['overLimit'])==keys,'limit list')
        check(all(f'PASS rejected 20001 {k} 413' in log for k in keys),'limit receipt')
    else:
        check(not data['overLimit'],'unexpected limit')
    return dict(count=n,days=data['days'],limits=len(data['overLimit']),timing={k:r['seconds'] for k,r in rows.items()},
                report=sha(folder/'retail-scale.json'),log=sha(folder/'result.log'))


def latency(folder):
    requests=read(folder/'slow.json')
    lines=(folder/'lab.log').read_text().splitlines()
    check([r['route'] for r in requests]==['/retail/export','/exchanges/export'],'transfer set')
    for row in requests:
        path=row['route']
        elapsed=[int(s.split()[-1]) for s in lines if s.startswith('DELAYED /api'+path+' ')]
        check(len(elapsed)==1 and 14950<=elapsed[0]<=row['firstMs']+10 and 14950<=row['firstMs']<60000,path+' latency')
        check([row[k] for k in ('status','connectMs','inactivityMs','transferMs')]==[200,6000,60000,90000],path+' budgets')
        book=folder/(path.split('/')[1]+'.xlsx')
        check(sha(book)==row['sha256'] and book.stat().st_size==row['bytes'],path+' file')
        xlsx=load_workbook(book,read_only=True)
        try:
            check(len([r for r in xlsx.active.values if '筛选核对' in r])==1,path+' content')
        finally:
            xlsx.close()
    return {row['route']:row['firstMs'] for row in requests}


def lost(d):
    change,assign=d['writes']
    check(not d['failures'] and d['chinese']['distinct']==20,'batch browser')
    check(change==dict(path='/products/batch/apply',first=200,automaticRepeats=0,manualRepeats=1,sameKey=True,
                       result=dict(before=1,after=2,changed=1)),'batch version')
    check(assign==dict(path='/customer-prices/customers/batch',first=200,automaticRepeats=0,manualRepeats=0,sameKey=False,
                       result=dict(before=1,assigned=2)),'batch customer')
    return [change,assign]


def preview_regression(tests):
    observations = {}
    for name,stale in [('diagnostics/previewRecovery09a',True),('previewRecovery11',False)]:
        folder = tests/name
        file = folder/'browserpreviewRecovery.json'
        d = read(file)
        check(d['failures'] == (['previewRecovery'] if stale else []),name)
        check(d['chinese']['distinct'] == 20 and len(d['writes']) == 6,name+' observations')
        expected = []
        frames = {}
        for kind,prefix in [('line','li'),('return','ri')]:
            for status in [415,413,422]:
                expected.append(dict(path=f'/{kind}-import/preview',status=status,oldPreview=int(stale),
                                     oldName=int(stale),select=int(not stale),blocked=True,invalidRequests=0,restored=True))
                picture=folder/f'browser-{prefix}-bad-{status}.png'
                check(picture.is_file() and picture.stat().st_size>2048,name+' proof')
                frames[picture.name]=sha(picture)
        check(d['writes'] == expected,name+' replacement path')
        check({'POST /return-import/preview','POST /line-import/preview','POST /retail/return'} <= set(d['successful']),
              name+' subsequent actions')
        check(('FAIL previewRecovery A failed replacement retained a stale workbook' in (folder/'result.log').read_text()) == stale,
              name+' original report')
        observations[name]=dict(stalePreviews=sum(row['oldPreview'] for row in d['writes']),report=sha(file),screens=frames)
    return observations


def run(base):
    tests=base/'tests'
    policies=(tests/'accept16/policy.log').read_text()
    check('ℹ pass 50' in policies and 'ℹ fail 0' in policies and 'ℹ skipped 0' in policies,'session suite')
    check(all(k in policies for k in ('Vendor terminal','Filtered ticket','POS terminal settings')),'terminal cases')
    role=tests/'boundaries11/boundaries.json'
    batches=tests/'batchReconciliation11/browserbatchReconciliation.json'
    active=tests/'dynamicTerminal11/browserdynamicTerminal.json'
    dynamic=read(active)
    check(dynamic['routes']==['/retail'] and not dynamic['failures'] and dynamic['chinese']['distinct']==20 and
          'sales resume with auto-approval enabled waits for a delayed per-operator POS read before mounting' in dynamic['passed'],'resume')
    for stage in ('accept16','cross-host12'):
        report=read(tests/stage/'browser.json')
        check(not report['failures'] and len(report['passed'])==164,'complete UI')
        check({'POST /line-import/preview','POST /return-import/preview','POST /product-kits',
               'POST /customer-prices/customers/batch','PUT /customer-prices/customers/{party}'}<=set(report['successful']),'UI cases')
    return dict(replacement=preview_regression(tests),grants=grants(read(role)),sample=large(tests/'sample3207',32),bulk=large(tests/'bulk07',20000),
                latency=latency(tests/'slow11'),writes=lost(read(batches)),sessionTests=50,
                references={str(f.relative_to(tests)):sha(f) for f in (role,batches,active)})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expanded',type=Path)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    result=run(args.expanded)
    if args.out:
        args.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print('PASS 7 roles, 91 export grants, 20 cross-enterprise IDs, 33 rejected changes and previews, 2 lost replies, six preview regressions, slow and volume workbooks')
