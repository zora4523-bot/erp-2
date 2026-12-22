"""No device needed. Each operator only resets a synthetic title of their own on the isolated lab."""
import unittest
from device_terminal import edit_title, reset

BOX=(56,932,1260,1080)
RESET=(56,2300,1260,2440)
OPEN=(22,200,123,330)
SAVE=(640,2480,1200,2620)


class Prompt:
    area=(0,140,1256,2700)

    def __init__(self,initial, *, stuck=False,duplicate=False,below=0,wide=False):
        self.nodes=[(initial,'textField',BOX)]*(2 if duplicate else 1)
        self.stuck=stuck
        self.below=below        # how far the end of the form still sits under the foot
        self.wide=wide
        self.pressed=[]

    def find(self,name,kind=None):
        left,top,right,bottom=RESET
        return {'保存':SAVE,'恢复默认':(56,2480,300,2620) if self.wide else None,
                '恢复默认偏好':None if self.wide else (left,top+self.below,right,bottom+self.below)}.get(name)

    def scroll(self,up=True):
        self.below=max(0,self.below-900) if up else self.below

    def tap(self,name):
        self.pressed.append(self.find(name))

    def locate(self,labels,kinds=(),*,field=False):
        if field and labels==['本机窗口标题']:
            return BOX
        assert labels[0]=='收银本机偏好'
        return OPEN

    def wait(self,name,kind=None):
        assert name in ('保存','已保存本机偏好','挂单')

    def press(self,box):
        self.pressed.append(box)
        if box==RESET and not self.stuck:
            self.nodes=[('','textField',BOX)]


class PreviouslyStored(unittest.TestCase):
    def test_new(self):
        screen=Prompt('')
        self.assertEqual(edit_title(screen,'DESK'),BOX)
        self.assertEqual(screen.pressed,[OPEN])

    def test_reenter_before_save(self):
        for mine,previous in (('SHOP','SHOP320F'),('DESK','DESK5C64')):
            screen=Prompt(previous)
            self.assertEqual(edit_title(screen,mine),BOX)
            self.assertEqual(screen.pressed,[OPEN,RESET])

    def test_scrolls_clear_of_the_foot(self):
        # The UI tree lists the button although the foot, with 取消 on its left, covers it.
        screen=Prompt('DESK1234',below=210)
        reset(screen)
        self.assertEqual(screen.pressed,[OPEN,RESET,SAVE])

    def test_wide_dialog_keeps_it_in_the_foot(self):
        screen=Prompt('DESK1234',wide=True)
        reset(screen)
        self.assertEqual(screen.pressed,[OPEN,(56,2480,300,2620),SAVE])

    def test_unrelated_title(self):
        for previous in ['普通门店','SHOP320FSHOPD260','SHOPZZZZ','DESK1234']:
            screen=Prompt(previous)
            with self.assertRaisesRegex(RuntimeError,'Unexpected stored'):
                edit_title(screen,'SHOP')
            self.assertEqual(screen.pressed,[OPEN])

    def test_staff_never_reset_an_owner_title(self):
        # Seeing it here would mean preferences leak between operators.
        screen=Prompt('SHOP320F')
        with self.assertRaisesRegex(RuntimeError,'Unexpected stored'):
            edit_title(screen,'DESK')
        self.assertEqual(screen.pressed,[OPEN])

    def test_reject_failed_reset(self):
        with self.assertRaisesRegex(RuntimeError,'Do not append'):
            edit_title(Prompt('SHOP320F',stuck=True),'SHOP')

    def test_ambiguous_control(self):
        with self.assertRaisesRegex(RuntimeError,'Unconfirmed title'):
            edit_title(Prompt('',duplicate=True),'SHOP')


if __name__=='__main__':
    unittest.main()
