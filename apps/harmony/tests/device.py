"""Exercise the actual lab HAP against tests/lab.py on an isolated Windows phone emulator.

Only log test labels. Never dump text fields or credentials to reports. The caller explicitly selects the
emulator and an empty output directory. The demo fixture has predefined accounts and no real data.
"""
import argparse
import http.client
import json
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

BUNDLE = 'com.erp2.harmony.integration.lab'
TEMP = '/data/local/tmp/erp2-' + uuid4().hex
PAGES = [
    ('销售单', 'sale'), ('销售订单', 'sale_order'), ('销售退货', 'sale_return'), ('客户', 'customer'),
    ('进货单', 'purchase'), ('进货订单', 'purchase_order'), ('进货退货', 'purchase_return'), ('供应商', 'supplier'),
    ('商品', 'products'), ('库存查询', 'stock'), ('盘点', 'count'), ('调拨', 'transfer'),
    ('其他入库', 'stock_in'), ('其他出库', 'stock_out'), ('收付款和收支', 'cash'), ('资金账户', 'funds'),
    ('销售统计', 'sales'), ('进货统计', 'purchases'), ('经营利润', 'profit'), ('收发存', 'flow'),
    ('员工和权限', 'members'), ('系统设置', 'settings'), ('操作日志', 'logs'),
    ('资金调拨', 'transfers'), ('零售收银', 'retail'), ('零售退货', 'returns'), ('积分兑换', 'exchange'),
    ('商品套餐', 'product-kits'), ('开票登记', 'invoices'), ('订单履约', 'orders'), ('进销对比', 'compare'),
    ('业绩提成', 'commission'), ('商品收发分析', 'inventory'), ('客户等级价', 'customer-prices'),
    ('批次与效期', 'lots'), ('串码跟踪', 'serials'), ('组装', 'assemble'), ('拆卸', 'disassemble'),
    ('期初库存', 'opening'), ('商品标签', 'labels'), ('收付和核销凭证', 'vouchers'), ('应收和应付', 'balances'),
    ('消息与帮助', 'messages'), ('电脑登录', 'pair'), ('扫码与打印', 'devices'), ('会员服务', 'service'),
    ('基础资料', 'directory'), ('门店仓库与人员', 'organization'), ('字段与编号', 'numbering'), ('初始化与恢复', 'books'),
]
HEADINGS = {
    'vouchers':'收付款、收支和核销凭证', 'balances':'应收与应付', 'transfers':'资金调拨记录', 'invoices':'发票登记台账', 'orders':'订单履约统计',
    'compare':'进销对比分析', 'commission':'员工提成', 'customer-prices':'客户等级定价'
}
DOCS = {'sale', 'sale_order', 'sale_return', 'purchase', 'purchase_order', 'purchase_return',
        'count', 'transfer', 'stock_in', 'stock_out', 'assemble', 'disassemble'}
ERRORS = ('请求处理失败', '没有这个页面', '没有权限', '请求无效', '重新连接', '重新加载', '服务器响应异常',
          '登录状态已变化', '请升级 ERP 2', '设备响应超时', '请重新登录', 'Unexpected Application Error')


class Driver:
    expected_errors = ()
    hollow = False      # 控件树里网页容器是空的
    partials = 0

    def __init__(self, opts):
        self.opts = opts
        self.prefix = [opts.hdc, '-t', opts.target]
        self.steps = []
        self.nodes = []
        self.area = None
        self.out = opts.out.resolve()

    def hdc(self, *args):
        # Input text may include demo login data. Never emit its command or raw output on failure.
        try:
            p = subprocess.run(self.prefix + list(args), capture_output=True, timeout=16)
        except subprocess.TimeoutExpired:
            raise RuntimeError('hdc operation timed out') from None
        if p.returncode != 0:
            raise RuntimeError('hdc operation failed')
        return p.stdout.decode('utf-8', 'replace').strip()

    def shell(self, cmd):
        return self.hdc('shell', cmd)

    def prepare(self):
        conn = http.client.HTTPConnection('127.0.0.1', 18084, timeout=5)
        try:
            conn.request('GET', '/api/open', headers={'X-ERP-Platform': 'harmony', 'X-ERP-Version': '1.0.0'})
            res = conn.getresponse()
            if res.status != 200 or res.getheader('X-ERP-Fixture') != 'harmony-disposable' or json.load(res).get('harmony') != 1:
                raise RuntimeError('Requires tests/lab.py')
        finally:
            conn.close()
        rule = self.hdc('fport', 'ls')
        if not re.search(re.escape(self.opts.target) + r'\s+tcp:18084 tcp:18084\s+\[Reverse\]',rule):
            raise RuntimeError('Requires the selected Windows emulator and hdc rport to the lab')
        self.out.mkdir(parents=True, exist_ok=True)
        if any(self.out.iterdir()):
            raise RuntimeError('Choose an empty output folder')
        from installation import receipt
        self.install = receipt(self.opts.hdc,self.opts.target)
        self.shell('aa force-stop ' + BUNDLE)
        time.sleep(0.5)
        if 'successfully' not in self.shell('aa start -b ' + BUNDLE + ' -a EntryAbility'):
            raise RuntimeError('Install the debug HAP in the emulator first')

    def refresh(self):
        path = TEMP + '.json'
        text = self.shell('uitest dumpLayout -b ' + BUNDLE + ' -p ' + path + ' >/dev/null && cat ' + path + '; rm -f ' + path)
        self.nodes = []
        self.area = None
        self.hollow = False
        try:
            tree = json.loads(text)
        except ValueError:
            return

        def visit(item):
            info = item['attributes']
            bounds = tuple(map(int, re.findall(r'-?\d+', info.get('bounds', ''))))
            if len(bounds) == 4:
                label = info.get('text','').strip()
                kind = info.get('type','')
                if kind == 'Web' and label == 'resource://rawfile/index.html':
                    self.area = bounds
                    self.hollow = not self.labelled(item)
                if label in ERRORS and label not in self.expected_errors:
                    raise RuntimeError('Unexpected app state: ' + label)
                self.nodes.append((label, kind, bounds))
            for child in item.get('children',[]):
                visit(child)
        visit(tree)

    def find(self, text, kind=None):
        for label, tag, bounds in self.nodes:
            if label == text and (kind is None or tag == kind) and bounds[3]-bounds[1] > 16:
                return bounds
        return None

    def labelled(self, item):
        return any(child['attributes'].get('text','').strip() or self.labelled(child) for child in item.get('children',[]))

    def partial(self, started):
        # 五百行长单时，系统读取控件偶尔只交回空的网页容器，画面却是完整的。截屏确认有画面，才不计入次数。
        # 空白页、黑屏和没有截屏的运行照常计数。一次等待最多宽限 30 秒，次数写进结果。
        if not self.hollow or not self.opts.screens or time.monotonic() - started > 30:
            return False
        from frames import brightness, visible
        image = self.out / 'partial.jpeg'
        try:
            self.capture(image)
            if not visible(brightness(image)):
                return False
        finally:
            image.unlink(missing_ok=True)
        self.partials += 1
        return True

    def wait(self, text, kind=None):
        tries, started = 8, time.monotonic()
        while tries:
            self.refresh()
            if self.area and self.find(text, kind):
                return self.find(text,kind)
            if not self.partial(started):
                tries -= 1
            time.sleep(0.32)
        raise RuntimeError('Expected control missing: ' + text)

    def action(self, cmd):
        if 'No Error' not in self.shell('uitest uiInput ' + cmd):
            raise RuntimeError('uitest input failed')
        time.sleep(0.32)

    def press(self, box, value=None):
        x, y, r, b = box
        where = str((x+r)//2) + ' ' + str((y+b)//2)
        self.action('click ' + where if value is None else 'inputText ' + where + ' ' + value)

    def key_back(self):
        self.action('keyEvent Back')

    def capture(self, target):
        path = TEMP + '.jpeg'
        try:
            self.shell('snapshot_display -f ' + path)
            destination = str(target)
            if self.opts.hdc.endswith('.exe') and str(self.out).startswith('/mnt/'):
                destination = subprocess.check_output(['wslpath','-w',destination],text=True).strip()
            self.hdc('file','recv',path,destination)
            if not target.is_file() or target.stat().st_size < 2048:
                raise RuntimeError('Image capture failed')
        finally:
            self.shell('rm -f ' + path)

    def record(self, tag, title):
        if not self.area:
            raise RuntimeError('Lost the trusted Web container')
        result = dict(screen=tag, expected=title)
        if self.opts.screens:
            image = tag + '.jpeg'
            target = self.out / image
            self.capture(target)
            # The accessibility tree can be healthy while the emulator still displays a black Web.
            # Keep the failed capture and stop before sending another input.
            from frames import brightness, visible
            if not visible(brightness(target)):
                raise RuntimeError('Blank or dark frame: ' + image)
            result['image'] = image
        self.steps.append(result)
        print('PASS', tag, title, flush=True)
        self.save(False)

    def save(self, completed):
        from installation import receipt
        if completed and receipt(self.opts.hdc,self.opts.target) != self.install:
            raise RuntimeError('HAP changed during the run')
        data = dict(bundle=BUNDLE, install=self.install, source='hdc uitest, real HAP, disposable backend, synthetic data',
                    completed=completed, checks=self.steps)
        (self.out / 'device.json').write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

    def login(self):
        self.wait('注册试用', 'button')
        if any(label for label, kind, _ in self.nodes if kind == 'textField'):
            raise RuntimeError('A clean login form is required')
        self.record('login','注册试用')
        demo = Path(__file__).resolve().parents[2] / 'server/erp/demo.py'
        account = re.search(r'await create_company\("(\d+)", "([A-Za-z0-9]+)", "[^"]+", "([^"]+)"', demo.read_text(encoding='utf-8'))
        assert account is not None
        self.sign_in(account[1], account[2], account[3])
        self.record('home','企业首页')

    def sign_in(self, phone, password, company):
        if not re.fullmatch(r'1[0-9]{10}',phone) or not re.fullmatch(r'[A-Za-z0-9]{8,40}',password):
            raise RuntimeError('Expected a generated test identity')
        self.wait('注册试用','button')
        fields = [b for _, kind, b in self.nodes if kind == 'textField']
        if len(fields) != 2:
            raise RuntimeError('Expected empty demo sign-in form')
        for box, value in zip(fields, (phone, password), strict=True):
            self.press(box,value)
            self.key_back()
        self.press(self.find('登录','button'))
        self.wait(company)

    def menu(self):
        self.press(self.find('更多','Text') or self.wait('更多','Text'))
        self.wait('更多','heading')

    def scroll(self, up=True):
        l,t,r,b = self.area
        x = (l+r)//2
        y1, y2 = t + (b-t)*4//5, t+(b-t)//5
        if not up:
            y1, y2 = y2, y1
        self.action(f'swipe {x} {y1} {x} {y2} 2600')
        time.sleep(0.5)
        self.refresh()

    def link(self, title):
        for i in range(8):
            box = self.find(title, 'link')
            # A clipped icon can leave a 63 px sliver directly above the native tabs.
            # Bring the target clear of the ArkWeb edge before using its centre.
            if box:
                _, top, _, bottom = self.area
                y = (box[3] + box[1]) // 2
                inset = max(32, (bottom - top) // 32)
                if box[3] - box[1] >= 50 and top + inset <= y <= bottom - inset:
                    return box
                self.scroll(up=y > (top + bottom) // 2)
            else:
                self.scroll()
        raise RuntimeError('Missing menu entry: ' + title)

    def pages(self):
        for label, tag in PAGES:
            if self.opts.only and tag not in self.opts.only:
                continue
            self.menu()
            self.press(self.link(label))
            title = label + '单' if tag in DOCS and not label.endswith('单') else HEADINGS.get(tag, label)
            self.wait(title, 'heading')
            self.record(tag,title)
            if tag == 'opening':
                self.key_back()      # 期初库存直接进开单页，没有底栏
            if tag in DOCS:
                self.press(self.find('新开','link') or self.wait('新开','link'))
                self.wait('新开'+title, 'heading')
                if not self.find('扫码','button') or not self.find('存草稿','button'):
                    raise RuntimeError('Missing editor action for ' + title)
                self.record(tag+'-new','新开'+title)
                self.key_back()
                self.wait(title,'heading')
            if tag == 'stock':
                self.press(self.find('出入流水','link') or self.wait('出入流水','link'))
                self.wait('出入流水','heading')
                self.record('moves','出入流水')
                self.key_back()
                self.wait(title,'heading')
        self.menu()
        self.record('more','更多')
        for _ in range(9):
            if self.find('退出登录','button'):
                break
            self.scroll()
        self.logout()
        self.record('logout','登录')
        self.save(True)

    def logout(self):
        self.press(self.find('退出登录','button') or self.wait('退出登录','button'))
        self.wait('登录','button')
        if self.find('更多','Text'):
            raise RuntimeError('Old tabs survived logout')
        self.wait('注册试用','button')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hdc', default='hdc')
    parser.add_argument('--target', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--screens', action='store_true', help='Capture synthetic lab screens. Keep this emulator dedicated.')
    parser.add_argument('--only',nargs='+',choices=[tag for _, tag in PAGES])
    opts = parser.parse_args()
    if not __debug__ or not re.fullmatch(r'127\.0\.0\.1:\d+',opts.target):
        parser.error('Use an isolated local emulator and enable assertions')
    driver = Driver(opts)
    driver.prepare()
    driver.login()
    driver.pages()


if __name__ == '__main__':
    main()
