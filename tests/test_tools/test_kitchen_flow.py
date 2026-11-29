import unittest
from pathlib import Path
from unittest.mock import mock_open, patch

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
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).target, 4200)

    def test_live_goal_is_rechecked_when_ocr_adds_a_digit(self):
        labels = {kitchen_flow.LIVE_SCORE: "0/51002", kitchen_flow.LIVE_GOAL: "5100"}
        with (
            patch.object(kitchen_flow, "is_open_kitchen", return_value=True),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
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
        wait.assert_called_once_with(60)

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
