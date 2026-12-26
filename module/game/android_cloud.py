"""安卓系统 WebView 云游戏控制器（通过 Chaquopy 驱动 Kotlin WebCloudHost）。"""

from __future__ import annotations

from io import BytesIO
import json
import math
from pathlib import Path
import re
import threading
import time

from PIL import Image

from module.game.base import FrameCapture, GameControllerBase
from module.game.cloud_errors import WebCloudError
from utils.game_options import game_option_enabled
from utils.pause import RunStopRequested, pause_ctl


class AndroidWebCloudController(GameControllerBase):
    """在安卓系统 WebView 中运行 PC 版（1920x1080）云·星穹铁道的控制器。"""

    GAME_URL = "https://sr.mihoyo.com/cloud/"
    GAME_ROLES_API_URL = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn"
    GAME_ROLES_FETCH_TIMEOUT_S = 4.0
    KEEP_PLAYING_INTERVAL_S = 60.0
    _GAME_UID_PATTERN = re.compile(r"^[1-9]\d*$")
    LOGICAL_WIDTH = 1920
    LOGICAL_HEIGHT = 1080
    VIEWPORT_GAME_1080 = "game_1080"
    VIEWPORT_LOGIN_PORTRAIT = "login_portrait"
    INITIAL_LOCAL_STORAGE_PATH = Path("assets/config/initial_local_storage.json")

    ENTRY_WAIT_STATES = frozenset(("in_queue", "game_loading"))
    QUEUE_STATES = ENTRY_WAIT_STATES | {"game_running", "select_queue"}
    LOBBY_STATES = frozenset(("lobby", "signed_in_lobby"))
    TERMINAL_DISCONNECT_REASONS = frozenset(("duplicate_login", "session_ended", "kicked_idle"))

    _IMMEDIATE_FRAME_ERROR_CODES = frozenset({
        "webview_render_gone",
        "webview_disconnected",
        "webview_compatible_mode_required",
        "webview_render_failed",
        "webview_bridge_mismatch",
        "webview_page_not_ready",
        "webview_not_logged_in",
        "webview_unsupported",
    })

    _TERMINAL_BRIDGE_ERROR_CODES = frozenset({
        "webview_render_gone",
        "webview_disconnected",
        "webview_compatible_mode_required",
        "webview_render_failed",
        "webview_bridge_mismatch",
    })

    _RETRYABLE_FRAME_ERROR_CODES = frozenset({
        "webview_no_frame",
        "webview_frame_failed",
    })

    _PAGE_READY_RETRYABLE_CODES = frozenset({
        "webview_page_not_ready",
        "webview_timeout",
    })

    def __init__(self, cfg, logger=None):
        super().__init__(script_path=getattr(cfg, "script_path", None), logger=logger)
        self.cfg = cfg
        self._lock = threading.RLock()
        self._web_host = None
        self._bridge = None
        self._input = None

        # 运行期可调时序参数（测试可缩短轮询间隔以加速执行）
        self._ensure_page_timeout_ms = 30_000
        self._ensure_page_max_retries = 2
        self._entry_ready_timeout_s = 15.0
        self._login_hydrate_wait_s = 6.0
        self._wallet_poll_attempts = 5
        self._lobby_leave_timeout_s = 20.0
        self._first_frame_timeout_s = 45.0
        self._poll_interval_s = 0.5
        self._queue_poll_interval_s = 2.0
        self._interruption_check_interval_s = 20.0
        self._keep_playing_interval_s = self.KEEP_PLAYING_INTERVAL_S
        self._exit_timeout_ms = 8_000

        self._reset_run_state()

    def _reset_run_state(self) -> None:
        self._frame_seq = 0
        self._passport_rect = None
        self._logged_in: bool | None = None
        self._in_login_screen = False
        self._local_storage_injected = False
        self._reloaded_for_stream_settings = False
        self._page_ready = False
        self._started = False
        self._pause_active = False
        self._reconnect_attempts = 0
        self._consecutive_frame_timeouts = 0
        self._last_interruption_check_time = 0.0
        self._last_keep_playing_time: float | None = None
        self._last_black_frame_probe_time = 0.0
        self._frame_capture_times_ms: list[float] = []

    def get_frame_stats(self) -> dict:
        """返回本轮取帧次数、总耗时（秒）及 P50/P95（毫秒）。"""
        with self._lock:
            samples = sorted(self._frame_capture_times_ms)
        count = len(samples)
        if count == 0:
            return {"count": 0, "total_s": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
        total_ms = sum(samples)
        p50 = samples[min(count - 1, int((count - 1) * 0.50))]
        p95 = samples[min(count - 1, int((count - 1) * 0.95))]
        return {
            "count": count,
            "total_s": total_ms / 1000.0,
            "p50_ms": p50,
            "p95_ms": p95,
        }

    # ==================== 属性与宿主绑定 ====================

    @property
    def web_host(self):
        return self._web_host

    @property
    def bridge(self):
        return self._bridge

    @property
    def frame_sequence(self) -> int:
        return self._frame_seq

    @property
    def passport_rect(self):
        with self._lock:
            return dict(self._passport_rect) if isinstance(self._passport_rect, dict) else self._passport_rect

    def get_passport_rect(self):
        return self.passport_rect

    def attach_web_host(self, web_host, bridge=None) -> None:
        """绑定 Kotlin WebCloudHost 与 TaskRun bridge，并启用同进程内存版暂停控制。"""
        with self._lock:
            self._reset_run_state()
            self._web_host = web_host
            self._bridge = bridge

        on_state = getattr(bridge, "onPauseStateChanged", None) if bridge is not None else None
        pause_ctl.start_in_memory(on_state=on_state if callable(on_state) else None)
        self._pause_active = True

        register_pause = getattr(bridge, "registerPauseController", None) if bridge is not None else None
        if callable(register_pause):
            register_pause(pause_ctl, self.verify_or_reconnect_after_resume)

    def get_input_handler(self):
        from module.automation.webcloud_input import AndroidWebCloudInput

        handler = AndroidWebCloudInput(controller=self, logger=self.logger)
        self._input = handler
        return handler

    def is_headless(self) -> bool:
        return False

    def get_window_handle(self) -> int:
        return 0

    def get_resolution(self) -> tuple[int, int]:
        return (self.LOGICAL_WIDTH, self.LOGICAL_HEIGHT)

    def preserve_running_browser(self) -> None:
        """兼容电脑版接口；安卓 WebView 生命周期由宿主统一管理。"""

    def copy(self, text: str) -> bool:
        host = self._require_web_host()
        data = self._parse_host_json(host.setClipboard(str(text)), default_code="webview_page_not_ready")
        if data.get("ok") is not True:
            code = str(data.get("code") or "")
            msg = str(data.get("message") or "写入剪贴板失败")
            if code == "webview_render_gone":
                raise WebCloudError(code, msg)
            self.log_warning(f"写入剪贴板未确认（{code or 'unknown'}）：{msg}")
            return False
        # 留出短暂窗口让远端云游戏 DataChannel 完成 Windows 剪贴板同步，避免粘贴读到旧值。
        self._sleep(min(0.15, max(0.05, self._poll_interval_s)), respect_pause=True)
        return True

    # ==================== 内部协议与状态辅助 ====================

    def is_cancelled(self) -> bool:
        if pause_ctl.stop_requested:
            return True
        bridge = self._bridge
        if bridge is not None and callable(getattr(bridge, "isCancelled", None)):
            try:
                return bool(bridge.isCancelled())
            except Exception:
                return False
        return False

    def _is_paused(self) -> bool:
        if pause_ctl.is_paused():
            return True
        bridge = self._bridge
        if bridge is not None and callable(getattr(bridge, "isPaused", None)):
            try:
                return bool(bridge.isPaused())
            except Exception:
                return False
        return False

    def _check_cancelled(self) -> None:
        pause_ctl.check_stop()
        if self.is_cancelled():
            raise RunStopRequested()

    def _checkpoint(self, *, respect_pause: bool = True) -> None:
        if respect_pause:
            pause_ctl.checkpoint()
        else:
            pause_ctl.check_stop()
        if self.is_cancelled():
            raise RunStopRequested()

    def _sleep(self, seconds: float, *, respect_pause: bool = True) -> None:
        remaining = max(0.0, float(seconds))
        deadline = time.monotonic() + remaining
        while True:
            self._checkpoint(respect_pause=respect_pause)
            left = deadline - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.1, left))

    @staticmethod
    def _active_now() -> float:
        return time.monotonic() - pause_ctl.paused_seconds

    def _require_web_host(self):
        host = self._web_host
        if host is None:
            raise WebCloudError("webview_page_not_ready", "网页云游戏宿主尚未连接")
        return host

    @staticmethod
    def _parse_host_json(raw, *, default_code: str = "webview_page_not_ready") -> dict:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, (str, bytes)):
            try:
                parsed = json.loads(raw)
            except Exception as exc:
                raise WebCloudError(default_code, f"宿主返回 JSON 解析失败：{exc}") from exc
            if isinstance(parsed, dict):
                return parsed
        raise WebCloudError(default_code, "宿主返回了非对象响应")

    def _raise_for_host_error(self, data: dict, *, default_code: str = "webview_page_not_ready") -> None:
        code = str(data.get("code") or data.get("errorCode") or default_code)
        message = data.get("message") or data.get("error")
        detail = data.get("detail")
        if code == "webview_call_cancelled":
            if self.is_cancelled():
                raise RunStopRequested()
            raise WebCloudError("webview_page_not_ready", message or "网页调用被中断", detail=code)
        if code == "webview_not_logged_in":
            self._logged_in = False
            self._in_login_screen = True
            self._notify_login_state("LOGGED_OUT")
        raise WebCloudError(code, message, detail=detail)

    def _notify_login_state(self, state_name: str) -> None:
        bridge = self._bridge
        callback = getattr(bridge, "webLoginChanged", None) if bridge is not None else None
        if callable(callback):
            try:
                callback(state_name)
            except Exception as exc:
                self.log_debug(f"上报网页登录态失败：{exc}")

    def _notify_cloud_state(self, stage: str, progress: str | None = None) -> None:
        bridge = self._bridge
        callback = getattr(bridge, "cloudState", None) if bridge is not None else None
        if callable(callback):
            try:
                callback(stage, progress)
            except Exception as exc:
                self.log_debug(f"上报云游戏阶段失败：{exc}")

    def _get_host_state(self) -> dict:
        host = self._require_web_host()
        return self._parse_host_json(host.getHostState(), default_code="webview_page_not_ready")

    def _check_mobile_data_allowed(self, host_state: dict | None = None) -> dict:
        state = host_state if host_state is not None else self._get_host_state()
        if state.get("renderAlive") is False:
            raise WebCloudError("webview_render_gone")
        use_mobile_data = bool(getattr(self.cfg, "cloud_game_use_mobile_data", False))
        network_type = str(state.get("networkType") or "").strip().lower()
        if not use_mobile_data and network_type == "cellular":
            raise WebCloudError("cloud_mobile_data_disabled")
        return state

    def _probe_page(self, timeout_ms: int = 4_000, *, respect_pause: bool = True) -> dict:
        host = self._require_web_host()
        pause_recoveries = 0
        timeout_retries = 0
        while True:
            self._checkpoint(respect_pause=respect_pause)
            data = self._parse_host_json(host.probePage(int(timeout_ms)), default_code="webview_page_not_ready")
            if data.get("ok") is True:
                self._record_probe_state(data)
                return data
            code = str(data.get("code") or data.get("errorCode") or "webview_page_not_ready")
            if code == "webview_call_cancelled":
                if self.is_cancelled():
                    raise RunStopRequested()
                if respect_pause and pause_recoveries < 2:
                    pause_recoveries += 1
                    self._checkpoint(respect_pause=True)
                    continue
            if code == "webview_timeout":
                if timeout_retries < 1:
                    timeout_retries += 1
                    self.log_warning("页面状态探测超时，正在重试一次（1/1）")
                    self._sleep(min(0.5, self._poll_interval_s), respect_pause=respect_pause)
                    continue
                msg = data.get("message") or data.get("error") or "页面状态探测超时"
                raise WebCloudError("webview_page_not_ready", msg, detail="webview_timeout")
            self._raise_for_host_error(data, default_code="webview_page_not_ready")

    def _record_probe_state(self, probe: dict) -> None:
        entry_state = probe.get("entryState")
        logged_in = probe.get("loggedIn")
        rect = probe.get("passportRect")
        with self._lock:
            if isinstance(rect, dict):
                self._passport_rect = dict(rect)
            elif entry_state in ("game_running", "game_loading"):
                self._passport_rect = None
            if isinstance(logged_in, bool):
                self._logged_in = logged_in
            if entry_state == "login" or logged_in is False:
                self._in_login_screen = True
            elif logged_in is True:
                self._in_login_screen = False

    def _eval_bridge(self, expression: str, timeout_ms: int = 5_000, *, respect_pause: bool = True):
        host = self._require_web_host()
        pause_recoveries = 0
        timeout_retries = 0
        while True:
            self._checkpoint(respect_pause=respect_pause)
            outer = self._parse_host_json(host.evalScript(expression, int(timeout_ms)), default_code="webview_page_not_ready")
            if outer.get("ok") is not True:
                code = str(outer.get("code") or outer.get("errorCode") or "webview_page_not_ready")
                if code == "webview_call_cancelled":
                    if self.is_cancelled():
                        raise RunStopRequested()
                    if respect_pause and pause_recoveries < 2:
                        pause_recoveries += 1
                        self._checkpoint(respect_pause=True)
                        continue
                if code == "webview_timeout":
                    if timeout_retries < 1:
                        timeout_retries += 1
                        self.log_warning("页面脚本执行超时，正在重试一次（1/1）")
                        self._sleep(min(0.5, self._poll_interval_s), respect_pause=respect_pause)
                        continue
                    msg = outer.get("message") or outer.get("error") or "页面脚本执行超时"
                    raise WebCloudError("webview_page_not_ready", msg, detail="webview_timeout")
                self._raise_for_host_error(outer, default_code="webview_page_not_ready")
            value = outer.get("value")
            if isinstance(value, dict) and value.get("ok") is False:
                self._raise_for_host_error(value, default_code="webview_bridge_mismatch")
            return value

    # ==================== 取帧与错误截图 ====================

    @staticmethod
    def _validate_crop(crop) -> tuple[float, float, float, float]:
        if not isinstance(crop, (tuple, list)) or len(crop) != 4:
            raise ValueError(f"无效的截图裁剪区域：{crop!r}")
        c0, c1, c2, c3 = (float(v) for v in crop)
        if not all(math.isfinite(v) for v in (c0, c1, c2, c3)):
            raise ValueError(f"截图裁剪区域包含非有限数值：{crop!r}")
        c0 = max(0.0, min(1.0, c0))
        c1 = max(0.0, min(1.0, c1))
        c2 = max(0.0, min(1.0 - c0, c2))
        c3 = max(0.0, min(1.0 - c1, c3))
        if c2 <= 0.0 or c3 <= 0.0:
            raise ValueError(f"截图裁剪区域宽高必须大于 0：{crop!r}")
        return c0, c1, c2, c3

    @staticmethod
    def _decode_frame_result(result, crop_tuple: tuple[float, float, float, float], prefer_frame: bool) -> tuple[Image.Image, tuple[int, int, int, int], float, int]:
        raw_obj = getattr(result, "bytes", None)
        if raw_obj is None:
            raise WebCloudError("webview_frame_failed", "网页云游戏取帧返回空字节")
        raw = bytes(raw_obj)
        if not raw:
            raise WebCloudError("webview_frame_failed", "网页云游戏取帧字节为空")

        fmt = str(getattr(result, "format", "") or "").strip().lower()
        width = int(getattr(result, "width", 0) or 0)
        height = int(getattr(result, "height", 0) or 0)
        source_width = int(getattr(result, "sourceWidth", 0) or 0)
        source_height = int(getattr(result, "sourceHeight", 0) or 0)
        frame_seq = int(getattr(result, "frameSeq", 0) or 0)

        try:
            if fmt == "rgba":
                if width <= 0 or height <= 0:
                    raise WebCloudError("webview_frame_failed", f"RGBA 帧尺寸无效：{width}x{height}")
                expected = width * height * 4
                if len(raw) != expected:
                    raise WebCloudError("webview_frame_failed", f"RGBA 帧字节数不匹配：得到 {len(raw)}，期望 {expected}")
                rgba = Image.frombuffer("RGBA", (width, height), raw, "raw", "RGBA", 0, 1)
                image = rgba.convert("RGB")
                del rgba
            elif fmt in ("jpeg", "jpg", "png", "webp", ""):
                with BytesIO(raw) as bio:
                    with Image.open(bio) as decoded:
                        image = decoded.convert("RGB")
            else:
                raise WebCloudError("webview_frame_failed", f"不支持的帧格式：{fmt}")
        except WebCloudError:
            raise
        except Exception as exc:
            raise WebCloudError("webview_frame_failed", f"网页云游戏画面解码失败：{exc}") from exc
        finally:
            del raw

        c0, c1, c2, c3 = crop_tuple
        if source_width <= 0 or source_height <= 0:
            if (c0, c1, c2, c3) == (0.0, 0.0, 1.0, 1.0):
                source_width, source_height = image.size
            else:
                source_width = max(image.width, int(round(image.width / c2)))
                source_height = max(image.height, int(round(image.height / c3)))

        if prefer_frame and source_width > 0 and source_height > 0:
            if source_width == AndroidWebCloudController.LOGICAL_WIDTH and source_height == AndroidWebCloudController.LOGICAL_HEIGHT:
                scale_factor = 1.0
                left = min(source_width - 1, max(0, math.floor(source_width * c0)))
                top = min(source_height - 1, max(0, math.floor(source_height * c1)))
            else:
                scale_factor = source_width / float(AndroidWebCloudController.LOGICAL_WIDTH)
                left = min(AndroidWebCloudController.LOGICAL_WIDTH - 1, max(0, math.floor(AndroidWebCloudController.LOGICAL_WIDTH * c0)))
                top = min(AndroidWebCloudController.LOGICAL_HEIGHT - 1, max(0, math.floor(AndroidWebCloudController.LOGICAL_HEIGHT * c1)))
        else:
            scale_factor = 1.0
            left = min(max(source_width - 1, 0), max(0, math.floor(source_width * c0)))
            top = min(max(source_height - 1, 0), max(0, math.floor(source_height * c1)))

        screenshot_pos = (left, top, image.width, image.height)
        return image, screenshot_pos, scale_factor, frame_seq

    def _diagnose_and_recover_frame_failure(self, *, respect_pause: bool) -> bool:
        """运行期单次取帧失败后先核对移动数据与页面真实状态，区分断线/掉登录/渲染崩溃，可重连时执行有限重连。"""
        self._check_mobile_data_allowed()
        probe = self._probe_page(respect_pause=respect_pause)
        allow_net_reconnect = self._reconnect_attempts < 1
        disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=allow_net_reconnect)
        if disc is not None:
            self._reconnect_attempts += 1
            self.log_warning(f"取帧失败核查发现云游戏断线（{disc}），尝试重连（1/1）")
            self.startup_entry(disconnected=True, respect_pause=respect_pause)
            return True

        entry_state = probe.get("entryState")
        if entry_state == "login" or not probe.get("loggedIn"):
            self._notify_login_state("LOGGED_OUT")
            raise WebCloudError("webview_not_logged_in", "云游戏登录态已失效，请重新登录")

        player = probe.get("player") or {}
        if self._started and (entry_state in self.LOBBY_STATES or player.get("connected") is False):
            if allow_net_reconnect:
                self._reconnect_attempts += 1
                self.log_warning("取帧失败核查发现已离开游戏串流，尝试重连（1/1）")
                self.startup_entry(disconnected=True, respect_pause=respect_pause)
                return True
            raise WebCloudError("webview_disconnected", "云游戏串流已断开，请重新开始", detail="stream_dropped")

        return False

    def _capture_frame_internal(
        self,
        crop=(0, 0, 1, 1),
        prefer_frame: bool = True,
        *,
        respect_pause: bool = True,
        check_interruptions: bool = True,
        retry_frame_errors: bool = False,
    ) -> FrameCapture:
        if respect_pause:
            self._checkpoint(respect_pause=True)
        else:
            self._check_cancelled()

        if check_interruptions and self._started:
            self.check_cloud_game_interruptions()
            self.keep_playing(respect_pause=respect_pause)

        c0, c1, c2, c3 = self._validate_crop(crop)
        host = self._require_web_host()
        max_attempts = 2 if retry_frame_errors else 1

        for attempt in range(max_attempts):
            if attempt > 0:
                self._checkpoint(respect_pause=respect_pause)
            frame_started = time.monotonic()
            result = host.captureFrame("auto", 92, c0, c1, c2, c3, bool(prefer_frame), 4000)

            if not getattr(result, "ok", False):
                code = str(getattr(result, "errorCode", None) or "webview_frame_failed")
                msg = getattr(result, "errorMessage", None)
                if code == "webview_call_cancelled":
                    if self.is_cancelled():
                        raise RunStopRequested()
                    if respect_pause and self._is_paused():
                        self._checkpoint(respect_pause=True)
                    return False
                if code == "webview_timeout":
                    self._consecutive_frame_timeouts += 1
                    if self._consecutive_frame_timeouts >= 3:
                        raise WebCloudError("webview_frame_failed", msg or "连续多次取帧超时", detail=code)
                    return False
                if code in self._IMMEDIATE_FRAME_ERROR_CODES:
                    raise WebCloudError(code, msg)
                if code in self._RETRYABLE_FRAME_ERROR_CODES:
                    if retry_frame_errors and attempt + 1 < max_attempts:
                        reconnected = self._diagnose_and_recover_frame_failure(respect_pause=respect_pause)
                        if not reconnected:
                            self._sleep(min(0.3, self._poll_interval_s), respect_pause=respect_pause)
                        continue
                    raise WebCloudError(code, msg)
                raise WebCloudError("webview_frame_failed", msg, detail=code)

            try:
                image, pos, scale_factor, frame_seq = self._decode_frame_result(result, (c0, c1, c2, c3), bool(prefer_frame))
            except WebCloudError as exc:
                if exc.code == "webview_frame_failed" and retry_frame_errors and attempt + 1 < max_attempts:
                    reconnected = self._diagnose_and_recover_frame_failure(respect_pause=respect_pause)
                    if not reconnected:
                        self._sleep(min(0.3, self._poll_interval_s), respect_pause=respect_pause)
                    continue
                raise

            self._consecutive_frame_timeouts = 0
            elapsed_ms = (time.monotonic() - frame_started) * 1000.0
            with self._lock:
                self._frame_seq = frame_seq if frame_seq > 0 else self._frame_seq + 1
                self._frame_capture_times_ms.append(elapsed_ms)
            # 顶号或断线弹窗常伴随播放器变全黑但 <video> 仍在出黑帧；遇全黑整屏立即低频复核一次中断状态。
            if (
                check_interruptions
                and self._started
                and prefer_frame
                and (c0, c1, c2, c3) == (0.0, 0.0, 1.0, 1.0)
                and self._is_black_frame(image)
            ):
                now_black = time.monotonic()
                if (now_black - self._last_black_frame_probe_time) >= 3.0:
                    self._last_black_frame_probe_time = now_black
                    self.check_cloud_game_interruptions(force=True)
            return image, pos, scale_factor

        raise WebCloudError("webview_frame_failed")

    def capture_frame(self, crop=(0, 0, 1, 1), prefer_frame=True) -> FrameCapture:
        """抓取云游戏帧并返回 `(image, (left, top, width, height), scale_factor)`。"""
        return self._capture_frame_internal(
            crop=crop,
            prefer_frame=bool(prefer_frame),
            respect_pause=True,
            check_interruptions=True,
            retry_frame_errors=True,
        )

    def capture_error_frame(self):
        """抓取报错现场整屏（绝不截取登录页）；无播放器时回退 PixelCopy JPEG。"""
        host = self._web_host
        if host is None:
            return None
        if self._in_login_screen or self._logged_in is False:
            return None
        try:
            host_state = self._get_host_state()
            if host_state.get("renderAlive") is False:
                return None
            if host_state.get("viewportMode") == self.VIEWPORT_LOGIN_PORTRAIT:
                return None
            if self._logged_in is None:
                probe = self._probe_page(timeout_ms=1500, respect_pause=False)
                if probe.get("entryState") == "login" or not probe.get("loggedIn"):
                    return None
        except BaseException:
            return None

        result = None
        try:
            result = self._capture_frame_internal(
                crop=(0, 0, 1, 1),
                prefer_frame=True,
                respect_pause=False,
                check_interruptions=False,
            )
        except WebCloudError as exc:
            if exc.code != "webview_no_frame":
                return None
        except BaseException:
            return None

        if not result:
            try:
                # 回退整窗 PixelCopy（常见于大厅报错）前刷新一次探测：
                # 1) 避免登录态失效瞬间把登录弹窗截入；2) 同步刷新大厅通行证 ID 的动态坐标框 passport_rect。
                probe = self._probe_page(timeout_ms=1500, respect_pause=False)
                if probe.get("entryState") == "login" or not probe.get("loggedIn"):
                    return None
            except BaseException:
                pass
            try:
                result = self._capture_frame_internal(
                    crop=(0, 0, 1, 1),
                    prefer_frame=False,
                    respect_pause=False,
                    check_interruptions=False,
                )
            except BaseException:
                return None

        if not result:
            return None

        image, _, _ = result
        if image.size != (self.LOGICAL_WIDTH, self.LOGICAL_HEIGHT):
            resampling = getattr(Image, "Resampling", Image).BILINEAR
            image = image.resize((self.LOGICAL_WIDTH, self.LOGICAL_HEIGHT), resampling)
        return image, (0, 0, self.LOGICAL_WIDTH, self.LOGICAL_HEIGHT), 1.0

    # ==================== 本地配置注入 ====================

    def _resolve_initial_local_storage_path(self) -> Path:
        if self.INITIAL_LOCAL_STORAGE_PATH.is_file():
            return self.INITIAL_LOCAL_STORAGE_PATH
        return Path(__file__).resolve().parents[2] / self.INITIAL_LOCAL_STORAGE_PATH

    def _is_compatible_mode_enabled(self) -> bool:
        return bool(getattr(self.cfg, "cloud_game_compatible_mode", True))

    def _inject_initial_local_storage(self, *, respect_pause: bool = True) -> bool:
        if self._local_storage_injected:
            return False
        try:
            raw_text = self._resolve_initial_local_storage_path().read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except Exception as exc:
            self.log_warning(f"读取云游戏初始 localStorage 配置失败，已跳过：{exc}")
            data = None

        settings_changed = False
        if isinstance(data, dict) and data:
            payload_json = json.dumps(data, ensure_ascii=False)
            script = (
                "(function(){"
                f"var items={payload_json};"
                "var ks=Object.keys(items);"
                "var settingsChanged=false;"
                "for(var i=0;i<ks.length;i++){"
                "var key=ks[i];"
                "if(key==='clgm_web_app_settings_hkrpg_cn'){"
                "var existing={};var defaults={};"
                "try{existing=JSON.parse(window.localStorage.getItem(key)||'{}')||{};}catch(e1){existing={};}"
                "try{defaults=JSON.parse(String(items[key]))||{};}catch(e2){defaults={};}"
                "if(typeof existing!=='object'||Array.isArray(existing)){existing={};}"
                "var dks=Object.keys(defaults);"
                "for(var j=0;j<dks.length;j++){if(!(dks[j] in existing)){existing[dks[j]]=defaults[dks[j]];settingsChanged=true;}}"
                "window.localStorage.setItem(key,JSON.stringify(existing));"
                "}else{"
                "window.localStorage.setItem(key,String(items[key]));"
                "}"
                "}"
                "return {ok:true,settingsChanged:settingsChanged};"
                "})()"
            )
            try:
                res = self._eval_bridge(script, timeout_ms=5_000, respect_pause=respect_pause)
                settings_changed = bool(isinstance(res, dict) and res.get("settingsChanged") is True)
                self._local_storage_injected = True
                self.log_info("网页云游戏初始配置注入成功")
            except WebCloudError as exc:
                if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                    raise
                self.log_warning(f"注入网页云游戏初始配置失败（可忽略）：{exc}")

        if game_option_enabled(self.cfg, "auto_battle_detect_enable"):
            self.change_auto_battle(True, respect_pause=respect_pause)
        return settings_changed

    def _apply_android_stream_defaults(self, *, respect_pause: bool = True) -> dict | None:
        """同步安卓网页云游戏串流设置：兼容模式开关、30 FPS、关闭首次设置引导，并将云端游戏语言锁定为简体中文（zh-CN）。"""
        compat = self._is_compatible_mode_enabled()
        compat_js = "true" if compat else "false"
        script = (
            "(function(){"
            "if(window.m7cloud&&typeof window.m7cloud.applyStreamSettings==='function'){"
            f"return window.m7cloud.applyStreamSettings({{compatibleMode:{compat_js},fps:30,hideSettingGuide:true,gameLang:'zh-CN'}});"
            "}"
            "var k='clgm_web_app_settings_hkrpg_cn';"
            "var obj={};"
            "try{obj=JSON.parse(window.localStorage.getItem(k)||'{}')||{};}catch(e){obj={};}"
            "if(typeof obj!=='object'||Array.isArray(obj)){obj={};}"
            "var changed=false;"
            f"if(obj.compatibleModeSwitch!=={compat_js}){{changed=true;}}"
            "if(obj.fpsSetting!==30){changed=true;}"
            "if(obj.showGameMenuSettingGuide!==false){changed=true;}"
            "if(obj.gameLang!=='zh-CN'){changed=true;}"
            "var appliedViaStore=false;"
            "try{"
            "var app=document.querySelector('#app');"
            "var pinia=app&&app.__vue_app__&&app.__vue_app__.config&&app.__vue_app__.config.globalProperties&&app.__vue_app__.config.globalProperties.$pinia;"
            "if(pinia&&pinia._s){"
            "var compatApplied=false;var langApplied=false;"
            "var rootSettings=pinia._s.get('settings');"
            "var cs=pinia._s.get('settings/compatibleModeSwitch')||(rootSettings&&rootSettings.compatibleModeSwitch);"
            f"if(cs){{if(typeof cs.update==='function'){{cs.update({compat_js});}}else{{cs.current={compat_js};}}compatApplied=true;}}"
            "var fs=pinia._s.get('settings/fpsSetting')||(rootSettings&&rootSettings.fpsSetting);"
            "if(fs){if(typeof fs.update==='function'){fs.update(30);}else{fs.current=30;}}"
            "var gs=pinia._s.get('settings/showGameMenuSettingGuide')||(rootSettings&&rootSettings.gameMenuSettingGuideSwitch);"
            "if(gs){if(typeof gs.update==='function'){gs.update(false);}else{gs.current=false;}}"
            "var gl=pinia._s.get('settings/gameLang')||(rootSettings&&rootSettings.gameLang);"
            "if(gl){if(typeof gl.update==='function'){gl.update('zh-CN');}else{gl.current='zh-CN';}langApplied=true;}"
            "appliedViaStore=compatApplied&&langApplied;"
            "}"
            "}catch(e2){}"
            "var postObj={};"
            "try{postObj=JSON.parse(window.localStorage.getItem(k)||'{}')||{};}catch(e3){postObj={};}"
            "if(typeof postObj!=='object'||Array.isArray(postObj)){postObj={};}"
            "var merged=Object.assign({},obj,postObj);"
            f"merged.compatibleModeSwitch={compat_js};"
            "merged.fpsSetting=30;"
            "merged.showGameMenuSettingGuide=false;"
            "merged.gameLang='zh-CN';"
            "window.localStorage.setItem(k,JSON.stringify(merged));"
            f"return {{ok:true,storageChanged:changed,appliedViaStore:appliedViaStore,compatibleMode:{compat_js},gameLang:'zh-CN'}};"
            "})()"
        )
        try:
            res = self._eval_bridge(script, timeout_ms=5_000, respect_pause=respect_pause)
            via_store = res.get("appliedViaStore") if isinstance(res, dict) else None
            code_type = res.get("codeType") if isinstance(res, dict) else None
            game_lang = res.get("gameLang") if isinstance(res, dict) else None
            self.log_debug(
                f"已同步安卓网页云游戏串流配置（compatibleModeSwitch={compat}, fpsSetting=30, "
                f"gameLang={game_lang or 'zh-CN'}, viaStore={via_store}, codeType={code_type}）"
            )
            return res if isinstance(res, dict) else None
        except WebCloudError as exc:
            if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                raise
            self.log_warning(f"同步安卓网页云游戏串流配置失败（可忽略）：{exc}")
            return None

    @classmethod
    def _normalize_game_uid(cls, value) -> str | None:
        if value is None or isinstance(value, bool):
            return None
        text = str(value).strip()
        return text if cls._GAME_UID_PATTERN.fullmatch(text) else None

    @classmethod
    def _sanitize_uid_list(cls, raw_uids) -> list[str]:
        if not isinstance(raw_uids, (list, tuple)):
            return []
        uids: list[str] = []
        for item in raw_uids:
            uid = cls._normalize_game_uid(item)
            if uid and uid not in uids:
                uids.append(uid)
        return uids

    def _fetch_game_uids(self, *, timeout_s: float | None = None, respect_pause: bool = True) -> list[str]:
        """通过 WebView 页面内非阻塞 fetch 轮询米哈游角色绑定接口获取星穹铁道 UID 列表。"""
        fetch_timeout = self.GAME_ROLES_FETCH_TIMEOUT_S if timeout_s is None else max(0.5, float(timeout_s))
        timeout_ms = int(round(fetch_timeout * 1000))
        url_js = json.dumps(self.GAME_ROLES_API_URL)
        start_script = (
            "(function(){"
            "if(window.m7cloud&&typeof window.m7cloud.startGameUidFetch==='function'){"
            f"return window.m7cloud.startGameUidFetch({timeout_ms});"
            "}"
            "var store=window.__m7aGameUidFetch||(window.__m7aGameUidFetch={seq:0,tasks:{},order:[]});"
            "var reqId='uid_'+(++store.seq);"
            "var task={reqId:reqId,done:false,uids:[]};"
            "store.tasks[reqId]=task;store.order.push(reqId);"
            "while(store.order.length>8){var oldId=store.order.shift();if(oldId){delete store.tasks[oldId];}}"
            "var ctrl=null;var timer=null;"
            "function finish(uids){if(task.done){return;}task.done=true;task.uids=Array.isArray(uids)?uids:[];"
            "if(timer!==null){try{clearTimeout(timer);}catch(e0){}timer=null;}}"
            "if(typeof fetch!=='function'){finish([]);return {ok:true,reqId:reqId,done:true,uids:[]};}"
            "try{if(typeof AbortController==='function'){ctrl=new AbortController();}}catch(e1){}"
            f"timer=setTimeout(function(){{try{{if(ctrl){{ctrl.abort();}}}}catch(e2){{}}finish([]);}},{timeout_ms});"
            "var opts={credentials:'include'};if(ctrl){opts.signal=ctrl.signal;}"
            f"fetch({url_js},opts)"
            ".then(function(r){return (r&&r.ok)?r.json():null;})"
            ".then(function(b){"
            "if(!b||b.retcode!==0||!b.data||!Array.isArray(b.data.list)){finish([]);return;}"
            "var seen=Object.create(null);var out=[];"
            "for(var i=0;i<b.data.list.length;i++){"
            "var role=b.data.list[i];if(!role||typeof role!=='object'){continue;}"
            "if(role.game_biz&&role.game_biz!=='hkrpg_cn'){continue;}"
            "var uid=String(role.game_uid==null?'':role.game_uid).trim();"
            "if(/^[1-9]\\d*$/.test(uid)&&!seen[uid]){seen[uid]=true;out.push(uid);}"
            "}"
            "finish(out);"
            "}).catch(function(){finish([]);});"
            "return {ok:true,reqId:reqId,done:task.done,uids:task.uids.slice()};"
            "})()"
        )
        try:
            start_res = self._eval_bridge(start_script, timeout_ms=3_000, respect_pause=respect_pause)
        except WebCloudError as exc:
            if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                raise
            self.log_debug(f"启动网页角色 UID 查询失败（可忽略）：{exc}")
            return []
        if not isinstance(start_res, dict) or ("reqId" not in start_res and "done" not in start_res):
            return []
        if start_res.get("done") is True:
            return self._sanitize_uid_list(start_res.get("uids"))

        req_id = str(start_res.get("reqId") or "")
        if not req_id:
            return []
        req_id_js = json.dumps(req_id)
        poll_script = (
            "(function(){"
            "if(window.m7cloud&&typeof window.m7cloud.readGameUidFetch==='function'){"
            f"return window.m7cloud.readGameUidFetch({req_id_js});"
            "}"
            "var store=window.__m7aGameUidFetch;"
            f"var task=store&&store.tasks&&store.tasks[{req_id_js}];"
            "if(!task){return {ok:true,done:true,uids:[]};}"
            "return {ok:true,reqId:task.reqId,done:Boolean(task.done),uids:Array.isArray(task.uids)?task.uids.slice():[]};"
            "})()"
        )
        deadline = self._active_now() + fetch_timeout
        poll_step = 0.0 if self._poll_interval_s <= 0 else min(0.1, self._poll_interval_s)
        for _ in range(60):
            remaining = deadline - self._active_now()
            if remaining <= 0:
                break
            if poll_step > 0:
                self._sleep(min(poll_step, remaining), respect_pause=respect_pause)
            else:
                self._checkpoint(respect_pause=respect_pause)
            try:
                poll_res = self._eval_bridge(poll_script, timeout_ms=2_000, respect_pause=respect_pause)
            except WebCloudError as exc:
                if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                    raise
                self.log_debug(f"轮询网页角色 UID 失败（可忽略）：{exc}")
                return []
            if not isinstance(poll_res, dict):
                return []
            if poll_res.get("done") is True:
                return self._sanitize_uid_list(poll_res.get("uids"))
        return []

    def change_auto_battle(self, status: bool, *, fetch_uid: bool = True, respect_pause: bool = True) -> None:
        """同步游戏内自动战斗与二倍速开关到云游戏网页 localStorage。"""
        fetched_uids = self._fetch_game_uids(respect_pause=respect_pause) if fetch_uid else []
        extra_uids_js = json.dumps(fetched_uids)
        flag = 1 if status else 0
        script = (
            "(function(){"
            "var raw=window.localStorage.getItem('cg_hkrpg_cn_cloudData')||'{}';"
            "var cloud;try{cloud=JSON.parse(raw);}catch(e){cloud={};}"
            "if(!cloud||typeof cloud!=='object'||Array.isArray(cloud)){cloud={};}"
            "if(!cloud.value||typeof cloud.value!=='object'||Array.isArray(cloud.value)){cloud.value={};}"
            "var saveRaw=cloud.value.RPGCloudSave||'{}';"
            "var save;try{save=JSON.parse(saveRaw);}catch(e2){save={};}"
            "if(!save||typeof save!=='object'||Array.isArray(save)){save={};}"
            "if(!save.IntDicts||typeof save.IntDicts!=='object'||Array.isArray(save.IntDicts)){save.IntDicts={};}"
            f"save.IntDicts.OtherSettings_AutoBattleOpen={flag};"
            f"save.IntDicts.OtherSettings_IsSaveBattleSpeed={flag};"
            "var seen=Object.create(null);var uids=[];"
            "var lastUid=save.IntDicts.App_LastUserID;"
            "if(lastUid!==null&&lastUid!==undefined&&typeof lastUid!=='boolean'){"
            "var lastText=String(lastUid).trim();"
            "if(/^[1-9]\\d*$/.test(lastText)){seen[lastText]=true;uids.push(lastText);}"
            "}"
            f"var extra={extra_uids_js};"
            "for(var i=0;i<extra.length;i++){"
            "var u=String(extra[i]||'').trim();"
            "if(/^[1-9]\\d*$/.test(u)&&!seen[u]){seen[u]=true;uids.push(u);}"
            "}"
            f"for(var j=0;j<uids.length;j++){{save.IntDicts['User_'+uids[j]+'_SpeedUpOpen']={flag};}}"
            "cloud.value.RPGCloudSave=JSON.stringify(save);"
            "window.localStorage.setItem('cg_hkrpg_cn_cloudData',JSON.stringify(cloud));"
            "return {ok:true,hasUid:uids.length>0,uidCount:uids.length};"
            "})()"
        )
        try:
            res = self._eval_bridge(script, timeout_ms=5_000, respect_pause=respect_pause)
            if isinstance(res, dict) and res.get("hasUid") is True:
                if fetched_uids:
                    self.log_debug(f"已通过网页角色列表获取 UID 并写入云游戏自动战斗与二倍速配置：status={bool(status)}")
                else:
                    self.log_debug(f"已写入云游戏自动战斗与二倍速配置：status={bool(status)}")
            elif isinstance(res, dict) and res.get("hasUid") is False:
                self.log_debug(f"已写入云游戏自动战斗配置：status={bool(status)}（未检测到 UID，跳过二倍速）")
                self.log_info("未检测到 UID，战斗二倍速将在下次启动时自动配置")
            else:
                self.log_debug(f"已写入云游戏自动战斗配置：status={bool(status)}")
        except WebCloudError as exc:
            if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                raise
            self.log_warning(f"写入云游戏自动战斗配置失败（可忽略）：{exc}")

    # ==================== 开局、排队与重连 ====================

    def _ensure_page_ready(self, *, respect_pause: bool = True) -> dict:
        host = self._require_web_host()
        total_attempts = max(0, int(self._ensure_page_max_retries)) + 1
        last_error: WebCloudError | None = None
        pause_recoveries = 0

        attempt = 0
        while attempt < total_attempts:
            self._checkpoint(respect_pause=respect_pause)
            self._check_mobile_data_allowed()
            data = self._parse_host_json(
                host.ensurePageReady(self.GAME_URL, self.VIEWPORT_GAME_1080, int(self._ensure_page_timeout_ms)),
                default_code="webview_page_not_ready",
            )
            if data.get("ok") is True:
                self._page_ready = True
                return data

            code = str(data.get("code") or data.get("errorCode") or "webview_page_not_ready")
            msg = data.get("message") or data.get("error")
            detail = data.get("detail")

            if code == "webview_call_cancelled":
                if self.is_cancelled():
                    raise RunStopRequested()
                if respect_pause and pause_recoveries < 3:
                    pause_recoveries += 1
                    self._checkpoint(respect_pause=True)
                    continue
                raise WebCloudError("webview_page_not_ready", msg or "等待官方页面就绪被中断", detail=code)

            if code in self._PAGE_READY_RETRYABLE_CODES:
                last_error = WebCloudError("webview_page_not_ready", msg, detail=detail or code)
                attempt += 1
                if attempt < total_attempts:
                    self.log_warning(f"云游戏网页未就绪，正在进行第 {attempt}/{self._ensure_page_max_retries} 次重试：{msg or code}")
                    self._sleep(min(1.0, self._poll_interval_s), respect_pause=respect_pause)
                continue

            raise WebCloudError(code, msg, detail=detail)

        if last_error is not None:
            raise last_error
        raise WebCloudError("webview_page_not_ready")

    def start_game_process(self) -> bool:
        """校验网络策略并确保 WebView 已按 1080p PC 模式加载官方云游戏页。"""
        self._checkpoint(respect_pause=True)
        self._check_mobile_data_allowed()
        self._ensure_page_ready(respect_pause=True)
        return True

    def _get_max_queue_minutes(self) -> float:
        raw = getattr(self.cfg, "cloud_game_max_queue_time", 0)
        if isinstance(raw, bool):
            return 0.0
        try:
            minutes = float(raw)
            if math.isfinite(minutes) and minutes >= 0:
                return minutes
        except (TypeError, ValueError):
            pass
        return 0.0

    def _inspect_probe_dialogs(self, probe: dict, *, allow_network_reconnect: bool = False) -> str | None:
        dialogs = probe.get("dialogs") or {}
        if dialogs.get("browserUnsupported"):
            raise WebCloudError("webview_unsupported")
        if dialogs.get("insufficientTime"):
            raise WebCloudError("cloud_time_exhausted")
        disconnected = dialogs.get("disconnected")
        compat_enabled = self._is_compatible_mode_enabled()
        compat_prompt = bool(dialogs.get("compatibleModePrompt")) or disconnected == "compatible_mode_prompt"
        if compat_prompt or (disconnected == "render_failed" and not compat_enabled):
            reason = str(disconnected or "compatible_mode_prompt")
            if not compat_enabled:
                raise WebCloudError(
                    "webview_compatible_mode_required",
                    "云游戏画面渲染异常，请开启「兼容模式」后重新开始",
                    detail=reason,
                )
            if allow_network_reconnect:
                return reason
            raise WebCloudError(
                "webview_render_failed",
                "云游戏画面渲染失败，即使已开启兼容模式仍无法正常播放",
                detail=reason,
            )
        if disconnected == "render_failed":
            if allow_network_reconnect:
                return "render_failed"
            raise WebCloudError(
                "webview_render_failed",
                "云游戏画面渲染失败，即使已开启兼容模式仍无法正常播放",
                detail="render_failed",
            )
        if disconnected:
            reason = str(disconnected)
            if reason in self.TERMINAL_DISCONNECT_REASONS:
                reason_messages = {
                    "duplicate_login": "账号在另一处重复登录，云游戏连接已断开",
                    "session_ended": "云游戏会话已结束，请重新开始",
                    "kicked_idle": "长时间未操作，云游戏连接已断开",
                }
                raise WebCloudError("webview_disconnected", reason_messages.get(reason), detail=reason)
            if allow_network_reconnect:
                return reason
            raise WebCloudError("webview_disconnected", "云游戏网络连接已中断，请重新开始", detail=reason)
        return None

    def _wait_initial_probe(
        self,
        *,
        respect_pause: bool = True,
        allow_network_reconnect: bool = False,
        defer_stale_dialogs: bool = False,
    ) -> dict:
        active_start = self._active_now()
        hydrate_wait = min(max(0.0, float(self._login_hydrate_wait_s)), float(self._entry_ready_timeout_s))
        lobby_unhydrated_since: float | None = None
        while True:
            self._checkpoint(respect_pause=respect_pause)
            self._check_mobile_data_allowed()
            probe = self._probe_page(respect_pause=respect_pause)
            dialogs = probe.get("dialogs") or {}
            if defer_stale_dialogs:
                if dialogs.get("browserUnsupported"):
                    raise WebCloudError("webview_unsupported")
                if (
                    dialogs.get("disconnected")
                    or dialogs.get("paidTimeConfirm")
                    or dialogs.get("insufficientTime")
                    or probe.get("entryState") == "select_queue"
                ):
                    return probe
            disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=allow_network_reconnect)
            if disc is not None:
                return probe
            entry_state = probe.get("entryState")
            logged_in = probe.get("loggedIn") is True
            if logged_in or (entry_state is not None and entry_state != "lobby"):
                return probe
            now = self._active_now()
            if entry_state == "lobby":
                if lobby_unhydrated_since is None:
                    lobby_unhydrated_since = now
                if (now - lobby_unhydrated_since) >= hydrate_wait:
                    return probe
            if (now - active_start) >= self._entry_ready_timeout_s:
                raise WebCloudError("webview_page_not_ready", "官方云游戏页面大厅标志长时间未加载")
            self._sleep(self._poll_interval_s, respect_pause=respect_pause)

    def _validate_wallet_and_time(self, probe: dict, *, respect_pause: bool = True) -> dict:
        use_paid = bool(getattr(self.cfg, "cloud_game_use_paid_time", False))
        current_probe = probe
        attempts = max(1, int(self._wallet_poll_attempts))

        for attempt in range(attempts):
            self._inspect_probe_dialogs(current_probe, allow_network_reconnect=False)
            entry_state = current_probe.get("entryState")
            if entry_state in self.QUEUE_STATES:
                return current_probe
            if entry_state == "login" or not current_probe.get("loggedIn"):
                self._notify_login_state("LOGGED_OUT")
                raise WebCloudError("webview_not_logged_in")

            wallet = current_probe.get("wallet") or {}
            play_card_active = bool(wallet.get("playCardActive"))
            free_min = wallet.get("freeMin")
            paid_min = wallet.get("paidMin")

            if play_card_active:
                self.log_info("检测到有效云游戏畅玩卡，放行进入游戏")
                return current_probe

            if not use_paid:
                if free_min is not None:
                    if free_min <= 0:
                        raise WebCloudError("cloud_time_exhausted", "云游戏免费时长为 0，请在设置中开启「使用付费时长」或等待刷新")
                    self.log_info(f"云游戏剩余免费时长：{free_min} 分钟")
                    return current_probe
            else:
                if (free_min is not None and free_min > 0) or (paid_min is not None and paid_min > 0):
                    total = (free_min or 0) + (paid_min or 0)
                    self.log_info(
                        f"云游戏剩余可用时长：{total} 分钟（免费：{free_min if free_min is not None else '未知'} 分钟，"
                        f"付费：{paid_min if paid_min is not None else '未知'} 分钟）"
                    )
                    return current_probe
                if free_min is not None and paid_min is not None and (free_min + paid_min) <= 0:
                    raise WebCloudError("cloud_time_exhausted", "云游戏免费与付费时长均已耗尽，无法进入游戏")

            if attempt + 1 < attempts:
                self._sleep(self._poll_interval_s, respect_pause=respect_pause)
                self._check_mobile_data_allowed()
                current_probe = self._probe_page(respect_pause=respect_pause)

        raise WebCloudError("cloud_time_unreadable")

    @staticmethod
    def _is_black_frame(image: Image.Image) -> bool:
        extrema = image.getextrema()
        if not extrema:
            return True
        if isinstance(extrema[0], tuple):
            return max(channel[1] for channel in extrema) <= 8
        return extrema[1] <= 8

    def dismiss_overlays(self, *, respect_pause: bool = True, max_rounds: int = 5) -> int:
        """清理页面上的非关键引导/协议覆盖层（如画质/全屏三步引导、用户协议弹窗），返回累计关闭数。"""
        total = 0
        for round_idx in range(max(1, int(max_rounds))):
            try:
                res = self._eval_bridge("window.m7cloud.dismissOverlays()", timeout_ms=3_000, respect_pause=respect_pause)
            except WebCloudError as exc:
                if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                    raise
                self.log_debug(f"清理网页覆盖层跳过：{exc}")
                return total
            dismissed = int(res.get("dismissed", 0) or 0) if isinstance(res, dict) else 0
            if dismissed <= 0:
                return total
            total += dismissed
            self.log_debug(f"已关闭网页覆盖层（第 {round_idx + 1} 轮）：{res.get('actions')}")
            if round_idx + 1 < max_rounds:
                self._sleep(min(0.35, self._poll_interval_s), respect_pause=respect_pause)
        return total

    def _dismiss_overlays_safely(self, *, respect_pause: bool = True) -> None:
        self.dismiss_overlays(respect_pause=respect_pause, max_rounds=5)

    def _wait_for_first_frame(
        self,
        *,
        initial_probe: dict | None = None,
        respect_pause: bool = True,
        allow_reconnect: bool = False,
    ) -> str:
        """等待播放器 frameReady 并抓取首帧确认非全黑；返回 'ready' 或 'reconnect'。"""
        active_start = self._active_now()
        probe = initial_probe
        while True:
            self._checkpoint(respect_pause=respect_pause)
            self._check_mobile_data_allowed()
            if probe is None:
                probe = self._probe_page(respect_pause=respect_pause)

            disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=allow_reconnect)
            if disc is not None:
                return "reconnect"

            if probe.get("entryState") == "login" or not probe.get("loggedIn"):
                self._notify_login_state("LOGGED_OUT")
                raise WebCloudError("webview_not_logged_in")

            dialogs = probe.get("dialogs") or {}
            if dialogs.get("hasGuideClose"):
                self._dismiss_overlays_safely(respect_pause=respect_pause)

            player = probe.get("player") or {}
            if player.get("frameReady") is True:
                try:
                    captured = self._capture_frame_internal(
                        crop=(0, 0, 1, 1),
                        prefer_frame=True,
                        respect_pause=respect_pause,
                        check_interruptions=False,
                    )
                except WebCloudError as exc:
                    if exc.code != "webview_no_frame":
                        raise
                    captured = False
                if captured and not self._is_black_frame(captured[0]):
                    self._dismiss_overlays_safely(respect_pause=respect_pause)
                    self._started = True
                    self._last_interruption_check_time = time.monotonic()
                    return "ready"

            if self._active_now() - active_start >= self._first_frame_timeout_s:
                raise WebCloudError("webview_no_frame")

            probe = None
            self._sleep(self._poll_interval_s, respect_pause=respect_pause)

    def _reload_official_page_for_reconnect(self, *, respect_pause: bool = True) -> None:
        host = self._require_web_host()
        set_mode = getattr(host, "setViewportMode", None)
        if callable(set_mode):
            resp = self._parse_host_json(set_mode(self.VIEWPORT_GAME_1080), default_code="webview_page_not_ready")
            if resp.get("ok") is not True:
                self._raise_for_host_error(resp, default_code="webview_page_not_ready")
        self._page_ready = False
        self._ensure_page_ready(respect_pause=respect_pause)

    def enter_cloud_game(self, *, resume_queue: bool = False, signed_in_lobby_only: bool = False) -> bool:
        """进入网页云游戏：完成登录态/时长核验、排队监控与首帧就绪确认。"""
        return self.startup_entry(disconnected=False, respect_pause=True)

    def startup_entry(self, *, disconnected: bool = False, respect_pause: bool = True) -> bool:
        """统一开局与断线重连入口。"""
        try:
            return self._startup_entry_impl(disconnected=disconnected, respect_pause=respect_pause)
        except WebCloudError as exc:
            if disconnected and exc.code == "webview_page_not_ready":
                raise WebCloudError("webview_disconnected", "断线后重连云游戏页面失败", detail=str(exc)) from exc
            raise

    def _startup_entry_impl(self, *, disconnected: bool = False, respect_pause: bool = True) -> bool:
        self._checkpoint(respect_pause=respect_pause)
        self._check_mobile_data_allowed()

        if not self._page_ready:
            self._ensure_page_ready(respect_pause=respect_pause)

        fresh_startup = not disconnected and not self._started
        allow_net_reconnect = not disconnected and self._reconnect_attempts < 1
        probe = self._wait_initial_probe(
            respect_pause=respect_pause,
            allow_network_reconnect=True,
            defer_stale_dialogs=fresh_startup,
        )

        # 若新一轮开局时复用 WebView 仍残留上一轮的断线、队列选择或计费弹窗，先重载官方页清理残余模态框，不消耗本轮 1/1 重连额度。
        dialogs = probe.get("dialogs") or {}
        stale_reason = None
        if fresh_startup:
            if dialogs.get("disconnected"):
                stale_reason = f"断线弹窗（{dialogs.get('disconnected')}）"
            elif probe.get("entryState") == "select_queue":
                stale_reason = "队列选择弹窗"
            elif dialogs.get("paidTimeConfirm"):
                stale_reason = "星云币时长确认弹窗"
            elif dialogs.get("insufficientTime"):
                stale_reason = "时长不足弹窗"
        if stale_reason is not None:
            self.log_info(f"开局检测到上一轮残留{stale_reason}，重新加载官方页清理现场")
            self._reload_official_page_for_reconnect(respect_pause=respect_pause)
            probe = self._wait_initial_probe(respect_pause=respect_pause, allow_network_reconnect=False)
            dialogs = probe.get("dialogs") or {}

        # 若断线重连时页面仍停留在断线弹窗或旧串流（如后台黑屏/僵死 Canvas），先重载官方页回到大厅再继续。
        stale_game_session = disconnected and probe.get("entryState") == "game_running"
        if dialogs.get("disconnected") or stale_game_session:
            if disconnected:
                self.log_info("断线重连检测到页面仍停留在旧串流或断线状态，重新加载官方页回到大厅")
                self._reload_official_page_for_reconnect(respect_pause=respect_pause)
                probe = self._wait_initial_probe(respect_pause=respect_pause, allow_network_reconnect=False)
                self._inspect_probe_dialogs(probe, allow_network_reconnect=False)
            elif allow_net_reconnect:
                self._reconnect_attempts += 1
                self.log_warning("开局阶段检测到云游戏网络断线，尝试有限重连（1/1）")
                return self.startup_entry(disconnected=True, respect_pause=respect_pause)
            else:
                self._inspect_probe_dialogs(probe, allow_network_reconnect=False)

        entry_state = probe.get("entryState")
        if entry_state == "login" or not probe.get("loggedIn"):
            self._notify_login_state("LOGGED_OUT")
            raise WebCloudError("webview_not_logged_in")
        self._notify_login_state("LOGGED_IN")

        initial_settings_changed = self._inject_initial_local_storage(respect_pause=respect_pause)
        stream_res = self._apply_android_stream_defaults(respect_pause=respect_pause)
        stream_storage_changed = bool(
            isinstance(stream_res, dict) and stream_res.get("storageChanged") is True
        ) or initial_settings_changed
        if (
            entry_state in self.LOBBY_STATES
            and not self._reloaded_for_stream_settings
            and isinstance(stream_res, dict)
            and stream_res.get("appliedViaStore") is False
            and stream_storage_changed
        ):
            self._reloaded_for_stream_settings = True
            self.log_info("串流配置写入 localStorage 后页面设置存储尚未就绪，重载官方页以立即生效")
            self._reload_official_page_for_reconnect(respect_pause=respect_pause)
            probe = self._wait_initial_probe(respect_pause=respect_pause, allow_network_reconnect=False)
            self._inspect_probe_dialogs(probe, allow_network_reconnect=False)
            entry_state = probe.get("entryState")
            if entry_state == "login" or not probe.get("loggedIn"):
                self._notify_login_state("LOGGED_OUT")
                raise WebCloudError("webview_not_logged_in")
            self._apply_android_stream_defaults(respect_pause=respect_pause)

        if entry_state in self.LOBBY_STATES:
            probe = self._validate_wallet_and_time(probe, respect_pause=respect_pause)
            entry_state = probe.get("entryState")
            if entry_state in self.LOBBY_STATES:
                self._notify_cloud_state("lobby", None)
                self._eval_bridge(
                    "window.m7cloud.clickEnter({signedInLobbyOnly:true})",
                    timeout_ms=5_000,
                    respect_pause=respect_pause,
                )
                probe = None  # 点击进入后下一轮立即重新探测

        max_queue_minutes = self._get_max_queue_minutes()
        max_queue_seconds = math.inf if max_queue_minutes <= 0 else max_queue_minutes * 60.0
        queue_active_start: float | None = None
        lobby_wait_start: float | None = None
        lobby_retry_clicked = False
        select_attempts = 0
        last_wait_text: str | None = None
        game_stage_reported = False

        while True:
            self._checkpoint(respect_pause=respect_pause)
            self._check_mobile_data_allowed()

            if probe is None:
                probe = self._probe_page(respect_pause=respect_pause)

            allow_net_reconnect = not disconnected and self._reconnect_attempts < 1
            disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=allow_net_reconnect)
            if disc is not None:
                self._reconnect_attempts += 1
                self.log_warning(f"排队或进游戏阶段检测到云游戏断线（{disc}），尝试重连（1/1）")
                return self.startup_entry(disconnected=True, respect_pause=respect_pause)

            entry_state = probe.get("entryState")
            dialogs = probe.get("dialogs") or {}

            if entry_state == "login" or not probe.get("loggedIn"):
                self._notify_login_state("LOGGED_OUT")
                raise WebCloudError("webview_not_logged_in")

            if dialogs.get("paidTimeConfirm") or entry_state == "select_queue":
                select_attempts += 1
                if select_attempts > 5:
                    raise WebCloudError("webview_bridge_mismatch", "选择排队队列多次未生效")
                wallet = probe.get("wallet") or {}
                prefer_paid = bool(
                    wallet.get("playCardActive") or getattr(self.cfg, "cloud_game_use_paid_time", False)
                )
                arg_js = "true" if prefer_paid else "false"
                sel_res = self._eval_bridge(
                    f"window.m7cloud.selectQueue({arg_js})",
                    timeout_ms=5_000,
                    respect_pause=respect_pause,
                )
                if isinstance(sel_res, dict) and sel_res.get("paidTimeConfirmVisible") and prefer_paid:
                    self._eval_bridge(
                        "window.m7cloud.selectQueue(true)",
                        timeout_ms=5_000,
                        respect_pause=respect_pause,
                    )
                probe = None
                self._sleep(self._poll_interval_s, respect_pause=respect_pause)
                continue

            if entry_state == "in_queue":
                lobby_wait_start = None
                if queue_active_start is None:
                    queue_active_start = self._active_now()
                wait_text = (probe.get("queue") or {}).get("waitText")
                self._notify_cloud_state("queue", wait_text)
                if wait_text and wait_text != last_wait_text:
                    self.log_info(f"云游戏排队进度：{wait_text}")
                    last_wait_text = wait_text
                if math.isfinite(max_queue_seconds) and self._active_now() - queue_active_start >= max_queue_seconds:
                    raise WebCloudError(
                        "cloud_queue_timeout",
                        f"云游戏排队已超过最长等待时间（{max_queue_minutes:g} 分钟）",
                    )
                probe = None
                self._sleep(self._queue_poll_interval_s, respect_pause=respect_pause)
                continue

            if entry_state in ("game_loading", "game_running"):
                if not game_stage_reported:
                    self._notify_cloud_state("game", None)
                    game_stage_reported = True
                try:
                    wait_outcome = self._wait_for_first_frame(
                        initial_probe=probe,
                        respect_pause=respect_pause,
                        allow_reconnect=allow_net_reconnect,
                    )
                except WebCloudError as exc:
                    if exc.code == "webview_no_frame" and allow_net_reconnect:
                        self._reconnect_attempts += 1
                        self.log_warning("等待云游戏首帧超时，重新加载官方页重试一次（1/1）")
                        return self.startup_entry(disconnected=True, respect_pause=respect_pause)
                    raise
                if wait_outcome == "reconnect":
                    self._reconnect_attempts += 1
                    self.log_warning("等待首帧期间检测到云游戏断线，尝试重连（1/1）")
                    return self.startup_entry(disconnected=True, respect_pause=respect_pause)
                self.log_info("网页云游戏已进入游戏并确认画面就绪")
                return True

            if entry_state in self.LOBBY_STATES:
                if lobby_wait_start is None:
                    lobby_wait_start = self._active_now()
                elapsed_lobby = self._active_now() - lobby_wait_start
                if not lobby_retry_clicked and elapsed_lobby >= max(1.0, self._poll_interval_s * 2):
                    lobby_retry_clicked = True
                    self._eval_bridge(
                        "window.m7cloud.clickEnter({signedInLobbyOnly:true})",
                        timeout_ms=5_000,
                        respect_pause=respect_pause,
                    )
                elif elapsed_lobby >= self._lobby_leave_timeout_s:
                    raise WebCloudError("webview_page_not_ready", "点击进入游戏后长时间未离开大厅")
                probe = None
                self._sleep(self._poll_interval_s, respect_pause=respect_pause)
                continue

            # entryState 为 None（页面跳转过渡态）
            if lobby_wait_start is None:
                lobby_wait_start = self._active_now()
            if self._active_now() - lobby_wait_start >= self._entry_ready_timeout_s:
                raise WebCloudError("webview_page_not_ready", "等待进入云游戏页面状态超时")
            probe = None
            self._sleep(self._poll_interval_s, respect_pause=respect_pause)

    # ==================== 运行期健康与恢复 ====================

    def is_in_game(self) -> bool:
        if self._web_host is None:
            return False
        probe = self._probe_page(respect_pause=True)
        self._inspect_probe_dialogs(probe, allow_network_reconnect=False)
        player = probe.get("player") or {}
        return probe.get("entryState") == "game_running" and player.get("connected") is not False

    def check_cloud_game_interruptions(self, *, force: bool = False) -> None:
        """定期检查移动数据切网、时长耗尽、登录失效与断线弹窗。"""
        if self._web_host is None:
            return
        now = time.monotonic()
        if not force and (now - self._last_interruption_check_time) < self._interruption_check_interval_s:
            return

        self._check_mobile_data_allowed()
        probe = self._probe_page(respect_pause=True)
        allow_net_reconnect = self._reconnect_attempts < 1
        disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=allow_net_reconnect)
        if disc is not None:
            self._reconnect_attempts += 1
            self.log_warning(f"任务运行中检测到云游戏断线（{disc}），尝试重连（1/1）")
            self.startup_entry(disconnected=True, respect_pause=True)
            self._last_interruption_check_time = time.monotonic()
            return

        if probe.get("entryState") == "login" or not probe.get("loggedIn"):
            self._notify_login_state("LOGGED_OUT")
            raise WebCloudError("webview_not_logged_in", "云游戏登录态已失效，请重新登录")

        self._last_interruption_check_time = time.monotonic()

    def keep_playing(self, *, force: bool = False, respect_pause: bool = True) -> bool:
        """通过官方云游戏控制通道节流发送保活信号，重置服务端长时间无操作计时。"""
        if self._web_host is None:
            return False
        now = time.monotonic()
        last_sent = self._last_keep_playing_time
        if not force and last_sent is not None and (now - last_sent) < self._keep_playing_interval_s:
            return False
        self._last_keep_playing_time = now

        script = (
            "(function(){"
            "if(window.m7cloud&&typeof window.m7cloud.keepPlaying==='function'){"
            "return window.m7cloud.keepPlaying();"
            "}"
            "try{"
            "var app=document.querySelector('#app');"
            "var pinia=app&&app.__vue_app__&&app.__vue_app__.config&&app.__vue_app__.config.globalProperties&&app.__vue_app__.config.globalProperties.$pinia;"
            "var client=pinia&&pinia._s&&typeof pinia._s.get==='function'?pinia._s.get('client'):null;"
            "if(client&&typeof client==='object'){"
            "if(client.isConnect===false||!client.isConnect){return {ok:true,sent:false,via:'not_connected'};}"
            "if(typeof client.onAnyAction==='function'){client.onAnyAction(true,false,true);return {ok:true,sent:true,via:'pinia.onAnyAction'};}"
            "}"
            "}catch(e){return {ok:false,code:'keep_playing_failed',sent:false,error:String(e)};}"
            "return {ok:true,sent:false,via:'unavailable'};"
            "})()"
        )
        try:
            res = self._eval_bridge(script, timeout_ms=3_000, respect_pause=respect_pause)
        except RunStopRequested:
            raise
        except WebCloudError as exc:
            if exc.code in self._TERMINAL_BRIDGE_ERROR_CODES:
                raise
            self.log_debug(f"发送网页云游戏保活信号失败（可忽略）：{exc}")
            return False
        except Exception as exc:
            self.log_debug(f"发送网页云游戏保活信号异常（可忽略）：{exc}")
            return False

        if isinstance(res, dict) and res.get("sent") is True:
            self.log_debug(f"已发送网页云游戏控制通道保活信号（via={res.get('via')}）")
            return True
        return False

    def verify_or_reconnect_after_resume(self) -> bool | str:
        """供 Kotlin resumeTask() 在 controlExecutor 线程同步调用。

        注意：调用期间 Python 任务线程仍停留在 pause_ctl 卡点上，本方法不得阻塞在 pause_ctl.checkpoint()。
        返回 True 表示串流已就绪可放行任务；失败时返回与 TaskController 对齐的错误码字符串。
        """
        if self.is_cancelled():
            return "webview_disconnected"
        if self._web_host is None:
            return "webview_page_not_ready"

        try:
            host_state = self._check_mobile_data_allowed()
            if host_state.get("paused") is True:
                return "webview_disconnected"

            probe = self._probe_page(respect_pause=False)
            disc = self._inspect_probe_dialogs(probe, allow_network_reconnect=True)

            entry_state = probe.get("entryState")
            if entry_state == "login" or not probe.get("loggedIn"):
                self._notify_login_state("LOGGED_OUT")
                return "webview_not_logged_in"

            player = probe.get("player") or {}
            # 1. 仍在游戏中且串流健康：额外实抓一帧校验非全黑（规避后台 Canvas 宽高保留但已黑屏/僵死）
            if (
                disc is None
                and entry_state == "game_running"
                and player.get("connected") is not False
                and player.get("frameReady") is True
            ):
                try:
                    captured = self._capture_frame_internal(
                        crop=(0, 0, 1, 1),
                        prefer_frame=True,
                        respect_pause=False,
                        check_interruptions=False,
                        retry_frame_errors=False,
                    )
                except WebCloudError as exc:
                    if exc.code in self._RETRYABLE_FRAME_ERROR_CODES:
                        self.log_warning(f"恢复任务前试抓画面失败（{exc.code}），将尝试重连")
                        captured = False
                    else:
                        raise
                if captured and not self._is_black_frame(captured[0]):
                    return True
                self.log_warning("恢复任务前检测到云游戏画面为黑屏或未出帧，将尝试重连")

            # 2. 尚未正式进入游戏（在排队/加载/大厅时被暂停）且未断线，直接放行原启动循环继续
            if (
                not self._started
                and disc is None
                and entry_state in ("in_queue", "select_queue", "game_loading", "signed_in_lobby", "lobby")
            ):
                return True

            # 3. 已断线或掉回大厅/播放器失效：尝试最多 1 次重连
            self.log_warning("恢复任务前检测到云游戏串流已中断或画面失效，尝试重连（1/1）")
            self.startup_entry(disconnected=True, respect_pause=False)
            return True
        except WebCloudError as exc:
            self.log_warning(f"恢复任务前串流检查或重连失败：{exc.code}（{exc}）")
            return exc.code
        except RunStopRequested:
            return "webview_disconnected"
        except Exception as exc:
            self.log_warning(f"恢复任务前串流检查异常：{exc}")
            return "webview_disconnected"

    # ==================== 收尾退出 ====================

    def _release_inputs_safely(self) -> None:
        if self._input is not None:
            try:
                self._input.close()
            except Exception as exc:
                self.log_warning(f"关闭网页云游戏输入后端失败：{exc}")
        elif self._web_host is not None:
            try:
                self._web_host.releaseAllInputs()
            except Exception as exc:
                self.log_warning(f"释放宿主键鼠输入失败：{exc}")

    def _stop_pause_and_unbind_bridge(self) -> None:
        bridge = self._bridge
        if bridge is not None:
            register_pause = getattr(bridge, "registerPauseController", None)
            if callable(register_pause):
                try:
                    register_pause(None, None)
                except Exception:
                    pass
        if self._pause_active:
            pause_ctl.stop_in_memory()
            self._pause_active = False

    def stop_game(self) -> bool:
        """释放输入、停用内存暂停控制并调用宿主 exitCloudGame(8000) 确认串流断开。"""
        host = self._web_host
        self._release_inputs_safely()
        self._stop_pause_and_unbind_bridge()
        self._started = False
        self._page_ready = False
        self._last_keep_playing_time = None

        if host is None:
            return False

        try:
            data = self._parse_host_json(host.exitCloudGame(int(self._exit_timeout_ms)), default_code="cleanup_pending")
            confirmed = data.get("ok") is True and data.get("disconnected") is True
            if confirmed:
                if data.get("leftQueue") is True:
                    self.log_info("已退出云游戏排队并重置页面状态")
                else:
                    self.log_info("网页云游戏串流已确认断开")
            else:
                self.log_warning(f"网页云游戏退出未确认：{data.get('code') or data.get('message')}")
            return confirmed
        except Exception as exc:
            self.log_warning(f"退出网页云游戏异常：{exc}")
            return False
        finally:
            reset_state = getattr(host, "resetSessionState", None)
            if callable(reset_state):
                try:
                    reset_state()
                except Exception as exc:
                    self.log_debug(f"重置网页云游戏会话状态失败（可忽略）：{exc}")

    def finish_run(self, graceful: bool = True) -> bool:
        """任务收尾：先释放输入、解绑暂停控制，再确认串流已断开；返回是否确认退出。"""
        try:
            return self.stop_game()
        finally:
            with self._lock:
                self._web_host = None
                self._bridge = None
                self._input = None
