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
