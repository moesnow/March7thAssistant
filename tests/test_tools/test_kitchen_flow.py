import unittest
from itertools import cycle, repeat
from pathlib import Path
from unittest.mock import mock_open, patch

from PIL import Image, ImageDraw

from tools import kitchen_flow


class _StartedShift(Exception):
    pass


class KitchenFlowTests(unittest.TestCase):
    def test_start_without_reading_score_goal(self):
        pages = [
            kitchen_flow.KitchenPage("今日经营目标", "begin-shift"),
            kitchen_flow.KitchenPage("营业中", "run-shift"),
        ]
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=pages),
            patch.object(kitchen_flow, "_click") as click,
            patch.object(kitchen_flow.time, "sleep"),
            patch.object(kitchen_flow, "run_shift", side_effect=_StartedShift) as shift,
        ):
            with self.assertRaises(_StartedShift):
                kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertEqual(click.call_args.args[1], kitchen_flow.PAGE_CLICKS["begin-shift"])
        self.assertIsNone(shift.call_args.kwargs["target"])
        self.assertTrue(shift.call_args.kwargs["detect_stations"])

    def test_zero_score_without_ocr_separator(self):
        labels = {
            kitchen_flow.LIVE_SCORE: "014200",
            kitchen_flow.LIVE_SCORE_WIDE: "04200%",
            kitchen_flow.LIVE_GOAL: "4200",
        }
        with (
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).target, 4200)

    def test_live_goal_is_rechecked_when_ocr_adds_a_digit(self):
        labels = {kitchen_flow.LIVE_SCORE: "0/51002", kitchen_flow.LIVE_GOAL: "5100"}
        with (
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).target, 5100)

    def test_pause_prompt_takes_precedence_over_the_timer(self):
        with (
            patch.object(kitchen_flow, "_read_label", return_value=""),
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=True),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).action, "resume-after-exit-prompt")

    def test_recognizes_the_heat_tutorial_prompt(self):
        labels = {
            kitchen_flow.FRIEND_INTRO_TITLE: "友人来访",
            kitchen_flow.HEAT_INTRO_RULE: "入「火爆」状态。",
        }
        with (
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "_recipe_guide_page", return_value=None),
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).action, "heat-intro")

    def test_reacquires_the_game_using_the_configured_wait(self):
        snapshot = (1, (object(), None, None))
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 4200)
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", side_effect=kitchen_flow.GameNotForeground),
            patch.object(kitchen_flow, "_wait_for_game", return_value=snapshot) as wait,
            patch.object(kitchen_flow, "_current_page", return_value=live),
            patch.object(kitchen_flow, "run_shift", side_effect=_StartedShift),
        ):
            with self.assertRaises(_StartedShift):
                kitchen_flow.run_flow(Path("test-kitchen-flow"), wait_for_game=60)
        wait.assert_called_once_with(60, required_points=())

    def test_persistent_foreground_loss_stops_with_a_clear_error(self):
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", side_effect=kitchen_flow.GameNotForeground("失焦")),
            patch.object(kitchen_flow, "_wait_for_game", side_effect=kitchen_flow.GameNotForeground("仍失焦")),
            patch.object(kitchen_flow.time, "sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "连续 3 秒失焦或被其他窗口遮挡"):
                kitchen_flow.run_flow(Path("test-kitchen-flow"), wait_for_game=3)

    def test_final_shift_can_finish_after_the_epilogue_returns_to_the_world(self):
        pages = [
            kitchen_flow.KitchenPage("营业中", "run-shift", 18888),
            kitchen_flow.KitchenPage("经营成功", "result-success"),
            kitchen_flow.KitchenPage("剧情对话", "story"),
        ]
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=pages),
            patch.object(kitchen_flow, "_click"),
            patch.object(kitchen_flow.time, "sleep"),
            patch.object(kitchen_flow, "run_shift", return_value=True),
            patch.object(kitchen_flow, "advance_story", return_value=True) as story,
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])

    def test_theme_store_starts_once_until_a_record_is_confirmed(self):
        empty, settled = object(), object()
        labels = {
            kitchen_flow.HOME_TITLE: "剧场版绒绒号：欢闹厨房",
            kitchen_flow.HOME_ACTION: "开始营业",
            kitchen_flow.THEME_BANNER: "「神的甜品店」主题店正式开业！",
        }

        def read_label(image, box):
            if box == kitchen_flow.THEME_RECORD:
                return "暂无记录" if image is empty else ""
            if box == kitchen_flow.THEME_ROUND_COUNT:
                return "" if image is empty else "1"
            return labels.get(box, "")

        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", side_effect=[
                (1, (empty, None, None)), (1, (settled, None, None)),
            ]),
            patch.object(kitchen_flow, "_read_label", side_effect=read_label),
            patch.object(kitchen_flow, "is_open_kitchen", return_value=False),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "_recipe_guide_page", return_value=None),
            patch.object(kitchen_flow, "_click") as click,
            patch.object(kitchen_flow.time, "sleep"),
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertEqual(click.call_count, 1)
        self.assertEqual(click.call_args.args[1], kitchen_flow.PAGE_CLICKS["open-briefing"])

    def test_repeated_interruptions_limit_new_starts_but_allow_live_takeover(self):
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 4200)
        home = kitchen_flow.KitchenPage("活动主页", "open-briefing", chapter=3)
        briefing = kitchen_flow.KitchenPage("今日经营目标", "begin-shift", 4200)
        interruption = kitchen_flow.ShiftInterrupted("模拟营业中断")
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=[live, home, briefing, live, live, briefing]),
            patch.object(kitchen_flow, "_click") as click,
            patch.object(kitchen_flow, "_save_sample") as save,
            patch.object(kitchen_flow.time, "sleep"),
            patch.object(kitchen_flow, "run_shift", side_effect=[interruption] * 3) as shift,
        ):
            with self.assertRaisesRegex(RuntimeError, "已暂停重新开局"):
                kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertEqual(shift.call_count, 3)
        self.assertEqual([call.args[1] for call in click.call_args_list], [
            kitchen_flow.PAGE_CLICKS["open-briefing"],
            kitchen_flow.PAGE_CLICKS["begin-shift"],
        ])
        self.assertEqual(save.call_args.args[1].name, "interrupted-restart.jpg")


class KitchenSceneRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0.
        self.directory = Path("test-kitchen-flow")
        self.enterContext(patch.object(Path, "mkdir"))
        self.enterContext(patch.object(Path, "open", mock_open()))
        self.enterContext(patch.object(kitchen_flow.time, "monotonic", side_effect=lambda: self.elapsed))
        self.enterContext(patch.object(kitchen_flow.time, "sleep", side_effect=self.advance))
        self.enterContext(patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))))
        self.click = self.enterContext(patch.object(kitchen_flow, "_click"))
        self.save = self.enterContext(patch.object(kitchen_flow, "_save_sample"))
        self.shift = self.enterContext(patch.object(kitchen_flow, "run_shift"))

    def advance(self, seconds):
        self.elapsed += seconds

    def run_pages(self, pages):
        with patch.object(kitchen_flow, "_current_page", side_effect=pages):
            kitchen_flow.run_flow(self.directory)

    def test_two_alternating_pages_cannot_restart_clicks_forever(self):
        home = kitchen_flow.KitchenPage("活动主页", "open-briefing")
        briefing = kitchen_flow.KitchenPage("今日经营目标", "begin-shift")
        with self.assertRaisesRegex(RuntimeError, "仍未确认进展"):
            self.run_pages(cycle((home, briefing)))
        self.assertEqual(self.click.call_count, 6)
        self.assertLess(self.elapsed, 12)
        self.assertEqual(self.save.call_args.args[1].name, "stalled-page.jpg")

    def test_interrupted_takeovers_stop_after_three_without_a_result(self):
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 1200)
        self.shift.side_effect = kitchen_flow.ShiftInterrupted("营业画面重新出现")
        with self.assertRaisesRegex(RuntimeError, "仍未确认进展"):
            self.run_pages(repeat(live))
        self.assertEqual(self.shift.call_count, 3)
        self.click.assert_not_called()

    def test_popup_clears_while_waiting_and_hands_back_to_service(self):
        popup = kitchen_flow.KitchenPage("退出经营提示", "resume-after-exit-prompt")
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 1200)
        self.shift.side_effect = [kitchen_flow.ShiftInterrupted("出现弹窗"), _StartedShift]
        with self.assertRaises(_StartedShift):
            self.run_pages([live, popup, popup, popup, popup, kitchen_flow.KitchenPage("未识别画面"), live])
        self.assertEqual(self.click.call_count, 3)
        self.assertEqual(self.shift.call_count, 2)
        self.save.assert_not_called()

    def test_duplicate_result_clicks_do_not_count_as_failed_rounds(self):
        failed = kitchen_flow.KitchenPage("经营失败", "result-retry", 800)
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 800)
        self.shift.return_value = False
        with self.assertRaisesRegex(RuntimeError, "连续两次重试未通过"):
            self.run_pages([failed, failed, failed, live, failed, failed, live, failed])
        self.assertEqual(self.shift.call_count, 2)
        self.assertEqual(self.click.call_count, 5)

    def test_a_missed_click_rechecks_the_page_and_recovers(self):
        briefing = kitchen_flow.KitchenPage("今日经营目标", "begin-shift", 800)
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 800)
        self.click.side_effect = [kitchen_flow._PageActionUnconfirmed("点击未发送"), None]
        self.shift.side_effect = _StartedShift
        with self.assertRaises(_StartedShift):
            self.run_pages([briefing, briefing, live])
        self.assertEqual(self.click.call_count, 2)
        self.shift.assert_called_once()

    def test_visible_recipe_guide_takes_precedence_over_a_background_timer(self):
        with (
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "_read_label", return_value=""),
            patch.object(kitchen_flow, "_recipe_guide_page", return_value=(1, 3)),
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).action, "recipe-guide-1")

    def test_first_recipe_review_advances_three_pages_and_closes_only_when_visible(self):
        labels = {kitchen_flow.RECIPE_GUIDE_TITLE: "如何制作芭菲"}
        with (
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            for page in range(1, 5):
                with self.subTest(page=page):
                    image = Image.new("RGB", (1280, 720))
                    draw = ImageDraw.Draw(image)
                    for n, x in enumerate((618, 632, 646, 661), 1):
                        dot = (65, 181, 157)
                        draw.ellipse((x-4, 448, x+4, 456), outline=dot, fill=dot if n == page else None)
                    result = kitchen_flow.identify_page(image)
                    self.assertEqual(result.name, f"菜谱说明 {page}/4")
                    self.assertEqual(result.action, f"recipe-guide-{page}" if page < 4 else None)
            labels[kitchen_flow.RECIPE_GUIDE_CLOSE] = "关闭"
            self.assertEqual(kitchen_flow.identify_page(image).action, "close-recipe-guide")
            labels[kitchen_flow.RECIPE_GUIDE_TITLE] = "友人来访"
            self.assertIsNone(kitchen_flow._recipe_guide_page(image))

    def test_known_skip_confirmation_survives_restart(self):
        image = Image.new("RGB", (1280, 720))
        with (
            patch.object(kitchen_flow, "identify_page", return_value=kitchen_flow.KitchenPage("未识别画面")),
            patch.object(kitchen_flow, "_has_dialog_controls", return_value=False),
            patch.object(kitchen_flow, "_story_skip_confirm", return_value=True) as confirm,
        ):
            self.assertEqual(kitchen_flow._current_page(image).action, "story")
            confirm.assert_called_once_with(image)

    def test_story_detection_uses_only_the_supplied_frame(self):
        # 厨房流程离线分析过场时，禁止剧情检测另取桌面画面。
        from tasks.tool.autoplot._detector import SceneDetector

        image = Image.new("RGB", (1920, 1080))
        path = Path(kitchen_flow.__file__).resolve().parents[1] / "assets/images/share/plot/start.png"
        with (
            patch.object(kitchen_flow, "identify_page", return_value=kitchen_flow.KitchenPage("未识别画面")),
            patch.object(SceneDetector, "is_dialog_scene", side_effect=AssertionError("另取截图")),
            Image.open(path) as start,
        ):
            self.assertIsNone(kitchen_flow._current_page(image).action)
            image.paste(start.convert("RGB"), (142, 47))
            self.assertEqual(kitchen_flow._current_page(image).action, "story")
