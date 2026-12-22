"""Control matching is tested offline. Pass --fixture for a disposable API round trip without hdc."""
import os
import secrets
import sys
import unittest

from device_import import control, make_sheet, verify_book

FILE = 'Hab12cd34.xlsx'


def layout(*labels, selected=0):
    def entry(name, index):
        y = 2400 if name == '完成' else 530+150*index
        return dict(attributes=dict(bounds=f'[35,{y}][245,{y+100}]', text=name))
    return dict(children=[entry(name,i) for i,name in enumerate([*labels,f'已选 ({selected})','完成'])])


class ImportControl(unittest.TestCase):
    def test_unique(self):
        for key,args in [('browse',['最近','浏览']), ('phone',['浏览','我的手机']),
                         ('downloads',['我的手机','Download']), ('file',['Download',FILE])]:
            self.assertEqual(control(layout(*args),FILE,key), (35,680,245,780))
        self.assertEqual(control(layout('Download',FILE,selected=1),FILE,'confirm'), (35,2400,245,2500))

    def test_isolated_draft(self):
        archive='Za7bc0482.zip'
        self.assertEqual(control(layout('Download',archive),archive,'file'),(35,680,245,780))
        for other in ('other.zip','Zzzzzzzzz.zip','Ha7bc0482.zip','Za7bc0482.xlsx','za7bc0482.zip'):
            self.assertIsNone(control(layout('Download',other),other,'file'))
        self.assertIsNone(control(layout('Download',archive,archive),archive,'file'))

    def test_single_selection_local_browse(self):
        def single(*labels):
            data=layout(*labels)
            data['children']=data['children'][:-2]
            return data
        for step,args in [('phone',['浏览','我的手机']),('downloads',['我的手机','Download'])]:
            self.assertEqual(control(single(*args),FILE,step), (35,680,245,780))
        local=['我的手机','Download',FILE]
        self.assertEqual(control(single(*local),FILE,'file',mode=True),((35,830,245,930),False))
        self.assertEqual(control(layout(*local),FILE,'file',mode=True),((35,830,245,930),True))
        for args in [local[1:],['云盘',*local[1:]],local+[FILE],local+['打开'],local+['已选 2']]:
            self.assertIsNone(control(single(*args),FILE,'file',mode=True))
        self.assertIsNone(control(single(*local),FILE,'confirm'))

    def test_exact_file_only(self):
        self.assertIsNone(control(layout('Download',FILE,FILE),FILE,'file'))
        self.assertIsNone(control(layout('Download',FILE+' (1)'),FILE,'file'))
        self.assertIsNone(control(layout('Download','other.xlsx'),'other.xlsx','file'))

    def test_folder(self):
        self.assertIsNone(control(layout('最近',FILE),FILE,'file'))
        self.assertIsNone(control(layout('我的手机',FILE,selected=1),FILE,'confirm'))
        self.assertIsNone(control(layout('云盘','Download'),FILE,'downloads'))

    def test_no_multiple_selection(self):
        self.assertIsNone(control(layout('Download',FILE,selected=1),FILE,'file'))
        self.assertIsNone(control(layout('Download',FILE,selected=2),FILE,'confirm'))
        self.assertIsNone(control(layout('Download',FILE),FILE,'confirm'))

    def test_different_dialog(self):
        for label in ('删除文件', '替换', '覆盖', '将文件保存至 Download'):
            self.assertIsNone(control(layout('Download',FILE,label),FILE,'file'))


def fixture():
    from scale import Store
    if not __debug__:
        raise RuntimeError('Enable assertions')
    os.environ['ERP_LAB_TEST_PHONE'] = '17' + str(secrets.randbelow(10**9)).zfill(9)
    os.environ['ERP_LAB_TEST_PASSWORD'] = 'B' + secrets.token_hex(8)
    try:
        service = Store(True)
    finally:
        os.environ.pop('ERP_LAB_TEST_PHONE')
        os.environ.pop('ERP_LAB_TEST_PASSWORD')
    try:
        refused = service.call('products/import',make_sheet(5001),413)
        assert refused['error'] == '一次最多导入 5000 行，请分几次'
        assert service.call('products')['count'] == 0
        print('PASS 5001 rows rejected with HTTP 413 and zero new products')
        data = make_sheet(5000)
        assert service.call('products/import',data)['count'] == 5000
        assert service.call('products')['count'] == 5000
        assert verify_book(service.call('export/products')) == 5000
        print('PASS exactly 5000 rows imported and all values independently verified')
        fault = service.call('products/import',data,422)
        assert fault['rows'] and service.call('products')['count'] == 5000
        assert verify_book(service.call('export/products')) == 5000
        print('PASS duplicate rejected with HTTP 422, no partial changes. No device actions.')
    finally:
        service.call('logout',{})


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        fixture()
    else:
        unittest.main()
