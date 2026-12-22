"""Small, offline counterexamples. Use real archive data with tools/audit_delivery.py."""
import contextlib
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from audit_delivery import check_manifest, digest  # noqa: E402
from acceptance import paired_memory  # noqa: E402
from compare_hap import compare  # noqa: E402


class Archive(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name)
        self.file=self.root/'验收 1'/'提交记录.json'
        self.file.parent.mkdir()
        self.file.write_bytes(b'{}')
        self.manifest=self.root/'SHA256SUMS'
        self.entry=digest(self.file)+'  '+self.file.relative_to(self.root).as_posix()+'\n'
        self.manifest.write_text(self.entry,encoding='utf-8')

    def validate(self):
        with contextlib.redirect_stdout(StringIO()):
            check_manifest(self.root)

    def test_lost_file(self):
        self.validate()
        self.file.unlink()
        with self.assertRaises(AssertionError):
            self.validate()

    def test_corruption(self):
        self.file.write_bytes(b'[]')
        with self.assertRaises(AssertionError):
            self.validate()

    def test_unreported(self):
        (self.root/'.DS_Store').write_bytes(b'')
        self.validate()
        (self.root/'另一次验收').write_bytes(b'{}')
        with self.assertRaises(AssertionError):
            self.validate()

    def test_missing_and_duplicate_manifest_entries(self):
        for suffix in (self.entry, self.entry.replace('  验收','  另一份验收')):
            self.manifest.write_text(self.entry+suffix,encoding='utf-8')
            with self.assertRaises(AssertionError):
                self.validate()

    def test_offline_cli_without_site_packages(self):
        tool=Path(__file__).resolve().parents[1]/'tools/audit_delivery.py'
        result=subprocess.run([sys.executable,'-B','-S',str(tool),str(self.root),'--manifest-only'],
                              cwd=self.root,text=True,capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('PASS SHA256SUMS 1 files',result.stdout)

    def test_reject_linked_manifest(self):
        real=self.root/'.checksum'
        self.manifest.rename(real)
        self.manifest.symlink_to(real.name)
        with self.assertRaises(AssertionError):
            self.validate()

    def test_reject_linked_directory(self):
        real=self.root/'.original'
        self.file.parent.rename(real)
        self.file.parent.symlink_to(real.name,target_is_directory=True)
        with self.assertRaises(AssertionError):
            self.validate()

    def test_reject_link(self):
        sample=self.file.parent/'.saved'
        self.file.rename(sample)
        self.file.symlink_to(sample.name)
        with self.assertRaises(AssertionError):
            self.validate()


class Recompile(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base=Path(scratch.name)
        self.orig=self.base/'a.zip'
        self.other=self.base/'b.zip'
        self.make(self.orig,2025)

    def make(self,dest,year,member=b'test',metadata=1):
        with ZipFile(dest,'w') as package:
            for name,data in [('ets/modules.abc',member),('resources/rawfile/app.js',b'plain')]:
                item=ZipInfo(name,(year,1,1,0,0,0))
                item.external_attr=metadata
                package.writestr(item,data)

    def test_changed_timestamp(self):
        self.make(self.other,2026)
        record=compare(self.orig,self.other)
        self.assertFalse(record['equalArchives'])
        self.assertEqual(record['sameMembers'],2)
        self.assertGreater(record['timestampBytesDiffering'],0)

    def test_changed_payload(self):
        self.make(self.other,2025,b'data')
        with self.assertRaises(AssertionError):
            compare(self.orig,self.other)

    def test_changed_header(self):
        self.make(self.other,2026,metadata=2)
        with self.assertRaises(AssertionError):
            compare(self.orig,self.other)


class ProcessSamples(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.file=Path(scratch.name)/'memory.json'
        self.proof={'bundle':'com.erp2.harmony.lab','updateTime':7}
        def trace(n):
            return dict(samples=[[i,n+(1024 if i==4 else 0)] for i in range(1,7)],
                        baselineKiB=n,peakKiB=n+1024,observedDeltaMiB=1.0)
        combined=trace(150)
        combined.update(peakKiB=2198,observedDeltaMiB=2.0)
        combined['samples'][3][1]=2198
        self.record=dict(**trace(100),count=6,process=self.proof['bundle'],install=deepcopy(self.proof),
                         renderer=trace(50),pairedTotal=combined)

    def measure(self):
        self.file.write_text(json.dumps(self.record))
        return paired_memory(self.file,self.proof)

    def test_different_install(self):
        self.assertEqual(self.measure()['pairedTotal']['observedDeltaMiB'],2.0)
        self.record['install']['updateTime']+=1
        with self.assertRaises(AssertionError):
            self.measure()

    def test_unaligned(self):
        self.record['renderer']['samples'][3][0]+=0.1
        with self.assertRaises(AssertionError):
            self.measure()

    def test_peak(self):
        self.record['pairedTotal']['peakKiB']-=1
        with self.assertRaises(AssertionError):
            self.measure()

    def test_total(self):
        self.record['pairedTotal']['samples'][4][1]+=1
        with self.assertRaises(AssertionError):
            self.measure()


class Update(unittest.TestCase):
    def setUp(self):
        from rollout import audit
        self.audit=audit
        normal=['low GET open 200','low POST login 200','low GET me 200']
        gate=['high GET me 426','high POST logout 200','high GET open 426']
        events=normal+gate+normal+['low POST logout 200']*2
        self.record=dict(events=events,app='1.0.0',minimum='1.1.0',counts=[dict(qty='17.00',serverDocs=1) for _ in range(3)])
        self.log='\n'.join('ROLLOUT '+x for x in events)
        self.assertEqual(audit(self.record,self.log),events)

    def test_missing_logout_during_gate(self):
        with self.assertRaises(ValueError):
            self.audit(self.record,self.log.replace('ROLLOUT high POST logout 200',''))

    def test_missing_login_after_gate(self):
        self.record['events'].pop(-4)
        with self.assertRaises(ValueError):
            self.audit(self.record,'\n'.join('ROLLOUT '+x for x in self.record['events']))

    def test_wrong_quantity(self):
        self.record['counts'][-1]['qty']='18'
        with self.assertRaises(ValueError):
            self.audit(self.record,self.log)

    def test_posting(self):
        self.record['counts'][-1]['serverDocs']=2
        with self.assertRaises(ValueError):
            self.audit(self.record,self.log)


if __name__=='__main__':
    unittest.main()
