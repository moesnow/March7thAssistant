"""macOS 系统内置浏览器（WebKit / WKWebView）云游戏会话控制器。"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import http.client
import io
import json
import math
import os
from pathlib import Path
import platform
import select
import subprocess
import sys
import time
from typing import Any
import uuid

from PIL import Image
import psutil
import requests

from module.game.base import FrameCapture
from module.game.cloud_errors import (
    CloudGameDisconnectedError,
    CloudGameLoginTimeoutError,
    CloudGamePageNotReadyError,
    CloudGamePaidTimeExhaustedError,
    CloudGameProbeUnready,
    CloudGameQueueTimeoutError,
    CloudGameZeroDurationError,
)
from utils import paths
from utils.game_options import game_option_enabled
from utils.pause import RunStopRequested, pause_ctl

WEBKIT_HOST_EXECUTABLE_NAME = "m7a-webview-host"
WEBKIT_HOST_PROCESS_TAG = "--m7a-cloud-host"
WEBKIT_BRIDGE_REL_PATH = Path("assets") / "cloud" / "webkit_bridge.js"
WEBKIT_SWIFT_SOURCE_REL_PATH = Path("tools") / "macos" / "webview_host" / "main.swift"
WEBKIT_STORE_NAMESPACE = uuid.UUID("9f3d2842-7c9c-4c87-a03b-1c82b1d75e41")
DEFAULT_CLOUD_GAME_URL = "https://sr.mihoyo.com/cloud/"
LOGICAL_WIDTH = 1920
LOGICAL_HEIGHT = 1080


def is_webkit_supported_platform(platform_name: str | None = None, machine: str | None = None) -> bool:
    """当前运行环境是否支持 macOS 系统内置 WebKit 云游戏浏览器。"""
    plat = sys.platform if platform_name is None else platform_name
    if plat != "darwin":
        return False
    arch = (platform.machine() if machine is None else machine).lower()
    return arch in ("arm64", "aarch64", "")


def compute_webkit_profile_ids(profile_root: str | os.PathLike[str]) -> tuple[str, str]:
    """按用户数据目录生成确定性的 (profile_key, store_uuid)，覆盖升级不丢登录态。"""
    normalized = os.path.normpath(os.path.abspath(os.fspath(profile_root)))
    profile_key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    store_uuid = str(uuid.uuid5(WEBKIT_STORE_NAMESPACE, f"m7a-webkit:{normalized}")).upper()
    return profile_key, store_uuid


def resolve_webkit_bridge_path() -> Path:
    """返回随包或源码中的 webkit_bridge.js 路径。"""
    candidate = paths.resource_dir() / WEBKIT_BRIDGE_REL_PATH
    if candidate.is_file():
        return candidate
    repo_fallback = Path(__file__).resolve().parents[2] / WEBKIT_BRIDGE_REL_PATH
    if repo_fallback.is_file():
        return repo_fallback
    raise FileNotFoundError(f"未找到 macOS WebKit 桥接脚本：{candidate}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_webkit_host_executable(logger: Any = None) -> Path:
    """解析 m7a-webview-host 可执行文件路径；源码运行缺失或过时时按需通过 swiftc 编译。"""
    env_override = os.environ.get("M7A_WEBKIT_HOST_PATH")
    if env_override:
        override_path = Path(env_override).expanduser().resolve()
        if override_path.is_file() and os.access(override_path, os.X_OK):
            return override_path
        raise FileNotFoundError(f"环境变量 M7A_WEBKIT_HOST_PATH 指定的组件不可执行：{override_path}")

    bundle = paths.bundle_path()
    if bundle is not None:
        bundled = bundle / "Contents" / "MacOS" / WEBKIT_HOST_EXECUTABLE_NAME
        if bundled.is_file() and os.access(bundled, os.X_OK):
            return bundled
        raise FileNotFoundError(
            f"应用包内缺少内置 WebKit 浏览器组件（{bundled}），请重新下载安装最新版本或改用其他浏览器"
        )

    if sys.platform != "darwin":
        raise RuntimeError("系统内置（WebKit）浏览器仅支持 macOS，请改选集成浏览器、Chrome 或 Edge")

    repo_root = Path(__file__).resolve().parents[2]
    swift_src = repo_root / WEBKIT_SWIFT_SOURCE_REL_PATH
    build_dir = repo_root / "build" / "macos"
    binary_path = build_dir / WEBKIT_HOST_EXECUTABLE_NAME
    stamp_path = build_dir / f"{WEBKIT_HOST_EXECUTABLE_NAME}.src.sha256"

    if not swift_src.is_file():
        if binary_path.is_file() and os.access(binary_path, os.X_OK):
            return binary_path
        raise FileNotFoundError(f"未找到 macOS WebKit 宿主源码或可执行文件：{swift_src}")

    src_hash = _sha256_file(swift_src)
    if binary_path.is_file() and os.access(binary_path, os.X_OK) and stamp_path.is_file():
        try:
            if stamp_path.read_text(encoding="utf-8").strip() == src_hash:
                return binary_path
        except OSError:
            pass

    swiftc = "/usr/bin/swiftc"
    if not os.path.isfile(swiftc) or not os.access(swiftc, os.X_OK):
        if binary_path.is_file() and os.access(binary_path, os.X_OK):
            return binary_path
        raise RuntimeError(
            "源码运行需要编译内置 WebKit 组件，但未找到 swiftc（请安装 Xcode Command Line Tools，或改选 Chrome / 集成浏览器）"
        )

    build_dir.mkdir(parents=True, exist_ok=True)
    tmp_out = build_dir / f"{WEBKIT_HOST_EXECUTABLE_NAME}.tmp.{os.getpid()}"
    if logger is not None:
        logger.info("首次源码运行正在编译 macOS 内置 WebKit 浏览器组件...")
    cmd = [
        swiftc,
        "-O",
        "-target",
        "arm64-apple-macos15.0",
        "-framework",
        "AppKit",
        "-framework",
        "WebKit",
        "-framework",
        "Foundation",
        "-framework",
        "Security",
        str(swift_src),
        "-o",
        str(tmp_out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        if proc.returncode != 0:
            raise RuntimeError(f"编译 macOS WebKit 组件失败：{proc.stderr.strip() or proc.stdout.strip()}")
        os.chmod(tmp_out, 0o755)
        os.replace(tmp_out, binary_path)
        stamp_path.write_text(src_hash + "\n", encoding="utf-8")
        return binary_path
    finally:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass


class WebKitHostClient:
    """直连 127.0.0.1 的带令牌 HTTP 控制客户端（绕过系统代理）。"""

    def __init__(self, port: int, token: str, pid: int | None = None):
        self.port = int(port)
        self.token = str(token)
        self.pid = pid

    def _raw_request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> tuple[int, dict[str, str], bytes]:
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            "X-M7A-Token": self.token,
            "Connection": "close",
        }
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def request_json(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        status, _, data = self._raw_request(path, payload, timeout=timeout)
        if status == 403:
            raise PermissionError("WebKit 宿主认证令牌无效")
        try:
            parsed = json.loads(data.decode("utf-8")) if data else {}
        except Exception as exc:
            raise RuntimeError(f"WebKit 宿主响应 JSON 解析失败 (status={status}): {exc}") from exc
        if not isinstance(parsed, dict):
            return {"ok": status == 200, "result": parsed}
        return parsed

    def request_binary(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> tuple[bytes | None, dict[str, str], dict[str, Any] | None]:
        status, resp_headers, data = self._raw_request(path, payload, timeout=timeout)
        if status == 403:
            raise PermissionError("WebKit 宿主认证令牌无效")
        if status == 200 and resp_headers.get("x-m7a-capture-ok") == "1":
            return data, resp_headers, None
        try:
            err = json.loads(data.decode("utf-8")) if data else {"ok": False, "error": f"http_{status}"}
        except Exception:
            err = {"ok": False, "error": f"http_{status}"}
        return None, resp_headers, err if isinstance(err, dict) else {"ok": False, "error": str(err)}


class WebKitCloudSession:
    """管理 macOS WKWebView 云游戏完整生命周期、抓帧、登录、排队与安全退房。"""

    ENTRY_WAIT_STATES = frozenset(("in_queue", "game_loading"))
    QUEUE_STATES = ENTRY_WAIT_STATES | {"game_running", "select_queue"}
    LOBBY_STATES = frozenset(("lobby", "signed_in_lobby"))
    LOGIN_PAGE_READY_TIMEOUT = 30
    MAX_PAGE_LOAD_RETRIES = 3
    MAX_RENDER_FAIL_RECOVERIES = 2
    KEEP_PLAYING_INTERVAL = 60.0

    def __init__(self, controller: Any):
        self.controller = controller
        self.cfg = controller.cfg
        self.logger = controller.logger
        self.client: WebKitHostClient | None = None
        self._proc: subprocess.Popen | None = None
        self._log_file_handle = None
        self._current_headless: bool | None = None
        self._queue_deadline: float | None = None
        self._entry_request: str | None = None
        self._paid_time: int = 0
        self._last_interruption_check_time: float = 0.0
        self._last_keep_playing_time: float | None = None
        self._overlay_dismiss_until: float = 0.0
        self._last_overlay_dismiss_ts: float = 0.0

    # ---------------- Logging & Cancellation ----------------

    def _log_info(self, msg: str) -> None:
        self.controller.log_info(msg)

    def _log_debug(self, msg: str) -> None:
        self.controller.log_debug(msg)

    def _log_warning(self, msg: str) -> None:
        self.controller.log_warning(msg)

    def _log_error(self, msg: str) -> None:
        self.controller.log_error(msg)

    def _sleep_cancellable(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            pause_ctl.checkpoint()
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            time.sleep(min(0.25, rem))

    # ---------------- Profile & Process Discovery ----------------

    def _profile_dir(self) -> Path:
        browser_root = os.path.abspath(self.controller.BROWSER_INSTALL_PATH)
        return Path(paths.browser_profile_dir(browser_root)) / "WebKit"

    def _session_file_path(self) -> Path:
        return self._profile_dir() / "session.json"

    def _profile_ids(self) -> tuple[str, str]:
        return compute_webkit_profile_ids(self._profile_dir())

    def _prune_dead_client(self) -> None:
        """若持有的宿主进程已退出，回收子进程并清理失效客户端引用。"""
        proc = self._proc
        if proc is not None:
            if proc.poll() is not None:
                dead_pid = proc.pid
                self._proc = None
                if self.client is not None and (self.client.pid is None or self.client.pid == dead_pid):
                    self.client = None
                    self._current_headless = None
                    self._close_log_handle()
            else:
                # 本进程拉起的子进程仍在存活（尚未被回收，不可能发生 PID 复用）
                if self.client is not None and self.client.pid == proc.pid:
                    return

        client = self.client
        if client is None:
            return
        pid = getattr(client, "pid", None)
        if not isinstance(pid, int) or pid <= 0:
            return
        try:
            p = psutil.Process(pid)
            if p.status() == psutil.STATUS_ZOMBIE:
                raise psutil.ZombieProcess(pid)
        except psutil.Error:
            self.release_attached_client()

    def is_connected(self) -> bool:
        self._prune_dead_client()
        return self.client is not None

    def is_running(self) -> bool:
        """检查当前数据目录对应的 WebKit 云游戏宿主是否真正在运行。"""
        self._prune_dead_client()
        if self.client is not None:
            pid = getattr(self.client, "pid", None)
            if isinstance(pid, int) and pid > 0:
                try:
                    st = self.get_status(timeout=1.5)
                    if st.get("ok") is True and st.get("pid") == pid:
                        return True
                except Exception:
                    self.release_attached_client()
            else:
                return True
        return bool(self.get_m7a_hosts())

    def get_m7a_hosts(self, headless: bool | None = None) -> list[psutil.Process]:
        """查找属于当前数据目录的 m7a-webview-host 进程。"""
        self._prune_dead_client()
        profile_key, _ = self._profile_ids()
        expected_key_arg = f"--profile-key={profile_key}"
        result: list[psutil.Process] = []
        for proc in psutil.process_iter(["pid", "name"]):
            name = (proc.info.get("name") or "").lower()
            if name != WEBKIT_HOST_EXECUTABLE_NAME:
                continue
            try:
                if proc.status() == psutil.STATUS_ZOMBIE:
                    continue
                cmdline = proc.cmdline()
            except psutil.Error:
                continue
            if WEBKIT_HOST_PROCESS_TAG not in cmdline:
                continue
            if expected_key_arg not in cmdline and (
                "--profile-key" not in cmdline
                or cmdline[cmdline.index("--profile-key") + 1 : cmdline.index("--profile-key") + 2] != [profile_key]
            ):
                continue
            if headless is not None:
                is_stealth = self._cmdline_is_stealth(cmdline)
                if headless != is_stealth:
                    continue
            result.append(proc)
        return result

    @staticmethod
    def _cmdline_is_stealth(cmdline: list[str]) -> bool:
        if "--mode=stealth" in cmdline:
            return True
        for idx, arg in enumerate(cmdline):
            if arg == "--mode" and idx + 1 < len(cmdline) and cmdline[idx + 1] == "stealth":
                return True
        return False

    def _read_session_file(self) -> dict[str, Any] | None:
        session_path = self._session_file_path()
        if not session_path.is_file():
            return None
        try:
            data = json.loads(session_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _remove_stale_session_file(self, expected_pid: int | None = None) -> None:
        session_path = self._session_file_path()
        if not session_path.is_file():
            return
        try:
            if expected_pid is not None:
                data = self._read_session_file()
                if data and data.get("pid") != expected_pid:
                    return
            session_path.unlink()
        except OSError:
            pass

    def _try_attach_existing(self) -> tuple[WebKitHostClient, dict[str, Any]] | None:
        """尝试附着已运行的同数据目录 WebKit 宿主进程。"""
        data = self._read_session_file()
        if not data:
            return None
        pid = data.get("pid")
        port = data.get("port")
        token = data.get("token")
        if not isinstance(pid, int) or not isinstance(port, int) or not isinstance(token, str) or not token:
            self._remove_stale_session_file()
            return None

        profile_key, _ = self._profile_ids()
        if data.get("profileKey") and data.get("profileKey") != profile_key:
            return None

        try:
            proc = psutil.Process(pid)
            cmdline = proc.cmdline()
            if WEBKIT_HOST_PROCESS_TAG not in cmdline:
                self._remove_stale_session_file(expected_pid=pid)
                return None
        except psutil.Error:
            self._remove_stale_session_file(expected_pid=pid)
            return None

        client = WebKitHostClient(port=port, token=token, pid=pid)
        try:
            status = client.request_json("/status", timeout=3.0)
            if status.get("ok") is True and status.get("pid") == pid:
                return client, status
        except Exception as exc:
            self._log_debug(f"附着现有 WebKit 宿主失败 (pid={pid}, port={port}): {exc}")
        return None

    def close_all_m7a_hosts(self, headless: bool | None = None, *, stop_cloud_game: bool = True) -> list[psutil.Process]:
        """关闭当前数据目录对应的 WebKit 宿主进程。"""
        closed: list[psutil.Process] = []
        # 先尝试通过控制协议优雅退出（必要时先退房）
        attached = self._try_attach_existing()
        if attached is not None:
            client, status = attached
            is_headless = bool(status.get("headless"))
            if headless is None or headless == is_headless:
                try:
                    client.request_json("/quit", {"stopGame": stop_cloud_game}, timeout=4.0)
                    if client.pid:
                        try:
                            proc = psutil.Process(client.pid)
                            proc.wait(timeout=3.0)
                            closed.append(proc)
                        except psutil.NoSuchProcess:
                            pass
                        except psutil.TimeoutExpired:
                            pass
                except Exception as exc:
                    self._log_debug(f"优雅关闭 WebKit 宿主失败，回退进程终止：{exc}")

        for proc in self.get_m7a_hosts(headless=headless):
            try:
                if proc.is_running():
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except psutil.TimeoutExpired:
                        proc.kill()
                    closed.append(proc)
            except psutil.Error:
                pass

        if headless is None:
            self._remove_stale_session_file()
        return closed

    def _close_log_handle(self) -> None:
        handle = self._log_file_handle
        self._log_file_handle = None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def _spawn_host(self, *, headless: bool, preserve_existing: bool) -> tuple[WebKitHostClient, dict[str, Any]]:
        if not is_webkit_supported_platform():
            raise RuntimeError("系统内置（WebKit）浏览器仅支持 Apple Silicon macOS，请改选集成浏览器、Chrome 或 Edge")

        host_exe = resolve_webkit_host_executable(logger=self.logger)
        bridge_path = resolve_webkit_bridge_path()
        profile_dir = self._profile_dir()
        profile_dir.mkdir(parents=True, exist_ok=True)
        profile_key, store_uuid = self._profile_ids()
        session_file = self._session_file_path()

        mode = "stealth" if headless else "visible"
        persistent = bool(getattr(self.cfg, "browser_persistent_enable", True))
        fullscreen = bool(getattr(self.cfg, "cloud_game_fullscreen_enable", False)) and not headless
        owner_pid = os.getpid() if (headless and not preserve_existing) else 0

        cmd = [
            str(host_exe),
            WEBKIT_HOST_PROCESS_TAG,
            f"--profile-key={profile_key}",
            "--bridge",
            str(bridge_path),
            "--url",
            DEFAULT_CLOUD_GAME_URL,
            "--mode",
            mode,
            "--port",
            "0",
            "--session-file",
            str(session_file),
        ]
        if persistent:
            cmd.extend(["--store-uuid", store_uuid])
        else:
            cmd.append("--ephemeral")
        if fullscreen:
            cmd.append("--fullscreen")
        if owner_pid > 0:
            cmd.extend(["--owner-pid", str(owner_pid)])

        self._close_log_handle()
        stderr_target: Any = subprocess.DEVNULL
        try:
            logs_dir = Path(paths.logs_dir())
            logs_dir.mkdir(parents=True, exist_ok=True)
            self._log_file_handle = open(logs_dir / "webkit_host.log", "ab")
            stderr_target = self._log_file_handle
        except OSError:
            stderr_target = subprocess.DEVNULL

        self._log_info(f"正在启动 macOS 系统内置浏览器（WebKit，{'无窗口后台' if headless else '有窗口'}模式）")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=stderr_target,
            start_new_session=True,
        )
        self._proc = proc

        ready_line = self._read_ready_line(proc, timeout=15.0)
        if not ready_line:
            exit_code = proc.poll()
            try:
                proc.terminate()
            except OSError:
                pass
            raise RuntimeError(f"macOS 内置 WebKit 浏览器启动超时或异常退出（exit={exit_code}）")

        try:
            ready = json.loads(ready_line)
        except ValueError as exc:
            try:
                proc.terminate()
            except OSError:
                pass
            raise RuntimeError(f"WebKit 宿主返回无效就绪信息：{ready_line!r}") from exc

        port = int(ready["port"])
        token = str(ready["token"])
        pid = int(ready.get("pid") or proc.pid)
        client = WebKitHostClient(port=port, token=token, pid=pid)
        status = client.request_json("/status", timeout=5.0)
        if not status.get("ok"):
            raise RuntimeError(f"WebKit 宿主状态握手失败：{status}")
        return client, status

    @staticmethod
    def _read_ready_line(proc: subprocess.Popen, timeout: float = 15.0) -> str:
        stdout = proc.stdout
        if stdout is None:
            return ""
        fd = stdout.fileno()
        buf = bytearray()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                pause_ctl.checkpoint()
                rem = max(0.05, min(0.25, deadline - time.monotonic()))
                readable, _, _ = select.select([fd], [], [], rem)
                if readable:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    nl = buf.find(b"\n")
                    if nl >= 0:
                        return bytes(buf[:nl]).decode("utf-8", errors="replace").strip()
                elif proc.poll() is not None:
                    break
        finally:
            try:
                stdout.close()
            except OSError:
                pass
        return ""

    # ---------------- JS & Bridge Helpers ----------------

    def _require_client(self) -> WebKitHostClient:
        if self.client is None:
            raise ConnectionError("云游戏 WebKit 浏览器未连接")
        return self.client

    def eval_js(self, script: str, *, timeout: float = 8.0) -> Any:
        client = self._require_client()
        resp = client.request_json("/eval", {"script": script, "async": False}, timeout=timeout)
        if not resp.get("ok"):
            raise RuntimeError(f"WebKit JS 执行失败：{resp.get('error')}")
        return resp.get("result")

    def eval_async_js(self, script: str, *, timeout: float = 10.0) -> Any:
        client = self._require_client()
        resp = client.request_json("/eval", {"script": script, "async": True}, timeout=timeout)
        if not resp.get("ok"):
            raise RuntimeError(f"WebKit 异步 JS 执行失败：{resp.get('error')}")
        return resp.get("result")

    def eval_login_frame(self, script: str, *, timeout: float = 6.0) -> dict[str, Any]:
        client = self._require_client()
        return client.request_json("/eval_login_frame", {"script": script}, timeout=timeout)

    def get_status(self, *, timeout: float = 4.0) -> dict[str, Any]:
        client = self._require_client()
        return client.request_json("/status", timeout=timeout)

    def _assert_webcontent_alive(self) -> dict[str, Any]:
        st = self.get_status(timeout=4.0)
        if st.get("renderGone") is True:
            raise CloudGameDisconnectedError("WKWebView 渲染进程已终止，云游戏连接中断")
        return st

    def _probe_and_entry(self, *, timeout: float = 5.0) -> tuple[dict[str, Any], dict[str, Any]]:
        client = self._require_client()
        try:
            resp = client.request_json("/probe", timeout=timeout)
        except (TimeoutError, OSError) as exc:
            raise CloudGameProbeUnready(f"读取云游戏页面状态超时：{exc}") from exc
        if not resp.get("ok"):
            raise CloudGameProbeUnready(f"读取云游戏页面状态失败：{resp.get('error')}")
        result = resp.get("result")
        if not isinstance(result, dict):
            raise CloudGameProbeUnready("云游戏桥接脚本尚未就绪")
        probe = result.get("probe") if isinstance(result.get("probe"), dict) else {}
        entry = result.get("entry") if isinstance(result.get("entry"), dict) else {}
        return probe, entry

    def _read_entry_info(self, *, timeout: float = 4.0) -> dict[str, Any]:
        pause_ctl.checkpoint()
        _, entry = self._probe_and_entry(timeout=timeout)
        return entry

    def _read_entry_state(self) -> str | None:
        if not self.is_connected():
            return None
        return self._read_entry_info().get("state")

    def _lobby_action(self, action: str, opts: dict[str, Any] | None = None) -> dict[str, Any]:
        opts_json = json.dumps(opts or {}, ensure_ascii=False)
        res = self.eval_js(
            f"JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.lobbyAction({json.dumps(action)}, {opts_json}) : {{ok:false,error:'bridge_missing'}})",
            timeout=6.0,
        )
        return res if isinstance(res, dict) else {"ok": False, "error": str(res)}

    def dismiss_web_overlays(self) -> bool:
        if not self.is_connected():
            return False
        try:
            res = self.eval_js(
                "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.dismissWebOverlays() : {ok:false,dismissed:false})",
                timeout=4.0,
            )
            if isinstance(res, dict) and res.get("dismissed") is True:
                self._log_info(f"已自动关闭云游戏网页弹窗：{res.get('kind')} ({res.get('clicked')})")
                return True
        except Exception as exc:
            self._log_debug(f"检查云游戏网页弹窗失败（可忽略）：{exc}")
        return False

    def wake_video_playback(self) -> dict[str, Any]:
        try:
            res = self.eval_js(
                "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.resumeVideoIfPaused() : {ok:false})",
                timeout=4.0,
            )
            return res if isinstance(res, dict) else {"ok": False}
        except Exception:
            return {"ok": False}

    def set_window_mode(self, mode: str, *, fullscreen: bool | None = None) -> dict[str, Any]:
        client = self._require_client()
        payload: dict[str, Any] = {"mode": mode}
        if fullscreen is not None:
            payload["fullscreen"] = bool(fullscreen)
        res = client.request_json("/window_mode", payload, timeout=6.0)
        if res.get("ok"):
            self._current_headless = bool(res.get("headless", mode == "stealth"))
            self.controller._headless_override = self._current_headless
        return res

    def _reload_and_wait(self, timeout: float = 30.0) -> None:
        old_page_id: str | None = None
        try:
            old_entry = self._read_entry_info(timeout=2.0)
            pid = old_entry.get("pageInstanceId")
            if isinstance(pid, str) and pid:
                old_page_id = pid
        except Exception:
            pass

        reload_res = self._require_client().request_json("/reload", timeout=5.0)
        prev_commit = reload_res.get("prevCommitSeq") if isinstance(reload_res, dict) else None
        min_commit_seq = (prev_commit + 1) if isinstance(prev_commit, int) else None
        self._wait_game_page_loaded(
            timeout=timeout,
            min_commit_seq=min_commit_seq,
            exclude_page_id=old_page_id,
        )

    def _wait_game_page_loaded(
        self,
        timeout: float = 30.0,
        *,
        min_commit_seq: int | None = None,
        exclude_page_id: str | None = None,
    ) -> None:
        cur_min_commit = min_commit_seq
        cur_exclude_page = exclude_page_id
        for retry in range(self.MAX_PAGE_LOAD_RETRIES + 1):
            pause_ctl.checkpoint()
            if retry > 0:
                self._log_warning(f"页面加载超时，正在刷新重试... ({retry}/{self.MAX_PAGE_LOAD_RETRIES})")
                try:
                    prev_entry = self._read_entry_info(timeout=2.0)
                    prev_pid = prev_entry.get("pageInstanceId")
                    if isinstance(prev_pid, str) and prev_pid:
                        cur_exclude_page = prev_pid
                except Exception:
                    pass
                reload_res = self._require_client().request_json("/reload", timeout=5.0)
                prev_commit = reload_res.get("prevCommitSeq") if isinstance(reload_res, dict) else None
                if isinstance(prev_commit, int):
                    cur_min_commit = prev_commit + 1

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                pause_ctl.checkpoint()
                if cur_min_commit is not None:
                    try:
                        st = self.get_status(timeout=3.0)
                        commit_seq = st.get("navCommitSeq")
                        if isinstance(commit_seq, int) and commit_seq < cur_min_commit:
                            self._sleep_cancellable(0.2)
                            continue
                    except Exception as exc:
                        self._log_debug(f"等待 WebKit 导航提交中：{exc}")
                        self._sleep_cancellable(0.2)
                        continue
                try:
                    entry = self._read_entry_info(timeout=4.0)
                    if cur_exclude_page and entry.get("pageInstanceId") == cur_exclude_page:
                        self._sleep_cancellable(0.2)
                        continue
                    if entry.get("backgroundLoaded") or entry.get("state") is not None:
                        return
                except CloudGameProbeUnready:
                    pass
                except Exception as exc:
                    self._log_debug(f"等待云游戏页面加载中：{exc}")
                self._sleep_cancellable(0.5)
        raise ConnectionError("页面加载失败，多次刷新无效。")

    def _load_initial_local_storage(self) -> bool:
        try:
            storage_path = paths.resource_dir() / "assets/config/initial_local_storage.json"
            with open(storage_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            entries_json = json.dumps(data, ensure_ascii=False)
            self.eval_js(
                f"JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.applyLocalStorage({entries_json}) : {{ok:false}})",
                timeout=5.0,
            )
            self._log_info("加载初始配置成功")
            return True
        except Exception as exc:
            self._log_error(f"加载初始配置失败 {exc}")
            return False

    def change_auto_battle(self, status: bool, *, fetch_uid: bool = False) -> bool:
        if not self.is_connected():
            return False
        flag_js = "true" if status else "false"
        res = None
        if fetch_uid:
            pause_ctl.checkpoint()
            async_script = (
                "if (!window.__m7aWebKitBridge) { return JSON.stringify({ok:false,changed:false}); }"
                "if (typeof window.__m7aWebKitBridge.changeAutoBattleAsync === 'function') {"
                f"  return await window.__m7aWebKitBridge.changeAutoBattleAsync({flag_js}, 4000);"
                "}"
                f"return JSON.stringify(window.__m7aWebKitBridge.changeAutoBattle({flag_js}));"
            )
            try:
                res = self.eval_async_js(async_script, timeout=6.0)
            except RunStopRequested:
                raise
            except Exception as exc:
                self._log_debug(f"异步获取星铁 UID 并写入自动战斗配置失败，回退本地写入：{exc}")
                res = None
        if res is None:
            try:
                res = self.eval_js(
                    f"JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.changeAutoBattle({flag_js}) : {{ok:false,changed:false}})",
                    timeout=4.0,
                )
            except RunStopRequested:
                raise
            except Exception as exc:
                self._log_debug(f"写入自动战斗 localStorage 失败（可忽略）：{exc}")
                return False
        if isinstance(res, dict) and res.get("ok"):
            if res.get("hasUid"):
                if res.get("fetchedCount"):
                    self._log_debug(f"已通过网页角色列表获取 UID，设置战斗二倍速为 {'开启' if status else '关闭'}")
            elif fetch_uid:
                self._log_debug("未检测到 UID，跳过设置战斗二倍速")
                self._log_info("未检测到 UID，战斗二倍速将在下次启动时自动配置")
            else:
                self._log_debug("登录前暂未检测到 UID，将在登录后自动获取并配置战斗二倍速")
            return bool(res.get("changed", False))
        return False

    # ---------------- Lifecycle Contract ----------------

    def reset_queue_wait(self) -> None:
        self._queue_deadline = None
        self._entry_request = None
        self._paid_time = 0
        self._last_keep_playing_time = None

    def release_attached_client(self) -> None:
        self.client = None
        self._proc = None
        self._current_headless = None
        self._last_keep_playing_time = None
        self._close_log_handle()

    def start_game_process(self, headless: bool | None = None, *, preserve_existing: bool = False) -> bool:
        pause_ctl.checkpoint()
        self.controller._preserve_browser_on_exit = preserve_existing
        try:
            self.controller._headless_override = headless
            if headless is None:
                headless = bool(self.cfg.browser_headless_enable)

            self.controller._ensure_exit_cleanup_registered()

            attached = self._try_attach_existing()
            if attached is not None:
                client, status = attached
                existing_headless = bool(status.get("headless"))
                if preserve_existing:
                    self.client = client
                    self._current_headless = existing_headless
                    self.controller._headless_override = existing_headless
                    try:
                        client.request_json("/adopt", {"ownerPid": 0}, timeout=3.0)
                    except Exception:
                        pass
                    self._log_info("已连接到现有 macOS WebKit 云游戏窗口")
                    return True
                if existing_headless == headless:
                    self.client = client
                    self._current_headless = existing_headless
                    self.controller._headless_override = existing_headless
                    if headless:
                        try:
                            client.request_json("/adopt", {"ownerPid": os.getpid()}, timeout=3.0)
                        except Exception:
                            pass
                    self._log_info("已连接到现有 macOS WebKit 云游戏会话")
                    return True
                # 模式冲突：先关掉另一模式的旧宿主
                self._log_info(f"已关闭正在运行的{'前台' if headless else '后台'}内置浏览器")
                self.close_all_m7a_hosts(headless=not headless, stop_cloud_game=True)

            if not preserve_existing:
                self.controller._preserve_browser_on_exit = False

            first_run = not (self._profile_dir() / ".initialized").is_file()
            client, status = self._spawn_host(headless=headless, preserve_existing=preserve_existing)
            self.client = client
            self._current_headless = bool(status.get("headless", headless))
            self.controller._headless_override = self._current_headless

            pause_ctl.checkpoint()
            self._wait_game_page_loaded(timeout=self.LOGIN_PAGE_READY_TIMEOUT)

            need_reload = False
            if first_run or not getattr(self.cfg, "browser_persistent_enable", True):
                if self._load_initial_local_storage():
                    need_reload = True
                    try:
                        self._profile_dir().mkdir(parents=True, exist_ok=True)
                        (self._profile_dir() / ".initialized").write_text("1\n", encoding="utf-8")
                    except OSError:
                        pass
            if game_option_enabled(self.cfg, "auto_battle_detect_enable"):
                if self.change_auto_battle(True):
                    need_reload = True
            if need_reload:
                pause_ctl.checkpoint()
                self._reload_and_wait(timeout=self.LOGIN_PAGE_READY_TIMEOUT)

            self.controller._preserve_browser_on_exit = False
            return True
        except RunStopRequested:
            raise
        except Exception as exc:
            if preserve_existing:
                self.release_attached_client()
                raise
            self._log_error(f"启动或连接 macOS WebKit 浏览器失败：{exc}")
            return False

    def connect_to_running_game(self) -> bool:
        self.controller.preserve_running_browser()
        try:
            if not self.is_connected():
                attached = self._try_attach_existing()
                if attached is None:
                    raise ConnectionError("未检测到正在运行的云游戏浏览器，请先启动游戏")
                client, status = attached
                self.client = client
                self._current_headless = bool(status.get("headless"))
                self.controller._headless_override = self._current_headless
            if not self.is_in_game():
                self._log_error("云游戏尚未进入游戏画面，请先启动游戏")
                return False
            return True
        except (CloudGameDisconnectedError, CloudGameProbeUnready) as exc:
            self._log_warning(str(exc))
            return False
        except Exception as exc:
            self._log_error(f"连接正在运行的云游戏失败: {exc}")
            self.release_attached_client()
            return False

    def is_headless(self) -> bool:
        if self._current_headless is not None:
            return self._current_headless
        if getattr(self.controller, "_headless_override", None) is not None:
            return bool(self.controller._headless_override)
        return bool(self.cfg.browser_headless_enable)

    def is_in_game(self) -> bool:
        if not self.is_connected():
            return False
        self._assert_webcontent_alive()
        _, entry = self._probe_and_entry(timeout=4.0)
        if entry.get("disconnectedDialog") is True:
            raise CloudGameDisconnectedError("云游戏会话已断开")
        if entry.get("videoReady") is True or entry.get("state") == "game_running":
            return True
        return False

    def _can_continue_queue_selection(self) -> bool:
        return self._entry_request == "sent" and self._queue_deadline is not None

    def startup_entry(self, *, disconnected: bool = False) -> str | None:
        entry_pending = self._entry_request is not None or self._queue_deadline is not None
        if not disconnected and not entry_pending and not self.controller._preserve_browser_on_exit:
            return "enter"
        self._assert_webcontent_alive()
        state = self._read_entry_state()
        if state in self.ENTRY_WAIT_STATES:
            if self._entry_request == "sent":
                self._entry_request = "pending"
            return "resume_queue"
        if state == "select_queue" and self._can_continue_queue_selection():
            return "resume_queue"
        if disconnected:
            return "signed_in_lobby" if not entry_pending and state == "signed_in_lobby" else None
        if not entry_pending and state in self.LOBBY_STATES | {"login", "select_queue"}:
            return "enter"
        return None

    # ---------------- Login & QR Flow ----------------

    def _check_login(self, timeout: float = 5.0) -> bool | None:
        deadline = time.monotonic() + timeout
        while True:
            pause_ctl.checkpoint()
            self._assert_webcontent_alive()
            try:
                entry = self._read_entry_info(timeout=min(3.0, max(0.5, deadline - time.monotonic())))
            except CloudGameProbeUnready:
                entry = {}
            if entry.get("loggedInMarker") is True:
                return True
            if entry.get("loginIframeMarker") is True or entry.get("state") == "login":
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._sleep_cancellable(min(0.5, remaining))

    def _wait_for_login_frame(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pause_ctl.checkpoint()
            st = self.get_status(timeout=3.0)
            if st.get("hasLoginFrame") is True:
                return True
            self._sleep_cancellable(0.4)
        return False

    def _extract_qr_bytes_from_src(self, qr_src: str) -> bytes | None:
        if not qr_src:
            return None
        if qr_src.startswith("data:image") and "," in qr_src:
            return base64.b64decode(qr_src.split(",", 1)[1])
        if qr_src.startswith("http"):
            resp = requests.get(qr_src, timeout=10)
            resp.raise_for_status()
            return resp.content
        return None

    def _save_and_notify_qr(self, qr_src: str, qr_filename: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(qr_filename)), exist_ok=True)
        img_bytes = self._extract_qr_bytes_from_src(qr_src)
        if not img_bytes:
            snap, _, _ = self._require_client().request_binary("/snapshot", timeout=8.0)
            if not snap:
                raise RuntimeError("无法提取登录二维码图像")
            img_bytes = snap

        with open(qr_filename, "wb") as fh:
            fh.write(img_bytes)

        self._log_info("=" * 60)
        self._log_info("请使用手机米游社 APP 扫描二维码登录")
        self._log_info(f"二维码图片位置: {os.path.abspath(qr_filename)}")

        try:
            import cv2
            import numpy as np

            nparr = np.frombuffer(img_bytes, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
            if img is None:
                return
            h, w = img.shape[:2]
            pad = max(10, min(h, w) // 10)
            img = cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
            data, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
            if data:
                self._log_info("二维码内容：")
                self._log_info(data)
                self._log_info("提示：你也可以将该内容自行生成二维码后再扫码登录。")
                try:
                    self.controller._send_qr_notification(img_bytes, data)
                except Exception as exc:
                    self._log_warning(f"发送二维码登录通知失败: {exc}")
        except Exception as exc:
            self._log_warning(f"解析二维码内容失败: {exc}")

    def _run_qr_login_flow(self, login_deadline: float, timeout_seconds: int) -> None:
        self._log_info("正在切换到二维码登录...")
        self.controller._qr_notify_sent_count = 0
        self.controller._qr_notify_last_link = ""
        self.controller._qr_notify_last_sent_ts = 0.0

        qr_filename = paths.qr_login_path()
        try:
            if not self._wait_for_login_frame(timeout=10.0):
                self._log_warning("未能接入登录弹窗 iframe，跳过无窗口二维码自动提取")
                return

            # 点击切换到二维码登录
            self.eval_login_frame(
                """
                (() => {
                    const btn = document.querySelector('div.qr-login-btn');
                    if (btn) { btn.click(); return JSON.stringify({ok:true}); }
                    return JSON.stringify({ok:false});
                })()
                """
            )
            self._sleep_cancellable(0.6)

            # 等待二维码图片加载
            qr_src = ""
            wait_deadline = min(login_deadline, time.monotonic() + 12.0)
            while time.monotonic() < wait_deadline:
                pause_ctl.checkpoint()
                res = self.eval_login_frame(
                    """
                    (() => {
                        const img = document.querySelector('img.qr-loaded');
                        return JSON.stringify({src: img ? (img.getAttribute('src') || img.src || '') : ''});
                    })()
                    """
                )
                result = res.get("result") if isinstance(res, dict) else None
                if isinstance(result, dict) and result.get("src"):
                    qr_src = str(result["src"])
                    break
                self._sleep_cancellable(0.5)

            if not qr_src:
                self._log_warning("等待二维码加载超时")
                return

            self._save_and_notify_qr(qr_src, qr_filename)
            self._log_info("=" * 60)
            self._log_info("等待扫码（二维码过期将自动刷新）...")

            while True:
                self.controller._check_login_timeout(login_deadline, timeout_seconds)
                if self._check_login(timeout=1.5) is True:
                    break
                probe_res = self.eval_login_frame(
                    """
                    (() => {
                        const text = (document.body && document.body.innerText) || '';
                        const scanned = text.indexOf('扫码成功') !== -1;
                        const exp = document.querySelector('div.qr-expired');
                        const expired = !!(exp && exp.getClientRects().length && getComputedStyle(exp).display !== 'none');
                        return JSON.stringify({scanned, expired});
                    })()
                    """
                )
                state_obj = probe_res.get("result") if isinstance(probe_res, dict) else None
                if isinstance(state_obj, dict):
                    if state_obj.get("scanned"):
                        try:
                            if os.path.exists(qr_filename):
                                os.remove(qr_filename)
                        except OSError:
                            pass
                        self._log_info("扫码成功！请在手机上点击【确认登录】")
                        break
                    if state_obj.get("expired"):
                        self._log_warning("二维码已过期，正在刷新...")
                        self.eval_login_frame(
                            "(() => { document.querySelector('div.qr-wrap')?.click(); return JSON.stringify({ok:true}); })()"
                        )
                        self._sleep_cancellable(1.2)
                        refreshed = self.eval_login_frame(
                            "(() => { const img = document.querySelector('img.qr-loaded'); return JSON.stringify({src: img ? (img.getAttribute('src') || img.src || '') : ''}); })()"
                        )
                        refreshed_res = refreshed.get("result") if isinstance(refreshed, dict) else None
                        if isinstance(refreshed_res, dict) and refreshed_res.get("src"):
                            self._save_and_notify_qr(str(refreshed_res["src"]), qr_filename)
                self._sleep_cancellable(2.0)
        except (CloudGameLoginTimeoutError, RunStopRequested):
            raise
        except Exception as exc:
            self._log_error(f"切换二维码登录失败: {exc}")
            try:
                self.try_dump_page()
            except Exception:
                pass

    # ---------------- Cloud Entry & Queue ----------------

    def _remaining_queue_time(self) -> float:
        pause_ctl.checkpoint()
        if self._queue_deadline is None:
            return 0.0
        remaining = self._queue_deadline - time.monotonic()
        if remaining <= 0:
            raise CloudGameQueueTimeoutError("云游戏排队已达到等待时限")
        return remaining

    def _finish_cloud_entry(self, *, resume_queue: bool = False, waiting_state: str | None = None) -> bool:
        raw_minutes = getattr(self.cfg, "cloud_game_max_queue_time", 0)
        if isinstance(raw_minutes, bool):
            queue_minutes = 0
        else:
            try:
                queue_minutes = int(raw_minutes)
            except (TypeError, ValueError, OverflowError):
                queue_minutes = 0
        if self._queue_deadline is None:
            if queue_minutes <= 0:
                self._queue_deadline = math.inf
            else:
                self._queue_deadline = time.monotonic() + max(60, queue_minutes * 60)

        queue_states = self.QUEUE_STATES - {"select_queue"} if resume_queue else self.QUEUE_STATES
        select_retries = 0
        render_fail_recoveries = 0
        loading_reported = False
        in_queue_reported = False
        last_wait_time: str | None = None

        try:
            # 1. 等待进入队列、选择队列、加载页或播放器
            status = waiting_state if waiting_state in self.ENTRY_WAIT_STATES else None
            if status is None:
                wait_limit = time.monotonic() + min(15.0, self._remaining_queue_time())
                last_state = None
                while time.monotonic() < wait_limit:
                    self._remaining_queue_time()
                    self._assert_webcontent_alive()
                    self.dismiss_web_overlays()
                    entry = self._read_entry_info()
                    st = entry.get("state")
                    last_state = st
                    if st in queue_states:
                        status = st
                        break
                    self._sleep_cancellable(0.5)
                if status is None:
                    self._log_error(f"等待进入排队或加载界面超时（当前页面状态：{last_state}）")
                    self.try_dump_page()
                    return False

            # 2. 选择排队队列
            while status == "select_queue":
                select_retries += 1
                if select_retries >= 5:
                    self._log_error("选择排队队列超时")
                    return False
                use_paid = bool(self.cfg.cloud_game_use_paid_time and self._paid_time > 0)
                if use_paid:
                    self._log_info("检测到选择排队队列界面，配置开启了使用付费时间，选择快速队列")
                else:
                    if self.cfg.cloud_game_use_paid_time:
                        self._log_warning("当前账号付费时间不足，已切换为免费时间。")
                    self._log_info("检测到选择排队队列界面，选择普通队列")
                self._remaining_queue_time()
                if self._entry_request == "sent":
                    self._entry_request = "pending"
                self._lobby_action("select_queue", {"usePaid": use_paid})
                self._sleep_cancellable(min(2.0, self._remaining_queue_time()))

                next_limit = time.monotonic() + min(10.0, self._remaining_queue_time())
                next_status = None
                while time.monotonic() < next_limit:
                    self._remaining_queue_time()
                    st = self._read_entry_info().get("state")
                    if st in self.QUEUE_STATES:
                        next_status = st
                        break
                    self._sleep_cancellable(0.5)
                status = next_status

            # 3. 排队与加载等待循环
            while status != "game_running":
                self._remaining_queue_time()
                self._assert_webcontent_alive()
                self.dismiss_web_overlays()
                entry = self._read_entry_info()

                if entry.get("renderFailedDialog") is True:
                    render_fail_recoveries += 1
                    if render_fail_recoveries > self.MAX_RENDER_FAIL_RECOVERIES:
                        self._log_error("云游戏渲染加载多次失败，已放弃重试")
                        return False
                    self._log_warning(
                        f"检测到云游戏「加载失败」弹窗，尝试退房刷新重试 ({render_fail_recoveries}/{self.MAX_RENDER_FAIL_RECOVERIES})..."
                    )
                    self._lobby_action("dismiss_render_fail")
                    self._sleep_cancellable(1.0)
                    self._reload_and_wait(timeout=self.LOGIN_PAGE_READY_TIMEOUT)
                    self._lobby_action("click_start", {"signedInLobbyOnly": False})
                    self._sleep_cancellable(2.0)
                    status = self._read_entry_info().get("state")
                    continue

                if entry.get("disconnectedDialog") is True:
                    raise CloudGameDisconnectedError("云游戏会话已断开")

                st = entry.get("state")
                if st in self.ENTRY_WAIT_STATES:
                    if self._entry_request == "sent":
                        self._entry_request = "pending"
                    if st == "in_queue":
                        if not in_queue_reported:
                            self._log_info("正在排队...")
                            in_queue_reported = True
                        wait_text = str(entry.get("queueText") or "").strip()
                        if wait_text and wait_text != last_wait_time:
                            self._log_info(f"当前状态: {wait_text}")
                            last_wait_time = wait_text
                    elif st == "game_loading" and not loading_reported:
                        self._log_info("检测到云游戏启动界面，等待播放器出现...")
                        loading_reported = True
                elif st == "game_running" or entry.get("videoReady") is True:
                    status = "game_running"
                    break
                elif st == "select_queue" and not resume_queue:
                    status = "select_queue"
                    # 回到选队列分支
                    use_paid = bool(self.cfg.cloud_game_use_paid_time and self._paid_time > 0)
                    self._lobby_action("select_queue", {"usePaid": use_paid})
                self._sleep_cancellable(min(3.0, self._remaining_queue_time()))

            self._log_info("云游戏已启动，等待游戏画面加载...")
            video_deadline = time.monotonic() + min(30.0, self._remaining_queue_time())
            video_ready = False
            while time.monotonic() < video_deadline:
                pause_ctl.checkpoint()
                self._assert_webcontent_alive()
                self.dismiss_web_overlays()
                entry = self._read_entry_info()
                if entry.get("videoReady") is True:
                    video_ready = True
                    break
                self._sleep_cancellable(0.5)

            if video_ready:
                self.wake_video_playback()
                self._log_info("游戏画面已加载")
            else:
                self._log_warning("等待游戏画面加载超时，继续尝试")

            self._queue_deadline = None
            # 进房后前 60 秒内在抓帧时顺带节流清理迟到的 DOM 协议/引导浮层
            self._overlay_dismiss_until = time.monotonic() + 60.0
            self._last_overlay_dismiss_ts = 0.0
            self._log_info("进入云游戏成功")
            return True
        except (CloudGameQueueTimeoutError, CloudGameDisconnectedError, RunStopRequested):
            raise
        except Exception as exc:
            self._log_error(f"等待排队异常: {exc}")
            return False

    def enter_cloud_game(self, *, resume_queue: bool = False, signed_in_lobby_only: bool = False) -> bool | str:
        try:
            self._assert_webcontent_alive()
            if resume_queue:
                return self._finish_cloud_entry(resume_queue=not self._can_continue_queue_selection())

            entry_info = self._read_entry_info()
            entry = entry_info.get("state")
            if entry == "game_loading":
                return self._finish_cloud_entry(resume_queue=True, waiting_state=entry)
            if signed_in_lobby_only and entry != "signed_in_lobby":
                if entry == "game_running":
                    return entry
                if entry == "in_queue":
                    return self._finish_cloud_entry(resume_queue=True)
                raise CloudGameProbeUnready("重入前无法确认已登录的云游戏大厅")
            if entry == "select_queue" and self.cfg.cloud_game_use_paid_time:
                paid = entry_info.get("paidMinutes")
                if paid is not None:
                    self._paid_time = int(paid)
            if entry in self.QUEUE_STATES:
                return self._finish_cloud_entry()

            # 检测登录状态
            while not signed_in_lobby_only:
                pause_ctl.checkpoint()
                probe_timeout = 5 if self.controller._preserve_browser_on_exit else self.LOGIN_PAGE_READY_TIMEOUT
                logged_in = self._check_login(timeout=probe_timeout)
                pause_ctl.checkpoint()
                if logged_in is True:
                    break
                if logged_in is None:
                    if self.controller._preserve_browser_on_exit:
                        raise CloudGameProbeUnready("未确认云游戏登录状态，等待重新读取")
                    raise CloudGamePageNotReadyError("云游戏页面未就绪，未能确认登录状态")

                login_timeout_seconds = self.controller._get_login_timeout_seconds()
                login_deadline = time.monotonic() + login_timeout_seconds
                self._log_info("未登录")

                temporarily_shown = False
                if self.is_headless() and self.cfg.browser_headless_restart_on_not_logged_in:
                    if self.controller._preserve_browser_on_exit and self._read_entry_state() != "login":
                        raise CloudGameProbeUnready("未确认云游戏登录页，保留当前浏览器")
                    self._log_info("无窗口模式下检测到未登录，已临时弹出登录窗口，请完成登录")
                    pause_ctl.checkpoint()
                    self.set_window_mode("visible", fullscreen=False)
                    temporarily_shown = True
                elif self.is_headless() and not self.cfg.browser_headless_restart_on_not_logged_in:
                    self._run_qr_login_flow(login_deadline, login_timeout_seconds)

                self._log_info(f"请在浏览器中完成登录操作，超时时间：{login_timeout_seconds // 60} 分钟")
                while True:
                    self.controller._check_login_timeout(login_deadline, login_timeout_seconds)
                    if self._check_login(timeout=2.0) is True:
                        break
                    self._sleep_cancellable(2.0)

                self._log_info("检测到登录成功")
                try:
                    self._require_client().request_json("/flush_cookies", timeout=4.0)
                except Exception:
                    pass

                if temporarily_shown:
                    self._log_info("登录完成，已切换回无窗口后台模式")
                    pause_ctl.checkpoint()
                    self.set_window_mode("stealth")

            # 检测剩余时长（等待钱包区域渲染，最多 5 秒）
            self._log_info("正在检测云游戏剩余时长...")
            paid: int | None = None
            free: int | None = None
            for _ in range(5):
                pause_ctl.checkpoint()
                info = self._read_entry_info()
                paid = info.get("paidMinutes")
                free = info.get("freeMinutes")
                if paid is not None or free is not None:
                    break
                self._sleep_cancellable(1.0)

            pause_ctl.checkpoint()
            remaining = (paid or 0) + (free or 0)
            self._paid_time = paid or 0

            if paid is None and free is None:
                self._log_warning("无法识别剩余时长，将继续尝试进入游戏")
            elif remaining == 0:
                if signed_in_lobby_only:
                    cur = self._read_entry_state()
                    if cur == "game_running":
                        return cur
                    if cur in self.ENTRY_WAIT_STATES:
                        return self._finish_cloud_entry(resume_queue=True, waiting_state=cur)
                    if cur != "signed_in_lobby":
                        raise CloudGameProbeUnready("核对剩余时长时已无法确认已登录的云游戏大厅")
                self._log_error("云游戏剩余时长为 0，停止运行")
                raise CloudGameZeroDurationError("云游戏剩余时长为 0，停止运行")
            else:
                self._log_info(f"云游戏剩余时长：{remaining} 分钟（付费：{paid or 0} 分钟，免费：{free or 0} 分钟）")

            if game_option_enabled(self.cfg, "auto_battle_detect_enable"):
                self.change_auto_battle(True, fetch_uid=True)

            # 点击进入游戏
            self.dismiss_web_overlays()
            self._entry_request = "pending"
            click_res = self._lobby_action("click_start", {"signedInLobbyOnly": signed_in_lobby_only})
            if click_res.get("state") in ("game_running", "game_loading"):
                self._entry_request = None
                st = str(click_res["state"])
                if st == "game_running":
                    return st
                return self._finish_cloud_entry(resume_queue=True, waiting_state=st)
            if click_res.get("ok") is True:
                self._entry_request = "sent"
                self._queue_deadline = None
                return self._finish_cloud_entry(resume_queue=False)

            self._entry_request = None
            if signed_in_lobby_only:
                raise CloudGameProbeUnready(f"点击进入时已离开已登录的云游戏大厅：{click_res}")
            raise RuntimeError(f"点击进入游戏按钮失败：{click_res}")
        except (
            CloudGameLoginTimeoutError,
            CloudGamePageNotReadyError,
            CloudGameQueueTimeoutError,
            CloudGameZeroDurationError,
            CloudGameProbeUnready,
            CloudGameDisconnectedError,
            RunStopRequested,
        ):
            raise
        except Exception as exc:
            self.try_dump_page()
            self._log_error(f"进入云游戏失败: {exc}")
            return False

    # ---------------- Interruptions & Frame Capture ----------------

    def check_cloud_game_interruptions(self) -> None:
        if not self.is_connected():
            return
        now = time.monotonic()
        if now - self._last_interruption_check_time < 20.0:
            return
        self._last_interruption_check_time = now
        try:
            entry = self._read_entry_info(timeout=3.0)
        except Exception:
            return
        if entry.get("timeInsufficientDialog") is True:
            self._log_error("检测到付费时长耗尽弹窗，正在中断运行")
            from module.notification import notif
            from module.notification.notification import NotificationLevel

            notif.notify(
                content="云游戏付费时长已耗尽，无法继续游戏。请重新运行。",
                level=NotificationLevel.ERROR,
            )
            self.stop_game()
            raise CloudGamePaidTimeExhaustedError("云游戏付费时长已耗尽，游戏中断")

    def keep_playing(self, *, force: bool = False) -> bool:
        """通过官方云游戏控制通道节流发送保活信号，重置服务端长时间无操作计时。"""
        if not self.is_connected():
            return False
        now = time.monotonic()
        last_sent = getattr(self, "_last_keep_playing_time", None)
        if not force and last_sent is not None and (now - last_sent) < self.KEEP_PLAYING_INTERVAL:
            return False
        self._last_keep_playing_time = now
        try:
            res = self.eval_js(
                "JSON.stringify(window.__m7aWebKitBridge && typeof window.__m7aWebKitBridge.keepPlaying === 'function' "
                "? window.__m7aWebKitBridge.keepPlaying() : {ok:false,sent:false,error:'bridge_missing'})",
                timeout=3.0,
            )
        except RunStopRequested:
            raise
        except Exception as exc:
            self._log_debug(f"发送 WebKit 云游戏保活信号失败（可忽略）：{exc}")
            return False
        if isinstance(res, dict):
            if res.get("sent") is True:
                self._log_debug(f"已发送 WebKit 云游戏控制通道保活信号（via={res.get('via')}）")
                return True
            if res.get("ok") is False:
                self._log_debug(f"WebKit 云游戏控制通道保活返回异常（可忽略）：{res.get('error')}")
        return False

    def take_screenshot(self, crop=(0, 0, 1, 1), prefer_frame: bool = True) -> bytes | tuple[bytes, tuple[int, int]] | None:
        if not self.is_connected():
            return None
        if self.cfg.cloud_game_use_paid_time:
            self.check_cloud_game_interruptions()
        self.keep_playing()

        now = time.monotonic()
        if now < self._overlay_dismiss_until and (now - self._last_overlay_dismiss_ts) >= 3.0:
            self._last_overlay_dismiss_ts = now
            self.dismiss_web_overlays()

        cx, cy, cw, ch = (float(crop[0]), float(crop[1]), float(crop[2]), float(crop[3]))
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        cw = max(0.001, min(1.0 - cx, cw))
        ch = max(0.001, min(1.0 - cy, ch))

        # 极小裁剪区用无损 PNG 保证像素色检精准；常规大图用 JPEG q=92（已实测 0.000000 模板误差与 100% OCR 准确）
        fmt = "png" if (cw * ch) < 0.025 else "jpeg"
        img_bytes, headers, err = self._require_client().request_binary(
            "/capture",
            {"crop": [cx, cy, cw, ch], "format": fmt, "quality": 0.92, "method": "2d"},
            timeout=10.0,
        )
        if img_bytes:
            src_w = int(headers.get("x-m7a-source-width") or LOGICAL_WIDTH)
            src_h = int(headers.get("x-m7a-source-height") or LOGICAL_HEIGHT)
            return img_bytes, (src_w, src_h)

        # 检查是否渲染进程崩溃
        try:
            self._assert_webcontent_alive()
        except CloudGameDisconnectedError:
            raise
        except Exception:
            pass

        if not prefer_frame:
            snap, _, _ = self._require_client().request_binary("/snapshot", timeout=10.0)
            if snap:
                return snap

        self._log_debug(f"WebKit 抓帧暂未成功：{err}")
        return None

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame: bool = True) -> FrameCapture:
        pause_ctl.check_stop()
        cx, cy, cw, ch = (float(crop[0]), float(crop[1]), float(crop[2]), float(crop[3]))
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        cw = max(0.001, min(1.0 - cx, cw))
        ch = max(0.001, min(1.0 - cy, ch))

        result = self.take_screenshot(crop=(cx, cy, cw, ch), prefer_frame=prefer_frame)
        if not result:
            return False

        is_source_crop = isinstance(result, tuple)
        raw_bytes = result[0] if is_source_crop else result

        try:
            with Image.open(io.BytesIO(raw_bytes)) as opened:
                opened.load()
                img = opened.convert("RGB") if opened.mode != "RGB" else opened.copy()
        except Exception as exc:
            self._log_warning(f"WebKit 抓帧图像解码失败：{exc}")
            return False

        if not is_source_crop:
            sw, sh = img.size
            left_px = int(sw * cx)
            top_px = int(sh * cy)
            img = img.crop((left_px, top_px, left_px + max(1, int(sw * cw)), top_px + max(1, int(sh * ch))))

        left = int(LOGICAL_WIDTH * cx)
        top = int(LOGICAL_HEIGHT * cy)
        expected_w = max(1, int(round(LOGICAL_WIDTH * cw)))
        expected_h = max(1, int(round(LOGICAL_HEIGHT * ch)))
        if abs(img.width - expected_w) > 2 or abs(img.height - expected_h) > 2:
            img = img.resize((expected_w, expected_h), Image.Resampling.BILINEAR)

        return img, (left, top, img.width, img.height), 1

    # ---------------- Diagnostics, Clipboard & Shutdown ----------------

    def copy(self, text: str) -> bool:
        if not self.is_connected():
            return False
        payload = json.dumps(str(text or ""), ensure_ascii=False)
        try:
            res = self.eval_js(
                f"JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.setClipboardText({payload}) : {{ok:false,error:'bridge_missing'}})",
                timeout=4.0,
            )
            if isinstance(res, dict) and res.get("ok") is True:
                return True
            self._log_warning(f"写入云游戏内置剪贴板失败：{res}")
            return False
        except Exception as exc:
            self._log_warning(f"写入云游戏内置剪贴板失败：{exc}")
            return False

    def switch_to_game(self) -> bool:
        if self.is_headless():
            self._log_warning("游戏切换至前台失败：当前为无窗口模式")
            return False
        if not self.is_connected():
            return False
        try:
            res = self.set_window_mode("visible")
            return bool(res.get("ok"))
        except Exception:
            return False

    def try_dump_page(self, dump_dir: str | None = None) -> None:
        if not self.is_connected():
            return
        dump_dir = dump_dir or paths.webdump_dir()
        os.makedirs(dump_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

        try:
            snap, _, _ = self._require_client().request_binary("/snapshot", timeout=8.0)
            if snap:
                with open(os.path.join(dump_dir, f"{ts}.png"), "wb") as fh:
                    fh.write(snap)
        except Exception as exc:
            self._log_debug(f"保存 WebKit 页面截图失败：{exc}")

        try:
            html = self.eval_js("document.documentElement ? document.documentElement.outerHTML : ''", timeout=5.0)
            if isinstance(html, str):
                with open(os.path.join(dump_dir, f"{ts}.html"), "w", encoding="utf-8") as fh:
                    fh.write(html)
        except Exception as exc:
            self._log_debug(f"保存 WebKit 页面源码失败：{exc}")

        self._log_error(f"相关页面和截图已经保存到：{dump_dir}")

    def _leave_queue_before_quit(self, *, timeout: float = 4.0) -> bool:
        """关闭 WebKit 宿主前若处于排队态，先点击「退出排队 → 确认退出」触发服务端 leaveDispatchQueue。"""
        deadline = time.monotonic() + max(0.5, float(timeout))
        confirmed_leave = False
        saw_queue = False
        while time.monotonic() < deadline:
            try:
                res = self._lobby_action("leave_queue", {})
            except Exception as exc:
                self._log_debug(f"关闭前退出云游戏排队失败（可忽略）：{exc}")
                return False
            if not isinstance(res, dict):
                return False
            action = res.get("action")
            queuing = bool(res.get("queuing"))
            if action == "not_queuing" and not queuing:
                if saw_queue:
                    if confirmed_leave:
                        settle = min(0.7, max(0.0, deadline - time.monotonic()))
                        if settle > 0:
                            time.sleep(settle)
                    self._log_info("已退出云游戏排队")
                    return True
                return False
            if action is None:
                return False
            saw_queue = True
            if action in ("confirm_leave_queue", "clicked_and_confirmed"):
                confirmed_leave = True
                if not queuing:
                    settle = min(0.7, max(0.0, deadline - time.monotonic()))
                    if settle > 0:
                        time.sleep(settle)
                    self._log_info("已退出云游戏排队")
                    return True
            if res.get("ok") is False:
                self._log_debug(f"退出云游戏排队未找到按钮（{action}），继续关闭宿主")
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.2, remaining))
        return False

    def stop_game(self) -> bool:
        # 清理可能残留的二维码图片
        try:
            qr_filename = paths.qr_login_path()
            if os.path.exists(qr_filename):
                os.remove(qr_filename)
        except OSError:
            pass

        client = self.client
        if client is not None:
            try:
                self._log_info("正在安全断开云游戏会话...")
                try:
                    self.eval_js(
                        "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.releaseAll() : {ok:false})",
                        timeout=3.0,
                    )
                except Exception:
                    pass
                self._leave_queue_before_quit(timeout=4.0)
                try:
                    self.eval_js(
                        "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.stopGame() : {ok:false})",
                        timeout=4.0,
                    )
                except Exception:
                    pass

                # 确认云端视频流已断开（避免继续计费）
                deadline = time.monotonic() + 5.0
                retried = False
                while time.monotonic() < deadline:
                    time.sleep(0.5)
                    try:
                        probe, entry = self._probe_and_entry(timeout=3.0)
                        video_ready = bool(entry.get("videoReady"))
                        connected = (probe.get("pinia") or {}).get("clientConnect") if isinstance(probe, dict) else None
                        if (not video_ready) or (connected is False):
                            break
                        if not retried and time.monotonic() > deadline - 2.5:
                            retried = True
                            self.eval_js(
                                "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.stopGame() : {ok:false})",
                                timeout=3.0,
                            )
                    except Exception:
                        break

                try:
                    self.eval_js(
                        "JSON.stringify(window.__m7aWebKitBridge ? window.__m7aWebKitBridge.resetCanvas() : {ok:false})",
                        timeout=2.0,
                    )
                except Exception:
                    pass
                try:
                    client.request_json("/flush_cookies", timeout=3.0)
                except Exception:
                    pass
                try:
                    client.request_json("/quit", {"stopGame": False}, timeout=3.0)
                except Exception:
                    pass
            finally:
                self.client = None
                self._current_headless = None
                self._close_log_handle()

        if self._proc is not None:
            try:
                self._proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=2.0)
                except Exception:
                    try:
                        self._proc.kill()
                    except OSError:
                        pass
            self._proc = None

        try:
            if self.close_all_m7a_hosts(stop_cloud_game=False):
                self._log_info("检测到由小助手启动的内置浏览器，已成功关闭")
        except Exception as exc:
            self._log_warning(f"关闭内置浏览器失败: {exc}")
            return False

        self.reset_queue_wait()
        self.controller._preserve_browser_on_exit = True
        return True
