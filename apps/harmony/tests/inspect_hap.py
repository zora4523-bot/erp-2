"""Match HAP to prepared tree. --ship also requires official verification of a signed release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse
import zipfile

from signing import accepts_release

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'entry/src/main'
args = argparse.ArgumentParser()
args.add_argument('hap', type=Path)
args.add_argument('--mode', choices=('debug', 'release'), required=True)
args.add_argument('--out', type=Path)
args.add_argument('--ship', action='store_true', help='Reject rehearsal builds and require a verified signed release')
args.add_argument('--sign-tool', type=Path, help='Official SDK toolchains/lib/hap-sign-tool.jar')
args.add_argument('--java', default='java', help='Path to the DevEco Studio JBR java executable')
opts = args.parse_args()
if not __debug__:
    raise SystemExit('Enable assertions when running acceptance checks')
debug = opts.mode == 'debug'
digest = lambda b: hashlib.sha256(b).hexdigest()
profile = json.loads((ROOT / 'AppScope/app.json5').read_text())['app']
source = (MAIN / 'ets/core/Target.ets').read_text()
origin = re.search("export const ORIGIN = '([^']+)'", source)[1]
assert ('export const LAB = true' in source) == debug
assert origin.startswith('https://') if not debug else origin == 'http://127.0.0.1:18084'
assert profile['bundleName'].endswith('.lab') == debug
expected = sorted('ohos.permission.' + v for v in ('INTERNET','PRINT','ACCESS_BIOMETRIC','ACCESS_BLUETOOTH'))

def verify_signature():
    if not opts.sign_tool or opts.sign_tool.name != 'hap-sign-tool.jar' or not opts.sign_tool.is_file():
        args.error('Specify the SDK hap-sign-tool.jar with --sign-tool')
    def translate(path):
        if opts.java.lower().endswith('.exe') and shutil.which('wslpath'):
            return subprocess.check_output(['wslpath','-w',str(path.resolve())],text=True).strip()
        return str(path.resolve())
    with tempfile.TemporaryDirectory(dir=opts.hap.resolve().parent) as folder:
        chain = Path(folder)/'chain.cer'
        grant = Path(folder)/'grant.p7b'
        cmd = [opts.java,'-jar',translate(opts.sign_tool),'verify-app','-inFile',translate(opts.hap),
               '-outCertChain',translate(chain),'-outProfile',translate(grant)]
        status = subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=90)
        if status.returncode or not all(p.exists() and p.stat().st_size for p in (chain,grant)):
            args.error('Official verify-app failed or no certificate/profile was produced')
        report = Path(folder)/'verified.json'
        cmd = [opts.java, '-jar', translate(opts.sign_tool), 'verify-profile', '-inFile', translate(grant),
               '-outFile', translate(report)]
        status = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        if status.returncode or not report.is_file():
            args.error('Official verify-profile failed')
        try:
            verified = json.loads(report.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            args.error('Invalid verify-profile result')
        if not accepts_release(verified, profile['bundleName']):
            args.error('A verified release profile for this exact bundle is required')
        return {'chainSha256':digest(chain.read_bytes()),'profileSha256':digest(grant.read_bytes()),
                'profileType':'release','bundleName':profile['bundleName']}


if opts.ship:
    host = urlparse(origin).hostname or ''
    if debug or re.search(r'(^|[.])example([.]|$)|[.](local|invalid|test|localhost)$',host,re.I):
        args.error('Production HTTPS origin and a release package are required')
    if re.search(r'[.](verify|lab|test|example|debug)($|[.])',profile['bundleName'],re.I):
        args.error('Placeholder bundle id is not releasable')

with zipfile.ZipFile(opts.hap) as z:
    assert z.testzip() is None
    names = z.namelist()
    assert len(names) == len(set(names))
    assert all(not f.endswith(('.pfx','.cer','.jks','.p7b','.p12','.key')) for f in names)
    manifest = json.loads(z.read('module.json'))
    app, module = manifest['app'], manifest['module']
    for key in ['bundleName','icon','versionName','versionCode']:
        assert profile[key] == app[key], key
    assert app['buildMode'] == opts.mode
    assert app.get('debug',False) is debug
    assert app['compileSdkType'] == 'HarmonyOS'
    assert app['minAPIVersion'] == 50100018 and app['targetAPIVersion'] == 60101024
    assert module['mainElement'] == 'EntryAbility'
    assert [a['name'] for a in module['abilities'] if a['exported']] == ['EntryAbility']
    assert [(a['type'],a['exported']) for a in module['extensionAbilities']] == [('workScheduler',False)]
    assert sorted(v['name'] for v in module['requestPermissions']) == expected
    assert set(module['deviceTypes']) == {'phone','tablet'}
    files = {k.name:k.read_bytes() for k in (MAIN / 'resources/rawfile').iterdir() if k.is_file() and not k.name.startswith('.')}
    contained = {s.removeprefix('resources/rawfile/') for s in names if s.startswith('resources/rawfile/') and not s.endswith('/')}
    assert set(files) == contained
    for name, data in files.items():
        assert z.read('resources/rawfile/'+name) == data, name
    bytecode = z.read('ets/modules.abc')
    assert origin.encode() in bytecode
    assert origin.encode() not in files['app.js']
    if not debug:
        for marker in (b'127.0.0.1:18084',b'com.erp2.harmony.integration.lab',b'ERP2Probe'):
            assert all(marker not in z.read(name) for name in names), marker
    result = {
        'file':opts.hap.name, 'bytes':opts.hap.stat().st_size, 'sha256':digest(opts.hap.read_bytes()),
        'profile':{k:app.get(k) for k in ('bundleName','versionCode','versionName','buildMode','debug',
                                          'minAPIVersion','targetAPIVersion','compileSdkVersion')},
        'permissions':expected, 'rawfile_sha256':{k:digest(v) for k,v in sorted(files.items())},
        'abc_sha256':digest(bytecode), 'origin':origin, 'signatureChecked':False,
    }
    if opts.ship:
        result['signature'] = verify_signature()
        result['signatureChecked'] = True
    if opts.out:
        opts.out.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print('PASS',opts.mode,opts.hap.name,result['bytes'],'bytes',len(result['rawfile_sha256']),'matched assets',result['sha256'])
