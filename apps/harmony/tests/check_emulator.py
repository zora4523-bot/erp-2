"""Run without HDC. These tests abort before any installer, port forward or app launch."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import installation as app


class DedicatedTestPhone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='erp2-selection-')
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.target = '127.0.0.1:5555'
        self.hap = self.path/'test.hap'
        self.record = self.path/'install.json'
        self.argv = ['installation.py','--hdc','hdc','--target',self.target,'--hap',str(self.hap),'--out',str(self.record)]

    def package(self, name):
        with ZipFile(self.hap,'w') as archive:
            archive.writestr('module.json',json.dumps({'app':dict(bundleName=name,debug=True,buildMode='debug')}))

    def test_remote_target_rejected_before_hdc(self):
        with patch.object(subprocess,'check_output') as send:
            with self.assertRaisesRegex(ValueError,'loopback'):
                app.receipt('hdc','192.0.2.3:5555')
            send.assert_not_called()

    def test_loopback_alone_does_not_identify_an_emulator(self):
        self.package(app.BUNDLE)
        with patch.object(sys,'argv',self.argv), patch.object(app,'command',return_value='not-an-emulator') as cmd:
            with self.assertRaisesRegex(RuntimeError,'dedicated'):
                app.main()
            cmd.assert_called_once_with('hdc',self.target,'shell','param get const.product.model')
            self.assertFalse(self.record.exists())

    def test_prevent_installation_of_another_bundle(self):
        self.package('org.example.other')
        with patch.object(sys,'argv',self.argv), patch.object(app,'command') as cmd, patch.object(sys,'stderr'):
            with self.assertRaises(SystemExit):
                app.main()
            cmd.assert_not_called()

    @unittest.skipUnless(os.name=='posix','The launcher runs in WSL')
    def test_launcher_accepts_only_exact_emulator_label(self):
        source=(Path(__file__).resolve().parents[1]/'tools/run-lab-wsl.sh').read_text(encoding='utf-8')
        guard=source[source.index('model=$(target_hdc'):source.index('bundle=com.erp2.harmony.')]
        script="set -eu\ntarget_hdc() { printf '%s' \"$MODEL\"; }\n"+guard
        for answer,expected in [('emulator\r\n',0),('emulator \r\n',0),(' emulator\t\r\n',0),('phone',1),
                                ('emulator phone',1),('emu lator',1),('emulator\nphone',1),('',1)]:
            with self.subTest(model=answer):
                run=subprocess.run(['bash','-c',script],env=dict(os.environ,MODEL=answer),
                                   stdin=subprocess.DEVNULL,capture_output=True)
                self.assertEqual(run.returncode,expected)

    def test_receipt_change(self):
        data = dict(bundle=app.BUNDLE,target=self.target,updateTime=12345)
        self.record.write_text(json.dumps(data),encoding='utf-8')
        with patch.dict(os.environ,ERP_HARMONY_RECEIPT=str(self.record)), patch.object(app,'command') as cmd:
            cmd.side_effect=['emulator',json.dumps(data)]
            self.assertEqual(app.receipt('hdc',self.target),data)
            cmd.side_effect=['emulator',json.dumps(dict(data,updateTime=12346))]
            with self.assertRaisesRegex(RuntimeError,'HAP changed'):
                app.receipt('hdc',self.target)

    @unittest.skipUnless(os.name=='posix','The launcher runs in WSL')
    def test_only_the_selected_emulator_counts_as_busy(self):
        guard=Path(__file__).resolve().parents[1]/'tools/emulator-free.sh'
        stub=self.path/'pgrep'
        stub.write_text('#!/bin/sh\nprintf "%s" "$BUSY"\n',encoding='utf-8')
        stub.chmod(0o755)
        run='/mnt/c/Program Files/Huawei/hdc.exe '
        for line,expected in [('',0),(run+'-t 127.0.0.1:5555 shell aa test -b x',3),
                              (run+'-t 127.0.0.1:55550 shell aa test -b x',0),(run+'-t 127.0.0.1:15557 install x.hap',0),
                              (run+'shell aa test -b x',3),(run+'shell aa test -b x -t 5',3),
                              ("pwsh -c hdc.exe -t '127.0.0.1:5555' shell aa test",3),
                              (run+'-t 127.0.0.1:15557 shell aa test\n8 '+run+'-t 127.0.0.1:5555 install x.hap',3)]:
            with self.subTest(line=line):
                got=subprocess.run(['bash',str(guard),self.target],stdin=subprocess.DEVNULL,capture_output=True,
                                   env=dict(os.environ,PATH=str(self.path)+':'+os.environ['PATH'],BUSY='7 '+line+'\n' if line else ''))
                self.assertEqual(got.returncode,expected)


class PartialReads(unittest.TestCase):
    # 控件树只剩空的网页容器时，画面正常才可以多等。空白页必须照旧失败。
    def reads(self, count, bright, screens=True):
        from device import Driver
        driver=Driver(argparse.Namespace(hdc='hdc',target='127.0.0.1:5555',out=Path('.'),screens=screens))
        frames=SimpleNamespace(brightness=lambda path:None,visible=lambda values:bright)    # 检查环境没有 Pillow
        now=[0.0]
        page={'attributes':{'text':'resource://rawfile/index.html','type':'Web','bounds':'[0,0][900,900]'},'children':[]}
        full=dict(page,children=[{'attributes':{'text':'存草稿','type':'button','bounds':'[0,0][90,90]'}}])
        trees=[page]*count
        def shell(cmd):
            now[0]+=0.9
            return json.dumps(trees.pop() if trees else full)
        with patch.object(driver,'shell',shell), patch.object(driver,'capture'), patch('device.time.monotonic',lambda:now[0]), \
                patch('device.time.sleep',lambda s:now.__setitem__(0,now[0]+s)), \
                patch.dict(sys.modules,frames=frames):
            driver.wait('存草稿','button')
        return driver.partials

    def test_normal_screen(self):
        self.assertEqual(self.reads(17,True),17)

    def test_blank_screen_or_no_screenshot(self):
        for args in ((8,False),(8,True,False)):
            with self.subTest(args), self.assertRaisesRegex(RuntimeError,'Expected control missing'):
                self.reads(*args)

    def test_time_limit(self):
        with self.assertRaisesRegex(RuntimeError,'Expected control missing'):
            self.reads(40,True)


if __name__=='__main__':
    unittest.main()
