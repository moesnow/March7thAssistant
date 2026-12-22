"""局内攻略只在新开局应用一次；两种编队选项不能互相兜底。"""

from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from tasks.weekly import divergent_cards as cards
from tasks.weekly import divergent_guide as guide
from tasks.weekly import divergent_universe as task


@pytest.mark.parametrize("text, expected", [
    ("363", 363), ("16.2K", 16200), ("3.6k", 3600), ("１.２ 万", 12000),
    ("1,234", 1234), ("0", 0), ("", None), ("1.2", None), ("1..3K", None), ("推荐1", None),
])
def test_favorite_counts(text, expected):
    assert guide.parse_favorites(text) == expected


def test_read_only_four_complete_rows(monkeypatch):
    from module.ocr import ocr

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for y, count in zip([227, 416, 605, 793, 982], [3, 16, 4, 8, 88]):
        frame[y, 1780] = count

    def recognize(region, *, recognition_only):
        assert recognition_only
        return [(None, (str(region.max()), 1))]

    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)
    assert guide.read_favorites(frame) == [3, 16, 4, 8]


@pytest.fixture
def game(monkeypatch):
    auto = Mock(_last_screenshot_at=100.0)
    clock = SimpleNamespace(sleep=Mock(), monotonic=Mock(side_effect=[0, 7201]))
    monkeypatch.setattr(guide, "time", clock)
    monkeypatch.setattr(task, "time", clock)
    monkeypatch.setattr(task, "auto", auto)
    monkeypatch.setattr(task, "cfg", SimpleNamespace(
        divergent_guide_enable=True, divergent_guide_use_team=True,
        divergent_prefer_new=True, divergent_prefer_expanded=True,
        divergent_prefer_recommended=True, divergent_prefer_quality=True,
    ))
    return task.DivergentUniverse(), auto


def _selection_frame(spacing, books):
    # 中间为金卡，两侧为蓝卡，给指定的卡片添加模拟推荐标记。
    hsv = np.zeros((1080, 1920, 3), np.uint8)
    for x in (960 - spacing, 960, 960 + spacing):
        hsv[520:550, x - 190:x + 190] = (17, 116, 218) if x == 960 else (110, 143, 231)
    for x, color in books:
        cv2.circle(hsv, (x + 175, 274), 17, (0, 0, 30), -1)
        cv2.rectangle(hsv, (x + 168, 267), (x + 182, 281), color, -1)
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)


@pytest.mark.parametrize("use_team, label, center", [(True, "使用此队", 480), (False, "不更换编队", 350)])
def test_apply_once_and_return_to_equation(game, monkeypatch, use_team, label, center):
    obj, auto = game
    obj._guide_pending = True
    task.cfg.divergent_guide_use_team = use_team
    monkeypatch.setattr(guide, "read_favorites", Mock(return_value=[363, 16200, 16200, 800]))
    auto.find_element.side_effect = [True, True, True, False, False, True, True]
    titles = iter(["选择方程", "选择祝福", "选择方程"])
    monkeypatch.setattr(cards, "read_line", lambda pixels: next(titles) if pixels.shape[1] == 142 else "")
    blue, orange = (110, 150, 250), (16, 235, 255)
    auto.screenshot = _selection_frame(470, [(490, blue), (1430, orange)])
    obj.process_equation()
    auto.screenshot = _selection_frame(476, [(484, blue)])
    obj.process_blessing()
    auto.screenshot = _selection_frame(470, [])
    obj.process_equation()
    entrance, apply, team, *rest = auto.click_element.call_args_list
    assert entrance.args[1] == "crop"
    assert apply.args[0] == "快速应用" and round(apply.kwargs["crop"][1] * 1080) == 479
    assert team.args[0] == label
    _, y, _, h = team.kwargs["crop"]
    assert abs((y + h / 2) * 1080 - center) <= 2
    assert len(rest) == 6
    # 橙色推荐方程胜过蓝色推荐，蓝色推荐祝福胜过金卡，无推荐时选金卡。
    for click, confirm, expected in zip(rest[::2], rest[1::2], [1430, 484, 960]):
        assert click.args[1] == "crop" and click.kwargs["take_screenshot"] is False
        x, _, width, _ = click.args[0]
        assert round((x + width / 2) * 1920) == expected
        assert confirm.args[0] == "确认"
    auto.press_key.assert_called_once_with("esc")


def test_missing_count_skips_apply_and_exits_guide(game, monkeypatch):
    _, auto = game
    counts = Mock(return_value=[120, None, 500, 1000])
    monkeypatch.setattr(guide, "read_favorites", counts)
    auto.find_element.side_effect = [True, True, False, False, True, True]
    guide.apply_guide(auto, use_team=True)
    assert counts.call_count == 3
    assert auto.click_element.call_count == 1
    auto.press_key.assert_called_once_with("esc")


@pytest.mark.parametrize("use_team", [True, False])
def test_missing_team_button_exits_without_clicking_other_row(game, monkeypatch, use_team):
    _, auto = game
    monkeypatch.setattr(guide, "read_favorites", Mock(return_value=[0, 12, 8, 90]))
    auto.click_element.side_effect = [True, True, False]
    auto.find_element.side_effect = [True, True, True, False, True, False, False, True, True]
    guide.apply_guide(auto, use_team=use_team)
    assert auto.click_element.call_args.args[0] == ("使用此队" if use_team else "不更换编队")
    assert auto.press_key.call_count == 2


def test_no_entrance_stays_on_equation_without_pressing_escape(game):
    _, auto = game
    auto.find_element.side_effect = [False, True]
    guide.apply_guide(auto, use_team=True)
    auto.press_key.assert_not_called()
    auto.click_element.assert_not_called()


def test_unknown_screen_after_guide_stops_before_equation_click(game):
    obj, auto = game
    obj._guide_pending = True
    auto.find_element.return_value = False
    with pytest.raises(RuntimeError, match="返回选择方程"):
        obj.process_equation()
    assert not obj._guide_pending
    auto.press_key.assert_not_called()
    auto.click_element.assert_not_called()


@pytest.mark.parametrize("new_run, enabled, pending", [(True, True, True), (True, False, False), (False, True, False)])
def test_only_new_runs_enable_guide(game, new_run, enabled, pending):
    obj, _ = game
    obj._guide_pending = True
    task.cfg.divergent_guide_enable = enabled
    obj.start_war = Mock(return_value=True)
    if new_run:
        assert not obj.run("normal")
    else:
        assert not obj.loop()
    assert obj._guide_pending is pending


def test_reaching_a_stage_cancels_a_missed_opening_guide(game):
    obj, auto = game
    obj._guide_pending = True
    obj.process_battle_stage = Mock()
    auto.find_element.side_effect = [True, False]
    auto.get_single_line_text.return_value = "（1/13）第一位面-战斗"
    obj.check_stage()
    obj.process_battle_stage.assert_called_once()
    assert not obj._guide_pending


def test_changed_screen_skips_card_and_confirm(game, monkeypatch):
    obj, auto = game
    auto.screenshot = _selection_frame(476, [])
    monkeypatch.setattr(cards, "read_line", lambda _: "选择方程")
    obj.process_blessing()
    auto.click_element.assert_not_called()


@pytest.mark.parametrize("failure", ["{}", RuntimeError("[ONNXRuntimeError] inference failed")],
                         ids=["invalid-result", "inference-error"])
def test_ocr_failure_skips_unknown_title_and_recovers_next_frame(game, monkeypatch, failure):
    from module.ocr import ocr

    obj, auto = game
    auto.screenshot = _selection_frame(470, [])
    # 兼容旧版返回异常格式和新版直接抛出推理异常两种情况。
    title = [{"box": [], "txt": "选择方程", "score": 1.0}]
    monkeypatch.setattr(ocr, "run", Mock(side_effect=[failure, title, failure, [], []]))
    obj.process_equation()
    auto.click_element.assert_not_called()
    obj.process_equation()
    assert auto.click_element.call_count == 2


def test_favorite_ocr_failure_retries_whole_frame(game, monkeypatch):
    from module.ocr import ocr

    _, auto = game
    auto.screenshot = np.zeros((1080, 1920, 3), np.uint8)
    auto.find_element.return_value = True
    rows = [RuntimeError("OCR inference failed")]
    rows.extend([{"box": [], "txt": n, "score": 1.0}] for n in ("900", "1", "2", "3", "4", "50", "6"))
    monkeypatch.setattr(ocr, "run", Mock(side_effect=rows))
    guide.apply_guide(auto, use_team=False)
    assert auto.take_screenshot.call_count == 2
    apply = auto.click_element.call_args_list[1]
    assert apply.args[0] == "快速应用" and round(apply.kwargs["crop"][1] * 1080) == 668


def test_ocr_does_not_swallow_stop_or_connection_errors(monkeypatch):
    from module.config.platform import InvalidGameConnection
    from module.game.adb_transport import AdbError
    from module.ocr import ocr
    from utils.pause import RunStopRequested

    for error in (RunStopRequested(), InvalidGameConnection(), AdbError("offline", "设备离线"), ConnectionError()):
        monkeypatch.setattr(ocr, "recognize_multi_lines", Mock(side_effect=error))
        with pytest.raises(type(error)):
            cards.read_line(np.zeros((32, 96, 3), np.uint8))


def test_last_escape_can_return_to_equation(game):
    _, auto = game
    # 入口未命中，前六轮未知，第七轮编队页，第八轮攻略页，最后才出现方程。
    auto.find_element.side_effect = [False] + [False] * 18 + [False, True, False, False, True, True]
    guide.apply_guide(auto, use_team=True)
    assert [call.args for call in auto.press_key.call_args_list] == [("esc",), ("esc",)]
    assert auto.find_element.call_args.args[0] == "选择方程"


@pytest.mark.parametrize("change", ["title", "layout", "card", "book", "quality"])
def test_screen_changes_during_card_recognition(game, monkeypatch, change):
    obj, auto = game
    first = _selection_frame(476, [(484, (110, 150, 250))])
    second = first.copy()
    if change == "title":
        second[65:95, 177:228] = 230
    elif change == "layout":
        second[520:550] = 0
        for x in (722, 1198):
            second[520:550, x - 190:x + 190] = 180
    elif change == "card":
        second[560:637, 360:620] = 180
    elif change == "book":
        second[255:294, 640:679] = 0
    else:
        second[520:550, 320:640] = 180

    frames = iter([first, second])
    auto.take_screenshot.side_effect = lambda: setattr(auto, "screenshot", next(frames))
    monkeypatch.setattr(cards, "read_line", lambda _: "选择祝福")
    obj.process_blessing()
    auto.click_element.assert_not_called()


def test_card_recheck_tolerates_local_noise():
    frame = _selection_frame(476, [(484, (16, 235, 255))])
    noisy = frame.copy()
    # 模拟推荐图标周围的高频压缩噪声，布局和卡片内容没有改变。
    noisy[255:294:2, 640:679:2] ^= 40
    options = cards.detect_cards(frame, "blessing")
    assert cards.selection_matches(frame, noisy, "blessing", options)


@pytest.mark.parametrize("age, expected_clicks", [(14.9, 2), (15.0, 0), (20.0, 0)])
def test_card_click_expires_during_pause_after_recheck(game, monkeypatch, age, expected_clicks):
    from module.automation import automation
    from module.automation.input_base import input_deadline

    obj, _ = game
    # 使用真实 click_element 的暂停检查和输入时限，只替换截图、定位和鼠标派发。
    auto = object.__new__(automation.Automation)
    auto.screenshot = _selection_frame(476, [])
    auto.find_element = Mock(return_value=((0, 0), (10, 10)))
    auto.click_element_with_pos = Mock(return_value=True)
    capture_times = iter([80.0, 100.0])
    now = [80.0]

    def capture():
        now[0] = auto._last_screenshot_at = next(capture_times)

    def resume():
        now[0] = 100.0 + age

    auto.take_screenshot = capture
    monkeypatch.setattr(task, "auto", auto)
    monkeypatch.setattr(cards, "read_line", lambda _: "选择祝福")
    monkeypatch.setattr(automation, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(automation, "pause_ctl", SimpleNamespace(checkpoint=resume))
    obj.process_blessing()
    assert auto.click_element_with_pos.call_count == expected_clicks
    assert auto.find_element.call_count == (2 if expected_clicks else 1)
    assert input_deadline.get() is None
