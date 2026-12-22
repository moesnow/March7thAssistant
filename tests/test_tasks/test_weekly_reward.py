"""验证周期奖励共享的「一键领取」与助燃券满额清理流程。"""

from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation.background_input import GameWindowLost
from tasks.weekly import divergent_universe as divergent
from tasks.weekly import universe
from tasks.weekly import weekly_reward as reward
from utils.pause import RunStopRequested


def _ocr_rows(*texts):
    return [(None, (text, 0.99)) for text in texts]


@pytest.fixture
def scene(monkeypatch):
    canvas = Image.new("RGB", (64, 64), (35, 30, 74))
    state = SimpleNamespace(
        page="points",
        flow="normal",
        confirm=False,
        fault=None,
        cleaned=False,
        confirmed=False,
        retried=False,
        ticks=0,
        clicks=[],
        keys=[],
        release=None,
    )
    auto = Mock()
    auto.screenshot = canvas
    config = SimpleNamespace(
        universe_bonus_enable=False,
        weekly_divergent_bonus_enable=False,
        weekly_divergent_timestamp=1,
        refresh_hour=4,
        save_timestamp=Mock(),
        get_game_hotkey=lambda _, default: default,
        notify_template={
            "SimulatedUniverseRewardClaimed": "模拟宇宙奖励已领取",
            "SimulatedUniverseCompleted": "模拟宇宙已完成",
        },
    )

    def sleep(seconds):
        state.ticks += seconds
        if state.release and state.ticks >= state.release[0]:
            state.page = state.release[1]
            state.release = None

    def take_screenshot(crop=None):
        if state.fault == "window_lost":
            raise GameWindowLost("游戏窗口已退出")
        auto.screenshot = canvas
        return True

    def perform_ocr(**kwargs):
        texts = {
            "limit": ("背 包 内", "助燃券", "持有数量\n已达上限。"),
            "destroy": ("此次销毁将无物品返还，销毁物品如下：", "已销毁的物品无法复原", "取消", "确认"),
            "other_limit": ("背包内遗器持有数量已达上限。", "清理"),
            "unknown_confirm": ("确认清理", "确认", "取消"),
        }.get(state.page, ())
        auto.ocr_result = _ocr_rows(*texts)

    def find_element(target, *args, **kwargs):
        if target == reward.REWARD_CLOSE:
            return ((960, 910), (960, 910)) if state.page in ("receipt", "partial") else None
        return None

    def click_element(target, *args, **kwargs):
        if target == "./assets/images/share/base/RedExclamationMark.png":
            state.clicks.append((state.page, target))
            state.page = "points"
            return True
        if target == reward.ONE_KEY_RECEIVE:
            if state.page != "points":
                return False
            if state.fault == "no_button":
                return False
            state.clicks.append((state.page, target))
            if state.cleaned:
                state.retried = True
                state.page = "points" if state.fault == "reclaim_stalls" else "receipt"
                return True
            if state.fault == "other_cap_toast":
                # 如深度沉浸器/遗器已满：点击后仅弹提示条，不出现奖励展示或助燃券上限弹窗。
                return True
            if state.fault == "other_limit":
                state.page = "other_limit"
                return True
            if state.flow == "normal":
                state.page = "receipt"
            elif state.flow == "after_receipt":
                state.page = "partial"
            else:
                state.page = "limit"
            return True
        if target == reward.REWARD_CLOSE:
            if state.page == "partial":
                state.clicks.append((state.page, target))
                state.page = "limit"
                return True
            if state.page == "receipt":
                state.clicks.append((state.page, target))
                state.page = "points_remaining" if state.fault == "remaining_button" else "done"
                return True
            return False
        if target == "清理":
            if state.page != "limit" or state.fault == "missing_cleanup":
                return False
            assert not state.cleaned
            state.clicks.append((state.page, target))
            state.cleaned = True
            if state.fault == "persistent_limit":
                return True
            if state.fault == "unknown_confirm":
                state.page = "unknown_confirm"
                return True
            if state.confirm:
                state.page = "destroy"
            elif state.flow == "reclaim":
                state.page = "points"
            elif state.flow == "after_receipt_quiet":
                state.page = "done"
            else:
                state.page = "receipt"
            return True
        if target == "确认":
            if state.page != "destroy" or state.fault == "missing_confirm":
                return False
            assert not state.confirmed
            state.clicks.append((state.page, target))
            state.confirmed = True
            if state.fault == "persistent_confirm":
                return True
            if state.flow == "reclaim":
                state.page = "points"
            elif state.flow == "after_receipt_quiet":
                state.page = "done"
            else:
                state.page = "receipt"
            return True
        return False

    auto.take_screenshot.side_effect = take_screenshot
    auto.perform_ocr.side_effect = perform_ocr
    auto.find_element.side_effect = find_element
    auto.click_element.side_effect = click_element
    auto.press_key.side_effect = state.keys.append

    notify = Mock()
    for module in (divergent, universe, reward):
        monkeypatch.setattr(module, "auto", auto)
    for module in (divergent, universe):
        monkeypatch.setattr(module, "cfg", config)
        monkeypatch.setattr(module, "screen", Mock())
        monkeypatch.setattr(module.Base, "send_notification_with_screenshot", notify)
        monkeypatch.setattr(module, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(reward, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(reward, "pause_ctl", Mock())
    monkeypatch.setattr(reward, "log", Mock())
    monkeypatch.setattr(reward, "save_error_screenshot", Mock())

    def run(entry):
        if entry == "builtin":
            return divergent.DivergentUniverse().get_reward()
        if entry == "thirdparty":
            universe.Universe.get_reward("divergent")
            return "esc" in state.keys
        return reward.claim_weekly_reward(on_receipt=lambda image: notify("周期奖励已领取", image))

    state.run, state.notify, state.auto, state.config = run, notify, auto, config
    return state


@pytest.mark.parametrize("entry", ("builtin", "thirdparty", "direct"))
@pytest.mark.parametrize("flow,confirm", [
    ("normal", False),
    ("receipt", False),
    ("receipt", True),
    ("reclaim", False),
    ("reclaim", True),
    ("after_receipt", False),
    ("after_receipt", True),
    ("after_receipt_quiet", True),
])
def test_all_weekly_reward_flows_succeed_with_single_notification(scene, entry, flow, confirm):
    scene.flow = flow
    scene.confirm = confirm
    if flow == "after_receipt_quiet":
        # 先领普通奖励展示，关掉后弹助燃券上限，清理确认后不再弹第二份展示。
        scene.page = "points"

        orig_click = scene.auto.click_element.side_effect

        def click_with_partial(target, *args, **kwargs):
            if target == reward.ONE_KEY_RECEIVE and not scene.cleaned:
                scene.clicks.append((scene.page, target))
                scene.page = "partial"
                return True
            return orig_click(target, *args, **kwargs)

        scene.auto.click_element.side_effect = click_with_partial

    assert scene.run(entry) is True
    assert scene.page == "done"
    assert sum(target == "清理" for _, target in scene.clicks) == int(flow != "normal")
    assert sum(target == "确认" for _, target in scene.clicks) == int(confirm)
    assert sum(target == reward.ONE_KEY_RECEIVE for _, target in scene.clicks) == (2 if flow == "reclaim" else 1)
    if entry in ("builtin", "thirdparty"):
        assert scene.keys == ["esc"]
        assert sum(call.args[0] == "模拟宇宙奖励已领取" for call in scene.notify.call_args_list) == 1
    else:
        assert scene.notify.call_count == 1
    reward.save_error_screenshot.assert_not_called()


def test_normal_reward_remaining_button_still_succeeds(scene):
    """Issue #1568：正常奖励已弹出并关闭后，不因其它满额档位保留按钮而判失败。"""
    scene.flow = "normal"
    scene.fault = "remaining_button"
    assert scene.run("direct") is True
    assert scene.notify.call_count == 1
    reward.save_error_screenshot.assert_not_called()


@pytest.mark.parametrize("fault", ("other_cap_toast", "other_limit", "missing_cleanup", "persistent_limit", "unknown_confirm", "missing_confirm", "persistent_confirm", "reclaim_stalls"))
def test_unhandled_reward_failure_is_bounded_and_never_loops(scene, fault):
    scene.flow = "reclaim" if fault == "reclaim_stalls" else "receipt"
    scene.confirm = fault in ("missing_confirm", "persistent_confirm")
    scene.fault = fault
    assert scene.run("direct") is False
    assert sum(target == "清理" for _, target in scene.clicks) <= 1
    assert sum(target == "确认" for _, target in scene.clicks) <= 1
    if fault in ("other_cap_toast", "other_limit"):
        assert not any(target == "清理" for _, target in scene.clicks)
    if fault == "unknown_confirm":
        assert not any(target == "确认" for _, target in scene.clicks)
    assert scene.notify.call_count == 0
    reward.save_error_screenshot.assert_called_once()


def test_no_one_key_receive_button_returns_false_without_error(scene):
    scene.fault = "no_button"
    assert scene.run("direct") is False
    assert scene.notify.call_count == 0
    reward.save_error_screenshot.assert_not_called()


def test_stop_and_fatal_errors_propagate(scene):
    reward.pause_ctl.checkpoint.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        scene.run("direct")

    reward.pause_ctl.checkpoint.side_effect = None
    scene.fault = "window_lost"
    scene.flow = "limit"
    with pytest.raises(GameWindowLost):
        scene.run("direct")


def test_divergent_keeps_match_result_and_checks_score_after_reward_failure(scene, monkeypatch):
    task = divergent.DivergentUniverse()
    task.run = Mock(return_value=True)
    task.process_ornament = Mock()
    monkeypatch.setattr(divergent, "claim_weekly_reward", Mock(side_effect=RuntimeError("领奖识别失败")))
    monkeypatch.setattr(divergent.Date, "is_next_mon_x_am", lambda *args: True)
    scene.auto.get_single_line_text.return_value = "18000/18000"
    assert task.start()
    scene.config.save_timestamp.assert_called_once_with("weekly_divergent_timestamp")
    task.process_ornament.assert_not_called()


def test_divergent_takeover_finishes_like_a_normal_run(scene, monkeypatch):
    scene.flow = "normal"
    task = divergent.DivergentUniverse()
    task.run = Mock()
    task.loop = Mock(return_value=True)
    monkeypatch.setattr(divergent.Date, "is_next_mon_x_am", lambda *args: True)
    scene.auto.get_single_line_text.return_value = "18000/18000"
    assert task.start(resume=True)
    task.run.assert_not_called()
    task.loop.assert_called_once_with()
    assert scene.page == "done" and scene.keys == ["esc"]
    scene.config.save_timestamp.assert_called_once_with("weekly_divergent_timestamp")


def test_universe_attempts_ornament_after_confirmed_reward_exit_fails(scene, monkeypatch):
    scene.config.universe_bonus_enable = True
    monkeypatch.setattr(scene.auto, "press_key", Mock(side_effect=OSError("退出积分页失败")))
    ornament = Mock()
    monkeypatch.setattr(universe.Universe, "process_ornament", ornament)
    universe.Universe.get_reward("divergent")
    ornament.assert_called_once_with()
    assert any(call.args[0] == "模拟宇宙奖励已领取" for call in scene.notify.call_args_list)


def test_universe_keeps_match_completion_when_reward_is_unreadable(scene, monkeypatch):
    monkeypatch.setattr(universe, "claim_weekly_reward", Mock(side_effect=RuntimeError("领奖识别失败")))
    universe.Universe.finalize_simulation(True, "universe")
    scene.config.save_timestamp.assert_called_once_with("universe_timestamp")
    scene.notify.assert_called_once_with("模拟宇宙已完成", universe.NotificationLevel.ALL)
