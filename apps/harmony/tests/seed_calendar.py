"""Replay the demonstration generator on calendar boundaries in private PostgreSQL containers.

The demonstration generator reads the selected reference date. For historical examples whose
one-year term has elapsed, issue the disposable company with a valid trial for the test day.
Posting, credit, expiration checks, the system clock and the application are unchanged.
"""
import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
import multiprocessing
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfo


def child(env, server, reference):
    os.environ.clear()
    os.environ.update(env)
    sys.path.insert(0,str(server))
    from erp import config, db, demo
    assert not config.HTTPS

    async def check():
        await db.connect()
        try:
            platform = db.platform()
            assert await platform.fetchval("SELECT count(*) FROM company") == 0
            actual = await platform.fetchval("SELECT current_date")
            assert actual >= reference
            create_company = demo.create_company
            adjusted = False

            async def create_fixture(phone,password,person,name,seats,expires,note):
                nonlocal adjusted
                assert expires == reference.replace(year=reference.year+1,day=min(reference.day,28))
                adjusted = expires < actual
                return await create_company(phone,password,person,name,seats,
                                            actual+timedelta(days=1) if adjusted else expires,note)

            class DemoCalendar:
                execute = platform.execute

                async def fetchval(self, sql, *args):
                    if sql == 'SELECT current_date':
                        return reference
                    return await platform.fetchval(sql, *args)

            async def balances():
                rows = await platform.fetch("SELECT id, owner, note FROM company")
                assert len(rows) == 1 and rows[0]['note'] == '示例企业'
                async with db.work(rows[0]['id'],rows[0]['owner']) as unit:
                    terms = await unit.db.fetch("SELECT balance, credit_limit FROM party WHERE credit_limit IS NOT NULL")
                    assert len(terms) == 3
                    assert all(p['balance'] <= p['credit_limit'] == 8000 for p in terms)
                    docs = await unit.db.fetchrow("""
                        SELECT count(*) AS n, count(*) FILTER (WHERE type='sale' AND status='done') AS sales,
                               max(date) AS latest FROM doc""")
                    assert docs['sales'] > 50 and docs['latest'] == reference
                    return docs['n'],docs['sales'],sorted(p['balance'] for p in terms)

            with patch.object(demo, 'platform', return_value=DemoCalendar()), patch.object(demo,'create_company',create_fixture):
                await demo.make()
                result = await balances()
                await demo.make()
                assert await balances() == result
                return *result,adjusted
        finally:
            await db.disconnect()
    from erp.rules import Stop
    try:
        return asyncio.run(check())
    except Stop as error:
        # Stop has application-specific arguments and cannot cross a multiprocessing queue.
        raise RuntimeError(f'Seed refused for {reference}: {error}') from None


def run(reference):
    from lab import SERVER, prepare
    clean = {k:v for k,v in os.environ.items() if not k.startswith(('ERP_', 'S3_', 'DB_', 'PG'))}
    clean['PYTHONDONTWRITEBYTECODE'] = '1'
    image = os.getenv('LAB_PG_IMAGE','pgvector/pgvector:0.8.6-pg18-trixie')
    with tempfile.TemporaryDirectory(prefix='erp2-calendar-') as folder:
        tmp = Path(folder)
        key = tmp/'pg.secret'
        key.write_text(secrets.token_urlsafe(24),encoding='utf-8')
        key.chmod(0o600)
        container = subprocess.check_output(['docker','run','--rm','-d','--tmpfs','/var/lib/postgresql',
                                             '-e','POSTGRES_PASSWORD','-p','127.0.0.1::5432',image],
                                            env=clean | {'POSTGRES_PASSWORD':key.read_text()},text=True).strip()
        try:
            port = int(subprocess.check_output(['docker','port',container,'5432/tcp'],text=True).split(':')[-1])
            env = clean | asyncio.run(prepare(tmp,port)) | {
                'ERP_OPEN_SIGNUP':'1','ERP_FILES_DIR':str(tmp/'files'),'ERP_WEB_DIR':str(tmp/'no-web'),
                'ERP_BUNDLE_DIR':str(tmp/'bundles')}
            subprocess.run([sys.executable,'-m','erp','migrate'],env=env,cwd=SERVER,check=True,stdout=subprocess.DEVNULL)
            env.pop('DB_OWNER_URLS')
            with ProcessPoolExecutor(max_workers=1,mp_context=multiprocessing.get_context('spawn')) as service:
                count,sales,balances,adjusted = service.submit(child,env,SERVER,reference).result(timeout=180)
            print('PASS',reference.isoformat(),'docs',count,'posted sales',sales,
                  'maximum final receivable',max(balances),'of 8000, rerun unchanged',
                  'valid new trial for historical date' if adjusted else 'original term',flush=True)
        finally:
            subprocess.run(['docker','stop','-t','2',container],check=True,stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--through',type=date.fromisoformat,default=datetime.now(ZoneInfo('Asia/Shanghai')).date())
    parser.add_argument('--only',action='store_true',help='Check the end date alone')
    args = parser.parse_args()
    if not __debug__ or args.through > datetime.now(ZoneInfo('Asia/Shanghai')).date():
        parser.error('Use a historical or current reference date with assertions enabled')
    dates = [args.through]
    if not args.only:
        dates += [args.through-timedelta(days=n) for n in range(1,7)]
        dates += [date(2026,12,22),date(2026,12,5),date(2026,12,1),date(2026,1,1),date(2024,2,29)]
    for day in dict.fromkeys(dates):
        if day <= args.through:
            run(day)
