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
            patch.object(kitchen_flow, "_read_label", side_effect=lambda _, box: labels.get(box, "")),
        ):
            self.assertEqual(kitchen_flow.identify_page(object()).target, 4200)
