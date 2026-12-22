"""A separate, opt-in test for a signed-out startup that reaches the native recovery screen."""
from pathlib import Path
import json
import time
from device import Driver
from installation import receipt


def observe_empty_form(d):
    """Call once after logout and a real process restart. Never enter data or dismiss a failure here."""
    if not d.install or receipt(d.opts.hdc,d.opts.target)!=d.install or not d.opts.screens:
        raise RuntimeError('Expected the same emulator installation and screen captures')
    root=Path(d.out)/'reentry'
    root.mkdir()
    stopped=False
    try:
        d.wait('注册试用','button')
    except RuntimeError as exc:
        if str(exc)!='Unexpected app state: 重新加载':
            raise
        stopped=True
        print('STOP native recovery at re-entry. Initial restart failed.',flush=True)
        print('WAIT inspect native recovery. Return only to the visible empty lab form, then create reentry/returned.ok',flush=True)
        deadline=time.monotonic()+210
        while not (root/'returned.ok').is_file():
            if time.monotonic()>=deadline:
                raise RuntimeError('No confirmed manual return')
            time.sleep(.4)
        d.wait('注册试用','button')
    # The marker only synchronizes the operator. Independently verify receipt, UI tree and pixels.
    if receipt(d.opts.hdc,d.opts.target)!=d.install:
        raise RuntimeError('Installation changed')
    fields=[s for s,k,_ in d.nodes if k=='textField']
    if fields!=['',''] or not d.area or not d.find('登录','button'):
        raise RuntimeError('Missing clean login form')
    guard=Driver(d.opts)
    guard.install=d.install
    guard.out=root
    guard.area=d.area
    guard.record('empty','重新进入的空登录表单')
    guard.save(True)
    (root/'state.json').write_text(json.dumps({'initialRestartFailed':stopped,
        'operatorReturn':stopped,'empty':True},indent=2)+'\n',encoding='utf-8')
    print('PASS empty form checked. Initial restart failed:',stopped,flush=True)
