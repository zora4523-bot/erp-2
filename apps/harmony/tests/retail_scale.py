"""Generate up to 80,004 single-line operations in a fresh, opt-in HTTP fixture. No direct SQL."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import time
from uuid import uuid4

from openpyxl import load_workbook

from scale import Store


def run(n, directory):
    os.environ['ERP_LAB_TEST_PHONE'] = '17'+str(secrets.randbelow(10**9)).zfill(9)
    os.environ['ERP_LAB_TEST_PASSWORD'] = secrets.token_hex(10)+'D7'
    shop = Store(True)
    api = shop.call
    today = date.fromisoformat(shop.day)
    days = [str(today-timedelta(days=j)) for j in range(min(n,731))]
    count = Counter(days[j % len(days)] for j in range(n))
    span = '?since='+days[-1]+'&until='+days[0]
    wh = api('warehouses')['rows'][0]['id']
    f1 = api('funds')['rows'][0]['id']
    f2 = api('funds',dict(name='数据核对账户'))['id']
    api('settings',dict(points_rate='1',auto_approve=True),method='PUT')
    api('commission/plans',dict(key=str(uuid4()),basis='sales',rate='5',effective_from=days[-1]))
    pairs = []
    for i in range(4):
        customer = api('parties',dict(kind='customer',name='联调会员'+str(i)))['id']
        item = api('products',dict(name='联调商品'+str(i),unit='件',retail_price='10',trade_price='10',
            buy_price='4',opening=[dict(warehouse=wh,qty=str(2*n+16),price='4')]))['id']
        pairs.append((customer,item))

    def add(i, action):
        party, product = pairs[i%len(pairs)]
        base = dict(key=str(uuid4()),party=party,warehouse=wh)
        day = days[i%len(days)]
        body = dict(**base,date=day,lines=[dict(product=product,qty='1',price='10')])
        if action=='retail':
            return api('retail/checkout',dict(**body,type='sale',paid='10',paid_fund=f1))
        if action=='order':
            return api('docs',dict(**body,type='sale_order',approve=True))
        if action=='exchange':
            return api('exchanges',dict(**base,approve=True,lines=[dict(product=product,qty='1',unit_points='3')]))
        assert action=='cash'
        return api('cash',dict(key=base['key'],type='move',funds=[dict(fund=f1,amount='1'),dict(fund=f2,amount='1')]))

    modes = ('retail','order','exchange','cash')
    recorded = {}
    begin = time.monotonic()
    for mode in modes:
        ids = set()
        with ThreadPoolExecutor(max_workers=3) as workers:
            for j in range(0,n,100):
                for r in workers.map(lambda i: add(i,mode),range(j,min(j+100,n))):
                    ids.add(r['id'])
                if len(ids)%1000==0 or len(ids)==n:
                    print('STORED',mode,len(ids),round(time.monotonic()-begin,2),'s',flush=True)
        assert len(ids)==n
    wallets = {r['id']:float(r['balance']) for r in api('funds')['rows']}
    assert (wallets[f1],wallets[f2])==(9*n,n)
    assert sum(float(api('retail/points/'+str(party))['points']) for party,_ in pairs)==7*n
    assert sum(float(api('products/'+str(p))['stocks'][0]['qty']) for _,p in pairs)==4*(2*n+16)-2*n
    print('PASS stock, points and funds',4*(2*n+16)-2*n,7*n,9*n,n,flush=True)
    paths = dict(retail='retail/export'+span,exchanges='exchanges/export'+span,orders='export/orders'+span+'&group=detail',
                 commission='export/commission'+span+'&by=maker&view=detail',transfers='export/transfers'+span,
                 cash='export/cash'+span+'&type=move',activity='export/sales-activity'+span)
    expect = dict(retail={'实收':10,'数量':1,'积分':10},exchanges={'数量':1,'实收积分':3},
                  orders={'原订数量':1,'原订金额':10,'待交金额':10},commission={'净销售额':10,'应计提成':0.5},
                  transfers={'金额':1,'冲回后有效金额':1},cash={'金额':1})
    issues,refs = [],{}
    for label,path in paths.items():
        try:
            start = time.monotonic()
            data = api(path)
            elapsed = round(time.monotonic()-start,3)
            print('RECEIVED',label,len(data),elapsed,'s',flush=True)
            assert data[:4]==b'PK\x03\x04' and len(data)<24*1024*1024 and elapsed<60
            book = load_workbook(io.BytesIO(data),read_only=True)
            try:
                source = book.active.iter_rows(values_only=True)
                titles = next(source)
                if titles[0] not in ('日期','小票号','单号','订单号'):
                    titles = next(source)
                rows = list(source)
            finally:
                book.close()
            summary = [r for r in rows if r[0] in ('合计','分类汇总','汇总')]
            rows = [r for r in rows if r[0] not in ('合计','分类汇总','汇总')]
            refs[label] = {r[0] for r in rows}
            assert len(refs[label])==len(rows)==(len(days) if label=='activity' else n),(titles,len(rows),rows[-1])
            if label=='activity':
                assert len(summary)==1
                for row in rows+summary:
                    volume = n if row[0]=='合计' else count[row[0]]
                    assert volume>0
                    assert [row[titles.index(k)] for k in ('销售笔数','数量','净销售额','成本','毛利')]==[volume,volume,10*volume,4*volume,6*volume]
            else:
                for header,value in expect[label].items():
                    k = titles.index(header)
                    assert all(row[k]==value for row in rows),(header,rows[0][k],value)
                    if label in ('orders','commission','transfers'):
                        assert len(summary)==1 and summary[0][k]==n*value,(header,summary)
                if label=='cash':
                    assert [r[7] for r in summary if r[2]=='资金调拨合计']==[n]
                if label in ('retail','commission','orders'):
                    i = titles.index('订单日期' if label=='orders' else '日期')
                    assert Counter(str(r[i])[:10] for r in rows)==count
            recorded[label] = dict(rows=len(rows),seconds=elapsed,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),
                ids=hashlib.sha256('\n'.join(sorted(refs[label])).encode()).hexdigest())
            if n<=100:
                (directory/f'{label}.xlsx').write_bytes(data)
            print('PASS',label,json.dumps(recorded[label]),flush=True)
        except Exception as exc:
            issues.append(label)
            print('FAIL',label,type(exc).__name__,str(exc)[:330],flush=True)
    assert not issues,issues
    assert refs['retail']==refs['commission'] and refs['transfers']==refs['cash']
    rejected=[]
    if n==20000:
        for mode in modes:
            add(n,mode)
        for label,path in paths.items():
            if label=='activity':
                continue
            error = api(path,status=413)['error']
            assert '20000' in error
            rejected.append(label)
            print('PASS rejected 20001',label,413,flush=True)
    api('logout',{})
    result = dict(documents=n,days=len(days),exports=recorded,overLimit=rejected)
    (directory/'retail-scale.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS independent totals and matching sets of retail/commission, transfer/cash',flush=True)


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    p = argparse.ArgumentParser()
    p.add_argument('--count',type=int,choices=[32,1000,20000],default=32)
    args = p.parse_args()
    run(args.count,Path(os.environ['ERP_HARMONY_OUT']))
