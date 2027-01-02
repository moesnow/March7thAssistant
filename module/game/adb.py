
"""Android 控制器。输入、取帧和看门狗共享同一次设备会话。"""
from collections import deque
from dataclasses import dataclass
from io import BytesIO
from threading import RLock
from typing import Literal
import time

from PIL import Image

from module.config.platform import get_ui_profile
from module.game.adb_transport import (
    RESOLUTION, Adb, AdbEnvironment, AdbError, AdbService,
    _probe_environment, get_adb_game_client, resolve_adb_path, resolve_adb_service_jar,
)
from module.game.base import FrameCapture, GameControllerBase
from module.localization import tr
from utils.pause import RunStopRequested, pause_ctl


_TEMPORARY_INPUT_ERRORS = {"game_not_on_display", "sdk_window_active"}
_STARTUP_TASK_MISSING_MS = 1000
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MULTI_DISPLAY_WARNING = b"[Warning] Multiple displays were found"


@dataclass
class _GameStartup:
    saw_task: bool = False
    saw_target_task: bool = False
    missing_since_ms: int | None = None
    relaunched: bool = False
    initial_pid: int | None = None
    pending_initial_exit: bool = False


@dataclass(frozen=True)
class AdbRuntimeStatus:
    connected: bool
    serial: str | None
    service_version: str | None
    display_id: int | None
    game_display_id: int | None
    game_running: bool
    sdk_window: bool
    capture_fps: float
    error_code: str | None
    error_message: str | None
    # 只用于界面，默认值兼容旧快照。
    move_back_retrying: bool = False
    status_unavailable: Literal["temporary", "disabled"] | None = None
    manual_action: str | None = None
    login_network_retrying: bool = False


def _pixel_crop(crop):
    x, y, w, h = crop
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
        raise ValueError("无效的截图裁剪区域")
    width, height = RESOLUTION
    left, top = int(x * width), int(y * height)
    right, bottom = min(width, int((x + w) * width)), min(height, int((y + h) * height))
    if right <= left or bottom <= top:
        raise ValueError("截图裁剪区域不足一个像素")
    return left, top, right - left, bottom - top


class AdbGameController(GameControllerBase):
    def __init__(self, cfg, logger=None):
        super().__init__(logger=logger)
        self.cfg = cfg
        self._lock = RLock()
        self._service = None
        self._environment = None
        self._input = None
        self._reset_display()

    def _reset_display(self):
        self._game_client = None
        self._on_event = None
        self._startup = None
        self._frame_health = None
        self._pending_move_focus = None
        self._display_id = None
        self._emulator_physical_display_id = None
        self._game_display_id = None
        self._game_pid = -1
        self._last_game_exit_event = None
        self._watching = False
        self._sdk_window = False
        self._sdk_window_event = None
        self._sdk_recovery = None
        self._moving = False
        self._move_back_retrying = False
        self._landscape = False
        self._failure = None
        self._pointer_down = False
        self._tap_ms = 50
        self._event_seq = 0
        self._events = deque(maxlen=256)
        self._last_event_poll = 0.0
        self._frame_seq = 0
        self._min_seq = 0
        self._input_ns = None
        self._frame_times = deque(maxlen=20)
        self._interactive = True
        self._keyguard_locked = False
        self._wake_tripped = False
        self._focus_recovery_epoch = 0
        self._stale_frame_discard_epoch = 0
        self._last_evidence_at = None
        self._last_evidence_seq = None
        self._cloud_rebuilding = False
        self._cloud_rebuild_grace_until = 0.0

    @property
    def game_client(self):
        return self._game_client or get_adb_game_client(self.cfg)

    @property
    def display_id(self):
        return self._display_id

    @property
    def frame_sequence(self):
        return self._frame_seq

    @property
    def focus_recovery_epoch(self):
        return self._focus_recovery_epoch

    @property
    def stale_frame_discard_epoch(self):
        return self._stale_frame_discard_epoch

    @property
    def events(self):
        with self._lock:
            return tuple(self._events)

    def _validated_tap_ms(self):
        if get_ui_profile(self.cfg).name != "touch_720":
            raise AdbError("ui_profile", tr("ADB 后端需要设置 ui_profile: touch_720"))
        tap_ms = self.cfg.adb_tap_ms
        if tap_ms is not None and (type(tap_ms) is not int or not 1 <= tap_ms <= 10000):
            raise AdbError("tap_duration", tr("adb_tap_ms 必须是 1 到 10000 毫秒之间的整数"))
        return tap_ms

    def _attach(self, environment, service, tap_ms):
        self._game_client = get_adb_game_client(self.cfg)
        self._service = service
        self._environment = environment
        self._tap_ms = tap_ms if tap_ms is not None else service.client.hello.get("default_tap_ms", 50)
        return environment

    def attach_virtual_session(self, environment: AdbEnvironment, service, *, on_event=None):
        """接管 APK 进程已鉴权的虚拟屏传输，不运行 adb 命令。"""
        with self._lock:
            if self._service is not None or self._failure or environment.device_type != "physical":
                raise RuntimeError("无法接管 Android 虚拟屏会话")
            attached = self._attach(environment, service, self._validated_tap_ms())
            self._on_event = on_event
            return attached

    def detach_virtual_session(self):
        """多账号沿用会话：松开本控制器对虚拟屏会话的占用，但不关闭连接，下一轮重新接管同一虚拟屏。"""
        with self._lock:
            event_seq = self._event_seq
            frame_seq = self._frame_seq
            min_seq = self._min_seq
            self._service = None
            self._environment = None
            self._reset_display()
            # 设备端服务和事件/帧序号都仍然存活，这三个单调游标不能归零，
            # 否则下一轮会重放上一轮历史看门狗事件或混入旧帧。
            self._event_seq = event_seq
            self._frame_seq = frame_seq
            self._min_seq = min_seq

    def connect(self, *, adb_path=None) -> AdbEnvironment:
        """启动并鉴权服务。当前运行断线后先 close，再显式发起下一次连接。"""
        with self._lock:
            if self._failure:
                raise self._failure
            if self._service is not None:
                return self._environment
            tap_ms = self._validated_tap_ms()
            adb = Adb(adb_path if adb_path is not None else resolve_adb_path(self.cfg.adb_path))
            environment = _probe_environment(adb, self.cfg)
            service = AdbService(adb)
            service.start(resolve_adb_service_jar(self.cfg.adb_service_jar))
            return self._attach(environment, service, tap_ms)

    def _call(self, cmd, **params):
        if self._failure:
            raise self._failure
        if self._service is None:
            raise AdbError("not_connected", tr("ADB 会话尚未启动，请先启动游戏"))
        try:
            return self._service.request(cmd, **params)
        except AdbError as error:
            if error.code in {"disconnected", "invalid_response"}:
                self._failure = error
            raise

    def _record_event(self, event, *, startup_exits=None):
        name = event["event"]
        if name == "game_exited" and "game_exit_diagnostics" in self.service_features():
            event = dict(event, diagnostics=self._game_exit_diagnostics(event))
        self._events.append(event)
        # 开始下一次移回时仍在重试，直到移回、耗尽次数或游戏窗口更换。
        if name == "move_back_failed":
            self._move_back_retrying = event.get("final") is False
        elif (name in ("move_back_succeeded", "move_back_frame_timeout", "game_exited", "game_started", "watchdog_started")
              or (name == "task_display_changed" and event.get("to") == self._display_id)):
            self._move_back_retrying = False
        if name == "focus_recovery_needed":
            if event.get("reason") == "move_back":
                self._pending_move_focus = event
            if self._frame_health is not None:
                self._frame_health.next_sample = 0
        if self._on_event is None:
            self.log_info(f"ADB 看门狗 {name}：{event}")
        else:
            self._on_event(event)
        if name == "watchdog_started":
            self._game_display_id = (event.get("task") or {}).get("display_id")
            pid = event.get("pid")
            if isinstance(pid, int):
                self._game_pid = pid
                if (self._startup is not None and hasattr(self._startup, "initial_pid")
                        and self._startup.initial_pid is None and pid > 0):
                    self._startup.initial_pid = pid
            self._sdk_window = bool(event.get("sdk_window"))
            self._sdk_window_event = event if self._sdk_window else None
            if "interactive" in event:
                self._interactive = bool(event["interactive"])
            if "keyguard_locked" in event:
                self._keyguard_locked = bool(event["keyguard_locked"])
        elif name == "game_started":
            pid = event.get("pid")
            if isinstance(pid, int) and pid > 0:
                self._game_pid = pid
                if self._startup is not None and hasattr(self._startup, "pending_initial_exit"):
                    self._startup.pending_initial_exit = False
                if getattr(self, "_cloud_rebuild_grace_until", 0.0) > 0:
                    self._cloud_rebuild_grace_until = 0.0
        elif name == "game_pid_rebound":
            to_pid = event.get("to_pid")
            if isinstance(to_pid, int) and to_pid > 0:
                self._game_pid = to_pid
        elif name == "device_state":
            if "interactive" in event:
                self._interactive = bool(event["interactive"])
            if "keyguard_locked" in event:
                self._keyguard_locked = bool(event["keyguard_locked"])
        elif name == "device_wake":
            if event.get("tripped"):
                self._wake_tripped = True
            if "keyguard_locked" in event:
                self._keyguard_locked = bool(event["keyguard_locked"])
            if event.get("interactive_after"):
                self._interactive = True
                self._min_seq = max(self._min_seq, event.get("frame_seq", 0) + 1, self._frame_seq + 1)
        elif name == "task_display_changed":
            self._game_display_id = event.get("to")
            if self._game_display_id != self._display_id:
                self._moving = False
        elif name in ("sdk_window_shown", "sdk_window_gone"):
            self._sdk_window = name == "sdk_window_shown"
            self._sdk_window_event = event if self._sdk_window else None
        elif name == "move_back_started":
            self._moving = True
        elif name in ("move_back_succeeded", "move_back_frame_timeout", "move_back_failed"):
            self._moving = False
            if name == "move_back_succeeded":
                self._min_seq = max(self._min_seq, event.get("first_frame_seq", 0))
            elif name == "move_back_frame_timeout":
                self._min_seq = max(self._min_seq, event.get("frame_seq", 0) + 1)
            elif event.get("final"):
                if event.get("reason") == "game_exited_after_move_back":
                    self._failure = AdbError("game_exited", tr(
                        "检测到游戏切回手机主屏后跨屏重启，运行期间请不要直接从桌面打开游戏，可在小助手内查看画面"
                    ))
                else:
                    self._failure = AdbError("move_back_failed", tr("游戏未能回到目标 Android 屏幕，请结束游戏后重试"))
        elif name == "manual_action_required":
            # 只使用当前窗口的识别结果，不能把上个弹窗的操作带到新窗口。
            recovery = self._sdk_recovery
            action = None
            classification = None
            if getattr(self, "account_switching", False):
                classification = (getattr(recovery, "classification", None)
                                  if (recovery is not None and self._sdk_window_event is not None
                                      and recovery.window == self._sdk_window_event.get("event_seq")) else None)
                # 切号状态机正在推进登录记录/确认弹窗；只有已确认是异常 SDK 窗口时才允许看门狗中断。
                if classification not in ("bilibili_privacy", "exit_dialog", "login_form", "unknown_static"):
                    return
            if (recovery is not None and self._sdk_window_event is not None
                    and recovery.window == self._sdk_window_event.get("event_seq")):
                classification = getattr(recovery, "classification", None)
                if classification == "exit_dialog" or (classification is None and recovery.recognized):
                    action = "exit_dialog"
                elif classification == "login_form":
                    action = "login"
            if action == "exit_dialog":
                message = "游戏退出确认未能自动取消，任务已中断，请取消退出后重新运行"
            elif classification == "bilibili_privacy":
                message = "B 服隐私政策提示未能自动同意，任务已中断，请在设备屏幕上处理后重新运行"
            else:
                message = "游戏需要手动登录，请在 Android 实体屏或模拟器中完成登录后重试"
            self._failure = AdbError(name, tr(message), manual_action=action)
        elif name == "game_exited":
            exited_pid = event.get("pid")
            if exited_pid is None or getattr(self, "_game_pid", -1) == exited_pid:
                self._game_pid = -1
            self._last_game_exit_event = event
            if getattr(self, "_cloud_rebuilding", False) or time.monotonic() < getattr(self, "_cloud_rebuild_grace_until", 0.0):
                pass
            elif self._startup is None:
                self._failure = AdbError(name, tr("Android 游戏进程已退出，请检查游戏与设备的后台设置后重试"))
            elif startup_exits is not None:
                startup_exits.append(event)
            elif not self._startup.saw_task:
                self._failure = AdbError(name, tr("Android 游戏进程已退出，请检查游戏与设备的后台设置后重试"))
        if (self._startup is not None and name in {"watchdog_started", "task_display_changed"}
                and self._game_display_id is not None):
            self._startup.saw_task = True
            self._startup.missing_since_ms = None
            if self._display_id is not None and self._game_display_id == self._display_id:
                if hasattr(self._startup, "saw_target_task"):
                    self._startup.saw_target_task = True
                if hasattr(self._startup, "pending_initial_exit"):
                    self._startup.pending_initial_exit = False

    def _game_exit_diagnostics(self, event):
        """只补充证据，不把诊断失败变成新的任务失败，也不根据推断继续发送输入。"""
        pause_ctl.check_stop()
        try:
            response, _ = self._service.request("game_exit_diagnostics", event_seq=event["event_seq"],
                                                timeout_ms=1500, timeout=2)
            pause_ctl.check_stop()
            diagnostics = response.get("diagnostics")
            if not isinstance(diagnostics, dict):
                raise ValueError("设备端没有返回游戏退出诊断")
            return diagnostics
        except RunStopRequested:
            raise
        except Exception as error:
            pause_ctl.check_stop()
            return {"status": "unavailable", "error": str(error)[:500]}

    def _poll_events(self, *, force=False, startup=False, frame_health=False, timeout=None):
        if not self._watching or (not force and time.monotonic() - self._last_event_poll < 0.35):
            return
        params = {"startup": True} if startup else {}
        if frame_health:
            params["frame_health"] = True
        if timeout is not None:
            params["timeout"] = timeout
        response, _ = self._call("events", after=self._event_seq, **params)
        self._last_event_poll = time.monotonic()
        startup_exits = []
        for event in response["events"]:
            self._record_event(event, startup_exits=startup_exits)
        self._event_seq = response["event_seq"]
        # 启动期消费完整批事件后再复核旧进程退出，避免本批已出现的新进程或目标屏任务被过早锁存的失败覆盖。
        if self._failure is None and self._startup is not None and startup_exits:
            state = self._startup
            last_exited_pid = startup_exits[-1].get("pid")
            game_pid = getattr(self, "_game_pid", -1)
            recovered_in_batch = (
                (self._display_id is not None and self._game_display_id == self._display_id)
                or (game_pid > 0 and game_pid != last_exited_pid and not getattr(state, "relaunched", False))
            )
            if recovered_in_batch:
                if hasattr(state, "pending_initial_exit"):
                    state.pending_initial_exit = False
            elif not state.saw_task:
                initial_pid = getattr(state, "initial_pid", None)
                if (not getattr(state, "relaunched", False)
                        and initial_pid is not None and last_exited_pid == initial_pid
                        and hasattr(state, "pending_initial_exit")):
                    state.pending_initial_exit = True
                else:
                    self._failure = AdbError("game_exited", tr("Android 游戏进程已退出，请检查游戏与设备的后台设置后重试"))
        if self._failure:
            raise self._failure
        return response

    def frame_health_snapshot(self, deadline):
        """启动和运行共用取样；新服务直接复核完整原帧，避免裁剪区域误报。"""
        with self._lock:
            if not self._display_id or "startup_snapshot" not in self._service.client.hello.get("features", ()):
                return None
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                response = self._poll_events(force=True, startup=True,
                    frame_health="display_focus_recovery" in self._service.client.hello.get("features", ()),
                    timeout=min(4, remaining))
            except AdbError as error:
                if self._failure is not None:
                    raise
                self.log_debug(f"ADB 虚拟屏状态取样不可用：{error}")
                return None
            if not response or self._sdk_window:
                return None
            snapshot = response.get("startup")
            if not isinstance(snapshot, dict) or snapshot.get("display_id") != self._display_id:
                return None
            snapshot["received_at"] = time.monotonic()
            # 两次取样之间也可能曾短暂锁屏、移走任务或弹出 SDK。
            snapshot["last_transition"] = next((event["event_seq"] for event in reversed(self._events)
                if event["event"] in {"device_state", "task_display_changed", "sdk_window_shown", "sdk_window_gone",
                                      "game_exited", "game_started", "move_back_started"}), 0)
            return snapshot

    def pending_move_focus(self, snapshot):
        event = self._pending_move_focus
        if event is None:
            return False
        self._pending_move_focus = None
        task = snapshot.get("watchdog", {}).get("task") or {}
        return event.get("display_id") == self._display_id and event.get("task_id") == task.get("task_id")

    def recover_display_focus(self, snapshot, reason, deadline):
        """模拟器和各版本 Android 真机虚拟屏共用一次恢复操作；每次故障的次数由健康监测管理。"""
        with self._lock:
            environment = self._environment
            if (environment is None or not self._display_id
                    or "display_focus_recovery" not in self._service.client.hello.get("features", ())):
                return False
            remaining = deadline - time.monotonic()
            if remaining < 4:
                return False
            task = snapshot.get("watchdog", {}).get("task") or {}
            if snapshot.get("display_id") != self._display_id or type(task.get("task_id")) is not int:
                return False
            pause_ctl.check_stop()
            operation_deadline = min(deadline, time.monotonic() + 15)
            # 用同一快照中的设备时钟锚定截止时间，服务排队和两次请求不能重新获得一份预算。
            device_deadline = snapshot["device_ms"] + int(
                (operation_deadline - snapshot["received_at"] - .5) * 1000)
            apply_sent = False
            try:
                result, _ = self._call("recover_display_focus", phase="prepare",
                                       timeout=operation_deadline - time.monotonic(),
                                       timeout_ms=int((operation_deadline - time.monotonic()) * 1000),
                                       deadline_ms=device_deadline, display_id=self._display_id,
                                       task_id=task["task_id"], reason=reason)
                report = result["recovery"]
                if report.get("status") == "prepared":
                    pause_ctl.check_stop()
                    remaining = operation_deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    # APK 的桥接在每次 request 前也检查用户停止；取证期间取消时不再进入注入阶段。
                    previous_min = self._min_seq
                    self._min_seq = max(self._min_seq, snapshot["frame"]["seq"] + 1, self._frame_seq + 1)
                    apply_sent = True
                    result, _ = self._call("recover_display_focus", phase="apply", timeout=remaining,
                                           attempt_id=report["attempt_id"])
                    report = result["recovery"]
                    if not report.get("attempted"):
                        self._min_seq = previous_min
                self._log_focus_recovery_report(report)
                injection = report.get("injection") or {}
                if any((injection.get(key) or "").startswith("inject_denied:") for key in ("down_error", "cancel_error")):
                    raise AdbError("inject_denied", tr("Android 拒绝触摸注入，请检查开发者选项中的「USB 调试（安全设置）」「禁止权限监控」等模拟点击相关开关是否开启"))
                if report.get("attempted"):
                    # 本次截图在恢复输入之前取得，交回任务前必须跨过新的帧边界。
                    self._min_seq = max(self._min_seq, snapshot["frame"]["seq"] + 1, self._frame_seq + 1)
                    self._focus_recovery_epoch += 1
                    self.log_warning("后台虚拟屏画面持续异常，已尝试一次焦点恢复，继续等待游戏画面")
                    return "requested"
                # 取证或等待输入锁期间恢复出帧、切换页面或锁屏，不能用过期的黑帧立即判失败。
                if report.get("status") in {"picture_resumed", "context_changed", "task_changed", "sdk_window",
                                             "device_unavailable", "focus_changed", "active_gesture"}:
                    return "deferred"
                return None
            except RunStopRequested:
                raise
            except AdbError as error:
                if self._failure is not None or error.code == "inject_denied":
                    raise
                self.log_debug(f"ADB 虚拟屏焦点恢复不可用：{error}")
            except Exception as error:
                self.log_debug(f"ADB 虚拟屏焦点恢复不可用：{error}")
            # apply 可能已经执行，只是回执迟到。保持新帧边界并观察，不重发输入。
            if apply_sent:
                self._focus_recovery_epoch += 1
                return "uncertain"
            return None

    def _log_focus_recovery_report(self, report):
        summary = {key: value for key, value in report.items() if key not in {"before", "after"}}
        self.log_debug(f"ADB 虚拟屏焦点恢复结果：{summary}")
        for stage in ("before", "after"):
            evidence = report.get(stage)
            if not isinstance(evidence, dict):
                if evidence is not None:
                    self.log_debug(f"ADB 虚拟屏焦点恢复 {stage}={evidence}")
                continue
            for key, value in evidence.items():
                if key == "game_layers" and isinstance(value, dict):
                    for layer, fields in value.items():
                        self.log_debug(f"ADB 虚拟屏焦点恢复 {stage} SurfaceFlinger {layer} {fields}")
                else:
                    self.log_debug(f"ADB 虚拟屏焦点恢复 {stage} {key}={value}")

    def log_startup_evidence(self, deadline, *, min_remaining=8):
        """已判定故障后再读系统窗口和 SurfaceFlinger；取证失败仍返回原故障。"""
        remaining = deadline - time.monotonic()
        if remaining < min_remaining:
            return None
        timeout = min(8.0, remaining)
        try:
            with self._lock:
                self._last_evidence_at = time.monotonic()
                self._last_evidence_seq = self._frame_seq
                params = {"timeout_ms": max(500, int(timeout * 1000))} if timeout < 8.0 else {}
                result, _ = self._call("startup_evidence", timeout=timeout, **params)
            for layer, fields in result.get("game_layers", {}).items():
                self.log_debug(f"ADB SurfaceFlinger {layer} {fields}")
            for key, value in result.items():
                if key not in {"id", "ok", "game_layers"}:
                    self.log_debug(f"ADB 虚拟屏系统诊断 {key}={value}")
            if not result.get("game_layers"):
                self.log_debug("ADB SurfaceFlinger 未取得游戏图层的 buffer 信息")
            return result
        except Exception as error:
            self.log_debug(f"ADB 虚拟屏系统诊断不可用：{error}")
            return None

    def log_frame_timeout_evidence(self, timeout=5.0):
        """运行期因停帧或黑帧中止前补采一次系统证据；短时间内对同一帧已采过则跳过。"""
        with self._lock:
            if self._service is None or self._failure is not None or not self._display_id:
                return
            features = self._service.client.hello.get("features", ())
            if "startup_snapshot" not in features and "display_focus_recovery" not in features:
                return
            if (self._last_evidence_at is not None and self._last_evidence_seq == self._frame_seq
                    and time.monotonic() - self._last_evidence_at < 8):
                return
        self.log_startup_evidence(time.monotonic() + timeout, min_remaining=1.0)

    def get_runtime_status(self) -> AdbRuntimeStatus:
        """查询本进程的会话。未连接时不启动服务，连接故障通过 error_code 返回。"""
        with self._lock:
            watchdog = {}
            if self._service is not None and self._failure is None:
                try:
                    self._poll_events(force=True)
                    status, _ = self._call("status")
                    watchdog = status["watchdog"]
                except AdbError as error:
                    self._failure = error
            task = watchdog.get("task") or {}
            healthy = self._service is not None and not (
                self._failure and self._failure.code in {"disconnected", "invalid_response", "adb_server_restarted"}
            )
            times = self._frame_times
            fps = 0.0
            if len(times) > 1 and time.monotonic() - times[-1] < 3:
                fps = (len(times) - 1) / max(0.001, times[-1] - times[0])
            return AdbRuntimeStatus(
                healthy, self._environment.device.serial if self._environment else None,
                self._service.client.hello["version"] if healthy else None, self._display_id,
                task.get("display_id", self._game_display_id), watchdog.get("pid", -1) > 0,
                bool(watchdog.get("sdk_window")) or self._sdk_window, fps,
                self._failure.code if self._failure else None, str(self._failure) if self._failure else None,
                move_back_retrying=self._move_back_retrying and self._failure is None,
                manual_action=self._failure.manual_action if self._failure else None,
            )

    def prepare_display(self) -> int:
        with self._lock:
            environment = self.connect()
            if self._display_id is not None:
                return self._display_id
            use_display_zero = environment.device_type == "emulator"
            if use_display_zero and environment.sdk < 34:
                if self.cfg.adb_device_type == "emulator":
                    raise AdbError("emulator_input_unsupported", tr(
                        "display 0 的触摸目标校验需要 Android 14 或更高版本，请设置 adb_device_type: physical 使用虚拟屏"
                    ))
                use_display_zero = False

            if use_display_zero:
                if sorted(environment.display_size) != sorted(RESOLUTION):
                    raise AdbError("emulator_resolution", tr(
                        "模拟器 display 0 当前为 {width}×{height}。请在模拟器设置中选择 1280×720 横屏后重试"
                    ).format(width=environment.display_size[0], height=environment.display_size[1]))
                self._display_id = 0
            else:
                response, _ = self._call("create_display", width=RESOLUTION[0], height=RESOLUTION[1], dpi=240)
                self._display_id = response["display_id"]
                self.log_debug(f"ADB 虚拟屏 display={self._display_id} size={RESOLUTION} dpi=240 "
                               f"device={self._service.client.hello.get('device')} diagnostic={response.get('diagnostic')}")
            return self._display_id

    def start_game_process(self, *, recover_startup=False, resume=False) -> bool:
        with self._lock:
            display_id = self.prepare_display()
            client = self.game_client
            if not self._environment.game_installed:
                raise AdbError("game_not_installed", tr("Android 设备未安装 {game}").format(game=tr(client.title)))
            if client.cloud and "multiple_main_activities" not in self._service.client.hello.get("features", ()):
                raise AdbError("service_version", tr("启动云·星穹铁道 App 需要新版设备端服务，请更新 adb_service_jar"))
            if self._watching:
                self._poll_events(force=True)
                return True
            if recover_startup:
                self._startup = _GameStartup()

            # MuMu 的独立应用窗口可能把显式指定到 display 0 的启动重定向到外接屏。
            features = self._service.client.hello.get("features", ())
            activities = {"main_activities": list(client.main_activities)} if client.cloud else {}
            watchdog_extra = {}
            if display_id != 0 and "sdk_virtual_manual_timeout" in features:
                # 虚拟屏支持客户端对 SDK 窗口做内容分级判定，设备端保留 60s 硬上限兜底，实体屏仍维持 15s。
                watchdog_extra["virtual_manual_timeout_ms"] = 60000
            self._call("watchdog", package=client.package, main_activity=client.main_activities[0], display_id=display_id,
                       auto_focus=display_id != 0 and self._environment.virtual_auto_focus,
                       focus_recovery="display_focus_recovery" in features,
                       subscribe=False, **activities, **watchdog_extra)
            launch_params = {}
            if client.cloud and display_id != 0 and "cloud_cold_start" in features:
                # 仅在云 App 处于非串流旧进程（如实体屏大厅）时受控冷启动，避免跨密度迁屏导致控件缩放遮挡免费时长。
                launch_params["cold_start_unless_activity"] = f"{client.package}/{client.main_activities[-1]}"
            if resume:
                # 游戏内切换账号沿用上一个账号的虚拟屏：游戏还在屏上时只补看门狗，不再 start-activity，
                # 避免把停在主界面的游戏重新拉起；游戏不在屏上时设备端会照常启动。
                launch_result, _ = self._call(
                    "launch_if_missing", timeout=17, timeout_ms=15000, display_id=display_id,
                    component=client.component, wait=False,
                )
                if not (isinstance(launch_result, dict) and launch_result.get("launched")):
                    self.log_debug("游戏仍在虚拟屏上运行，沿用上一次启动，不再重新拉起")
            else:
                launch_result, _ = self._call("launch", timeout=17, timeout_ms=15000, display_id=display_id,
                                              component=client.component, **launch_params)
            if isinstance(launch_result, dict) and launch_result.get("cold_restarted"):
                self.log_info("云 App 此前已在其他屏幕运行（非串流），已自动冷启动到后台虚拟屏")
            self._watching = True
            self._poll_events(force=True)
            return True

    def recover_stale_hidden_task(self, snapshot, deadline):
        """启动期确认隐藏空壳任务长期滞留在错误屏幕后，在原虚拟屏有界补启一次。"""
        with self._lock:
            startup = self._startup
            if startup is None or self._display_id is None:
                return None
            if startup.relaunched:
                return "already_relaunched"
            remaining = deadline - time.monotonic()
            if remaining < 1:
                return False
            pause_ctl.check_stop()
            features = self.service_features()
            if "stale_hidden_task_recovery" in features:
                result, _ = self._call(
                    "launch_if_missing",
                    timeout=min(4, remaining),
                    timeout_ms=int(min(3.0, remaining) * 1000),
                    display_id=self._display_id,
                    component=self.game_client.component,
                    wait=False,
                    allow_stale_hidden_task=True,
                )
                launched = bool(result.get("launched"))
                seq = result.get("seq", 0)
            else:
                status, _ = self._call("status", timeout=min(4, remaining))
                dog = status.get("watchdog") or {}
                task = dog.get("task") or {}
                if (not dog.get("interactive") or dog.get("keyguard_locked") or dog.get("sdk_window")
                        or task.get("display_id") == self._display_id
                        or task.get("visible") is not False or task.get("top_activity")):
                    return False
                remaining = deadline - time.monotonic()
                if remaining < 1:
                    return False
                result, _ = self._call(
                    "launch",
                    timeout=min(4, remaining),
                    timeout_ms=int(min(3.0, remaining) * 1000),
                    display_id=self._display_id,
                    component=self.game_client.component,
                    wait=False,
                )
                launched = True
                seq = result.get("seq", 0)
            if not launched:
                return False
            startup.relaunched = True
            startup.saw_task = False
            startup.missing_since_ms = None
            if hasattr(startup, "saw_target_task"):
                startup.saw_target_task = False
            if hasattr(startup, "pending_initial_exit"):
                startup.pending_initial_exit = False
            self._min_seq = max(self._min_seq, seq + 1, self._frame_seq + 1)
            self.log_warning("检测到游戏隐藏任务滞留在其他屏幕，已在原虚拟屏重新启动游戏")
            return "relaunched"

    def cold_restart_cloud_lobby(self, deadline) -> bool:
        """云游戏大厅出现跨密度排版异常（非串流）时，在原虚拟屏受控冷重建一次。"""
        with self._lock:
            if (not self.game_client.cloud or self._service is None
                    or not self._display_id or "stop_app" not in self.service_features()):
                return False
            remaining = deadline - time.monotonic()
            if remaining < 6:
                return False
            pause_ctl.check_stop()
            if self.is_cloud_streaming(min(deadline, time.monotonic() + 3)):
                return False
            self._cloud_rebuilding = True
            self._cloud_rebuild_grace_until = time.monotonic() + 8.0
            try:
                self._call("stop_app", package=self.game_client.package, timeout=min(3, remaining))
                wait_until = min(deadline, time.monotonic() + 2.0)
                while time.monotonic() < wait_until:
                    pause_ctl.check_stop()
                    try:
                        status, _ = self._call("status", timeout=min(1.5, max(0.2, wait_until - time.monotonic())))
                        if (status.get("watchdog") or {}).get("pid", -1) <= 0:
                            break
                    except AdbError as error:
                        if self._failure is not None:
                            raise
                        self.log_debug(f"云 App 冷重建等待退出查询失败：{error}")
                        break
                    time.sleep(min(0.2, max(0.0, wait_until - time.monotonic())))
                remaining = deadline - time.monotonic()
                if remaining < 2:
                    return False
                result, _ = self._call(
                    "launch",
                    timeout=min(10, remaining),
                    timeout_ms=int(min(8.0, remaining) * 1000),
                    display_id=self._display_id,
                    component=self.game_client.component,
                    wait=False,
                )
                self._min_seq = max(self._min_seq, result.get("seq", 0) + 1, self._frame_seq + 1)
                if self._startup is not None:
                    self._startup.saw_task = False
                    self._startup.saw_target_task = False
                    self._startup.missing_since_ms = None
                self.log_warning("检测到云游戏大厅排版异常且缺少免费时长信息，已在后台虚拟屏重新冷启动云 App")
                return True
            finally:
                self._cloud_rebuilding = False

    def recover_game_start(self, deadline):
        """启动期确认窗口持续消失后，在原虚拟屏补一次启动。"""
        with self._lock:
            startup = self._startup
            if (startup is None
                    or (not startup.saw_task and not getattr(startup, "pending_initial_exit", False))
                    or self._game_display_id is not None):
                return
            remaining = deadline - time.monotonic()
            if remaining < 1:
                return
            response, _ = self._call("status", timeout=min(4, remaining))
            watchdog = response["watchdog"]
            if watchdog.get("task") is not None or not watchdog.get("interactive") or watchdog.get("keyguard_locked"):
                startup.missing_since_ms = None
                if watchdog.get("task") is not None and hasattr(startup, "pending_initial_exit"):
                    startup.pending_initial_exit = False
                return
            if getattr(startup, "pending_initial_exit", False):
                current_pid = watchdog.get("pid")
                if isinstance(current_pid, int) and current_pid > 0 and current_pid != startup.initial_pid:
                    startup.missing_since_ms = None
                    startup.pending_initial_exit = False
                    return
            checked = watchdog.get("task_checked_ms")
            if type(checked) is not int or checked <= 0:
                return
            if startup.missing_since_ms is None:
                startup.missing_since_ms = checked
            if checked - startup.missing_since_ms < _STARTUP_TASK_MISSING_MS:
                return
            if startup.relaunched:
                raise AdbError("game_exited", tr("重新启动后，Android 游戏窗口再次消失"))
            remaining = deadline - time.monotonic()
            if remaining < 1:
                return
            result, _ = self._call(
                "launch_if_missing", timeout=min(4, remaining), timeout_ms=int(min(3.0, remaining) * 1000),
                display_id=self._display_id, component=self.game_client.component, wait=False,
            )
            startup.missing_since_ms = None
            if result["launched"]:
                startup.relaunched = True
                startup.saw_task = False
                if hasattr(startup, "saw_target_task"):
                    startup.saw_target_task = False
                if hasattr(startup, "pending_initial_exit"):
                    startup.pending_initial_exit = False
                self._min_seq = max(self._min_seq, result["seq"] + 1)
                self.log_warning("Android 游戏窗口已消失，已在原虚拟屏重新启动星铁")

    def finish_game_startup(self):
        with self._lock:
            self._startup = None

    def service_features(self):
        """设备端服务 hello 里声明的功能。未连接时为空。"""
        with self._lock:
            return tuple(self._service.client.hello.get("features", ())) if self._service is not None else ()

    def is_cloud_streaming(self, deadline):
        """队列结束后按新任务状态确认串流页，加载游戏另用启动时间预算。"""
        with self._lock:
            if not self.game_client.cloud or self._service is None:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            response, _ = self._call("status", timeout=min(4, remaining))
            pause_ctl.check_stop()
            task = response["watchdog"].get("task") or {}
            component = f"{self.game_client.package}/{self.game_client.main_activities[-1]}"
            return (time.monotonic() < deadline and task.get("display_id") == self._display_id
                    and task.get("visible") is True and task.get("top_activity") == component)

    def is_game_running(self) -> bool:
        with self._lock:
            if self._failure:
                raise self._failure
            if self._service is None:
                return False
            try:
                return self._service.is_game_running(self.game_client.package)
            except AdbError as error:
                self._failure = error
                raise

    def switch_to_game(self) -> bool:
        # 实体机上切换桌面焦点会干扰用户。虚拟屏的任务归属由看门狗保证。
        return self.is_game_running()

    def stop_game(self, *, graceful=True, keep_session=False) -> bool:
        """关闭游戏 App 并结束设备端会话。云·星穹铁道先在串流页正常退出，再强行停止兜底。

        keep_session 用于 Android 上由 Shizuku 托管的虚拟屏会话：只停游戏进程，
        保留传输与 display，让后续 start_game_process() 直接重启游戏而不查找桌面 adb。
        """
        with self._lock:
            try:
                if self._service is not None:
                    client = self.game_client
                    if graceful and client.cloud:
                        from module.game.adb_cloud import leave_cloud_game
                        leave_cloud_game(self)
                    self._service.request("stop_app", package=client.package, timeout=3)
                return True
            finally:
                if keep_session:
                    self._watching = False
                    self._startup = None
                else:
                    self.close()

    def cloud_session_active(self) -> bool:
        """当前会话连着云·星穹铁道。"""
        with self._lock:
            return self._service is not None and self._game_client is not None and self._game_client.cloud

    def finish_run(self, *, graceful=True) -> bool:
        """一轮任务结束时调用。官服只结束设备端会话、保留游戏；云·星穹铁道一定关闭，避免继续占用云游戏。"""
        with self._lock:
            if not self.cloud_session_active():
                self.close()
                return True
            try:
                return self.stop_game(graceful=graceful)
            except Exception as error:
                self.log_warning(f"关闭云·星穹铁道 App 失败：{error}")
                return False

    def report_cloud_state(self, state, progress=None):
        """云 App 进入大厅、排队或进入游戏时调用，安卓 App 首页据此显示排队进度。"""
        if self._on_event is not None:
            self._on_event({"event": "cloud_state", "state": state, "progress": progress})

    def report_startup_input_unresponsive(self, taps, elapsed_seconds):
        """启动阶段连续点按标题仍无响应时通知安卓 App 提前提示用户排查。"""
        if self._on_event is not None:
            self._on_event({
                "event": "startup_input_unresponsive",
                "taps": int(taps),
                "elapsed_seconds": round(float(elapsed_seconds), 1),
            })

    def report_startup_display_degraded(self, details=None):
        """启动阶段检测到标题文字可见但画面缩放/模糊导致 1:1 模板失配时通知安卓 App 提前提醒。"""
        if self._on_event is not None:
            self._on_event({
                "event": "startup_display_degraded",
                "details": dict(details) if isinstance(details, dict) else {},
            })

    def run_script(self) -> bool:
        self.script_path = self.cfg.script_path
        return super().run_script()

    def close(self):
        with self._lock:
            try:
                if self._service is not None:
                    self._service.close()
            finally:
                self._service = None
                self._environment = None
                self._reset_display()

    def get_resolution(self):
        return RESOLUTION

    def get_window_handle(self) -> int:
        return 0

    def get_input_handler(self):
        from module.automation.adb_input import AdbInput
        with self._lock:
            if self._input is None:
                self._input = AdbInput(self)
            return self._input

    def copy(self, text: str):
        return self.send_input("clipboard", text=text)

    def _display_available(self):
        # 切号时登录记录框、账号列表本身就在 SDK 窗口里，由切号状态机读图点按，不算不可用。
        sdk_window = self._sdk_window and not getattr(self, "account_switching", False)
        return not (sdk_window or self._moving or (
            self._watching and self._game_display_id != self._display_id
        ))

    def _ensure_awake(self, deadline, reason):
        """任务进行中检测到息屏时请求设备端唤醒，仅在服务端声明 auto_wake 时启用。"""
        if self._display_id is None or "auto_wake" not in self.service_features():
            return False
        if self._wake_tripped:
            raise AdbError("device_asleep", tr("设备反复熄屏，自动唤醒已熔断，请点亮屏幕并检查息屏设置后重试"))
        now = time.monotonic()
        budget = 4.5 if deadline is None else min(4.5, deadline - now)
        if budget <= 0:
            raise AdbError("device_asleep", tr("设备已息屏，自动唤醒超出操作时限"))
        pause_ctl.check_stop()
        timeout_ms = max(500, min(4000, int(budget * 1000)))
        rpc_timeout = max(1.0, timeout_ms / 1000 + 0.5)
        try:
            response, _ = self._call("wake", timeout=rpc_timeout, timeout_ms=timeout_ms, reason=reason)
        except AdbError as error:
            if error.code in {"device_asleep", "timeout"}:
                raise AdbError("device_asleep", tr("设备已息屏且自动唤醒失败，请点亮屏幕后重试")) from error
            raise
        pause_ctl.check_stop()
        self._poll_events(force=True)
        if response.get("tripped"):
            self._wake_tripped = True
        interactive = bool(response.get("interactive"))
        keyguard_locked = bool(response.get("keyguard_locked"))
        self._interactive = interactive
        self._keyguard_locked = keyguard_locked
        if not interactive:
            raise AdbError("device_asleep", tr("设备已息屏且自动唤醒失败，请点亮屏幕后重试"))
        self._min_seq = max(self._min_seq, response.get("frame_seq", 0) + 1, self._frame_seq + 1)
        sdk = getattr(self._environment, "sdk", 33) if self._environment is not None else 33
        if keyguard_locked and (self._display_id == 0 or sdk < 33):
            raise AdbError("keyguard_locked", tr("设备已点亮但仍处于锁屏界面，请解锁后重试"))
        return True

    def _emulator_game_has_focus(self) -> bool:
        status, _ = self._call("status")
        task = status["watchdog"].get("task") or {}
        if (task.get("display_id") != 0 or task.get("visible") is not True
                or not self.game_client.is_main_component(task.get("top_activity"))):
            return False
        # 可见的游戏任务仍可能被其他窗口抢走焦点，触摸前检查 display 0 的实际窗口。
        try:
            return self.game_client.is_main_component(self._service.adb.focused_window(0))
        except AdbError as error:
            self._failure = error
            raise

    def send_input(self, command, *, timeout=4, **params):
        from module.automation.input_base import begin_input_dispatch, input_deadline

        def rejected(reason, *, delivered=None):
            self.log_debug(
                f"ADB 输入未发送或未送达：command={command} reason={reason} action={params.get('action')} "
                f"display_id={self._display_id} game_display_id={self._game_display_id} "
                f"sdk_window={self._sdk_window} moving={self._moving} interactive={self._interactive} "
                f"delivered={delivered}"
            )
            return False

        with self._lock:
            action = params.get("action")
            # 切号状态机需要点 SDK 窗口里的确认弹窗和登录记录，只有这一轮切号放开设备端检查。
            if getattr(self, "account_switching", False) and command in ("tap", "touch", "swipe"):
                params.setdefault("allow_sdk_window", True)
            if action in ("up", "move") and not self._pointer_down:
                return rejected("pointer_not_down")
            if action != "up":
                if self._failure:
                    raise self._failure
                if self._display_id is None:
                    raise AdbError("no_display", tr("ADB 尚未准备游戏画面，请先启动游戏"))
                self._poll_events()
                if self._interactive is False and "auto_wake" in self.service_features():
                    now = time.monotonic()
                    deadline = min(v for v in (input_deadline.get(), now + 4.5) if v is not None)
                    self._ensure_awake(deadline, reason=f"send_input:{command}")
                    # 经历过息屏唤醒，绝不复用息屏前的旧坐标继续点击。
                    return rejected("woke_refresh_required")
                if not self._display_available():
                    return rejected("display_unavailable")
                if self._display_id == 0 and not (self._landscape and self._emulator_game_has_focus()):
                    return rejected("game_not_focused")
            if command == "tap":
                params["duration_ms"] = self._tap_ms
                timeout += self._tap_ms / 1000
            try:
                if action == "up":
                    # SDK 迁移或手动登录期间也要允许结束已经按下的触点。
                    response, _ = self._service.request(command, display_id=self._display_id, **params)
                else:
                    pause_ctl.check_stop()
                    if not begin_input_dispatch(time.monotonic()):
                        return rejected("budget_expired")
                    response, _ = self._call(command, timeout=timeout, display_id=self._display_id, **params)
            except AdbError as error:
                if error.code in _TEMPORARY_INPUT_ERRORS:
                    return rejected(error.code)
                if error.code == "device_asleep" and action != "up" and "auto_wake" in self.service_features():
                    self._interactive = False
                    now = time.monotonic()
                    deadline = min(v for v in (input_deadline.get(), now + 4.5) if v is not None)
                    self._ensure_awake(deadline, reason=f"send_input_race:{command}")
                    # 唤醒成功也返回 False，强制上层重新截屏再定位点击。
                    return rejected("device_asleep_refresh_required")
                if error.code == "inject_denied":
                    raise AdbError(error.code, tr("Android 拒绝触摸注入，请检查开发者选项中的「USB 调试（安全设置）」「禁止权限监控」等模拟点击相关开关是否开启")) from error
                raise
            finally:
                if action == "up":
                    self._pointer_down = False
            if not response.get("delivered"):
                return rejected("not_delivered", delivered=response.get("delivered"))
            if action == "down":
                self._pointer_down = True
            if self._display_id != 0:
                self._input_ns = response["input_ns"]
                self._min_seq = max(self._min_seq, self._frame_seq + 1)
            return True

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True, fresh=False, health_deadline=None,
                      capture_deadline=None) -> FrameCapture:
        """截图等待暂时无帧时返回 False，断线和登录中断立即抛出 AdbError。"""
        with self._lock:
            if self._failure:
                raise self._failure
            if self._display_id is None:
                raise AdbError("no_display", tr("ADB 尚未准备游戏画面，请先启动游戏"))
            self._poll_events()
            if self._interactive is False and "auto_wake" in self.service_features():
                from module.automation.input_base import input_deadline
                now = time.monotonic()
                deadline = min(v for v in (capture_deadline, health_deadline, input_deadline.get(), now + 4.5)
                               if v is not None)
                self._ensure_awake(deadline, reason="capture_frame")
            if (self._sdk_window and self._display_id and self._game_display_id == self._display_id
                    and "sdk_exit_recovery" in self.service_features()):
                from module.automation.input_base import input_deadline
                from module.game.adb_sdk import SdkExitRecovery
                if self._sdk_recovery is None:
                    self._sdk_recovery = SdkExitRecovery()
                deadline = min(value for value in (capture_deadline, health_deadline, input_deadline.get(),
                                                   time.monotonic() + 15) if value is not None)
                # 切号期间异常 SDK 窗口（如 B 服隐私政策提示）仍由原恢复逻辑处理，
                # 只把登录记录/标题进入弹窗留给切号状态机点按。
                self._sdk_recovery.recover(
                    self, deadline, startup=health_deadline is not None,
                    skip_switch_windows=bool(getattr(self, "account_switching", False)),
                )
            pixels = _pixel_crop(crop)
            if not self._display_available():
                result = False
            elif self._display_id == 0:
                result = self._capture_emulator(pixels)
            else:
                result = self._capture_virtual(pixels, fresh)
            self._poll_events()
            frame = False
            if result and self._display_available() and (self._interactive or "auto_wake" not in self.service_features()):
                seq, image = result
                if seq >= self._min_seq:
                    if seq > self._frame_seq:
                        self._frame_seq = seq
                        self._frame_times.append(time.monotonic())
                    frame = image, pixels, 1
                    if self._sdk_recovery is not None:
                        self._sdk_recovery.confirm_frame(self)
            features = self._service.client.hello.get("features", ())
            if self._display_id and self._watching and (health_deadline is not None or "display_focus_recovery" in features):
                from module.automation.input_base import input_deadline
                from module.game.adb_frame_health import VirtualFrameHealth
                if self._frame_health is None:
                    self._frame_health = VirtualFrameHealth()
                now = time.monotonic()
                deadline = min(value for value in (health_deadline, input_deadline.get(), now + 15) if value is not None)
                full_frame = frame if pixels == (0, 0, *RESOLUTION) else False
                focus_epoch = self._focus_recovery_epoch
                self._frame_health.check(self, full_frame, now, deadline, startup=health_deadline is not None)
                after_health = time.monotonic()
                if (not frame or self._frame_seq < self._min_seq or not self._display_available()
                        or (not self._interactive and "auto_wake" in self.service_features())
                        or (health_deadline is not None and after_health >= health_deadline)):
                    return False
                if self._focus_recovery_epoch == focus_epoch and after_health - now >= 15:
                    self._stale_frame_discard_epoch += 1
                    return False
            return frame

    def capture_error_frame(self, timeout=2.0) -> FrameCapture:
        """限时读取报错现场整帧，不唤醒设备、不恢复界面，也不发送输入。"""
        deadline = time.monotonic() + max(0.0, timeout)
        if not self._lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return False
        try:
            if (self._service is None or self._display_id is None or time.monotonic() >= deadline
                    or (self._failure is not None
                        and self._failure.code in {"disconnected", "invalid_response", "adb_server_restarted"})):
                return False
            pixels = (0, 0, *RESOLUTION)
            if self._display_id == 0:
                command = ("exec-out", "screencap", "-p")
                if self._emulator_physical_display_id is not None:
                    command += ("-d", self._emulator_physical_display_id)
                data = self._service.adb.run(*command, binary=True, timeout=max(0.0, deadline - time.monotonic()))
                image = self._decode_emulator_png(data, pixels)
                result = (self._frame_seq, image) if image is not None else False
            elif self._failure is not None:
                # 业务错误（如 manual_action_required / game_exited）发生时传输连接仍健康，
                # 绕过业务门禁并允许读取当前静止帧，避免永远回退到十几秒前的旧缓存帧。
                result = self._capture_virtual(
                    pixels, fresh=False, deadline=deadline, min_seq=0,
                    after_input=False, bypass_failure=True, allow_stale=True,
                )
            else:
                result = self._capture_virtual(pixels, fresh=True, deadline=deadline)
            if not result or time.monotonic() >= deadline:
                return False
            return result[1], pixels, 1
        finally:
            self._lock.release()

    def _capture_virtual(
        self,
        pixels,
        fresh,
        *,
        deadline=None,
        min_seq=0,
        after_input=True,
        bypass_failure=False,
        allow_stale=False,
    ):
        min_seq = max(min_seq, self._min_seq if after_input else 0,
                      self._frame_seq + 1 if fresh else (0 if allow_stale else self._frame_seq))
        params = {} if self._input_ns is None or not after_input else {"after_ns": self._input_ns}
        if allow_stale:
            params["allow_stale"] = True
        timeout_ms = 1000
        rpc_timeout = 4.0
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            rpc_timeout = min(4.0, remaining)
            params["timeout"] = rpc_timeout
            timeout_ms = max(1, int(min(1.0, remaining) * 1000))
        started = time.monotonic()
        try:
            if bypass_failure:
                if self._service is None:
                    return False
                header, payload = self._service.request(
                    "frame", min_seq=min_seq, timeout_ms=timeout_ms,
                    crop=list(pixels), encoding="rgb", **params,
                )
            else:
                header, payload = self._call(
                    "frame", min_seq=min_seq, timeout_ms=timeout_ms,
                    crop=list(pixels), encoding="rgb", **params,
                )
        except AdbError as error:
            if error.code == "timeout":
                return False
            if bypass_failure:
                return False
            raise
        seq = header.get("seq")
        stale = header.get("stale", False)
        if (type(seq) is not int or type(stale) is not bool or header.get("display_id") != self._display_id
                or header.get("crop") != list(pixels) or header.get("encoding") != "rgb"
                or len(payload) != pixels[2] * pixels[3] * 3):
            if bypass_failure:
                return False
            raise AdbError("invalid_response", tr("ADB 设备端服务返回了无效的帧"))
        if seq < min_seq or (stale and not allow_stale):
            if bypass_failure:
                return False
            raise AdbError("invalid_response", tr("ADB 设备端服务返回了无效的帧"), frame_only=True)
        if after_input and self._input_ns is not None:
            comparable = header.get("timestamp_comparable")
            image_ns = header.get("image_ns")
            if type(comparable) is not bool or type(image_ns) is not int:
                raise AdbError("invalid_response", tr("ADB 设备端服务返回了无效的帧"))
            if not comparable or image_ns <= self._input_ns:
                raise AdbError("invalid_response", tr("ADB 设备端服务返回了输入前的帧"), frame_only=True)
        now = time.monotonic()
        elapsed = now - started
        if elapsed > rpc_timeout:
            # 进程经历过冻结或长时停顿才读回已缓冲的旧帧，放弃本帧由下次循环重新核对状态并取新图。
            self._stale_frame_discard_epoch += 1
            self.log_warning(f"ADB 虚拟屏取帧耗时异常（{elapsed:.1f}s > {rpc_timeout:.1f}s），已丢弃可能过期的画面")
            return False
        if deadline is not None and now >= deadline:
            return False
        return seq, Image.frombytes("RGB", pixels[2:], bytes(payload))

    def _capture_emulator(self, pixels):
        # S1 的 ImageReader 只接虚拟屏。screencap 在输入应答之后才启动，
        # 本地序号只统计成功的采样。是否切换界面仍由调用方检查画面。
        for attempt in range(2):
            pause_ctl.check_stop()
            try:
                data = self._read_emulator_png(refresh_display=attempt > 0)
                pause_ctl.check_stop()
                image = self._decode_emulator_png(data, pixels)
            except AdbError as error:
                self._landscape = False
                pause_ctl.check_stop()
                if attempt or error.code not in {"adb_failed", "invalid_response"}:
                    if error.code != "invalid_response":
                        self._failure = error
                    raise
            else:
                self._landscape = image is not None
                return (self._frame_seq + 1, image) if image is not None else False

            self._poll_events(force=True)
            if not self._display_available():
                return False

    def _read_emulator_png(self, *, refresh_display):
        adb = self._service.adb
        command = ("exec-out", "screencap", "-p")
        display_id = self._emulator_physical_display_id
        if display_id is None:
            data = adb.run(*command, binary=True)
            # exec-out 会把设备端警告混进 PNG。多屏时默认捕获的画面也可能来自其他屏。
            if data.startswith(_PNG_SIGNATURE) or _MULTI_DISPLAY_WARNING not in data[:512]:
                return data

        if display_id is None or refresh_display:
            pause_ctl.check_stop()
            display_id = adb.primary_physical_display_id()
            if display_id is None:
                raise AdbError("invalid_response", tr("检测到多个显示器，无法确定模拟器 display 0 对应的 SurfaceFlinger ID"))
            self._emulator_physical_display_id = display_id

        pause_ctl.check_stop()
        return adb.run(*command, "-d", display_id, binary=True)

    @staticmethod
    def _decode_emulator_png(data, pixels):
        if not data:
            raise AdbError("invalid_response", tr("模拟器 display 0 的截图输出为空"), frame_only=True)
        if not data.startswith(_PNG_SIGNATURE):
            raise AdbError("invalid_response", tr("模拟器 display 0 的截图输出不符合 PNG 格式（{size} 字节）").format(
                size=len(data),
            ), frame_only=True)
        try:
            with Image.open(BytesIO(data)) as image:
                if image.size != RESOLUTION:
                    return None
                x, y, w, h = pixels
                return image.crop((x, y, x + w, y + h)).convert("RGB")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise AdbError("invalid_response", tr("无法解码模拟器 display 0 的截图"), frame_only=True) from error
