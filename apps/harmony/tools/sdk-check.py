"""Inspect selected overloads in the Huawei HarmonyOS SDK. No SDK source is redistributed."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re

# A distinctive prefix for the overload we use, not just a module version.
CHECKS = {
    'application/ApplicationContext': ['restartApp(want: Want): void;'],
    'component/web': [
        'SYNC_RENDER =', 'permission?: string;', 'javaScriptProxy(', 'onOverrideUrlLoading(',
        'onRenderExited(callback: Callback<OnRenderExitedEvent>', 'blockNetwork(', 'setResponseIsReady(',
        'onInterceptRequest(callback: Callback<OnInterceptRequestEvent, WebResourceResponse>',
    ],
    'web.webview': [
        'static initializeWebEngine(', 'static setWebDebuggingAccess(webDebuggingAccess: boolean)',
        'getUrl(): string;', 'deleteJavaScriptRegister(', 'createWebPrintDocumentAdapter(',
        'runJavaScript(script: string): Promise<string>',
    ],
    'hms/collaboration.rcp': [
        'export function createSession(', 'destination?: ResponseBodyDestination;', 'inactivityMs?: number;',
        'autoRedirect?: boolean;',
    ],
    'security.asset': ['function preQuery(', 'function postQuery(', 'function query(', 'function add(',
                       'AUTH_CHALLENGE =', 'REQUIRE_PASSWORD_SET =', 'DEVICE_UNLOCKED =', 'DEVICE_FIRST_UNLOCKED ='],
    'userIAM.userAuth': ['function getUserAuthInstance(', 'function getAvailableStatus(', 'SUCCESS = 12500000'],
    'data.relationalStore': ['function getRdbStore(context: Context, config: StoreConfig): Promise<RdbStore>;', 'encrypt?: boolean;'],
    'hms/core.scan.scanBarcode': ['function startScanForResult(context: common.Context, options?: ScanOptions): Promise<ScanResult>'],
    'file.picker': ['class DocumentViewPicker', 'constructor(context: Context);'],
    'file.photoAccessHelper': ['class PhotoViewPicker'],
    'multimedia.cameraPicker': ['function pick('],
    'multimedia.image': ['packToData(source: PixelMap', 'getImageProperty(key: PropertyKey', 'readPixelsSync(area: PositionArea)'],
    'window': ['function getLastWindow(ctx: BaseContext): Promise<Window>;', 'snapshot(): Promise<image.PixelMap>;'],
    'file.fs': ['declare function fsync(fd: number): Promise<void>', 'declare function read(fd: number, buffer: ArrayBuffer, options?: ReadOptions): Promise<number>'],
    'telephony.call': ['function makeCall(context: Context, phoneNumber: string)', 'function hasVoiceCapability()'],
    'print': ['function print(jobName: string, printAdapter: PrintDocumentAdapter, printAttributes: PrintAttributes, context: Context): Promise<PrintTask>'],
    'bluetooth.connection': ['function getPairedDevices()', 'function getRemoteDeviceName(deviceId: string, alias?: boolean)'],
    'bluetooth.socket': ['function sppConnect(', 'function sppWriteAsync('],
    'component/canvas': ['constructor(width: number, height: number, settings?: RenderingContextSettings, unit?: LengthMetricsUnit)'],
    'WorkSchedulerExtensionAbility': ['onWorkStart(', 'onWorkStop('],
    'resourceschedule.workScheduler': ['function startWork(', 'function stopWork(', 'function getWorkStatus(workId: number): Promise<WorkInfo>', 'isPersisted?: boolean;'],
    'notificationManager': ['function requestEnableNotification(context: UIAbilityContext): Promise<void>',
                            'function isNotificationEnabled(): Promise<boolean>'],
}


def resolve(root, key):
    if key.startswith('application/'):
        return root / 'openharmony/ets/api' / (key + '.d.ts')
    if key.startswith('component/'):
        return root / 'openharmony/ets' / (key + '.d.ts')
    if key.startswith('hms/'):
        return root / 'hms/ets/api' / ('@hms.' + key[4:] + '.d.ts')
    return root / 'openharmony/ets/api' / ('@ohos.' + key + '.d.ts')


def introduction(lines, i):
    block = []
    within = False
    for text in reversed(lines[:i]):
        s = text.strip()
        if s.endswith('*/'):
            within = True
        if s and not within:
            break
        block.append(s)
        if s.startswith('/*'):
            within = False
    doc = '\n'.join(reversed(block))
    dates = re.findall(r'@since\s+(\d+(?:\.\d+)*)(?:\s*\((\d+)\))?', doc)
    levels = [int(api or raw) for raw, api in dates if api or raw.isdigit()]
    if not levels:
        raise ValueError('Missing @since for ' + lines[i])
    return min(levels), '@deprecated' in doc


def inspect(root):
    profile = Path(__file__).resolve().parents[1] / 'build-profile.json5'
    product = json.loads(profile.read_text(encoding='utf-8'))['app']['products'][0]
    limit = int(re.search(r'\((\d+)\)', product['compatibleSdkVersion'])[1])
    rows, errors = [], []
    for name, prefixes in CHECKS.items():
        path = resolve(root, name)
        lines = path.read_text(encoding='utf-8').splitlines()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        for prefix in prefixes:
            matches = [i for i, line in enumerate(lines) if line.strip().startswith(prefix)]
            if name == 'file.picker' and prefix.startswith('constructor'):
                first = next(i for i, line in enumerate(lines) if 'class DocumentViewPicker' in line)
                matches = [i for i in matches if i > first][:1]
            if name == 'web.webview' and prefix.startswith('getUrl('):
                first = next(i for i, line in enumerate(lines) if line.strip().startswith('class WebviewController'))
                matches = [i for i in matches if i > first][:1]
            if len(matches) != 1:
                errors.append(f'{name} {prefix} found {len(matches)}')
                continue
            index = matches[0]
            level, deprecated = introduction(lines, index)
            if level > limit or deprecated:
                errors.append(f'{name} {prefix} API {level} deprecated={deprecated}')
            label = prefix.split('(')[0].split('=')[0].split('?')[0].strip().rsplit(' ', 1)[-1]
            label = label or prefix.split()[0]
            rows.append((name, label, level, path.name, index + 1, digest))
    if errors:
        raise SystemExit('\n'.join(errors))
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('sdk', type=Path, help='Huawei SDK default directory, containing hms and openharmony')
    parser.add_argument('--out', type=Path)
    opts = parser.parse_args()
    rows = inspect(opts.sdk)
    if opts.out:
        with opts.out.open('w', encoding='utf-8-sig', newline='') as file:
            csv.writer(file, lineterminator='\n').writerows([('声明模块', '接口或字段', 'SDK 标注起始 API', '文件', '行号', '文件 SHA-256'), *rows])
    print('PASS',len(rows),'selected SDK declarations. Highest introduction level:',max(r[2] for r in rows))
