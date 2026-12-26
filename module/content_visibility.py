"""Visibility predicates shared by the desktop builders and the Qt-independent search index."""
from dataclasses import dataclass
import sys

from module.connection_values import configured_backend, configured_profile, is_touch_device
from module.content_pages import PAGE_BY_ID
from module.game_clients import find_game_client
from module.update.capabilities import supports_in_app_update
from tasks.weekly.currency_wars_strategy import STRATEGY_NAMES
from utils.desktop_twin import in_desktop_twin

TOUCH_PAGES = {"power", "echo", "reward", "daily"}
BUILD_TARGET_SETTINGS = {
    "build_target_enable", "build_target_scheme", "build_target_ornament_weekly_count",
    "build_target_use_user_instance_when_only_erosion_and_ornament",
}
TOUCH_HIDDEN = {"daily_memory_one_enable", "daily_memory_one_team", "reward_achievement_enable"}
# 浏览器云游戏和安卓设备上的云·星穹铁道 App 共用的设置；移动数据只有安卓设备会遇到。
CLOUD_APP_SETTINGS = {"cloud_game_use_paid_time", "cloud_game_max_queue_time", "cloud_game_use_mobile_data"}
ADB_ONLY_CLOUD_SETTINGS = {"cloud_game_use_mobile_data"}
# 后台输入相关设置依赖 Win32 窗口消息，仅 Windows 可见；
# Linux 本地客户端（Wine/Proton）为前台输入，这些开关不起作用。
WINDOWS_ONLY_RUN_MODE_SETTINGS = {
    "local_control_mode", "background_mouse_protection", "use_background_screenshot",
}


@dataclass(frozen=True)
class Visibility:
    backend: str
    touch: bool
    windows: bool
    invalid: bool
    known_strategy: bool
    twin: bool
    collection: bool = False  # 不可知域选了庸众集：分形档案的设置不生效
    adb_cloud: bool = False  # 安卓设备选了云·星穹铁道 App
    in_app_update: bool = False  # 是否支持应用内自动更新（Windows 与 Apple Silicon macOS 15+ 打包版）
    divergent_guide: bool = False
    local_games: bool = False  # 本地客户端可在当前平台运行（Windows 与 Linux）

    @classmethod
    def read(cls, config, platform=None):
        platform = platform or sys.platform
        windows = platform == "win32"
        in_app_update = supports_in_app_update(platform)
        backend, profile = configured_backend(config), configured_profile(config)
        invalid_backend = backend not in ("cloud", "adb", "local", "playcover")
        if invalid_backend:
            backend = "local" if windows else "cloud"
        invalid_profile = profile not in ("pc_1080", "touch_720")
        touch = is_touch_device(backend) if invalid_profile else profile == "touch_720"
        client = find_game_client(config.get_value("adb_game_client"))
        return cls(backend, touch, windows, invalid_backend or invalid_profile,
                   config.get_value("currencywars_strategy") in tuple(STRATEGY_NAMES), in_desktop_twin(),
                   config.get_value("unknowable_mode") == "庸众集",
                   backend == "adb" and client is not None and client.available and client.cloud,
                   in_app_update, bool(config.get_value("divergent_guide_enable")),
                   platform in ("win32", "linux"))

    def page(self, page):
        if page == "accounts":
            return True
        return not self.touch or getattr(PAGE_BY_ID.get(page), "kind", None) != "task" or page in TOUCH_PAGES

    def setting(self, item):
        if not self.page(item.page):
            return False
        if self.twin and item.id == "script_path":
            return False
        if item.page == "run_mode" and item.section == "cloud" and self.backend != "cloud":
            return self.adb_cloud and item.id in CLOUD_APP_SETTINGS
        if item.page == "run_mode" and item.section == "cloud":
            return item.id not in ADB_ONLY_CLOUD_SETTINGS
        if item.page == "run_mode" and item.section != "header":
            if item.section != self.backend:
                return False
            if item.section == "local" and not self.local_games:
                return False
            if not self.windows and item.id in WINDOWS_ONLY_RUN_MODE_SETTINGS:
                return False
            return True
        if item.id in {"update_via_launcher", "launcher_path", "launcher_title_name", "update_game_timeout",
                       "auto_lower_graphics_enable", "auto_set_resolution_enable"}:
            return self.backend == "local" and self.windows
        if item.id in {
            "autostart_open_gui", "uacFreeCard", "debug_mode_enable", "notify_winotify_enable",
            "update_full_enable",
        }:
            return self.windows
        if item.id == "mirrorchyan_cdk":
            return self.in_app_update
        if self.touch and item.id in TOUCH_HIDDEN:
            return False
        if self.touch and item.id in BUILD_TARGET_SETTINGS and not is_touch_device(self.backend):
            return False
        if self.touch and item.id == "reward_redemption_code_enable" and self.backend != "adb":
            return False
        if item.id in {"currencywarsStrategyCard", "currencywars_strategy", "currencywars_investment_priority",
                       "currencywars_unfinished_match", "currencywars_inmatch_guide"}:
            return not self.known_strategy if item.role == "header" else self.known_strategy
        if item.id == "divergent_guide_use_team":
            return self.divergent_guide
        if item.page == "unknowable" and item.section == "fractal":
            return not self.collection
        return True

    def tool(self, key):
        if key == "desktop_twin":
            return not self.twin
        if key == "autoplot":
            return not is_touch_device(self.backend) and not self.invalid
        if key in ("unlock_fps", "cloud_touch"):
            return not is_touch_device(self.backend)
        if key == "redemption":
            return self.backend == "adb" or not self.touch
        if key == "character_export":
            return not self.touch and not is_touch_device(self.backend)
        if key == "screen_test":
            return not (self.touch and self.backend == "cloud")
        return True
