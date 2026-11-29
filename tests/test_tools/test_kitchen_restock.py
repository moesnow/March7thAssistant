import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

from PIL import Image, ImageDraw

from tools import kitchen


def frame(*buttons, panel=True, yellow=True, full=False, ice_low=False):
    image = Image.new('RGB', (1280, 720))
    if not ice_low:
        image.paste((240, 192, 174), kitchen.ICE_CREAM_TRAY)
    gold = (250, 201, 100)
    if yellow:
        image.paste(gold, (1056, 339, 1113, 391))
    if panel:
        draw = ImageDraw.Draw(image)
        for x in range(930, 1260, 16):
            draw.line((x, 695, x + 7, 695), fill='white', width=2)
    for key, (left, top, right, bottom) in kitchen.REFILL_BUTTONS:
        image.paste(gold if key in buttons else (135, 135, 135), (left, top, right, bottom))
        if panel:
            image.paste((85, 72, 89), (left + 19, top + 3, left + 25, top + 27))
            image.paste((85, 72, 89), (left + 5, top + 17, left + 38, top + 23))
    if full:
        for box in ((906, 524, 1015, 538), (1096, 524, 1209, 538), (895, 355, 1008, 369)):
            image.paste(gold, box)
    return image


class RefillRecorded(Exception):
    pass


class KitchenRestockTests(unittest.TestCase):
    def test_ice_cream_long_press_stays_out_of_the_restock_key_batch(self):
        image = frame('3', '4', 'e', ice_low=True)
        self.assertEqual(kitchen._restock_lit_buttons(kitchen._rgb(image)), ['3', '4', 'e'])

    def play(self, frames, *, fail_key=None):
        captures = iter([frames[0], *frames])
        last = frames[-1]
        self.events, self.held = [], set()
        self.now = 0.

        def sleep(seconds):
            self.now += seconds

        def capture():
            self.assertFalse(self.held - {'1'}, '3/4/E 补货键须先释放，再识别下一帧')
            sleep(.02)
            nonlocal last
            try:
                last = next(captures)
            except StopIteration:
                pass
            return 1, (last, (0, 0), 1)

        def down(key, **_):
            self.events.append(('down', key))
            self.held.add(key)
            if key == fail_key:
                raise OSError('模拟按键中断')

        def up(key, **_):
            self.events.append(('up', key))
            self.held.discard(key)

        def record(_, path):
            if '-stock' in path.name or '-retry-restock' in path.name:
                raise RefillRecorded(path.name)

        auto = Mock(press_key=lambda key, **_: self.events.append(('tap', key)))
        modules = {'win32gui': Mock(GetForegroundWindow=lambda: 1), 'pyautogui': SimpleNamespace(keyDown=down, keyUp=up),
                   'utils.admin': SimpleNamespace(is_user_admin=lambda: True), 'module.automation': SimpleNamespace(auto=auto),
                   'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False))}
        with (patch.object(Path, 'mkdir'), patch.object(Path, 'open', mock_open()), patch.dict(sys.modules, modules),
              patch.multiple(kitchen, capture_game=capture, _save_sample=record, _in_service=lambda _: True,
                             _read_label=lambda *_: '', _is_assisted_cooking=lambda *_: False,
                             time=SimpleNamespace(monotonic=lambda: self.now, sleep=sleep))):
            with self.assertRaises(RefillRecorded) as result:
                kitchen.run_shift(Path('test-kitchen-restock'), single_order=True, target=800)
        return str(result.exception)

    def test_lit_ingredients_are_pressed_together_and_only_remaining_buttons_repeat(self):
        cooking = frame(panel=False, yellow=False)
        auto_switch = frame('3', '4', 'e', panel=False)  # 切换图标还是黄色，加号及白色虚线已消失
        final = frame(panel=False, yellow=False, full=True)
        result = self.play([cooking, frame('3', '4', 'e'), frame('4'), auto_switch, final])
        self.assertIn('-stocked-', result)
        self.assertEqual(self.events, [
            ('tap', 'r'),
            ('down', '3'), ('down', '4'), ('down', 'e'),
            ('up', 'e'), ('up', '4'), ('up', '3'),
            ('down', '4'), ('up', '4'),
        ])

    def test_gray_buttons_leave_once_without_retrying_the_four_refill_rounds(self):
        gray = frame()
        result = self.play([gray, gray, frame(panel=False, yellow=False)])
        self.assertIn('-stock-partial-', result)
        self.assertEqual(self.events, [('tap', 'r')])

    def test_button_that_stays_lit_does_not_block_for_four_rounds(self):
        stuck = frame('e')
        result = self.play([stuck] * 5 + [frame(panel=False, yellow=False)])
        self.assertIn('-stock-partial-', result)
        self.assertEqual(self.events, [('down', 'e'), ('up', 'e'), ('tap', 'r')])

    def test_interruption_releases_each_held_key(self):
        result = self.play([frame('3', '4', 'e')] * 2, fail_key='4')
        self.assertIn('-retry-restock', result)
        self.assertEqual(self.events, [('down', '3'), ('down', '4'), ('up', '4'), ('up', '3')])
        self.assertFalse(self.held)
