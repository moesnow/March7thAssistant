"""YaaGL 环境检查：权限缺失怎么提示、窗口各种状态怎么判定。macOS 接口全部用假对象。"""
from types import SimpleNamespace

import pytest

from app.tools import yaagl_service as service
from app.tools.adb_service import FAIL, PASS, SKIP, WARN
from module.game.yaagl_transport import GameWindow

CONFIG = SimpleNamespace(yaagl_app_path="/Applications/YaaGL.app")


@pytest.fixture
def mac(monkeypatch):
    """一台权限齐全、装了 YaaGL、游戏窗口在前的 Mac。"""
    state = SimpleNamespace(darwin=True, screen=True, accessibility=True, app="/Applications/YaaGL.app",
                            running=True, window=GameWindow(101, 4321, "wine64-preloader", "崩坏：星穹铁道",
                                                            300, 120, 1282, 720),
                            pids=[], frame=b"png")
    monkeypatch.setattr(service, "supported_platform", lambda: state.darwin)
    monkeypatch.setattr(service, "screen_recording_allowed", lambda: state.screen)
    monkeypatch.setattr(service, "accessibility_allowed", lambda: state.accessibility)
    monkeypatch.setattr(service, "launcher_app_path", lambda _path: state.app)
    monkeypatch.setattr(service, "launcher_running", lambda: state.running)
    monkeypatch.setattr(service, "find_game_window", lambda: state.window)
    monkeypatch.setattr(service, "find_game_pids", lambda: state.pids)
    monkeypatch.setattr(service, "_capture", lambda _window: state.frame)
    return state


def run(config=CONFIG):
    results = []
    service.run_environment_checks(results.append, config=config)
    assert [r.key for r in results] == list(service.CHECK_KEYS)
    return {r.key: r for r in results}


def fake_frame(size, color=(200, 10, 20)):
    import io

    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_missing_permissions_are_named_with_the_settings_path(mac):
    mac.screen, mac.accessibility = False, False

    results = run()

    assert results["screen"].status == results["accessibility"].status == FAIL
    assert "隐私与安全性" in results["screen"].guide and "重新打开" in results["screen"].guide
    assert "辅助功能" in results["accessibility"].guide


def test_non_mac_skips_everything_after_the_first_item(mac):
    mac.darwin = False

    results = run()

    assert results["system"].status == FAIL
    assert [results[key].status for key in ("screen", "accessibility", "app", "window")] == [SKIP] * 4


def test_healthy_environment_passes(mac, monkeypatch):
    mac.frame = fake_frame((2564, 1440))
    monkeypatch.setattr(service, "find_game_pids", lambda: [4321])

    results = run()

    assert [results[key].status for key in service.CHECK_KEYS] == [PASS] * 5
    assert "1282×720" in results["window"].detail and "2564×1440" in results["window"].detail


def test_retina_pixel_frames_are_not_reported_as_wrong_resolution(mac):
    """Retina 抓图按物理像素返回，游戏里已经是 1920×1080 也不该提示改分辨率。"""
    mac.frame = fake_frame((2564, 1440))

    assert run()["window"].status == PASS


def test_title_bar_frame_is_judged_by_the_game_picture(mac):
    """游戏按 1920×1080 运行，窗口截图因 macOS 标题栏变成 1920×1112，不能误报比例不对。"""
    mac.window = GameWindow(101, 4321, "wine64-preloader", "崩坏：星穹铁道", 300, 120, 1920, 1112)
    mac.frame = fake_frame((1920, 1112))

    result = run()["window"]

    assert result.status == PASS
    assert "1920×1112" in result.detail and "1920×1080" in result.detail


def test_black_frame_points_at_screen_recording(mac):
    mac.frame = fake_frame((2564, 1440), (0, 0, 0))

    result = run()["window"]

    assert result.status == FAIL and "全黑" in result.detail and "屏幕录制" in result.guide


def test_off_ratio_frame_asks_for_window_mode(mac):
    mac.frame = fake_frame((1280, 1024))

    result = run()["window"]

    assert result.status == WARN and "16:9" in result.guide


def test_game_not_running_is_a_note_not_a_failure(mac):
    mac.window, mac.pids = None, []

    results = run()

    assert results["window"].status == WARN and "自动启动" in results["window"].guide


def test_launching_game_still_has_no_window(mac):
    mac.window, mac.pids = None, [4321]

    assert run()["window"].status == WARN


def test_missing_yagl_is_fixable_from_settings(mac):
    mac.app, mac.running = "", False

    result = run()["app"]

    assert result.status == WARN and "YaaGL App 路径" in result.guide


def test_app_text_for_the_summary(mac):
    assert service.app_text(CONFIG) == "YaaGL.app"
    mac.app, mac.running = "", True
    assert service.app_text(CONFIG) == "正在运行"
    mac.darwin = False
    assert service.app_text(CONFIG) == "仅支持 macOS"
