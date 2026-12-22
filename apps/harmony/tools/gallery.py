"""Create a private, offline index of one emulator run. Never copy the index or screenshots to docs/static."""
import argparse
import csv
import re
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
from acceptance import digest, read, SNAPSHOT

GROUPS = [
    ('trade','销售与退款','emulatorTrade'),
    ('company','企业切换','emulatorCompanies'),
    ('roles','岗位菜单','emulatorRoles'),
    ('menus','页面巡检','emulator'),
]
TRADE = {
    'draft': ('订单草稿','seed'), 'approved':('订单已审核','approved'), 'sale-new':('订单转销售',None),
    'sale':('销售单已生效','sale'), 'receipt-confirm':('确认收款',None), 'receipt-done':('收款已完成','receipt'),
    'preview':('打印预览',None), 'return-new':('从原单开退货单',None), 'return':('退货已生效','return'),
    'refund-confirm':('确认退款',None), 'refund-done':('退款已完成','refund'),
}
COMPANY = ['加入前选企','加入第二家企业','销售员入口','切回第一家企业','老板入口',
           '企业已冻结','从受阻企业退出','进入仍可用的企业','复核销售员入口','退出登录']


RETAIL = {
    'picks':('快捷选品',None), 'basket':('两瓶待结算',None), 'park':('挂单未动账','hold'),
    'resume':('返回收银取单',None), 'receipt':('结算后查看小票','checkout'),
    'preview':('核算部分退货','preview'), 'refund':('退款并扣回积分','refund'), 'logout':('退出后',None),
}


def extended_summary(root, receipt):
    snapshot = SNAPSHOT.parent/'expanded/checks.json'
    data = read(snapshot)
    runs = data['device']
    assert runs is not None and digest(root/'install.json') == runs['install']
    date = datetime.fromtimestamp(receipt['updateTime']/1000,tz=timezone.utc).date().isoformat()
    mapped = dict(sameInstall=dict(receiptSha256=runs['install']), dateUTC=date, lab=data['hap'])
    sections = {k:v for k,_,v in GROUPS}
    sections.update(recovery='emulatorRecovery', editor='emulatorEditor', retail='emulatorRetail')
    assert set(runs['groups']) == set(sections)
    for name,key in sections.items():
        proof = runs['groups'][name]
        folder = root/name
        assert digest(folder/'device.json') == proof['run']
        assert digest(folder/'frames.json') == proof['frames']
        screens = [r['screen'] for r in read(folder/'device.json')['checks']]
        frames = read(folder/'frames.json')
        assert len(set(screens)) == len(frames) == proof['images']
        report = dict(screens=screens,runSha256=proof['run'],captureHashes={p:v['sha256'] for p,v in frames.items()})
        if 'ledger' in proof:
            assert digest(folder/'ledger.json') == proof['ledger']
            report.update(ledger=read(folder/'ledger.json'),ledgerSha256=proof['ledger'])
        if name == 'roles':
            report['roles'] = read(folder/'menus.json')
        mapped[key] = report
    assert digest(snapshot.parent/'menus.csv') == data['tables']['menus.csv']
    return mapped


def link_system(groups,archive,data):
    """Include separately witnessed system dialogs. Keep them out of automated step counts."""
    index=archive/'tests'/('system'+data['suffix']+'.csv')
    if not index.is_file():
        return
    steps={g['key']+'/'+row['screen']:row for g in groups for row in g['rows']}
    previous=0
    last=None
    with index.open(encoding='utf-8-sig',newline='') as f:
        rows=csv.reader(f)
        assert next(rows)==['编号','归档位置','测试机2文件时间UTC','SHA-256','字节','图册步骤','观察画面']
        for number,name,when,sha,size,step,label in rows:
            assert re.fullmatch(r'\d{3}',number) and int(number)>previous
            previous=int(number)
            assert re.fullmatch(r'screens/'+number+r'-[a-zA-Z0-9_-]+\.jpeg',name)
            assert (archive/name).stat().st_size==int(size) and digest(archive/name)==sha,name
            dt=datetime.fromisoformat(when)
            assert dt.utcoffset()==timezone.utc.utcoffset(None) and (not last or dt>=last)
            last=dt
            if step:
                assert label and len(label)<48 and step in steps
                steps[step].setdefault('witness',[]).append(dict(image=name,sha256=sha,label=label,utc=when))
    required=('limits/cancelled','limits/slip','limits/bluetooth','media/first','media/second','media/picked')
    assert all(steps[key].get('witness') for key in required)
    delivery=[item for item in steps['notice/enabled'].get('witness',[]) if item['label']=='自然送达的系统通知']
    if delivery:
        back=[item for item in steps['notice/returned'].get('witness',[]) if item['label']=='点击通知后返回']
        assert len(delivery)==len(back)==1
        opening=datetime.fromisoformat(delivery[0]['utc'])
        returned=datetime.fromisoformat(back[0]['utc'])
        notice=data['groups']['notice']
        retire=read(archive/'tests'/notice['location']/'receipt.json')['retired']
        reads=notice['result']['postDraftReads']
        assert reads and datetime.fromisoformat(reads[0])<=opening<=returned<=datetime.fromisoformat(retire)
        for key in ('notice/enabled','notice/returned'):
            steps[key]['note']=(f'合成草稿新增后记录到 {len(reads)} 次独立授权的成功查询。'
                                '实测从系统通知点击回到应用。作废草稿后计数复原，已关闭提醒。系统调度不保证固定时限。')


def attach(groups, archive, source, summary, expanded):
    from extra_evidence import run
    data=read(source)
    assert data['hap']==summary['lab']['sha256'] and data['install']==summary['sameInstall']['receiptSha256']
    assert data==run(archive,data['suffix'],expanded)
    labels={
        'limits':['保持登录确认','未开启保持登录','相机不可用','未审核订单','取消系统打印','切换小票','蓝牙未打印','独立复查'],
        'media':['首次识别','同码累加','保存盘点草稿','上传相册图片','重新打开商品','退出后复核'],
        'notice':['演示账号登录','企业首页','查看提醒开关','开启后回到桌面','回到应用','关闭提醒','退出登录'],
        'update':['断网冷启动','重新连接','一行未保存新单','已登录时要求更新','退出后仍须更新','冷启动时要求更新','清理本机状态','恢复到登录页','复查同一企业的新单','复查后退出'],
        'postcommit':['原始草稿','进入编辑','增加五瓶','请求结果待核对','已保存的版本','复查并退出'],
        'import':['准备导入','取消选择','拒绝超限表格','导入五千个商品','回读后退出'],
        'export':['新企业登录','选择商品导出','已保存工作簿','回读后退出'],
        'invoice':['选一张销售单','部分登记','查登记明细','撤销前确认','已撤销登记','退出后复查'],
        'rewards':['输入兑换数量','兑换已生效','作废前确认','积分退回','退出后复查'],
        'bundle':['厂商后台选择文件','拒绝超限包','登记草稿','退出后核对'],
        'terminal':['编辑老板偏好','老板设置生效','员工独立偏好','保存员工设置','岗位与仓库变化','恢复默认','老板设置仍在','复原并退出'],
        'delayed':['小票明细导出','小票等待响应','小票保存成功','已审核兑换导出','兑换等待响应','兑换保存成功','回读并退出'],
    }
    for kind in ('postcommit','import','export','invoice','rewards','terminal','delayed','bundle','limits','media','notice','update'):
        if kind not in data['groups']:
            continue
        group=data['groups'][kind]
        folder='tests/'+group['location']+'/'
        report=group['result']
        rows=[]
        for name,item in zip(labels[kind],group['checks'],strict=True):
            tag=item['screen']
            state=None
            if kind=='postcommit':
                note='详情首次读取被改为 503，随后自动重试。保存已提交但回执为 503，只写入一次。独立复查草稿合计 1,515 元，版本 2。'
                if report.get('inspection') and tag in ('editor','changed','reconcile'):
                    note+='本次使用模拟器截图识别，点击之前再核对画面。'
            elif kind=='import':
                note='取消和超限后商品数都为零。5,000 行表格导入后由独立会话重新导出，逐行核对包含等号的长备注。'
            elif kind=='export':
                f=report['file']
                delta=f['pairedTotal']['observedDeltaMiB']
                note=f"独立回读 20,000 行，{f['bytes']:,} 字节。主进程和渲染进程 PSS 合计峰值比基线高 {delta:.2f} MiB。"
            elif kind=='limits':
                note='未设置锁屏密码，保持登录没有开启。相机不可用时提示改用相册。系统打印取消，蓝牙路径返回“'+report['bluetooth']+'”。订单仍是 45.75 元草稿，打印 0 次。'
            elif kind=='media':
                note='从系统图库连续两次识别同一合成二维码，盘点草稿一行两瓶，库存仍为 17 瓶。上传后用另一会话读回 JPEG，核对 961 个采样点。'
            elif kind=='notice':
                reads=len(report['postDraftReads'])
                note=f'开启后新增一张合成草稿，期间记录到 {reads} 次独立授权的成功查询。作废草稿后计数复原，已关闭提醒。此处只核对开关、查询与清理。自然送达另需系统通知和点击回到应用的证据。'
            elif kind=='update':
                note='测试服务将最低版本提高到 1.1.0。已登录时和冷启动均收到 426，退出请求成功。恢复后重新登录，未保存的新单为空。库存仍为 17 箱，仅有期初单。'
            elif kind=='invoice':
                stage={'selection':0,'partial':0,'receipt':1,'confirm':1,'reversed':2,'logout':3}[tag]
                state={**report['states'][stage],'unit':'瓶','receivable':'37.50'}
                note='对 37.50 元销售单登记 12.25 元，再撤销登记。发票台账不改变应收。'
            elif kind=='rewards':
                stage={'draft':0,'redeemed':1,'confirm':1,'void':2,'logout':3}[tag]
                state={**report['states'][stage],'unit':'瓶','receivable':0}
                note='兑换一瓶扣 5 积分。作废时恢复库存和积分，资金不动。'
            elif kind=='bundle':
                delta=report['memory']['pairedTotal']['observedDeltaMiB']
                note=f'模拟器选择 30 MiB 的纯文字测试包，服务端仅登记草稿。超出 1 字节时拒绝。两进程合计 PSS 峰值比基线高 {delta:.2f} MiB。'
            elif kind=='terminal':
                restart='首次重启停在恢复页，手动重返空登录页后' if report['reentry']['operatorReturn'] else '重启后直接出现空登录页。重新登录后'
                note='同一企业内老板和员工的收银设置独立。员工改任店长并限制仓库。'+restart+'保留员工本人的偏好。最后两人均恢复默认。'
            else:
                note='服务器分别延迟 15 秒后处理。回读下载目录的两个工作簿，核对小票实收 37.50 元、兑换实收 5 积分。'
            rows.append(dict(name=name,screen=tag,note=note,expected=item['expected'],ledger=state,
                             image=folder+item['image'],sha256=group['files'][item['image']]))
        if kind=='postcommit' and report.get('inspection'):
            by_tag={r['screen']:r for r in rows}
            for at,tag,name in [('editor','qty2','2 瓶'),('editor','qty3','3 瓶'),
                                ('changed','qty4','4 瓶'),('changed','qty5','5 瓶'),
                                ('reconcile','resume','关闭提示后'),('reconcile','guard','离开编辑页前')]:
                by_tag[at].setdefault('witness',[]).append(dict(label=name,image=folder+'vision/'+tag+'.jpeg',
                    sha256=report['inspection']['frames'][tag]))
        groups.append(dict(key=kind,title=group['title'],file=folder+'device.json',rows=rows))


def render(archive, folder, expanded=False, extra=None):
    root = archive / 'tests' / folder
    receipt = read(root/'install.json')
    summary = extended_summary(root,receipt) if expanded else read(SNAPSHOT)
    assert summary['sameInstall']['receiptSha256'] == digest(root/'install.json')
    assert receipt['installInputSha256'] == summary['lab']['sha256']
    assert digest(archive/'build'/summary['lab']['file']) == summary['lab']['sha256']
    ledger = {r['stage']:r for r in summary['emulatorTrade']['ledger']}
    assert digest(root/'trade'/'ledger.json') == summary['emulatorTrade']['ledgerSha256']
    source = SNAPSHOT.parent/'expanded' if expanded else SNAPSHOT.parent
    with (source/'menus.csv').open(encoding='utf-8-sig') as file:
        roles = {r['标识']:r for r in csv.DictReader(file)}
    groups = []
    sections = list(GROUPS)
    if expanded:
        sections.insert(0,('retail','收银与退货','emulatorRetail'))
        till = {r['stage']:r for r in summary['emulatorRetail']['ledger']}
    if 'emulatorRecovery' in summary:
        assert digest(root/'recovery'/'ledger.json') == summary['emulatorRecovery']['ledgerSha256']
        sections.append(('recovery','草稿恢复','emulatorRecovery'))
    if 'emulatorEditor' in summary:
        assert digest(root/'editor'/'ledger.json') == summary['emulatorEditor']['ledgerSha256']
        sections.append(('editor','五百行订单','emulatorEditor'))
    for group, title, key in sections:
        base = root/group
        data = read(base/'device.json')
        assert data['install'] == receipt and data['completed']
        report = summary[key]
        assert [row['screen'] for row in data['checks']] == report['screens']
        assert report['runSha256'] == digest(base/'device.json')
        rows = []
        for index, row in enumerate(data['checks']):
            screen = row['screen']
            path = base/row['image']
            assert path.parent == base and path.suffix == '.jpeg'
            sha = digest(path)
            assert sha == report['captureHashes'][path.name]
            name, state, note = row['expected'], None, ''
            if group == 'roles':
                role, position = screen.split('-')
                meta = roles[role]
                name = meta['岗位'] + (' · 入口' if position=='menu' else ' · 退出')
                note = '成本' + meta['成本'] + '　' + meta['数据范围'] + '　' + ' / '.join(report['roles'][role]['tabs'])
            elif group == 'retail':
                name,stage = RETAIL[screen]
                if stage:
                    current = till[stage]
                    state = {**current,'receivable':current['due'],'unit':'瓶'}
                if screen == 'preview':
                    note = '按原小票核算。库存、实收和积分与结算后相同。'
            elif group == 'trade':
                name, stage = TRADE[screen]
                state = ledger[stage] if stage else None
                if screen == 'preview':
                    note = '仅预览。后续独立回读确认打印次数仍为 0。'
            elif group == 'company':
                name = COMPANY[index]
            elif group == 'editor':
                note = '五百行订单仍为草稿。独立回读首行数量从 1 到 6，合计从 1,500 到 1,515 元。'
            elif group == 'recovery':
                note = '独立回读两个企业。库存分别保持 17 和 0，原店仅有期初入库单，两店均未新增单据。'
            elif screen in ('login','logout'):
                name = '首次登录' if screen == 'login' else '退出后'
            rows.append(dict(name=name,screen=screen,note=note,expected=row['expected'],ledger=state,
                             image=str(path.relative_to(archive).as_posix()),sha256=sha))
        groups.append(dict(key=group,title=title,file=str((base/'device.json').relative_to(archive).as_posix()),rows=rows))
    if extra is not None:
        attach(groups,archive,extra,summary,expanded)
        link_system(groups,archive,read(extra))
    model = dict(groups=groups,date=summary['dateUTC'],file=summary['lab']['file'],sha256=summary['lab']['sha256'])
    template = Path(__file__).with_name('gallery.html').read_text(encoding='utf-8')
    if expanded:
        template = template.replace('鸿蒙设备验收', '鸿蒙扩展版验收')
    page = template.replace('__VERIFIED_DATA__',json.dumps(model,ensure_ascii=False).replace('<',r'\u003c'))
    count = sum(len(g['rows']) for g in groups)
    page = page.replace('__COUNT__',escape(str(count)))
    return page, count, model['file']


def build(archive, folder, expanded=False, extra=None):
    page, count, artifact = render(archive, folder, expanded, extra)
    (archive/'设备验收图册.html').write_text(page,encoding='utf-8')
    print('PASS offline index', count, 'verified images', artifact)


if __name__ == '__main__':
    cmd = argparse.ArgumentParser()
    cmd.add_argument('archive', type=Path)
    cmd.add_argument('run',type=str,help='Directory under tests/ with HDC reports and installation receipt')
    cmd.add_argument('--expanded',action='store_true',help='Read the isolated integration report instead')
    cmd.add_argument('--extra',type=Path,help='Verified supplementary HDC report from extra_evidence.py')
    args = cmd.parse_args()
    if not __debug__ or not args.run.isascii() or not args.run.isalnum():
        cmd.error('Enable assertions and supply one alphanumeric run name')
    build(args.archive.resolve(),args.run,args.expanded,args.extra)
