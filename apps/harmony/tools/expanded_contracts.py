"""Compare the two HarmonyOS builds against their own fixed baselines. Never merge the server versions."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

from contracts import OUT, SOURCE, spec, methods, protocol
from integrate import PIN

# These are changes against the third-party sample, not permission presets. Keep the original rows.
ADDITIONS = {
    'F05': ('/customer-prices', '等级、客户分配、批量改价。仍无客户多地址簿。'),
    'F06': ('/retail /retail/returns /exchange', '按规则累计积分、原单退货扣回、兑换和作废。无会员充值与储值账。'),
    'F09': ('/reports/commission', '员工提成方案、停用与计算。无独立业务员名册。'),
    'F11': ('/products /product-kits', '商品批量预览和应用，组合套餐。无多维属性组合。'),
    'F12': ('/customer-prices /product-kits', '客户等级价和套餐条码。'),
    'F14': ('/docs/:type/new /product-kits', '表格导入明细及套餐展开，无序列号、批次和生产日期模型。'),
    'F15': ('/reports/orders', '按订单核对销售履约。'),
    'F16': ('/retail', '快捷选品、收银偏好、会话内挂单取单、小票和结算。'),
    'F17': ('/retail /reports/sales', '小票记录与销售活动。'),
    'F18': ('/retail/returns', '原小票退货与模板导入、预览退款和积分冲回。'),
    'F20': ('/reports/orders', '进货订单履约分析。'),
    'F23': ('/invoices', '内部销售和进货开票台账。无税控开票、购销支出子账。'),
    'F24': ('/stock/moves /reports/inventory', '商品收发分析、流水扩展筛选及导出。'),
    'F30': ('/product-kits', '套餐按组成商品销售，不生产成品或拆回原料，不能替代组拆单。'),
    'F31': ('/retail /retail/returns /exchange /product-kits', '复用 Scan Kit 系统扫码，未接安卓专属广播。'),
    'F32': ('/funds/transfers', '资金调拨列表、明细和导出。与仓库调拨分开。'),
    'F35': ('/invoices', '销售开票关联与可开金额。没有外发账单。'),
    'F36': ('/invoices', '进货收票关联与可开金额。没有外发账单。'),
    'F40': ('/reports/compare /reports/sales', '进销对比、销售活动。成本按实际权限。'),
    'F42': ('/reports/compare /reports/orders', '进货履约和进销对比，单据明细保留原入口。'),
    'F43': ('/reports/commission', '提成方案、员工计算、导出。仍无通用考核体系。'),
    'F44': ('/invoices', '内部开票登记、关联单据和撤销。不对外开税票或发布链接。'),
    'F46': ('/retail', '结算后可进入打印预览。系统打印机和蓝牙机的纸型仍需实机验收。'),
    'F50': ('/settings /retail', '积分比例与收银偏好。没有通用字段编辑器。'),
    'F52': ('/members', '沿用 21 项权限，额外检查报表和扩展端点的组合授权。'),
    'F53': ('/members', '本人、成本、仓库限制延续到报表和套餐等入口。无逐账户 ACL。'),
    'F55': ('/vendor', '厂商可维护其他端页面版本，不能代替样本的 ROOT 管理页。'),
}


def delta(old, new):
    source, result = methods(old), methods(new)
    assert len(source) == 150 and len(result) == 152 and source.keys() < result.keys()
    assert result.keys()-source.keys() == {'POST /api/reminders','DELETE /api/reminders'}
    edits = {name for name, data in source.items() if data != result[name]}
    assert edits == {'POST /api/devices','DELETE /api/devices/{ref}','POST /api/login/device'}
    assert all(protocol(result[name]) == protocol(data) for name,data in source.items())
    schemas = new['components']['schemas']
    prev = old['components']['schemas']
    assert schemas.keys()-prev.keys() == {'ReminderIn'}
    assert all(schemas[key] == data for key,data in prev.items())
    return source, result, edits


def primary_changes(primary, expanded):
    a, b = methods(primary), methods(expanded)
    assert len(a) == 81 and a.keys() < b.keys()
    assert {k for k,v in a.items() if protocol(v) != protocol(b[k])} == {'GET /api/stock/moves'}
    parameters = lambda m: {k['name']:k for k in m['GET /api/stock/moves']['parameters']}
    before, after = parameters(a), parameters(b)
    assert all(after[k] == v for k,v in before.items())
    added = after.keys()-before.keys()
    assert added == {'source','product_q','category','party','account','q'}
    assert not any(after[k]['required'] for k in added)
    new = expanded['components']['schemas']
    old = primary['components']['schemas']
    for name, declaration in old.items():
        fields = new[name]
        if name in ('DocIn','SettingsIn'):
            prop = 'kits' if name == 'DocIn' else 'points_rate'
            assert prop not in fields.get('required',[])
            original = {k:v for k,v in fields['properties'].items() if k!=prop}
            assert fields | {'properties':original} == declaration
        else:
            assert declaration == fields, name
    return a


def reference_rows():
    with (OUT/'functions.csv').open(encoding='utf-8-sig') as src:
        records = list(csv.reader(src))[1:]
    assert [r[0] for r in records] == [f'F{i:02}' for i in range(1,56)]
    rows = []
    for key,name,pages,status,location,rule,note in records:
        routes, more = ADDITIONS.get(key,('',''))
        # The third-party sample combines loyalty points and stored value as a single row.
        level = '部分' if key=='F06' else status
        rows.append((key,name,pages,status,level,location,rule,note,routes,more))
    assert Counter(row[4] for row in rows) == {'对应':20,'部分':28,'缺项':7}
    return rows


def make_tables(folder, primary, baseline, expanded):
    current = primary_changes(primary, expanded)
    source, result, edits = delta(baseline, expanded)
    with (folder/'operations.csv').open(encoding='utf-8-sig') as stream:
        tested = {m+' /api'+path:(int(count),ok) for m,path,count,ok in list(csv.reader(stream))[1:]}
    assert set(result) == set(tested) and all(n > 0 for n,_ in tested.values())
    assert {k for k,(_,ok) in tested.items() if ok=='否'} == {
        'GET /api/health','GET /api/app/check','POST /api/app/report'}
    rows = []
    related = {'POST /api/docs':'DocIn.kits', 'PUT /api/docs/{ref}':'DocIn.kits',
               'PUT /api/settings':'SettingsIn.points_rate','GET /api/stock/moves':'六项可选筛选'}
    for name,op in sorted(result.items()):
        if name not in source:
            relation = '新增只读待办授权管理'
        elif name in edits:
            relation = '三端共用说明，请求响应一致'
        else:
            relation = '声明一致'
        note = related.get(name,'')
        if name not in current:
            note = '其他端页面分发' if '/api/app/' in name or '/api/vendor/bundles' in name else '扩展业务'
        rows.append((name,op['summary'],'是' if name in current else '否','是' if name in source else '否',
                     relation,note,*tested[name]))
    return {
        'contracts.csv': (['操作','用途','鸿蒙主版','联调原端','相对联调原端','相对主版增量','传输层成功次数','页面或生命周期成功'], rows),
        'functions.csv': (['组','参考功能','参考页','主版关系','扩展关系','主版入口','主版权限','主版说明','扩展相关入口','扩展变化与边界'], reference_rows())
    }


def main():
    if not __debug__:
        raise SystemExit('Run with assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path,help='Expanded source ZIP, no installed binaries')
    parser.add_argument('--out',type=Path,default=OUT/'expanded')
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as z:
        expanded = z.read('erp-2/'+SOURCE)
    baseline = spec(PIN)
    primary = spec('')
    for name,(columns, rows) in make_tables(args.out, *map(json.loads,(primary,baseline,expanded))).items():
        data = io.StringIO()
        writer = csv.writer(data,lineterminator='\n')
        writer.writerow(columns)
        writer.writerows(rows)
        content = data.getvalue().encode('utf-8-sig')
        path = args.out/name
        if args.check:
            assert path.read_bytes() == content, name
        else:
            path.write_bytes(content)
        print(name,len(rows),sha256(content).hexdigest())
    print('PASS primary 81, four-client 150, integration 152, original API requests, responses and models preserved')
    print('SHA256',*(sha256(data).hexdigest() for data in (primary,baseline,expanded)))


if __name__ == '__main__':
    main()
