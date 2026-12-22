"""Explicit, loopback-only tests/lab.py scenario for one synthetic order.

A reader first verifies the exact company and draft through the unmodified service, then
asks this fixture to substitute 503 for the first successful read and edit of that one
document. Requests still go to FastAPI exactly once. No tokens or document data are logged.
"""
import json
import re


class OrderReplies:
    def __init__(self, service):
        self.service = service
        self.selected = None
        self.trace = []

    async def __call__(self, scope, receive, send):
        if scope['type']!='http' or not re.fullmatch(r'/api/docs/[1-9]\d*',scope['path']):
            return await self.service(scope,receive,send)
        method=scope['method']
        headers=dict(scope['headers'])
        company=headers.get(b'x-erp-company',b'')
        if (method not in ('GET','PUT') or headers.get(b'x-erp-platform')!=b'harmony' or
                not company.isdigit() or int(company)<=0):
            return await self.service(scope,receive,send)
        target=(company,scope['path'])
        query=headers.get(b'x-erp-lab-observe') if method=='GET' else None
        if target!=self.selected and query!=b'start':
            return await self.service(scope,receive,send)
        hide=False

        async def report(message):
            nonlocal hide
            if message['type']=='http.response.start':
                status=message['status']
                if query in (b'start',b'status'):
                    if status==200 and query==b'start' and self.selected!=target:
                        self.selected=target
                        self.trace.clear()
                    if status==200 and self.selected==target:
                        proof=json.dumps(self.trace,separators=(',',':')).encode()
                        message=dict(message,headers=[*message.get('headers',[]),(b'x-erp-lab-trace',proof)])
                elif target==self.selected:
                    hide=status==200 and not any(r[0]==method for r in self.trace)
                    actual=503 if hide else status
                    if len(self.trace)<32:
                        self.trace.append((method,status,actual))
                    print('ORDER_REPLY',method,status,actual,flush=True)
                    if hide:
                        message={'type':'http.response.start','status':503,
                                 'headers':[(b'content-type',b'application/json'),(b'cache-control',b'no-store')]}
            if hide and message['type']=='http.response.body':
                if message.get('more_body'):
                    return
                message=dict(type='http.response.body',body=b'{"error":"Test service temporarily unavailable"}')
            await send(message)

        return await self.service(scope,receive,report)


def create():
    from erp.main import app
    return OrderReplies(app)
