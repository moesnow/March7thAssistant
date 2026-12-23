import sys
from dataclasses import dataclass

from qfluentwidgets import InfoBarPosition

from app.components.notice_bar import InfoBar
from app.tools.adb_service import backend_changes, display_connection
from module.config import cfg
from module.game.playcover_transport import supported_platform
from module.localization import tr
from utils.desktop_twin import in_desktop_twin
from utils.runs import read_active_run


@dataclass(frozen=True)
class BackendOption:
    value: str
    name: str
    description: str
    icon: str
    available: bool
    unavailable_reason: str = ""
    experimental: bool = False


def names():
    """所有运行方式的显示名称，包括当前系统不显示的那些。"""
    return {"local": tr("本地客户端"), "cloud": tr("云·星穹铁道"), "adb": tr("安卓设备"), "playcover": tr("PlayCover"),
            "yaagl": tr("YaaGL")}


def options(platform=None):
    """设置页和向导的运行方式卡片。

    macOS 不能运行 PC 版游戏，由实验性的 PlayCover 占用「本地客户端」的位置，Intel Mac 上置灰；
    macOS 额外提供实验性的 YaaGL（通过 Wine 运行 PC 版游戏）。Windows 和 Linux 保持原来的三张卡片。
    """
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        from module.game.yaagl_transport import supported_platform as yaagl_supported
        first = BackendOption("playcover", tr("PlayCover"), tr("在 Mac 上运行 iOS 版游戏。"), "FIF.GAME",
                              supported_platform(), tr("PlayCover 运行方式仅支持 Apple Silicon 芯片的 Mac"),
                              experimental=True)
        return (
            first,
            BackendOption("yaagl", tr("YaaGL"), tr("在 Mac 上运行 PC 版游戏。"), "FIF.APPLICATION",
                          yaagl_supported(), tr("YaaGL 运行方式仅支持 macOS"), experimental=True),
            BackendOption("cloud", tr("云·星穹铁道"), tr("通过浏览器运行云游戏。"), "FIF.CLOUD", True),
            BackendOption("adb", tr("安卓设备"), tr("通过 ADB 连接手机或模拟器。"), "FIF.PHONE", True),
        )
    first = BackendOption("local", tr("本地客户端"), tr("在这台电脑上运行 PC 版游戏。"), "FIF.APPLICATION",
                          platform == "win32", tr("当前系统不支持这种运行方式"))
    return (
        first,
        BackendOption("cloud", tr("云·星穹铁道"), tr("通过浏览器运行云游戏。"), "FIF.CLOUD", True),
        BackendOption("adb", tr("安卓设备"), tr("通过 ADB 连接手机或模拟器。"), "FIF.PHONE", True),
    )


def current(config=cfg):
    """Includes control_backend, ui_profile and a diagnostic for invalid configuration."""
    return display_connection(config)


def block_while_running(window, message):
    log_page = getattr(window, "runController", None)
    if (log_page and log_page.isTaskRunning()) or read_active_run() is not None:
        InfoBar.warning(tr("任务正在运行"), message, parent=window, position=InfoBarPosition.TOP)
        return True
    return False


def switch_backend(window, value):
    if in_desktop_twin() or value not in {o.value for o in options() if o.available}:
        return False
    connection = current()
    if connection.control_backend == value and not connection.error:
        return True
    if block_while_running(window, tr("请先停止任务，再切换游戏运行位置")):
        return False
    cfg.set_values(backend_changes(value))
    window.refreshBackendTasks()
    return True
