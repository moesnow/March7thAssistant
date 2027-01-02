"""SDK 窗口内容分级与退出确认/启动弹窗恢复；诊断帧不交给普通任务识别，也不放开普通输入。"""
import re
import time

import numpy as np

from module.automation.input_base import begin_input_dispatch, input_deadline, observe_input_dispatch
from module.game.adb_transport import AdbError, RESOLUTION
from module.localization import tr
from utils.pause import RunStopRequested, pause_ctl

# 居中覆盖 720p 下常见的游戏退出确认窗与 B 服隐私政策窗（实测 280..999 × 120..599），
# 同时避开左上适龄提示、右上/左下 UID 与版本号区域。
_SDK_CROP = (240, 108, 1040, 612)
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
# B 服 SDK 启动隐私政策提示（如 WikiGameTipActivity）：容忍 OCR 将 bilibili / 哔哩哔哩 误识为 blibli / 哗哩哗哩。
_BILIBILI_BRAND_RE = re.compile(r"b[il1]{3,}b[il1]*|bili|[哔哗嗶嘩]哩[哔哗嗶嘩]哩", re.I)
_BILIBILI_PRIVACY_EXCLUSIONS = _SDK_LOGIN_KEYWORDS + (
    "注销", "註銷", "退出", "切换账号", "切換帳號", "支付", "充值", "购买", "購買", "删除", "刪除",
)
_BILIBILI_PRIVACY_REJECT_LABELS = frozenset({"拒绝", "拒絕", "不同意"})
_BILIBILI_PRIVACY_AGREE_LABELS = frozenset({"同意", "同意并继续", "同意並繼續"})
# 米哈游 SDK 标题登录选择弹窗（当前账号 +「进入游戏」+「登录其他账号」）。
_SDK_TITLE_ENTER_LABELS = frozenset({"进入游戏", "進入遊戲"})
_SDK_TITLE_SWITCH_LABELS = frozenset({"登录其他账号", "登錄其他帳號", "登录其他帐号", "登錄其他帳號"})
# B 服启动期「登录记录」弹窗（当前登录记录 +「登录」+「切换其他账号」）。
_BILIBILI_RECORD_TITLES = frozenset({"登录记录", "登入記錄"})
_BILIBILI_RECORD_SWITCH_LABELS = frozenset({
    "切换其他账号", "切換其他帳號", "切换其他帐号", "切換其他帳號",
})
_BILIBILI_RECORD_LOGIN_LABELS = frozenset({"登录", "登入"})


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


def _bilibili_privacy_agree_point_from_lines(lines, crop=_SDK_CROP):
    """识别 B 服启动期「bilibili游戏隐私政策提示」弹窗并返回「同意」按钮中心坐标。"""
    left, top, _, _ = crop
    parsed = []
    for item in lines or ():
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
        normalized = "".join(str(text).split())
        if not normalized:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        cx = left + (min(xs) + max(xs)) / 2
        cy = top + (min(ys) + max(ys)) / 2
        parsed.append((normalized, normalized.lower(), cx, cy))
    if not parsed:
        return None
    joined = "\n".join(row[0] for row in parsed)
    joined_lower = joined.lower()
    if any(word in joined_lower for word in _BILIBILI_PRIVACY_EXCLUSIONS):
        return None
    if not _BILIBILI_BRAND_RE.search(joined):
        return None
    if not any(word in joined for word in ("隐私政策", "隱私政策")):
        return None
    if not any(word in joined for word in (
        "用户协议", "用戶協議", "使用协议", "使用協議", "个人信息", "個人資訊", "隐私政策提示", "隱私政策提示",
    )):
        return None

    # 优先取明确的标题行，标题偶发漏读时回退到上半区最顶部的隐私政策正文行。
    explicit_titles = [
        (cx, cy) for norm, _, cx, cy in parsed
        if cy <= 320 and abs(cx - 640) <= 120
        and any(word in norm for word in ("隐私政策提示", "隱私政策提示"))
    ]
    if explicit_titles:
        titles = sorted(explicit_titles, key=lambda pt: pt[1])
    else:
        fallback_titles = [
            (cx, cy) for norm, _, cx, cy in parsed
            if cy <= 320 and abs(cx - 640) <= 120
            and any(word in norm for word in ("隐私政策", "隱私政策"))
        ]
        titles = sorted(fallback_titles, key=lambda pt: pt[1])[:1]
    if not titles:
        return None

    rejects = []
    agrees = []
    for norm, _, cx, cy in parsed:
        label = norm.strip("？?！!。")
        if label in _BILIBILI_PRIVACY_REJECT_LABELS:
            rejects.append((cx, cy))
        elif label in _BILIBILI_PRIVACY_AGREE_LABELS:
            agrees.append((cx, cy))
    # 标题居中位于上方，左右分别为「拒绝」「同意」且水平对齐，避免误点普通文本或单按钮弹窗。
    for tx, ty in titles:
        for rx, ry in rejects:
            for ax, ay in agrees:
                if (rx < tx < ax and 80 <= ax - rx <= 420 and abs(ay - ry) <= 24
                        and abs((rx + ax) / 2 - tx) <= 80
                        and 120 <= ay - ty <= 480 and 360 <= ay <= 620):
                    return round(ax), round(ay)
    return None


def bilibili_privacy_agree_point(image):
    return _bilibili_privacy_agree_point_from_lines(_read_sdk_lines(image))


def _parsed_sdk_lines(lines, crop=_SDK_CROP):
    """把 SDK 窗口 OCR 行换算成虚拟屏坐标，过滤低置信度结果。"""
    left, top, _, _ = crop
    parsed = []
    for item in lines or ():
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
        normalized = "".join(str(text).split())
        if not normalized:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        cx = left + (min(xs) + max(xs)) / 2
        cy = top + (min(ys) + max(ys)) / 2
        parsed.append((normalized, normalized.lower(), cx, cy))
    return parsed


def _title_enter_point_from_lines(lines, crop=_SDK_CROP):
    """识别米哈游 SDK 标题登录选择弹窗，返回「进入游戏」按钮中心坐标。"""
    parsed = _parsed_sdk_lines(lines, crop)
    if not parsed:
        return None
    joined = "\n".join(row[0] for row in parsed)
    joined_lower = joined.lower()
    # 出现登录表单/安全验证时不自动点，避免误触账号输入与安全校验。
    if any(word in joined_lower for word in _SDK_LOGIN_KEYWORDS):
        return None
    # 只有「登录其他账号」与「进入游戏」同时出现，才认定是标题登录选择弹窗。
    if not any(word in joined for word in _SDK_TITLE_SWITCH_LABELS):
        return None
    candidates = [
        (cx, cy) for norm, _, cx, cy in parsed
        if norm.strip("？?！!。") in _SDK_TITLE_ENTER_LABELS
        and abs(cx - 640) <= 80 and 300 <= cy <= 540
    ]
    if not candidates:
        return None
    cx, cy = min(candidates, key=lambda pt: abs(pt[0] - 640))
    return round(cx), round(cy)


def title_enter_point(image):
    return _title_enter_point_from_lines(_read_sdk_lines(image))


def _bilibili_login_record_point_from_lines(lines, crop=_SDK_CROP):
    """识别 B 服启动期「登录记录」弹窗，返回「登录」按钮中心坐标。"""
    parsed = _parsed_sdk_lines(lines, crop)
    if not parsed:
        return None
    joined = "\n".join(row[0] for row in parsed)
    joined_lower = joined.lower()
    # 出现登录表单/安全验证时不自动点，避免误触账号输入与安全校验。
    if any(word in joined_lower for word in _SDK_LOGIN_KEYWORDS):
        return None
    titles = [(cx, cy) for norm, _, cx, cy in parsed if norm in _BILIBILI_RECORD_TITLES]
    switches = [(cx, cy) for norm, _, cx, cy in parsed if norm in _BILIBILI_RECORD_SWITCH_LABELS]
    if not titles or not switches:
        return None
    title_y = min(cy for _, cy in titles)
    switch_y = max(cy for _, cy in switches)
    candidates = [
        (cx, cy) for norm, _, cx, cy in parsed
        if norm.strip("？?！!。") in _BILIBILI_RECORD_LOGIN_LABELS
        and abs(cx - 640) <= 100 and title_y + 40 <= cy <= switch_y - 30
    ]
    if not candidates:
        return None
    cx, cy = min(candidates, key=lambda pt: abs(pt[0] - 640))
    return round(cx), round(cy)


def bilibili_login_record_point(image):
    return _bilibili_login_record_point_from_lines(_read_sdk_lines(image))


def _cn_login_record_window_from_lines(lines, crop=_SDK_CROP):
    """识别官服登录记录弹窗/登录框，切号期交给切号状态机，不判成异常 SDK 窗口。"""
    parsed = _parsed_sdk_lines(lines, crop)
    if not parsed:
        return False
    joined = "\n".join(norm for norm, _, _, _ in parsed)
    if any(word in joined.lower() for word in _SDK_LOGIN_KEYWORDS):
        return False
    # 换算到 1920×1080 设计坐标，复用切号状态机对账号行、启动异常的判定。
    from module.accounts.login_records import (
        DIALOG, Line, TIME_PATTERN, _looks_like_account, is_startup_exception,
    )
    sx, sy = 1920.0 / RESOLUTION[0], 1080.0 / RESOLUTION[1]
    design_lines = [Line(norm, cx * sx, cy * sy, 0, 0) for norm, _, cx, cy in parsed]
    if is_startup_exception(design_lines):
        return False
    texts = [norm for norm, _, _, _ in parsed]
    # 「登录记录」标题或「登录其他账号」入口是切号画面的强特征。
    if any("登录记录" in text or "登入記錄" in text or "登錄記錄" in text for text in texts):
        return True
    if any("登录其他账号" in text or "登錄其他帳號" in text for text in texts):
        return True
    # 下拉展开后标题/按钮可能被遮挡，只剩「账号行 + 时间字样」时同样放行。
    return (any(TIME_PATTERN.search(text) for text in texts)
            and any(line.inside(DIALOG) and _looks_like_account(line.text) for line in design_lines))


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
    """虚拟屏 SDK 窗口分级检测与退出确认/启动弹窗恢复（保留 SdkExitRecovery 名称兼容既有调用）。"""

    def __init__(self):
        self.window = None
        self.window_started_at = 0.0
        self.deadline = 0.0
        self.next_probe = 0.0
        self.attempts = 0
        self.last_seq = -1
        self.recognized = False
        self.pending = False
        self.pending_kind = None
        self.login_hits = 0
        self.classification = None
        self.last_digest = None
        self.last_change_at = 0.0

    def recover(self, controller, deadline, *, startup=False, skip_switch_windows=False):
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
            self.recognized, self.pending, self.pending_kind = False, False, None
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
                action_kind = None
                point = _exit_cancel_point_from_lines(lines)
                if point is not None:
                    action_kind = "exit_dialog"
                elif startup:
                    client = getattr(controller, "game_client", None)
                    package = getattr(client, "package", None)
                    if (getattr(client, "id", None) == "bilibili"
                            and (not package or activity.startswith(f"{package}/"))):
                        point = _bilibili_privacy_agree_point_from_lines(lines)
                        if point is not None:
                            action_kind = "bilibili_privacy"
                        elif skip_switch_windows and _bilibili_login_record_point_from_lines(lines) is not None:
                            return  # 多账号切号的登录记录弹窗交给切号状态机，不当作异常窗口
                    if point is None and skip_switch_windows and _title_enter_point_from_lines(lines) is not None:
                        return  # 多账号切号的标题进入弹窗交给切号状态机，不当作异常窗口
                    if point is None and skip_switch_windows and _cn_login_record_window_from_lines(lines):
                        return  # 多账号切号的官服登录记录弹窗交给切号状态机，不当作异常窗口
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
                        if self.classification == "bilibili_privacy":
                            self.recognized = False
                            self.pending = False
                            self.pending_kind = None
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
                        if self.classification == "bilibili_privacy":
                            self.recognized = False
                            self.pending = False
                            self.pending_kind = None
                        self.login_hits = 0
                        if self.classification != "auto_loading":
                            self.classification = "auto_loading"
                            controller.log_info("SDK 窗口分类=auto_loading（自动登录或加载中），继续等待完成")
                        if elapsed >= _SDK_LOADING_TIMEOUT_SECONDS:
                            raise AdbError(
                                "manual_action_required",
                                tr("游戏自动登录界面长时间未完成，请在设备屏幕上检查登录状态后重试"),
                            )
                    elif not self.recognized:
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
                self.classification = action_kind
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
                    self.pending_kind = action_kind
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
                    if action_kind == "bilibili_privacy":
                        controller.log_info(f"检测到 B 服隐私政策提示，已尝试同意（{self.attempts}/3）")
                    else:
                        controller.log_info(f"检测到游戏退出确认，已尝试取消（{self.attempts}/3）")
                else:
                    if action_kind == "bilibili_privacy":
                        controller.log_debug(f"B 服隐私政策提示暂不同意：{report.get('status')}")
                    else:
                        controller.log_debug(f"游戏退出确认暂不取消：{report.get('status')}")
            except AdbError as error:
                if (controller._failure is not None
                        or error.code not in ("timeout", "frame_timeout", "frame_clock_unavailable")):
                    raise
                controller.log_debug(f"SDK 弹窗恢复画面暂不可用：{error}")
            except RunStopRequested:
                raise
            except Exception as error:
                controller.log_debug(f"SDK 弹窗暂未识别：{error}")
            finally:
                # 回执迟到或缺失时也先等待；重新 OCR 确认弹窗仍在后才允许补点。
                self.next_probe = time.monotonic() + (1.0 if self.recognized else 1.5)
        pause_ctl.checkpoint()
        if controller._sdk_window and self.recognized and time.monotonic() >= exit_deadline:
            if self.classification == "bilibili_privacy":
                raise AdbError(
                    "manual_action_required",
                    tr("B 服隐私政策提示未能自动同意，任务已中断，请在设备屏幕上处理后重新运行"),
                )
            raise AdbError("manual_action_required", "游戏退出确认未能自动取消，任务已中断，请取消退出后重新运行",
                           manual_action="exit_dialog")

    def confirm_frame(self, controller):
        if self.pending:
            kind = self.pending_kind
            self.pending = False
            self.pending_kind = None
            if kind == "bilibili_privacy":
                controller.log_info("B 服隐私政策提示已关闭，游戏画面恢复，继续运行")
            else:
                controller.log_info("游戏退出确认已关闭，游戏画面恢复，继续运行")


SdkWindowInspector = SdkExitRecovery
