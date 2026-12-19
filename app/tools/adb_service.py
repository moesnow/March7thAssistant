"""ADB 界面用到的工具准备、设备发现、环境检查和错误指引。"""
import os
import re
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

import requests

from module.config import cfg
from module.config.platform import get_control_backend, get_ui_profile
from module.connection_values import is_touch_device
from module.game.adb import AdbGameController
from module.game.adb_transport import (
    RESOLUTION, Adb, AdbError, check_adb_environment, find_managed_adb, get_adb_game_client, list_adb_devices,
    managed_adb_directory, resolve_adb_path,
)
from module.game_clients import DEFAULT_GAME_CLIENT, find_game_client
from module.localization import tr
from module.logger import log
from module.update.download_proxy import get_update_download_requests_proxies


@dataclass(frozen=True)
class _PlatformToolsPackage:
    url: str
    size: int
    sha256: str
    executable: str
    files: tuple[str, ...]


DEFAULT_NETWORK_PORT = 5555
MUMU_ADDRESS = "127.0.0.1:16384"
_PLATFORM_TOOLS_VERSION = "37.0.1"
_PLATFORM_TOOLS_PACKAGES = {
    "win32": _PlatformToolsPackage(
        url=f"https://dl.google.com/android/repository/platform-tools_r{_PLATFORM_TOOLS_VERSION}-win.zip",
        # 大小取自 Google SDK 索引，SHA-256 与 WinGet 清单核对。
        size=8_044_989,
        sha256="45f4d63113e895ebde0c90f194099a4676b6ac653bd28d54314a9e022bbc1a99",
        executable="adb.exe",
        files=(
            "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "libwinpthread-1.dll",
            "NOTICE.txt", "source.properties",
        ),
    ),
    "darwin": _PlatformToolsPackage(
        url=f"https://dl.google.com/android/repository/platform-tools_r{_PLATFORM_TOOLS_VERSION}-darwin.zip",
        # 大小与 SHA-256 取自 Google 官方 platform-tools_r37.0.1-darwin.zip。
        size=16_110_554,
        sha256="ee39ad5967e95c2a07f04dbcbde96b1a0c916ba376096db5d2f498b7727a5d1d",
        executable="adb",
        files=("adb", "NOTICE.txt", "source.properties"),
    ),
}


def supports_adb_download() -> bool:
    return sys.platform in _PLATFORM_TOOLS_PACKAGES

# 环境检查项的固定顺序。resolution 只对模拟器报告。
CHECK_KEYS = ("adb", "server", "device", "android", "inject", "service", "display", "game", "resolution")

PASS, WARN, FAIL, SKIP = "pass", "warn", "fail", "skip"

_ADB_CONFIG_KEYS = ("adb_path", "adb_serial", "adb_device_type", "adb_game_client", "adb_service_jar", "adb_tap_ms")


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    state: str
    model: str | None = None
    android_version: str | None = None
    sdk: int | None = None
    device_type: str | None = None
    error_code: str | None = None
    error: str | None = None

    @property
    def ready(self):
        return self.state == "device" and self.error_code is None


@dataclass(frozen=True)
class CheckResult:
    key: str
    status: str
    detail: str
    guide: str = ""


def adb_config(config=None, **overrides):
    """取出 ADB 相关配置并固定触屏形态，环境检查不要求先切换设备后端。"""
    config = cfg if config is None else config
    if isinstance(config, SimpleNamespace):
        values = vars(config).copy()
    else:
        values = {key: config.get_value(key) for key in _ADB_CONFIG_KEYS}
    values.update(ui_profile="touch_720", control_backend="adb")
    values.update(overrides)
    return SimpleNamespace(**values)


# ---------- 设备后端 ----------

def display_connection(config=None):
    """构建界面用的连接设置。保留原配置，等待用户修正无效值。"""
    config = cfg if config is None else config
    error = None
    try:
        backend = get_control_backend(config)
    except ValueError as exc:
        backend = "local" if sys.platform == "win32" else "cloud"
        error = str(exc)
    try:
        profile = get_ui_profile(config).name
    except ValueError as exc:
        profile = "touch_720" if is_touch_device(backend) else "pc_1080"
        error = error or str(exc)
    desktop_ui = (
        bool(config.get_value("playcover_desktop_ui_enable", False))
        if hasattr(config, "get_value")
        else bool(getattr(config, "playcover_desktop_ui_enable", False))
    )
    return SimpleNamespace(
        control_backend=backend,
        ui_profile=profile,
        error=error,
        playcover_desktop_ui_enable=desktop_ui,
    )


def current_backend(config=None):
    return display_connection(config).control_backend


def backend_changes(backend, config=None):
    """切换设备后端要写入的配置。

    本地和云游戏沿用旧开关 `cloud_game_enable`，`control_backend` 留空，
    没用过触屏设备的配置文件因此保持原样。ADB 和 PlayCover 需要显式后端和触屏形态。
    """
    config = cfg if config is None else config
    if is_touch_device(backend):
        return {"control_backend": backend, "ui_profile": "touch_720"}
    changes = {}
    cloud = backend == "cloud"
    if config.get_value("control_backend") is not None:
        # 显式后端生效期间读到的旧开关是推导值，清空后端时必须把旧开关一并写明。
        changes.update(control_backend=None, cloud_game_enable=cloud)
    elif bool(config.get_value("cloud_game_enable")) != cloud:
        changes["cloud_game_enable"] = cloud
    profile = config.get_value("ui_profile")
    if profile not in (None, "pc_1080", "touch_720") or (
            is_touch_device(current_backend(config)) and profile == "touch_720"):
        changes["ui_profile"] = "pc_1080"
    return changes


# ---------- 工具准备 ----------

def download_adb(adb_path, *, cancelled) -> Path | None:
    """从 Google 安装 adb，完整校验后才将目录提供给自动查找。"""
    if cancelled():
        return None
    try:
        return resolve_adb_path(adb_path)
    except AdbError as error:
        if error.code != "adb_not_found":
            raise
    package_spec = _PLATFORM_TOOLS_PACKAGES.get(sys.platform)
    if package_spec is None:
        raise AdbError("adb_not_found", tr("未找到 adb"))
    root = managed_adb_directory()
    try:
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".download-", dir=root) as directory:
            staging = Path(directory)
            archive = staging / "platform-tools.zip"
            if not _download_platform_tools(archive, package_spec, cancelled) or cancelled():
                return None
            with ZipFile(archive) as package:
                for name in package_spec.files:
                    package.extract(f"platform-tools/{name}", staging)
            unpacked = staging / "platform-tools"
            executable = unpacked / package_spec.executable
            if sys.platform != "win32":
                os.chmod(executable, 0o755)
            Adb(executable).run("version")
            if cancelled():
                return None
            if path := find_managed_adb():
                return path
            # 原子移动整个目录，任务进程只会看到安装完成的 adb。
            suffix = staging.name.removeprefix(".download-")
            installed = root / f"platform-tools-{_PLATFORM_TOOLS_VERSION}-{suffix}"
            unpacked.rename(installed)
            log.info(f"已安装 adb {_PLATFORM_TOOLS_VERSION}：{installed}")
            return (installed / package_spec.executable).resolve()
    except requests.RequestException as error:
        log.warning(f"下载 adb 失败（{type(error).__name__}）")
        raise AdbError("adb_download_failed", tr("下载 adb 失败")) from error
    except AdbError as error:
        if error.code == "adb_download_failed":
            raise
        log.warning(f"下载的 adb 无法运行：{error}")
        raise AdbError("adb_install_failed", tr("安装 adb 失败")) from error
    except (OSError, BadZipFile, KeyError) as error:
        log.warning(f"安装 adb 失败：{error}")
        raise AdbError("adb_install_failed", tr("安装 adb 失败")) from error


def _download_platform_tools(path: Path, package_spec: _PlatformToolsPackage, cancelled) -> bool:
    # requests 的读取超时按单次读取计，另限制慢速下载的总耗时。
    deadline = monotonic() + 45
    digest = sha256()
    size = 0
    with requests.get(
        package_spec.url, stream=True, timeout=(5, 10),
        proxies=get_update_download_requests_proxies(), allow_redirects=False,
    ) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise requests.HTTPError(f"HTTP {response.status_code}")
        with path.open("wb") as file:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if cancelled():
                    return False
                if monotonic() >= deadline:
                    raise requests.Timeout()
                size += len(chunk)
                if size > package_spec.size:
                    break
                digest.update(chunk)
                file.write(chunk)
    if size != package_spec.size or digest.hexdigest() != package_spec.sha256:
        raise AdbError("adb_download_failed", tr("下载文件校验失败"))
    return True


# ---------- 设备发现 ----------

def normalize_address(text):
    """把用户输入整理成 `主机:端口`。只写主机时补上 adb 的默认端口。"""
    address = str(text or "").strip().replace("：", ":")
    if not address or re.search(r"\s", address):
        return None
    if re.fullmatch(r"\[[^\]]+\]", address) or ":" not in address:
        address = f"{address}:{DEFAULT_NETWORK_PORT}"
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) <= 65535:
        return None
    return address


def _device_info(device, config):
    if device.state != "device":
        return DeviceInfo(device.serial, device.state, device.model)
    try:
        environment = check_adb_environment(adb_config(config, adb_serial=device.serial, adb_device_type="auto"))
    except AdbError as error:
        return DeviceInfo(device.serial, device.state, device.model, error_code=error.code, error=str(error))
    return DeviceInfo(device.serial, device.state, environment.device.model, environment.android_version,
                      environment.sdk, environment.device_type)


def list_devices(config=None):
    """列出设备并补全型号、系统版本和设备类型。未授权、离线的设备也保留。"""
    config = adb_config(config)
    return [_device_info(device, config) for device in list_adb_devices(config.adb_path)]


def connect_device(address, config=None):
    """连接网络地址（模拟器或无线调试）并返回设备信息。失败时抛出 AdbError。"""
    environment = check_adb_environment(adb_config(config, adb_serial=address, adb_device_type="auto"))
    device = environment.device
    return DeviceInfo(device.serial, device.state, device.model, environment.android_version,
                      environment.sdk, environment.device_type)


# ---------- 错误指引 ----------

def configured_game_client(config=None):
    """配置里的游戏客户端。值无效时按官服显示，运行时另有报错。"""
    config = cfg if config is None else config
    value = vars(config).get("adb_game_client") if isinstance(config, SimpleNamespace) else config.get_value("adb_game_client")
    client = find_game_client(value or DEFAULT_GAME_CLIENT)
    return client if client is not None and client.available else find_game_client(DEFAULT_GAME_CLIENT)


def _install_guide(client):
    return tr("在设备上安装{game}，并先手动登录一次账号。").format(game=tr(client.title))


def error_guide(code, state=None, *, manual_action=None):
    """错误码对应的下一步做法。未收录的错误码返回通用提示。"""
    if code == "game_not_installed":
        return _install_guide(configured_game_client())
    if code == "manual_action_required":
        if manual_action == "exit_dialog":
            return tr("请在游戏退出确认框中选择取消，然后重新运行任务。")
        if manual_action == "login":
            return tr("请在手机或模拟器上完成登录或安全验证，然后重新运行任务。")
        return tr("请打开游戏，检查并处理屏幕上的提示，然后重新运行任务。")
    if code == "device_not_ready" and state == "unauthorized":
        return tr("手机上会弹出“允许 USB 调试吗？”，勾选“一律允许”后点“确定”。没有弹窗时重新插拔数据线，"
                  "或在开发者选项里点“撤销 USB 调试授权”后再连接。")
    if code == "adb_not_found" and supports_adb_download():
        return tr("在“Android 设备”中下载 adb，或在“高级设置”里选择已有的 adb。")
    guides = {
        "adb_not_found": tr("安装 Android Platform-Tools 并把它加入 PATH，或在“高级设置”里指定 adb 的位置，"
                            "也可以选模拟器自带的 adb。"),
        "adb_download_failed": tr("请检查网络连接是否正常"),
        "adb_install_failed": tr("请检查日志后重试"),
        "adb_server_restarted": tr("电脑上还有另一个版本的 adb（常见于模拟器和手机助手）在抢占服务端。"
                                   "关闭这些程序，或在“高级设置”里把 adb 路径改成它们使用的那一个，然后重试。"),
        "adb_timeout": tr("adb 没有响应。重新插拔数据线或重启模拟器后重试。"),
        "adb_failed": tr("adb 命令执行失败。重新插拔数据线或重启模拟器后重试。"),
        "device_not_found": tr("用数据线连接手机，并在开发者选项里打开“USB 调试”。"
                               "模拟器请在“Android 设备”里输入地址连接，MuMu 默认是 127.0.0.1:16384。"),
        "multiple_devices": tr("检测到多台设备，请在“Android 设备”里选择要使用的那一台。"),
        "device_not_ready": tr("设备已连接但还不能使用。重新插拔数据线或重启模拟器，然后点“刷新”。"),
        "android_version": tr("ADB 模式需要 Android 10 或更高版本，请换一台设备，或改用模拟器。"),
        "display_size": tr("读不到设备的屏幕分辨率。解锁设备并保持亮屏后重试。"),
        "device_type": tr("请在“高级设置”里重新选择设备类型。"),
        "emulator_resolution": tr("在模拟器设置里把分辨率改成 1280×720（横屏、240 DPI），重启模拟器后重试。"),
        "emulator_input_unsupported": tr("这台模拟器的 Android 版本低于 14，不能直接使用模拟器画面。"
                                         "请在“高级设置”里把设备类型改回“自动判断”。"),
        "game_client": tr("请在“游戏客户端”里重新选择设备上安装的游戏。"),
        "cloud_time_exhausted": tr("云·星穹铁道的可用时长不够了。等有新的免费时长后再运行；"
                                   "有星云币时长又想用的话，在本页“云·星穹铁道”里打开“使用付费时长”。"),
        "cloud_paid_time_disabled": tr("云·星穹铁道要求用星云币时长才能进入游戏。确定要用的话，"
                                       "在本页“云·星穹铁道”里打开“使用付费时长”。"),
        "cloud_time_unreadable": tr("在设备上打开云·星穹铁道，确认大厅能正常显示免费时长，然后重新运行。"),
        "cloud_queue_timeout": tr("排队超过了“最大排队等待时间”。可以错开高峰再运行，或在本页“云·星穹铁道”里调大这个时间或设为“无限制”。"),
        "cloud_queue_time_config": tr("在本页“云·星穹铁道”里重新设置“最大排队等待时间”。"),
        "cloud_app_start_timeout": tr("在设备上打开云·星穹铁道，看看是否需要登录、网络是否正常、有没有弹窗挡住，然后重新运行。"),
        "cloud_app_input_unconfirmed": tr("云·星穹铁道的页面一直没有响应点按。在设备上打开它，关掉弹窗后重新运行。"),
        "cloud_mobile_data_disabled": tr("让设备连上 Wi-Fi 后重新运行。确定要用流量的话，在本页“云·星穹铁道”里打开“允许使用移动数据”。"),
        "cloud_floating_ball": tr("运行过程中触发了云·星穹铁道的悬浮球，弹出的菜单遮挡了游戏界面。"
                                  "请先在设备上手动打开云·星穹铁道，将悬浮球移动到不遮挡任何按钮位置的区域后再重新运行。"),
        "jar_not_found": tr("缺少设备端服务文件。请重新解压完整的程序包；"
                            "从源码运行时先在 Android 目录执行 gradlew :device-service:assemble。"),
        "service_busy": tr("设备正被另一个任务占用，或上一次运行还在收尾。"
                           "等十几秒后重试；有任务在运行时先等它结束。"),
        "service_start": tr("设备端服务没能启动。重新插拔数据线后重试，仍然失败时重启设备。"),
        "service_version": tr("设备端服务和本程序的版本不一致，请把程序更新到最新版本后重试。"),
        "protocol_mismatch": tr("设备端服务和本程序的版本不一致，请把程序更新到最新版本后重试。"),
        "inject_denied": tr("系统拒绝了触摸注入。小米、红米手机请在开发者选项里打开“USB 调试（安全设置）”，"
                            "OPPO、一加、真我手机请打开“禁止权限监控”（新版 ColorOS 可能叫“禁用系统优化”），"
                            "其他品牌请打开名称相近的开关，然后重新插拔数据线。"),
        "touch_unresponsive": tr("多次点按标题界面仍无响应。请先确认游戏里没有弹窗挡住画面；若画面正常却点不动，"
                                 "请在开发者选项里打开对应品牌的模拟点击/权限开关（如 OPPO、一加、真我的“禁止权限监控”或“禁用系统优化”，"
                                 "小米、红米的“USB 调试（安全设置）”），再重新连接重试。"),
        "display_scale_abnormal": tr("检测到游戏已进入标题画面，但画面存在缩放或模糊导致无法识别按钮。"
                                     "请先彻底退出游戏后台，关闭系统省电模式、护眼模式、智能分辨率，以及手机自带游戏助手/游戏空间的"
                                     "分辨率调节、超分、低功耗画质选项（或将游戏移出游戏空间），再重新运行任务。"),
        "disconnected": tr("设备连接断开了。检查数据线，或确认模拟器还在运行，重新连接后再运行任务。"),
        "game_exited": tr("游戏进程被关闭了，可能是系统清理了后台。请把游戏加入自启动和省电白名单，"
                          "不要在最近任务里一键清理，然后重新运行任务。"),
        "move_back_failed": tr("游戏没能回到虚拟屏。请在设备上结束游戏，然后重新运行任务。"),
        "game_start_timeout": tr("游戏没有在限定时间内进入主界面。请确认账号已登录、网络正常，"
                                 "必要时先在设备上手动进入一次游戏。"),
        "frame_timeout": tr("长时间取不到新的游戏画面。请确认设备没有锁屏，然后重新运行任务。"),
        "desktop_task_unsupported": tr("这个任务只能在本地或云游戏后端运行，请切换设备后端后再运行。"),
        "update_unsupported": tr("请在 Android 设备上通过游戏自带的更新流程更新游戏。"),
        "text_unsupported": tr("ADB 模式不能代替你输入文字，请在设备上手动输入。"),
        "ui_profile": tr("请在本页把设备后端重新选择为“Android 设备（ADB）”。"),
        "tap_duration": tr("请在“高级设置”里把点按时长改为 1 到 10000 毫秒之间的整数。"),
    }
    return guides.get(code) or tr("请按提示处理后重试。仍然失败时，把运行页的日志发给开发者。")


# ---------- 环境检查 ----------

def check_titles():
    return {
        "adb": tr("adb 工具"),
        "server": tr("adb 服务端"),
        "device": tr("设备连接与 USB 调试授权"),
        "android": tr("Android 版本"),
        "inject": tr("触摸注入权限"),
        "service": tr("设备端服务"),
        "display": tr("虚拟屏"),
        "game": tr("游戏安装"),
        "resolution": tr("模拟器分辨率"),
    }


def _check_injection(environment):
    injection = environment.check_touch_injection()
    if injection.allowed is None:
        return CheckResult("inject", WARN, tr("没能读到系统的触摸注入权限"), tr(
            "可以先运行任务试试。如果提示“拒绝触摸注入”，请在开发者选项里打开“USB 调试（安全设置）”或名称相近的开关。"))
    if injection.allowed:
        detail = (tr("已开启“USB 调试（安全设置）”") if injection.usb_debugging_security_enabled
                  else tr("系统允许通过 USB 调试注入触摸"))
        return CheckResult("inject", PASS, detail)
    if injection.usb_debugging_security_enabled is False:
        return CheckResult("inject", FAIL, tr("没有开启“USB 调试（安全设置）”，小助手无法点击游戏"), tr(
            "打开“设置 → 更多设置 → 开发者选项”，开启“USB 调试（安全设置）”。"
            "系统会要求登录小米账号并插入 SIM 卡，开启后重新插拔数据线。"))
    return CheckResult("inject", FAIL, tr("系统没有允许通过 USB 调试注入触摸，小助手无法点击游戏"), tr(
        "在开发者选项里打开“USB 调试（安全设置）”“禁止权限监控”或名称相近的开关，然后重新插拔数据线。"))


def _check_resolution(environment, config):
    width, height = environment.display_size
    if sorted((width, height)) == sorted(RESOLUTION):
        return CheckResult("resolution", PASS, tr("模拟器分辨率为 1280×720"))
    detail = tr("模拟器当前分辨率为 {width}×{height}").format(width=width, height=height)
    if environment.sdk >= 34 or config.adb_device_type == "emulator":
        return CheckResult("resolution", FAIL, detail, error_guide("emulator_resolution"))
    return CheckResult("resolution", WARN, detail, tr(
        "这台模拟器会改用独立的虚拟屏运行，当前分辨率不影响使用。"
        "想直接使用模拟器画面时，再把分辨率改成 1280×720 横屏。"))


def _selected_device(devices, serial):
    serial = str(serial or "").strip()
    if serial:
        return next((device for device in devices if device.serial == serial), None)
    return devices[0] if len(devices) == 1 else None


def run_environment_checks(report, config=None, controller_factory=None):
    """依次检查 ADB 环境，每得出一项结果就调用 `report(CheckResult)`。

    会短暂启动设备端服务并建立虚拟屏，检查结束后立即释放。不会启动游戏。
    """
    config = adb_config(config)
    pending = [key for key in CHECK_KEYS if key != "resolution"]
    try:
        client = get_adb_game_client(config)
    except AdbError as error:
        # 客户端配置无效时只标出这一项，其余按官服继续检查连接。
        client = None
        config = adb_config(config, adb_game_client=DEFAULT_GAME_CLIENT)
        game_error = error

    def done(key, status, detail, guide=""):
        if key in pending:
            pending.remove(key)
        report(CheckResult(key, status, detail, guide))

    def skip_rest():
        for key in list(pending):
            done(key, SKIP, tr("前面的检查没有通过，这一项还没检查"))

    try:
        path = resolve_adb_path(config.adb_path)
    except AdbError as error:
        done("adb", FAIL, str(error), error_guide(error.code))
        return skip_rest()
    done("adb", PASS, str(path))

    try:
        devices = list_adb_devices(config.adb_path)
    except AdbError as error:
        if error.code != "adb_server_restarted":
            done("server", FAIL, str(error), error_guide(error.code))
            return skip_rest()
        done("server", WARN, tr("adb 服务端刚被重启，电脑上还有其他版本的 adb 在运行"),
             error_guide(error.code))
        try:
            devices = list_adb_devices(config.adb_path)
        except AdbError as retry_error:
            done("device", FAIL, str(retry_error), error_guide(retry_error.code))
            return skip_rest()
    else:
        done("server", PASS, tr("没有其他版本的 adb 抢占服务端"))

    try:
        environment = check_adb_environment(config)
    except AdbError as error:
        if error.code == "android_version":
            device = _selected_device(devices, config.adb_serial)
            done("device", PASS, tr("{name} 已连接并授权").format(
                name=(device.model or device.serial) if device else tr("设备")))
            done("android", FAIL, str(error), error_guide(error.code))
        else:
            device = _selected_device(devices, config.adb_serial)
            done("device", FAIL, str(error), error_guide(error.code, device.state if device else None))
        return skip_rest()

    device = environment.device
    done("device", PASS, tr("{name}（{serial}）已连接并授权").format(
        name=device.model or device.serial, serial=device.serial))
    done("android", PASS, tr("Android {version}（API {sdk}）").format(
        version=environment.android_version, sdk=environment.sdk))
    injection = _check_injection(environment)
    done(injection.key, injection.status, injection.detail, injection.guide)
    if client is None:
        done("game", FAIL, str(game_error), error_guide(game_error.code))
    elif environment.game_installed:
        done("game", PASS, tr("已安装{game}").format(game=tr(client.title)))
    else:
        others = [other for name in environment.other_clients if (other := find_game_client(name))]
        guide = (tr("设备上装的是{game}，可以在上方“游戏客户端”里改选。").format(
            game="、".join(tr(other.label) for other in others)) if others else _install_guide(client))
        done("game", FAIL, tr("设备上没有安装{game}").format(game=tr(client.title)), guide)
    if environment.device_type == "emulator":
        report(_check_resolution(environment, config))

    controller = (controller_factory or AdbGameController)(config)
    try:
        try:
            controller.connect()
            version = controller.get_runtime_status().service_version
        except AdbError as error:
            done("service", FAIL, str(error), error_guide(error.code))
            return skip_rest()
        if client is not None and client.cloud and "multiple_main_activities" not in controller.service_features():
            done("service", FAIL, tr("启动云·星穹铁道 App 需要新版设备端服务，请更新 adb_service_jar"),
                 error_guide("service_version"))
            return skip_rest()
        done("service", PASS, tr("设备端服务已启动，版本 {version}").format(version=version))
        try:
            display_id = controller.prepare_display()
        except AdbError as error:
            done("display", FAIL, str(error), error_guide(error.code))
        else:
            if display_id == 0:
                done("display", PASS, tr("直接使用模拟器画面（display 0），不需要虚拟屏"))
            else:
                done("display", PASS, tr("已建立 1280×720 虚拟屏（display {display}），检查结束后释放").format(
                    display=display_id))
    finally:
        try:
            controller.close()
        except Exception:
            pass
