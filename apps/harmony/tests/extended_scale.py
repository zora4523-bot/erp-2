"""Reconcile large integration-only exports against the same generated ERP documents."""
from collections import Counter
import hashlib
import io
import json
import time

from openpyxl import load_workbook
from scale import Store, DOCS, ITEMS


def verify(store, party):
    dates = f'?since={store.day}&until={store.day}'
    rejected = store.call('export/stock-moves',status=413)
    assert '20000' in rejected['error']
    print('PASS opening balances and sales beyond 20000 movements rejected with 413',flush=True)
    codes = {f'E{n:05}' for n in range(1,ITEMS+1)}
    issues = []
    for kind in ('stock-moves','inventory','compare','sales-activity'):
        route = 'export/'+kind+dates+(f'&party={party}' if kind=='stock-moves' else '')
        begin = time.monotonic()
        try:
            data = store.call(route)
            elapsed = round(time.monotonic()-begin,3)
            print('RECEIVED',kind,len(data),elapsed,'s',flush=True)
            book = load_workbook(io.BytesIO(data),read_only=True)
            try:
                note, columns, *rows = book.active.iter_rows(values_only=True)
                assert note[0] and columns[0]
                def field(name):
                    return columns.index(name)
                def values(names,row):
                    return tuple(row[field(name)] for name in names.split())
                if kind == 'sales-activity':
                    daily, total = rows
                    assert total[0] == '合计'
                    for row in (daily,total):
                        assert values('销售笔数 退货笔数 数量 净销售额 成本 毛利',row) == (DOCS,0,ITEMS,ITEMS*2,ITEMS,ITEMS)
                    rows = [daily]
                else:
                    if kind != 'stock-moves':
                        total = rows.pop()
                        assert '合计' in total[0]
                    assert len(rows)==ITEMS and {row[field('商品编号')] for row in rows} == codes
                    if kind == 'stock-moves':
                        assert all(values('变动数量 结存数量 单位成本',row) == (-1,1,1) for row in rows)
                        counts = Counter(row[field('业务单号')] for row in rows)
                        assert len(counts) == DOCS and set(counts.values()) == {2}
                    elif kind == 'inventory':
                        assert all(values('期末数量 期末金额',row)==(1,1) for row in rows)
                        assert values('期末数量 期末金额',total)==(ITEMS,ITEMS)
                    elif kind == 'compare':
                        assert all(values('销售净量 销售净额 进货净量',row)==(1,2,0) for row in rows)
                        assert values('销售净量 销售净额 进货净量',total)==(ITEMS,ITEMS*2,0)
                assert len(data)<24*1024*1024 and elapsed<60, 'Exceeded native inactivity or size budget'
                record = dict(rows=len(rows),seconds=elapsed,bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
                print('PASS',kind,json.dumps(record),flush=True)
            finally:
                book.close()
        except Exception as err:
            issues.append(kind)
            print('FAIL',kind,type(err).__name__,str(err)[:110],flush=True)
    if issues:
        raise RuntimeError('Verify failed: '+', '.join(issues))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable assertions')
    from urllib.parse import quote
    store = Store(False)
    try:
        record = store.call('parties?kind=customer&q='+quote('边界客户00001'))
        assert record['count'] == 1
        verify(store,record['rows'][0]['id'])
    finally:
        store.call('logout',{})
