"""End-to-end spreadsheet limits through ERP HTTP. Only an opt-in, disposable Harmony fixture is allowed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import http.client
import io
import json
import os
import time
from urllib.parse import quote
from uuid import uuid4

from openpyxl import Workbook, load_workbook

SHOP = '鸿蒙表格边界'
ITEMS = 20_000
DOCS = 10_000


class Store:
    def __init__(self, new):
        self.port = int(os.getenv('ERP_LAB_PORT','18084'))
        assert 1024 <= self.port <= 65535
        self.headers = {'X-ERP':'1', 'X-ERP-App':'1', 'X-ERP-Platform':'harmony', 'X-ERP-Version':'1.0.0'}
        assert self.call('open')['harmony'] == 1
        identity = dict(phone=os.environ['ERP_LAB_TEST_PHONE'],password=os.environ['ERP_LAB_TEST_PASSWORD'])
        auth = self.call('signup',dict(**identity,name='店长',company=SHOP)) if new else self.call('login',identity)
        self.headers['Authorization'] = 'Bearer ' + auth['token']
        me = self.call('me')
        assert me['company']['name'] == SHOP and me['company']['member']['role'] == 'owner'
        self.headers['X-ERP-Company'] = str(me['company']['id'])
        self.day = me['company']['today']

    def call(self, path, body=None, status=200, *, method=None):
        headers = self.headers.copy()
        if isinstance(body,dict):
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body).encode()
        elif body:
            headers['Content-Type'] = 'application/octet-stream'
        conn = http.client.HTTPConnection('127.0.0.1',self.port,timeout=108)
        try:
            conn.request(method or ('GET' if body is None else 'POST'),'/api/'+path,body,headers)
            r = conn.getresponse()
            assert r.getheader('X-ERP-Fixture') == 'harmony-disposable'
            data = r.read()
            if r.status != status:
                raise RuntimeError((path,r.status,json.loads(data).get('error','')))
            if status == 200 and (path.startswith('export/') or path.partition('?')[0].endswith('/export')):
                assert 'spreadsheetml.sheet' in (r.getheader('Content-Type') or '')
                return data
            return json.loads(data)
        finally:
            conn.close()

    def seed(self):
        for target, header in [('products',['商品编号','商品名称*','基本单位*','期初数量','期初成本']),('parties',['名称*','联系人'])]:
            path = 'products?size=1' if target == 'products' else 'parties?kind=customer&size=1&q='+quote('边界客户')
            existing = self.call(path)['count']
            assert existing <= ITEMS and existing % 5000 == 0
            for start in range(existing+1,ITEMS,5000):
                wb = Workbook(write_only=True)
                sheet = wb.create_sheet('表格')
                sheet.append(header)
                for i in range(start,start+5000):
                    code = f'{i:05}'
                    sheet.append(['E'+code,'货品'+code,'盒',2,1] if target == 'products' else ['边界客户'+code,'收货人'])
                buffer = io.BytesIO()
                wb.save(buffer)
                route = 'products/import' if target == 'products' else 'parties/import?kind=customer'
                begin = time.monotonic()
                assert self.call(route,buffer.getvalue())['count'] == 5000
                print('IMPORT',target,start,round(time.monotonic()-begin,2),'s',flush=True)

    def orders(self):
        party = self.call('parties?kind=customer&q='+quote('边界客户00001'))['rows'][0]['id']
        warehouse = self.call('warehouses')['rows'][0]['id']
        existing = self.call('docs?type=sale')['count']
        if existing >= DOCS:
            return party
        assert existing == 0, 'Order fixture partially populated, start in a fresh tenant.'
        products = []
        for page in range(1,41):
            products += [r['id'] for r in self.call(f'products?page={page}&size=500')['rows']]
        assert len(products) == len(set(products)) == ITEMS
        print('PRODUCTS ready',len(products),flush=True)

        def sale(index):
            selected = products[2*index:2*index+2]
            lines = [dict(product=i,qty='1',price='2') for i in selected]
            return self.call('docs',dict(type='sale',party=party,warehouse=warehouse,key=str(uuid4()),
                                           approve=True,lines=lines,note=f'边界{index:05}'))['id']
        start = time.monotonic()
        used = set()
        with ThreadPoolExecutor(max_workers=3) as workers:
            for j in range(0,DOCS,100):
                used.update(workers.map(sale,range(j,j+100)))
                if j % 1000 == 900:
                    print('ORDERS',len(used),round(time.monotonic()-start,2),'s',flush=True)
        assert len(used) == DOCS
        return party

    def check(self, party):
        dates = '?since='+self.day+'&until='+self.day
        duration = {}
        for route,count,key in [('stock',ITEMS,0),('parties?kind=customer&q='+quote('边界客户'),ITEMS,0),
                                ('docs?type=sale&status=done',DOCS,0),('sales'+dates,ITEMS,0),
                                ('statement/'+str(party)+dates,DOCS+2,2)]:
            kind = route.split('/')[0].split('?')[0]
            begin = time.monotonic()
            data = self.call('export/'+route)
            elapsed = round(time.monotonic()-begin,3)
            print('RECEIVED',kind,len(data),elapsed,'s',flush=True)
            assert len(data) < 24*1024*1024 and elapsed < 90
            book = load_workbook(io.BytesIO(data),read_only=True)
            try:
                rows = list(book.active.iter_rows(values_only=True))
            finally:
                book.close()
            body = rows[2:] if kind == 'statement' else rows[1:]
            assert len(body) == count,(kind,len(body),count)
            detail = body[1:-1] if kind == 'statement' else body
            assert len({line[key] for line in detail}) == len(detail)
            if kind == 'stock':
                assert all(row[4] == 1 and row[6] == 1 for row in detail)
            elif kind == 'docs':
                assert all(row[6] == 2 and row[7] == 4 and row[11] == '已审核' for row in detail)
            elif kind == 'sales':
                assert all(row[3] == row[4] == 1 and row[5] == 2 and row[8] == 1 for row in detail)
            elif kind == 'parties':
                assert sum(Decimal(str(row[4] or 0)) for row in detail) == DOCS*4
            else:
                assert body[0][5] == 0 and body[-1][5] == DOCS*4
                assert sum(row[4] for row in detail) == DOCS*4
            duration[kind] = dict(rows=len(body),seconds=elapsed,bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
            print('PASS',kind,json.dumps(duration[kind]),flush=True)
        if self.call('docs?type=sale')['count'] == DOCS:
            product = self.call('products?size=1')['rows'][0]['id']
            warehouse = self.call('warehouses')['rows'][0]['id']
            self.call('docs',dict(type='sale',party=party,warehouse=warehouse,key=str(uuid4()),approve=False,
                                  lines=[dict(product=product,qty='1',price='2')]))
        error = self.call('export/docs?type=sale',status=413)
        assert '10000' in error['error']
        print('PASS 10001 documents rejected with 413; no silent truncation',flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--seed',action='store_true',help='Create an isolated account with synthetic data')
    args = p.parse_args()
    if not __debug__:
        p.error('Enable assertions')
    store = Store(args.seed)
    try:
        store.seed()
        store.check(store.orders())
    finally:
        store.call('logout',{})
