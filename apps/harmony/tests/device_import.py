"""Round-trip 5,000 rows via the system picker. Only for an isolated phone emulator and synthetic ERP.
The application receives a picker URI. The test stages its own uniquely named workbook in Download.
Never select by list position, dump folder contents to disk, or fall back to the most recent file.
"""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from uuid import uuid4

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

from device import Driver
from warning_frame import warning
from device_export import DIRECTORY
from device_recovery import logout
from device_trade import Reader, SHOP
from installation import receipt
from volume import BATCH, sample


def make_sheet(count):
    assert count in (BATCH, BATCH + 1)
    book = Workbook(write_only=True)
    page = book.create_sheet('商品')
    page.append(['商品编号', '商品名称*', '基本单位*', '备注'])
    for i in range(1, count + 1):
        row = sample(i)
        note = WriteOnlyCell(page, value=row.pop())
        note.data_type = 's'
        page.append([*row, note])
    buffer = io.BytesIO()
    book.save(buffer)
    data = buffer.getvalue()
    assert 6 * 256 * 1024 < len(data) < 8 * 1024 * 1024
    return data


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def export_all(owner):
    port = int(os.environ['ERP_LAB_PORT'])
    assert 1024 <= port <= 65535
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=70)
    try:
        headers = {'x-erp':'1', 'x-erp-app':'1', 'x-erp-platform':'harmony', 'x-erp-version':'1.0.0',
                   'authorization':'Bearer ' + owner.token, 'x-erp-company':str(owner.company)}
        conn.request('GET', '/api/export/products', headers=headers)
        res = conn.getresponse()
        if res.status != 200 or res.getheader('X-ERP-Fixture') != 'harmony-disposable':
            raise RuntimeError('Independent check requires the isolated lab')
        return res.read()
    finally:
        conn.close()


def verify_book(raw):
    book = load_workbook(io.BytesIO(raw), read_only=True)
    try:
        page = book.active
        assert page.max_row == BATCH+1 and page.max_column == 15
        seen = set()
        for row in page.iter_rows(min_row=2):
            key, name, unit, note = (row[j] for j in (0, 1, 5, 14))
            i = int(key.value[2:])
            assert i not in seen and note.data_type == 's'
            assert [key.value, name.value, unit.value, note.value] == sample(i)
            seen.add(i)
        assert seen == set(range(1, BATCH+1))
        return len(seen)
    finally:
        book.close()


def matches(driver, path, expected):
    return driver.shell('sha256sum ' + path + ' 2>/dev/null').split() == [expected, path]


@contextmanager
def stage(driver, count):
    name = 'H' + secrets.token_hex(4) + '.xlsx'
    src = driver.out / name
    path = DIRECTORY + name
    if driver.shell('test ! -e ' + path + ' && echo new') != 'new' or src.exists():
        raise RuntimeError('Existing file. No import attempted.')
    data = make_sheet(count)
    with src.open('xb') as f:
        f.write(data)
    expected = digest(data)
    driver.hdc('file', 'send', subprocess.check_output(['wslpath', '-w', src], text=True).strip(), path)
    if not matches(driver, path, expected):
        raise RuntimeError('Wrong workbook after transfer, no picker action')
    try:
        yield dict(filename=name, sha256=expected, size=len(data), rows=count)
    finally:
        if matches(driver, path, expected):
            driver.shell('rm -f ' + path)
        if driver.shell('test ! -e ' + path + ' && echo gone') != 'gone':
            raise RuntimeError('The generated workbook changed or could not be removed')


def control(tree, name, step, *, mode=False):
    if not re.fullmatch(r'(?:H[a-f0-9]{8}\.xlsx|Z[a-f0-9]{8}\.zip)', name):
        return None
    found = {}
    selection = set()
    invalid = False
    allowed = {'浏览', '最近', '我的手机', 'Download', '完成', '打开', name}
    def visit(node):
        nonlocal invalid
        a = node.get('attributes', {})
        label = a.get('text', '').strip()
        if any(x in label for x in ('覆盖', '替换', '删除', '保存至')):
            invalid = True
        if label.startswith('已选'):
            if re.fullmatch(r'已选\s*[(（]\s*\d+\s*[)）]', label):
                selection.add(int(re.search(r'\d+', label)[0]))
            else:
                invalid = True
        if label in allowed:
            b = tuple(map(int, re.findall(r'-?\d+', a.get('bounds', ''))))
            if len(b) == 4 and 0 <= b[0] < b[2] <= 1316 and 0 <= b[1] < b[3] <= 2800 and b[3]-b[1] > 12:
                found.setdefault(label, set()).add(b)
        for child in node.get('children', []):
            visit(child)
    visit(tree)
    if invalid or len(selection) > 1:
        return None
    # On API 24, "Recent" shows the selection footer. "Browse" can select
    # a single file immediately without that footer. Only accept this shape
    # along the local phone path. Never guess a confirmation position.
    direct = not selection
    if direct and (step not in ('phone', 'downloads', 'file') or {'打开', '完成'} & found.keys()):
        return None
    if direct and step=='file' and '我的手机' not in found:
        return None
    if step == 'confirm':
        if selection != {1} or 'Download' not in found:
            return None
        actions = {b for k in ('完成', '打开') for b in found.get(k, set()) if b[1] > 2000}
        return next(iter(actions)) if len(actions) == 1 else None
    if not direct and selection != {0}:
        return None
    sources = {'browse':('浏览', '最近'), 'phone':('我的手机', '浏览'),
               'downloads':('Download', '我的手机'), 'file':(name, 'Download')}
    target, anchor = sources[step]
    if anchor not in found or len(found.get(target, set())) != 1:
        return None
    box = next(iter(found[target]))
    if step in ('file', 'downloads') and box[1] <= 400:
        return None
    return (box, not direct) if mode else box


def find(driver, item, step, *, mode=False):
    name = item['filename']
    temp = '/data/local/tmp/erp2-import-' + uuid4().hex + '.json'
    for _ in range(10):
        time.sleep(.25)
        raw = driver.shell('uitest dumpLayout -p ' + temp + ' >/dev/null && cat ' + temp + '; rm -f ' + temp)
        try:
            tree = json.loads(raw)
        except ValueError:
            continue
        action = control(tree, name, step, mode=mode)
        if action:
            if not matches(driver, DIRECTORY+name, item['sha256']):
                raise RuntimeError('Workbook changed before selection')
            return action
    raise RuntimeError('Picker control missing or ambiguous: ' + step)


def choose_local(driver, item):
    for step in ('browse', 'phone', 'downloads'):
        driver.press(find(driver, item, step))
        print('PASS picker', step, flush=True)
    box, confirm = find(driver, item, 'file', mode=True)
    driver.press(box)
    if confirm:
        driver.press(find(driver, item, 'confirm'))
    print('PASS picker', 'confirmed' if confirm else 'single file', flush=True)


def pick(driver, item):
    driver.press(driver.wait('选择文件', 'button'))
    choose_local(driver, item)


def verify_result(owner, path):
    assert owner.api('products')['count'] == BATCH
    raw = export_all(owner)
    n = verify_book(raw)
    with path.open('xb') as f:
        f.write(raw)
    return dict(rows=n, size=len(raw), sha256=digest(raw))


def run(opts):
    if not receipt(opts.hdc, opts.target):
        raise RuntimeError('Requires a current installation receipt')
    driver = Driver(opts)
    if driver.out.exists() or not re.fullmatch('/mnt/[a-z]/.+', str(driver.out)):
        raise RuntimeError('Use a fresh Windows output directory')
    driver.prepare()
    driver.wait('注册试用', 'button')
    if any(name for name, kind, _ in driver.nodes if kind == 'textField'):
        raise RuntimeError('A clean test sign-in is required')
    owner = Reader()
    try:
        assert owner.api('products')['count'] == 0
        driver.sign_in(**owner.user, company=SHOP)
        driver.menu()
        driver.press(driver.link('商品'))
        driver.wait('商品', 'heading')
        driver.press(driver.wait('从 Excel 导入', 'button'))
        driver.wait('选择文件', 'button')
        driver.record('choose', '从 Excel 导入商品')
        with stage(driver, BATCH + 1) as large:
            driver.press(driver.wait('选择文件', 'button'))
            find(driver, large, 'browse')
            driver.key_back()
            driver.wait('选择文件', 'button')
            assert owner.api('products')['count'] == 0
            driver.record('cancel', '取消后仍能选择，商品数量为零')
            pick(driver, large)
            warning(driver,'limit','选择文件','一次最多导入 5000 行，请分几次')
            assert owner.api('products')['count'] == 0
        with stage(driver, BATCH) as regular:
            pick(driver, regular)
            for _ in range(90):
                driver.refresh()
                if driver.area and driver.find('新建商品', 'button') and not driver.find('选择文件'):
                    break
                time.sleep(.4)
            else:
                raise RuntimeError('Import did not close the sheet')
            result = verify_result(owner, driver.out/'readback.xlsx')
            driver.record('result', '商品表已独立逐行复核')
        logout(driver)
        driver.record('logout', '导入后退出')
        driver.save(True)
        assert owner.api('products')['count'] == BATCH
        data = dict(checkpoints=[0,0,0,BATCH,BATCH], rejected=large, accepted=regular, readback=result)
        (driver.out/'import.json').write_text(json.dumps(data, indent=2)+'\n')
        print('PASS system picker cancel, 5001 refused, 5000 imported and exported, all names and notes')
    finally:
        owner.close()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--hdc', required=True)
    cli.add_argument('--target', required=True)
    cli.add_argument('--out', type=Path, required=True)
    args = cli.parse_args()
    if not __debug__ or not args.hdc.endswith('.exe'):
        cli.error('Use hdc.exe via WSL with assertions enabled')
    args.screens = True
    run(args)
