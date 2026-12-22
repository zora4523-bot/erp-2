"""Driver geometry from the API 24 phone emulator, including the edge above the native tabs."""
import unittest
from device import Driver

TARGET = '其他入库'
VISIBLE = (73, 645, 355, 905)


class Menu:
    area = (0, 137, 1316, 2521)
    link = Driver.link

    def __init__(self, *positions):
        self.positions = positions
        self.movements = []

    def find(self, title, kind):
        assert title == TARGET and kind == 'link'
        return self.positions[min(len(self.movements), len(self.positions)-1)]

    def scroll(self, up=True):
        self.movements.append(up)


class Position(unittest.TestCase):
    def test_visible(self):
        menu = Menu(VISIBLE)
        self.assertEqual(menu.link(TARGET), VISIBLE)
        self.assertEqual(menu.movements, [])

    def test_clipped_at_native_bar(self):
        menu = Menu((73, 2458, 355, 2521), VISIBLE)
        self.assertEqual(menu.link(TARGET), VISIBLE)
        self.assertEqual(menu.movements, [True])

    def test_clipped_at_top(self):
        menu = Menu((73, 137, 355, 202), VISIBLE)
        self.assertEqual(menu.link(TARGET), VISIBLE)
        self.assertEqual(menu.movements, [False])

    def test_clipped_for_entire_search(self):
        menu = Menu(None, (73, 2458, 355, 2521))
        with self.assertRaisesRegex(RuntimeError,'Missing menu entry'):
            menu.link(TARGET)
        self.assertEqual(len(menu.movements), 8)


if __name__ == '__main__':
    unittest.main()
