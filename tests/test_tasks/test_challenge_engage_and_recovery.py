"""深渊开怪前准备/补刀与异常界面恢复单元测试。"""

import importlib
from types import SimpleNamespace
from unittest.mock import Mock

from tasks.challenge import basechallenge as base_mod
from tasks.challenge import memoryofchaos as moc_mod

screen_mod = importlib.import_module("module.screen.screen")


class _DummyChallenge(base_mod.BaseChallenge):
    def run(self):
        pass

    def prepare(self):
        return True

    def start_challenges(self):
        return True

    def collect_rewards(self):
        pass


def test_dismiss_challenge_exit_clicks_return_and_confirms_quit(monkeypatch):
    auto = Mock()
    auto.find_element.side_effect = [
        ((600, 900), (800, 950)),
        ((700, 450), (900, 500)),
    ]
    auto.click_element_with_pos.return_value = True
    auto.click_element.return_value = True
    monkeypatch.setattr(screen_mod, "auto", auto)
    monkeypatch.setattr(screen_mod, "time", SimpleNamespace(sleep=Mock()))

    scr = object.__new__(screen_mod.Screen)
    scr.logger = Mock()

    assert scr.dismiss_challenge_exit(take_screenshot=False) is True
    auto.click_element_with_pos.assert_called_once_with(((600, 900), (800, 950)))
    auto.click_element.assert_called_once()
    assert auto.click_element.call_args.args[0] == "确认"


def test_recover_current_screen_falls_back_to_esc_when_not_on_challenge_exit(monkeypatch):
    auto = Mock()
    auto.find_element.return_value = None
    monkeypatch.setattr(screen_mod, "auto", auto)
    monkeypatch.setattr(screen_mod, "time", SimpleNamespace(sleep=Mock()))

    scr = object.__new__(screen_mod.Screen)
    scr.logger = Mock()
    scr._warn_overlay_monitor_text_if_needed = Mock()
    scr.dismiss_story_recap = Mock(return_value=False)

    scr.recover_current_screen()
    auto.press_key.assert_called_once_with("esc")


def test_engage_dismisses_popup_and_follows_up_without_stealing_background_focus(monkeypatch):
    auto = Mock()
    auto.input_handler = SimpleNamespace(is_background=True)
    popup_clicks = {"n": 0}
    hud_checks = {"n": 0}

    def click_el(text, *args, **kwargs):
        if text == "点击空白处关闭" and popup_clicks["n"] == 0:
            popup_clicks["n"] += 1
            return True
        return False

    def find_el(target, *args, **kwargs):
        if isinstance(target, str) and target.endswith("prepare_fight.png"):
            return True if hud_checks["n"] < 2 else None
        if isinstance(target, str) and target.endswith("battle_pause.png"):
            hud_checks["n"] += 1
            return True if hud_checks["n"] >= 2 else None
        return None

    auto.click_element.side_effect = click_el
    auto.find_element.side_effect = find_el
    monkeypatch.setattr(base_mod, "auto", auto)
    monkeypatch.setattr(base_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    switch_mock = Mock()
    import tasks.game as game_mod
    monkeypatch.setattr(game_mod, "switch_to_game", switch_mock)

    challenge = _DummyChallenge("测试深渊", 12, "e", False)
    challenge.use_technique_and_attack_monster([["DanHeng", 1], ["March7th", -1]])

    # 后台模式不得抢占前台焦点
    switch_mock.assert_not_called()
    # 首次未入战后自动补切人并近身普攻，进入战斗 HUD 后立刻停止补刀
    assert popup_clicks["n"] == 1
    assert hud_checks["n"] == 2
    assert any(call.args == ("w", 2.8) for call in auto.press_key.call_args_list)
    # 增益秘技（1 号位）必须先于跑近怪物（w, 4）施放，避免先贴脸导致后排秘技被打断或跳过
    key_calls = [call.args for call in auto.press_key.call_args_list]
    assert key_calls.index(("1",)) < key_calls.index(("e",)) < key_calls.index(("2",)) < key_calls.index(("w", 4))


def test_moc_check_fight_nudges_stalled_second_room_then_finishes(monkeypatch):
    auto = Mock()
    state = {"nudged": False}

    def press_key(*args, **kwargs):
        if args == ("w", 2.8):
            state["nudged"] = True

    def find_el(target, *args, **kwargs):
        if isinstance(target, str) and target.endswith("prepare_fight.png"):
            return None if state["nudged"] else True
        if isinstance(target, str) and target.endswith("back.png"):
            return True if state["nudged"] else None
        return None

    auto.press_key.side_effect = press_key
    auto.find_element.side_effect = find_el
    monkeypatch.setattr(moc_mod, "auto", auto)
    monkeypatch.setattr(base_mod, "auto", auto)
    monkeypatch.setattr(moc_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    moc = moc_mod.MemoryOfChaos([["DanHeng", -1]], [["March7th", -1]], [1, 1], "e", False)
    moc.return_to_stage_list = Mock()

    assert moc.check_fight(60, first_room=False) is True
    assert sum(1 for call in auto.press_key.call_args_list if call.args == ("w", 2.8)) == 1
    moc.return_to_stage_list.assert_called_once()
