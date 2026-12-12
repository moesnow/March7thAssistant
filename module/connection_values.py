"""Normalize stored backend/profile choices without loading a configuration instance."""

# 由控制器直接取帧、发送触摸的设备后端，界面固定为 touch_720，共用触屏任务流。
# 设备端服务、云 App、剪贴板等安卓专有逻辑仍判断 backend == "adb"。
TOUCH_DEVICE_BACKENDS = frozenset({"adb", "playcover"})


def is_touch_device(backend):
    # 配置可能被写成列表等不可哈希的值，先确认是字符串，让设置页仍能按无效配置回退。
    return isinstance(backend, str) and backend in TOUCH_DEVICE_BACKENDS


def configured_backend(config):
    value = getattr(config, "control_backend", None)
    return ("cloud" if getattr(config, "cloud_game_enable", False) else "local") if value is None else value


def configured_profile(config):
    profile = getattr(config, "ui_profile", None)
    backend = getattr(config, "control_backend", None)
    if is_touch_device(backend) and profile in (None, "pc_1080"):
        return "touch_720"
    if backend is None and profile == "touch_720" and getattr(config, "cloud_game_enable", False):
        return "pc_1080"
    return "pc_1080" if profile is None else profile


def build_target_supported(config, *, touch=None):
    if touch is None:
        touch = configured_profile(config) == "touch_720"
    return not touch or is_touch_device(configured_backend(config))
