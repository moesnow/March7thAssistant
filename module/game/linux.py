"""Linux（Wine/Proton）本地客户端接口边界。

游戏本体是 Wine prefix 里的 Windows 程序：助手通过 X11 窗口属性
（_NET_WM_NAME、_NET_WM_PID、_NET_FRAME_EXTENTS、_NET_ACTIVE_WINDOW 等）
发现游戏窗口，通过 /proc 识别游戏进程，用 wine 启动游戏，用 psutil 终止游戏。
只依赖标准 X11 协议语义，X11 会话和 XWayland 下均可工作；
Flatpak 里运行的游戏与宿主机共享 /proc 和 X 显示，进程按命令行匹配，
窗口按标题匹配，因此无需特殊处理即可被识别（启动方式见 phase 2）。

构造和导入本模块不会访问系统；测试使用替身，不访问游戏。
"""
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from module.game.base import GameControllerBase


# ---------------------------------------------------------------------------
# 进程识别：Wine/Proton/Flatpak 下进程名可能被截断或路径位于沙箱内，
# 依次按 comm、命令行、可执行文件路径匹配，任一命中即认为是游戏进程。
# ---------------------------------------------------------------------------

def stems_of(process_name) -> frozenset:
    """期望的进程名集合（带/不带 .exe，小写），与 LocalGameController 的命名一致。"""
    name = str(process_name or "").strip().lower()
    if not name:
        return frozenset()
    if name.endswith(".exe"):
        return frozenset({name[:-4]})
    return frozenset({name, f"{name}.exe"})


def _basename_stem(path_or_name) -> str:
    """取路径或进程名的 stem（小写、去 .exe）。Wine 命令行里可能出现反斜杠路径。"""
    text = str(path_or_name or "").replace("\\", "/")
    base = text.rsplit("/", 1)[-1]
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base.lower()


def process_matches(proc, expected_stems) -> bool:
    if not expected_stems:
        return False
    try:
        if _basename_stem(proc.info.get("name")) in expected_stems:
            return True
    except Exception:
        pass
    try:
        for arg in proc.cmdline():
            if _basename_stem(arg) in expected_stems:
                return True
    except Exception:
        pass
    try:
        exe = proc.exe()
        if exe and _basename_stem(exe) in expected_stems:
            return True
    except Exception:
        pass
    return False


def find_game_processes(process_name):
    expected = stems_of(process_name)
    if not expected:
        return []
    import psutil
    found = []
    for proc in psutil.process_iter(attrs=["pid", "name"]):
        try:
            if process_matches(proc, expected):
                found.append(proc)
        except Exception:
            continue
    return found


def process_running(process_name) -> bool:
    """游戏进程是否在运行（Windows 侧 WindowsInputApi.process_running 的 Linux 对应）。"""
    return bool(find_game_processes(process_name))


def terminate_game_processes(process_name, *, executable=None, executables=None,
                             termination_timeout=10) -> bool:
    """终止属于当前用户的游戏进程；executable(s) 提供时要求实际可执行文件路径相符。

    与 LocalGameController.terminate_named_process 的 Windows 语义一致：
    只处理当前用户的进程，terminate 超时后 kill。
    """
    expected = stems_of(process_name)
    if not expected:
        return False
    import getpass
    import psutil

    current_user = getpass.getuser()
    allowed_paths = set()
    for item in [executable, *(executables or ())]:
        if item:
            allowed_paths.add(os.path.normcase(os.path.abspath(item)))
    success = False
    for proc in find_game_processes(process_name):
        try:
            user = (proc.info.get("username") or "").split("\\")[-1]
            if user != current_user:
                continue
            if allowed_paths:
                try:
                    if os.path.normcase(os.path.abspath(proc.exe())) not in allowed_paths:
                        continue
                except Exception:
                    # 可执行文件路径读不到（如 Flatpak 沙箱内）时不按路径排除，交给名称匹配。
                    pass
            proc.terminate()
            try:
                proc.wait(timeout=termination_timeout)
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            success = True
        except Exception:
            continue
    return success


# ---------------------------------------------------------------------------
# Wine 启动
# ---------------------------------------------------------------------------

def find_wine():
    for name in ("wine", "wine64"):
        path = shutil.which(name)
        if path:
            return path
    return None


def wine_available() -> bool:
    return find_wine() is not None


def launch_game(game_path):
    """用 wine 启动游戏，返回 Popen。游戏目录作为工作目录，继承当前会话的 DISPLAY 等环境。

    Proton 玩家若没有安装 wine，可以从 Steam/启动器自行启动游戏，助手会接管运行中的实例。
    """
    wine = find_wine()
    if wine is None:
        raise FileNotFoundError(
            "未找到 wine，请安装 wine 后重试；或在 Steam/启动器中启动游戏，助手会接管运行中的游戏"
        )
    directory = os.path.dirname(os.path.abspath(game_path)) or None
    return subprocess.Popen([wine, game_path], cwd=directory)


# Honkers Railway Launcher 的 Flatpak 应用 ID；游戏路径、Wine、DXVK 等
# 运行环境都由该启动器配置管理，助手只负责把游戏拉起来。
FLATPAK_APP_ID = "moe.launcher.the-honkers-railway-launcher"


def find_flatpak():
    return shutil.which("flatpak")


def launch_via_flatpak():
    """通过 Honkers Railway Launcher（Flatpak）启动游戏，返回 Popen。

    --just-run-game 在补丁或预下载未完成时也会直接拉起游戏，适合无人值守；
    游戏未就绪时启动器会退回打开自己的窗口，助手照常等待游戏窗口出现。
    """
    flatpak = find_flatpak()
    if flatpak is None:
        raise FileNotFoundError("未找到 flatpak，请安装 Flatpak 与 Honkers Railway Launcher 后重试")
    installed = subprocess.run([flatpak, "info", FLATPAK_APP_ID],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if installed.returncode != 0:
        raise FileNotFoundError(f"未安装 Flatpak 应用 {FLATPAK_APP_ID}，请先安装 Honkers Railway Launcher")
    return subprocess.Popen([flatpak, "run", FLATPAK_APP_ID, "--just-run-game"])


# ---------------------------------------------------------------------------
# X11 窗口查询与操作
# ---------------------------------------------------------------------------

_LOCK = threading.RLock()
_DISPLAY = None
_ATOMS = {}


class XlibUnavailable(OSError):
    """Xlib 不可用或无法连接 X 显示（纯 Wayland 无 XWayland、锁屏等）。"""


def _display():
    global _DISPLAY
    with _LOCK:
        if _DISPLAY is None:
            try:
                from Xlib import display as xdisplay
            except ImportError as error:
                raise XlibUnavailable("缺少 python3-xlib，无法查询 X11 窗口") from error
            try:
                _DISPLAY = xdisplay.Display()
            except Exception as error:
                raise XlibUnavailable(f"无法连接 X 显示：{error}") from error
        return _DISPLAY


def _reset_display():
    global _DISPLAY
    with _LOCK:
        display = _DISPLAY
        _DISPLAY = None
    if display is not None:
        try:
            display.close()
        except Exception:
            pass


def _atom(name):
    with _LOCK:
        atom = _ATOMS.get(name)
        if atom is None:
            atom = _display().intern_atom(name)
            _ATOMS[name] = atom
        return atom


def _prop_value(prop):
    """读取属性值。python3-xlib 0.15 对 format 8 属性返回 (format, data) 元组，这里统一解包。"""
    if prop is None:
        return None
    value = prop.value
    if isinstance(value, tuple) and len(value) == 2 and value[0] in (8, 16, 32):
        value = value[1]
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return value


def _xwindow(xid):
    """按 xid 取窗口对象；后续属性查询在窗口失效时抛 Xlib.error.BadWindow。"""
    return _display().create_resource_object("window", int(xid))


def _handle_error(error):
    """显示连接断开时丢弃旧 Display，下次调用重新连接；其余错误不处理。"""
    try:
        from Xlib import error as xerror
        if isinstance(error, xerror.DisplayError):
            _reset_display()
    except Exception:
        pass


def window_alive(xid) -> bool:
    if not xid:
        return False
    try:
        with _LOCK:
            _xwindow(xid).get_attributes()
        return True
    except Exception as error:
        _handle_error(error)
        return False


def _window_title(window):
    title = _prop_value(window.get_full_property(_atom("_NET_WM_NAME"), _atom("UTF8_STRING")))
    if isinstance(title, str) and title:
        return title
    title = _prop_value(window.get_wm_name())
    if isinstance(title, str):
        return title
    return ""


def _window_pid(window):
    value = _prop_value(window.get_full_property(_atom("_NET_WM_PID"), _atom("CARDINAL")))
    try:
        if value:
            return int(value[0])
    except (TypeError, IndexError, ValueError):
        pass
    return None


def _window_wm_class(window):
    try:
        wm_class = window.get_wm_class()
    except Exception:
        return None
    if isinstance(wm_class, (tuple, list)) and wm_class:
        return tuple(str(item) for item in wm_class)
    return None


def _top_level_windows():
    """根窗口下的普通顶层窗口（排除 override-redirect 的弹出层）。"""
    with _LOCK:
        display = _display()
        root = display.screen().root
        windows = []
        for child in root.query_tree().children:
            try:
                if child.get_attributes().override_redirect:
                    continue
                windows.append(child)
            except Exception:
                continue
        return windows


def _frame_extents(window):
    value = _prop_value(window.get_full_property(_atom("_NET_FRAME_EXTENTS"), _atom("CARDINAL")))
    if value is not None and len(value) >= 4:
        try:
            left, right, top, bottom = (int(item) for item in value[:4])
            return left, right, top, bottom
        except (TypeError, ValueError):
            pass
    return 0, 0, 0, 0


def window_geometry(xid):
    """窗口在根窗口坐标系下的边框矩形与客户区尺寸。窗口失效时返回 None。"""
    try:
        with _LOCK:
            display = _display()
            window = _xwindow(xid)
            left_border, right_border, top_border, bottom_border = _frame_extents(window)
            geometry = window.get_geometry()
            origin = window.translate_coords(display.screen().root, 0, 0)
            client_width = int(geometry.width)
            client_height = int(geometry.height)
            return {
                "left": int(origin.x) - left_border,
                "top": int(origin.y) - top_border,
                "width": client_width + left_border + right_border,
                "height": client_height + top_border + bottom_border,
                "client_left": int(origin.x),
                "client_top": int(origin.y),
                "client_width": client_width,
                "client_height": client_height,
            }
    except Exception as error:
        _handle_error(error)
        return None


@dataclass
class GameWindow:
    """游戏窗口快照。left/top/width/height 为根坐标下的边框矩形，与客户区尺寸分列。"""

    xid: int
    pid: int | None
    title: str
    left: int
    top: int
    width: int
    height: int
    client_width: int
    client_height: int

    @property
    def minimized(self) -> bool:
        return is_minimized(self.xid)

    @property
    def focused(self) -> bool:
        return is_focused(self.xid)


def _snapshot(window, xid):
    geometry = window_geometry(xid)
    if geometry is None:
        return None
    return GameWindow(
        xid=xid,
        pid=_window_pid(window),
        title=_window_title(window),
        left=geometry["left"],
        top=geometry["top"],
        width=geometry["width"],
        height=geometry["height"],
        client_width=geometry["client_width"],
        client_height=geometry["client_height"],
    )


def find_window(title, process_name=None):
    """查找游戏窗口，按可信度排序：

    1. 标题精确匹配且进程吻合（最高）；2. 标题精确匹配；
    3. 进程吻合且 WM_CLASS 含标题；4. 进程吻合的任意可见窗口（取最大）。

    与 Windows 侧 FindWindow('UnityWndClass', title) 对应；Linux 下标题一致即认为命中，
    进程吻合时更可信。找不到返回 None。
    """
    if not title:
        return None
    game_pids = set()
    if process_name:
        try:
            game_pids = {proc.pid for proc in find_game_processes(process_name)}
        except Exception:
            game_pids = set()
    try:
        windows = _top_level_windows()
    except Exception as error:
        _handle_error(error)
        return None

    from Xlib import X
    lowered = title.lower()
    candidates = []
    for window in windows:
        try:
            xid = window.id
            if window.get_attributes().map_state != X.IsViewable:
                continue
            snapshot = _snapshot(window, xid)
        except Exception as error:
            _handle_error(error)
            continue
        if snapshot is None or snapshot.client_width <= 0 or snapshot.client_height <= 0:
            continue
        pid_match = bool(game_pids) and snapshot.pid in game_pids
        area = snapshot.client_width * snapshot.client_height
        if snapshot.title == title:
            candidates.append((2 if pid_match else 1, area, snapshot))
            continue
        if not pid_match:
            continue
        wm_class = _window_wm_class(window)
        if wm_class and any(lowered in item.lower() for item in wm_class):
            candidates.append((1, area, snapshot))
        else:
            candidates.append((0, area, snapshot))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1]))
    return candidates[0][2]


def client_size(xid):
    geometry = window_geometry(xid)
    if geometry is None:
        return None
    return geometry["client_width"], geometry["client_height"]


def is_focused(xid) -> bool:
    if not xid:
        return False
    try:
        with _LOCK:
            display = _display()
            active = _prop_value(
                display.screen().root.get_full_property(_atom("_NET_ACTIVE_WINDOW"), _atom("WINDOW"))
            )
        return bool(active) and int(active[0]) == int(xid)
    except Exception as error:
        _handle_error(error)
        return False


def is_minimized(xid) -> bool:
    if not xid:
        return False
    from Xlib import X
    try:
        with _LOCK:
            window = _xwindow(xid)
            if window.get_attributes().map_state != X.IsViewable:
                return True
            state = _prop_value(window.get_full_property(_atom("_NET_WM_STATE"), _atom("ATOM")))
        return bool(state) and _atom("_NET_WM_STATE_HIDDEN") in [int(item) for item in state]
    except Exception as error:
        _handle_error(error)
        return False


def _send_root_message(client_type, values):
    """向根窗口发送 EWMH client message（python3-xlib 0.15 需要手工拼装事件二进制）。"""
    from Xlib import X
    from Xlib.protocol import event, request

    padded = list(values[:5]) + [0] * (5 - len(values[:5]))
    with _LOCK:
        display = _display()
        root = display.screen().root
        wire = (
            struct.pack("<BBHII", X.ClientMessage, 32, 0, root.id, client_type)
            + struct.pack("<5I", *padded)
        )
        message = event.ClientMessage(binarydata=wire, display=display.display)
        request.SendEvent(
            display=display.display,
            propagate=0,
            destination=root.id,
            event_mask=X.SubstructureRedirectMask,
            event=message,
        )


def activate(xid, attempts=3, interval=0.15) -> bool:
    """把窗口切换到前台：raise + 输入焦点 + _NET_ACTIVE_WINDOW 消息，逐次确认为准。

    部分窗口管理器（如 kwin/XWayland）会忽略 _NET_ACTIVE_WINDOW 消息，
    raise_window + set_input_focus 在其下可靠生效，三种方式同时使用。
    """
    if not xid:
        return False
    from Xlib import X
    for _ in range(max(1, attempts)):
        try:
            with _LOCK:
                window = _xwindow(xid)
                window.raise_window()
                window.set_input_focus(X.RevertToParent, X.CurrentTime)
                _send_root_message(_atom("_NET_ACTIVE_WINDOW"), [2, X.CurrentTime, 1, int(xid), 0])
                _display().sync()
        except Exception as error:
            _handle_error(error)
        if is_focused(xid):
            return True
        time.sleep(interval)
    return is_focused(xid)


def resize_window(xid, width, height, *, x=None, y=None) -> bool:
    """调整窗口使客户区变为 width×height；x/y 省略时位置保持不变。窗口管理器拒绝时返回 False 由调用方重试。"""
    try:
        with _LOCK:
            geometry = window_geometry(xid)
            if geometry is None:
                return False
            outer_width = int(width) + (geometry["width"] - geometry["client_width"])
            outer_height = int(height) + (geometry["height"] - geometry["client_height"])
            if x is None:
                x = geometry["left"]
            if y is None:
                y = geometry["top"]
            window = _xwindow(xid)
            window.configure(x=int(x), y=int(y),
                             width=max(1, outer_width), height=max(1, outer_height))
            _display().sync()
        return True
    except Exception as error:
        _handle_error(error)
        return False


# ---------------------------------------------------------------------------
# 截图：直接 XGetImage 游戏窗口本身
#
# XWayland 下根窗口的整屏抓取（mss 默认走 XShmGetImage）会得到全黑画面，
# 而每个窗口都被合成器重定向、各自持有有效的 pixmap，因此按窗口抓取。
# 与 Windows 侧 PrintWindow 类似：不包含浮在窗口之上的其他窗口。
# ---------------------------------------------------------------------------

# 部分窗口管理器对单次 GetImage 请求的尺寸有限制（实测 XWayland 上限与窗口
# 实际尺寸相关），失败时按条带拆分重试。
_CAPTURE_STRIP_HEIGHT = 512


def _bgra_to_rgb(data, width, height):
    """XGetImage 返回 BGRA 字节序，转换为 PIL 的 RGB 图像。"""
    from PIL import Image
    image = Image.frombytes("RGBA", (width, height), bytes(data))
    red, green, blue, _alpha = image.split()
    return Image.merge("RGB", (blue, green, red))


def capture_window_image(xid, crop=(0, 0, 1, 1)):
    """截取游戏窗口客户区（或其中 crop 比例区域）。

    返回 (PIL 图像, (left, top, width, height))，left/top 为裁剪区域左上角在
    根窗口坐标系下的绝对位置；窗口失效、未映射或截取失败时返回 None。
    """
    geometry = window_geometry(xid)
    if geometry is None:
        return None
    client_width = geometry["client_width"]
    client_height = geometry["client_height"]
    if client_width <= 0 or client_height <= 0:
        return None
    x0 = max(0, min(client_width, int(client_width * crop[0])))
    y0 = max(0, min(client_height, int(client_height * crop[1])))
    x1 = max(x0, min(client_width, int(client_width * (crop[0] + crop[2]))))
    y1 = max(y0, min(client_height, int(client_height * (crop[1] + crop[3]))))
    width = x1 - x0
    height = y1 - y0
    if width <= 0 or height <= 0:
        return None

    from Xlib import X
    try:
        with _LOCK:
            window = _xwindow(xid)
            try:
                data = window.get_image(x0, y0, width, height, X.ZPixmap, 0xFFFFFFFF).data
            except Exception:
                # 单次请求受限时拆成条带；条带区域仍在窗口边界内。
                if height <= _CAPTURE_STRIP_HEIGHT:
                    raise
                strips = []
                for top in range(y0, y1, _CAPTURE_STRIP_HEIGHT):
                    strip_height = min(_CAPTURE_STRIP_HEIGHT, y1 - top)
                    strips.append(
                        window.get_image(x0, top, width, strip_height, X.ZPixmap, 0xFFFFFFFF).data
                    )
                data = b"".join(strips)
    except Exception as error:
        _handle_error(error)
        return None

    if not data or len(data) < width * height * 4:
        return None
    image = _bgra_to_rgb(data, width, height)
    return image, (geometry["client_left"] + x0, geometry["client_top"] + y0, width, height)


def work_area():
    """屏幕工作区（不含面板等 reserved 区域），来自 EWMH _NET_WORKAREA 属性。

    返回 (left, top, width, height)；属性缺失时退化为整个屏幕。
    """
    try:
        with _LOCK:
            display = _display()
            screen = display.screen()
            value = _prop_value(
                screen.root.get_full_property(_atom("_NET_WORKAREA"), _atom("CARDINAL"))
            )
            if value and len(value) >= 4:
                try:
                    left, top, width, height = (int(item) for item in value[:4])
                    if width > 0 and height > 0:
                        return left, top, width, height
                except (TypeError, ValueError):
                    pass
            return 0, 0, int(screen.width_in_pixels), int(screen.height_in_pixels)
    except Exception as error:
        _handle_error(error)
        return 0, 0, 0, 0


# ---------------------------------------------------------------------------
# 完成后系统操作（Shutdown/Sleep/... 的 Linux 对应）
# ---------------------------------------------------------------------------

_SYSTEM_ACTIONS = {
    "Shutdown": (["systemctl", "poweroff"], ["shutdown", "-h", "now"]),
    "Sleep": (["systemctl", "suspend"], ["pm-suspend"]),
    "Hibernate": (["systemctl", "hibernate"], ["pm-hibernate"]),
    "Restart": (["systemctl", "reboot"], ["shutdown", "-r", "now"]),
    "Logoff": (["loginctl", "terminate-user", os.environ.get("USER", "")],),
    "TurnOffDisplay": (["xset", "dpms", "force", "off"],),
}


def system_action(action) -> bool:
    candidates = _SYSTEM_ACTIONS.get(action)
    if not candidates:
        return False
    for command in candidates:
        command = [item for item in command if item]
        if not command:
            continue
        try:
            if subprocess.call(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                return True
        except (OSError, ValueError):
            continue
    return False


# ---------------------------------------------------------------------------
# 控制器：Windows 侧 LocalGameController 的 Linux 对应。
# 后台消息输入（BackgroundInput）依赖 Win32 窗口消息，Linux 下固定前台输入。
# ---------------------------------------------------------------------------

class LinuxGameController(GameControllerBase):
    def __init__(self, cfg=None, logger=None) -> None:
        super().__init__(script_path=None, logger=logger)
        self.game_path = ""
        self.process_name = ""
        self.window_name = ""
        self.launch_method = "direct"
        self.launched_new_process: bool | None = None
        self._config = cfg
        self._window_xid = 0
        if cfg is not None:
            self.reload_config(cfg)

    def reload_config(self, cfg) -> None:
        self.script_path = os.path.normpath(cfg.script_path) if cfg.script_path else None
        self.game_path = os.path.normpath(cfg.game_path) if cfg.game_path else ""
        self.process_name = cfg.game_process_name
        self.window_name = cfg.game_title_name
        self.launch_method = cfg.get_value("game_launch_method", "direct")
        self._config = cfg
        self._window_xid = 0

    def _find_window(self):
        """查找游戏窗口并缓存句柄；窗口失效（游戏重启重建窗口）时重新查找。"""
        if self._window_xid and window_alive(self._window_xid):
            return self._window_xid
        window = find_window(self.window_name, self.process_name)
        self._window_xid = window.xid if window is not None else 0
        return self._window_xid

    def get_window_handle(self) -> int:
        return self._find_window()

    @staticmethod
    def is_foreground_window(hwnd) -> bool:
        if not hwnd:
            return False
        try:
            return is_focused(hwnd) and not is_minimized(hwnd)
        except Exception:
            return False

    def switch_to_game(self, force=False) -> bool:
        try:
            xid = self._find_window()
            if not xid:
                self.log_debug("窗口未找到")
                return False
            if self.is_foreground_window(xid):
                return True
            if activate(xid):
                self.log_debug("窗口已切换到前台")
                return True
            self.log_debug("窗口切换到前台失败")
            return False
        except Exception as e:
            self.log_error(f"激活窗口时发生错误：{e}")
            return False

    def get_resolution(self):
        """游戏窗口客户区尺寸；X11 窗口即客户区，无额外边框换算。"""
        try:
            xid = self._find_window()
            if not xid:
                self.log_debug("游戏窗口未找到")
                return None
            size = client_size(xid)
            if size is None:
                self.log_debug("游戏窗口未找到")
                return None
            return size
        except Exception:
            self.log_debug("游戏窗口未找到")
            return None

    def get_input_handler(self):
        from module.automation.local_input import LocalInput
        return LocalInput(self.logger)

    def start_game_process(self) -> bool:
        self.launched_new_process = None
        from utils.temporary_graphics import recover_temporary_graphics
        if self.logger is not None:
            recover_temporary_graphics(self.logger)
        if self.is_game_running():
            self.launched_new_process = False
            self.log_info("游戏已运行，复用现有游戏窗口")
            return True

        if not self.game_path or not os.path.exists(self.game_path):
            self.log_error(f"游戏路径不存在：{self.game_path}")
            return False

        if self.launch_method not in ("direct", "flatpak", None):
            self.log_warning(f"未知的游戏启动方式：{self.launch_method}，改用 wine 直接启动")

        if process_running(self.process_name):
            self.launched_new_process = False
            self.log_info("游戏进程已在运行，等待游戏窗口就绪")
            return True

        try:
            if self.launch_method == "flatpak":
                launch_via_flatpak()
            else:
                launch_game(self.game_path)
        except FileNotFoundError as e:
            self.log_error(str(e))
            return False
        except Exception as e:
            self.log_error(f"启动游戏时发生错误：{e}")
            return False
        self.launched_new_process = True
        self.log_info(f"游戏启动：{self.game_path}")
        return True

    def stop_game(self) -> bool:
        try:
            from utils.temporary_graphics import restore_temporary_graphics
            terminate_game_processes(self.process_name)
            # 终止后、关机/睡眠等系统操作之前恢复，避免退出时写回临时设置。
            restore_temporary_graphics(final=True)
            self.log_info(f"游戏终止：{self.process_name}")
            return True
        except Exception as e:
            self.log_error(f"终止游戏时发生错误：{e}")
            return False

    def copy(self, text: str) -> None:
        from utils import clipboard
        clipboard.copy(text)

    def shutdown(self, action, delay: int = 60, *, on_stopped=None) -> bool:
        if self.stop_game() is False:
            return False
        if on_stopped is not None:
            on_stopped()
        if action not in ["Shutdown", "Sleep", "Hibernate", "Restart", "Logoff", "TurnOffDisplay", "RunScript"]:
            return True

        self.log_warning(f"将在{delay}秒后开始执行系统操作：{action}")
        time.sleep(delay)

        try:
            if action == 'RunScript':
                if not self.run_script():
                    return False
            elif not system_action(action):
                self.log_error(f"执行系统操作失败：{action}")
                return False
            self.log_info(f"执行系统操作：{action}")
            return True
        except Exception as e:
            self.log_error(f"执行系统操作时发生错误：{action}, 错误：{e}")
            return False

    def run_script(self) -> bool:
        if not self.script_path or not isinstance(self.script_path, str) or not os.path.exists(
                self.script_path):
            self.log_warning(f"指定的路径无效或不存在：{self.script_path}")
            return False

        try:
            script_dir = os.path.dirname(os.path.abspath(self.script_path))
            original_cwd = os.getcwd()
            try:
                os.chdir(script_dir)
                file_ext = os.path.splitext(self.script_path)[1].lower()
                if file_ext == '.sh':
                    command = ["bash", self.script_path]
                elif file_ext == '.exe':
                    wine = find_wine()
                    if wine is None:
                        self.log_warning("未找到 wine，无法运行 .exe 脚本")
                        return False
                    command = [wine, self.script_path]
                elif file_ext == '.py':
                    command = [sys.executable, self.script_path]
                else:
                    self.log_warning(f"不支持的文件类型：{file_ext}")
                    return False
                subprocess.Popen(command)
                self.log_info(f"已启动脚本：{self.script_path}")
                return True
            finally:
                os.chdir(original_cwd)
        except Exception as e:
            self.log_error(f"启动脚本时发生错误：{str(e)}")
            return False
