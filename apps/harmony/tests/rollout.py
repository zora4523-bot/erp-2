"""Test-only live minimum version switch for a lab.py subprocess and offline record validation."""
import os
from pathlib import Path
import re


def create():
    from erp import config
    from erp.main import app
    folder = Path(os.environ['LAB_ACCEPT_UPGRADE'])
    if (not folder.is_absolute() or not folder.is_dir() or folder.is_symlink()
            or not folder.name.startswith('erp2-update-') or config.MIN_HARMONY_VERSION):
        raise ValueError('The update gate requires a new private lab folder')
    marker = folder/'upgrade'

    async def observe(scope, receive, send):
        if scope['type'] != 'http':
            return await app(scope, receive, send)
        # These files are owned by the test runner. No HTTP route changes the threshold.
        config.MIN_HARMONY_VERSION = '1.1.0' if marker.is_file() else ''
        phase = 'high' if config.MIN_HARMONY_VERSION else 'low'
        headers = dict(scope['headers'])
        if (headers.get(b'x-erp-platform') != b'harmony' or headers.get(b'x-erp-version') != b'1.0.0'
                or scope['path'] not in ('/api/me', '/api/open', '/api/login', '/api/logout')):
            return await app(scope, receive, send)
        name = scope['path'].split('/')[-1]

        async def status(message):
            if message['type'] == 'http.response.start':
                print('ROLLOUT', phase, scope['method'], name, message['status'], flush=True)
            await send(message)
        return await app(scope, receive, status)

    return observe


def history(text):
    events = [s.removeprefix('ROLLOUT ') for s in text.splitlines() if s.startswith('ROLLOUT ')]
    for event in events:
        if not re.fullmatch(r'(low|high) (GET (open|me)|POST (login|logout)) (200|426)', event):
            raise ValueError('Unexpected update observation')
    if [s for s in events if s.startswith('high ')] != [
        'high GET me 426', 'high POST logout 200', 'high GET open 426'
    ]:
        raise ValueError('Expected a real 426 on resume, logout success and a cold 426')
    index = events.index('high GET me 426')
    for group in [events[:index], events[events.index('high GET open 426')+1:]]:
        if (group.count('low POST login 200') != 1 or 'low GET open 200' not in group
                or 'low GET me 200' not in group[group.index('low POST login 200')+1:]
                or group.index('low GET open 200') > group.index('low POST login 200')
                or any(not s.endswith(' 200') for s in group)):
            raise ValueError('Need two full successful application sign-ins surrounding the gate')
    # The app mounts Login after signing out. It may finish GET /open before the observer exits.
    # Keep the two successful logouts mandatory. No write, new identity or extra retry is valid.
    logout='low POST logout 200'
    if events.count(logout)!=2 or events.index(logout)<events.index('high GET open 426'):
        raise ValueError('Expected two final sign-outs after the upgrade gate')
    tail=events[events.index(logout):]
    if tail not in ([logout,logout],[logout,'low GET open 200',logout]):
        raise ValueError('Expected app logout, optional login page status and observer logout')
    return events


def audit(result, text):
    events = history(text)
    if result['events'] != events or result['minimum'] != '1.1.0' or result['app'] != '1.0.0':
        raise ValueError('Mismatch between report and gate log')
    from decimal import Decimal
    views = result['counts']
    if len(views)!=3 or not all(v['serverDocs']==1 and Decimal(v['qty'])==17 for v in views):
        raise ValueError('Posting or quantity changed during update')
    return events
