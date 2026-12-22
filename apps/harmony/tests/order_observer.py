"""Independent observer for an order in an opt-in disposable test instance."""
import http.client
import json
import os


def trace(shop, doc, *, start=False):
    port=int(os.environ['ERP_LAB_PORT'])
    if not 1024 <= port <= 65535 or not __debug__:
        raise ValueError('Use the temporary lab on its loopback port with assertions enabled')
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=10)
    try:
        conn.request('GET','/api/docs/'+str(doc),headers={
            'x-erp':'1', 'x-erp-app':'1', 'x-erp-platform':'harmony', 'x-erp-version':'1.0.0',
            'x-erp-company':str(shop.company),'authorization':'Bearer '+shop.token,
            'x-erp-lab-observe':'start' if start else 'status'})
        reply=conn.getresponse()
        assert reply.status==200 and reply.getheader('x-erp-fixture')=='harmony-disposable'
        raw=reply.getheader('x-erp-lab-trace')
        if raw is None:
            raise RuntimeError('Missing LAB_EDITOR_FAULTS=1 test fixture')
        result=json.load(reply)
        assert result['type']=='sale_order' and result['status']=='draft' and len(result['lines'])==500
        return json.loads(raw)
    finally:
        conn.close()


def verify_history(rows):
    assert rows[:2]==[['GET',200,503],['GET',200,200]], rows
    assert [r for r in rows if r[0]=='PUT']==[['PUT',200,503]], rows
    assert len(rows)<32
    assert all(r==['GET',200,200] or r==['PUT',200,503] for r in rows[2:]),rows
