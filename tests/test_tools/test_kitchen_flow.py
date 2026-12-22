import sys
import unittest
import pytest
from itertools import cycle, repeat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

from PIL import Image, ImageDraw

from tools import kitchen_flow


@pytest.mark.parametrize("entry,page,ready", [
    ("world", "未识别画面", True), ("locked", "未识别画面", True),
    ("other", "活动主页", True), ("other", "营业中", True),
    ("other", "剧情对话", True), ("other", "未识别画面", False),
])
def test_startup_recognizes_entry_and_kitchen_pages_from_one_frame(monkeypatch, entry, page, ready):
    from tools import kitchen_entry

    image = object()
    capture = Mock(return_value=(1, (image, None, None)))
    monkeypatch.setattr(kitchen_flow, "capture_game", capture)
    monkeypatch.setattr(kitchen_entry, "inspect_entry", Mock(return_value=kitchen_entry.EntryView(entry)))
    monkeypatch.setattr(kitchen_flow, "_current_page", Mock(return_value=kitchen_flow.KitchenPage(page)))
    assert kitchen_flow.game_screen_ready() is ready
    capture.assert_called_once_with()
    kitchen_entry.inspect_entry.assert_called_once_with(image)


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
        for rule_text in ("入「火爆」状态。", "入「灭爆」状态。"):
            labels = {
                kitchen_flow.FRIEND_INTRO_TITLE: "友人来访",
                kitchen_flow.HEAT_INTRO_RULE: rule_text,
            }
            with (
                self.subTest(rule_text=rule_text),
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
            patch.object(kitchen_flow, "capture_game", side_effect=kitchen_flow.GameUnavailable),
            patch.object(kitchen_flow, "_wait_for_game", return_value=snapshot) as wait,
            patch.object(kitchen_flow, "_current_page", return_value=live),
            patch.object(kitchen_flow, "run_shift", side_effect=_StartedShift),
        ):
            with self.assertRaises(_StartedShift):
                kitchen_flow.run_flow(Path("test-kitchen-flow"), wait_for_game=60)
        wait.assert_called_once_with(60)

    def test_persistent_window_loss_stops_with_a_clear_error(self):
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", side_effect=kitchen_flow.GameUnavailable("窗口不可用")),
            patch.object(kitchen_flow, "_wait_for_game", side_effect=kitchen_flow.GameUnavailable("仍窗口不可用")),
            patch.object(kitchen_flow.time, "sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "窗口或截图连续 3 秒不可用"):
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
            # 终局后要去神的甜品店和幻太子对话、再营业一轮；这里模拟入口失败，流程应安全结束并提示手动完成。
            patch("tools.kitchen_entry.enter_kitchen", side_effect=RuntimeError("模拟入口失败")) as theme,
        ):
            # 主线已完成但神的甜品店没完成：返回 False，由主程序按未完成结束，不能记成成功。
            self.assertIs(kitchen_flow.run_flow(Path("test-kitchen-flow")), False)
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])
        theme.assert_called_once()
        self.assertEqual(theme.call_args.kwargs["max_seconds"], kitchen_flow.THEME_ENTRY_MAX_SECONDS)

    def test_final_clear_is_recorded_from_the_result_page_after_an_interrupted_shift(self):
        # 终局营业途中被打断（run_shift 没有正常返回成功），结算页显示成功：仍要记下终局已通过，
        # 否则尾声剧情等不到通关确认，无法去神的甜品店。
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
            patch.object(kitchen_flow, "run_shift", side_effect=kitchen_flow.ShiftInterrupted("营业画面中断")),
            patch.object(kitchen_flow, "advance_story", return_value=True) as story,
            patch("tools.kitchen_entry.enter_kitchen", side_effect=RuntimeError("模拟入口失败")),
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])

    def test_taking_over_a_success_page_lets_the_verified_epilogue_confirm_the_final_clear(self):
        # 在终局成功结算页重新启动任务：没经过营业，不知道是哪一关。随后剧情若出现已核对的
        # 「和幻太子聊聊」尾声，就据此确认通关，不能因为不知道目标而 25 秒后报错。
        pages = [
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
            patch.object(kitchen_flow, "advance_story", return_value=True) as story,
            patch("tools.kitchen_entry.enter_kitchen", side_effect=RuntimeError("模拟入口失败")),
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])

    def test_successful_shift_with_an_unread_target_lets_the_epilogue_confirm_the_clear(self):
        # 从终局营业画面接管但没读出目标数字：营业成功后，尾声出现「和幻太子聊聊」仍要据此确认通关。
        pages = [
            kitchen_flow.KitchenPage("营业中", "run-shift"),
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
            patch("tools.kitchen_entry.enter_kitchen", side_effect=RuntimeError("模拟入口失败")),
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])

    def test_pause_during_the_story_keeps_the_unknown_level_for_the_epilogue(self):
        # 接管成功结算页后，剧情途中暂停：恢复重进剧情时仍要允许由尾声确认通关。
        pages = [
            kitchen_flow.KitchenPage("经营成功", "result-success"),
            kitchen_flow.KitchenPage("剧情对话", "story"),
            kitchen_flow.KitchenPage("剧情对话", "story"),
        ]
        story = Mock(side_effect=[kitchen_flow._PausedAction("暂停已恢复"), True])
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=pages),
            patch.object(kitchen_flow, "_click"),
            patch.object(kitchen_flow.time, "sleep"),
            patch.object(kitchen_flow, "advance_story", new=story),
            patch("tools.kitchen_entry.enter_kitchen", side_effect=RuntimeError("模拟入口失败")),
        ):
            kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertEqual(story.call_count, 2)
        self.assertTrue(story.call_args.kwargs["final_shift_cleared"])

    def test_window_loss_after_minutes_of_normal_play_gets_a_fresh_wait(self):
        # 窗口不可用恢复后正常营业两分钟再短暂窗口不可用：只限制连续窗口不可用，不能把中间的营业时间算进去而立即结束。
        clock = [0.0]
        frame = (1, (object(), None, None))
        captures = iter([kitchen_flow.GameUnavailable("窗口不可用"), frame])

        def capture():
            item = next(captures)
            if isinstance(item, Exception):
                raise item
            return item

        def shift(*args, **kwargs):
            clock[0] += 120
            raise kitchen_flow.GameUnavailable("营业中窗口不可用")

        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", side_effect=capture),
            patch.object(kitchen_flow, "_wait_for_game", return_value=frame) as wait,
            patch.object(kitchen_flow, "_current_page", side_effect=[kitchen_flow.KitchenPage("营业中", "run-shift", 800)]),
            patch.object(kitchen_flow, "run_shift", side_effect=shift),
            patch.object(kitchen_flow.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(kitchen_flow.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            with self.assertRaises(StopIteration):
                kitchen_flow.run_flow(Path("test-kitchen-flow"), wait_for_game=3)
        self.assertEqual(wait.call_count, 2)

    def test_misread_goal_is_treated_as_unknown(self):
        # 18888 被读成 188882 时不能当成已知关卡，否则终局既对不上目标，也走不到「关卡未知」的兜底。
        self.assertIsNone(kitchen_flow._known_goal(188882))
        self.assertIsNone(kitchen_flow._known_goal(None))
        self.assertEqual(kitchen_flow._known_goal(18888), 18888)

    def test_theme_store_always_runs_one_round_per_run_even_with_an_old_record(self):
        # 主题店以前有记录也要营业一轮；本次营业成功、回到主题店主页后才结束。
        pages = [
            kitchen_flow.KitchenPage("主题店主页", "open-briefing"),
            kitchen_flow.KitchenPage("今日经营目标", "begin-shift"),
            kitchen_flow.KitchenPage("营业中", "run-shift"),
            kitchen_flow.KitchenPage("经营成功", "result-success", click=(.607, .9)),
            kitchen_flow.KitchenPage("主题店主页", "open-briefing"),
        ]
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=pages),
            patch.object(kitchen_flow, "_click") as click,
            patch.object(kitchen_flow.time, "sleep"),
            patch.object(kitchen_flow, "run_shift", return_value=True) as shift,
        ):
            self.assertIs(kitchen_flow.run_flow(Path("test-kitchen-flow")), True)
        shift.assert_called_once()
        self.assertEqual(
            [call.args[1] for call in click.call_args_list],
            [kitchen_flow.PAGE_CLICKS["open-briefing"], kitchen_flow.PAGE_CLICKS["begin-shift"], (.607, .9)],
        )

    def test_pause_does_not_use_up_retries_of_the_same_step(self):
        # 同一页面上的操作被暂停打断四次，也不能算作三次失败后报「反复执行仍未确认进展」。
        page = kitchen_flow.KitchenPage("今日经营目标", "begin-shift")
        paused = kitchen_flow._PausedAction("暂停已恢复，重新识别当前画面")
        with (
            patch.object(Path, "mkdir"),
            patch.object(Path, "open", mock_open()),
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_current_page", side_effect=[page] * 6),
            patch.object(kitchen_flow, "_click", side_effect=[paused] * 4 + [None, None]) as click,
            patch.object(kitchen_flow.time, "sleep"),
        ):
            with self.assertRaises(StopIteration):
                kitchen_flow.run_flow(Path("test-kitchen-flow"))
        self.assertEqual(click.call_count, 6)

    def test_click_waits_out_a_pause_then_asks_for_a_fresh_screenshot(self):
        # 暂停发生在发送输入之前：恢复后不能用暂停前的截图和坐标点击。
        state = {"paused": True}
        pause = SimpleNamespace(is_paused=lambda: state["paused"], checkpoint=lambda: state.update(paused=False))
        auto = Mock()
        with patch.dict(sys.modules, {"utils.pause": SimpleNamespace(pause_ctl=pause),
                                      "module.automation": SimpleNamespace(auto=auto)}):
            with self.assertRaises(kitchen_flow._PausedAction):
                kitchen_flow._click((1, (object(), (0, 0, 10, 10), 1)), (.5, .5))
        self.assertFalse(state["paused"])
        auto.click_element_with_pos.assert_not_called()

    def test_theme_result_page_clicks_return(self):
        labels = {kitchen_flow.RESULT_LABEL: "挑战成功", (.53, .875, .68, .925): "返回"}
        with (
            patch.object(kitchen_flow, "_read_label", side_effect=lambda image, box: labels.get(box, "")),
            patch.object(kitchen_flow, "is_kitchen_exit_prompt", return_value=False),
            patch.object(kitchen_flow, "_is_progress_popup", return_value=False),
        ):
            page = kitchen_flow.identify_page(object())
        self.assertEqual((page.name, page.action, page.click), ("经营成功", "result-success", (.607, .9)))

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


class FakeShop:
    """店铺页：标签常驻显示价格；点哪台设备就弹出哪台的详情，点「升级」扣钱。"""

    def __init__(self, balance, prices, *, unclickable=(), shown_balance=None):
        self.balance = balance
        # 模拟 OCR 读错余额：程序读到的数字和真实余额不同。
        self.shown_balance = shown_balance
        self.prices = dict(prices)
        self.unclickable = set(unclickable)
        self.detail = None
        self.clicks = []
        self.logs = []
        self.items = {item.name: item for item in kitchen_flow.SHOP_ITEMS}

    def read(self, image, box):
        if box == kitchen_flow.SHOP_TITLE:
            return "店铺升级"
        if box == kitchen_flow.SHOP_BALANCE:
            return str(self.balance if self.shown_balance is None else self.shown_balance)
        for item in kitchen_flow.SHOP_ITEMS:
            if box == item.label:
                price = self.prices.get(item.name, "")
                return str(price) if isinstance(price, int) else price
        detail = self.detail and self.items[self.detail]
        if box == kitchen_flow.SHOP_DETAIL_TITLE:
            return detail.aliases[0] if detail else ""
        if box == kitchen_flow.SHOP_DETAIL_PRICE:
            price = self.prices.get(self.detail)
            return f"×{price}" if isinstance(price, int) else ""
        if box == kitchen_flow.SHOP_DETAIL_BUTTON:
            return "升级" if isinstance(self.prices.get(self.detail), int) else ""
        return ""

    def click(self, snapshot, point):
        name = next((item.name for item in kitchen_flow.SHOP_ITEMS if item.point == point), None)
        self.clicks.append(name or point)
        if name is not None and name not in self.unclickable:
            self.detail = name
        elif point == (.535, .496) and self.detail:
            if self.balance >= self.prices[self.detail]:
                self.balance -= self.prices[self.detail]
                self.prices[self.detail] = "暂不可升级"

    def lit(self, image, box):
        # 游戏按真实余额点亮买得起的设备标签，与程序读到的余额无关。
        for item in kitchen_flow.SHOP_ITEMS:
            if box == item.label:
                price = self.prices.get(item.name)
                return isinstance(price, int) and price <= self.balance
        return False

    def run(self):
        clock = [0.]

        def sleep(seconds):
            clock[0] += seconds

        fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        with (
            patch.object(kitchen_flow, "capture_game", return_value=(1, (object(), None, None))),
            patch.object(kitchen_flow, "_read_label", side_effect=self.read),
            patch.object(kitchen_flow, "_click", side_effect=self.click),
            patch.object(kitchen_flow, "_shop_label_lit", side_effect=self.lit),
            patch.object(kitchen_flow, "time", fake_time),
        ):
            kitchen_flow._upgrade_shop(self.logs.append)


class KitchenShopTests(unittest.TestCase):
    def test_reads_prices_from_the_shop_labels_and_only_opens_what_it_buys(self):
        shop = FakeShop(1827, {
            "鲷鱼烧": 3500, "油豆腐": "已满级", "垃圾糕": 2200, "冰淇淋机": 1400,
            "冰淇淋盒": "已满级", "餐盘": "暂不可升级", "二维马白巧牌": 1500, "草莓和蓝莓": "暂不可升级",
        })
        shop.run()
        self.assertEqual(shop.clicks, ["冰淇淋机", (.535, .496), (.966, .061)])
        self.assertEqual(shop.balance, 427)

    def test_keeps_buying_the_cheapest_affordable_upgrade_until_money_runs_out(self):
        shop = FakeShop(2075, {"冰淇淋机": 1000, "垃圾糕": 1000, "二维马白巧牌": 1500, "草莓和蓝莓": "暂不可升级"})
        shop.run()
        self.assertEqual(
            shop.clicks,
            ["垃圾糕", (.535, .496), "冰淇淋机", (.535, .496), (.966, .061)],
        )
        self.assertEqual(shop.balance, 75)

    def test_an_item_whose_detail_never_opens_does_not_block_the_other_upgrades(self):
        shop = FakeShop(3000, {"冰淇淋机": 1000, "二维马白巧牌": 1500}, unclickable={"冰淇淋机"})
        shop.run()
        self.assertEqual(shop.clicks, ["冰淇淋机", "冰淇淋机", "二维马白巧牌", (.535, .496), (.966, .061)])
        self.assertTrue(any("跳过 冰淇淋机" in line for line in shop.logs))

    def test_lit_label_still_buys_when_the_balance_is_misread(self):
        # 实机：真实 3444 被读成 344。游戏已点亮买得起的标签，必须照样升级。
        shop = FakeShop(3444, {"鲷鱼烧": 3500, "冰淇淋机": 1400, "二维马白巧牌": 1500}, shown_balance=344)
        shop.run()
        self.assertEqual(shop.clicks, ["冰淇淋机", (.535, .496), "二维马白巧牌", (.535, .496), (.966, .061)])
        self.assertEqual(shop.balance, 544)
        self.assertTrue(any("以游戏提示为准" in line for line in shop.logs))

    def test_dark_labels_and_short_balance_leave_without_clicking_any_item(self):
        shop = FakeShop(344, {"冰淇淋机": 1400, "二维马白巧牌": 1500})
        shop.run()
        self.assertEqual(shop.clicks, [(.966, .061)])

    def test_level_badge_digits_are_not_read_as_a_price(self):
        self.assertIsNone(kitchen_flow._shop_label_price("Lv.1 暂不可升级"))
        self.assertIsNone(kitchen_flow._shop_label_price("Lv.1"))
        self.assertEqual(kitchen_flow._shop_label_price("$1500"), 1500)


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

    def test_slow_transition_after_begin_shift_waits_beyond_old_limit(self):
        briefing = kitchen_flow.KitchenPage("今日经营目标", "begin-shift", 800)
        unknown = kitchen_flow.KitchenPage("未识别画面")
        live = kitchen_flow.KitchenPage("营业中", "run-shift", 800)
        self.shift.side_effect = _StartedShift
        started = False

        def current_page(_):
            nonlocal started
            if not started:
                started = True
                return briefing
            return live if self.elapsed >= 90 else unknown

        with patch.object(kitchen_flow, "_current_page", side_effect=current_page):
            with self.assertRaises(_StartedShift):
                kitchen_flow.run_flow(self.directory)
        self.assertGreaterEqual(self.elapsed, 90)
        self.save.assert_not_called()

    def test_stalled_unknown_page_still_times_out_at_uncertain_limit(self):
        with self.assertRaisesRegex(RuntimeError, "等待可执行操作超时"):
            self.run_pages(repeat(kitchen_flow.KitchenPage("未识别画面")))
        self.assertGreaterEqual(self.elapsed, kitchen_flow.UNCERTAIN_PAGE_SECONDS)
        self.assertEqual(self.save.call_args.args[1].name, "unknown-page.jpg")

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


class KitchenFastInputTests(unittest.TestCase):
    def test_main_entry_runs_without_pyautogui_pauses_and_restores_them(self):
        # main.py kitchen 曾漏掉这一步：每按一个键多停 0.2 秒，芭菲和补货全都变慢。
        import sys
        from types import SimpleNamespace

        fake = SimpleNamespace(PAUSE=.1)
        with (
            patch('module.config.cfg', SimpleNamespace(control_backend='local', ui_profile='pc_1080')),
            patch.object(sys, 'platform', 'win32'),
            patch.dict(sys.modules, {"pyautogui": fake}),
        ):
            with kitchen_flow.fast_input():
                self.assertEqual(fake.PAUSE, 0)
            self.assertEqual(fake.PAUSE, .1)
