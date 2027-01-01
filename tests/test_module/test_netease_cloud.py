"""网易后端状态边界、触屏坐标、恢复与登录态隔离。"""
import base64
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import Mock
from threading import Event

from PIL import Image
import pytest

from module.game import netease_cloud as netease
from module.config.platform import get_control_backend, get_ui_profile
from module.connection_values import is_touch_device
from utils.tasks import supported_tasks, task_is_supported


@pytest.fixture
def controller(tmp_path):
    cfg = SimpleNamespace(get_value=lambda _key, default=None: default)
    result = netease.NeteaseCloudController(cfg)
    result._profile = tmp_path
    result._state = tmp_path / "state.json"
    yield result
    result.driver = None


def test_independent_backend_uses_touch_tasks():
    cfg = SimpleNamespace(control_backend="netease", ui_profile="pc_1080", cloud_game_enable=False)
    assert get_control_backend(cfg) == "netease"
    assert get_ui_profile(cfg).name == "touch_720"
    assert is_touch_device("netease")
    assert task_is_supported("daily", cfg)
    assert task_is_supported("power", cfg)
    assert task_is_supported("redemption", cfg)
    assert not task_is_supported("adb_check", cfg)
    adb = SimpleNamespace(control_backend="adb", ui_profile="touch_720")
    assert supported_tasks(cfg) == supported_tasks(adb)
    assert not task_is_supported("fight", cfg)


@pytest.mark.parametrize(("text", "status"), [
    ("剩余时长不足，请充值", "time_exhausted"),
    ("免费体验已经结束", "time_exhausted"),
    ("网络连接中断，请重新连接", "disconnected"),
    ("由于长时间不操作，已经自动退出", "disconnected"),
    ("您的操作过于频繁", "rate_limited"),
    ("正在排队，预计等待3分钟", "queue"),
    ("排队中，请稍候", "queue"),
    ("前面还有 18 位玩家", "queue"),
    ("预计等待时间：3 分钟", "queue"),
    ("请选择服务器\n正在为您排队", "queue"),
    ("开通会员免排队\n取消排队", "queue"),
    ("普通区免费时长已耗尽\n退出排队", "time_exhausted"),
    ("开通会员享免排队特权，立即开通", None),
    ("无需排队\n立即游玩", None),
    ("高峰期可能需要排队，是否继续？", None),
    ("请选择服务器\n普通区 预计等待3分钟\n马上游玩", None),
    ("目前可限时体验\n预计等待 10 分钟\n进入游戏", None),
    ("前面还有 3 个任务", None),
    ("剩余30分钟高配体验时长", None),
    ("您今日剩余免费时长不足2分钟，【菜单】开通会员无限畅玩！", None),
    ("您今日剩余免费时长不足1分钟", None),
    ("今日剩余免费时长不足0分钟", "time_exhausted"),
    ("游戏加载中，请稍等", None),
])
def test_distinguish_terminal_states_from_loading(text, status):
    assert netease.interruption(text) == status


def test_advertisement_is_not_a_duration_balance():
    assert netease.read_duration("购会员赠30分钟，每天30分钟免费") is None
    assert netease.read_duration("今日剩余30分钟免费时长") == 1800
    assert netease.read_duration("剩余1小时20分钟") == 4800


def test_unknown_or_zero_time_does_not_start_paid_play(controller):
    for text, code in (("会员不限时", "time_unknown"), ("今日剩余0分钟免费时长", "time_exhausted")):
        with pytest.raises(netease.NeteaseCloudError) as caught:
            controller._record_duration(text)
        assert caught.value.code == code


def test_less_than_one_minute_has_an_explicit_stop_reason(controller):
    with pytest.raises(netease.NeteaseCloudError, match="不足 1 分钟") as caught:
        controller._record_duration("普通区 今日剩余小于1分钟免费时长，0分钟限免时长")
    assert caught.value.code == "time_insufficient"
    assert controller._free_deadline is None


def test_server_selection_clicks_radio_and_reads_only_normal_time(controller, monkeypatch):
    controller.driver = Mock()
    radio = Mock()
    radio.get_attribute.side_effect = ["icon serve_select", "icon serve_select on"]
    row = Mock(text="普通区 今日剩余7分钟免费时长，0分钟限免时长")
    row.find_element.return_value = radio
    controller.driver.find_elements.return_value = [row]
    monkeypatch.setattr(controller, "_sleep", Mock())
    controller._select_normal_server()
    radio.click.assert_called_once()
    assert 415 <= controller._free_deadline - netease.time.monotonic() <= 420


def test_server_selection_requires_confirmed_radio(controller, monkeypatch):
    controller.driver = Mock()
    row = Mock(text="普通区 今日剩余7分钟免费时长")
    row.find_element.return_value.get_attribute.return_value = "icon serve_select"
    controller.driver.find_elements.return_value = [row]
    monkeypatch.setattr(controller, "_sleep", Mock())
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._select_normal_server()
    assert caught.value.code == "server_unavailable"
    assert controller._free_deadline is None


def test_exhausted_time_stops_capture_without_reconnect(controller, monkeypatch):
    controller.driver = Mock()
    controller._free_deadline = netease.time.monotonic() - 1
    reconnect = Mock()
    monkeypatch.setattr(controller, "_reconnect", reconnect)
    with pytest.raises(netease.NeteaseCloudError, match="时长"):
        controller.capture_frame()
    reconnect.assert_not_called()
    controller.driver.execute_cdp_cmd.assert_not_called()


def video_at(seconds, **overrides):
    return dict(x=0, y=0, w=1280, h=720, width=1280, height=720, scale=1,
                viewport=[1280, 720], ready=4, time=seconds) | overrides


def game_frame():
    frame = Image.new("RGB", (1280, 720))
    frame.paste("white", (400, 300, 800, 400))
    return frame


def test_video_stall_recovers_but_does_not_return_old_frame(controller, monkeypatch):
    controller.driver = Mock()
    controller._next_status = float("inf")
    controller._video_advanced = netease.time.monotonic() - 21
    controller._last_video_time = 10
    monkeypatch.setattr(controller, "_video", lambda: video_at(10))
    reconnect = Mock()
    monkeypatch.setattr(controller, "_reconnect", reconnect)
    assert controller.capture_frame() is False
    reconnect.assert_called_once()
    controller.driver.execute_cdp_cmd.assert_not_called()


def test_reconnect_budget_is_finite(controller):
    controller._reconnects = 2
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._reconnect()
    assert caught.value.code == "disconnected"


def test_touch_coordinates_map_to_video_rectangle(controller):
    controller.driver = Mock()
    controller.driver.execute_script.return_value = True
    controller._geometry = {"x": 20, "y": 10, "w": 1920, "h": 1080}
    controller._touch("down", 640, 360)
    method, args = controller.driver.execute_cdp_cmd.call_args.args
    assert method == "Input.dispatchTouchEvent"
    assert args["touchPoints"] == [{"x": 980, "y": 550, "id": 0}]
    controller._touch("up")
    assert controller.driver.execute_cdp_cmd.call_args.args[1] == {"type": "touchEnd", "touchPoints": []}


def test_failed_swipe_releases_touch(controller, monkeypatch):
    controller.driver = Mock()
    controller.driver.execute_script.return_value = True
    controller._geometry = {"x": 0, "y": 0, "w": 1920, "h": 1080}
    monkeypatch.setattr(controller, "_health", lambda: True)
    monkeypatch.setattr(controller, "_sleep", Mock(side_effect=RuntimeError("stop")))
    with pytest.raises(RuntimeError, match="stop"):
        controller.send_input("swipe", points=[[100, 100], [200, 200]], duration_ms=100)
    assert not controller._touch_down
    assert controller.driver.execute_cdp_cmd.call_args.args[1]["type"] == "touchEnd"


def test_obstructed_touch_does_not_dispatch_to_web_overlay(controller):
    controller.driver = Mock()
    controller.driver.execute_script.return_value = False
    controller._geometry = {"x": 0, "y": 0, "w": 1920, "h": 1080}
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._touch("down", 5, 247)
    assert caught.value.code == "input_obstructed"
    controller.driver.execute_cdp_cmd.assert_not_called()
    assert not controller._touch_down


def test_touch_release_is_allowed_when_overlay_appears(controller):
    controller.driver = Mock()
    controller._touch_down = True
    controller._touch("up")
    controller.driver.execute_script.assert_not_called()
    assert controller.driver.execute_cdp_cmd.call_args.args[1] == {"type": "touchEnd", "touchPoints": []}
    assert not controller._touch_down


def test_capture_normalizes_and_crops(controller, monkeypatch):
    image = Image.new("RGB", (1280, 720), "black")
    image.paste("red", (320, 180, 960, 540))
    data = BytesIO()
    image.save(data, format="PNG")
    controller.driver = Mock()
    controller.driver.execute_cdp_cmd.return_value = {"data": base64.b64encode(data.getvalue()).decode()}
    controller._geometry = {"x": 320, "y": 180, "w": 640, "h": 360}
    monkeypatch.setattr(controller, "_health", lambda: True)
    frame, position, scale = controller.capture_frame((.5, .5, .25, .25))
    assert frame.size == (320, 180)
    assert position == (640, 360, 320, 180)
    assert frame.getpixel((0, 0)) == (255, 0, 0)
    assert frame.getpixel((319, 179)) == (255, 0, 0)
    assert "clip" not in controller.driver.execute_cdp_cmd.call_args.args[1]
    assert scale == 1


def test_state_import_ignores_unrelated_origins(controller, tmp_path):
    source = tmp_path / "import.json"
    source.write_text(json.dumps({"cookies": [
        {"name": "a", "value": "test-cookie-only", "domain": ".163.com", "path": "/"},
        {"name": "b", "value": "test-cookie-only", "domain": "example.com", "path": "/"},
    ], "origins": [
        {"origin": "https://cg.163.com", "localStorage": [{"name": "NCG-token", "value": "test-token-only"}]},
        {"origin": "https://example.com", "localStorage": []},
    ]}), encoding="utf-8")
    controller.cfg = SimpleNamespace(get_value=lambda key, default=None: str(source) if key == "netease_cloud_state_path" else default)
    controller.driver = Mock(current_url="https://cg.163.com/")
    controller.driver.execute_script.return_value = True
    controller._import_state()
    cookies = controller.driver.execute_cdp_cmd.call_args.args[1]["cookies"]
    assert [item["domain"] for item in cookies] == [".163.com"]
    controller.driver.execute_script.assert_called_once()
    controller.driver.get.assert_not_called()


def test_state_import_stops_before_reading_data_on_other_sites(controller, tmp_path):
    controller.driver = Mock(current_url="https://example.org/")
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._apply_state(tmp_path / "missing.json")
    assert caught.value.code == "unexpected_origin"
    controller.driver.execute_cdp_cmd.assert_not_called()
    controller.driver.execute_script.assert_not_called()


def entry_clock(controller, monkeypatch, *, queue_timeout=10):
    clock = [0]
    monkeypatch.setattr(netease.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(controller, "_sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(controller, "_mode", Mock())
    monkeypatch.setattr(controller, "_dismiss_overlays", Mock())
    controller.cfg = SimpleNamespace(get_value=lambda key, default=None: queue_timeout if key == "netease_cloud_queue_timeout" else default)
    controller.driver = Mock(current_url="https://cg.163.com/run.html")
    return clock


@pytest.mark.parametrize("url", ["https://example.org/run.html", "https://cg.163.com/", "https://cg.163.com/run.html.fake"])
def test_clipboard_code_never_sent_outside_player(controller, monkeypatch, url):
    entry_clock(controller, monkeypatch)
    controller.driver.current_url = url
    monkeypatch.setattr(controller, "_health", lambda: True)
    assert controller.copy("TEST") is False
    controller.driver.execute_script.assert_not_called()


@pytest.mark.parametrize("text", ["", "x\ny", None, "CODE;1", "a" * 65])
def test_clipboard_rejects_invalid_code_before_dispatch(controller, text):
    controller.driver = Mock()
    assert controller.copy(text) is False
    controller.driver.execute_script.assert_not_called()


def test_clipboard_needs_new_echo_and_its_disappearance(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch)
    monkeypatch.setattr(controller, "_health", lambda: True)
    run = controller.driver.execute_script
    run.side_effect = lambda *args: "sent" if len(args) == 2 else "clear"
    assert controller.copy("CODE1") is False
    assert 4 <= clock[0] < 4.5
    assert sum(len(call.args) == 2 for call in run.call_args_list) == 1
    run.side_effect = ["echo", "sent", "clear", "echo", "clear"]
    assert controller.copy("CODE2") is False  # 写入前就存在的提示
    assert controller.copy("CODE3") is True


def test_clipboard_aborts_on_deadline_reconnect_or_expiration(controller, monkeypatch):
    from module.automation.input_base import limit_input_deadline

    entry_clock(controller, monkeypatch)
    run = controller.driver.execute_script
    run.return_value = "sent"
    with monkeypatch.context() as patch:
        health = Mock(side_effect=[True, True, False])
        patch.setattr(controller, "_health", health)
        with limit_input_deadline(.1):
            assert controller.copy("FIRST") is False
        assert controller.copy("SECOND") is False
    assert run.call_count == 2
    controller._free_deadline = 0
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller.copy("THIRD")
    assert caught.value.code == "time_exhausted"
    assert run.call_count == 2


def test_server_choice_with_queue_advert_can_enter_normal_server(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch, queue_timeout=2)
    controller.driver.current_url = "https://cg.163.com/"
    server = "请选择服务器\n高配会员免排队\n普通区 预计等待 3 分钟\n马上游玩"
    monkeypatch.setattr(controller, "_text", lambda: server if clock[0] < 1 else "游戏加载中")
    select = Mock()
    monkeypatch.setattr(controller, "_select_normal_server", select)

    def start(label):
        assert label == "马上游玩"
        controller.driver.current_url = "https://cg.163.com/run.html"
        return True

    monkeypatch.setattr(controller, "_click", start)
    monkeypatch.setattr(controller, "_video_ready", lambda: True)
    controller._enter(deadline=5)
    select.assert_called_once_with()
    controller._mode.assert_called_once_with(True)
    assert clock[0] < 2


def test_queue_has_its_own_budget_and_leaves_time_for_player(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch)
    monkeypatch.setattr(controller, "_text", lambda: "正在排队" if clock[0] < 9 else "游戏加载中")
    monkeypatch.setattr(controller, "_video", lambda: video_at(clock[0]))
    monkeypatch.setattr(controller, "_capture_video", lambda _: game_frame())
    controller._enter(deadline=5)
    assert 12 <= clock[0] < 14
    controller._mode.assert_called_once_with(True)


def test_entry_waits_for_landscape_and_ignores_black_video_with_network_badge(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch)
    monkeypatch.setattr(controller, "_text", lambda: "")
    monkeypatch.setattr(controller, "_video", lambda: video_at(clock[0], w=405) if clock[0] == 2 else video_at(clock[0]))
    black = Image.new("RGB", (1280, 720))
    black.paste("white", (2, 5, 240, 20))
    capture = Mock(side_effect=[black, game_frame()])
    monkeypatch.setattr(controller, "_capture_video", capture)
    controller._enter(deadline=10)
    assert clock[0] == 7
    assert controller._geometry["time"] == 7


@pytest.mark.parametrize("wrong", [
    dict(x=-196.5, y=664, w=349, h=620, viewport=[1284, 620]),
    dict(x=1), dict(height=1280, width=720), dict(scale=1.2), dict(h=0), dict(viewport=[1284, 620]),
])
def test_bad_geometry_stops_input_and_expires(controller, monkeypatch, wrong):
    clock = entry_clock(controller, monkeypatch)
    controller._geometry = video_at(0)
    monkeypatch.setattr(controller, "_text", lambda: "")
    monkeypatch.setattr(controller, "_video", lambda: video_at(clock[0], **wrong))
    assert controller.send_input("tap", x=100, y=100) is False
    assert controller._geometry is None
    clock[0] += 12
    with pytest.raises(netease.NeteaseCloudError, match="显示") as caught:
        controller.capture_frame()
    assert caught.value.code == "video_geometry"
    controller._mode.assert_called_once_with(True)
    controller.driver.execute_cdp_cmd.assert_not_called()


def test_runtime_layout_repair_waits_for_new_stable_frames(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch)
    monkeypatch.setattr(controller, "_text", lambda: "")
    monkeypatch.setattr(controller, "_capture_video", lambda _: game_frame())
    monkeypatch.setattr(controller, "_video", lambda: video_at(clock[0], w=349, h=620)
                        if clock[0] == 0 else video_at(clock[0]))
    for _ in range(4):
        assert controller.capture_frame() is False
        clock[0] += 1
    assert controller.capture_frame()[0].size == (1280, 720)
    assert controller._repair_started is None


def test_reconnect_checks_same_geometry_and_content(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch)
    monkeypatch.setattr(controller, "_text", lambda: "")
    monkeypatch.setattr(controller, "_video", lambda: video_at(clock[0], height=1280)
                        if clock[0] < 8 else video_at(clock[0]))
    monkeypatch.setattr(controller, "_capture_video", lambda _: game_frame())
    controller._reconnect()
    assert clock[0] == 11
    assert controller._geometry["time"] == 11
    controller.driver.refresh.assert_called_once()


def test_queue_timeout_accumulates_across_loading_fluctuations(controller, monkeypatch):
    clock = entry_clock(controller, monkeypatch, queue_timeout=5)
    monkeypatch.setattr(controller, "_text", lambda: "正在排队" if clock[0] < 2 or clock[0] >= 4 else "游戏加载中")
    monkeypatch.setattr(controller, "_video", lambda: None)
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._enter(deadline=30)
    assert caught.value.code == "queue_timeout" and clock[0] == 7


def test_headless_missing_login_stops_without_pressing_login_buttons(controller, monkeypatch):
    entry_clock(controller, monkeypatch)
    controller.driver.current_url = "https://cg.163.com/"
    controller.driver.execute_script.return_value = ""
    controller.driver.find_elements.return_value = []
    monkeypatch.setattr(controller, "_text", lambda: "登录")
    click = Mock()
    monkeypatch.setattr(controller, "_click", click)
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller._enter(deadline=5)
    assert caught.value.code == "login_required"
    click.assert_not_called()


def test_login_prepare_cancellation_closes_browser(controller, monkeypatch):
    cancel = Event()
    cancel.set()
    monkeypatch.setattr(controller, "_open_browser", Mock())
    close = Mock()
    monkeypatch.setattr(controller, "close", close)
    controller.prepare_login(cancel, Mock())
    close.assert_called_once()
    assert controller._cancel is None


def test_driver_errors_do_not_expose_url_or_state(controller):
    controller.driver = Mock()
    controller.driver.execute_script.side_effect = netease.WebDriverException("sensitive-player-url-and-token")
    with pytest.raises(netease.NeteaseCloudError) as caught:
        controller.capture_frame()
    assert caught.value.code == "browser_error"
    assert "sensitive-player" not in str(caught.value)


def test_invalid_desktop_viewport_stops_before_navigation(controller, monkeypatch):
    driver = Mock(current_url="about:blank")
    driver.execute_script.return_value = [1284, 620]
    monkeypatch.setenv("MARCH7TH_BROWSER_PATH", "chrome")
    monkeypatch.setattr(netease.webdriver, "Chrome", Mock(return_value=driver))
    with pytest.raises(netease.NeteaseCloudError, match="1284") as caught:
        controller.start_game_process()
    assert caught.value.code == "video_geometry"
    driver.get.assert_not_called()
    driver.quit.assert_called_once()


def test_published_browser_is_reused_without_official_settings(controller, tmp_path, monkeypatch):
    from module.game.cloud import CloudGameController
    binary, driver = tmp_path / "chrome", tmp_path / "chromedriver"
    binary.touch()
    driver.touch()
    monkeypatch.delenv("MARCH7TH_BROWSER_PATH", raising=False)
    monkeypatch.delenv("MARCH7TH_DRIVER_PATH", raising=False)
    monkeypatch.setattr(CloudGameController, "_get_integrated_browser_path", staticmethod(lambda: str(binary)))
    monkeypatch.setattr(CloudGameController, "_get_integrated_driver_path", staticmethod(lambda: str(driver)))
    create = Mock(return_value=Mock(current_url="about:blank"))
    create.return_value.execute_script.return_value = [1280, 720]
    monkeypatch.setattr(netease.webdriver, "Chrome", create)
    monkeypatch.setattr(netease, "Service", lambda executable_path: SimpleNamespace(path=executable_path))
    controller._open_browser()
    assert create.call_args.kwargs["options"].binary_location == str(binary)
    assert "--window-size=1280,720" in create.call_args.kwargs["options"].arguments
    assert create.call_args.kwargs["service"].path == str(driver)
    controller.close()


def test_container_overrides_match_provider_and_preserve_stored_config(monkeypatch):
    from module.config.config import Config
    from module.connection_values import resolve_effective_backend
    config = object.__new__(Config)
    config.config = {"control_backend": "cloud", "cloud_game_enable": True, "ui_profile": "pc_1080",
                     "netease_cloud_state_path": None, "netease_cloud_start_timeout": 180,
                     "netease_cloud_queue_timeout": 600}
    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    for key, value in {"CONTROL_BACKEND": "netease", "UI_PROFILE": "touch_720",
                       "NETEASE_CLOUD_STATE_PATH": "/run/secrets/netease-state.json",
                       "NETEASE_CLOUD_START_TIMEOUT": "120", "NETEASE_CLOUD_QUEUE_TIMEOUT": "60"}.items():
        monkeypatch.setenv("MARCH7TH_" + key, value)
    assert get_control_backend(config) == "netease" and get_ui_profile(config).name == "touch_720"
    assert config.cloud_game_enable is False
    assert config.netease_cloud_state_path == "/run/secrets/netease-state.json"
    assert config.netease_cloud_start_timeout == 120 and config.netease_cloud_queue_timeout == 60
    assert resolve_effective_backend("local", False, include_desktop_twin=False) == "netease"
    assert config.config["control_backend"] == "cloud" and config.config["netease_cloud_state_path"] is None
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "1")
    assert get_control_backend(config) == "local"
    assert resolve_effective_backend("cloud", True) == "local"


def test_automation_no_frame_reports_netease_instead_of_adb(monkeypatch):
    from module.automation import automation
    config = SimpleNamespace(control_backend="netease", ui_profile="touch_720", cloud_game_enable=False)
    monkeypatch.setattr(automation, "cfg", config)
    monkeypatch.setattr(automation.Screenshot, "take_screenshot", lambda *_args, **_kwargs: False)
    auto = object.__new__(automation.Automation)
    auto.window_title, auto.logger, auto.input_handler = "game", Mock(), None
    with automation.screenshot_retry_timeout(0), pytest.raises(netease.NeteaseCloudError, match="网易") as caught:
        auto.take_screenshot()
    assert caught.value.code == "frame_timeout"
