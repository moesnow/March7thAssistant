"""YaaGL 界面用到的环境检查。不依赖 Qt，只做只读检查：查权限、找窗口、截一帧验证。

不会启动 YaaGL，也不会激活窗口或发送任何键鼠事件，任务运行中检查同样安全。
"""
import io

from PIL import Image

from app.tools.adb_service import FAIL, PASS, SKIP, WARN, CheckResult
from module.game.yaagl_transport import (
    accessibility_allowed, find_game_pids, find_game_window, launcher_app_path, launcher_running,
    screen_recording_allowed, supported_platform, title_bar_pixels,
)
from module.localization import tr

CHECK_KEYS = ("system", "screen", "accessibility", "app", "window")
# Retina 抓图是物理像素，窗口边框会带来几像素偏差，按 16:9 近似判定。
_ASPECT_TOLERANCE = 0.02


def check_titles():
    return {
        "system": tr("系统"),
        "screen": tr("屏幕录制权限"),
        "accessibility": tr("辅助功能权限"),
        "app": tr("YaaGL"),
        "window": tr("游戏窗口"),
    }


def app_text(config=None):
    """向导和设置页里的一句话说明，只看安装情况，不启动 YaaGL。"""
    if not supported_platform():
        return tr("仅支持 macOS")
    path = launcher_app_path(_configured_path(config))
    if path:
        return path.rsplit("/", 1)[-1]
    return tr("正在运行") if launcher_running() else tr("没有找到 YaaGL")


def _configured_path(config):
    if config is None:
        from module.config import cfg
        config = cfg
    return getattr(config, "yaagl_app_path", None) or (config.get_value("yaagl_app_path")
                                                       if hasattr(config, "get_value") else "")


def run_environment_checks(report, config=None):
    """依次检查 YaaGL 运行环境，每得出一项结果就调用 `report(CheckResult)`。"""
    pending = list(CHECK_KEYS)

    def done(key, status, detail, guide=""):
        if key in pending:
            pending.remove(key)
        report(CheckResult(key, status, detail, guide))

    def skip_rest(detail=None):
        for key in list(pending):
            done(key, SKIP, detail or tr("前面的检查没有通过，这一项还没检查"))

    if not supported_platform():
        done("system", FAIL, tr("这台电脑不是 macOS"),
             tr("YaaGL 运行方式只在 Mac 上可用，请改用本地客户端、云·星穹铁道或安卓设备"))
        return skip_rest()
    done("system", PASS, tr("macOS"))

    restart = tr("授权后需要完全退出并重新打开小助手才会生效")
    allowed = screen_recording_allowed()
    if allowed is False:
        done("screen", FAIL, tr("没有开启"),
             tr("请在 系统设置 › 隐私与安全性 › 屏幕录制 里勾选小助手，{restart}").format(restart=restart))
    elif allowed is None:
        done("screen", WARN, tr("无法自动确认"),
             tr("请在 系统设置 › 隐私与安全性 › 屏幕录制 里确认已勾选小助手，{restart}").format(restart=restart))
    else:
        done("screen", PASS, tr("已开启"))

    trusted = accessibility_allowed()
    if trusted is False:
        done("accessibility", FAIL, tr("没有开启"),
             tr("请在 系统设置 › 隐私与安全性 › 辅助功能 里勾选小助手，否则按键和点击不会被游戏接收，"
                "{restart}").format(restart=restart))
    elif trusted is None:
        done("accessibility", WARN, tr("无法自动确认"),
             tr("请在 系统设置 › 隐私与安全性 › 辅助功能 里确认已勾选小助手，{restart}").format(restart=restart))
    else:
        done("accessibility", PASS, tr("已开启"))

    path = launcher_app_path(_configured_path(config))
    if path:
        done("app", PASS, path.rsplit("/", 1)[-1])
    elif launcher_running():
        done("app", PASS, tr("YaaGL 正在运行"))
    else:
        done("app", WARN, tr("没有找到 YaaGL.app"),
             tr("请安装 YaaGL 并在其中安装星穹铁道 PC 版；装在其他位置时，请在设置里填写 YaaGL App 路径"))

    window = find_game_window()
    if window is None:
        if find_game_pids():
            done("window", WARN, tr("星穹铁道正在启动，还没有出现游戏窗口"),
                 tr("请在 YaaGL 里确认游戏已启动、窗口没有最小化"))
        else:
            done("window", WARN, tr("游戏没有运行"),
                 tr("运行任务时会自动启动 YaaGL；也可以先在 YaaGL 里手动进入游戏并登录一次"))
        return
    png = _capture(window)
    if not png:
        done("window", FAIL, tr("窗口 {width}×{height}，但截图失败").format(
            width=int(window.width), height=int(window.height)),
             tr("请确认已开启「屏幕录制」权限，且游戏窗口没有被最小化，然后重新检查"))
        return
    try:
        image = Image.open(io.BytesIO(png))
        image.load()
    except Exception:
        done("window", FAIL, tr("截图无法解析，无法确认画面"),
             tr("请重新检查；持续出现时请把日志反馈给开发者"))
        return
    # 窗口截图带着 macOS 标题栏（1920×1080 的游戏画面截出来是 1920×1112），
    # 先按与任务相同的规则裁掉标题栏，再按游戏画面判断比例，不能误报分辨率不对。
    window_width, window_height = image.size
    title_bar = title_bar_pixels(window_width, window_height)
    if title_bar:
        image = image.crop((0, title_bar, window_width, window_height))
    width, height = image.size
    _, bright = image.convert("L").getextrema()
    if bright is not None and bright < 8:
        done("window", FAIL, tr("截图是全黑画面（{width}×{height}）").format(width=width, height=height),
             tr("屏幕录制权限没有生效，或游戏用了禁止截屏的渲染方式。请勾选「屏幕录制」后完全退出并重新打开小助手"))
        return
    detail = tr("窗口 {window}，画面 {pixels} 像素").format(
        window=f"{int(window.width)}×{int(window.height)}", pixels=f"{width}×{height}")
    if not _is_widescreen(width, height):
        done("window", WARN, detail,
             tr("画面比例不是 16:9，请在游戏内设置为 1920×1080 窗口模式并关闭 HDR"))
    else:
        done("window", PASS, detail)


def _is_widescreen(width, height):
    return bool(height) and abs(width / height - 1920 / 1080) <= _ASPECT_TOLERANCE


def _capture(window):
    try:
        from module.game.yaagl_transport import core
        return core().capture_window_png(window.number)
    except Exception:
        return b""
