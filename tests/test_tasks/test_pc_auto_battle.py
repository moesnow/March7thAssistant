from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
from PIL import Image
import pytest

from tasks.power import battle, instance
from utils.image_utils import ImageUtils


def _build_pc_toolbar(*, enabled: bool, include_pause: bool = True, include_auto: bool = True) -> Image.Image:
    """合成 320x81 的 PC 右上角战斗工具栏裁剪图（对应 PC_BATTLE_CONTROLS）。"""
    canvas = np.full((81, 320, 3), 24, dtype=np.uint8)
    # 模拟外圈半透明胶囊上下边（对应 y=10 与 y=53，相对 battle_pause 左上角 dy=-10 与 dy=+33）
    canvas[9:11, 20:305] = 86
    canvas[52:54, 20:305] = 86

    px, py = 265, 19
    if include_pause:
        pause = cv2.cvtColor(ImageUtils.read_image(battle.PC_PAUSE_TEMPLATE), cv2.COLOR_BGR2RGB)
        canvas[py:py + pause.shape[0], px:px + pause.shape[1]] = pause

    dx1, dx2, dy1, dy2 = battle.PC_AUTO_BOX_OFFSET
    x1, x2, y1, y2 = px + dx1, px + dx2, py + dy1, py + dy2
    if include_auto:
        icon = cv2.cvtColor(ImageUtils.read_image(battle.PC_AUTO_ICON_TEMPLATE), cv2.COLOR_BGR2RGB)
        ih, iw = icon.shape[:2]
        iy = y1 + (y2 - y1 - ih) // 2
        ix = x1 + (x2 - x1 - iw) // 2
        canvas[iy:iy + ih, ix:ix + iw] = icon

    if enabled:
        # 自动战斗开启时按钮上下出现高亮边框
        canvas[y1 + 3:y1 + 5, x1 + 4:x2 - 4] = 225
        canvas[y2 - 7:y2 - 5, x1 + 4:x2 - 4] = 225

    return Image.fromarray(canvas)


@pytest.mark.parametrize(
    "enabled,include_pause,include_auto,expected",
    [
        (True, True, True, True),
        (False, True, True, False),
        (False, False, True, None),
        (False, True, False, None),
    ],
    ids=["enabled", "disabled", "missing-pause", "missing-auto"],
)
def test_pc_auto_battle_status_reads_toolbar_button(enabled, include_pause, include_auto, expected):
    frame = _build_pc_toolbar(enabled=enabled, include_pause=include_pause, include_auto=include_auto)
    auto = SimpleNamespace(take_screenshot=Mock(return_value=(frame, (0, 0, 320, 81), 1.0)))
    assert battle.pc_auto_battle_status(auto) is expected


def test_pc_auto_battle_status_returns_none_for_non_image_mock():
    auto = SimpleNamespace(take_screenshot=Mock(return_value=False))
    assert battle.pc_auto_battle_status(auto) is None


def test_pc_auto_battle_disabled_hint_falls_back_to_key_prompt_and_custom_key(monkeypatch):
    legacy_calls = []
    prompt_calls = []

    def find_element(target, *_args, **kwargs):
        legacy_calls.append((target, kwargs.get("scale_range")))
        return None

    def fake_prompt(_auto, key):
        prompt_calls.append(key)
        return key in ("c", "h", "f12")

    monkeypatch.setattr(battle, "find_character_details_prompt", fake_prompt)
    auto = SimpleNamespace(find_element=find_element)

    default_cfg = SimpleNamespace(get_game_hotkey=lambda _k, default: default)
    assert battle.pc_auto_battle_disabled_hint(auto, default_cfg) is True
    assert legacy_calls == [(battle.LEGACY_AUTO_DISABLED_TEMPLATE, (0.95, 1.05))]
    assert prompt_calls == ["c"]

    legacy_calls.clear()
    prompt_calls.clear()
    custom_cfg = SimpleNamespace(get_game_hotkey=lambda _k, _default: "f12")
    assert battle.pc_auto_battle_disabled_hint(auto, custom_cfg) is True
    assert legacy_calls == []
    assert prompt_calls == ["f12"]


def test_pc_auto_battle_monitor_confirms_off_and_respects_enabled(monkeypatch):
    statuses = iter([True, False, None, False, False])
    hints = iter([False, False, False, False])
    monkeypatch.setattr(battle, "pc_auto_battle_status", lambda _auto: next(statuses))
    monkeypatch.setattr(battle, "pc_auto_battle_disabled_hint", lambda _auto, _cfg: next(hints))
    monitor = battle.PCAutoBattleMonitor(confirm_off_frames=2)

    assert monitor.check(object(), None) == (False, False)
    assert monitor.check(object(), None) == (False, False)
    assert monitor.check(object(), None) == (False, False)
    assert monitor.check(object(), None) == (False, False)
    assert monitor.check(object(), None) == (True, False)


def test_pc_auto_battle_monitor_triggers_immediately_on_hint(monkeypatch):
    monkeypatch.setattr(battle, "pc_auto_battle_status", lambda _auto: False)
    monkeypatch.setattr(battle, "pc_auto_battle_disabled_hint", lambda _auto, _cfg: True)
    monitor = battle.PCAutoBattleMonitor(confirm_off_frames=2)
    assert monitor.check(object(), None) == (True, True)


def test_pc_auto_battle_monitor_skips_hint_when_hud_confirms_enabled(monkeypatch):
    hint = Mock(return_value=True)
    monkeypatch.setattr(battle, "pc_auto_battle_status", lambda _auto: True)
    monkeypatch.setattr(battle, "pc_auto_battle_disabled_hint", hint)
    monitor = battle.PCAutoBattleMonitor(confirm_off_frames=2)
    assert monitor.check(object(), None) == (False, False)
    hint.assert_not_called()


def test_wait_fight_triggers_auto_battle_on_new_c_keycap_when_legacy_misses(monkeypatch):
    now = 0.0
    pressed = []

    def sleep(seconds):
        nonlocal now
        now += seconds

    def find(target, *_args, **_kwargs):
        if target == instance.FIGHT_AGAIN:
            return len(pressed) >= 1 and now >= 3
        if target == instance.PAUSE:
            return True
        if target == instance.AUTO_DISABLED:
            return False
        if "key_prompts/c.png" in target:
            return len(pressed) == 0
        return False

    fake_auto = Mock(
        find_element=Mock(side_effect=find),
        take_screenshot=Mock(return_value=False),
        press_key=Mock(side_effect=pressed.append),
    )
    monkeypatch.setattr(instance, "auto", fake_auto)
    monkeypatch.setattr(instance, "cfg", SimpleNamespace(get_game_hotkey=lambda _k, default: default))
    monkeypatch.setattr(instance, "game_option_enabled", lambda _cfg, _name: True)
    monkeypatch.setattr(instance, "ENTRY_TIMEOUT", 10)
    monkeypatch.setattr(instance, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    monkeypatch.setattr(instance, "ensure_double_speed", Mock())
    monkeypatch.setattr(instance, "battle_speed_visible", Mock(return_value=False))
    monkeypatch.setattr(battle, "find_character_details_prompt", lambda _auto, key: key == "c" and len(pressed) == 0)

    assert instance.Instance.wait_fight() is True
    assert pressed == ["v"]


@pytest.mark.parametrize("hud_enabled,expected_presses", [(False, [call("v")]), (True, [])])
def test_wait_fight_uses_toolbar_button_when_hints_miss(monkeypatch, hud_enabled, expected_presses):
    now = 0.0
    press_key = Mock()
    toolbar = _build_pc_toolbar(enabled=hud_enabled)

    def sleep(seconds):
        nonlocal now
        now += seconds

    def find(target, *_args, **_kwargs):
        if target == instance.FIGHT_AGAIN:
            return now >= 8
        if target == instance.PAUSE:
            return True
        return False

    fake_auto = Mock(
        find_element=Mock(side_effect=find),
        take_screenshot=Mock(return_value=(toolbar, (0, 0, 320, 81), 1.0)),
        press_key=press_key,
    )
    monkeypatch.setattr(instance, "auto", fake_auto)
    monkeypatch.setattr(instance, "cfg", SimpleNamespace(get_game_hotkey=lambda _k, default: default))
    monkeypatch.setattr(instance, "game_option_enabled", lambda _cfg, _name: True)
    monkeypatch.setattr(instance, "ENTRY_TIMEOUT", 10)
    monkeypatch.setattr(instance, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    monkeypatch.setattr(instance, "ensure_double_speed", Mock())
    monkeypatch.setattr(instance, "battle_speed_visible", Mock(return_value=False))
    monkeypatch.setattr(battle, "find_character_details_prompt", lambda _auto, _key: False)

    assert instance.Instance.wait_fight() is True
    assert press_key.call_args_list == expected_presses
