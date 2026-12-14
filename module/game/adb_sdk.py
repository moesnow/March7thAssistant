"""SDK 窗口内容分级与退出确认恢复；诊断帧不交给普通任务识别，也不放开普通输入。"""
import time

import numpy as np

from module.automation.input_base import begin_input_dispatch, input_deadline, observe_input_dispatch
from module.game.adb_transport import AdbError, RESOLUTION
from module.localization import tr
from utils.pause import pause_ctl

_SDK_CROP = (256, 144, 1024, 576)
_SDK_EXIT_TIMEOUT_SECONDS = 15.0
_SDK_LOGIN_FAIL_SECONDS = 5.0
_SDK_UNKNOWN_STATIC_TIMEOUT = 30.0
_SDK_LOADING_TIMEOUT_SECONDS = 55.0

_SDK_LOGIN_KEYWORDS = (
    "账号密码", "帳號密碼", "手机号登录", "手機號登入", "手机登录", "短信验证码", "簡訊驗證碼",
    "获取验证码", "獲取驗證碼", "输入密码", "輸入密碼", "输入手机号", "輸入手機號",
    "忘记密码", "忘記密碼", "实名认证", "實名認證", "扫码登录", "掃碼登入",
    "二维码登录", "二維碼登入", "密码登录", "密碼登入", "验证码登录", "驗證碼登入",
    "安全验证", "安全驗證", "米哈游通行证", "米哈遊通行證", "账号登录", "帳號登入",
    "hoyoverse", "verificationcode", "enterpassword", "phonenumber", "forgotpassword",
)
_SDK_LOADING_KEYWORDS = (
    "自动登录", "自動登入", "正在登录", "正在登入", "登录中", "登入中",
    "加载中", "載入中", "连接中", "連線中", "正在连接", "正在連線",
    "loading", "signingin", "loggingin", "autologin",
)


def _read_sdk_lines(image):
    from module.ocr import ocr

    lines = ocr.recognize_multi_lines(np.asarray(image.crop(_SDK_CROP))) or ()
    return lines if isinstance(lines, (list, tuple)) else ()


def _exit_cancel_point_from_lines(lines):
    left, top, _, _ = _SDK_CROP
    texts = {}
    for item in lines:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        box, rec = item[0], item[1]
        if not isinstance(rec, (list, tuple)) or len(rec) < 2:
            continue
        text, confidence = rec[0], rec[1]
        try:
            if float(confidence) < 0.65:
                continue
        except (TypeError, ValueError):
            continue
        name = "".join(str(text).split()).strip("？?！!。")
        x = left + (box[0][0] + box[2][0]) / 2
        y = top + (box[0][1] + box[2][1]) / 2
        texts.setdefault(name, []).append((x, y))
    titles = [point for name in ("确认退出游戏", "是否退出游戏", "是否确认退出游戏")
              for point in texts.get(name, ())]
    # 标题、左右按钮必须属于同一面板；不把登录、授权或退出账号中的“取消”当成目标。
    for tx, ty in titles:
        for cx, cy in texts.get("取消", ()):
            for px, py in texts.get("确定", []) + texts.get("确认", []):
                if (cx < tx < px and 40 <= px - cx <= 400 and abs(cy - py) <= 24
                        and 15 <= cy - ty <= 150):
                    return round(cx), round(cy)
    return None


def exit_cancel_point(image):
    return _exit_cancel_point_from_lines(_read_sdk_lines(image))


def classify_sdk_lines(lines):
    """对虚拟屏 SDK 窗口内容做脱敏分级，返回 login_form / auto_loading / unknown。"""
    normalized_parts = []
    for item in lines or ():
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        rec = item[1]
        if not isinstance(rec, (list, tuple)) or len(rec) < 2:
            continue
        text, confidence = rec[0], rec[1]
        try:
            if float(confidence) < 0.60:
                continue
        except (TypeError, ValueError):
            continue
        token = "".join(str(text).split()).lower()
        if token:
            normalized_parts.append(token)
    if not normalized_parts:
        return "unknown"
    joined = "".join(normalized_parts)
    if any(word in joined for word in _SDK_LOADING_KEYWORDS) and not any(
        word in joined for word in ("验证码", "驗證碼", "输入密码", "輸入密碼", "实名认证", "實名認證", "安全验证", "安全驗證")
    ):
        return "auto_loading"
    if any(word in joined for word in _SDK_LOGIN_KEYWORDS):
        return "login_form"
    return "unknown"


def _frame_digest(image):
    try:
        return np.asarray(image.crop(_SDK_CROP).convert("L").resize((32, 18)), dtype=np.int16)
    except Exception:
        return None


class SdkExitRecovery:
    """虚拟屏 SDK 窗口分级检测与退出确认恢复（保留 SdkExitRecovery 名称兼容既有调用）。"""

    def __init__(self):
        self.window = None
        self.window_started_at = 0.0
        self.deadline = 0.0
        self.next_probe = 0.0
        self.attempts = 0
        self.last_seq = -1
        self.recognized = False
        self.pending = False
        self.login_hits = 0
        self.classification = None
        self.last_digest = None
        self.last_change_at = 0.0

    def recover(self, controller, deadline):
        window = controller._sdk_window_event
        if window is None:
            return
        key = window.get("event_seq")
        now = time.monotonic()
        if key != self.window:
            self.window = key
            self.window_started_at = now
            self.deadline = now + _SDK_EXIT_TIMEOUT_SECONDS
            self.next_probe, self.attempts, self.last_seq = 0.0, 0, -1
            self.recognized, self.pending = False, False
            self.login_hits, self.classification = 0, None
            self.last_digest, self.last_change_at = None, now
        caller_deadline = min(deadline, input_deadline.get() or float("inf"))
        exit_deadline = min(caller_deadline, self.deadline)
        while controller._sdk_window and time.monotonic() < (exit_deadline if self.recognized else caller_deadline):
            pause_ctl.checkpoint()
            active_deadline = exit_deadline if self.recognized else caller_deadline
            controller._poll_events(force=True, timeout=min(2, max(0.01, active_deadline - time.monotonic())))
            if not controller._sdk_window or controller._sdk_window_event.get("event_seq") != key:
                return
            if time.monotonic() < self.next_probe or self.attempts >= 3:
                time.sleep(min(0.25, max(0, active_deadline - time.monotonic())))
                continue
            self.next_probe = time.monotonic() + 1
            try:
                status, _ = controller._call("status", timeout=min(2, max(0.01, active_deadline - time.monotonic())))
                received_at = time.monotonic()
                dog = status.get("watchdog") or {}
                task = dog.get("task") or {}
                activity, since = dog.get("sdk_window"), dog.get("sdk_window_since_ms")
                device_ms = status.get("device_ms")
                if (not activity or type(since) is not int or type(device_ms) is not int
                        or task.get("display_id") != controller.display_id or task.get("visible") is not True
                        or task.get("top_activity") != activity or dog.get("pid", -1) <= 0):
                    return
                # SDK 静止时可以没有新 buffer；每次重取当前画面，原窗口由设备端再次复核。
                minimum = max(self.last_seq, window.get("frame_seq", 0))
                captured = controller._capture_virtual((0, 0, *RESOLUTION), False, deadline=active_deadline,
                                                        min_seq=minimum, after_input=False)
                if not captured:
                    return
                seq, image = captured
                self.last_seq = seq
                lines = _read_sdk_lines(image)
                pause_ctl.checkpoint()
                point = _exit_cancel_point_from_lines(lines)
                if point is None:
                    now = time.monotonic()
                    digest = _frame_digest(image)
                    if digest is not None:
                        if self.last_digest is None or float(np.abs(digest - self.last_digest).mean()) >= 3.0:
                            self.last_change_at = now
                        self.last_digest = digest
                    kind = classify_sdk_lines(lines)
                    elapsed = now - self.window_started_at
                    if kind == "login_form":
                        self.login_hits += 1
                        if self.classification != "login_form":
                            self.classification = "login_form"
                            controller.log_info("SDK 窗口分类=login_form（检测到登录或安全验证页面），不发送自动点击")
                        if self.login_hits >= 2 and elapsed >= _SDK_LOGIN_FAIL_SECONDS:
                            raise AdbError(
                                "manual_action_required",
                                tr("检测到游戏弹出登录或安全验证页面，需要手动处理，请在设备屏幕上完成登录后重试"),
                                manual_action="login",
                            )
                    elif kind == "auto_loading":
                        self.login_hits = 0
                        if self.classification != "auto_loading":
                            self.classification = "auto_loading"
                            controller.log_info("SDK 窗口分类=auto_loading（自动登录或加载中），继续等待完成")
                        if elapsed >= _SDK_LOADING_TIMEOUT_SECONDS:
                            raise AdbError(
                                "manual_action_required",
                                tr("游戏自动登录界面长时间未完成，请在设备屏幕上检查登录状态后重试"),
                            )
                    else:
                        self.login_hits = 0
                        static_seconds = now - self.last_change_at
                        if static_seconds >= _SDK_UNKNOWN_STATIC_TIMEOUT or elapsed >= _SDK_LOADING_TIMEOUT_SECONDS:
                            self.classification = "unknown_static"
                            controller.log_warning(
                                f"SDK 窗口分类=unknown_static（静止约 {static_seconds:.1f}s / 持续 {elapsed:.1f}s），中止等待"
                            )
                            raise AdbError(
                                "manual_action_required",
                                tr("游戏弹出未自动关闭的登录或系统窗口，请在设备屏幕上处理后重试"),
                            )
                    return  # 允许短暂漏读或自动登录过渡；下一次取帧沿用同一轮次数和时限。
                self.recognized = True
                self.classification = "exit_dialog"
                controller._poll_events(force=True, timeout=min(2, max(0.01, exit_deadline - time.monotonic())))
                pause_ctl.checkpoint()
                if not controller._sdk_window or controller._sdk_window_event.get("event_seq") != key:
                    return
                if time.monotonic() >= exit_deadline:
                    break
                self.attempts += 1
                # 设备端在输入锁内复核原 Activity、任务、弹窗轮次和同一截止时间。
                with observe_input_dispatch(lambda _: None, deadline=exit_deadline):
                    pause_ctl.checkpoint()
                    if not begin_input_dispatch(time.monotonic()):
                        break
                    self.pending = True
                    response, _ = controller._call(
                        "cancel_sdk_exit",
                        timeout=min(4, max(0.01, exit_deadline - time.monotonic())),
                        display_id=controller.display_id,
                        task_id=task["task_id"],
                        activity=activity,
                        sdk_window_since_ms=since,
                        frame_seq=seq,
                        attempt_id=self.attempts,
                        x=point[0],
                        y=point[1],
                        deadline_ms=device_ms + int(max(0, exit_deadline - received_at) * 1000),
                    )
                report = response.get("recovery") or {}
                if report.get("attempted"):
                    controller._input_ns = response["input_ns"]
                    controller._min_seq = max(controller._min_seq, seq + 1)
                    controller.log_info(f"检测到游戏退出确认，已尝试取消（{self.attempts}/3）")
                else:
                    controller.log_debug(f"游戏退出确认暂不取消：{report.get('status')}")
            except AdbError as error:
                if (controller._failure is not None
                        or error.code not in ("timeout", "frame_timeout", "frame_clock_unavailable")):
                    raise
                controller.log_debug(f"游戏退出确认画面暂不可用：{error}")
            except RunStopRequested:
                raise
            except Exception as error:
                controller.log_debug(f"游戏退出确认暂未识别：{error}")
            finally:
                # 回执迟到或缺失时也先等待；重新 OCR 确认弹窗仍在后才允许补点。
                self.next_probe = time.monotonic() + (1.0 if self.recognized else 1.5)
        pause_ctl.checkpoint()
        if controller._sdk_window and self.recognized and time.monotonic() >= exit_deadline:
            raise AdbError("manual_action_required", "游戏退出确认未能自动取消，任务已中断，请取消退出后重新运行",
                           manual_action="exit_dialog")

    def confirm_frame(self, controller):
        if self.pending:
            self.pending = False
            controller.log_info("游戏退出确认已关闭，游戏画面恢复，继续运行")


SdkWindowInspector = SdkExitRecovery
