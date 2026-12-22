"""Offline cases for the narrowly scoped file picker test. No UI or HDC commands."""
import copy
import unittest

from device_export import save_target


def node(text='', button=False, bounds='[0,0][100,100]'):
    return dict(attributes=dict(text=text,clickable=str(button).lower(),bounds=bounds))


class WorkbookSaveTarget(unittest.TestCase):
    def setUp(self):
        self.name = 'ERP2-导出-1797864470393.xlsx'
        self.tree = dict(children=[node('将文件保存至 "Download"'),node('Download'),node(self.name),
                                   node('',True,'[1110,175][1266,316]')])

    def find(self):
        return save_target(self.tree,1797864470000,1797864470800)

    def test_current_export(self):
        self.assertEqual(self.find(),(self.name,(1110,175,1266,316)))

    def test_other_folder_and_stale_file(self):
        self.assertIsNone(save_target(self.tree,1797864470500,1797864470800))
        self.assertIsNone(save_target(self.tree,1797864470000,1797864470100))
        self.tree['children'][0] = node('将文件保存至 "Documents"')
        self.assertIsNone(self.find())

    def test_wrong_name(self):
        for name in ('ERP2-导入模板-1797864470393.xlsx','../'+self.name,'ERP2-导出-1.xlsx','unrelated.xlsx'):
            self.tree['children'][2] = node(name)
            self.assertIsNone(self.find())

    def test_overwrite_and_ambiguous_buttons(self):
        original = copy.deepcopy(self.tree)
        for label in ('覆盖','是否替换文件','ERP2-导出-1797864470394.xlsx'):
            self.tree = copy.deepcopy(original)
            self.tree['children'].append(node(label))
            self.assertIsNone(self.find())
        self.tree = original
        self.tree['children'].append(node('',True,'[1100,164][1244,304]'))
        self.assertIsNone(self.find())

    def test_wrong_or_unavailable_action(self):
        self.tree['children'][3]['attributes']['enabled'] = 'false'
        self.assertIsNone(self.find())
        self.tree['children'][3] = node('',True,'[95,453][175,567]')
        self.assertIsNone(self.find())


if __name__ == '__main__':
    unittest.main()
