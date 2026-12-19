"""PlayCover 后端的 MaaTools 连接、游戏设置读取与 macOS 窗口查询。

hguandl/PlayCover 分支在游戏进程内开一个本机 TCP 服务（MaaTools），
截图和触摸都在游戏进程内完成，不移动鼠标，也不需要游戏窗口在前台。
"""
import ctypes
import ctypes.util
from dataclasses import dataclass
from pathlib import Path
import platform
import plistlib
import socket
import struct
import subprocess
import sys
import time

from module.game.adb_transport import AdbError
from module.localization import tr


DEFAULT_PORT = 1717
TOUCH_DOWN, TOUCH_MOVE, TOUCH_UP = 0, 1, 3
_HOST = "127.0.0.1"
_HANDSHAKE = b"MAA\x00"
_HANDSHAKE_REPLY = b"OKAY"
_MAX_BUNDLE_BYTES = 1024
_MAX_SIDE = 8192
_CONTAINER_DIR = Path("~/Library/Containers/io.playcover.PlayCover")
_SETTINGS_DIR = _CONTAINER_DIR / "App Settings"
_APPS_DIR = _CONTAINER_DIR / "Applications"


class PlayCoverError(AdbError):
    """PlayCover 运行失败。沿用 AdbError 的 code 约定，触屏设备共用的错误处理同时覆盖两种后端。"""


# PlayCover 中可能安装的星铁客户端，按优先顺序排列。iOS 没有 B 服，也不适用云·星穹铁道 App。
GAME_BUNDLES = ("com.miHoYo.hkrpg", "com.HoYoverse.hkrpgoversea")


def installed_game_bundles(apps_dir=_APPS_DIR):
    """PlayCover 中已安装的星铁客户端包名。PlayCover 把应用统一放在自己的 Applications 目录。"""
    root = Path(apps_dir).expanduser()
    return tuple(bundle for bundle in GAME_BUNDLES if (root / f"{bundle}.app").is_dir())


def supported_platform():
    return sys.platform == "darwin" and platform.machine() == "arm64"


def ensure_supported_platform():
    if not supported_platform():
        raise PlayCoverError("platform_unsupported", tr("PlayCover 运行方式仅支持 Apple Silicon 芯片的 Mac"))


def playcover_installed(container_dir=_CONTAINER_DIR):
    """PlayCover 首次运行后会建立自己的沙盒目录，已安装的游戏和游戏设置都在里面。"""
    return Path(container_dir).expanduser().is_dir()


@dataclass(frozen=True)
class PlayCoverSettings:
    maa_tools: bool
    port: int


def read_game_settings(bundle_id, settings_dir=_SETTINGS_DIR) -> PlayCoverSettings | None:
    """读取 PlayCover 为该游戏保存的设置。文件不存在或无法解析时返回 None，按默认端口尝试连接。"""
    path = Path(settings_dir).expanduser() / f"{bundle_id}.plist"
    try:
        with path.open("rb") as stream:
            values = plistlib.load(stream)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    if not isinstance(values, dict):
        return None
    port = values.get("maaToolsPort", DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        port = DEFAULT_PORT
    return PlayCoverSettings(values.get("maaTools") is True, port)


def launch_game(bundle_id, *, timeout=15.0):
    """后台启动游戏，不把窗口切到前台。游戏已在运行时 open 不会重复启动。"""
    try:
        result = subprocess.run(["open", "-g", "-b", bundle_id], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PlayCoverError("launch_failed", tr("启动 PlayCover 中的游戏失败：{error}").format(error=error)) from error
    if result.returncode != 0:
        raise PlayCoverError("game_not_installed", tr(
            "未找到 PlayCover 中的星穹铁道（{bundle}），请先在 PlayCover 中安装并运行一次游戏"
        ).format(bundle=bundle_id))


def find_game_pid(bundle_id):
    """按 PlayCover 安装路径查找游戏进程，未运行时返回 None。"""
    import psutil

    marker = f"/{bundle_id}.app/"
    for process in psutil.process_iter(["exe"]):
        try:
            exe = process.info.get("exe")
        except (psutil.Error, OSError):
            continue
        if isinstance(exe, str) and marker in exe:
            return process.pid
    return None


def _recv_exact(sock, size, deadline):
    buffer = bytearray(size)
    view = memoryview(buffer)
    received = 0
    while received < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MaaTools 应答超时")
        sock.settimeout(remaining)
        count = sock.recv_into(view[received:], size - received)
        if count == 0:
            raise ConnectionError("MaaTools 连接已关闭")
        received += count
    return buffer


def _disconnected(detail=None):
    message = tr("与 PlayCover 中游戏的连接已断开，游戏可能已退出或闪退")
    return PlayCoverError("disconnected", f"{message} ({detail})" if detail else message)


def _timed_out():
    # 游戏加载或卡顿时 MaaTools 可能暂时不应答，与端口关闭、对端断开分开报告，由调用方决定是否稍后重试。
    return PlayCoverError("timeout", tr("MaaTools 没有在时限内应答，游戏可能正在加载或卡顿"))


class MaaToolsClient:
    """一条 MaaTools 连接。读写失败或应答无效后连接作废，由控制器重新连接。

    每个请求都接受绝对截止时间 deadline（time.monotonic()），发送、读取应答头和读取数据共用这一个时限；
    不传时按 timeout 从现在算起。
    """

    def __init__(self, port=DEFAULT_PORT, *, timeout=5.0):
        self.port = port
        self.timeout = timeout
        self._sock = None

    @property
    def connected(self):
        return self._sock is not None

    def _deadline(self, deadline):
        return time.monotonic() + self.timeout if deadline is None else deadline

    def connect(self, *, deadline=None):
        """端口未监听时抛出 not_listening，可在启动等待中重试；时限内没有完成连接或握手抛出 timeout；
        对端的应答不是 MaaTools 握手时抛出 handshake。"""
        self.close()
        deadline = self._deadline(deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _timed_out()
        try:
            sock = socket.create_connection((_HOST, self.port), timeout=remaining)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        except TimeoutError as error:
            raise _timed_out() from error
        except OSError as error:
            raise PlayCoverError("not_listening", tr("MaaTools 端口 {port} 未开启").format(port=self.port)) from error
        try:
            reply = None
            sock.sendall(_HANDSHAKE)
            reply = _recv_exact(sock, len(_HANDSHAKE_REPLY), deadline)
        except TimeoutError as error:
            sock.close()
            raise _timed_out() from error
        except OSError:
            pass
        if reply != _HANDSHAKE_REPLY:
            sock.close()
            raise PlayCoverError("handshake", tr(
                "端口 {port} 上的服务不是 MaaTools，请确认 PlayCover 中设置的 MaaTools 端口没有被其他程序占用"
            ).format(port=self.port))
        self._sock = sock

    def close(self):
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def peer_closed(self):
        """不阻塞地确认对端是否已关闭连接（游戏退出或闪退时系统会关闭它）。已关闭时作废本连接。"""
        if self._sock is None:
            return True
        try:
            self._sock.setblocking(False)
            try:
                data = self._sock.recv(1, socket.MSG_PEEK)
            finally:
                self._sock.setblocking(True)
        except BlockingIOError:
            return False
        except OSError:
            self.close()
            return True
        if data:
            # 小助手没有发请求，服务端却有数据待读，说明连接状态已经错乱。
            raise self._invalid()
        self.close()
        return True

    def _exchange(self, payload, reply_size=0, *, deadline=None):
        if self._sock is None:
            raise _disconnected()
        deadline = self._deadline(deadline)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("MaaTools 请求超时")
            self._sock.settimeout(remaining)
            self._sock.sendall(struct.pack(">H", len(payload)) + payload)
            return _recv_exact(self._sock, reply_size, deadline) if reply_size else None
        except TimeoutError as error:
            # 迟到的应答会让后续请求错位，超时后同样作废连接。
            self.close()
            raise _timed_out() from error
        except OSError as error:
            self.close()
            raise _disconnected(type(error).__name__) from error

    def _read_more(self, size, *, deadline):
        if self._sock is None:
            raise _disconnected()
        try:
            return _recv_exact(self._sock, size, deadline)
        except TimeoutError as error:
            self.close()
            raise _timed_out() from error
        except OSError as error:
            self.close()
            raise _disconnected(type(error).__name__) from error

    def _invalid(self):
        self.close()
        return PlayCoverError("invalid_response", tr("MaaTools 返回了无效的数据，请确认使用的是带 MaaTools 的 PlayCover 版本"))

    def version(self, *, deadline=None) -> int:
        return struct.unpack(">I", self._exchange(b"VERN", 4, deadline=deadline))[0]

    def bundle_id(self, *, deadline=None) -> str:
        deadline = self._deadline(deadline)
        length = struct.unpack(">I", self._exchange(b"BNDL", 4, deadline=deadline))[0]
        if length > _MAX_BUNDLE_BYTES:
            raise self._invalid()
        try:
            return bytes(self._read_more(length, deadline=deadline)).decode("utf-8") if length else ""
        except UnicodeDecodeError:
            raise self._invalid() from None

    def size(self, *, deadline=None) -> tuple[int, int]:
        width, height = struct.unpack(">HH", self._exchange(b"SIZE", 4, deadline=deadline))
        if not (0 < width <= _MAX_SIDE and 0 < height <= _MAX_SIDE):
            raise self._invalid()
        return width, height

    def sync(self, *, deadline=None):
        """确认服务端已读取此前发出的全部命令。

        TUCH 没有应答；服务端按顺序处理同一连接上的命令，SIZE 有应答，收到应答即说明之前的触摸已交给游戏。
        """
        self.size(deadline=deadline)

    def screencap(self, width, height, *, deadline=None):
        """SCRN 由游戏进程把窗口画面缩放到 SIZE 后返回 RGBX。暂时取不到画面时返回 None。"""
        deadline = self._deadline(deadline)
        length = struct.unpack(">I", self._exchange(b"SCRN", 4, deadline=deadline))[0]
        if length == 0:
            return None
        if length != width * height * 4:
            raise self._invalid()
        return self._read_more(length, deadline=deadline)

    def touch(self, phase, x, y, contact=0, *, deadline=None):
        x, y = (min(65535, max(0, round(value))) for value in (x, y))
        self._exchange(b"TUCH" + struct.pack(">BHHB", phase, x, y, contact), deadline=deadline)

    def terminate(self):
        """让游戏进程自行退出。服务端不回应，随后连接会断开。"""
        try:
            self._exchange(b"TERM")
        finally:
            self.close()


class _WindowList:
    """用 CoreGraphics 查询窗口是否显示在屏幕上，不需要辅助功能或录屏权限。"""

    _ON_SCREEN_ONLY = 1
    _EXCLUDE_DESKTOP = 16
    _UTF8 = 0x08000100
    _SINT64 = 4

    def __init__(self):
        vp = ctypes.c_void_p
        self.cf = cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
        self.cg = cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        cg.CGWindowListCopyWindowInfo.restype = vp
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [vp]
        cf.CFArrayGetValueAtIndex.restype = vp
        cf.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
        cf.CFDictionaryGetValue.restype = vp
        cf.CFDictionaryGetValue.argtypes = [vp, vp]
        cf.CFStringCreateWithCString.restype = vp
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [vp, ctypes.c_int, vp]
        cf.CFRelease.argtypes = [vp]
        self.pid_key = cf.CFStringCreateWithCString(None, b"kCGWindowOwnerPID", self._UTF8)
        self.layer_key = cf.CFStringCreateWithCString(None, b"kCGWindowLayer", self._UTF8)

    def _number(self, value):
        result = ctypes.c_int64()
        if not value or not self.cf.CFNumberGetValue(value, self._SINT64, ctypes.byref(result)):
            return None
        return result.value

    def has_onscreen_window(self, pid):
        windows = self.cg.CGWindowListCopyWindowInfo(self._ON_SCREEN_ONLY | self._EXCLUDE_DESKTOP, 0)
        if not windows:
            return None
        try:
            for index in range(self.cf.CFArrayGetCount(windows)):
                info = self.cf.CFArrayGetValueAtIndex(windows, index)
                if (self._number(self.cf.CFDictionaryGetValue(info, self.pid_key)) == pid
                        and self._number(self.cf.CFDictionaryGetValue(info, self.layer_key)) == 0):
                    return True
            return False
        finally:
            self.cf.CFRelease(windows)


_window_list = None


def game_window_onscreen(pid):
    """游戏窗口显示在屏幕上（可以被遮挡）时为 True，最小化或隐藏时为 False，无法判断时为 None。"""
    global _window_list
    if sys.platform != "darwin" or not pid:
        return None
    try:
        if _window_list is None:
            _window_list = _WindowList()
        return _window_list.has_onscreen_window(pid)
    except (OSError, AttributeError, TypeError):
        return None
