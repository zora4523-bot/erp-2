"""In-memory tests for the optional isolated order fixture. No device, database or account."""
import asyncio
import json
import unittest

from order_replies import OrderReplies
from order_observer import verify_history


class ReplyTest(unittest.TestCase):
    def setUp(self):
        self.calls = 0
        self.status = 200

        async def echo(scope, receive, send):
            self.calls += 1
            await send(dict(type='http.response.start',status=self.status,headers=[(b'content-length',b'6')]))
            await send(dict(type='http.response.body',body=b'Sam',more_body=True))
            await send(dict(type='http.response.body',body=b'ple'))
        self.service = OrderReplies(echo)

    def send(self, mode='', method='GET', company=b'11', doc=4, platform=b'harmony'):
        seen = []
        async def capture(message):
            seen.append(message)
        scope = dict(type='http', method=method, path='/api/docs/'+str(doc),headers=[
            (b'x-erp-company',company),(b'x-erp-platform',platform),(b'x-erp-lab-observe',mode.encode())])
        before=self.calls
        asyncio.run(self.service(scope,None,capture))
        self.assertEqual(self.calls,before+1)
        headers=dict(seen[0]['headers'])
        payload=b''.join(m['body'] for m in seen[1:])
        history=json.loads(headers[b'x-erp-lab-trace']) if b'x-erp-lab-trace' in headers else None
        if seen[0]['status']==503:
            self.assertNotIn(b'content-length',headers)
            self.assertEqual(len(seen),2)
            self.assertTrue(json.loads(payload)['error'])
            self.assertNotIn(b'Sam',payload)
        else:
            self.assertEqual(b'Sample',payload)
        return seen[0]['status'],history

    def test_disabled_until_successful_probe(self):
        self.assertEqual(self.send(),(200,None))
        self.status=403
        self.assertEqual(self.send('start'),(403,None))
        self.status=200
        self.assertEqual(self.send(),(200,None))
        self.assertEqual(self.send('start'),(200,[]))

    def test_only_matching_synthetic_order(self):
        self.send('start')
        for k in [dict(company=b'12'),dict(doc=5),dict(platform=b'web'),dict(method='POST'),dict(company=b'')]:
            self.assertEqual(self.send(**k),(200,None))
        self.assertEqual(self.send('status'),(200,[]))
        self.assertEqual(self.send(),(503,None))

    def test_each_substitution_is_once_and_readable(self):
        self.send('start')
        self.assertEqual([self.send()[0],self.send()[0]],[503,200])
        self.assertEqual(self.send(method='PUT'),(503,None))
        baseline=self.send('status')[1]
        verify_history(baseline)
        self.assertEqual(self.send('start')[1],baseline)
        self.assertEqual(self.send(method='PUT')[0],200)
        with self.assertRaises(AssertionError):
            verify_history(self.send('status')[1])

    def test_permission_error_is_retained(self):
        self.send('start')
        self.status=409
        self.assertEqual(self.send(method='PUT'),(409,None))
        self.status=200
        self.assertEqual(self.send('status')[1],[['PUT',409,409]])

    def test_history_rejects_missing_or_repeated_requests(self):
        good=[['GET',200,503],['GET',200,200],['PUT',200,503]]
        verify_history(good)
        for invalid in [[],good[1:],good[:2],good+good[-1:],good+[['GET',200,503]],good+[['GET',200,200]]*30]:
            with self.assertRaises(AssertionError):
                verify_history(invalid)


if __name__=='__main__':
    unittest.main()
