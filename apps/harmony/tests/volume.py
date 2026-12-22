"""Exercise the 20,000-product export boundary in tests/lab.py. Only the disposable fixture may be seeded."""
import argparse
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
from random import Random
import string
import time

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

ROWS = 20000
BATCH = 5000


def sample(n):
    # Intentionally hard to compress and easy to check after transport. No production data.
    text = ''.join(Random(n).choices(string.ascii_letters + string.digits, k=440))
    return [f"HM{n:05}", f"商品{n:05}", "盒", f"=备注{n}/{text}"]


def verify(raw):
    workbook = load_workbook(io.BytesIO(raw), read_only=True)
    try:
        sheet = workbook.active
        assert sheet.max_row == ROWS + 1 and sheet.max_column == 15
        seen = set()
        for row in sheet.iter_rows(min_row=2):
            key, name, unit, note = (row[j] for j in (0, 1, 5, 14))
            n = int(key.value[2:])
            assert note.data_type == 's' and n not in seen
            assert [key.value, name.value, unit.value, note.value] == sample(n)
            seen.add(n)
        assert seen == set(range(1, ROWS + 1))
        print('PASS', len(seen), 'distinct products and all literal notes', len(raw), 'bytes',
              hashlib.sha256(raw).hexdigest())
    finally:
        workbook.close()


def seed():
    port = int(os.environ['ERP_LAB_PORT'])
    if not 1024 <= port <= 65535:
        raise ValueError('Lab port must be on loopback')
    headers = {'X-ERP': '1', 'X-ERP-App': '1', 'X-ERP-Platform': 'harmony', 'X-ERP-Version': '1.0.0'}

    def request(method, route, body=None, binary=False):
        h = headers.copy()
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            h['Content-Type'] = 'application/json'
        elif body:
            h['Content-Type'] = 'application/octet-stream'
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=100)
        try:
            conn.request(method, '/api' + route, body, h)
            reply = conn.getresponse()
            if reply.getheader('X-ERP-Fixture') != 'harmony-disposable' or reply.status != 200:
                raise RuntimeError(f'Unexpected lab response for {route} ({reply.status})')
            content = reply.read()
            return content if binary else json.loads(content)
        finally:
            conn.close()

    assert request('GET', '/open')['harmony'] == 1
    user = dict(name='大单测试', company='工作簿验证',
                phone=os.environ['ERP_LAB_TEST_PHONE'], password=os.environ['ERP_LAB_TEST_PASSWORD'])
    auth = request('POST', '/signup', user)
    headers['Authorization'] = 'Bearer ' + auth['token']
    try:
        headers['X-ERP-Company'] = str(request('GET', '/me')['company']['id'])
        for start in range(1, ROWS, BATCH):
            wb = Workbook(write_only=True)
            sheet = wb.create_sheet('商品')
            sheet.append(['商品编号', '商品名称*', '基本单位*', '备注'])
            for i in range(start, start + BATCH):
                row = sample(i)
                cell = WriteOnlyCell(sheet, value=row.pop())
                cell.data_type = 's'
                sheet.append([*row, cell])
            buffer = io.BytesIO()
            wb.save(buffer)
            t = time.monotonic()
            result = request('POST', '/products/import', buffer.getvalue())
            assert result['count'] == BATCH
            print('Imported', start, '-', start+BATCH-1, round(time.monotonic()-t, 2), 's', flush=True)
        t = time.monotonic()
        data = request('GET', '/export/products', binary=True)
        print('Server export via loopback:', round(time.monotonic()-t, 2), 's', flush=True)
        verify(data)
    finally:
        request('POST', '/logout', {})


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable assertions')
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--seed', action='store_true')
    group.add_argument('--verify', type=Path)
    options = parser.parse_args()
    if options.seed:
        seed()
    else:
        verify(options.verify.read_bytes())
