import unittest
from itertools import repeat
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

from PIL import Image

from tools import kitchen, kitchen_flow


class KitchenStoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path("test-kitchen-story")
        self.elapsed = 0.0
        self.enterContext(patch("utils.admin.is_user_admin", return_value=True))
        self.enterContext(patch.object(Path, "mkdir"))
        self.enterContext(patch.object(Path, "open", mock_open()))
        self.enterContext(patch.object(kitchen.time, "monotonic", side_effect=lambda: self.elapsed))
        self.enterContext(patch.object(kitchen.time, "sleep", side_effect=self.advance))
        self.click = self.enterContext(patch.object(kitchen_flow, "_click"))
        self.save = self.enterContext(patch.object(kitchen, "_save_sample"))
        self.confirm = self.enterContext(patch.object(kitchen, "_story_skip_confirm", return_value=False))
        self.skip = self.enterContext(patch.object(kitchen, "_story_skip_point", return_value=None))
        self.popup = self.enterContext(patch.object(kitchen, "_is_progress_popup", return_value=False))
        self.dialog = self.enterContext(patch.object(kitchen_flow, "_has_dialog_controls", return_value=False))
        self.page = self.enterContext(patch.object(kitchen_flow, "_current_page", return_value=kitchen_flow.KitchenPage("未识别画面")))
        self.enterContext(patch.object(kitchen, "_read_label", return_value=""))

    def advance(self, seconds):
        self.elapsed += seconds

    def run_story(self, frames, **kwargs):
        frames = ((1, (frame, None, None)) for frame in frames)
        with patch.object(kitchen, "capture_game", side_effect=frames):
            return kitchen.advance_story(self.directory, **kwargs)

    def test_next_stage_after_two_skips_and_loading(self):
        first, first_confirm, loading, second, second_confirm, tutorial = (object() for _ in range(6))
        self.confirm.side_effect = lambda frame: frame in (first_confirm, second_confirm)
        targets = {first: (.760, .054), second: (.770, .052)}
        self.skip.side_effect = targets.get
        self.page.side_effect = lambda frame: kitchen_flow.KitchenPage("友人来访" if frame is tutorial else "未识别画面")
        self.assertFalse(self.run_story((first, first_confirm, loading, second, second_confirm, tutorial)))
        self.assertEqual([(call.args[0][1][0], call.args[1]) for call in self.click.call_args_list], [
            (first, targets[first]), (first_confirm, (.611, .622)),
            (second, targets[second]), (second_confirm, (.611, .622)),
        ])
        self.assertLess(self.elapsed, 2)

    def test_won_final_shift_only_finishes_at_the_verified_epilogue(self):
        world = object()
        with patch.object(kitchen, "_is_kitchen_epilogue", return_value=True) as epilogue:
            self.assertTrue(self.run_story([world], final_shift_cleared=True))
        epilogue.assert_called_once_with(world)
        self.click.assert_not_called()

    def test_window_loss_before_the_epilogue_waits_and_still_verifies_it(self):
        # 跳过终局剧情后短暂窗口不可用，在「和幻太子聊聊」的大世界尾声恢复：留在剧情流程里等窗口和截图恢复后核对尾声，
        # 不能交回流程（大世界不会再被识别成剧情）。
        world = object()
        frames = iter([kitchen.GameUnavailable("窗口不可用"), (1, (world, None, None))])

        def capture():
            item = next(frames)
            if isinstance(item, Exception):
                raise item
            return item

        recover = Mock()
        with (
            patch.object(kitchen, "capture_game", side_effect=capture),
            patch.object(kitchen, "_is_kitchen_epilogue", return_value=True),
        ):
            self.assertTrue(kitchen.advance_story(self.directory, final_shift_cleared=True, recover=recover))
        recover.assert_called_once()

    def test_pause_during_a_story_click_stays_in_the_story(self):
        # 剧情点击被暂停打断：恢复后留在剧情流程里继续，随后到达尾声仍能核对。
        dialog, world = object(), object()
        self.dialog.side_effect = lambda frame: frame is dialog
        self.click.side_effect = [kitchen_flow._PausedAction("暂停已恢复")]
        with (
            patch.object(kitchen, "_story_choice_or_continue", return_value=("continue", (.5, .9))),
            patch.object(kitchen, "_story_subtitles", return_value=None),
            patch.object(kitchen, "_is_kitchen_epilogue", side_effect=lambda frame: frame is world),
        ):
            self.assertTrue(self.run_story([dialog, world], final_shift_cleared=True))

    def test_undelivered_story_click_stays_in_the_story(self):
        # 剧情点击没送达：留在剧情流程里重试，随后到达尾声仍能核对。
        dialog, world = object(), object()
        self.dialog.side_effect = lambda frame: frame is dialog
        self.click.side_effect = [kitchen_flow._PageActionUnconfirmed("点击未发送")]
        with (
            patch.object(kitchen, "_story_choice_or_continue", return_value=("continue", (.5, .9))),
            patch.object(kitchen, "_story_subtitles", return_value=None),
            patch.object(kitchen, "_is_kitchen_epilogue", side_effect=lambda frame: frame is world),
        ):
            self.assertTrue(self.run_story([dialog, world], final_shift_cleared=True))

    def test_three_ignored_skip_clicks_leave_diagnostics(self):
        self.skip.return_value = (.762, .055)
        with self.assertRaisesRegex(RuntimeError, "已尝试三次"):
            self.run_story(repeat(object()))
        self.assertEqual(self.click.call_count, 3)
        self.assertEqual(self.save.call_args.args[1].name, "stalled-story.jpg")

    def test_unresponsive_skip_yields_to_a_visible_choice(self):
        dialog, tutorial = (Image.new("RGB", (64, 36)) for _ in range(2))
        target = (.756, .055)
        self.skip.side_effect = lambda image: target if image is dialog else None
        self.dialog.side_effect = lambda image: image is dialog
        self.page.return_value = kitchen_flow.KitchenPage("营业中", "run-shift")
        option = (.70, .55)

        def frames():
            while not any(call.args[1] == option for call in self.click.call_args_list):
                yield dialog
            yield tutorial

        with patch.object(kitchen, "_story_choice_or_continue", return_value=("choose-option", option)):
            self.assertFalse(self.run_story(frames()))
        self.assertEqual([call.args[1] for call in self.click.call_args_list], [target, target, option])

    def test_an_unchanged_choice_does_not_restart_an_unresponsive_skip(self):
        frame = Image.new("RGB", (64, 36))
        target, option = (.756, .055), (.70, .55)
        self.skip.return_value = target
        self.dialog.return_value = True
        with (
            patch.object(kitchen, "_story_choice_or_continue", return_value=("choose-option", option)),
            self.assertRaisesRegex(RuntimeError, "已尝试三次"),
        ):
            self.run_story(repeat(frame))
        self.assertEqual([call.args[1] for call in self.click.call_args_list], [target, target, option, option, option])

    def test_matching_option_then_continue_on_frames_without_skip(self):
        # 同一帧既有选项又有下一句箭头时，先选对话分支。
        base = Path(kitchen.__file__).resolve().parents[1] / "assets/images/share/plot"
        both, arrow = (Image.new("RGB", (1920, 1080)) for _ in range(2))
        with Image.open(base / "continue.png") as icon:
            both.paste(icon.convert("RGB"), (946, 1004))
            arrow.paste(icon.convert("RGB"), (946, 1004))
        with Image.open(base / "select.png") as icon:
            both.paste(icon.convert("RGB"), (1301, 670))
        tutorial = Image.new("RGB", (1920, 1080))
        self.dialog.side_effect = lambda image: image is both or image is arrow
        self.page.return_value = kitchen_flow.KitchenPage("营业中", "run-shift")
        self.assertFalse(self.run_story((both, arrow, tutorial)))
        first, second = [call.args[1] for call in self.click.call_args_list]
        self.assertAlmostEqual(first[0] * 1920, 1319.5, delta=1)
        self.assertAlmostEqual(first[1] * 1080, 686.5, delta=1)
        self.assertAlmostEqual(second[0] * 1920, 958, delta=1)
        self.assertAlmostEqual(second[1] * 1080, 1010, delta=1)

    def test_slow_loading_after_skip_waits_beyond_old_limit(self):
        # 跳过剧情后低速磁盘加载场景超过 1 分钟（超过原 25 秒上限），加载完仍正常交回流程。
        first, confirm, loading = object(), object(), object()
        self.skip.side_effect = lambda frame: (.760, .054) if frame is first else None
        self.confirm.side_effect = lambda frame: frame is confirm
        home = kitchen_flow.KitchenPage("活动主页", "open-briefing")
        unknown = kitchen_flow.KitchenPage("未识别画面")
        self.page.side_effect = lambda _: home if self.elapsed >= 90 else unknown

        def frames():
            yield first
            yield confirm
            while True:
                yield loading

        self.assertFalse(self.run_story(frames()))
        self.assertGreaterEqual(self.elapsed, 90)
        self.assertEqual(self.save.call_args.args[1].name, "after-story.jpg")

    def test_stalled_transition_after_skip_still_times_out(self):
        first, confirm, loading = object(), object(), object()
        self.skip.side_effect = lambda frame: (.760, .054) if frame is first else None
        self.confirm.side_effect = lambda frame: frame is confirm

        def frames():
            yield first
            yield confirm
            while True:
                yield loading

        with self.assertRaisesRegex(RuntimeError, "剧情转场后仍未识别到活动或教学页面"):
            self.run_story(frames())
        self.assertGreaterEqual(self.elapsed, kitchen.STORY_TRANSITION_SECONDS)
        self.assertEqual(self.save.call_args.args[1].name, "unknown-after-story.jpg")


class KitchenSkipPromptTests(unittest.TestCase):
    def test_visible_dialog_controls_do_not_trigger_confirmation_ocr(self):
        image = Image.new("RGB", (1920, 1080))
        controls = Path(kitchen.__file__).resolve().parents[1] / "assets/images/share/plot/continue.png"
        with Image.open(controls) as icon:
            image.paste(icon.convert("RGB"), (946, 1004))
        with patch.object(kitchen, "_read_label") as read:
            self.assertFalse(kitchen._story_skip_confirm(image))
            read.assert_not_called()

    def test_native_confirm_button_requires_the_skip_question(self):
        image = Image.new("RGB", (1920, 1080))
        button = Path(kitchen.__file__).resolve().parents[1] / "assets/images/zh_CN/base/confirm.png"
        with Image.open(button) as icon:
            image.paste(icon.convert("RGB"), (1123, 656))
        for text, expected in (("是否跳过当前段落对话？", True), ("是否提前解锁？", False)):
            with self.subTest(text=text), patch.object(kitchen, "_read_label", return_value=text) as read:
                self.assertEqual(kitchen._story_skip_confirm(image), expected)
                read.assert_called_once()
