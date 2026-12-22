"""No device needed. Only reset a synthetic interrupted owner title on the isolated lab."""
import unittest
from device_terminal import edit_title

BOX=(56,932,1260,1080)
RESET=(56,2300,1260,2440)
OPEN=(22,200,123,330)


class Prompt:
    def __init__(self,initial, *, stuck=False,duplicate=False):
        self.nodes=[(initial,'textField',BOX)]*(2 if duplicate else 1)
        self.stuck=stuck
        self.pressed=[]

    def locate(self,labels,kinds=(),*,field=False):
        if field and labels==['本机窗口标题']:
            return BOX
        if labels[0]=='恢复默认偏好':
            return RESET
        assert labels[0]=='收银本机偏好'
        return OPEN

    def wait(self,name,kind):
        assert name=='保存' and kind=='button'

    def press(self,box):
        self.pressed.append(box)
        if box==RESET and not self.stuck:
            self.nodes=[('','textField',BOX)]


class PreviouslyStored(unittest.TestCase):
    def test_new(self):
        screen=Prompt('')
        self.assertEqual(edit_title(screen),BOX)
        self.assertEqual(screen.pressed,[OPEN])

    def test_reenter_before_save(self):
        screen=Prompt('SHOP320F')
        self.assertEqual(edit_title(screen,owner=True),BOX)
        self.assertEqual(screen.pressed,[OPEN,RESET])

    def test_unrelated_title(self):
        for previous in ['普通门店','SHOP320FSHOPD260','SHOPZZZZ','DESK1234']:
            screen=Prompt(previous)
            with self.assertRaisesRegex(RuntimeError,'Unexpected stored'):
                edit_title(screen,owner=True)
            self.assertEqual(screen.pressed,[OPEN])

    def test_staff_never_reset_a_prior_title(self):
        screen=Prompt('SHOP320F')
        with self.assertRaisesRegex(RuntimeError,'Unexpected stored'):
            edit_title(screen)
        self.assertEqual(screen.pressed,[OPEN])

    def test_reject_failed_reset(self):
        with self.assertRaisesRegex(RuntimeError,'Do not append'):
            edit_title(Prompt('SHOP320F',stuck=True),owner=True)

    def test_ambiguous_control(self):
        with self.assertRaisesRegex(RuntimeError,'Unconfirmed title'):
            edit_title(Prompt('',duplicate=True),owner=True)


if __name__=='__main__':
    unittest.main()
