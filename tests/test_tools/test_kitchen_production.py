import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from tools import kitchen, kitchen_fish


class ParfaitRound:
    """一位顾客的一局。用模拟的游戏截图和键盘回执驱动正式经营入口。"""

    def __init__(self, *, missed=None, rejected=None, delayed=None, prepared=False, empty_tray=False):
        self.now = 0.
        self.missed = missed
        self.rejected = rejected
        self.delayed = delayed
        self.empty_tray = empty_tray
        self.next_frame_delay = .12
        self.keys = []
        self.plate = {'tab', '2', '3', '4'} if prepared else set()
        self.served = False
        self.grill_empty = 0
        self.blocked_pickups = 0
        self.pickups = 0
        self.holding = False
        self.at_bin = False
        self.overlay_frames = 0

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += self.next_frame_delay
        self.next_frame_delay = .12
        image = Image.new('RGB', (1280, 720))
        pink = (240, 192, 174)
        if not self.empty_tray:
            image.paste(pink, kitchen.ICE_CREAM_TRAY)
            image.paste(pink, kitchen.ICE_CREAM_TRAY_BACK)
        if 'tab' in self.plate:
            image.paste((135, 166, 235), (590, 555, 736, 635))
        if '2' in self.plate:
            image.paste(pink, kitchen.PARFAIT_PLATE)
        if '3' in self.plate:
            image.paste((190, 72, 56), (597, 562, 630, 629))
        if '4' in self.plate:
            image.paste((50, 94, 170), (687, 566, 704, 605))
        if self.overlay_frames and '2' in self.plate:
            image.paste((220, 220, 220), (320, 240, 960, 416))
            image.paste((39, 39, 39), (320, 416, 960, 480))
            self.overlay_frames -= 1
        return 1, (image, (0, 0), 1)

    def press(self, key, wait_time):
        self.keys.append(key)
        self.sleep(wait_time)
        if key == self.rejected and (key != 'q' or self.keys.count('q') == 2):
            self.rejected = None
            return False
        if key == self.missed:
            self.missed = None
        else:
            self.plate.add(key)
            if key == 'q':
                self.grill_empty -= 1
            if key == '1':
                self.empty_tray = False
        if key == self.delayed:
            self.next_frame_delay = 3.
            self.delayed = None
        return True

    def drag(self, start, end, **kwargs):
        if start == kitchen.PREP_PLATE and {'2', '3', '4', 'space'} <= self.plate:
            self.served = True
            self.plate.clear()
        return True

    def pickup(self, x, y):
        self.pickups += 1
        self.holding = self.pickups > self.blocked_pickups
        return self.holding

    def move(self, x, y):
        self.at_bin = (x, y) == (.9, .82)
        return True

    def release(self):
        if self.holding and self.at_bin:
            self.plate.clear()
        self.holding = self.at_bin = False

    def play(self, third):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = Mock(press_key=self.press, drag_mouse=self.drag, _window_points=lambda *points: points,
                    mouse_down=self.pickup, mouse_move=self.move, input_handler=Mock(mouse_up=self.release))
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '制作完成', kitchen.TIMER_LABEL: '0:20'}
        def grill_states(rgb):
            return ('empty',) * self.grill_empty + ('cooking',) * (4 - self.grill_empty)

        with (patch.dict(sys.modules, modules), patch.object(kitchen_fish, 'grill_states', grill_states), patch.multiple(
            kitchen, capture_game=self.screenshot, time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
            _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(), _in_service=lambda rgb: True,
            _stock_ratios=lambda rgb: (1, 1, 1),
            _recognize_parfaits=lambda hsv: () if self.served or self.grill_empty else (kitchen.Order(.48, .32),),
            _discard_target=lambda image: (.9, .82) if self.holding else None,
        )):
            return kitchen.run_shift(MagicMock(), single_order=True, second=bool(self.grill_empty), third=third,
                                     target=800)


class KitchenProductionTests(unittest.TestCase):
    def test_early_parfait_waits_for_all_four_fruit_keys(self):
        game = ParfaitRound()
        self.assertTrue(game.play(third=False))
        self.assertEqual(game.keys, ['tab', '2', '3', '3', '4', '4', 'space'])

    def test_retries_only_the_missing_fruit(self):
        for missing in ('3', '4'):
            with self.subTest(missing=missing):
                game = ParfaitRound(missed=missing)
                self.assertTrue(game.play(third=True))
                self.assertEqual(game.keys, ['tab', '2', '3', '4', missing, 'space'])

    def test_partly_dispatched_fruit_keys_preserve_the_plate(self):
        for rejected in ('3', '4'):
            with self.subTest(rejected=rejected):
                game = ParfaitRound(rejected=rejected)
                self.assertTrue(game.play(third=True))
                self.assertEqual(game.keys, ['tab', '2', '3', '4', rejected, 'space'])

    def test_visible_food_takes_precedence_over_a_late_frame(self):
        for key in ('2', '4', 'space'):
            with self.subTest(key=key):
                game = ParfaitRound(delayed=key)
                self.assertTrue(game.play(third=True))
                self.assertEqual(game.keys, ['tab', '2', '3', '4', 'space'])

    def test_failed_finish_recovers_the_existing_plate(self):
        game = ParfaitRound(prepared=True, rejected='space')
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['space', 'space'])

    def test_failed_transfer_recovers_without_starting_the_recipe_twice(self):
        game = ParfaitRound(empty_tray=True, rejected='1')
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['1', '1', 'tab', '2', '3', '4', 'space'])

    def test_sustained_overlay_stops_inputs_even_when_timer_is_still_visible(self):
        game = ParfaitRound()
        game.overlay_frames = 20
        with self.assertRaisesRegex(kitchen.ShiftInterrupted, '中央确认框'):
            game.play(third=True)
        self.assertEqual(game.keys, ['tab', '2'])
        self.assertLess(game.now, 3.)

    def test_brief_overlay_clears_and_service_resumes_on_the_existing_plate(self):
        game = ParfaitRound()
        game.overlay_frames = 2
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['tab', '2', '3', '4', 'space'])

    def test_partial_grill_fill_only_retries_the_remaining_slots(self):
        game = ParfaitRound(rejected='q')
        game.grill_empty = 3
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys[:4], ['q'] * 4)
        self.assertEqual(game.grill_empty, 0)

    def test_two_blocked_pickups_do_not_disable_cooking_for_the_round(self):
        game = ParfaitRound()
        game.plate = {'tab', '2'}
        game.blocked_pickups = 2
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.pickups, 3)
        self.assertEqual(game.keys, ['tab', '2', '3', '4', 'space'])

    def test_bin_retries_back_off_until_the_plate_changes(self):
        retries = kitchen._DiscardRetries()
        fish = (.27, .19, .05)
        scoop = (.02, .06, .21)
        for now in (0., 2., 10., 30.):
            self.assertTrue(retries.due(fish, now))
            retries.failed(fish, now)
            self.assertFalse(retries.due(fish, now + 1.5))
        self.assertFalse(retries.due(fish, 90))
        self.assertFalse(retries.due(scoop, 91))
        self.assertFalse(retries.due(fish, 91.2))
        self.assertFalse(retries.due(scoop, 92))
        self.assertTrue(retries.due(scoop, 92.6))
        retries.failed(scoop, 92.6)
        self.assertTrue(retries.due(scoop, 94.6))
