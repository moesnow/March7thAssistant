"""Normalize stored backend/profile choices without loading a configuration instance."""

import os

# 由控制器直接取帧、发送触摸的设备后端，界面固定为 touch_720，共用触屏任务流。
# 设备端服务、云 App、剪贴板等安卓专有逻辑仍判断 backend == "adb"。
TOUCH_DEVICE_BACKENDS = frozenset({"adb", "playcover"})


def is_touch_device(backend):
    # 配置可能被写成列表等不可哈希的值，先确认是字符串，让设置页仍能按无效配置回退。
    return isinstance(backend, str) and backend in TOUCH_DEVICE_BACKENDS


def resolve_effective_backend(control_backend, cloud_game_enable, *, include_desktop_twin=True):
    """按统一优先级解析运行方式：桌面分身（可选）> 显式 control_backend > 云游戏环境变量 > 文件值。"""
    if include_desktop_twin and os.environ.get("MARCH7TH_DESKTOP_TWIN"):
        return "local"
    if control_backend is not None:
        return control_backend
    env_value = os.environ.get("MARCH7TH_CLOUD_GAME_ENABLE")
    if env_value is not None:
        return "cloud" if env_value.lower() in ("true", "1") else "local"
    return "cloud" if cloud_game_enable else "local"


def configured_backend(config):
    value = getattr(config, "control_backend", None)
    return ("cloud" if getattr(config, "cloud_game_enable", False) else "local") if value is None else value


def playcover_desktop_ui_enabled(config):
    return bool(getattr(config, "playcover_desktop_ui_enable", False))


def configured_profile(config):
    profile = getattr(config, "ui_profile", None)
    backend = getattr(config, "control_backend", None)
    if backend == "playcover" and playcover_desktop_ui_enabled(config) and profile in (None, "pc_1080", "touch_720"):
        return "pc_1080"
    if is_touch_device(backend) and profile in (None, "pc_1080"):
        return "touch_720"
    if backend is None and profile == "touch_720" and getattr(config, "cloud_game_enable", False):
        return "pc_1080"
    return "pc_1080" if profile is None else profile


def build_target_supported(config, *, touch=None):
    if touch is None:
        touch = configured_profile(config) == "touch_720"
    return not touch or is_touch_device(configured_backend(config))
