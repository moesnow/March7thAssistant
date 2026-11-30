import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from tools import kitchen, kitchen_fish


def automation(press, drag=None, *, pickup=None, move=None, release=None):
    """模拟 auto。核对窗口后的输入直接走输入后端（auto.input_handler），这里把它接回同一组记录函数。"""
    drag = drag or Mock()

    def mouse_drag(start_x, start_y, end_x, end_y, duration=.5, *_):
        return drag((start_x, start_y), (end_x, end_y), duration=duration)

    handler = Mock(press_key=press, mouse_drag=mouse_drag, mouse_down=pickup or Mock(),
                   mouse_move=move or Mock(), mouse_up=release or Mock())
    return Mock(press_key=press, drag_mouse=drag, _window_points=lambda *points: points,
                mouse_down=handler.mouse_down, mouse_move=handler.mouse_move, input_handler=handler)


class ParfaitRound:
    """一位顾客的一局。用模拟的游戏截图和键盘回执驱动正式经营入口。"""

    def __init__(
        self, *, missed=None, rejected=None, delayed=None, prepared=False, empty_tray=False,
        fruit_needed=1, hide_recipe_until_badge=False,
    ):
        self.now = 0.
        self.missed = missed
        self.rejected = rejected
        self.delayed = delayed
        self.empty_tray = empty_tray
        self.next_frame_delay = .12
        self.keys = []
        self.plate = {'tab', '2', '3', '4'} if prepared else set()
        self.fruit_needed = fruit_needed
        self.fruit = {key: fruit_needed if prepared else 0 for key in ('3', '4')}
        self.badge_at = 0.
        self.badge_delay = .22
        self.premature_drags = 0
        self.customers = (kitchen.Order(.48, .32),)
        self.hide_recipe_until_badge = hide_recipe_until_badge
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
        if '3' in self.plate and self.fruit['3'] >= self.fruit_needed:
            image.paste((190, 42, 34), (631, 621, 668, 641))
        if '4' in self.plate and self.fruit['4'] >= self.fruit_needed:
            image.paste((50, 94, 170), (674, 627, 690, 641))
        if 'space' in self.plate and self.now >= self.badge_at:
            image.paste((221, 208, 190), (670, 533, 696, 553))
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
            if key in self.fruit:
                self.fruit[key] = min(self.fruit_needed, self.fruit[key] + 1)
            if key == 'space' and min(self.fruit.values()) < self.fruit_needed:
                return True   # 游戏收到了空格，但配料不足时不允许放入标牌。
            if key == 'space' and key not in self.plate:
                self.badge_at = self.now + self.badge_delay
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
        if start == kitchen.PREP_PLATE:
            if 'space' not in self.plate or self.now < self.badge_at:
                self.premature_drags += 1
                return True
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

    def play(self, third, target=800):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = automation(self.press, self.drag, pickup=self.pickup, move=self.move, release=self.release)
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '制作完成', kitchen.TIMER_LABEL: '0:20'}
        original_finished_recipe = kitchen._finished_prep_recipe

        def finished_recipe(frame):
            if self.hide_recipe_until_badge and not kitchen._parfait_has_badge(kitchen._rgb(frame)):
                return None
            return original_finished_recipe(frame)

        def grill_states(rgb):
            return ('empty',) * self.grill_empty + ('cooking',) * (4 - self.grill_empty)

        with (patch.dict(sys.modules, modules), patch.object(kitchen_fish, 'grill_states', grill_states), patch.multiple(
            kitchen, capture_game=self.screenshot, time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
            _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(), _in_service=lambda rgb: True,
            _stock_ratios=lambda rgb: (1, 1, 1),
            _finished_prep_recipe=finished_recipe,
            _recognize_parfaits=lambda hsv: () if self.served or self.grill_empty else self.customers,
            _discard_target=lambda image: (.9, .82) if self.holding else None,
        )):
            return kitchen.run_shift(MagicMock(), single_order=True, second=bool(self.grill_empty), third=third,
                                     target=target)


class RefillObserved(Exception):
    pass


class PriorityObserved(Exception):
    pass


class FishRefillRound:
    """卖掉一条鲷鱼烧后，验证下一轮先补回空烤位。"""

    def __init__(self):
        self.now = 0.
        self.states = ['ready', 'cooking', 'cooking', 'cooking']
        self.served = False
        self.events = []

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += .12
        return 1, (Image.new('RGB', (1280, 720)), (0, 0), 1)

    def press(self, key, wait_time):
        self.events.append(('key', key))
        self.sleep(wait_time)
        if self.served and key == 'q':
            raise RefillObserved
        if key == 'q':
            for index, state in enumerate(self.states):
                if state == 'empty':
                    self.states[index] = 'cooking'
                    break
        return True

    def drag(self, start, end, **kwargs):
        self.events.append(('drag', start, end))
        if abs(start[1] - .611) < .02 and not self.served:
            self.served = True
            self.states[0] = 'empty'
        return True

    def play(self):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = automation(self.press, self.drag)
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '制作完成', kitchen.TIMER_LABEL: '0:20'}
        def fish_orders(image, hsv=None):
            return () if self.served else ((.694, .32),)

        with (
            patch.dict(sys.modules, modules),
            patch.object(kitchen_fish, 'grill_states', lambda rgb: tuple(self.states)),
            patch.object(kitchen_fish, 'fish_orders', fish_orders),
            patch.multiple(
                kitchen, capture_game=self.screenshot,
                time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
                _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(),
                _in_service=lambda rgb: True, _stock_ratios=lambda rgb: (1, 1, 1),
                _recognize_parfaits=lambda hsv: (), _recognize_tofu=lambda hsv: (),
                _counter_stock=lambda image, third, rgb=None: (),
                _pink_area=lambda rgb, box: .99,
            ),
        ):
            kitchen.run_shift(MagicMock(), single_order=False, second=True, third=True, target=1200)


class CounterDeliveryPriorityRound:
    """当前顾客缺货时，后面顾客桌上已有的成品也必须先送出去。"""

    def __init__(self):
        self.now = 0.
        self.counter_served = False
        self.events = []

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += .12
        return 1, (Image.new('RGB', (1280, 720)), (0, 0), 1)

    def press(self, key, wait_time):
        self.events.append(('key', key))
        self.sleep(wait_time)
        if not self.counter_served:
            raise PriorityObserved
        return True

    def drag(self, start, end, **kwargs):
        self.events.append(('drag', start, end))
        if abs(start[0] - .365) < .04:
            self.counter_served = True
            raise PriorityObserved
        return True

    def play(self):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = automation(self.press, self.drag)
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '长按搅拌', kitchen.TIMER_LABEL: '0:20'}
        counter = () if self.counter_served else (kitchen.Order(.365, .645, kitchen.PARFAIT),)
        with (
            patch.dict(sys.modules, modules),
            patch.multiple(
                kitchen, capture_game=self.screenshot,
                time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
                _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(),
                _in_service=lambda rgb: True, _stock_ratios=lambda rgb: (1, 1, 1),
                _recognize_parfaits=lambda hsv: (),
                _recognize_tofu=lambda hsv: (
                    (kitchen.Order(.481, .32, kitchen.TRIPLE_TOFU),)
                    + (() if self.counter_served else (kitchen.Order(.694, .32, kitchen.PARFAIT),))
                ),
                _counter_stock=lambda image, third, rgb=None: counter,
                _pink_area=lambda rgb, box: .99,
            ),
        ):
            kitchen.run_shift(MagicMock(), single_order=False, third=False, target=3300)


class TofuServed(Exception):
    pass


class MissedTofuBadgeRound:
    """豆豆豆最后一下空格被游戏漏收：未摆白巧牌的盘子拖不起来，要先补按空格再出餐。"""

    def __init__(self, missed=True, paused_drags=0):
        self.now = 0.
        self.badge = False
        self.missed = missed
        self.paused_drags = paused_drags
        self.space_presses = 0
        self.events = []

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += .12
        return 1, (Image.new('RGB', (1280, 720)), (0, 0), 1)

    def press(self, key, wait_time):
        self.events.append(('key', key))
        self.sleep(wait_time)
        if key == 'space':
            self.space_presses += 1
            self.badge = self.space_presses > 1 or not self.missed  # missed 时第一下空格没生效
        return True

    def drag(self, start, end, **kwargs):
        self.events.append(('drag', start))
        if self.paused_drags:
            self.paused_drags -= 1
            raise kitchen.StepPaused("暂停已恢复，重新确认画面后再拖拽")
        if start == kitchen.PREP_PLATE and self.badge:
            raise TofuServed
        return True

    def play(self):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = automation(self.press, self.drag)
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '长按搅拌', kitchen.TIMER_LABEL: '0:40'}
        with (
            patch.dict(sys.modules, modules),
            patch.multiple(
                kitchen, capture_game=self.screenshot,
                time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
                _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(),
                _in_service=lambda rgb: True, _stock_ratios=lambda rgb: (1, 1, 1),
                _recognize_parfaits=lambda hsv: (),
                _recognize_tofu=lambda hsv: (kitchen.Order(.481, .32, kitchen.TRIPLE_TOFU),),
                _counter_stock=lambda image, third, rgb=None: (),
                _tofu_plate_state=lambda image: (True, 3),
                _finished_prep_recipe=lambda image: kitchen.TRIPLE_TOFU,
                _pink_area=lambda rgb, box: 0.,
            ),
        ):
            kitchen.run_shift(MagicMock(), single_order=False, third=False, target=3300)


class OpeningReserveRound:
    """开局备货：左格已有芭菲、烤鱼还没熟时，应先去做中间格的芭菲，而不是原地等三鱼。"""

    def __init__(self):
        self.now = 0.
        self.first_key_at = None
        self.events = []

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += .12
        return 1, (Image.new('RGB', (1280, 720)), (0, 0), 1)

    def press(self, key, wait_time):
        self.events.append(('key', key))
        self.first_key_at = self.now
        raise PriorityObserved

    def play(self):
        window = Mock(GetForegroundWindow=lambda: 1, GetAncestor=lambda *args: 1)
        auto = automation(self.press)
        modules = {
            'win32gui': window, 'pyautogui': Mock(), 'module.automation': SimpleNamespace(auto=auto),
            'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
            'utils.pause': SimpleNamespace(pause_ctl=Mock(is_paused=lambda: False, stop_requested=False)),
        }
        labels = {kitchen.MIXER_LABEL: '制作完成', kitchen.TIMER_LABEL: '0:40'}
        tray = (kitchen.ICE_CREAM_TRAY, kitchen.ICE_CREAM_TRAY_BACK)
        with (
            patch.dict(sys.modules, modules),
            patch.object(kitchen_fish, 'grill_states', lambda rgb: ('cooking',) * 4),
            patch.object(kitchen_fish, 'fish_orders', lambda image, hsv=None: ()),
            patch.multiple(
                kitchen, capture_game=self.screenshot,
                time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
                _read_label=lambda image, box: labels.get(box, ''), _save_sample=Mock(),
                _in_service=lambda rgb: True, _stock_ratios=lambda rgb: (1, 1, 1),
                _recognize_parfaits=lambda hsv: (), _recognize_tofu=lambda hsv: (),
                _counter_stock=lambda image, third, rgb=None: (kitchen.Order(.365, .645, kitchen.PARFAIT),),
                _pink_area=lambda rgb, box: .99 if box in tray else 0.,
            ),
        ):
            kitchen.run_shift(MagicMock(), single_order=False, second=True, third=True, target=2400)


class KitchenProductionTests(unittest.TestCase):
    def test_opening_stock_fills_parfait_slots_while_fish_are_still_cooking(self):
        round_ = OpeningReserveRound()
        with self.assertRaises(PriorityObserved):
            round_.play()
        self.assertEqual(round_.events[0], ('key', 'tab'))
        # 以前要等 18 秒开局备货结束才会去做第二份芭菲。
        self.assertLess(round_.first_key_at, 2)

    def test_waiting_for_the_game_also_requires_the_action_point_to_be_clear(self):
        snapshot = (1, (Image.new('RGB', (1280, 720)), (0, 0), 1))
        window = SimpleNamespace(
            GetAncestor=lambda *_: 2,
            WindowFromPoint=lambda *_: 2,
        )
        with (
            patch.dict(sys.modules, {'win32gui': window}),
            patch.object(kitchen, 'capture_game', return_value=snapshot),
            patch.object(kitchen.time, 'sleep'),
        ):
            with self.assertRaises(kitchen.GameObscured) as raised:
                kitchen._wait_for_game(0, [(10, 20)])
        self.assertEqual(raised.exception.screen_point, (10, 20))

    def test_moved_window_stops_waiting_for_an_old_screen_point(self):
        # 等待遮挡消失期间用户把游戏窗口移开：旧坐标已不在游戏画面里，交回调用方按新画面换算，不再一直等。
        snapshot = (1, (Image.new('RGB', (1280, 720)), (400, 300, 1280, 720), 1))
        window = SimpleNamespace(GetAncestor=lambda *_: 2, WindowFromPoint=lambda *_: 2)
        with (
            patch.dict(sys.modules, {'win32gui': window}),
            patch.object(kitchen, 'capture_game', return_value=snapshot),
            patch.object(kitchen.time, 'sleep'),
        ):
            self.assertIs(kitchen._wait_for_game(0, [(10, 20)]), snapshot)

    def test_waiting_for_focus_honours_a_pause_without_spending_the_budget(self):
        # 游戏失焦等待恢复时用户点了暂停 100 秒（远超 3 秒等待）：要停在卡点上，恢复后游戏回来照常继续。
        clock = [0.0]
        state = {"paused": True}

        def checkpoint():
            if state["paused"]:
                clock[0] += 100
                state["paused"] = False

        pause = SimpleNamespace(is_paused=lambda: state["paused"], checkpoint=checkpoint)
        snapshot = (1, (Image.new('RGB', (1280, 720)), (0, 0, 1280, 720), 1))
        captures = iter([kitchen.GameNotForeground("失焦"), snapshot])

        def capture():
            item = next(captures)
            if isinstance(item, Exception):
                raise item
            return item

        with (
            patch.dict(sys.modules, {"utils.pause": SimpleNamespace(pause_ctl=pause)}),
            patch.object(kitchen, "capture_game", side_effect=capture),
            patch.object(kitchen.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(kitchen.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            self.assertIs(kitchen._wait_for_game(3), snapshot)

    def test_pause_while_sending_input_counts_toward_paused_time(self):
        # 营业中在按键卡点暂停 6 分钟：暂停时长要计入累计值，本局和外层时限据此扣除。
        from tools import kitchen_flow

        clock = [0.0]
        state = {"paused": True}

        def checkpoint():
            if state["paused"]:
                clock[0] += 360
                state["paused"] = False

        pause = SimpleNamespace(is_paused=lambda: state["paused"], checkpoint=checkpoint)
        handler = Mock(press_key=Mock(return_value=True))
        before = kitchen_flow.paused_seconds()
        with (
            patch.dict(sys.modules, {"utils.pause": SimpleNamespace(pause_ctl=pause),
                                     "module.automation": SimpleNamespace(auto=Mock(input_handler=handler))}),
            patch.object(kitchen_flow.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            kitchen._send_checked(lambda: None, "press_key", "e", wait_time=.05)
        self.assertEqual(kitchen_flow.paused_seconds() - before, 360)
        handler.press_key.assert_called_once_with("e", wait_time=.05)

    def test_early_parfait_waits_for_all_four_fruit_keys(self):
        game = ParfaitRound()
        self.assertTrue(game.play(third=False))
        self.assertEqual(game.keys, ['tab', '2', '3', '3', '4', '4', 'space'])

    def test_inaugural_recipe_fills_both_front_rows_before_badge_and_delivery(self):
        game = ParfaitRound(fruit_needed=3)
        self.assertTrue(game.play(third=False, target=400))
        self.assertEqual(game.keys, ['tab', '2', '3', '3', '3', '4', '4', '4', 'space'])
        self.assertEqual(game.premature_drags, 0)

    def test_full_fruit_still_presses_space_when_the_unbadged_plate_is_not_recognized_as_a_recipe(self):
        game = ParfaitRound(fruit_needed=3, hide_recipe_until_badge=True)
        self.assertTrue(game.play(third=False, target=400))
        self.assertEqual(game.keys, ['tab', '2', '3', '3', '3', '4', '4', '4', 'space'])
        self.assertEqual(game.premature_drags, 0)

    def test_inaugural_lost_portion_only_replenishes_the_unfinished_side(self):
        game = ParfaitRound(fruit_needed=3, missed='3')
        self.assertTrue(game.play(third=False, target=400))
        self.assertEqual(game.keys[-2:], ['3', 'space'])
        self.assertEqual(game.keys.count('4'), 3)
        self.assertEqual(game.premature_drags, 0)

    def test_recovered_mixed_fruit_plate_finishes_missing_fruit_then_the_badge(self):
        game = ParfaitRound(fruit_needed=3, prepared=True)
        game.fruit['3'] = 2
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['3', 'space'])
        self.assertEqual(game.premature_drags, 0)

    def test_recovered_plate_with_one_fruit_keeps_its_scoop_and_completes_the_other_side(self):
        game = ParfaitRound(prepared=True, fruit_needed=3)
        game.fruit['4'] = 0
        game.plate.remove('4')
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['4', '4', '4', 'space'])
        self.assertEqual(game.premature_drags, 0)

    def test_only_retry_space_when_fruit_is_full_but_the_badge_is_missing(self):
        game = ParfaitRound(missed='space')
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, ['tab', '2', '3', '4', 'space', 'space'])
        self.assertEqual(game.premature_drags, 0)

    def test_recovered_badged_plate_can_go_straight_to_the_guest(self):
        game = ParfaitRound(prepared=True)
        game.plate.add('space')
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.keys, [])
        self.assertEqual(game.premature_drags, 0)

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

    def test_each_sold_fish_refills_its_empty_grill_slot_before_starting_new_work(self):
        game = FishRefillRound()
        with self.assertRaises(RefillObserved):
            game.play()
        served = next(i for i, event in enumerate(game.events) if event[0] == 'drag')
        refilled = next(i for i, event in enumerate(game.events) if i > served and event == ('key', 'q'))
        self.assertGreater(refilled, served)

    def test_counter_meal_for_a_later_customer_is_served_before_starting_the_focused_recipe(self):
        game = CounterDeliveryPriorityRound()
        with self.assertRaises(PriorityObserved):
            game.play()
        self.assertTrue(game.counter_served)
        self.assertEqual(game.events[0][0], 'drag')
        self.assertFalse(any(event[0] == 'key' for event in game.events))

    def test_unbadged_combo_gets_one_more_space_before_counting_a_failed_delivery(self):
        game = MissedTofuBadgeRound()
        with self.assertRaises(TofuServed):
            game.play()
        self.assertEqual(game.space_presses, 2)
        first_space, second_space = [i for i, event in enumerate(game.events) if event == ('key', 'space')]
        # 第一次交付失败后补按空格，然后再次交付成功。
        self.assertTrue(any(event[0] == 'drag' for event in game.events[first_space:second_space]))
        self.assertEqual(game.events[-1], ('drag', kitchen.PREP_PLATE))

    def test_paused_delivery_is_neither_a_failure_nor_a_reason_to_refinish(self):
        # 交付拖拽被暂停打断：恢复后直接再送，不补按空格、不计交付失败。
        game = MissedTofuBadgeRound(missed=False, paused_drags=2)
        with self.assertRaises(TofuServed):
            game.play()
        self.assertEqual(game.space_presses, 1)
        self.assertEqual([event for event in game.events if event[0] == 'drag'], [('drag', kitchen.PREP_PLATE)] * 3)

    def test_two_blocked_pickups_do_not_disable_cooking_for_the_round(self):
        game = ParfaitRound()
        # 已摆白巧牌的单球拖得动，也补不成芭菲，只能丢弃。
        game.plate = {'tab', '2', 'space'}
        game.blocked_pickups = 2
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.pickups, 3)
        self.assertEqual(game.keys, ['tab', '2', '3', '4', 'space'])

    def test_lone_scoop_left_by_an_abandoned_combo_becomes_a_parfait(self):
        # 组合餐放弃后制作区只剩一球冰淇淋：补水果和白巧牌做成芭菲出餐，不再干等清理。
        game = ParfaitRound()
        game.plate = {'tab', '2'}
        self.assertTrue(game.play(third=True))
        self.assertEqual(game.pickups, 0)
        self.assertEqual(game.keys, ['3', '4', 'space'])
        self.assertTrue(game.served)

    def test_an_unchanged_plate_stops_after_three_drags_across_two_customers(self):
        game = ParfaitRound()
        game.customers = (kitchen.Order(.27, .32), kitchen.Order(.48, .32))
        game.drag = Mock(return_value=True)  # 输入已送达，顾客没有收下，原盘也没有变化。
        with self.assertRaisesRegex(RuntimeError, '营业调试已达到时限'):
            game.play(third=False)
        self.assertEqual(game.drag.call_count, 3)
        self.assertTrue(all(c.args[0] == kitchen.PREP_PLATE for c in game.drag.call_args_list))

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


class StaleCounterPlateTests(unittest.TestCase):
    plan = kitchen._counter_plan(True)

    def plates(self, *recipes):
        return tuple(kitchen.Order(x, .645, recipe) for (x, _), recipe in zip(kitchen.COUNTER_DROPS, recipes) if recipe)

    def test_unrecognized_plate_is_discarded_when_the_full_counter_blocks_new_food(self):
        # 实机 4-1：刃在左格留下认不出的组合，三格占满后卡住。
        stored = self.plates(kitchen.UNKNOWN_PLATE, kitchen.PARFAIT, kitchen.PARFAIT)
        seen = {0: (kitchen.UNKNOWN_PLATE, 0.)}
        plate = kitchen._stale_counter_plate(stored, (), self.plan, seen, 5., needs_space=True)
        self.assertEqual(plate.recipe, kitchen.UNKNOWN_PLATE)
        # 刚认不出不到 4 秒（例如狂热滤镜一闪）时不丢。
        self.assertIsNone(kitchen._stale_counter_plate(stored, (), self.plan, seen, 3., needs_space=True))
        # 桌板没满、或者没有东西要放时也不丢。
        self.assertIsNone(kitchen._stale_counter_plate(stored[:2], (), self.plan, seen, 5., needs_space=True))
        self.assertIsNone(kitchen._stale_counter_plate(stored, (), self.plan, seen, 5., needs_space=False))

    def test_leftover_plate_nobody_ordered_is_cleared_after_fifteen_seconds(self):
        stored = self.plates(kitchen.TRIPLE_SCOOP, None, None)
        seen = {0: (kitchen.TRIPLE_SCOOP, 0.)}
        self.assertIsNone(kitchen._stale_counter_plate(stored, (), self.plan, seen, 10., needs_space=False))
        self.assertEqual(
            kitchen._stale_counter_plate(stored, (), self.plan, seen, 16., needs_space=False).recipe,
            kitchen.TRIPLE_SCOOP,
        )
        # 有顾客正在点这道菜时保留。
        order = (kitchen.Order(.48, .32, kitchen.TRIPLE_SCOOP),)
        self.assertIsNone(kitchen._stale_counter_plate(stored, order, self.plan, seen, 16., needs_space=False))

    def test_planned_reserve_is_never_cleared(self):
        stored = self.plates(kitchen.PARFAIT, None, kitchen.TRIPLE_FISH)
        seen = {0: (kitchen.PARFAIT, 0.), 2: (kitchen.TRIPLE_FISH, 0.)}
        self.assertIsNone(kitchen._stale_counter_plate(stored, (), self.plan, seen, 60., needs_space=True))


class TimeStopServiceTests(unittest.TestCase):
    def test_frozen_ice_blue_timer_after_feeding_the_cat_is_still_service(self):
        # 实机：喂猫猫触发时停，计时器变成冰蓝底板。以前被当成营业中断，反复重进营业后报错退出。
        image = Image.new('RGB', (1280, 720))
        image.paste((150, 225, 245), (601, 34, 705, 64))
        self.assertTrue(kitchen._in_service(kitchen._rgb(image)))
        self.assertFalse(kitchen._in_service(kitchen._rgb(Image.new('RGB', (1280, 720), (230, 230, 230)))))


class FishIntroTests(unittest.TestCase):
    def finish(self, accepted):
        # 第二话鲷鱼烧教学：熟鱼拖给顾客后，只有烤位变化或提示翻页才算出餐成功。
        clock = [0.0]
        frame = (1, (Image.new("RGB", (1280, 720)), (0, 0, 1280, 720), 1))
        grill = iter([("ready", "empty", "empty", "empty")] + [
            ("empty" if accepted else "ready", "empty", "empty", "empty")
        ] * 20)
        modules = {
            "win32gui": Mock(GetForegroundWindow=lambda: 1),
            "module.automation": SimpleNamespace(auto=Mock(_window_points=lambda *points: points)),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(kitchen, "_send_checked", return_value=True),
            patch.object(kitchen, "capture_game", return_value=frame),
            patch.object(kitchen, "inspect_frame", return_value=SimpleNamespace(serving=False)),
            patch.object(kitchen, "_read_label", side_effect=lambda image, box: "趁热尝尝" if box == (.40, .52, .64, .61) else ""),
            patch.object(kitchen_fish, "grill_states", side_effect=lambda image: next(grill)),
            patch.object(kitchen.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(kitchen.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            kitchen.finish_fish_intro(frame)

    def test_pause_while_filling_the_grill_does_not_time_out_the_fish_intro(self):
        # 首次填烤盘的按键卡点暂停 20 秒（超过教学 15 秒时限）：恢复后接着出餐，不能报教学超时。
        from tools import kitchen_flow

        clock = [0.0]
        frame = (1, (Image.new("RGB", (1280, 720)), (0, 0, 1280, 720), 1))
        grill = iter([("empty",) * 4, ("ready", "empty", "empty", "empty"), ("empty",) * 4])

        def send(verify, name, *args, **kwargs):
            if name == "press_key":
                clock[0] += 20
                kitchen_flow._paused_total += 20
            return True

        labels = {(.32, .60, .55, .68): "烤盘", (.40, .52, .64, .61): "趁热尝尝"}
        modules = {
            "win32gui": Mock(GetForegroundWindow=lambda: 1),
            "module.automation": SimpleNamespace(auto=Mock(_window_points=lambda *points: points)),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(kitchen, "_send_checked", side_effect=send),
            patch.object(kitchen, "capture_game", return_value=frame),
            patch.object(kitchen, "inspect_frame", return_value=SimpleNamespace(serving=False)),
            patch.object(kitchen, "_read_label", side_effect=lambda image, box: labels.get(box, "")),
            patch.object(kitchen_fish, "grill_states", side_effect=lambda image: next(grill)),
            patch.object(kitchen.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(kitchen.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            kitchen.finish_fish_intro(frame)

    def test_unsent_fish_intro_drag_is_retried_by_the_flow(self):
        # 后台操作时拖拽投递被干扰而未完成：交回流程有限重试，不能直接结束整个任务。
        from tools.kitchen_flow import _PageActionUnconfirmed

        frame = (1, (Image.new("RGB", (1280, 720)), (0, 0, 1280, 720), 1))
        modules = {
            "win32gui": Mock(GetForegroundWindow=lambda: 1),
            "module.automation": SimpleNamespace(auto=Mock(_window_points=lambda *points: points)),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(kitchen, "_send_checked", return_value=False),
            patch.object(kitchen, "capture_game", return_value=frame),
            patch.object(kitchen, "inspect_frame", return_value=SimpleNamespace(serving=False)),
            patch.object(kitchen, "_read_label", side_effect=lambda image, box: "趁热尝尝" if box == (.40, .52, .64, .61) else ""),
            patch.object(kitchen_fish, "grill_states", return_value=("ready", "empty", "empty", "empty")),
            patch.object(kitchen.time, "sleep"),
        ):
            with self.assertRaises(_PageActionUnconfirmed):
                kitchen.finish_fish_intro(frame)

    def test_fish_intro_returns_after_the_game_takes_the_fish(self):
        self.finish(accepted=True)

    def test_fish_intro_is_not_marked_done_when_the_drag_is_not_accepted(self):
        from tools.kitchen_flow import _PageActionUnconfirmed

        with self.assertRaises(_PageActionUnconfirmed):
            self.finish(accepted=False)


class OrderIconTests(unittest.TestCase):
    @staticmethod
    def icon(background=(250, 250, 250), above=True):
        import cv2
        import numpy as np
        from PIL import ImageDraw

        image = Image.new("RGB", (200, 200), background)
        draw = ImageDraw.Draw(image)
        if above:
            draw.rectangle((60, 66, 130, 80), fill=(250, 150, 40))  # 上一行鲷鱼烧或油豆腐的橙色
        draw.ellipse((78, 88, 112, 134), fill=(240, 192, 174))      # 竖高的三球冰淇淋
        draw.rectangle((65, 132, 125, 146), fill=(70, 110, 220))     # 蓝色盘子
        return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2HSV)

    def test_triple_scoop_under_an_orange_row_is_still_recognized(self):
        # 以前上一行的橙色混进取样区，球球球被当成「未确认组合」，这类订单永远不会被制作。
        for above in (True, False):
            with self.subTest(above=above):
                orders = kitchen._stacked_plates(self.icon(above=above), (0, 0), order_icon=True)
                self.assertEqual([order.recipe for order in orders], [kitchen.TRIPLE_SCOOP])

    def test_cell_flashing_mint_after_delivery_is_not_an_order(self):
        orders = kitchen._stacked_plates(self.icon(background=(200, 240, 215)), (0, 0), order_icon=True)
        self.assertEqual(orders, ())
