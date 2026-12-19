"""PlayCover 实验性 pc_1080 桌面界面适配模式：配置开关、任务准入、移动端缩放映射与多指触控测试。"""
import json
from types import SimpleNamespace

import pytest

from app.tools import adb_service
from module import mobile
from module.automation.playcover_input import (
    CONTACT_BUTTON, CONTACT_JOYSTICK, CONTACT_TAP, PlayCoverInput, PlayCoverPCInput,
)
from module.config.platform import (
    InvalidGameConnection, get_control_backend, get_ui_profile, read_game_connection_config,
)
from module.connection_values import configured_profile, playcover_desktop_ui_enabled
from module.content_visibility import Visibility
from module.game import playcover, require_desktop_task
from module.game.playcover_transport import TOUCH_DOWN, TOUCH_MOVE, TOUCH_UP, PlayCoverError, PlayCoverSettings
from module.overview import plan
from module.settings_registry import SETTINGS
from tests.test_module.maatools_fakes import BUNDLE, maatools, rgbx  # noqa: F401
from utils import paths
from utils.tasks import task_is_supported


class _FakeConfig(SimpleNamespace):
    def get_value(self, key, default=None):
        return getattr(self, key, default)


@pytest.fixture
def pc_controller_for(monkeypatch):
    monkeypatch.setattr(playcover, "ensure_supported_platform", lambda: None)
    monkeypatch.setattr(playcover, "find_game_pid", lambda bundle: 4321 if bundle == BUNDLE else None)
    monkeypatch.setattr(playcover, "installed_game_bundles", lambda: (BUNDLE,))
    monkeypatch.setattr(playcover, "game_window_onscreen", lambda _pid: True)

    def build(server=None, *, desktop_ui=True, **extra):
        if server is not None:
            monkeypatch.setattr(playcover, "read_game_settings", lambda _b: PlayCoverSettings(True, server.port))
        cfg = _FakeConfig(
            control_backend="playcover",
            ui_profile="pc_1080",
            playcover_desktop_ui_enable=desktop_ui,
            cloud_game_enable=False,
            start_game_timeout=1,
            **extra,
        )
        logs = []
        logger = SimpleNamespace(**{
            level: (lambda msg, level=level: logs.append((level, msg)))
            for level in ("debug", "info", "warning", "error")
        })
        controller = playcover.PlayCoverGameController(cfg, logger=logger)
        controller.logs = logs
        return controller

    return build


def test_playcover_desktop_ui_is_opt_in_and_preserves_defaults(tmp_path):
    default_cfg = _FakeConfig(control_backend="playcover", ui_profile="pc_1080", cloud_game_enable=False)
    disabled_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="pc_1080", cloud_game_enable=False, playcover_desktop_ui_enable=False,
    )
    assert playcover_desktop_ui_enabled(default_cfg) is False
    assert configured_profile(default_cfg) == "touch_720"
    assert configured_profile(disabled_cfg) == "touch_720"
    assert get_ui_profile(disabled_cfg).name == "touch_720"

    enabled_None = _FakeConfig(
        control_backend="playcover", ui_profile=None, cloud_game_enable=False, playcover_desktop_ui_enable=True,
    )
    enabled_touch = _FakeConfig(
        control_backend="playcover", ui_profile="touch_720", cloud_game_enable=False, playcover_desktop_ui_enable=True,
    )
    enabled_pc = _FakeConfig(
        control_backend="playcover", ui_profile="pc_1080", cloud_game_enable=False, playcover_desktop_ui_enable=True,
    )
    for cfg in (enabled_None, enabled_touch, enabled_pc):
        assert get_control_backend(cfg) == "playcover"
        assert get_ui_profile(cfg).name == "pc_1080"

    bogus_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="bogus", cloud_game_enable=False, playcover_desktop_ui_enable=True,
    )
    assert configured_profile(bogus_cfg) == "bogus"
    with pytest.raises(InvalidGameConnection):
        get_ui_profile(bogus_cfg)

    cloud_compat = _FakeConfig(
        control_backend=None, ui_profile="touch_720", cloud_game_enable=True, playcover_desktop_ui_enable=True,
    )
    assert configured_profile(cloud_compat) == "pc_1080"

    fake_cfg_obj = SimpleNamespace(
        config_path=str(tmp_path / "config.yaml"),
        _read_config_file=lambda _p: (
            "ok",
            {
                "control_backend": "playcover",
                "cloud_game_enable": False,
                "ui_profile": "touch_720",
                "playcover_desktop_ui_enable": True,
            },
            None,
        ),
    )
    read_conn = read_game_connection_config(fake_cfg_obj)
    assert read_conn.playcover_desktop_ui_enable is True
    assert configured_profile(read_conn) == "pc_1080"

    displayed = adb_service.display_connection(enabled_touch)
    assert (displayed.control_backend, displayed.ui_profile, displayed.playcover_desktop_ui_enable, displayed.error) == (
        "playcover", "pc_1080", True, None,
    )


def test_playcover_pc_ui_task_gating_and_redemption_exclusion():
    touch_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="touch_720", cloud_game_enable=False, playcover_desktop_ui_enable=False,
    )
    for task_id in ("currencywars", "divergent", "unknowable", "kitchen"):
        assert task_is_supported(task_id, touch_cfg) is False
    with pytest.raises(PlayCoverError) as err:
        require_desktop_task(touch_cfg, "货币战争")
    assert err.value.code == "desktop_task_unsupported"

    pc_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="pc_1080", cloud_game_enable=False,
        playcover_desktop_ui_enable=True, reward_enable=True, reward_redemption_code_enable=True,
    )
    require_desktop_task(pc_cfg, "货币战争")
    for supported_task in (
        "main", "routine", "daily", "power", "currencywars", "currencywarstemp",
        "divergent", "divergenttemp", "unknowable", "unknowabletemp",
        "forgottenhall", "purefiction", "apocalyptic", "kitchen",
    ):
        assert task_is_supported(supported_task, pc_cfg) is True
    for unsupported_task in (
        "redemption", "fight", "fight_gui", "fight_update",
        "universe", "universe_gui", "universe_update",
        "game_update", "game_pre_download", "character_export", "mobileui_update",
    ):
        assert task_is_supported(unsupported_task, pc_cfg) is False

    visibility = Visibility.read(pc_cfg, platform="darwin")
    redemption_setting = next(item for item in SETTINGS if item.id == "reward_redemption_code_enable")
    assert visibility.setting(redemption_setting) is False
    assert visibility.tool("redemption") is False
    assert visibility.tool("character_export") is False

    assert plan.retry_step_supported("redemption", pc_cfg) is False
    assert plan.entry_state("redemption", pc_cfg, touch=False) == "unsupported"


def test_mobile_adapter_reads_profile_and_writes_cache_dir(monkeypatch, tmp_path):
    pc_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="touch_720", cloud_game_enable=False, playcover_desktop_ui_enable=True,
    )
    touch_cfg = _FakeConfig(
        control_backend="playcover", ui_profile="touch_720", cloud_game_enable=False, playcover_desktop_ui_enable=False,
    )
    monkeypatch.setattr(mobile, "cfg", pc_cfg)
    assert mobile.is_mobile() is True

    crops = mobile.profile()["crops"]
    sample_key = next(iter(crops))
    px, py, pw, ph = (int(v) for v in sample_key.split(","))
    sample_pc_crop = (px / 1920, py / 1080, pw / 1920, ph / 1080)
    mx, my, mw, mh = crops[sample_key]
    assert mobile.map_crop(sample_pc_crop) == (mx / 1920, my / 1080, mw / 1920, mh / 1080)
    untouched_crop = (0.123, 0.234, 0.345, 0.456)
    assert mobile.map_crop(untouched_crop) == untouched_crop
    assert mobile.layout("divergent_save_slot_ys", (1, 2, 3, 4)) == mobile.profile()["layout"]["divergent_save_slot_ys"]

    monkeypatch.setattr(paths, "cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(mobile, "_learned_scales", None)
    before_repo_json = open(mobile.LEARNED_SCALES_PATH, "r", encoding="utf-8").read()
    mobile.learn_scale("./assets/images/nonexistent_probe_item.png", 1.25)
    cache_file = tmp_path / "mobile_learned_scales.json"
    assert cache_file.is_file()
    assert json.loads(cache_file.read_text(encoding="utf-8"))["./assets/images/nonexistent_probe_item.png"] == 1.25
    assert open(mobile.LEARNED_SCALES_PATH, "r", encoding="utf-8").read() == before_repo_json

    monkeypatch.setattr(mobile, "cfg", touch_cfg)
    assert mobile.is_mobile() is False
    assert mobile.map_crop(sample_pc_crop) == sample_pc_crop
    assert mobile.layout("divergent_save_slot_ys", (1, 2, 3, 4)) == (1, 2, 3, 4)


def test_controller_pc_1080_capture_scaling_and_handler_switch(maatools, pc_controller_for):
    server = maatools(size=(2560, 1440), frames=[rgbx((12, 34, 56), (2560, 1440))])
    controller = pc_controller_for(server)
    assert controller.start_game_process() is True
    assert controller.get_resolution() == (1920, 1080)

    image, pos, scale = controller.capture_frame()
    assert image.size == (1920, 1080)
    assert pos == (0, 0, 1920, 1080)
    assert scale == 1
    assert any("缩放到 1920×1080" in msg for _, msg in controller.logs)

    cropped, cpos, _ = controller.capture_frame(crop=(0.25, 0.5, 0.5, 0.25))
    assert cpos == (480, 540, 960, 270)
    assert cropped.size == (960, 270)

    handler = controller.get_input_handler()
    assert isinstance(handler, PlayCoverPCInput)
    assert controller.get_input_handler() is handler

    controller.cfg.playcover_desktop_ui_enable = False
    switched = controller.get_input_handler()
    assert isinstance(switched, PlayCoverInput)


def test_pc_input_multi_contact_tap_drag_joystick_scroll_and_release(maatools, pc_controller_for):
    server = maatools(size=(1920, 1080), frames=[rgbx((20, 30, 40), (1920, 1080))])
    controller = pc_controller_for(server)
    disconnected_handler = controller.get_input_handler()
    # 未建立连接时释放所有触点应静默安全返回，不得抛出 not_connected
    disconnected_handler.release_all()

    assert controller.start_game_process() is True
    handler = controller.get_input_handler()

    assert handler.mouse_click(100, 200) is True
    assert server.touches[:2] == [
        (TOUCH_DOWN, 100, 200, CONTACT_TAP),
        (TOUCH_UP, 100, 200, CONTACT_TAP),
    ]

    server.touches.clear()
    assert handler.mouse_drag(300, 400, 500, 400, duration=0.2, end_pause=0.05) is True
    assert server.touches[0] == (TOUCH_DOWN, 300, 400, CONTACT_TAP)
    assert any(phase == TOUCH_MOVE and contact == CONTACT_TAP for phase, _, _, contact in server.touches)
    assert server.touches[-1] == (TOUCH_UP, 500, 400, CONTACT_TAP)

    server.touches.clear()
    handler.press_key_down("w")
    handler.press_key_down("e")
    handler.press_key_up("e")
    handler.press_key_up("w")
    joystick_phases = [phase for phase, _, _, contact in server.touches if contact == CONTACT_JOYSTICK]
    button_phases = [phase for phase, _, _, contact in server.touches if contact == CONTACT_BUTTON]
    assert joystick_phases[0] == TOUCH_DOWN and TOUCH_MOVE in joystick_phases and joystick_phases[-1] == TOUCH_UP
    assert button_phases == [TOUCH_DOWN, TOUCH_UP]

    server.touches.clear()
    handler.mouse_scroll(2, direction=-1, pause=False)
    assert server.touches[0][0] == TOUCH_DOWN and server.touches[-1][0] == TOUCH_UP
    assert all(contact == CONTACT_TAP for _, _, _, contact in server.touches)


def test_mobile_layout_distinguishes_pc_folded_header_and_automation_skips_missing_mobile(monkeypatch):
    import sys
    from PIL import Image
    from module.automation import automation
    from tasks.weekly.currency_wars_ui import Frame, Label

    blank = Image.new("RGB", (1920, 1080), (0, 0, 0))
    pc_folded = Frame(
        blank,
        (
            Label("备战阶段", (470, 46)),
            Label("1-1", (470, 79)),
            Label("商店", (1624, 983)),
            Label("出战", (1818, 750)),
        ),
    )
    assert pc_folded.mobile_layout is False

    mobile_board = Frame(
        blank,
        (
            Label("备战阶段", (140, 60)),
            Label("1-1", (140, 95)),
            Label("商店", (1760, 985)),
            Label("出战", (1818, 750)),
        ),
    )
    assert mobile_board.mobile_layout is True

    monkeypatch.setitem(sys.modules, "module.mobile", None)
    assert automation._mobile_adapter() is None


def test_start_playcover_pc_game_clicks_login_and_skips_premature_recover(monkeypatch):
    import tasks.game as game_mod

    # Case A: click_enter -> main, must click click_enter.png and never call recover_current_screen
    screens_a = iter([("click_enter", True), ("main", True)])
    clicked_a = []
    recovered_a = []

    class _FakeController:
        def __init__(self, running):
            self._running = running

        def is_game_running(self):
            return self._running

        def start_game_process(self, deadline=None):
            return True

    fake_screen = SimpleNamespace(
        current_screen=None,
        get_current_screen=lambda autotry=False, max_retries=1: (
            setattr(fake_screen, "current_screen", name), found
        )[1]
        if (pair := next(screens_a, ("main", True))) and (name := pair[0], found := pair[1])
        else False,
        recover_current_screen=lambda: recovered_a.append(True),
    )
    fake_auto = SimpleNamespace(
        screenshot=object(),
        click_element=lambda path, *args, **kwargs: (
            clicked_a.append((path, kwargs.get("take_screenshot"))),
            path.endswith("click_enter.png"),
        )[1],
    )
    monkeypatch.setattr(game_mod, "get_game_controller", lambda backend=None: _FakeController(running=True))
    monkeypatch.setattr(game_mod, "screen", fake_screen)
    monkeypatch.setattr(game_mod, "auto", fake_auto)
    monkeypatch.setattr(game_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(game_mod, "wait_until", lambda fn, timeout: any(fn() for _ in range(5)))

    game_mod._start_playcover_pc_game(30.0)
    assert clicked_a == [("./assets/images/screen/click_enter.png", False)]
    assert recovered_a == []

    # Case B: cold start (already_running=False) with several unrecognized polls -> never calls recover
    screens_b = iter([(None, False), (None, False), (None, False), ("main", True)])
    recovered_b = []
    fake_screen_b = SimpleNamespace(
        current_screen=None,
        get_current_screen=lambda autotry=False, max_retries=1: (
            setattr(fake_screen_b, "current_screen", name), found
        )[1]
        if (pair := next(screens_b, ("main", True))) and (name := pair[0], found := pair[1])
        else False,
        recover_current_screen=lambda: recovered_b.append(True),
    )
    fake_auto_b = SimpleNamespace(screenshot=object(), click_element=lambda *args, **kwargs: False)
    monkeypatch.setattr(game_mod, "get_game_controller", lambda backend=None: _FakeController(running=False))
    monkeypatch.setattr(game_mod, "screen", fake_screen_b)
    monkeypatch.setattr(game_mod, "auto", fake_auto_b)
    monkeypatch.setattr(game_mod.time, "monotonic", lambda: 100.0)

    game_mod._start_playcover_pc_game(30.0)
    assert recovered_b == []
