"""Independently check additional emulator exercises against one lab HAP, installation and raw files."""
import argparse
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

from openpyxl import load_workbook

from acceptance import digest, package, read, paired_memory
from check_device_export import export as export_record, observed

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
from warning_frame import red_alert  # noqa: E402
from device_media import verify_image  # noqa: E402
from device_import import verify_book  # noqa: E402
from draft_sample import LIMIT, sample as archive_sample  # noqa: E402
from frames import brightness, visible  # noqa: E402
from order_observer import verify_history  # noqa: E402
from volume import sample  # noqa: E402
from rollout import audit as audit_rollout  # noqa: E402

COMMON = {
    'postcommit': ('保存后收到 503', 'draft editor changed reconcile saved logout'),
    'import': ('工作簿导入', 'choose cancel limit result logout'),
    'export': ('两万商品导出', 'login export saved logout'),
    'limits': ('设备受限与取消打印', 'consent no-lock no-camera preview cancelled slip bluetooth logout'),
    'media': ('扫码与商品图', 'first second draft picked reopened logout'),
    'notice': ('待办开关', 'login home before enabled returned off logout'),
    'update': ('断网与强制升级', 'offline connected pending active active-closed cold cold-closed restored empty logout'),
}
EXPANDED = {
    'invoice': ('发票登记与撤销', 'selection partial receipt confirm reversed logout'),
    'rewards': ('积分与作废', 'draft redeemed confirm void logout'),
    'delayed': ('慢速导出', 'retail-before retail-waiting retail-saved exchanges-before exchanges-waiting exchanges-saved logout'),
    'terminal': ('本机收银偏好', 'vendor stored separate staff reopened reset retained logout'),
    'bundle': ('厂商草稿上限', 'open limit draft logout'),
}


def alert(folder, tag, expected):
    check=read(folder/(tag+'-warning.json'))
    frame=folder/(tag+'.jpeg')
    assert check['message']==expected and check['sha256']==digest(frame) and red_alert(frame)
    if check['inTree'] is not True:
        assert check['inTree'] is False
        assert (folder/(tag+'.txt')).read_text(encoding='utf-8').strip()==expected
    return check


def media(folder):
    ledger=read(folder/'ledger.json')
    assert ledger['before']==ledger['first']==ledger['second']
    assert ledger['saved']==ledger['after']
    for k in ('before','after'):
        state=ledger[k]
        assert Decimal(state['qty'])==17 and state['serverDocs']==1
    saved=ledger['after']
    assert saved['countDrafts']==saved['lines']==1 and saved['prints']==0 and Decimal(saved['scannedQty'])==2
    assert verify_image((folder/'readback.jpg').read_bytes())==ledger['image']
    return dict(ledger=digest(folder/'ledger.json'),image=ledger['image'])


def notice(folder, suffix):
    # The count log proves only a read. Delivery must also be checked on the device.
    record=read(folder/'receipt.json')
    assert not record['checkOnly'] and record['port']==('18084' if suffix=='11' else '18082')
    assert record['before']==record['final'] and record['after']==record['before']+1
    assert record['id']>0 and re.fullmatch('回环待办验收 [a-f0-9-]{36}',record['tag'])
    times=[datetime.fromisoformat(record[k]) for k in ('armed','foreground','added','retired')]
    assert times==sorted(times)
    log=folder.parent/('candidate'+suffix+'-lab.log')
    events=[s.split() for s in log.read_text().splitlines() if ' REMINDER_CHECK ' in s]
    assert [record['foreground'],'REMINDER_CHECK','interactive','200'] in events
    reads=[event[0] for event in events if event[2:]==['restricted','200']
           and times[2] < datetime.fromisoformat(event[0]) < times[3]]
    return dict(receipt=digest(folder/'receipt.json'),service=digest(log),postDraftReads=reads,
                baseline=record['before'],result=record['final'])


def import_record(folder):
    record = read(folder/'import.json')
    assert record['checkpoints'] == [0,0,0,5000,5000]
    assert record['accepted']['filename'] != record['rejected']['filename']
    for key, count in [('accepted',5000),('rejected',5001)]:
        d = record[key]
        assert d['rows'] == count and re.fullmatch(r'H[a-f0-9]{8}\.xlsx',d['filename'])
        file = folder/d['filename']
        assert digest(file)==d['sha256'] and file.stat().st_size==d['size']
        book = load_workbook(file,read_only=True)
        try:
            rows = book.active.iter_rows()
            assert [c.value for c in next(rows)] == ['商品编号','商品名称*','基本单位*','备注']
            for index,row in zip(range(1,count+1),rows,strict=True):
                assert row[3].data_type == 's' and [c.value for c in row] == sample(index)
        finally:
            book.close()
    saved = folder/'readback.xlsx'
    assert digest(saved)==record['readback']['sha256'] and saved.stat().st_size==record['readback']['size']
    assert verify_book(saved.read_bytes()) == record['readback']['rows'] == 5000
    return dict(source=digest(folder/'import.json'),alert=alert(folder,'limit','一次最多导入 5000 行，请分几次'),
                workbooks=[record[k]['sha256'] for k in ('rejected','accepted','readback')])


def order_frames(folder):
    """Bind the optional optical reading to originals including the screens before each touch."""
    base=folder/'vision'
    steps=read(base/'steps.json')
    assert [r['step'] for r in steps]=='editor qty2 qty3 qty4 qty5 changed reconcile resume guard saved'.split()
    photos={}
    records={}
    for r in steps:
        tag=r['step']
        extra=tag not in ('editor','changed','reconcile','saved')
        path=(base if extra else folder)/(tag+'.jpeg')
        ocr=read(base/(tag+'.json'))
        assert ocr['labels'] and r['sha256']==ocr['sha256']==digest(path)
        assert (base/(tag+'.ready')).read_text(encoding='ascii').strip()==r['sha256']
        if extra:
            photos[tag]=r['sha256']
        records[tag]=dict(ocr=digest(base/(tag+'.json')))
        if tag in ('resume','saved'):
            assert r['point'] is None
        else:
            x,y=r['point']
            if tag=='guard' or tag=='reconcile':
                assert 610<x<705 and 2545<y<2705
            elif tag=='changed':
                assert 750<x<875 and 2545<y<2705
            else:
                assert (x,y)==(625,1607)
            records[tag]['touch']=digest(base/(tag+'-touch.jpeg'))
            assert visible(brightness(base/(tag+'-touch.jpeg')))
        assert visible(brightness(path))
    return dict(frames=photos,checks=records,steps=digest(base/'steps.json'))


def postcommit(folder):
    d = read(folder/'ledger.json')
    assert d['observedOpenMs']>0
    for key,qty,version,total in [('before',1,1,1500),('after',6,2,1515)]:
        r=d[key]
        assert r['lines']==500 and r['version']==version and r['status']=='draft' and r['prints']==0
        assert Decimal(r['firstQty'])==qty and Decimal(r['total'])==total
    for key in ('replies','atLogout'):
        verify_history(d[key])
    assert d['atLogout'][:len(d['replies'])]==d['replies']
    trace = [r for r in (folder/'service.log').read_text().splitlines() if r.startswith('ORDER_REPLY ')]
    expected = ['ORDER_REPLY '+' '.join(map(str,r)) for r in d['atLogout']]
    assert trace[:len(expected)] == expected and all(line == 'ORDER_REPLY GET 200 200' for line in trace[len(expected):])
    return dict(ledger=digest(folder/'ledger.json'),service=digest(folder/'service.log'),trace=trace)


def money(row, expected):
    assert tuple(Decimal(str(row[k])) for k in ('stock','due','funds','points')) == tuple(map(Decimal,expected))


def register(folder,kind):
    data = read(folder/'ledger.json')
    if kind=='invoice':
        assert [r['stage'] for r in data]==['seed','registered','reversed','logout']
        for r,billed in zip(data,('0','12.25','0','0'),strict=True):
            money(r,(17,'37.5',0,0))
            assert Decimal(r['invoiced'])==Decimal(billed)
    else:
        assert [r['stage'] for r in data]==['seed','redeemed','void','logout']
        for index,r in enumerate(data):
            money(r,(16,0,'37.5','32.5') if index==1 else (17,0,'37.5','37.5'))
        assert [r['status'] for r in data[1:]]==['done','void','void']
    return dict(ledger=digest(folder/'ledger.json'),states=data)


def terminal(folder):
    states = read(folder/'ledger.json')
    assert states == [dict(stage=step,role=role,restricted=restricted,vendorOwner=states[0]['vendorOwner'],tickets=0,exchanges=0,funds=0)
                      for step,role,restricted in [('seed','admin',False),('changed','manager',True),('logout','manager',True)]]
    another=folder/'reentry'
    form=read(another/'device.json')
    assert form['install']==read(folder/'device.json')['install'] and form['completed']
    assert form['checks']==[dict(screen='empty',expected='重新进入的空登录表单',image='empty.jpeg')]
    snapshot=brightness(another/'empty.jpeg')
    assert visible(snapshot)
    state=read(another/'state.json')
    manual=(another/'returned.ok').is_file()
    assert state==dict(initialRestartFailed=manual,operatorReturn=manual,empty=True)
    return dict(ledger=digest(folder/'ledger.json'),reentry=state,empty=snapshot['sha256'])


def delayed(folder):
    data = read(folder/'saved.json')
    states = data['ledger']
    assert len(states)==5 and states[0]['stage']=='seed'
    money(states[0], (17,0,'37.5','37.5'))
    for row in states[1:]:
        assert row['stage']=='redeemed' and row['status']=='done'
        money(row, (16,0,'37.5','32.5'))
    log = (folder/'service.log').read_text().splitlines()
    delays = [line.split() for line in log if line.startswith('DELAYED ')]
    elapsed = {}
    for record,delay,kind,qty in zip(data['workbooks'],delays,['retail','exchanges'],[3,1],strict=True):
        assert record['kind']==kind and record['status']=='已审核' and record['qty']==qty
        assert delay[:2]==['DELAYED','/api/'+kind+'/export'] and len(delay)==3
        assert 14950<=int(delay[2])<=record['elapsedMs']==record['finishMs']-record['startMs']<=90000
        file = folder/(kind+'.xlsx')
        assert digest(file)==record['sha256'] and file.stat().st_size==record['size']
        book = load_workbook(file,read_only=True)
        try:
            rows = list(book.active.values)
            assert len(rows)==(3 if kind=='retail' else 2)
            item = dict(zip(rows[-2],rows[-1],strict=True))
            assert rows[-1][0]==record['number'] and item['数量']==qty and item['状态']=='已审核'
            assert item['客户']=='收银会员' and item['商品']=='测试鲜奶'
            if kind=='retail':
                assert Decimal(str(item['实收']))==Decimal('37.50') and item['成本']==12
                assert Decimal(str(item['积分']))==Decimal('37.50')
            else:
                assert item['单据积分']==item['实收积分']==5
        finally:
            book.close()
        elapsed[kind]=record['elapsedMs']
    return dict(ledger=digest(folder/'saved.json'),service=digest(folder/'service.log'),elapsed=elapsed)


def draft_upload(folder, install):
    result=read(folder/'receipt.json')
    assert result['states']==['absent','draft']
    assert result['accepted']['filename']!=result['oversize']['filename']
    assert result['accepted']['version']!=result['oversize']['version']
    for key,size in [('oversize',LIMIT+1),('accepted',LIMIT)]:
        item=result[key]
        assert re.fullmatch(r'Z[a-f0-9]{8}\.zip',item['filename'])
        raw,meta=archive_sample(item['version'],size)
        assert item==dict(**meta,filename=item['filename'])
        del raw
    stats=paired_memory(folder/'memory.json',read(install))
    elapsed=observed(result,read(folder/'memory.json')['pairedTotal']['samples'])
    return dict(receipt=digest(folder/'receipt.json'),memory=stats,elapsedMs=elapsed,
                alert=alert(folder,'limit','请选择 30 MB 以内的页面包'))


def group(root, stage, label, screens, install, hap):
    folder = root/stage
    device = read(folder/'device.json')
    proof = read(install)
    assert device['completed'] is True and device['bundle']==proof['bundle'] and device['install']==proof
    frames = read(folder/'frames.json')
    assert [i['screen'] for i in device['checks']]==screens.split()
    assert {i['image'] for i in device['checks']}==set(frames)=={p.name for p in folder.glob('*.jpeg')}
    for item in device['checks']:
        name = item['screen']+'.jpeg'
        assert item['image']==name and item['expected']
        pixels=brightness(folder/name)
        assert visible(pixels) and pixels==frames[name]
    kind = re.sub('[0-9]+$','',stage)
    if kind=='postcommit':
        result=postcommit(folder)
        if (folder/'vision').exists():
            result['inspection']=order_frames(folder)
    elif kind=='import':
        result=import_record(folder)
    elif kind=='export':
        result=export_record(hap,install,folder)
    elif kind=='limits':
        states=read(folder/'ledger.json')
        assert [r['stage'] for r in states]==['before','camera','cancel','bluetooth','logout']
        for r in states:
            assert r['status']=='draft' and r['printed']==0 and not r['image']
            assert Decimal(r['qty'])==17 and Decimal(r['total'])==Decimal('45.75')
        assert device['checks'][-2]['expected'] in (
            '请允许蓝牙访问','请先在系统设置中配对','未连接蓝牙小票机','已取消选择打印机')
        result=dict(ledger=digest(folder/'ledger.json'),bluetooth=device['checks'][-2]['expected'],
                    alert=alert(folder,'no-camera','系统相机未能完成拍照，可从相册选图'))
    elif kind=='media':
        result=media(folder)
    elif kind=='notice':
        result=notice(folder,stage[len(kind):])
    elif kind=='update':
        events = audit_rollout(read(folder/'update.json'), (folder/'service.log').read_text(encoding='utf-8'))
        result = dict(gate=digest(folder/'update.json'),service=digest(folder/'service.log'),events=events)
    elif kind=='delayed':
        result=delayed(folder)
    elif kind=='bundle':
        result=draft_upload(folder,install)
    elif kind=='terminal':
        result=terminal(folder)
    else:
        assert kind in ('invoice','rewards')
        result=register(folder,kind)
    return dict(title=label,location=stage,report=digest(folder/'device.json'),frames=digest(folder/'frames.json'),
                checks=device['checks'],files={name:values['sha256'] for name,values in frames.items()},result=result)


def run(archive, suffix, expanded, only=()):
    if not __debug__ or not re.fullmatch('[0-9]{2,3}',suffix):
        raise ValueError('Enable assertions and specify a numeric build label')
    root=archive/'tests'
    install=root/('candidate'+suffix)/'install.json'
    hap=archive/'build'/(('exp' if expanded else '')+suffix+'-lab-unsigned.hap')
    report=package(hap,'debug')
    proof=read(install)
    assert proof['target']=='127.0.0.1:5555' and proof['updateTime']>0
    assert proof['installInputSha256']==report['sha256'] and proof['versionCode']==report['profile']['versionCode']
    package_name = 'com.erp2.harmony.integration.lab' if expanded else 'com.erp2.harmony.lab'
    assert proof['bundle']==report['profile']['bundleName']==package_name
    selected=COMMON | (EXPANDED if expanded else {})
    assert set(only)<=set(selected)
    groups={}
    for name,(label,screens) in selected.items():
        if not only or name in only:
            groups[name]=group(root,name+suffix,label,screens,install,hap)
            print('PASS',name,len(groups[name]['checks']),'verified frames')
    return dict(suffix=suffix,install=digest(install),hap=report['sha256'],groups=groups,
                count=sum(len(g['checks']) for g in groups.values()))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive',type=Path)
    cli.add_argument('suffix')
    cli.add_argument('--expanded',action='store_true')
    cli.add_argument('--only',nargs='+',default=[])
    cli.add_argument('--out',type=Path)
    args=cli.parse_args()
    result=run(args.archive,args.suffix,args.expanded,args.only)
    if args.out:
        args.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('PASS additional checks',result['count'],result['hap'])
