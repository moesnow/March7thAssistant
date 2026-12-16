import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

from PIL import Image, ImageDraw

from tools import kitchen


def frame(*buttons, panel=True, yellow=True, full=False, ice_low=False, levels=None):
    image = Image.new('RGB', (1280, 720))
    if full:
        # 补满后三种食材都看得到：草莓、蓝莓和油豆腐。
        image.paste((220, 30, 30), (892, 543, 1044, 640))
        image.paste((40, 60, 200), (1088, 533, 1246, 640))
        image.paste((250, 150, 40), (865, 351, 1027, 478))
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
        for box in kitchen.REFILL_BARS.values():
            image.paste(gold, box)
    for key, level in (levels or {}).items():
        # 补货进度条从左往右变黄，level 是已补的比例。
        left, top, right, bottom = kitchen.REFILL_BARS[key]
        if level > 0:
            image.paste(gold, (left, top, left + round((right - left) * level), bottom))
    return image


class RefillRecorded(Exception):
    pass


class KitchenRestockTests(unittest.TestCase):
    def test_ice_cream_long_press_stays_out_of_the_restock_key_batch(self):
        image = frame('3', '4', 'e', ice_low=True)
        self.assertEqual(kitchen._restock_lit_buttons(kitchen._rgb(image)), ['3', '4', 'e'])

    def play(self, frames, *, fail_key=None, reject_key=None, start=0., expect=RefillRecorded, **options):
        captures = iter([frames[0], *frames])
        last = frames[-1]
        self.events, self.held = [], set()
        self.now = start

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
            nonlocal reject_key
            self.events.append(('down', key))
            if key == reject_key:
                reject_key = None
                return False
            self.held.add(key)
            if key == fail_key:
                raise OSError('模拟按键中断')

        def up(key, **_):
            self.events.append(('up', key))
            self.held.discard(key)

        def record(_, path, *, progress=False):
            # 只有等补货结果的用例在第一次记录时结束；其余用例跑到营业时限。
            if expect is RefillRecorded and ('-stock' in path.name or '-retry-restock' in path.name):
                raise RefillRecorded(path.name)

        def tap(key, **_):
            self.events.append(('tap', key))

        auto = Mock(press_key=tap, input_handler=Mock(press_key=tap, press_key_down=down, press_key_up=up))
        modules = {'utils.admin': SimpleNamespace(is_user_admin=lambda: True), 'module.automation': SimpleNamespace(auto=auto),
                   'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False))}
        with (patch.object(Path, 'mkdir'), patch.object(Path, 'open', mock_open()), patch.dict(sys.modules, modules),
              patch.multiple(kitchen, capture_game=capture, _save_sample=record, _in_service=lambda _: True,
                             _read_label=lambda *_: '', _is_assisted_cooking=lambda *_: False,
                             time=SimpleNamespace(monotonic=lambda: self.now, sleep=sleep))):
            with self.assertRaises(expect) as result:
                kitchen.run_shift(Path('test-kitchen-restock'), single_order=True, target=800, **options)
        return str(result.exception)

    def refill_keys(self):
        return [event for event in self.events if event[1] != '1']

    def test_refill_keys_are_pressed_one_by_one_and_r_is_never_pressed_while_refilling(self):
        cooking = frame(panel=False, yellow=False)
        lit = frame('3', '4', 'e')
        rising = [frame('3', '4', 'e', levels={'3': x, '4': x, 'e': x}) for x in (.2, .4, .6, .8)]
        auto_switch = frame(panel=False)  # 游戏补满后自动切回：切换图标还黄着，补货区的虚线已消失
        final = frame(panel=False, yellow=False, full=True)
        result = self.play([cooking, lit, *rising, auto_switch, final])
        self.assertIn('-stocked-', result)
        self.assertEqual(self.refill_keys(), [
            ('tap', 'r'),
            ('down', '3'), ('up', '3'), ('down', '4'), ('up', '4'), ('down', 'e'), ('up', 'e'),
        ])

    def test_refill_the_game_did_not_accept_is_pressed_again(self):
        # 草莓、油豆腐的进度条在涨，蓝莓的一直不动：0.5 秒后补按 4，涨起来以后就不再按。
        lit = frame('3', '4', 'e')
        waiting = [frame('3', '4', 'e', levels={'3': .1 * n, 'e': .1 * n}) for n in range(1, 7)]
        started = [frame('3', '4', 'e', levels={'3': .9, '4': .1 * n, 'e': .9}) for n in range(1, 6)]
        self.play([lit, lit, *waiting, *started, frame(panel=False), frame(panel=False, yellow=False)])
        self.assertEqual(self.refill_keys().count(('down', '4')), 2)
        self.assertNotIn(('tap', 'r'), self.refill_keys())

    def test_nothing_to_refill_leaves_with_a_single_r(self):
        gray = frame()
        result = self.play([gray] * 14 + [frame(panel=False, yellow=False)])
        self.assertIn('-stock-partial-', result)
        self.assertEqual(self.refill_keys(), [('tap', 'r')])

    def test_refill_that_never_starts_gives_up_after_a_few_presses_without_toggling(self):
        # 按键一直没被游戏接收：补按几次后交回调度，不按 R，也不干等到整体兜底。
        stuck = frame('4')
        self.now = 0.
        result = self.play([stuck] * 200)
        self.assertIn('-retry-restock', result)
        self.assertEqual(self.refill_keys().count(('down', '4')), kitchen.RESTOCK_MISSES + 1)
        self.assertNotIn(('tap', 'r'), self.refill_keys())
        self.assertLess(self.now, kitchen.RESTOCK_LIMIT)

    def test_bar_that_stops_after_one_step_is_pressed_again(self):
        # 实机：按一下只补一格，进度条停在一半、按钮仍亮，要再按才会补满（以前会干等 8 秒）。
        cooking = frame(panel=False, yellow=False)
        first = [frame('3', levels={'3': x}) for x in (0, .25, .5)]
        settled = [frame('3', levels={'3': .5})] * 4
        second = [frame('3', levels={'3': x}) for x in (.75, 1.)]
        result = self.play([cooking, *first, *settled, *second, frame(panel=False), frame(panel=False, yellow=False)])
        self.assertNotIn('-retry-restock', result)
        self.assertEqual(self.refill_keys().count(('down', '3')), 2)
        self.assertEqual(self.refill_keys().count(('tap', 'r')), 1)

    def test_two_failed_r_switch_to_auto_restock_for_the_rest_of_the_shift(self):
        # 补货已满级时按 R 进不了补货页。以前判定后仍被 attempt 覆盖成几百毫秒后重试，整班反复按 R。
        learned = {}
        self.play([frame(panel=False, yellow=False)] * 400, expect=RuntimeError, learned=learned)
        self.assertEqual(self.refill_keys().count(('tap', 'r')), 2)
        self.assertIs(learned['auto_restock'], True)

    def test_known_auto_restock_never_presses_r_for_idle_stocking(self):
        self.play([frame(panel=False, yellow=False)] * 400, expect=RuntimeError, auto_restock=True)
        self.assertNotIn(('tap', 'r'), self.refill_keys())

    def test_interruption_releases_each_held_key(self):
        result = self.play([frame('3', '4', 'e')] * 2, fail_key='4')
        self.assertIn('-retry-restock', result)
        self.assertEqual(self.refill_keys(), [('down', '3'), ('up', '3'), ('down', '4'), ('up', '4')])
        self.assertFalse(self.held)

    def test_rejected_mixer_input_does_not_interrupt_restocking(self):
        cooking = frame(panel=False, yellow=False)
        rising = [frame('3', levels={'3': level}) for level in (.3, .6)]
        frames = [cooking, frame('3'), *rising, frame(panel=False), frame(panel=False, yellow=False, full=True)]
        result = self.play(frames, reject_key='1', start=5.)
        self.assertIn('-stocked-', result)
        self.assertIn(('down', '1'), self.events)
        self.assertIn(('up', '1'), self.events)
        self.assertFalse(self.held)

    def test_mixer_keeps_running_while_restocking(self):
        # 实测证明补货排队和长按 1 无关，补货时不松开搅拌，免得白白耽误冰淇淋。
        cooking = frame(panel=False, yellow=False)
        rising = [frame('3', '4', 'e', levels={'3': x, '4': x, 'e': x}) for x in (.3, .6)]
        final = frame(panel=False, yellow=False, full=True)
        self.play([cooking, frame('3', '4', 'e'), *rising, frame(panel=False), final], start=5.)
        self.assertEqual(self.events[0], ('down', '1'))
        refill = self.events.index(('down', '3'))
        self.assertNotIn(('up', '1'), self.events[:refill])

    def test_empty_basket_is_not_reported_as_fully_stocked(self):
        # 回到制作页后，空蓝莓筐的竹编颜色和满进度条一样是金黄色，不能据此判定补满。
        image = frame(panel=False, yellow=False, full=True)
        with patch.object(kitchen, '_stock_ratios', return_value=(.70, 0., .50)):
            self.assertFalse(kitchen._restock_full(kitchen._rgb(image)))
        with patch.object(kitchen, '_stock_ratios', return_value=(.70, .60, .50)):
            self.assertTrue(kitchen._restock_full(kitchen._rgb(image)))
