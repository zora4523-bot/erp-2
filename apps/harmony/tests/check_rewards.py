"""Reproduce the actual merged label, keep-open list and adjacent inputs from the phone lab."""
import unittest
from unittest.mock import patch
from device_register import Clerk, PRODUCT

TITLE='搜索商品添加（基本单位）'
ROW=(PRODUCT+' 库存 17 瓶','button',(56,756,1260,925))
CLOSE=('关闭','button',(1148,393,1274,520))
SHEET=(TITLE,'heading',(70,412,742,500))
ADD=(TITLE,'button',(56,1643,1260,1791))
PRICE=(462,2215,784,2363)
FORM=[
    ('新开积分兑换单','heading',(70,412,462,500)),
    (PRODUCT,'genericContainer',(112,1911,323,1993)),
    ('基本单位：瓶 · 库存 17','genericContainer',(112,2024,570,2093)),
    ('1','textField',(112,2215,434,2363)),
    ('每单位积分','staticText',(462,2135,690,2189)),
    ('','textField',PRICE),
    ('','textField',(112,2390,1204,2538)),
    ('保存并审核','button',(877,2555,1260,2695)),
]


class Simulated(Clerk):
    def __init__(self,*rows,stuck=False):
        self.area=(0,137,1316,2734)
        self.nodes=[ADD]
        self.presses=[]
        self.rows=[SHEET,CLOSE,*rows]
        self.stuck=stuck

    def refresh(self):
        pass

    def press(self,box):
        self.presses.append(box)
        if box==ADD[2]:
            self.nodes=self.rows
        elif box==CLOSE[2] and not self.stuck:
            self.nodes=FORM


@patch('time.sleep',lambda delay:None)
class Rewards(unittest.TestCase):
    def test_single_item_then_explicit_close(self):
        ui=Simulated(ROW)
        ui.select_reward()
        self.assertEqual(ui.presses,[ADD[2],ROW[2],CLOSE[2]])
        self.assertEqual(ui.locate(['每单位积分'],field=True),PRICE)

    def test_duplicate_name_and_same_stock(self):
        ui=Simulated(ROW,(ROW[0],ROW[1],(56,926,1260,1100)))
        with self.assertRaisesRegex(RuntimeError,'No unambiguous'):
            ui.select_reward()
        self.assertEqual(ui.presses,[ADD[2]])

    def test_other_stock(self):
        ui=Simulated((ROW[0].replace('17','7'),*ROW[1:]))
        with self.assertRaisesRegex(RuntimeError,'No unambiguous'):
            ui.select_reward()
        self.assertEqual(ui.presses,[ADD[2]])

    def test_wrong_accessibility_type(self):
        ui=Simulated((ROW[0],'heading',ROW[2]))
        with self.assertRaisesRegex(RuntimeError,'No unambiguous'):
            ui.select_reward()
        self.assertEqual(ui.presses,[ADD[2]])

    def test_stuck_picker(self):
        ui=Simulated(ROW,stuck=True)
        with self.assertRaisesRegex(RuntimeError,'Expected control missing'):
            ui.select_reward()
        self.assertEqual(len(ui.presses),3)


if __name__=='__main__':
    unittest.main()
