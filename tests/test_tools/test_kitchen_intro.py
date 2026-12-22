import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from tools import kitchen_flow, kitchen_intro as intro


def snapshot(image, hwnd=7):
    return hwnd, (image, None, None)


class KitchenIntroTests(unittest.TestCase):
    def test_hud_labels_do_not_turn_into_instructions(self):
        # 台面上常驻的文字即使被 OCR 正确读出，也不能与气泡文本拼成实际指令。
        pixels = np.full((40, 120, 3), (40, 40, 40), dtype=np.uint8)
        pixels[2:11, 8:110:4] = (230, 230, 230)
        pixels[21:28, 5:110:4] = (87, 211, 207)
        rows = [([(4, 1), (114, 1), (114, 12), (4, 12)], ("长按搅拌冰淇淋机", .99)),
                ([(4, 18), (114, 18), (114, 32), (4, 32)], ("点击加入草莓。", .97))]
        ocr = SimpleNamespace(recognize_multi_lines=lambda image: rows)
        image = Image.fromarray(pixels)
        with patch.dict(sys.modules, {"module.ocr": SimpleNamespace(ocr=ocr)}), patch.object(intro, "_read_label", return_value="友人来访"):
            self.assertEqual(intro.identify_intro_step(image), "add-strawberry")
        with patch.object(intro, "_read_label", return_value="02:10"), patch.object(intro, "_prompt_text") as prompt:
            self.assertIsNone(intro.identify_intro_step(image))
            prompt.assert_not_called()

    def test_wait_instruction_also_requires_ready_machine(self):
        frame = object()
        with patch.object(intro, "_prompt_text", return_value="这个需要等一段时间，你可以做些别的工作。"):
            for label, expected in (("长按搅拌", None), ("制作完成", "collect-mixer")):
                with self.subTest(label), patch.object(intro, "_read_label", side_effect=["友人来访", label]):
                    self.assertEqual(intro.identify_intro_step(frame), expected)

    def test_unnamed_extra_portion_uses_only_the_highlighted_basket(self):
        with patch.object(intro, "_read_label", return_value="友人来访"), patch.object(intro, "_prompt_text", return_value="嗯，再加1份吧！"):
            for lefts, expected in (([], None), ([880], "extra-strawberry"), ([1090], "extra-blueberry"), ([880, 1090], None)):
                image = np.zeros((720, 1280, 3), dtype=np.uint8)
                for left in lefts:
                    image[483:487, left:left + 155] = (91, 237, 230)
                with self.subTest(lefts):
                    self.assertEqual(intro.identify_intro_step(Image.fromarray(image)), expected)

    def test_prompt_changes_before_dispatch(self):
        with (patch.object(intro, "capture_game", return_value=snapshot("下一步")),
              patch.object(intro, "identify_intro_step", return_value="take-plate"),
              patch.object(kitchen_flow, "_click") as click,
              self.assertRaises(kitchen_flow._PageActionUnconfirmed)):
            intro.run_intro_step(snapshot("上一帧"), "transfer-to-tray")
        click.assert_not_called()

    def test_partial_refill_stops_at_next_prompt_or_unchanged_stock(self):
        for changed_prompt, count in ((False, 1), (True, 2)):
            with self.subTest(changed_prompt):
                # 26至32帧补满后直接转入下一种食材，不应继续往旧篮子按键。
                stock = {"半满": (.3, .0, .0), "更多": (.52 if changed_prompt else .3, .0, .0)}
                with (patch.object(intro, "capture_game", side_effect=[snapshot("更多"), snapshot("满")]),
                      patch.object(intro, "_stock_ratios", side_effect=stock.get),
                      patch.object(intro, "identify_intro_step", side_effect=lambda frame: "refill-blueberry" if frame == "满" else "refill-strawberry"),
                      patch.object(intro.time, "sleep"), patch.object(intro, "_press") as press):
                    intro._refill_fruit(snapshot("半满"), "refill-strawberry")
                self.assertEqual([call.args for call in press.call_args_list], [(7, "3")] * count)

    def test_pause_while_mixing_releases_the_key_then_waits_and_reidentifies(self):
        # 暂停时先松开 1，再在卡点等到恢复，然后要求流程重新识别；不能当成已执行一次而消耗重试次数。
        clock = [0.0]
        keys = Mock()
        state = {"resumed": False, "released_before_wait": None}

        def is_paused():
            return clock[0] >= .15 and not state["resumed"]

        def checkpoint():
            if is_paused():
                state["released_before_wait"] = keys.press_key_up.called
                state["resumed"] = True

        pause = SimpleNamespace(check_stop=lambda: None, is_paused=is_paused, checkpoint=checkpoint)
        with (patch.dict(sys.modules, {"module.automation": SimpleNamespace(auto=Mock(input_handler=keys)),
                                       "utils.pause": SimpleNamespace(pause_ctl=pause)}),
              patch.object(intro.time, "monotonic", side_effect=lambda: clock[0]),
              patch.object(intro.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
              patch.object(intro, "capture_game", return_value=snapshot("完成")),
              patch.object(intro, "_read_label", return_value="友人来访")):
            with self.assertRaises(kitchen_flow._PausedAction):
                intro._hold_mixer(7)
        keys.press_key_down.assert_called_once_with("1")
        keys.press_key_up.assert_called_once_with("1")
        self.assertTrue(state["released_before_wait"])

    def test_mixer_uses_the_input_backend_and_releases_on_window_change_or_completion(self):
        for window_changed in (False, True):
            with self.subTest(window_changed):
                clock = [0.0]
                keys = Mock()
                pause = SimpleNamespace(check_stop=lambda: None, is_paused=lambda: False, checkpoint=lambda: None)
                with (patch.dict(sys.modules, {"module.automation": SimpleNamespace(auto=Mock(input_handler=keys)),
                                               "utils.pause": SimpleNamespace(pause_ctl=pause)}),
                      patch.object(intro.time, "monotonic", side_effect=lambda: clock[0]),
                      patch.object(intro.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
                      patch.object(intro, "capture_game", return_value=snapshot("完成", 3 if window_changed else 7)),
                      patch.object(intro, "_read_label", return_value="制作完成")):
                    if window_changed:
                        with self.assertRaises(intro.GameUnavailable):
                            intro._hold_mixer(7)
                    else:
                        intro._hold_mixer(7)
                keys.press_key_down.assert_called_once_with("1")
                keys.press_key_up.assert_called_once_with("1")
                self.assertLess(clock[0], 1)
