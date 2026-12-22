"""Regression for an in-place schema upgrade and application rollback on disposable PostgreSQL only."""
import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
import multiprocessing
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def exercise(server, env, phase, state, mobile):
    # Load only the selected version in each fresh interpreter. No HTTP listener or owner credential.
    os.chdir(server)
    sys.path.insert(0, str(server))
    os.environ.clear()
    os.environ.update({k: v for k, v in env.items() if k != 'DB_OWNER_URLS'})
    from fastapi.testclient import TestClient
    from erp.main import app

    with TestClient(app, base_url='https://upgrade.invalid', headers={'X-ERP': '1'}) as web:
        def ask(path, data=None, headers=None):
            result = web.request('POST' if data is not None else 'GET', '/api/'+path, json=data, headers=headers)
            assert result.status_code == 200, (phase, path, result.status_code)
            return result.json()

        if phase == 'old':
            person = dict(phone='15'+str(secrets.randbelow(10**9)).zfill(9), password=secrets.token_urlsafe(16))
            first = ask('signup', dict(company='迁移前企业',name='迁移样本',**person))
            assert first.get('token') is None
            company = ask('me')['company']['id']
            warehouse = ask('warehouses')['rows'][0]['id']
            product = ask('products',dict(name='迁移保留商品',unit='盒',buy_price='6.38',
                                          opening=[dict(warehouse=warehouse,qty='19',price='6.38')]))['id']
            fund = ask('funds',dict(name='旧账款',opening='876.12'))['id']
            state = dict(cookie=web.cookies['erp_session'],company=company,product=product,fund=fund,person=person)
            if mobile:
                state['device'] = ask('devices',dict(name='模拟旧客户端'))
        else:
            web.cookies.set('erp_session',state['cookie'])
        assert ask('me')['company']['id'] == state['company']
        assert ask('products/'+str(state['product']))['name'] == '迁移保留商品'
        stock = ask('stock')['rows']
        assert len(stock) == 1 and Decimal(stock[0]['qty']) == 19
        funds = ask('funds')['rows']
        assert Decimal(next(x['balance'] for x in funds if x['id'] == state['fund'])) == Decimal('876.12')
        if phase == 'old':
            state['before'] = (stock,funds)
        assert state['before'] == (stock,funds)
        if phase == 'updated':
            ask('categories',dict(name='更新后增加'))
        if (server/'erp/migrations/platform/0003_bundles.sql').exists():
            assert ask('app/check') == {'allowed':True}
        if phase == 'updated' and (server/'erp/migrations/platform/0003_reminder.sql').exists():
            web.cookies.clear()
            headers = {'X-ERP-App':'1','X-ERP-Version':'1.0.0','X-ERP-Platform':'harmony'}
            login = ask('login/device' if mobile else 'login',state.get('device',state['person']),headers)
            assert not web.cookies and login['token']
            headers.update({'Authorization':'Bearer '+login['token'],'X-ERP-Company':str(state['company'])})
            assert ask('stock',headers=headers)['rows'] == stock
            grant = ask('reminders',{'enabled':True},headers)
            assert grant['token'] and 'counts' in ask('home/reminders',headers=headers | {
                'Authorization':'Reminder '+grant['token']})
            ask('logout',{},headers)
        if phase == 'rollback':
            assert '更新后增加' in str(ask('categories'))
            ask('categories',dict(name='回退后增加'))
        if phase == 'resume':
            assert '回退后增加' in str(ask('categories'))
            ask('logout',{})
    return state


def run(old):
    from lab import SERVER, prepare
    old = old.resolve()
    base = Path('erp/migrations/platform')
    assert (old/base/'0001_init.sql').read_bytes() == (SERVER/base/'0001_init.sql').read_bytes()
    mobile = (old/base/'0002_devices.sql').is_file()
    if mobile:
        assert (old/base/'0002_devices.sql').read_bytes() == (SERVER/base/'0002_devices.sql').read_bytes()
    earlier, later = old, SERVER
    label = ('standalone' if (old/base/'0003_reminder.sql').is_file() else
             'integration' if (old/base/'0003_bundles.sql').is_file() else 'mobile' if mobile else 'main')
    # Preserve history by complete filename, including the two pre-existing 0003 scripts.
    pending = {}
    for pool, copies in [('platform',1),('biz',2)]:
        folder = Path('erp/migrations') / pool
        existing = {f.name:f.read_bytes() for f in (earlier/folder).glob('*.sql')}
        target = {f.name:f.read_bytes() for f in (later/folder).glob('*.sql')}
        assert existing and all(target.get(k)==v for k,v in existing.items())
        pending.update({name:copies for name in target.keys()-existing.keys()})
    assert pending
    clean = {k:v for k,v in os.environ.items() if not k.startswith(('ERP_', 'S3_', 'DB_', 'PG'))}
    clean['PYTHONDONTWRITEBYTECODE'] = '1'
    image = os.getenv('LAB_PG_IMAGE','pgvector/pgvector:0.8.6-pg18-trixie')
    with tempfile.TemporaryDirectory(prefix='erp2-upgrade-') as folder:
        tmp = Path(folder)
        secret = secrets.token_urlsafe(24)
        key = tmp/'pg.secret'
        key.write_text(secret)
        key.chmod(0o600)
        container = subprocess.check_output(['docker','run','--rm','-d','--tmpfs','/var/lib/postgresql',
                                             '-e','POSTGRES_PASSWORD','-p','127.0.0.1::5432',image],
                                            env=clean | {'POSTGRES_PASSWORD':secret},text=True).strip()
        try:
            port = int(subprocess.check_output(['docker','port',container,'5432/tcp'],text=True).split(':')[-1])
            env = clean | asyncio.run(prepare(tmp,port)) | {
                'ERP_OPEN_SIGNUP':'1','ERP_FILES_DIR':str(tmp/'files'),'ERP_WEB_DIR':str(tmp/'no-web'),
                'ERP_BUNDLE_DIR':str(tmp/'bundles')}
            state = {}
            for phase, server in [('old',earlier),('updated',later),('rollback',earlier),('resume',later)]:
                result = subprocess.check_output([sys.executable,'-m','erp','migrate'],env=env,cwd=server,text=True)
                if phase == 'updated':
                    assert all(result.count(name)==copies for name,copies in pending.items()), result
                    assert result.count('.sql')==sum(pending.values()), result
                elif phase in ('rollback','resume'):
                    assert result.count('已经是最新') == 3 and '升级完成' not in result
                # Use a private multiprocessing pipe. Do not log synthetic session or device values.
                with ProcessPoolExecutor(max_workers=1,mp_context=multiprocessing.get_context('spawn')) as child:
                    state = child.submit(exercise,server,env,phase,state,mobile).result(timeout=80)
                print('PASS', label, phase, ', '.join(result.splitlines()),
                      'same Web session, 19 units, 876.12')
        finally:
            subprocess.run(['docker','stop','-t','2',container],check=True,stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('old',type=Path,help='apps/server from a trusted git archive, main, mobile or page-distribution branch')
    if not __debug__:
        parser.error('Assertions required')
    opts = parser.parse_args()
    run(opts.old)
