"""启动和后续导航共用真实 Screen，不因云画面的背景与压缩差异分叉。"""
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
from PIL import Image
import psutil
import pytest

from module.automation.automation import Automation
from module.automation.input_base import begin_input_dispatch
from module.game.adb_transport import AdbError
from module.screen.screen import Screen
from utils.pause import RunStopRequested


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def startup_game(monkeypatch):
    startup = importlib.import_module("module.game.adb_ready")
    cloud = importlib.import_module("module.game.adb_cloud")
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    monkeypatch.setattr(startup, "log", Mock())
    monkeypatch.setattr(cloud, "log", Mock())

    def build(*, state="title", cloud_client=True):
        config = SimpleNamespace(control_backend="adb", ui_profile="touch_720")
        monkeypatch.setattr(screen_module, "cfg", config)
        monkeypatch.setattr(automation_module, "cfg", config)
        nav = object.__new__(Screen)
        nav.__init__(ROOT / "assets/touch_720/screens.json", Mock())
        nav.screen_map = {
            key: value for key, value in nav.screen_map.items()
            if key in ("main", "menu", "redemption", "monthly_card")
        }
        auto = object.__new__(Automation)
        auto.logger, auto.img_cache = Mock(), {}
        auto._is_debug_enabled = lambda: False
        game = SimpleNamespace(
            now=100.0, state=state, samples=0, auto_samples=0, inputs=[], messages=[],
            blank_frames=0, menu_delay=0.0, lost_menu_ack=False, stopped=False,
            on_capture=None, on_wait=None, stop_on_auto_sample=None,
        )
        clock = SimpleNamespace(monotonic=lambda: game.now)

        def checkpoint():
            if game.stopped:
                raise RunStopRequested()

        def sleep(seconds):
            game.now += seconds
            if game.on_wait:
                game.on_wait()

        clock.sleep = sleep
        for module in (startup, cloud, screen_module, automation_module):
            monkeypatch.setattr(module, "time", clock)
        monkeypatch.setattr(screen_module.pause_ctl, "checkpoint", checkpoint)
        monkeypatch.setattr(screen_module.pause_ctl, "check_stop", checkpoint)

        main = cv2.imread(str(ROOT / "assets/touch_720/images/screen/main.png"))
        # 复现：背景变亮且串流偏糊，普通匹配低于 0.88，图标内部仍约 0.876。
        blurred_main = main.copy()
        blurred_main[:3, :] = blurred_main[-3:, :] = 250
        blurred_main[:, :3] = blurred_main[:, -3:] = 250
        blurred_main = cv2.GaussianBlur(blurred_main, (5, 5), 1.07)

        def frame():
            checkpoint()
            game.samples += 1
            assert game.samples <= 100, "离线启动或导航没有按预算结束"
            game.now += 0.05
            if game.on_capture:
                game.on_capture()
            if game.state in ("loading", "opening_menu") and game.now >= game.ready_at:
                game.state = "main" if game.state == "loading" else "menu"
            image = Image.new("RGB", (1280, 720), (250, 250, 250))
            if game.blank_frames:
                game.blank_frames -= 1
                return image
            if game.state == "main":
                image.paste(Image.fromarray(blurred_main[:, :, ::-1]), (15, 50))
            elif game.state in ("start_game", "title", "menu", "dropdown", "redemption"):
                asset, point = {
                    "start_game": ("start_game", (570, 505)),
                    "title": ("click_enter", (590, 650)), "menu": ("menu", (1120, 70)),
                    "dropdown": ("menu", (1120, 70)), "redemption": ("redemption", (600, 210)),
                }[game.state]
                with Image.open(ROOT / f"assets/touch_720/images/screen/{asset}.png") as icon:
                    image.paste(icon, point)
            return image

        def capture_frame(**_kwargs):
            image = frame()
            return image, (0, 0, 1280, 720), 1

        def capture(crop=(0, 0, 1, 1), *_args, **_kwargs):
            game.auto_samples += 1
            image = frame()
            if game.stop_on_auto_sample == game.auto_samples:
                game.stopped = True
            x, y, width, height = [round(v * size) for v, size in zip(crop, (1280, 720, 1280, 720))]
            auto.screenshot = image.crop((x, y, x + width, y + height))
            auto.screenshot_pos, auto.screenshot_scale_factor = (x, y, width, height), 1
            return auto.screenshot, auto.screenshot_pos, 1

        def tap(x, y):
            checkpoint()
            if not begin_input_dispatch(game.now):
                return False
            game.inputs.append((game.state, (x, y)))
            if game.state == "start_game":
                assert 570 <= x <= 730 and 505 <= y <= 545
                game.state = "title"
            elif game.state == "title":
                assert 590 <= x <= 690 and 650 <= y <= 680
                game.state, game.ready_at = "loading", game.now + 0.7
            elif game.state == "main":
                assert 15 <= x <= 48 and 50 <= y <= 82
                game.state, game.ready_at = "opening_menu", game.now + game.menu_delay
                return not game.lost_menu_ack
            elif game.state == "menu":
                assert abs(x - 1140) < 2 and abs(y - 86) < 2
                game.state = "dropdown"
            elif game.state == "dropdown":
                game.state = "redemption"
            else:
                raise AssertionError(f"不应对 {game.state} 下发点击")
            return True

        def recognize(_pixels):
            if game.state == "dropdown":
                return [([(20, 35), (90, 35), (90, 55), (20, 55)], ("兑换码", 0.99))]
            return []

        monkeypatch.setattr(automation_module.ocr, "recognize_multi_lines", recognize)
        auto.take_screenshot, auto.mouse_click = capture, tap
        auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = None, None, 1
        auto.ocr_result = []
        for module in (startup, screen_module):
            monkeypatch.setattr(module, "auto", auto)
        monkeypatch.setattr(startup, "screen", nav)
        controller = SimpleNamespace(
            cfg=config, game_client=SimpleNamespace(cloud=cloud_client), capture_frame=capture_frame,
            get_input_handler=lambda: SimpleNamespace(mouse_click=tap), log_info=game.messages.append,
        )
        game.startup, game.nav, game.auto, game.controller = startup, nav, auto, controller
        game.plain_main_score = cv2.minMaxLoc(cv2.matchTemplate(
            blurred_main, main, cv2.TM_CCOEFF_NORMED,
        ))[1]
        return game

    return build


@pytest.mark.parametrize("fault", [None, "first_blank", "lost_ack", "stop", "deadline"])
def test_native_start_game_page_continues_through_title_to_main(startup_game, fault):
    game = startup_game(state="start_game", cloud_client=False)
    if fault == "first_blank":
        game.blank_frames = 1
    elif fault == "lost_ack":
        tap = game.controller.get_input_handler().mouse_click

        def lost_ack(x, y):
            page = game.state
            return tap(x, y) and page != "start_game"

        game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=lost_ack)
    elif fault == "stop":
        game.on_capture = lambda: setattr(game, "stopped", True)
    elif fault == "deadline":
        game.on_capture = lambda: setattr(game, "now", game.now + 10)

    if fault in ("stop", "deadline"):
        with pytest.raises(RunStopRequested if fault == "stop" else AdbError):
            game.startup.wait_for_game(game.controller, 8)
        assert game.inputs == []
        return

    ready = game.startup.wait_for_game(game.controller, 8)
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert [page for page, _ in game.inputs] == ["start_game", "title"]


@pytest.mark.parametrize("fault", [None, "first_blank", "navigation_blank", "delayed_menu", "lost_menu_ack"])
def test_cloud_startup_and_redemption_navigation_share_main_detection(startup_game, fault):
    game = startup_game()
    if fault == "first_blank":
        game.blank_frames = 1
    elif fault == "delayed_menu":
        game.menu_delay = 1.5
    elif fault == "lost_menu_ack":
        game.lost_menu_ack = True

    ready = game.startup.wait_for_game(game.controller, 8)
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    # 启动时直接复用设备帧，未额外截另一张可能处于不同转场阶段的画面。
    assert game.auto_samples == 0
    assert [page for page, _ in game.inputs] == ["title"]
    if fault == "navigation_blank":
        game.blank_frames = 1

    game.nav.change_to("redemption", max_recursion=0)

    assert game.state == game.nav.current_screen == "redemption"
    assert [page for page, _ in game.inputs] == ["title", "main", "menu", "dropdown"]


def test_wait_action_keeps_waiting_for_loading_without_entering_or_scanning(startup_game):
    """局内切号等待游戏加载/回到主界面时只等待，不去点标题进入或扫描其它界面。"""
    game = startup_game(state="loading", cloud_client=False)
    game.ready_at = game.now + 2.0
    seen = []

    def on_title_frame(image, frame, inputs, deadline):
        seen.append(game.state)
        return "wait" if game.state != "main" else "done"

    ready = game.startup.wait_for_game(game.controller, 8, on_title_frame=on_title_frame)

    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert game.inputs == []
    assert seen and "loading" in seen and seen[-1] == "main"


@pytest.mark.parametrize("cloud_client", [False, True])
def test_stream_or_loading_frames_cannot_announce_game_ready(startup_game, cloud_client):
    game = startup_game(state="stream", cloud_client=cloud_client)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 1)

    assert failed.value.code in ("game_start_timeout", "cloud_app_start_timeout")
    assert game.nav.current_screen is None
    assert game.inputs == []
    assert game.auto_samples == 0


def test_startup_timeout_can_use_backend_guidance(startup_game):
    """PlayCover 复用启动等待时，只替换针对安卓设备的说明，错误代码不变。"""
    game = startup_game(state="stream", cloud_client=False)
    seen = []

    def describe(error):
        seen.append(error.code)
        return AdbError(error.code, "PlayCover")

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 1, describe_error=describe)

    assert seen == ["game_start_timeout"]
    assert (failed.value.code, str(failed.value)) == ("game_start_timeout", "PlayCover")


def test_frame_returned_after_startup_deadline_cannot_announce_ready(startup_game):
    game = startup_game(state="main")
    assert game.plain_main_score < 0.88
    game.on_capture = lambda: setattr(game, "now", game.now + 2)

    with pytest.raises(AdbError):
        game.startup.wait_for_game(game.controller, 1)

    assert game.samples == 1
    assert game.inputs == []


def test_stop_during_startup_wait_has_no_further_capture_or_input(startup_game):
    game = startup_game(state="stream")
    game.on_wait = lambda: setattr(game, "stopped", True)

    with pytest.raises(RunStopRequested):
        game.startup.wait_for_game(game.controller, 2)

    assert game.samples == 1
    assert game.inputs == []


def test_stop_while_rechecking_main_for_menu_prevents_click(startup_game):
    game = startup_game(state="main")
    ready = game.startup.wait_for_game(game.controller, 2)
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    # 第一次是导航入口核对当前页，第二次是点开菜单前取得的新画面。
    game.stop_on_auto_sample = 2

    with pytest.raises(RunStopRequested):
        game.nav.change_to("menu")

    assert game.auto_samples == 2
    assert game.inputs == []


def test_repeated_unresponsive_title_taps_warn_and_fail_fast_with_evidence(startup_game):
    game = startup_game(state="title", cloud_client=False)
    warnings = []
    evidences = []

    def unresponsive_tap(x, y):
        game.inputs.append((game.state, (x, y)))
        return True

    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=unresponsive_tap)
    game.controller.report_startup_input_unresponsive = lambda taps, elapsed: warnings.append((taps, elapsed))
    game.controller.log_startup_evidence = lambda deadline: evidences.append(deadline)
    game.on_wait = lambda: setattr(game, "now", game.now + 6.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 600)

    assert failed.value.code == "touch_unresponsive"
    assert len(warnings) == 1
    assert warnings[0][0] >= 6 and warnings[0][1] >= 25.0
    assert len(evidences) == 1
    # 提前在约 90～100 秒失败，而非干等满 600 秒。
    assert game.now - 100.0 < 150.0


def test_short_timeout_on_unresponsive_title_taps_reports_touch_unresponsive(startup_game):
    game = startup_game(state="title", cloud_client=False)

    def unresponsive_tap(x, y):
        game.inputs.append((game.state, (x, y)))
        return True

    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=unresponsive_tap)
    game.on_wait = lambda: setattr(game, "now", game.now + 5.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 45)

    assert failed.value.code == "touch_unresponsive"
    assert len(game.inputs) >= 6


def test_title_disappearing_during_loading_resets_unresponsive_tap_counter(startup_game):
    game = startup_game(state="title", cloud_client=False)
    warnings = []
    taps = 0

    def flaky_tap(x, y):
        nonlocal taps
        taps += 1
        game.inputs.append((game.state, (x, y)))
        if taps == 4:
            # 第 4 次点击切走标题进入加载，稍后进入主界面，不应误报无响应。
            game.state, game.ready_at = "loading", game.now + 18.0
        return True

    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=flaky_tap)
    game.controller.report_startup_input_unresponsive = lambda count, elapsed: warnings.append((count, elapsed))
    game.on_wait = lambda: setattr(game, "now", game.now + 5.0)

    ready = game.startup.wait_for_game(game.controller, 120)

    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert warnings == []
    assert taps == 4


def test_degraded_title_rendering_warns_with_clues_and_fails_fast(startup_game, monkeypatch):
    import module.ocr
    game = startup_game(state="stream", cloud_client=False)
    warnings = []
    evidences = []

    # 模拟系统降分辨率并拉糊后的标题画面（1:1 模板得分低于 0.90，但局部 OCR 仍可读出「点击进入」）。
    raw_tpl = cv2.imread(str(ROOT / "assets/touch_720/images/screen/click_enter.png"))
    scaled = cv2.resize(raw_tpl, (94, 28), interpolation=cv2.INTER_AREA)
    degraded = cv2.GaussianBlur(scaled, (5, 5), 1.4)
    degraded_pil = Image.fromarray(degraded[:, :, ::-1])

    def capture_degraded(**_kwargs):
        game.samples += 1
        game.now += 0.05
        image = Image.new("RGB", (1280, 720), (40, 48, 64))
        image.paste(degraded_pil, (593, 651))
        return image, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_degraded
    game.controller.report_startup_display_degraded = lambda details: warnings.append(details)

    def collect_evidence(deadline):
        evidences.append(deadline)
        return {
            "game_buffers": ["960x540"],
            "game_mode": {"downscale_factor": 0.75},
            "display_settings": {"low_power": "1", "coloros_eyeprotect": "1"},
        }

    game.controller.log_startup_evidence = collect_evidence
    monkeypatch.setattr(
        module.ocr.ocr,
        "recognize_multi_lines",
        lambda _img: [([(8, 6), (88, 6), (88, 24), (8, 24)], ("点击进入", 0.95))],
    )
    game.on_wait = lambda: setattr(game, "now", game.now + 5.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 600)

    assert failed.value.code == "display_scale_abnormal"
    assert game.inputs == []
    assert len(warnings) == 1
    assert len(evidences) == 1
    details = warnings[0]
    assert details["template"] == "click_enter"
    assert details["score"] < 0.90
    assert details["buffer_size"] == "960x540"
    assert details["downscale_factor"] == 0.75
    assert details["power_save_mode"] is True
    assert details["eye_protect"] is True
    # 提前在约 45～60 秒失败，而非干等 600 秒。
    assert game.now - 100.0 < 90.0


def test_short_timeout_on_degraded_title_reports_display_scale_abnormal(startup_game, monkeypatch):
    import module.ocr
    game = startup_game(state="stream", cloud_client=False)
    raw_tpl = cv2.imread(str(ROOT / "assets/touch_720/images/screen/click_enter.png"))
    degraded_pil = Image.fromarray(cv2.GaussianBlur(cv2.resize(raw_tpl, (94, 28)), (5, 5), 1.4)[:, :, ::-1])

    def capture_degraded(**_kwargs):
        game.samples += 1
        game.now += 0.05
        image = Image.new("RGB", (1280, 720), (40, 48, 64))
        image.paste(degraded_pil, (593, 651))
        return image, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_degraded
    monkeypatch.setattr(
        module.ocr.ocr,
        "recognize_multi_lines",
        lambda _img: [([(8, 6), (88, 6), (88, 24), (8, 24)], ("点击进入", 0.92))],
    )
    game.on_wait = lambda: setattr(game, "now", game.now + 5.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 25)

    assert failed.value.code == "display_scale_abnormal"
    assert game.inputs == []


def test_transient_degraded_title_resets_when_main_arrives(startup_game, monkeypatch):
    import module.ocr
    game = startup_game(state="stream", cloud_client=False)
    warnings = []
    raw_tpl = cv2.imread(str(ROOT / "assets/touch_720/images/screen/click_enter.png"))
    degraded_pil = Image.fromarray(cv2.GaussianBlur(cv2.resize(raw_tpl, (94, 28)), (5, 5), 1.4)[:, :, ::-1])
    original_capture = game.controller.capture_frame
    probes = 0

    def capture_flaky(**kwargs):
        nonlocal probes
        probes += 1
        if probes <= 2:
            game.samples += 1
            game.now += 0.05
            image = Image.new("RGB", (1280, 720), (40, 48, 64))
            image.paste(degraded_pil, (593, 651))
            return image, (0, 0, 1280, 720), 1
        game.state = "main"
        return original_capture(**kwargs)

    game.controller.capture_frame = capture_flaky
    game.controller.report_startup_display_degraded = lambda details: warnings.append(details)
    monkeypatch.setattr(
        module.ocr.ocr,
        "recognize_multi_lines",
        lambda _img: [([(8, 6), (88, 6), (88, 24), (8, 24)], ("点击进入", 0.90))],
    )
    game.on_wait = lambda: setattr(game, "now", game.now + 5.0)

    ready = game.startup.wait_for_game(game.controller, 60)
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert warnings == []


def test_extract_display_clues_ignores_normal_or_missing_values():
    from module.game.adb_ready import _extract_display_clues

    assert _extract_display_clues(None) == {}
    assert _extract_display_clues({
        "game_buffers": ["1280x720"],
        "game_mode": {"downscale_factor": 1.0},
        "display_settings": {"low_power": "0", "coloros_eyeprotect": "0"},
    }) == {}
    assert _extract_display_clues({
        "game_buffers": ["896x504", "1280x720"],
        "game_mode": {"downscale_factor": 0.7},
        "display_settings": {"oplus_power_save": "1", "low_resolution_switch": "1", "oplus_eyeprotect": "1"},
    }) == {
        "buffer_size": "896x504",
        "downscale_factor": 0.7,
        "power_save_mode": True,
        "eye_protect": True,
        "low_resolution_switch": True,
    }


def _textured_frame():
    """生成带低对比纹理的 1280x720 画面，使局部方差通过门禁但不命中任何游戏模板。"""
    import numpy as np

    arr = np.zeros((720, 1280, 3), dtype=np.uint8)
    arr[::2, :, :] = 70
    arr[1::2, :, :] = 140
    return Image.fromarray(arr)


@pytest.mark.parametrize("notice_failed", [False, True])
def test_login_network_prompt_confirms_and_continues_to_main(startup_game, monkeypatch, notice_failed):
    import module.ocr

    game = startup_game(state="network_error", cloud_client=False)
    textured = _textured_frame()
    original_capture = game.controller.capture_frame
    original_tap = game.controller.get_input_handler().mouse_click

    def capture_prompt(**kwargs):
        if game.state == "network_error":
            game.samples += 1
            game.now += 0.05
            return textured, (0, 0, 1280, 720), 1
        return original_capture(**kwargs)

    def tap_prompt(x, y):
        if game.state == "network_error":
            assert 600 <= x <= 680 and 450 <= y <= 500
            game.inputs.append(("network_error", (x, y)))
            game.state = "title"
            return True
        return original_tap(x, y)

    game.controller.capture_frame = capture_prompt
    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap_prompt)
    # 相对 _LOGIN_PROMPT_CROP=(200, 180, 1080, 560) 的 OCR 框，映射到全图约 (640, 470)。
    prompt_lines = [
        ([(400, 60), (480, 60), (480, 95), (400, 95)], ("提示", 0.99)),
        ([(120, 140), (760, 140), (760, 175), (120, 175)], ("登录异常：请检查网络状态，关闭网络代理，在良好网络下重新连接。", 0.98)),
        ([(340, 185), (540, 185), (540, 215), (340, 215)], ("错误代码：1001_3", 0.99)),
        ([(410, 275), (470, 275), (470, 305), (410, 305)], ("确认", 0.99)),
    ]
    monkeypatch.setattr(
        module.ocr.ocr,
        "recognize_multi_lines",
        lambda _img: prompt_lines if game.state == "network_error" else [],
    )
    game.on_wait = lambda: setattr(game, "now", game.now + 2.0)

    retries = []
    def notify():
        retries.append(len(game.inputs))
        if notice_failed:
            raise RuntimeError("模拟界面不可用")

    ready = game.startup.wait_for_game(game.controller, 60, on_login_retry=notify)

    assert retries == [1]
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert [page for page, _ in game.inputs] == ["network_error", "title"]


def test_persistent_login_network_prompt_fails_bounded_with_code(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="network_error", cloud_client=False)
    textured = _textured_frame()

    def capture_prompt(**_kwargs):
        game.samples += 1
        game.now += 0.05
        return textured, (0, 0, 1280, 720), 1

    def tap_noop(x, y):
        game.inputs.append(("network_error", (x, y)))
        return True

    game.controller.capture_frame = capture_prompt
    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap_noop)
    prompt_lines = [
        ([(120, 140), (760, 140), (760, 175), (120, 175)], ("登录异常：请检查网络状态，关闭网络代理，在良好网络下重新连接。", 0.98)),
        ([(340, 185), (540, 185), (540, 215), (340, 215)], ("错误代码：1001_3", 0.99)),
        ([(410, 275), (470, 275), (470, 305), (410, 305)], ("确认", 0.99)),
    ]
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: prompt_lines)
    game.on_wait = lambda: setattr(game, "now", game.now + 4.0)

    retries = []
    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 120, on_login_retry=lambda: retries.append(len(game.inputs)))

    assert retries == [1]
    assert failed.value.code == "login_network_error"
    assert "1001_3" in str(failed.value)
    assert len(game.inputs) == 3


@pytest.mark.parametrize("bad_lines", [
    # 双按钮弹窗（含取消）不得误点
    [
        ([(120, 140), (760, 140), (760, 175), (120, 175)], ("登录异常：请检查网络状态", 0.98)),
        ([(260, 275), (320, 275), (320, 305), (260, 305)], ("取消", 0.99)),
        ([(410, 275), (470, 275), (470, 305), (410, 305)], ("确认", 0.99)),
    ],
    # 通用确认弹窗无登录网络异常上下文，不得误点
    [
        ([(200, 140), (680, 140), (680, 175), (200, 175)], ("提示：是否开始更新资源包", 0.98)),
        ([(410, 275), (470, 275), (470, 305), (410, 305)], ("确认", 0.99)),
    ],
])
def test_login_network_prompt_rejects_unrelated_or_two_button_dialogs(monkeypatch, bad_lines):
    import module.ocr
    from module.game.adb_ready import _detect_login_network_prompt

    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: bad_lines)
    assert _detect_login_network_prompt(_textured_frame()) is None


def test_app_clone_picker_fails_fast_with_clear_error(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="stream", cloud_client=False)
    textured = _textured_frame()

    def capture_picker(**_kwargs):
        game.samples += 1
        game.now += 0.05
        return textured, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_picker
    picker_lines = [
        ([(280, 50), (520, 50), (520, 90), (280, 90)], ("选择要使用的应用", 0.99)),
        ([(140, 230), (340, 230), (340, 260), (140, 260)], ("崩坏：星穹铁道", 0.99)),
        ([(460, 230), (680, 230), (680, 260), (460, 260)], ("II·崩坏：星穹铁道", 0.98)),
    ]
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: picker_lines)
    game.on_wait = lambda: setattr(game, "now", game.now + 9.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 120)

    assert failed.value.code == "app_clone_picker"
    assert game.inputs == []


def test_wait_for_game_skips_pure_black_frames_and_throttles_full_screen_scan(startup_game, monkeypatch):
    game = startup_game(state="stream", cloud_client=False)
    black = Image.new("RGB", (1280, 720), (0, 0, 0))
    textured = _textured_frame()
    calls = []
    real_get = game.nav.get_current_screen

    def traced_get(*args, **kwargs):
        calls.append((kwargs.get("candidate_screens"), kwargs.get("allow_text_fallback")))
        return real_get(*args, **kwargs)

    monkeypatch.setattr(game.nav, "get_current_screen", traced_get)
    frames_seen = 0

    def capture_sequence(**_kwargs):
        nonlocal frames_seen
        frames_seen += 1
        game.samples += 1
        game.now += 0.05
        # 前 3 帧纯黑（应完全跳过界面扫描），后续 5 帧非黑未知画面（每帧仅扫 main，4s 才全量扫 1 次）。
        image = black if frames_seen <= 3 else textured
        return image, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_sequence

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 3.0)

    assert failed.value.code == "game_start_timeout"
    full_scans = [c for c in calls if c[0] is None]
    fast_scans = [c for c in calls if c[0] == ("main",)]
    assert frames_seen > 5
    # 3 帧黑屏不触发任何扫描；约 2 秒内只触发 1 次全量扫描，其余均为轻量 main 探测。
    assert len(fast_scans) == frames_seen - 3
    assert len(full_scans) == 1


def test_post_freeze_rescue_succeeds_immediately_when_game_already_ready(startup_game):
    from module.game.adb_ready import ProcessFreezeTracker

    game = startup_game(state="main", cloud_client=False)
    tracker = ProcessFreezeTracker(stage="launch")
    # 复现 0J7R-V4M1 / 5BA1-KCK2：launch 期间应用在后台冻结 718 秒，进入 wait_for_game 时预算已为负。
    tracker.record_gap(718.0, in_background=True)

    ready = game.startup.wait_for_game(
        game.controller,
        -118.0,
        freeze_tracker=tracker,
        total_budget=600.0,
    )

    assert ready == "main"
    assert game.samples == 1


def test_post_freeze_grants_single_bounded_grace_window_and_enters_game(startup_game):
    from module.game.adb_ready import ProcessFreezeTracker

    game = startup_game(state="title", cloud_client=False)
    tracker = ProcessFreezeTracker(stage="launch")
    tracker.record_gap(650.0, in_background=True)

    ready = game.startup.wait_for_game(
        game.controller,
        -50.0,
        freeze_tracker=tracker,
        total_budget=600.0,
    )

    assert ready == "main"
    assert [page for page, _ in game.inputs] == ["title"]


def test_persistent_background_freeze_fails_bounded_with_app_background_frozen(startup_game):
    from module.game.adb_ready import ProcessFreezeTracker

    game = startup_game(state="stream", cloud_client=False)
    tracker = ProcessFreezeTracker(stage="launch")
    tracker.record_gap(680.0, in_background=True)
    game.on_wait = lambda: setattr(game, "now", game.now + 10.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(
            game.controller,
            -80.0,
            freeze_tracker=tracker,
            total_budget=600.0,
        )

    assert failed.value.code == "app_background_frozen"
    # 仅给 1 次有界 90s 解冻恢复窗口，绝不循环续命。
    assert 85.0 <= game.now - 100.0 <= 110.0


def test_freeze_tracker_poll_now_detects_wall_and_mono_jump_without_double_count():
    from module.game.adb_ready import ProcessFreezeTracker

    clocks = {"mono": 100.0, "wall": 1000.0}
    bg = {"value": True}
    tracker = ProcessFreezeTracker(
        stage="launch",
        was_in_background=lambda: bg["value"],
        mono_clock=lambda: clocks["mono"],
        wall_clock=lambda: clocks["wall"],
    )
    tracker._last_mono = clocks["mono"]
    tracker._last_wall = clocks["wall"]

    # 正常 2 秒心跳不计冻结。
    clocks["mono"] += 2.0
    clocks["wall"] += 2.0
    assert tracker.poll_now() is False
    assert tracker.freeze_count == 0

    # CPU 休眠导致 wall 时钟跳变 400 秒（即使 mono 未动）也会被识别。
    clocks["wall"] += 400.0
    assert tracker.poll_now() is True
    assert tracker.freeze_count == 1
    assert tracker.total_freeze_seconds == pytest.approx(400.0)
    assert tracker.is_severe_background_freeze(600.0) is True

    # 紧接着再次 poll_now 不会重复计数。
    assert tracker.poll_now() is False
    assert tracker.freeze_count == 1


def test_resource_download_prevents_false_display_scale_and_reports_game_updating(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="stream", cloud_client=False)
    textured = _textured_frame()

    def capture_updating(**_kwargs):
        game.samples += 1
        game.now += 0.05
        return textured, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_updating
    dl_lines = [
        ([(30, 20), (800, 20), (800, 50), (30, 50)], ("Downloading resources. Background downloading is supported.", 0.98)),
        ([(880, 30), (960, 30), (960, 55), (880, 55)], ("79.9%", 0.99)),
    ]
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: dl_lines)
    game.on_wait = lambda: setattr(game, "now", game.now + 6.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 60)

    assert failed.value.code == "game_updating"
    assert game.inputs == []


def test_extract_display_clues_reads_vendor_keys_and_small_window_bounds():
    from module.game.adb_ready import _extract_display_clues

    clues = _extract_display_clues({
        "small_window_bounds": "800x450",
        "display_settings": {
            "vivo_eyeprotect": "1",
            "vivo_power_save": "2",
            "honor_rog_feature": "1",
        },
    })
    assert clues == {
        "power_save_mode": True,
        "eye_protect": True,
        "low_resolution_switch": True,
        "small_window_bounds": "800x450",
    }


def _bilibili_privacy_crop_lines():
    from module.game import adb_sdk

    left, top = adb_sdk._SDK_CROP[:2]
    rows = [
        ("bilibili游戏隐私政策提示", 640, 152, 110, 10),
        ("我们将依据《哗哩哗哩隐私政策》来帮助您了解我们在收集、使用、存储和共享您", 634, 209, 320, 10),
        ("个人信息的情况以及您享有的相关权利。您可阅读《哗哩哗哩弹幕网用户使用协议》", 634, 262, 320, 10),
        ("拒绝", 550, 555, 24, 13),
        ("同意", 731, 556, 24, 13),
    ]
    return [
        ([[cx - left - hw, cy - top - hh], [cx - left + hw, cy - top - hh],
          [cx - left + hw, cy - top + hh], [cx - left - hw, cy - top + hh]], (text, 0.99))
        for text, cx, cy, hw, hh in rows
    ]


def test_bilibili_in_activity_privacy_prompt_clicks_agree_and_enters_game(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="privacy", cloud_client=False)
    game.controller.game_client = SimpleNamespace(id="bilibili", cloud=False)
    textured = _textured_frame()
    base_capture = game.controller.capture_frame
    base_tap = game.controller.get_input_handler().mouse_click

    def capture_sequence(**kwargs):
        if game.state == "privacy":
            game.samples += 1
            game.now += 0.05
            return textured, (0, 0, 1280, 720), 1
        return base_capture(**kwargs)

    def tap_sequence(x, y):
        if game.state == "privacy":
            assert (x, y) == (731, 556)
            game.inputs.append(("privacy", (x, y)))
            game.state = "title"
            return True
        return base_tap(x, y)

    game.controller.capture_frame = capture_sequence
    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap_sequence)
    privacy_lines = _bilibili_privacy_crop_lines()
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines",
                        lambda _img: privacy_lines if game.state == "privacy" else [])
    game.on_wait = lambda: setattr(game, "now", game.now + 1.0)

    ready = game.startup.wait_for_game(game.controller, 60)

    assert ready == "main"
    assert [page for page, _ in game.inputs] == ["privacy", "title"]


def test_non_bilibili_client_ignores_bilibili_privacy_prompt_in_startup(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="stream", cloud_client=False)
    game.controller.game_client = SimpleNamespace(id="cn", cloud=False)
    textured = _textured_frame()

    def capture_prompt(**_kwargs):
        game.samples += 1
        game.now += 0.05
        return textured, (0, 0, 1280, 720), 1

    game.controller.capture_frame = capture_prompt
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: _bilibili_privacy_crop_lines())
    game.on_wait = lambda: setattr(game, "now", game.now + 4.0)

    with pytest.raises(AdbError) as failed:
        game.startup.wait_for_game(game.controller, 12)

    assert failed.value.code == "game_start_timeout"
    assert game.inputs == []


def test_persistent_bilibili_in_activity_privacy_prompt_fails_bounded(startup_game, monkeypatch):
    import module.ocr

    game = startup_game(state="privacy", cloud_client=False)
    game.controller.game_client = SimpleNamespace(id="bilibili", cloud=False)
    textured = _textured_frame()

    def capture_prompt(**_kwargs):
        game.samples += 1
        game.now += 0.05
        return textured, (0, 0, 1280, 720), 1

    def tap_noop(x, y):
        game.inputs.append(("privacy", (x, y)))
        return True

    game.controller.capture_frame = capture_prompt
    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap_noop)
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: _bilibili_privacy_crop_lines())
    game.on_wait = lambda: setattr(game, "now", game.now + 4.0)

    with pytest.raises(AdbError, match="B 服隐私政策提示未能自动同意") as failed:
        game.startup.wait_for_game(game.controller, 120)

    assert failed.value.code == "manual_action_required"
    assert failed.value.manual_action is None
    assert len(game.inputs) == 3


def test_account_switch_yields_to_bilibili_privacy_prompt(startup_game, monkeypatch):
    """切号期间 B 服隐私政策提示仍由原启动状态机点「同意」，不交给切号坐标。"""
    import module.ocr
    from module.game import adb_sdk

    game = startup_game(state="privacy", cloud_client=False)
    game.controller.game_client = SimpleNamespace(id="bilibili", cloud=False)
    textured = _textured_frame()
    taps, seen = [], []

    def tap(x, y):
        taps.append((x, y))
        return True

    def on_title_frame(image, frame, inputs, deadline):
        seen.append(game.state)
        return "wait"

    game.controller.capture_frame = lambda **_kwargs: (textured, (0, 0, 1280, 720), 1)
    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap)
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda _img: _bilibili_privacy_crop_lines())
    monkeypatch.setattr(adb_sdk, "bilibili_privacy_agree_point", lambda _image: (640, 500))

    with pytest.raises(AdbError, match="B 服隐私政策提示未能自动同意"):
        game.startup.wait_for_game(game.controller, 30, on_title_frame=on_title_frame)

    assert taps and all(point == (640, 500) for point in taps)
    assert all(state == "privacy" for state in seen)


def test_account_switch_yields_to_login_error_prompt(startup_game, monkeypatch):
    """切号期间登录网络异常弹窗由原启动状态机确认恢复，异常帧不交给切号状态机。"""
    startup = importlib.import_module("module.game.adb_ready")
    game = startup_game(state="title", cloud_client=False)
    taps, seen = [], []

    def tap(x, y):
        taps.append((game.state, (x, y)))
        if game.state == "title":
            game.state, game.ready_at = "loading", game.now + 0.7
        return True

    def detect(_image):
        return None if taps else {"point": (640, 450), "detail": "1001_3"}

    def on_title_frame(image, frame, inputs, deadline):
        seen.append(game.state)
        return "done" if taps else "wait"

    game.controller.get_input_handler = lambda: SimpleNamespace(mouse_click=tap)
    monkeypatch.setattr(startup, "_detect_login_network_prompt", detect)

    ready = game.startup.wait_for_game(game.controller, 8, on_title_frame=on_title_frame)
    assert (ready[0] if isinstance(ready, tuple) else ready) == "main"
    assert ("title", (640, 450)) in taps
    assert "title" not in seen
