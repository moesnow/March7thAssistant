"""PlayCover 界面用到的环境检查和客户端说明。不依赖 Qt。"""
import time

from app.tools.adb_service import FAIL, PASS, SKIP, WARN, CheckResult
from module.game.playcover import RESOLUTION, game_port, open_game_client, resolve_game_bundle
from module.game.playcover_transport import (
    GAME_BUNDLES, PlayCoverError, find_game_pid, game_window_onscreen, installed_game_bundles, playcover_installed,
    read_game_settings, supported_platform,
)
from module.localization import tr

CHECK_KEYS = ("chip", "playcover", "game", "maatools", "connection")
_CONNECT_SECONDS = 3.0


def client_name(bundle):
    return {"com.miHoYo.hkrpg": tr("国服"), "com.HoYoverse.hkrpgoversea": tr("国际服")}.get(bundle, bundle)


def check_titles():
    return {
        "chip": tr("芯片"),
        "playcover": tr("PlayCover"),
        "game": tr("游戏客户端"),
        "maatools": tr("MaaTools"),
        "connection": tr("游戏连接"),
    }


def client_text():
    """向导里显示的一句话。只看安装情况，不连接游戏。"""
    if not supported_platform():
        return tr("仅支持 Apple Silicon")
    if not playcover_installed():
        return tr("没有找到 PlayCover")
    installed = installed_game_bundles()
    if not installed:
        return tr("PlayCover 中没有安装星穹铁道")
    return tr("、").join(client_name(bundle) for bundle in installed)


def _maatools_result(bundle):
    settings = read_game_settings(bundle)
    if settings is None:
        return WARN, tr("没有读到 PlayCover 中的游戏设置，将按默认端口 1717 连接"), tr(
            "请在 PlayCover 中打开这个游戏的设置，确认已开启 MaaTools")
    if not settings.maa_tools:
        return FAIL, tr("没有开启"), tr(
            "请在 PlayCover 中右键游戏 › 设置，开启 MaaTools 后完全退出并重新打开游戏。"
            "设置里没有 MaaTools 时，说明当前 PlayCover 不是支持 MaaTools 的版本")
    return PASS, tr("已开启，端口 {port}").format(port=settings.port), ""


def run_environment_checks(report):
    """依次检查 PlayCover 环境，每得出一项结果就调用 `report(CheckResult)`。

    游戏正在运行时会短暂连接 MaaTools 读取画面尺寸，不会启动游戏，也不会点击。
    """
    pending = list(CHECK_KEYS)

    def done(key, status, detail, guide=""):
        if key in pending:
            pending.remove(key)
        report(CheckResult(key, status, detail, guide))

    def skip_rest(detail=None):
        for key in list(pending):
            done(key, SKIP, detail or tr("前面的检查没有通过，这一项还没检查"))

    if not supported_platform():
        done("chip", FAIL, tr("这台电脑不是 Apple Silicon 芯片的 Mac"),
             tr("PlayCover 运行方式仅支持 Apple Silicon 芯片的 Mac，请改用云·星穹铁道或安卓设备"))
        return skip_rest()
    done("chip", PASS, tr("Apple Silicon"))

    if not playcover_installed():
        done("playcover", FAIL, tr("没有找到 PlayCover"),
             tr("请安装支持 MaaTools 的 PlayCover 版本（hguandl/PlayCover），并在其中安装星穹铁道 iOS 版"))
        return skip_rest()
    done("playcover", PASS, tr("已安装"))

    try:
        bundle = resolve_game_bundle()
    except PlayCoverError as error:
        if error.code != "game_ambiguous":
            done("game", FAIL, str(error))
            return skip_rest()
        running = [b for b in GAME_BUNDLES if find_game_pid(b) is not None]
        if len(running) > 1:
            done("game", FAIL, tr("国服和国际服正在同时运行"), tr("请先关闭不需要的那一个，只保留要运行的游戏"))
            skip_detail = tr("两个游戏正在同时运行，只保留一个后可以检查连接")
        else:
            # 两个客户端都装了但都没运行：运行任务前打开其中一个就能运行，逐个检查 MaaTools 设置。
            done("game", WARN, tr("国服和国际服都已安装"), tr("运行任务前，请先打开要运行的那一个"))
            skip_detail = tr("游戏没有运行，打开要运行的那一个游戏后可以检查连接")
        bundles = installed_game_bundles() or tuple(running)
        results = [(b, *_maatools_result(b)) for b in bundles]
        status = FAIL if any(r[1] == FAIL for r in results) else WARN if any(r[1] == WARN for r in results) else PASS
        done("maatools", status, tr("；").join(tr("{client}：{detail}").format(client=client_name(b), detail=detail)
                                               for b, _, detail, _ in results),
             next((guide for *_, guide in results if guide), ""))
        return skip_rest(skip_detail)

    pid = find_game_pid(bundle)
    text = tr("{client}（{bundle}），正在运行") if pid else tr("{client}（{bundle}）")
    done("game", PASS, text.format(client=client_name(bundle), bundle=bundle))

    status, detail, guide = _maatools_result(bundle)
    done("maatools", status, detail, guide)
    if status == FAIL:
        return skip_rest()
    if pid is None:
        return done("connection", SKIP, tr("游戏没有运行。运行任务时会自动在后台启动游戏"),
                    tr("想现在检查连接，可以先在 PlayCover 中打开游戏，再重新检查"))

    try:
        port = game_port(bundle)
        client, (width, height), version = open_game_client(
            port, bundle, deadline=time.monotonic() + _CONNECT_SECONDS)
    except Exception as error:
        code = getattr(error, "code", None)
        guide = (tr("开启 MaaTools 或修改端口后，需要完全退出游戏再重新打开") if code == "not_listening" else "")
        return done("connection", FAIL, str(error), guide)
    client.close()
    detail = tr("已连接，画面 {width}×{height}，MaaTools 协议 v{version}").format(
        width=width, height=height, version=version)
    if game_window_onscreen(pid) is False:
        return done("connection", WARN, detail, tr("游戏窗口已最小化。运行任务前请还原窗口；窗口可以被遮挡或放在其他屏幕，但不能最小化"))
    if (width, height) != RESOLUTION:
        return done("connection", WARN, detail, tr("截图会缩放到 1280×720，建议在 PlayCover 的游戏设置中把分辨率设为 1280×720"))
    done("connection", PASS, detail)
