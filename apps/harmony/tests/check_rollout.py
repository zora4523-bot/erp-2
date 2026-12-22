"""Exercise the opt-in lab minimum version switch without HDC or a real account."""
from pathlib import Path
import argparse
import http.client
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time

from rollout import history


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port',type=int,required=True)
    cli.add_argument('--out',type=Path,required=True)
    args = cli.parse_args()
    if not __debug__ or not 1024 <= args.port <= 65535:
        cli.error('Specify an unused high port and enable assertions')
    args.out.mkdir(parents=True,exist_ok=False)
    log = args.out/'service.log'
    def call(path,data=None,token='',expected=200):
        headers = {'x-erp':'1','x-erp-app':'1','x-erp-platform':'harmony','x-erp-version':'1.0.0',
                   'content-type':'application/json'}
        if token:
            headers['authorization']='Bearer '+token
        conn = http.client.HTTPConnection('127.0.0.1', args.port, timeout=10)
        try:
            conn.request('GET' if data is None else 'POST','/api/'+path,headers=headers,
                         body=None if data is None else json.dumps(data).encode())
            reply = conn.getresponse()
            assert reply.getheader('X-ERP-Fixture')=='harmony-disposable'
            assert reply.status==expected,(path,reply.status)
            value = json.load(reply)
            if expected==426:
                assert value['code']=='upgrade' and value['need']=='1.1.0'
            return value
        finally:
            conn.close()
    with tempfile.TemporaryDirectory(prefix='erp2-update-') as name, log.open('xb') as trace:
        env = {k:v for k,v in os.environ.items() if not k.startswith('LAB_') or k=='LAB_PG_IMAGE'}
        env['LAB_ACCEPT_UPGRADE']=name
        script = Path(__file__).resolve().with_name('lab.py')
        lab = subprocess.Popen([sys.executable,str(script),'--port',str(args.port)],env=env,stdin=subprocess.DEVNULL,
                               stdout=trace,stderr=subprocess.STDOUT)
        try:
            for i in range(420):
                if lab.poll() is not None:
                    raise RuntimeError('Lab stopped before startup')
                if 'Uvicorn running on' in log.read_text():
                    break
                time.sleep(.25)
            else:
                raise RuntimeError('No lab startup message')
            assert call('open')['harmony']==1
            user = dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9),password='A'+secrets.token_hex(7))
            observer = call('signup',dict(**user,company='升级验证',name='测试员'))['token']
            company = call('me',token=observer)['company']['id']
            token = call('login',user)['token']
            assert call('me',token=token)['company']['id']==company
            marker = Path(name)/'upgrade'
            marker.touch()
            call('me',token=token,expected=426)
            call('logout',{},token)
            call('open',expected=426)
            marker.unlink()
            assert call('open')['harmony']==1
            token = call('login',user)['token']
            assert call('me',token=token)['company']['id']==company
            call('logout',{},token)
            call('logout',{},observer)
        finally:
            if lab.poll() is None:
                lab.terminate()
            lab.wait(timeout=45)
    events = history(log.read_text())
    (args.out/'events.json').write_text(json.dumps(events,indent=2)+'\n')
    print('PASS standalone fixture, actual 200 / 426 / logout 200 / cold 426 / restored 200,',len(events),'events')


if __name__=='__main__':
    main()
