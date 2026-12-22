"""End-to-end filtered exports on the extension HAP with LAB_DELAY_EXPORT=1, without logging the picker."""
import argparse
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

from openpyxl import load_workbook

from device_export import picker
from device_recovery import logout
from device_register import Register, Clerk, CUSTOMER, PRODUCT, SHOP
from installation import receipt


def sheet(data, kind, number):
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        table = list(book.active.values)
        assert len(table) == (3 if kind == 'retail' else 2)
        header, values = table[-2:]
        row = dict(zip(header, values, strict=True))
        assert values[0] == number and row['客户'] == CUSTOMER and row['商品'] == PRODUCT
        assert row['状态'] == '已审核'
        if kind == 'retail':
            assert '零售小票' in table[0][0] and SHOP in table[0][0] and '共 1 张' in table[0][0]
            assert row['数量'] == 3 and Decimal(str(row['实收'])) == Decimal('37.50')
            assert row['成本'] == 12 and Decimal(str(row['积分'])) == Decimal('37.50')
        else:
            assert row['数量'] == 1 and row['实收积分'] == row['单据积分'] == 5
        return dict(number=number, status=row['状态'], qty=row['数量'], sha256=hashlib.sha256(data).hexdigest(),
                    size=len(data), kind=kind)
    finally:
        book.close()


def receive(driver, src, kind, number):
    destination = driver.out / (kind + '.xlsx')
    if destination.exists():
        raise FileExistsError(destination.name)
    stamp = driver.shell('sha256sum "' + src + '"')
    result = re.fullmatch(r'([0-9a-f]{64})\s+' + re.escape(src), stamp)
    if not result:
        raise RuntimeError('Cannot hash the new workbook')
    driver.hdc('file', 'recv', src, subprocess.check_output(['wslpath', '-w', destination], text=True).strip())
    data = destination.read_bytes()
    assert len(data) < 24 * 1024 * 1024 and hashlib.sha256(data).hexdigest() == result[1]
    return sheet(data, kind, number)


def seed(reg):
    reg.seed('rewards')
    reg.api('exchanges', dict(key=str(uuid4()), warehouse=reg.warehouse, party=reg.party,
                             approve=True, lines=[dict(product=reg.product, qty='1', unit_points='5')]))
    reg.check('redeemed')
    tickets = reg.api('retail/tickets?kind=sale&detail=false')['rows']
    rewards = reg.api('exchanges?status=done')['rows']
    assert len(tickets) == len(rewards) == 1
    return dict(retail=tickets[0]['no'], exchanges=rewards[0]['no'])


def export(driver, kind, number):
    driver.menu()
    if kind == 'retail':
        driver.press(driver.link('零售收银'))
        driver.wait('零售收银', 'heading')
        driver.tap('小票记录')
        driver.wait('按小票', 'button')
        label = '导出 Excel'
    else:
        driver.press(driver.link('积分兑换'))
        driver.wait('积分兑换', 'heading')
        driver.tap('已审核')
        label = '导出积分兑换'
    # Filters must settle before export. The delay middleware logs a path only if its query is nonempty.
    time.sleep(.8)
    button = driver.locate([label, '导出'], ['button'])
    driver.record(kind + '-before', label)
    started = int(driver.shell('date +%s%3N'))
    driver.press(button)
    time.sleep(5)
    driver.refresh()
    if int(driver.shell('date +%s%3N')) - started >= 11000:
        raise RuntimeError('Missed the interval before the system picker')
    driver.record(kind + '-waiting', '等待首字节')
    src = picker(driver, started)
    driver.wait('工作簿已保存')
    ended = int(driver.shell('date +%s%3N'))
    driver.record(kind + '-saved', '工作簿已保存')
    info = receive(driver, src, kind, number)
    info.update(elapsedMs=ended-started, startMs=started, finishMs=ended)
    assert 14950 <= info['elapsedMs'] <= 90000
    print('PASS', kind, info['elapsedMs'], 'ms', info['size'], 'bytes', info['sha256'], flush=True)
    return info


def main(opts):
    if not receipt(opts.hdc, opts.target):
        raise RuntimeError('Select the matching existing ERP lab installation')
    driver = Clerk(opts)
    if driver.out.exists() or not re.fullmatch('/mnt/[a-z]/.+', str(driver.out)):
        raise ValueError('New Windows-mounted output required')
    driver.prepare()
    driver.wait('注册试用', 'button')
    if any(text for text, kind, _ in driver.nodes if kind == 'textField'):
        raise RuntimeError('Use a clean synthetic lab sign-in')
    book = Register()
    try:
        docs = seed(book)
        driver.sign_in(**book.user, company=SHOP)
        rows = []
        for kind, number in docs.items():
            rows.append(export(driver, kind, number))
            book.check('redeemed')
        logout(driver)
        book.check('redeemed')
        driver.record('logout', '已退出')
        driver.save(True)
        (driver.out/'saved.json').write_text(json.dumps(dict(workbooks=rows, ledger=book.states),
                                                      ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    finally:
        book.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hdc', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--out', required=True, type=Path)
    opts = parser.parse_args()
    if not __debug__ or not opts.hdc.endswith('.exe'):
        parser.error('Use Windows hdc.exe from WSL with assertions enabled')
    opts.screens = True
    main(opts)
