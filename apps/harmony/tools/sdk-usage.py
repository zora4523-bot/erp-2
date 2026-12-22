"""Extend the build-time API checks with typed member and overload checks in the installed Huawei SDK.

Run from the project after installing the Huawei toolchain. Output contains declaration locations
and hashes, never SDK contents. Use the actual compiler for type checking.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import runpy

CORE = runpy.run_path(str(Path(__file__).with_name('sdk-check.py')))
# Member notation "Owner#name" disambiguates repeated declarations. The optional argument fragment
# must occur on the same declaration, to avoid accepting a callback overload instead of a Promise.
MEMBERS = {
    'component/web': [
        'javaScriptAccess','fileAccess','domStorageAccess','multiWindowAccess','allowWindowOpenMethod',
        'mixedMode','getRequestUrl','onPermissionRequest','PermissionRequest#deny','onPageBegin',
        'setReasonMessage','setResponseCode','setResponseData','setResponseHeader','setResponseMimeType',
    ],
    'web.webview':['WebviewController'],
    'application/UIAbilityContext':['terminateSelf|(): Promise','moveAbilityToBackground'],
    'application/Context':['getApplicationContext'],
    'app.ability.UIAbility':['onCreate','onWindowStageCreate'],
    'window':['WindowStage#loadContent|storage?: LocalStorage): Promise','getMainWindowSync',
              'Window#setWindowLayoutFullScreen|): Promise'],
    'arkui.UIContext':['getPromptAction','getHostContext','PromptAction#showActionMenu|): Promise',
                       'PromptAction#showDialog|): Promise'],
    'hms/collaboration.rcp':['Request','Session#fetch|request: Request): Promise','Session#cancel',
                             'Session#close','connectMs','transferMs','timeout','Request#configuration'],
    'security.asset':['remove','ACCESSIBILITY','ALIAS','AUTH_TOKEN','AUTH_TYPE','CONFLICT_RESOLUTION',
                      'DATA_LABEL_NORMAL_1','RETURN_TYPE','SECRET','ANY','OVERWRITE','ATTRIBUTES','ALL','NOT_FOUND'],
    'userIAM.userAuth':["on|type: 'result'","off|type: 'result'",'start|start(): void','ATL2','FACE','FINGERPRINT'],
    'data.relationalStore':[
        'RdbStore#executeSql|): Promise','RdbStore#querySql|): Promise','RdbStore#close|(): Promise',
        'ResultSet#getString','ResultSet#goToFirstRow','ResultSet#close','S3',
    ],
    'util':['TextEncoder#create','TextDecoder#create','TextEncoder#encodeInto|input?: string): Uint8Array',
            'TextDecoder#decodeToString','Base64Helper#encodeToStringSync'],
    'abilityAccessCtrl':['createAtManager','requestPermissionsFromUser|): Promise'],
    'file.picker':['DocumentSelectOptions','DocumentSaveOptions','DocumentViewPicker#select|option?: DocumentSelectOptions',
                   'DocumentViewPicker#save|option?: DocumentSaveOptions','DocumentSelectOptions#fileSuffixFilters',
                   'DocumentSaveOptions#newFileNames'],
    'file.photoAccessHelper':['PhotoSelectOptions','PhotoViewPicker#select|option?: PhotoSelectOptions','IMAGE_TYPE'],
    'file.fs':['open|): Promise','close|file: number | File): Promise','stat|): Promise','write|fd: number, buffer: ArrayBuffer | string, options?: WriteOptions): Promise',
               'READ_ONLY','TRUNC','WRITE_ONLY'],
    'multimedia.image':[
        'createImageSource|(fd: number): ImageSource','createImagePacker','ORIENTATION',
        'ImageSource#getImageInfo|): Promise','ImageSource#createPixelMap|): Promise','ImageSource#release|): Promise',
        'PixelMap#getImageInfo|): Promise','PixelMap#flip|): Promise','PixelMap#rotate|): Promise',
        'PixelMap#release|): Promise','ImagePacker#release|): Promise',
    ],
    'multimedia.camera':['CAMERA_POSITION_BACK'],
    'multimedia.cameraPicker':['PHOTO'],
    'hms/core.scan.scanCore':['ALL'],
    'component/canvas':['getImageData','fillRect','fillText','measureText'],
    'bluetooth.socket':['sppCloseClientSocket','SPP_RFCOMM'],
    'print':["PrintTask#on|type: 'succeed'","PrintTask#on|type: 'fail'","PrintTask#on|type: 'cancel'","PrintTask#on|type: 'block'"],
    'notificationManager':['cancel|label?: string): Promise','publish|): Promise','SERVICE_INFORMATION',
                           'NOTIFICATION_CONTENT_BASIC_TEXT'],
    'app.ability.wantAgent':['getWantAgent|): Promise','START_ABILITY','CONSTANT_FLAG'],
    'resourceschedule.workScheduler':['NETWORK_TYPE_ANY','isRepeat','repeatCycleTime'],
}
CONTAINER = re.compile(r'^\s*(?:(?:declare|export|abstract)\s+)*(?:class|interface|enum)\s+([A-Za-z0-9_]+)')
SYMBOL = re.compile(r'^\s*(?:(?:export|declare|const|static|function|class|readonly|interface|enum|abstract|public|protected|type)\s+)*(\w+)\b')


def declarations(lines):
    owner = ''
    members = {}
    for n,line in enumerate(lines):
        symbol = SYMBOL.match(line)
        if symbol:
            members.setdefault(symbol[1],[]).append((owner,n))
        container = CONTAINER.match(line)
        if container:
            owner = container[1]
        elif line.strip() in ('}', '};'):
            owner = ''
    return members


def extra(root):
    config = Path(__file__).resolve().parents[1]/'build-profile.json5'
    item = json.loads(config.read_text(encoding='utf-8'))['app']['products'][0]
    limit = int(re.search(r'\((\d+)\)',item['compatibleSdkVersion'])[1])
    rows,errors = [],[]
    for module,names in MEMBERS.items():
        file = CORE['resolve'](root,module)
        lines = file.read_text(encoding='utf-8').splitlines()
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        members = declarations(lines)
        for entry in names:
            title,_,contains = entry.partition('|')
            owner,_,name = title.rpartition('#')
            candidates = [n for declared,n in members.get(name,[]) if
                          (not owner or owner==declared) and contains in lines[n]]
            if len(candidates) != 1:
                errors.append(f'{module} {entry} matches {len(candidates)}')
                continue
            line = candidates[0]
            level,deprecated = CORE['introduction'](lines,line)
            if level > limit or deprecated:
                errors.append(f'{module} {entry} API {level} deprecated={deprecated}')
            label = title.replace('#','.')
            if title=='PrintTask#on':
                label += '('+contains.split("'")[1]+')'
            rows.append((module,label,level,file.name,line+1,digest))
    if errors:
        raise SystemExit('\n'.join(errors))
    return rows


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sdk',type=Path)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    base = CORE['inspect'](args.sdk)
    more = extra(args.sdk)
    rows = base + more
    if len({(r[0],r[4]) for r in rows}) != len(rows):
        raise SystemExit('Repeated declaration')
    if args.out:
        with args.out.open('w',encoding='utf-8-sig',newline='') as f:
            csv.writer(f,lineterminator='\n').writerows([('声明模块','接口或字段','SDK 标注起始 API','文件','行号','文件 SHA-256'),*rows])
    print('PASS',len(rows),'selected declarations,',len(base),'build checks,',len(more),
          'additional members, highest API',max(r[2] for r in rows))
