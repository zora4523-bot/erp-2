"""WSL emulator only. Reconnect, force a real 426 during an edit, check logout and cold recovery."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from device import Driver, BUNDLE
from device_recovery import Store, PRODUCT, TITLE, enter_new, product, check_empty, logout
from installation import receipt
from rollout import audit, history

PORT = 18084
APP = Path(__file__).resolve().parents[1]


class Update(Driver):
    expected_errors = ('重新连接','请升级 ERP 2')

    def expect(self, title, kind=None, timeout=16):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.refresh()
            if self.area and self.find(title,kind):
                return self.find(title,kind)
            time.sleep(.2)
        raise RuntimeError('Expected update control missing: ' + title)

    def launch(self, cold):
        if cold:
            # Match cold.py and require aa to confirm a genuine cold launch.
            self.shell('aa force-stop '+BUNDLE)
            time.sleep(.5)
            if self.shell('pidof '+BUNDLE+' 2>/dev/null'):
                raise RuntimeError('Previous application is still running')
        state = self.shell('aa start -b '+BUNDLE+' -a EntryAbility'+(' -W' if cold else ''))
        if 'successfully' not in state or (cold and 'StartMode: Cold' not in state):
            raise RuntimeError('Failed to confirm the expected HAP launch')
        if cold:
            print('Confirmed aa StartMode: Cold',flush=True)

    def locked(self, button, tag):
        self.expect(button,'button')
        self.expect('请升级 ERP 2')
        assert any('1.1.0' in text for text, _, _ in self.nodes)
        assert any('单据草稿' in text for text, _, _ in self.nodes)
        self.hidden_business()
        self.record(tag,button)
        self.press(self.find(button,'button'))
        self.expect('已在本机退出登录')
        self.hidden_business()
        assert not self.find(button,'button')
        self.record(tag+'-closed','已在本机退出登录')
        if self.opts.pause_after_signout:
            # Separate a normal return via Home from a rapid sequence of process kills.
            # No retry or input on a dark frame. The second launch must still be cold.
            self.action('keyEvent Home')
            time.sleep(5)
            print('Returned to Home for 5 seconds after', tag, flush=True)

    def hidden_business(self):
        assert not self.find('更多','Text')
        assert not self.find('注册试用','button') and not self.find('存草稿','button')
        assert not any(PRODUCT in label or kind=='textField' for label,kind,_ in self.nodes)

    def unmapped(self):
        if 'tcp:'+str(PORT) in self.hdc('fport','ls'):
            raise RuntimeError('Unexpected lab port mapping. Stop the earlier lab first.')

    def offline(self):
        self.install = receipt(self.opts.hdc,self.opts.target)
        if not self.install or not self.install.get('installInputSha256'):
            raise RuntimeError('Use the receipt from the acceptance installation')
        self.unmapped()
        self.out.mkdir(parents=True,exist_ok=False)
        self.launch(True)
        self.expect('重新连接','button',30)
        self.expect('暂时无法连接')
        self.hidden_business()
        self.record('offline','暂时无法连接')

    def exercise(self, marker):
        self.press(self.expect('重新连接','button'))
        self.expect('注册试用','button')
        self.record('connected','网络恢复后重新连接')
        owner = Store('升级验收')
        try:
            warehouse = owner.fetch('warehouses')['rows'][0]['id']
            owner.fetch('products',dict(name=PRODUCT,unit='箱',buy_price='4.80',
                                         opening=[dict(warehouse=warehouse,qty='17',price='4.80')]))
            counts = [owner.verify()]
            enter_new(self,owner)
            check_empty(self)
            self.press(self.wait('＋ 添加商品'))
            self.wait('添加商品')
            self.press(product(self))
            self.key_back()
            self.wait(TITLE,'heading')
            product(self)
            time.sleep(1)
            self.record('pending','新单已加商品，尚未保存')
            counts.append(owner.verify())
            self.action('keyEvent Home')
            time.sleep(.7)
            marker.touch(exist_ok=False)
            self.launch(False)
            self.locked('退出登录','active')
            self.launch(True)
            self.locked('清除登录和待办提醒','cold')
            marker.unlink()
            self.launch(True)
            self.expect('注册试用','button')
            assert not self.find('更多','Text')
            self.record('restored','恢复最低版本后需要重新登录')
            enter_new(self,owner)
            time.sleep(.85)
            check_empty(self)
            self.record('empty','同一企业同一账号的新单为空')
            self.key_back()
            self.wait('其他入库单','heading')
            logout(self)
            self.record('logout','登录')
            counts.append(owner.verify())
            return counts
        finally:
            marker.unlink(missing_ok=True)
            owner.close()


def run(driver):
    driver.offline()
    log = driver.out/'service.log'
    env = {k:v for k,v in os.environ.items() if not k.startswith('LAB_') or k=='LAB_PG_IMAGE'}
    with tempfile.TemporaryDirectory(prefix='erp2-update-') as name, log.open('xb') as trace:
        env.update(LAB_ACCEPT_UPGRADE=name,ERP_HARMONY_EMULATOR=driver.opts.target)
        lab = subprocess.Popen(['bash',str(APP/'tools/run-lab-wsl.sh')], env=env,
                               stdin=subprocess.DEVNULL, stdout=trace, stderr=subprocess.STDOUT)
        try:
            until = time.monotonic()+110
            while 'Disposable lab ready.' not in log.read_text():
                if lab.poll() is not None or time.monotonic()>until:
                    raise RuntimeError('Disposable upgrade fixture did not start')
                time.sleep(.25)
            assert re.search(re.escape(driver.opts.target)+rf'\s+tcp:{PORT} tcp:{PORT}\s+\[Reverse\]',
                             driver.hdc('fport','ls'))
            counts = driver.exercise(Path(name)/'upgrade')
            if lab.poll() is not None:
                raise RuntimeError('Fixture stopped before validation')
        finally:
            if lab.poll() is None:
                lab.terminate()
            lab.wait(timeout=45)
    driver.unmapped()
    text = log.read_text()
    result = dict(app='1.0.0',minimum='1.1.0',counts=counts,events=history(text))
    audit(result,text)
    (driver.out/'update.json').write_text(json.dumps(result,indent=2)+'\n')
    driver.save(True)
    print('PASS offline / reconnect / active and cold 426 / two sign-ins / no posting / mapping removed')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hdc',required=True)
    parser.add_argument('--target',required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--pause-after-signout', action='store_true',
                        help='After each 426 logout, go Home for five seconds before the next cold start')
    opts = parser.parse_args()
    opts.screens = True
    dev = Path(os.getenv('DEVECO_HOME_WSL','/mnt/c/Program Files/Huawei/DevEco Studio'))
    if not __debug__ or Path(opts.hdc).resolve() != (dev/'sdk/default/openharmony/toolchains/hdc.exe').resolve():
        parser.error('Use the DevEco Windows hdc tool from WSL and enable assertions')
    run(Update(opts))
