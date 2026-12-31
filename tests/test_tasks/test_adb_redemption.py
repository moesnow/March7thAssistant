from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.content_visibility import Visibility
from module.game.adb_transport import AdbError
from module.settings_registry import find_setting
from tasks.daily import redemption
from utils.pause import RunStopRequested
from utils.tasks import task_is_supported


class ExchangeUI:
    """按界面推进的兑换窗口；漏读只影响识别，不能再次提交兑换。"""

    def __init__(self, outcomes, *, permission=False, input_delay=1, result_delay=1, stop=False):
        self.outcomes = outcomes
        self.permission = permission
        self.input_delay = input_delay
        self.result_delay = result_delay
        self.stop = stop
        self.index = -1
        self.page = "menu"
        self.pastes = []
        self.submits = []
        self.keys = []
        self.polls = 0
        self.input_polls = 0
        self.permission_clicks = 0

    def change_to(self, target):
        assert target == "redemption"
        self.index += 1
        self.page = "input"
        self.polls = self.input_polls = 0

    def find_element(self, target, kind, *args, **kwargs):
        if isinstance(target, str) and target.endswith("confirm.png"):
            return ((490, 447), (790, 493)) if self.page in ("input", "result") else None
        if isinstance(target, str) and target.endswith("clear.png"):
            # PC 内部 find_element 的多次截图在这里一并模拟。
            self.input_polls += kwargs.get("max_retries", 1)
            if self.page == "input" and not self.permission and self.input_polls >= self.input_delay:
                return ((1000, 330), (1020, 350))
            return None
        if target == redemption.CLIPBOARD_PROMPT:
            return self.permission and self.index in self.pastes
        if target == "兑换提示":
            return self.page == "result" and self.outcomes[self.index] == "兑换成功"
        assert target[0] in ("兑换成功", "兑换码已过期")
        if self.stop and self.page == "result":
            raise RunStopRequested()
        if self.page != "result":
            return False
        self.polls += 1
        if self.polls >= self.result_delay and self.outcomes[self.index]:
            # 1280×720 实机：成功文字在弹窗正文，已使用等错误在输入框下方的提示条。
            outcome = self.outcomes[self.index]
            if outcome not in target:
                return False
            box = (577, 315, 705, 345) if outcome == "兑换成功" else (577, 433, 705, 457)
            x, y, width, height = kwargs.get("crop", (0, 0, 1, 1))
            if not (x * 1280 <= box[0] and y * 720 <= box[1]
                    and (x + width) * 1280 >= box[2] and (y + height) * 720 >= box[3]):
                return False
            self.matched_text = self.outcomes[self.index]
            return True
        return False

    def click_element(self, target, kind, *args, **kwargs):
        if isinstance(target, str) and target.endswith("paste.png"):
            self.pastes.append(self.index)
        elif target == "粘贴":
            assert self.permission
            self.permission = False
            self.permission_clicks += 1
        elif isinstance(target, str) and target.endswith("confirm.png") and self.page == "input":
            self.submits.append(self.index)
            self.page = "result"
        else:
            assert target in ("确认", "取消") or target.endswith("confirm.png")
            self.page = "menu"
        return True

    def press_key(self, key):
        self.keys.append(key)
        self.page = "menu"

    def click_element_with_pos(self, coordinates):
        assert coordinates == ((490, 447), (790, 493))
        target = "./assets/images/zh_CN/base/confirm.png" if self.page == "input" else "确认"
        return self.click_element(target, "text")

    def check_screen(self, target):
        assert target in ("menu", "redemption")
        return self.page == ("input" if target == "redemption" else target)

    def wait_for_screen_change(self, target):
        assert target == self.page == "menu"


def install(monkeypatch, backend, outcomes, **options):
    config = SimpleNamespace(control_backend=backend, already_used_codes=[], redemption_code=["CODE1", "CODE2"])
    config.set_value = lambda key, value: setattr(config, key, list(value))
    ui = ExchangeUI(outcomes, **options)
    game = Mock()
    if backend == "netease":
        game.copy.return_value = True
        ui.screenshot = Mock()
        from module.ocr import ocr
        monkeypatch.setattr(ocr, "recognize_multi_lines", lambda _: [(None, (game.copy.call_args.args[0], 1.0))])
    mail = Mock(side_effect=RuntimeError("邮件暂时不可用"))
    monkeypatch.setattr(redemption, "cfg", config)
    monkeypatch.setattr(redemption, "auto", ui)
    monkeypatch.setattr(redemption, "screen", ui)
    monkeypatch.setattr(redemption, "get_game_controller", lambda: game)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(redemption, "time", SimpleNamespace(
        sleep=lambda seconds: setattr(clock, "now", clock.now + seconds), monotonic=lambda: clock.now,
    ))
    monkeypatch.setattr("tasks.reward.start_specific", mail)
    monkeypatch.setattr("tasks.touch.rewards.claim_mail", mail)
    if backend == "local" and redemption.sys.platform == "win32":
        monkeypatch.setattr("utils.registry.star_rail_setting.get_server_by_registry", lambda: "cn")
    return config, ui, game, mail


@pytest.mark.parametrize("backend", ["local", "cloud", "adb", "netease"])
@pytest.mark.parametrize("outcome", ["兑换成功", "兑换码已过期", "无效的兑换码", "兑换码已被使用", "已使用过同类型兑换码", None])
def test_shared_batch_keeps_confirmed_outcomes_and_never_resubmits(monkeypatch, backend, outcome):
    cfg, ui, game, mail = install(monkeypatch, backend, [outcome, "兑换成功"], input_delay=3, result_delay=4)
    assert redemption.Redemption.start() is (outcome is not None)
    assert cfg.already_used_codes == (["CODE2"] if outcome is None else ["CODE1", "CODE2"])
    assert ui.pastes == ui.submits == [0, 1]
    assert game.copy.call_count == 2
    mail.assert_called_once()
    if backend in ("adb", "netease"):
        assert ui.keys == []


def test_batch_reports_how_many_codes_got_each_result(monkeypatch):
    install(monkeypatch, "adb", ["兑换码已被使用", "兑换成功"])
    summary = Mock()
    assert redemption.Redemption.start(on_summary=summary)
    summary.assert_called_once_with("兑换成功 1 个，兑换码已被使用 1 个")


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_touch_accepts_first_clipboard_prompt_without_pasting_twice(monkeypatch, backend):
    cfg, ui, _, _ = install(monkeypatch, backend, ["兑换成功"], permission=True)
    assert redemption.Redemption.start(["中文兑换码"])
    assert ui.permission_clicks == 1
    assert ui.pastes == ui.submits == [0]
    assert cfg.already_used_codes == ["中文兑换码"]


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_failed_clipboard_does_not_paste_the_previous_code(monkeypatch, backend):
    cfg, ui, game, _ = install(monkeypatch, backend, [None, "兑换成功"])
    game.copy.side_effect = [False, True]
    assert redemption.Redemption.start() is False
    assert ui.pastes == ui.submits == [1]
    assert cfg.already_used_codes == ["CODE2"]


@pytest.mark.parametrize("backend", ["local", "cloud", "adb", "netease"])
@pytest.mark.parametrize("outcomes, expected", [
    (["兑换码已过期"] * 3, True),
    (["兑换码已被使用"] * 3, True),
    (["已使用过同类型兑换码"] * 3, True),
    (["无效的兑换码"] * 3, True),
    (["兑换码已过期", "兑换码已被使用", "无效的兑换码"], True),
    (["兑换码已过期", "已使用过同类型兑换码", "无效的兑换码"], True),
    (["兑换成功", "兑换码已过期", "兑换码已被使用"], True),
    (["兑换成功", None, "兑换码已过期"], False),
    (["兑换码已过期", None, "兑换码已被使用"], False),
    (["已使用过同类型兑换码", None, "兑换码已被使用"], False),
    ([None] * 3, False),
])
def test_batch_completion_depends_on_confirmed_results_not_new_rewards(monkeypatch, backend, outcomes, expected):
    cfg, ui, _, mail = install(monkeypatch, backend, outcomes)
    codes = ["CODE1", "CODE2", "CODE3"]
    assert redemption.Redemption.start(codes) is expected
    assert cfg.already_used_codes == [code for code, outcome in zip(codes, outcomes) if outcome]
    assert ui.pastes == ui.submits == [0, 1, 2]
    assert mail.call_count == (1 if "兑换成功" in outcomes else 0)


@pytest.mark.parametrize("backend", ["local", "cloud", "adb", "netease"])
def test_previous_history_does_not_hide_this_runs_unconfirmed_results(monkeypatch, backend):
    cfg, _, _, _ = install(monkeypatch, backend, [None, None])
    cfg.already_used_codes = cfg.redemption_code.copy()
    assert redemption.Redemption.start() is False


def test_unavailable_clipboard_fails_only_the_redemption_step(monkeypatch):
    cfg, ui, game, _ = install(monkeypatch, "adb", [None])
    game.copy.side_effect = AdbError("unsupported", "剪贴板不可用")
    assert redemption.Redemption.start(["CODE1"]) is False
    assert not cfg.already_used_codes and not ui.pastes


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_persistent_input_failure_is_bounded_and_the_next_code_continues(monkeypatch, backend):
    cfg, ui, _, _ = install(monkeypatch, backend, [None, None], input_delay=100)
    assert redemption.Redemption.start() is False
    assert ui.pastes == [0, 1] and not ui.submits and ui.input_polls == 6
    assert not cfg.already_used_codes and not ui.keys


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_user_stop_propagates_without_dismiss_or_next_code(monkeypatch, backend):
    cfg, ui, game, mail = install(monkeypatch, backend, [None, "兑换成功"], stop=True)
    with pytest.raises(RunStopRequested):
        redemption.Redemption.start()
    assert ui.submits == [0] and ui.page == "result"
    assert game.copy.call_count == 1
    assert not cfg.already_used_codes and not mail.called


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_touch_automatic_fetch_uses_cn_server_and_leaves_unknown_codes_for_next_time(monkeypatch, backend):
    cfg, _, _, _ = install(monkeypatch, backend, ["兑换码已过期", None])
    fetch = Mock(return_value=["CODE1", "CODE2"])
    monkeypatch.setattr(redemption, "valid_codes_for_server", fetch)
    assert redemption.Redemption.get() is False
    fetch.assert_called_once_with("cn")
    assert cfg.already_used_codes == ["CODE1"]


@pytest.mark.parametrize("lines", [[], [(None, ("OLD", 1))], [(None, ("中文", 1)), (None, ("码", 1))]])
def test_netease_unknown_or_stale_text_is_never_submitted(monkeypatch, lines):
    from module.ocr import ocr
    cfg, ui, _, mail = install(monkeypatch, "netease", ["兑换成功"])
    read = Mock(return_value=lines)
    monkeypatch.setattr(ocr, "recognize_multi_lines", read)
    assert redemption.Redemption.start(["中文码"]) is False
    assert read.call_count == 3
    assert not ui.submits and ui.pastes == [0] and not mail.called
    assert ui.page == "menu" and not cfg.already_used_codes


def test_netease_lost_ack_does_not_submit_again_or_mark_as_used(monkeypatch):
    cfg, ui, _, _ = install(monkeypatch, "netease", ["兑换成功"])
    ui.click_element_with_pos = Mock(return_value=False)
    assert redemption.Redemption.start(["中文码"]) is False
    assert ui.pastes == [0] and not cfg.already_used_codes
    ui.click_element_with_pos.assert_called_once()


def test_netease_missing_clipboard_confirmation_never_pastes(monkeypatch):
    cfg, ui, game, _ = install(monkeypatch, "netease", ["兑换成功"])
    game.copy.return_value = None
    assert redemption.Redemption.start(["CODE1"]) is False
    assert not ui.pastes and not cfg.already_used_codes


def test_netease_expired_session_propagates(monkeypatch):
    from module.game.cloud_errors import WebCloudError
    cfg, ui, game, _ = install(monkeypatch, "netease", ["兑换成功"])
    game.copy.side_effect = WebCloudError("time_exhausted", "体验结束")
    with pytest.raises(WebCloudError, match="体验结束"):
        redemption.Redemption.start()
    game.copy.assert_called_once()
    assert not ui.pastes and not cfg.already_used_codes


def test_adb_global_client_fetches_global_server_codes(monkeypatch):
    cfg, _, _, _ = install(monkeypatch, "adb", ["兑换成功", "兑换成功"])
    cfg.adb_game_client = "global"
    cfg.already_used_codes = ["SHARED"]
    fetch = Mock(return_value=["SHARED", "GLOBAL1"])
    monkeypatch.setattr(redemption, "valid_codes_for_server", fetch)
    assert redemption.Redemption.get() is True
    fetch.assert_called_once_with("global")
    assert cfg.already_used_codes == ["SHARED", "global:SHARED", "global:GLOBAL1"]


def test_adb_global_start_stores_prefixed_keys_and_notifies_raw_codes(monkeypatch):
    cfg, _, _, _ = install(monkeypatch, "adb", ["兑换成功", "兑换码已过期"])
    cfg.adb_game_client = "global"
    notify = Mock()
    monkeypatch.setattr(redemption.notif, "notify", notify)
    assert redemption.Redemption.start(["STARRAILGIFT", "EXPIRED"], send_notification=True) is True
    assert cfg.already_used_codes == ["global:STARRAILGIFT", "global:EXPIRED"]
    notify.assert_called_once()
    assert "STARRAILGIFT" in notify.call_args.kwargs["content"]
    assert "global:" not in notify.call_args.kwargs["content"]


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_touch_catalog_opens_manual_and_automatic_redemption(backend):
    from module.content_samples import SampleConfig
    cfg = SampleConfig()
    cfg.set_values({"control_backend": backend, "ui_profile": "touch_720"})
    assert task_is_supported("redemption", cfg)
    visibility = Visibility.read(cfg)
    assert visibility.tool("redemption")
    assert visibility.setting(find_setting("reward_redemption_code_enable"))
    assert not task_is_supported("character_export", cfg)


def test_touch_navigation_reaches_redemption_and_returns_to_mail():
    from module.screen.screen import Screen
    navigator = object.__new__(Screen)
    navigator.__init__(config_path="assets/touch_720/screens.json", logger=Mock())
    assert navigator.find_shortest_path("main", "redemption") == ["main", "menu", "redemption"]
    assert navigator.find_shortest_path("redemption", "mail") == ["redemption", "menu", "mail"]


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_automatic_redemption_failure_keeps_later_independent_tasks(monkeypatch, backend):
    from module.content_samples import SampleConfig
    from tasks.base import task_steps
    from tasks.touch import rewards
    cfg = SampleConfig()
    cfg.set_values({"control_backend": backend, "reward_enable": True, "reward_redemption_code_enable": True,
                    "power_enable": False})
    monkeypatch.setattr(rewards, "cfg", cfg)
    monkeypatch.setattr(redemption.Redemption, "get", Mock(return_value=False))
    claim = Mock(return_value=True)
    training = Mock(return_value=True)
    monkeypatch.setattr(rewards, "claim", claim)
    monkeypatch.setattr(rewards.daily, "run", training)
    recover = Mock()
    monkeypatch.setattr(task_steps, "screen", recover)
    assert rewards.routine() is False
    claim.assert_called_once()
    training.assert_called_once()
    recover.change_to.assert_called_once_with("main", max_recursion=1)


@pytest.mark.parametrize("backend", ["local", "cloud", "adb", "netease"])
def test_same_type_redemption_code_is_confirmed_and_separated_from_timeouts(monkeypatch, backend):
    cfg, ui, _, mail = install(monkeypatch, backend, ["已使用过同类型兑换码", None])
    logger = Mock()
    summary = Mock()
    monkeypatch.setattr(redemption, "log", logger)

    assert redemption.Redemption.start(on_summary=summary) is False
    assert cfg.already_used_codes == ["CODE1"]
    assert ui.pastes == ui.submits == [0, 1]
    mail.assert_not_called()
    summary.assert_called_once_with("已使用过同类型兑换码 1 个")

    info_logs = [args[0] for args, _ in logger.info.call_args_list]
    warning_logs = [args[0] for args, _ in logger.warning.call_args_list]
    assert any("已使用过同类型兑换码" in msg and "CODE1" in msg for msg in info_logs)
    assert any("兑换结果检测超时" in msg and "CODE2" in msg for msg in warning_logs)
    assert not any("兑换结果检测超时" in msg and "CODE1" in msg for msg in warning_logs)
    assert any("仍有1个兑换码未确认结果，留待下次重试" in msg for msg in warning_logs)


def test_same_type_redemption_all_confirmed_completes_without_retry(monkeypatch):
    cfg, _, _, mail = install(monkeypatch, "cloud", ["已使用过同类型兑换码", "已使用过同类型兑换码"])
    logger = Mock()
    monkeypatch.setattr(redemption, "log", logger)
    fetch = Mock(return_value=["CODE1", "CODE2"])
    monkeypatch.setattr(redemption, "valid_codes_for_server", fetch)

    assert redemption.Redemption.get() is True
    assert cfg.already_used_codes == ["CODE1", "CODE2"]
    mail.assert_not_called()
    assert not logger.warning.called
    assert any("所有兑换码均已处理" in args[0] for args, _ in logger.info.call_args_list)

    # 手动批次也能按结果文案汇总同类型拒绝数量，并全部确认完成。
    install(monkeypatch, "local", ["已使用过同类型兑换码", "已使用过同类型兑换码"])
    summary = Mock()
    assert redemption.Redemption.start(on_summary=summary) is True
    summary.assert_called_once_with("已使用过同类型兑换码 2 个")

    # 再次自动获取时应跳过已确认的同类型兑换码，不再重复尝试。
    monkeypatch.setattr(redemption, "cfg", cfg)
    start_spy = Mock()
    monkeypatch.setattr(redemption.Redemption, "start", start_spy)
    assert redemption.Redemption.get() is True
    start_spy.assert_not_called()


@pytest.mark.parametrize("touch", [False, True])
def test_find_result_matches_same_type_message_in_ocr(monkeypatch, touch):
    from module.automation.automation import Automation

    engine = object.__new__(Automation)
    engine.logger = Mock()
    engine.screenshot_pos = (0, 0, 1280, 720)
    engine.screenshot_scale_factor = 1
    engine.matched_text = None
    crops = []

    def find_element(target, kind, *args, **kwargs):
        assert kind == "text"
        crop = kwargs.get("crop", (0, 0, 1, 1))
        crops.append((target, crop))
        x, y, w, h = (round(v * s) for v, s in zip(crop, (1280, 720, 1280, 720)))
        engine.screenshot_pos = (x, y, w, h)
        lines = [
            ("兑换码", (585, 242, 695, 268)),
            ("SAMPLECODE01", (300, 340, 460, 362)),
            ("已使用过同类型兑换码", (540, 433, 740, 457)),
        ]
        engine.ocr_result = [
            ([[l - x, t - y], [r - x, t - y], [r - x, b - y], [l - x, b - y]], (text, 0.99))
            for text, (l, t, r, b) in lines
            if x <= l < r <= x + w and y <= t < b <= y + h
        ]
        top_left, bottom_right = engine.find_text_element(target, kwargs.get("include", False), need_ocr=False)
        return (top_left, bottom_right) if top_left and bottom_right else None

    engine.find_element = find_element
    monkeypatch.setattr(redemption, "auto", engine)

    matched = redemption._find_result(touch)
    assert matched is not None
    assert engine.matched_text == "已使用过同类型兑换码"
    if touch:
        assert crops[-1] == (redemption.RESULTS[1:], redemption.TOUCH_ERROR)
