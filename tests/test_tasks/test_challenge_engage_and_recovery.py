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
    scr.dismiss_startup_popup = Mock(return_value=False)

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
    # 保持上游先靠近再施放秘技的顺序，确保妨害/领域类秘技（如默认配置中的藿藿）在作用范围内生效
    key_calls = [call.args for call in auto.press_key.call_args_list]
    assert key_calls.index(("w", 4)) < key_calls.index(("1",)) < key_calls.index(("e",)) < key_calls.index(("2",))


def test_default_huohuo_team_approaches_before_casting_impair_technique(monkeypatch):
    auto = Mock()
    auto.input_handler = SimpleNamespace(is_background=True)
    auto.click_element.return_value = False
    auto.find_element.side_effect = lambda target, *args, **kwargs: (
        True if isinstance(target, str) and target.endswith("battle_pause.png") else None
    )
    monkeypatch.setattr(base_mod, "auto", auto)
    monkeypatch.setattr(base_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    challenge = _DummyChallenge("混沌回忆", 36, "e", False)
    # 复现默认配置：藿藿（妨害领域秘技 1 次）+ 艾丝妲（-1 开怪）
    challenge.use_technique_and_attack_monster([["Huohuo", 1], ["Asta", -1]])
    key_calls = [call.args for call in auto.press_key.call_args_list]
    assert key_calls[:5] == [("w", 4), ("1",), ("e",), ("2",), ("e",)]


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


def test_engage_respects_pinned_cloud_backend_when_next_run_config_changes_to_local(monkeypatch):
    auto = Mock()
    auto.input_handler = SimpleNamespace(is_background=False)
    auto.click_element.return_value = False
    auto.find_element.side_effect = lambda target, *args, **kwargs: (
        True if isinstance(target, str) and target.endswith("battle_pause.png") else None
    )
    monkeypatch.setattr(base_mod, "auto", auto)
    monkeypatch.setattr(base_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    import module.config.platform as platform_mod
    import module.connection_values as conn_mod
    import tasks.game as game_mod
    switch_mock = Mock()
    monkeypatch.setattr(game_mod, "switch_to_game", switch_mock)
    # 模拟下一轮共享配置已被修改为 local，但本轮已锁定为 cloud
    monkeypatch.setattr(conn_mod, "configured_backend", lambda _cfg: "local")
    monkeypatch.setattr(platform_mod, "get_control_backend", lambda _cfg=None: "cloud")

    challenge = _DummyChallenge("测试深渊", 12, "e", False)
    challenge.use_technique_and_attack_monster([["DanHeng", -1]])
    switch_mock.assert_not_called()


def test_settlement_and_fake_prepare_template_never_sends_followup_clicks(monkeypatch):
    auto = Mock()

    def find_el(target, *args, **kwargs):
        if isinstance(target, str) and (
            target.endswith("prepare_fight.png")
            or target.endswith("back.png")
            or target == "返回忘却之庭"
        ):
            return True
        return None

    auto.find_element.side_effect = find_el
    monkeypatch.setattr(moc_mod, "auto", auto)
    monkeypatch.setattr(base_mod, "auto", auto)
    monkeypatch.setattr(moc_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))
    monkeypatch.setattr(base_mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    moc = moc_mod.MemoryOfChaos([["DanHeng", -1]], [["March7th", -1]], [1, 1], "e", False)
    moc.return_to_stage_list = Mock()

    # 1) 常规第二间：结算返回与准备模板同时命中时，先走结算返回，不发任何移动或鼠标点击
    assert moc.check_fight(60, first_room=False) is True
    auto.press_key.assert_not_called()
    auto.press_mouse.assert_not_called()
    moc.return_to_stage_list.assert_called_once()

    # 2) 星启最终节点：结算返回与准备模板同时命中时同样不发任何补刀输入
    auto.reset_mock()
    assert moc.check_fight(60, final=True) is True
    auto.press_key.assert_not_called()
    auto.press_mouse.assert_not_called()

    # 3) 共用开怪补刀循环遇到结算界面时也立刻退出，不发送 ("w", 2.8) 补刀
    auto.reset_mock()
    auto.input_handler = SimpleNamespace(is_background=True)
    auto.click_element.return_value = False
    moc.use_technique_and_attack_monster([["DanHeng", -1]])
    assert not any(call.args == ("w", 2.8) for call in auto.press_key.call_args_list)


def test_recover_current_screen_captures_bottom_crop_for_challenge_exit(monkeypatch):
    auto = Mock()
    auto.find_element.return_value = None
    monkeypatch.setattr(screen_mod, "auto", auto)
    monkeypatch.setattr(screen_mod, "time", SimpleNamespace(sleep=Mock()))

    scr = object.__new__(screen_mod.Screen)
    scr.logger = Mock()
    scr._warn_overlay_monitor_text_if_needed = Mock()
    scr.dismiss_startup_popup = Mock(return_value=False)

    scr.recover_current_screen()
    exit_calls = [
        c for c in auto.find_element.call_args_list
        if c.args and c.args[0] == ("返回忘却之庭", "返回虚构叙事", "返回末日幻影")
    ]
    assert len(exit_calls) == 1
    assert exit_calls[0].kwargs["take_screenshot"] is True
    assert exit_calls[0].kwargs["crop"] == (0.25, 0.78, 0.55, 0.20)
