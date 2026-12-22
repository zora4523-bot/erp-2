"""Isolated loopback fixture. Requires Python 3.12, Docker and the server dev dependencies."""
import argparse
import asyncio
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile

import asyncpg

ROOT = Path(__file__).resolve().parents[3]
SERVER = ROOT / 'apps/server'
sys.path.insert(0, str(SERVER))
from local import Database, free_port  # noqa: E402


async def delay_export(scope, receive, send):
    """Explicit lab mode for filtered export latency. No ERP or production middleware change."""
    from erp.main import app
    if (scope['type'] == 'http' and scope['method'] == 'GET' and scope.get('query_string')
            and scope['path'] in ('/api/retail/export', '/api/exchanges/export')):
        started = asyncio.get_running_loop().time()
        await asyncio.sleep(15)
        print('DELAYED', scope['path'], round(1000 * (asyncio.get_running_loop().time() - started)), flush=True)
    return await app(scope,receive,send)


async def observe(scope, receive, send):
    """Opt-in lab evidence. Never log a credential, query, tenant, identifier, or notification content."""
    from erp.main import app
    if scope['type'] != 'http' or scope['path'] != '/api/home/reminders' or scope['method'] != 'GET':
        return await app(scope,receive,send)
    background = dict(scope['headers']).get(b'authorization',b'').startswith(b'Reminder ')

    async def report(message):
        if message['type'] == 'http.response.start':
            print(datetime.now(UTC).isoformat(),'REMINDER_CHECK',
                  'restricted' if background else 'interactive',message['status'],flush=True)
        await send(message)

    return await app(scope,receive,report)


async def publish(env):
    """Opt-in contact details and agreement for the sign-in page. The operations console saves the same rows."""
    conn = await asyncpg.connect(json.loads(env['DB_OWNER_URLS'])['platform'])
    try:
        await conn.executemany('UPDATE ops_config SET value=$2 WHERE key=$1', [
            ('app_name','王记进销存'), ('support_phone','400-800-1234'), ('notice','今晚 23 点维护'),
            ('terms_url','https://www.example.com/terms'), ('privacy_url','https://www.example.com/privacy')])
    finally:
        await conn.close()


def run(*args):
    return subprocess.check_output(args, text=True).strip()


class DockerDatabase(Database):
    """Use Database.prepare/env without starting a second PostgreSQL from local binaries."""

    def __init__(self, folder, port):
        self.port = port
        self.secret = folder / 'pg.secret'
        self.names = ('platform', 'biz0', 'biz1')


async def prepare(tmp, port):
    db = DockerDatabase(tmp, port)
    # A published port may exist before the container accepts connections.
    # Never print the exception text, as a DSN may contain the ephemeral password.
    async with asyncio.timeout(30):
        attempt = 0
        while True:
            try:
                await db.prepare()
                return db.env()
            except (OSError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError) as exc:
                attempt += 1
                if attempt in (20, 60, 110):
                    print('Waiting for disposable PostgreSQL:',type(exc).__name__,getattr(exc,'errno',None),flush=True)
                await asyncio.sleep(0.25)


def initialize(tmp, image, env):
    for attempt in range(2):
        container = subprocess.check_output(['docker', 'run', '--rm', '-d', '--tmpfs', '/var/lib/postgresql',
                                            '-e', 'POSTGRES_PASSWORD', '-p', '127.0.0.1::5432', image],
                                           env=env, text=True).strip()
        try:
            port = int(run('docker', 'port', container, '5432/tcp').split(':')[-1])
            print(run('docker', 'exec', container, 'postgres', '-V'), flush=True)
            config = asyncio.run(prepare(tmp, port))
            return container, config
        except BaseException as exc:
            subprocess.run(['docker', 'stop', '-t', '5', container], stdout=subprocess.DEVNULL, check=True)
            if not isinstance(exc, TimeoutError) or attempt:
                raise
            print('Unready lab removed. Retrying with a new temporary database and port.',flush=True)
    raise RuntimeError('Unreachable')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=18084, help='Loopback only. The real emulator uses 18084.')
    http_port = parser.parse_args().port
    if not 1024 <= http_port <= 65535 or free_port(http_port) != http_port:
        raise SystemExit('Choose a free loopback port between 1024 and 65535')
    with tempfile.TemporaryDirectory(prefix='erp2-lab-') as folder:
        tmp = Path(folder)
        key = tmp / 'pg.secret'
        key.write_text(secrets.token_urlsafe(24))
        key.chmod(0o600)
        # tmpfs and a random container name keep both data and cleanup scoped to this run.
        env = os.environ | {'POSTGRES_PASSWORD': key.read_text()}
        image = os.getenv('LAB_PG_IMAGE', 'postgres:18')
        container, config = initialize(tmp, image, env)
        try:
            clean = {k: v for k, v in os.environ.items() if not k.startswith(('ERP_', 'S3_', 'DB_', 'PG'))}
            env = clean | config | {
                'ERP_OPEN_SIGNUP': '1', 'ERP_TRIAL_SEATS': '30', 'ERP_FILES_DIR': str(tmp / 'files'), 'ERP_WEB_DIR': str(tmp / 'no-web'),
                'ERP_MIN_HARMONY_VERSION': os.getenv('LAB_MIN_VERSION', ''), 'ERP_BUNDLE_DIR': str(tmp / 'bundles'),
            }
            for task in ('migrate', 'demo'):
                subprocess.run([sys.executable, '-m', 'erp', task], cwd=SERVER, env=env, check=True, stdout=subprocess.DEVNULL)
            if os.getenv('LAB_PUBLIC_INFO') == '1':
                asyncio.run(publish(env))
            env.pop('DB_OWNER_URLS')
            target = ['erp.main:app']
            if os.getenv('LAB_DELAY_EXPORT') == '1':
                if any(os.getenv(k) == '1' for k in ('LAB_EDITOR_FAULTS','LAB_OBSERVE_REMINDERS')):
                    raise ValueError('Run export latency separately')
                target = ['lab:delay_export','--app-dir',str(Path(__file__).resolve().parent)]
            elif os.getenv('LAB_EDITOR_FAULTS') == '1':
                if os.getenv('LAB_OBSERVE_REMINDERS') == '1':
                    raise ValueError('Run the order and reminder observations in separate disposable services')
                target = ['order_replies:create','--factory','--app-dir',str(Path(__file__).resolve().parent)]
            elif os.getenv('LAB_OBSERVE_REMINDERS') == '1':
                target = ['lab:observe','--app-dir',str(Path(__file__).resolve().parent)]
            if os.getenv('LAB_ACCEPT_UPGRADE'):
                if target != ['erp.main:app'] or env['ERP_MIN_HARMONY_VERSION']:
                    raise ValueError('Use a fresh, standalone lab for the live upgrade exercise')
                target = ['rollout:create','--factory','--app-dir',str(Path(__file__).resolve().parent)]
            with subprocess.Popen([sys.executable, '-m', 'uvicorn', *target, '--host', '127.0.0.1',
                                   '--port', str(http_port), '--no-access-log', '--header', 'X-ERP-Fixture:harmony-disposable'], env=env, cwd=SERVER) as app:
                try:
                    exitcode = app.wait()
                    if exitcode:
                        raise SystemExit(exitcode)
                finally:
                    if app.poll() is None:
                        app.terminate()
                        app.wait(timeout=15)
        finally:
            subprocess.run(['docker', 'stop', '-t', '5', container], stdout=subprocess.DEVNULL, check=True)


if __name__ == '__main__':
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
