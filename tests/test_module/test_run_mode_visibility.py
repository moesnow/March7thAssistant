"""运行方式页按后端和安卓设备的游戏客户端显示设置。不需要 Qt。"""
import pytest

from module.content_visibility import Visibility
from module.settings_registry import SETTINGS


class Config:
    """后端判断读属性，其余设置读 get_value，两种方式都从同一份取值返回。"""

    def __init__(self, **values):
        self.values = values

    def __getattr__(self, name):
        if name == "values":
            raise AttributeError(name)
        return self.values.get(name)

    def get_value(self, key, default=None):
        return self.values.get(key, default)


CLOUD_APP = {"cloud_game_use_paid_time", "cloud_game_max_queue_time", "cloud_game_use_mobile_data"}


def visible(**values):
    visibility = Visibility.read(Config(**values), platform="win32")
    return {item.id for item in SETTINGS if item.page == "run_mode" and visibility.setting(item)}


def cloud_section():
    return {item.id for item in SETTINGS if item.page == "run_mode" and item.section == "cloud"}


def test_browser_cloud_keeps_its_settings_without_the_mobile_data_switch():
    shown = visible(control_backend="cloud")
    assert cloud_section() - {"cloud_game_use_mobile_data"} <= shown
    assert "cloud_game_use_mobile_data" not in shown
    assert "adb_game_client" not in shown


@pytest.mark.parametrize("client", ["cn", "global", None])
def test_adb_without_the_cloud_app_hides_the_cloud_group(client):
    shown = visible(control_backend="adb", ui_profile="touch_720", adb_game_client=client)
    assert "adb_game_client" in shown
    assert not shown & cloud_section()


def test_adb_cloud_app_shows_only_the_settings_it_uses():
    shown = visible(control_backend="adb", ui_profile="touch_720", adb_game_client="cloud")
    assert "adb_game_client" in shown
    assert shown & cloud_section() == CLOUD_APP


def test_local_backend_never_shows_adb_or_cloud_settings():
    shown = visible(control_backend="local", adb_game_client="cloud")
    assert not shown & (cloud_section() | {"adb_game_client"})


def test_playcover_shows_only_its_environment_check():
    shown = visible(control_backend="playcover", ui_profile="touch_720", adb_game_client="cloud")
    run_mode = {item.id for item in SETTINGS if item.page == "run_mode" and item.section != "header"}
    assert shown & run_mode == {"playCoverEnvironmentCard"}
    assert "playCoverEnvironmentCard" not in visible(control_backend="adb", ui_profile="touch_720")


def test_playcover_keeps_build_target_but_not_redemption():
    from module.content_visibility import BUILD_TARGET_SETTINGS

    visibility = Visibility.read(Config(control_backend="playcover", ui_profile="touch_720"), platform="darwin")
    settings = {item.id: item for item in SETTINGS}
    assert visibility.touch and not visibility.invalid
    assert all(visibility.setting(settings[key]) for key in BUILD_TARGET_SETTINGS if key in settings)
    redemption = next(item for item in SETTINGS if item.id == "reward_redemption_code_enable")
    assert not visibility.setting(redemption)


@pytest.mark.parametrize(("tool", "shown"), [
    ("autoplot", False), ("unlock_fps", False), ("cloud_touch", False), ("character_export", False),
    ("redemption", False), ("screen_test", True),
])
def test_playcover_tools(tool, shown):
    visibility = Visibility.read(Config(control_backend="playcover", ui_profile="touch_720"), platform="darwin")
    assert visibility.tool(tool) is shown


def test_playcover_with_invalid_profile_stays_touch():
    visibility = Visibility.read(Config(control_backend="playcover", ui_profile="bogus"), platform="darwin")
    assert visibility.backend == "playcover" and visibility.touch and visibility.invalid


@pytest.mark.parametrize("backend,allowed", [("netease", True), ("adb", True), ("playcover", False), ("local", False)])
def test_touch_redemption_matches_routine_and_retry(backend, allowed):
    from module.overview import plan
    from utils.tasks import task_is_supported

    config = Config(control_backend=backend, ui_profile="touch_720", reward_enable=True,
                    reward_redemption_code_enable=True)
    visibility = Visibility.read(config)
    assert visibility.tool("redemption") is allowed
    assert task_is_supported("redemption", config) is allowed
    assert plan.retry_step_supported("redemption", config) is allowed
    assert plan.entry_state("redemption", config, touch=True) == ("pending" if allowed else "unsupported")
    config.values["reward_redemption_code_enable"] = False
    assert plan.entry_state("redemption", config, touch=True) == ("disabled" if allowed else "unsupported")


def test_netease_shows_login_timeouts_and_only_shared_headless_control():
    shown = visible(control_backend="netease", ui_profile="touch_720")
    run_mode = {item.id for item in SETTINGS if item.page == "run_mode" and item.section != "header"}
    assert shown & run_mode == {"neteaseLoginCard", "netease_cloud_state_path", "netease_cloud_start_timeout",
                                "netease_cloud_queue_timeout", "browser_headless_enable"}
    assert not Visibility.read(Config(control_backend="netease", ui_profile="touch_720")).page("fight")
