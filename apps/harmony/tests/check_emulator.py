"""Run without HDC. These tests abort before any installer, port forward or app launch."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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


if __name__=='__main__':
    unittest.main()
