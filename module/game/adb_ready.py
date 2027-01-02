"""共用的 Android 冷启动检查，复用触屏 720p 素材。"""
from contextlib import suppress
from pathlib import Path
import re
import threading
import time

import cv2
import numpy as np

from module.automation import auto
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from module.game.adb_transport import AdbError
from module.localization import tr
from module.logger import log
from module.screen import screen
from utils.image_utils import ImageUtils
from utils.pause import RunStopRequested, pause_ctl

_REAL_MONOTONIC = time.monotonic
_REAL_TIME = time.time


_TEMPLATES = {
    "click_enter": (540, 620, 740, 705),
    "start_game": (540, 480, 740, 550),
    "monthly_card_claim": (671, 307, 794, 508),
    "monthly_card_reward": (587, 298, 693, 417),
    "monthly_card_prompt": (548, 663, 733, 710),
}
_TITLE_PROBES = (
    ("click_enter", ("点击进入", "點擊進入")),
    ("start_game", ("开始游戏", "開始遊戲")),
)
_MONTHLY_CARD_RETRY_DELAY = 4.0
_MONTHLY_CARD_MAX_TAPS = 2
# 标题页「点击进入」连续多次点按后仍未离开画面时的预警与提前中止阈值。
_ENTER_UNRESPONSIVE_WARN_TAPS = 6
_ENTER_UNRESPONSIVE_WARN_SECONDS = 25.0
_ENTER_UNRESPONSIVE_FAIL_TAPS = 15
_ENTER_UNRESPONSIVE_FAIL_SECONDS = 90.0
_ENTER_ABSENCE_RESET_FRAMES = 3
# 标题文字可见但 1:1 模板持续失配（画面被系统/游戏助手缩放或拉糊）时的探测、预警与提前中止阈值。
_TITLE_DEGRADED_PROBE_INTERVAL = 4.0
_TITLE_DEGRADED_WARN_HITS = 3
_TITLE_DEGRADED_WARN_SECONDS = 12.0
_TITLE_DEGRADED_FAIL_HITS = 10
_TITLE_DEGRADED_FAIL_SECONDS = 45.0
_TITLE_DEGRADED_ABSENCE_RESET_PROBES = 2
_TITLE_DEGRADED_MIN_STD = 8.0
_TITLE_DEGRADED_OCR_CONFIDENCE = 0.65
_TITLE_DEGRADED_SCALES = (0.75, 0.80, 0.85, 0.90, 0.925, 0.95, 0.975, 1.05)
# 登录网络异常/代理提示单按钮确认弹窗（如 1001_3）的有界恢复参数。
_LOGIN_PROMPT_CROP = (200, 180, 1080, 560)
_LOGIN_PROMPT_PROBE_INTERVAL = 3.5
_LOGIN_PROMPT_COOLDOWN = 5.0
_LOGIN_PROMPT_MAX_TAPS = 3
_LOGIN_PROMPT_MIN_STD = 8.0
_LOGIN_PROMPT_OCR_CONFIDENCE = 0.65
_LOGIN_ERROR_CODE_RE = re.compile(r"1001_\d+")
_LOGIN_PROMPT_EXCLUSIONS = (
    "取消", "退出", "注销", "註銷", "切换账号", "切換帳號", "验证码", "驗證碼",
    "密码", "密碼", "下载", "下載", "更新", "cancel", "exit", "logout", "password", "download", "update",
)
_LOGIN_PROMPT_CONFIRM_LABELS = frozenset({"确认", "确定", "確認", "確定", "confirm", "ok"})
# B 服启动期隐私政策提示弹窗（若未触发独立 SDK Activity 而留在主 Activity 内）的低频兜底参数。
_BILIBILI_PRIVACY_PROBE_INTERVAL = 3.5
_BILIBILI_PRIVACY_COOLDOWN = 5.0
_BILIBILI_PRIVACY_MAX_TAPS = 3
# 系统应用分身选择页低频兜底检测参数。
_CLONE_PICKER_CROP = (240, 380, 1040, 700)
_CLONE_PICKER_PROBE_INTERVAL = 8.0
_CLONE_PICKER_FAIL_HITS = 2
_CLONE_PICKER_HEADERS = ("选择要使用的应用", "選擇要使用的應用程式", "选择应用", "選擇應用程式")
# 游戏资源下载/校验/解压进度条低频检测参数（避免误判画面缩放，并在超时时明确归因 game_updating）。
_RESOURCE_UPDATE_CROP = (120, 540, 1160, 718)
_RESOURCE_UPDATE_PROBE_INTERVAL = 5.0
_RESOURCE_UPDATE_MIN_STD = 8.0
_RESOURCE_UPDATE_STRONG_WORDS = (
    "下载资源", "下載資源", "校验资源", "校驗資源", "解压资源", "解壓資源",
    "更新资源", "更新資源", "downloadingresources", "verifyingresources",
    "verifyingfiles", "extractingresources", "unpackingresources", "updatingresources",
    "リソースをダウンロード", "リソースを確認", "리소스다운로드", "리소스확인",
)
_RESOURCE_UPDATE_WEAK_WORDS = (
    "正在下载", "正在下載", "下载更新", "下載更新", "校验文件", "校驗檔案",
    "checkingforupdates", "downloadingupdate", "backgrounddownloading",
)
_RESOURCE_PERCENT_RE = re.compile(r"\d{1,3}(?:\.\d+)?%")
_RESOURCE_SPEED_RE = re.compile(r"(?i)\d+(?:\.\d+)?(?:kb|mb|gb)(?:/s)?")
# 启动等待全量界面扫描节流间隔（每帧仍先做极轻量 main / 标题检测）。
_FULL_SCREEN_SCAN_INTERVAL = 4.0
# 进程后台冻结监测与解冻有界抢救参数。
_FREEZE_HEARTBEAT_INTERVAL = 2.0
_FREEZE_GAP_THRESHOLD = 15.0
_FREEZE_RESCUE_MIN_SECONDS = 15.0
_FREEZE_GRACE_MIN_SECONDS = 60.0
_FREEZE_ACTIVE_POLL_MAX = 90.0
_FREEZE_GRACE_SECONDS = 90.0
_FREEZE_RESCUE_CAPTURE_SECONDS = 5.0


def _load_template(name):
    path = Path("assets/touch_720/images/screen") / f"{name}.png"
    template = ImageUtils.read_image(path)
    if template is None:
        raise AdbError("template_missing", tr("无法读取 ADB 启动所需的触屏素材：{path}").format(path=path))
    return template


def _match(image, name, template):
    x, y, right, bottom = _TEMPLATES[name]
    crop = cv2.cvtColor(np.asarray(image.crop((x, y, right, bottom))), cv2.COLOR_RGB2BGR)
    score, (left, top) = ImageUtils.scale_and_match_template(crop, template)
    log.debug(f"ADB 启动模板 {name} 区域={_TEMPLATES[name]} 相似度={score:.3f} 阈值=0.90")
    if score < 0.90:
        return None
    height, width = template.shape[:2]
    return x + left + width // 2, y + top + height // 2


class _MonthlyCard:
    def __init__(self):
        self.seen = False
        self.stage = "monthly_card_claim"
        self.taps = 0
        self.retry_at = 0.0

    def _input_sent(self, sent_at):
        self.taps += 1
        self.retry_at = sent_at + _MONTHLY_CARD_RETRY_DELAY

    def handle(self, image, templates, controller, inputs, deadline):
        if not screen.check_screen("monthly_card", take_screenshot=False):
            return False
        self.seen = True

        # 领奖动画和结果页共用底部提示，看到星琼卡片后才关闭。
        if self.stage == "monthly_card_claim" and _match(image, "monthly_card_reward", templates["monthly_card_reward"]):
            self.stage = "monthly_card_reward"
            self.taps = 0
            self.retry_at = 0.0
        elif not _match(image, self.stage, templates[self.stage]):
            return True

        if self.taps < _MONTHLY_CARD_MAX_TAPS and time.monotonic() >= self.retry_at:
            point = _match(image, "monthly_card_prompt", templates["monthly_card_prompt"])
            pause_ctl.check_stop()
            if point and time.monotonic() < deadline:
                with observe_input_dispatch(self._input_sent, deadline=deadline):
                    if inputs.mouse_click(*point):
                        action = "领取" if self.stage == "monthly_card_claim" else "关闭"
                        controller.log_info(f"ADB 已点按{action}列车补给")
        return True


class _EnterTapWatch:
    """监测标题页「点击进入」连续点按后是否始终无响应，避免无休止干等超时。"""

    def __init__(self):
        self.taps = 0
        self.first_tap_at = None
        self.absent_frames = 0
        self.warned = False
        self.last_matched = False

    def reset(self):
        self.taps = 0
        self.first_tap_at = None
        self.absent_frames = 0
        self.last_matched = False

    def observe_frame(self, matched):
        self.last_matched = matched
        if matched:
            self.absent_frames = 0
            return
        self.absent_frames += 1
        if self.absent_frames >= _ENTER_ABSENCE_RESET_FRAMES:
            self.reset()

    def record_tap(self, now, controller):
        if self.taps == 0:
            self.first_tap_at = now
        self.taps += 1
        self.absent_frames = 0
        self.last_matched = True
        elapsed = now - self.first_tap_at
        if not self.warned and self.taps >= _ENTER_UNRESPONSIVE_WARN_TAPS and elapsed >= _ENTER_UNRESPONSIVE_WARN_SECONDS:
            self.warned = True
            log.warning(
                f"已连续点按标题进入界面 {self.taps} 次（约 {int(elapsed)} 秒）仍未进入游戏，"
                "可能是系统拦截了模拟点按或游戏弹出提示"
            )
            notify = getattr(controller, "report_startup_input_unresponsive", None)
            if notify is not None:
                try:
                    notify(self.taps, elapsed)
                except RunStopRequested:
                    raise
                except Exception as error:
                    log.debug(f"ADB 标题点按无响应提示未能交给界面：{error}")

    def should_fail(self, now):
        return (
            self.first_tap_at is not None
            and self.taps >= _ENTER_UNRESPONSIVE_FAIL_TAPS
            and (now - self.first_tap_at) >= _ENTER_UNRESPONSIVE_FAIL_SECONDS
        )

    def timed_out_unresponsive(self):
        return self.taps >= _ENTER_UNRESPONSIVE_WARN_TAPS and self.last_matched

    @staticmethod
    def log_evidence(controller, deadline):
        collector = getattr(controller, "log_startup_evidence", None)
        if collector is None:
            return
        try:
            collector(deadline)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 点按无响应系统诊断不可用：{error}")

    @staticmethod
    def error():
        return AdbError(
            "touch_unresponsive",
            tr("已连续多次点按标题界面仍无响应，请检查游戏是否有弹窗挡住画面，"
               "或检查设备是否拦截了模拟点按（如 OPPO / 一加 / 真我「禁止权限监控」、小米「USB 调试（安全设置）」）"),
        )


def _probe_degraded_title(image, templates):
    """在 1:1 标题模板未命中时，对极小的标题区域做一次局部 OCR，判断标题文字是否已出现但画面退化。"""
    from module.ocr import ocr

    for name, targets in _TITLE_PROBES:
        crop_pil = image.crop(_TEMPLATES[name])
        crop_bgr = cv2.cvtColor(np.asarray(crop_pil), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        if float(gray.std()) < _TITLE_DEGRADED_MIN_STD:
            continue
        template = templates.get(name)
        score = 0.0
        if isinstance(template, np.ndarray):
            score, _ = ImageUtils.scale_and_match_template(crop_bgr, template)
            if score >= 0.90:
                continue
        try:
            lines = ocr.recognize_multi_lines(crop_pil) or ()
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 标题画面清晰度探测 OCR 不可用：{error}")
            return None
        for item in lines:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            rec = item[1]
            if not isinstance(rec, (list, tuple)) or len(rec) < 2:
                continue
            text, confidence = rec[0], rec[1]
            try:
                if float(confidence) < _TITLE_DEGRADED_OCR_CONFIDENCE:
                    continue
            except (TypeError, ValueError):
                continue
            normalized = "".join(str(text).split())
            if len(normalized) <= 8 and any(target in normalized for target in targets):
                crop_sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                return {
                    "template": name,
                    "text": normalized,
                    "score": round(float(score), 4),
                    "crop_sharpness": round(crop_sharpness, 1),
                    "crop_bgr": crop_bgr,
                }
    return None


def _measure_scale_and_sharpness(image, observation, template):
    """在首次预警时补充有限多尺度得分与全图清晰度，仅返回可序列化的精简字段。"""
    details = {
        "template": observation["template"],
        "score": observation["score"],
        "crop_sharpness": observation["crop_sharpness"],
    }
    try:
        full_gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
        details["full_sharpness"] = round(float(cv2.Laplacian(full_gray, cv2.CV_64F).var()), 1)
    except Exception:
        pass
    crop_bgr = observation.get("crop_bgr")
    if isinstance(crop_bgr, np.ndarray) and isinstance(template, np.ndarray):
        best_score = float(observation["score"])
        best_scale = 1.0
        h, w = template.shape[:2]
        for scale in _TITLE_DEGRADED_SCALES:
            sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
            if sw > crop_bgr.shape[1] or sh > crop_bgr.shape[0]:
                continue
            resized = cv2.resize(template, (sw, sh), interpolation=cv2.INTER_AREA)
            _, val, _, _ = cv2.minMaxLoc(cv2.matchTemplate(crop_bgr, resized, cv2.TM_CCOEFF_NORMED))
            if val > best_score:
                best_score = float(val)
                best_scale = scale
        details["best_scale"] = best_scale
        details["best_score"] = round(best_score, 4)
    return details


def _extract_display_clues(evidence):
    """从设备端只读诊断结果中提取明确的画面缩放/省电/护眼线索；缺项一律不猜测。"""
    clues = {}
    if not isinstance(evidence, dict):
        return clues
    buffers = evidence.get("game_buffers")
    if isinstance(buffers, list):
        for entry in buffers:
            if not isinstance(entry, str) or "x" not in entry.lower():
                continue
            parts = entry.lower().split("x", 1)
            try:
                w, h = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if w > 0 and h > 0 and (max(w, h) < 1280 or min(w, h) < 720):
                clues["buffer_size"] = f"{w}x{h}"
                break
    game_mode = evidence.get("game_mode")
    if isinstance(game_mode, dict):
        factor = game_mode.get("downscale_factor")
        try:
            if factor is not None and 0.1 <= float(factor) < 0.99:
                clues["downscale_factor"] = round(float(factor), 3)
        except (TypeError, ValueError):
            pass
    settings = evidence.get("display_settings")
    if isinstance(settings, dict):
        if (settings.get("low_power") == "1"
                or settings.get("oplus_power_save") == "1"
                or settings.get("vivo_power_save") in ("2", "3", "1")):
            clues["power_save_mode"] = True
        if any(settings.get(key) == "1" for key in (
            "night_display", "coloros_eyeprotect", "eyeprotect", "oplus_eyeprotect",
            "honor_eyeprotect", "vivo_eyeprotect", "samsung_eyeprotect",
        )):
            clues["eye_protect"] = True
        if settings.get("low_resolution_switch") == "1" or settings.get("honor_rog_feature") == "1":
            clues["low_resolution_switch"] = True
    small_bounds = evidence.get("small_window_bounds")
    if isinstance(small_bounds, str) and small_bounds:
        clues["small_window_bounds"] = small_bounds
    return clues


class _TitleRenderWatch:
    """监测标题文字已出现但 1:1 模板持续失配的画面缩放/模糊异常，避免误导或干等超时。"""

    def __init__(self):
        self.hits = 0
        self.first_hit_at = None
        self.absent_probes = 0
        self.next_probe = 0.0
        self.warned = False
        self.last_detected = False
        self._evidence_collected = False

    def reset(self):
        self.hits = 0
        self.first_hit_at = None
        self.absent_probes = 0
        self.last_detected = False

    def observe(self, image, templates, now, controller, deadline, describe_error=None):
        if now < self.next_probe:
            return False
        self.next_probe = now + _TITLE_DEGRADED_PROBE_INTERVAL
        observation = _probe_degraded_title(image, templates)
        if observation is None:
            self.last_detected = False
            self.absent_probes += 1
            if self.absent_probes >= _TITLE_DEGRADED_ABSENCE_RESET_PROBES:
                self.reset()
            return False
        if self.hits == 0:
            self.first_hit_at = now
        self.hits += 1
        self.absent_probes = 0
        self.last_detected = True
        elapsed = now - self.first_hit_at
        if not self.warned and self.hits >= _TITLE_DEGRADED_WARN_HITS and elapsed >= _TITLE_DEGRADED_WARN_SECONDS:
            self.warned = True
            details = _measure_scale_and_sharpness(image, observation, templates.get(observation["template"]))
            evidence = self.log_evidence(controller, deadline)
            details.update(_extract_display_clues(evidence))
            log.warning(
                f"已识别到标题文字「{observation['text']}」，但 1:1 模板持续失配"
                f"（得分={details['score']:.3f}，缩放后最佳={details.get('best_score', details['score']):.3f}"
                f"@{details.get('best_scale', 1.0):.3f}，清晰度={details['crop_sharpness']:.1f}/"
                f"{details.get('full_sharpness', 0.0):.1f}），画面可能被系统或游戏助手缩放/降分辨率"
            )
            notify = getattr(controller, "report_startup_display_degraded", None)
            if notify is not None:
                try:
                    notify(details)
                except RunStopRequested:
                    raise
                except Exception as error:
                    log.debug(f"ADB 画面缩放异常提示未能交给界面：{error}")
        if self.should_fail(now):
            if not self._evidence_collected:
                self.log_evidence(controller, deadline)
            raise self.error() if describe_error is None else describe_error(self.error())
        return True

    def should_fail(self, now):
        return (
            self.first_hit_at is not None
            and self.hits >= _TITLE_DEGRADED_FAIL_HITS
            and (now - self.first_hit_at) >= _TITLE_DEGRADED_FAIL_SECONDS
        )

    def timed_out_degraded(self):
        return self.hits >= _TITLE_DEGRADED_WARN_HITS and self.last_detected

    def log_evidence(self, controller, deadline):
        collector = getattr(controller, "log_startup_evidence", None)
        if collector is None:
            return None
        try:
            self._evidence_collected = True
            return collector(deadline)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 画面缩放异常系统诊断不可用：{error}")
            return None

    @staticmethod
    def error():
        return AdbError(
            "display_scale_abnormal",
            tr("检测到游戏已进入标题画面，但后台画面存在缩放或模糊，导致无法识别「点击进入」。"
               "请彻底退出游戏后台后，关闭系统游戏助手/游戏空间的分辨率、超分、低功耗调节，"
               "以及省电模式、护眼模式或智能分辨率后再试"),
        )


def _detect_login_network_prompt(image):
    """识别星铁登录网络异常/代理提示的单按钮确认弹窗（如 1001_3），严禁泛化匹配所有「确认」。"""
    from module.ocr import ocr

    left, top, right, bottom = _LOGIN_PROMPT_CROP
    crop_pil = image.crop(_LOGIN_PROMPT_CROP)
    gray = cv2.cvtColor(np.asarray(crop_pil), cv2.COLOR_RGB2GRAY)
    if float(gray.std()) < _LOGIN_PROMPT_MIN_STD:
        return None
    try:
        lines = ocr.recognize_multi_lines(crop_pil) or ()
    except RunStopRequested:
        raise
    except Exception as error:
        log.debug(f"ADB 登录异常弹窗探测 OCR 不可用：{error}")
        return None

    if not isinstance(lines, (list, tuple)):
        return None
    parsed = []
    for item in lines:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        box, rec = item[0], item[1]
        if not isinstance(rec, (list, tuple)) or len(rec) < 2:
            continue
        text, confidence = rec[0], rec[1]
        try:
            if float(confidence) < _LOGIN_PROMPT_OCR_CONFIDENCE:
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
        parsed.append((normalized, cx, cy, top + min(ys), top + max(ys)))

    if not parsed:
        return None
    joined = "\n".join(row[0] for row in parsed)
    joined_lower = joined.lower()
    if any(word in joined_lower for word in _LOGIN_PROMPT_EXCLUSIONS):
        return None

    code_match = _LOGIN_ERROR_CODE_RE.search(joined)
    has_cn_network_error = (
        ("登录异常" in joined or "登入異常" in joined)
        and any(word in joined for word in ("网络", "網路", "代理", "重新连接", "重新連線"))
    )
    has_en_network_error = (
        ("loginerror" in joined_lower or "networkerror" in joined_lower)
        and any(word in joined_lower for word in ("network", "proxy", "reconnect"))
    )
    if not (code_match or has_cn_network_error or has_en_network_error):
        return None

    body_bottoms = [
        row[4] for row in parsed
        if _LOGIN_ERROR_CODE_RE.search(row[0])
        or any(word in row[0] for word in ("登录异常", "登入異常", "网络", "網路", "代理", "错误代码", "錯誤代碼"))
        or any(word in row[0].lower() for word in ("loginerror", "network", "proxy"))
    ]
    if not body_bottoms:
        return None
    body_bottom = max(body_bottoms)

    confirms = [
        row for row in parsed
        if row[0].lower() in _LOGIN_PROMPT_CONFIRM_LABELS
        and 420 <= row[1] <= 860
        and 360 <= row[2] <= 540
        and 15 <= row[2] - body_bottom <= 220
    ]
    if len(confirms) != 1:
        return None
    _, cx, cy, _, _ = confirms[0]
    detail = code_match.group(0) if code_match else "登录网络异常"
    return {"point": (round(cx), round(cy)), "detail": detail}


class _LoginErrorPromptWatch:
    """对已确认的登录网络异常单按钮弹窗做有界点确认恢复，共用原启动预算。"""

    def __init__(self, on_login_retry=None):
        self.on_login_retry = on_login_retry
        self.taps = 0
        self.next_probe = 0.0
        self.retry_at = 0.0
        self.last_detail = None

    def _sent(self, sent_at):
        self.taps += 1
        self.retry_at = sent_at + _LOGIN_PROMPT_COOLDOWN

    def handle(self, image, now, controller, inputs, deadline):
        if now < self.next_probe:
            return False
        self.next_probe = now + _LOGIN_PROMPT_PROBE_INTERVAL
        detected = _detect_login_network_prompt(image)
        if detected is None:
            return False
        self.last_detail = detected["detail"]
        if self.taps >= _LOGIN_PROMPT_MAX_TAPS and now >= self.retry_at:
            raise AdbError(
                "login_network_error",
                tr("游戏持续提示登录网络异常（{detail}），已自动确认 {count} 次仍未恢复，请检查网络或代理设置后重试").format(
                    detail=self.last_detail,
                    count=self.taps,
                ),
            )
        if now < self.retry_at:
            return True
        pause_ctl.check_stop()
        if time.monotonic() < deadline:
            dispatched = False

            def sent(sent_at):
                nonlocal dispatched
                dispatched = True
                self._sent(sent_at)

            with observe_input_dispatch(sent, deadline=deadline):
                clicked = inputs.mouse_click(*detected["point"])
            if clicked:
                if not dispatched:
                    self._sent(time.monotonic())
                controller.log_info(
                    f"检测到游戏登录网络异常提示（{self.last_detail}），已点按确认尝试恢复"
                    f"（{self.taps}/{_LOGIN_PROMPT_MAX_TAPS}）"
                )
            # 等待派发返回后再通知界面。提示失败不能中止恢复，RunStopRequested 仍会传出。
            if self.taps == 1 and (dispatched or clicked) and self.on_login_retry is not None:
                with suppress(Exception):
                    self.on_login_retry()
        return True


class _BilibiliPrivacyPromptWatch:
    """B 服启动期隐私政策提示未弹出独立 SDK Activity 时的有界自动同意兜底。"""

    def __init__(self):
        self.taps = 0
        self.next_probe = 0.0
        self.retry_at = 0.0

    def _sent(self, sent_at):
        self.taps += 1
        self.retry_at = sent_at + _BILIBILI_PRIVACY_COOLDOWN

    def handle(self, image, now, controller, inputs, deadline):
        if now < self.next_probe:
            return False
        self.next_probe = now + _BILIBILI_PRIVACY_PROBE_INTERVAL
        from module.game.adb_sdk import _SDK_CROP, bilibili_privacy_agree_point

        gray = cv2.cvtColor(np.asarray(image.crop(_SDK_CROP)), cv2.COLOR_RGB2GRAY)
        if float(gray.std()) < _LOGIN_PROMPT_MIN_STD:
            return False
        try:
            point = bilibili_privacy_agree_point(image)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB B 服隐私政策弹窗探测 OCR 不可用：{error}")
            return False
        if point is None:
            return False
        if self.taps >= _BILIBILI_PRIVACY_MAX_TAPS and now >= self.retry_at:
            raise AdbError(
                "manual_action_required",
                tr("B 服隐私政策提示未能自动同意，任务已中断，请在设备屏幕上处理后重新运行"),
            )
        if now < self.retry_at:
            return True
        pause_ctl.check_stop()
        if time.monotonic() < deadline:
            dispatched = False

            def sent(sent_at):
                nonlocal dispatched
                dispatched = True
                self._sent(sent_at)

            with observe_input_dispatch(sent, deadline=deadline):
                clicked = inputs.mouse_click(*point)
            if clicked:
                if not dispatched:
                    self._sent(time.monotonic())
                controller.log_info(
                    f"检测到 B 服隐私政策提示，已点按同意（{self.taps}/{_BILIBILI_PRIVACY_MAX_TAPS}）"
                )
        return True


def _detect_app_clone_picker(image):
    """兜底识别系统「选择要使用的应用」本体/分身选择弹窗。"""
    from module.ocr import ocr

    crop_pil = image.crop(_CLONE_PICKER_CROP)
    gray = cv2.cvtColor(np.asarray(crop_pil), cv2.COLOR_RGB2GRAY)
    if float(gray.std()) < _LOGIN_PROMPT_MIN_STD:
        return False
    try:
        lines = ocr.recognize_multi_lines(crop_pil) or ()
    except RunStopRequested:
        raise
    except Exception as error:
        log.debug(f"ADB 应用分身选择页探测 OCR 不可用：{error}")
        return False

    if not isinstance(lines, (list, tuple)):
        return False
    texts = []
    for item in lines:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        rec = item[1]
        if not isinstance(rec, (list, tuple)) or len(rec) < 2:
            continue
        text, confidence = rec[0], rec[1]
        try:
            if float(confidence) < _LOGIN_PROMPT_OCR_CONFIDENCE:
                continue
        except (TypeError, ValueError):
            continue
        normalized = "".join(str(text).split())
        if normalized:
            texts.append(normalized)
    if not texts:
        return False
    joined = "\n".join(texts)
    if not any(header in joined for header in _CLONE_PICKER_HEADERS):
        return False
    app_hits = sum(1 for t in texts if "星穹铁道" in t or "星穹鐵道" in t)
    return app_hits >= 2


class _AppClonePickerWatch:
    """若极少数 ROM 仍弹出系统应用分身选择页，连续确认后提前明确报错，避免干等 600 秒。"""

    def __init__(self):
        self.hits = 0
        self.next_probe = 0.0

    def reset(self):
        self.hits = 0

    def observe(self, image, now):
        if now < self.next_probe:
            return False
        self.next_probe = now + _CLONE_PICKER_PROBE_INTERVAL
        if not _detect_app_clone_picker(image):
            self.hits = 0
            return False
        self.hits += 1
        if self.hits >= _CLONE_PICKER_FAIL_HITS:
            raise AdbError(
                "app_clone_picker",
                tr("系统弹出了应用分身选择页，导致无法自动进入游戏，请关闭星铁应用分身或确认默认打开方式后重试"),
            )
        return True


def _detect_resource_updating(image):
    """低频识别底部资源下载/校验/解压进度条，避免误触发画面缩放异常并在超时时明确归因。"""
    from module.ocr import ocr

    crop_pil = image.crop(_RESOURCE_UPDATE_CROP)
    gray = cv2.cvtColor(np.asarray(crop_pil), cv2.COLOR_RGB2GRAY)
    if float(gray.std()) < _RESOURCE_UPDATE_MIN_STD:
        return None
    try:
        lines = ocr.recognize_multi_lines(crop_pil) or ()
    except RunStopRequested:
        raise
    except Exception as error:
        log.debug(f"ADB 资源更新检测 OCR 不可用：{error}")
        return None
    if not isinstance(lines, (list, tuple)):
        return None
    parts = []
    for item in lines:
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
            parts.append(token)
    if not parts:
        return None
    joined = "".join(parts)
    percent_match = _RESOURCE_PERCENT_RE.search(joined)
    speed_match = _RESOURCE_SPEED_RE.search(joined)
    strong = next((word for word in _RESOURCE_UPDATE_STRONG_WORDS if word in joined), None)
    if strong is None:
        weak = next((word for word in _RESOURCE_UPDATE_WEAK_WORDS if word in joined), None)
        if weak is None or (percent_match is None and speed_match is None):
            return None
        keyword = weak
    else:
        keyword = strong
    return {
        "keyword": keyword,
        "progress": percent_match.group(0) if percent_match else None,
    }


class _ResourceUpdateWatch:
    """跟踪启动阶段资源下载/校验状态，屏蔽画面缩放误报并在超时时返回 game_updating。"""

    def __init__(self):
        self.hits = 0
        self.last_detected = False
        self.last_progress = None
        self.next_probe = 0.0
        self.next_log_at = 0.0

    def reset(self):
        self.hits = 0
        self.last_detected = False
        self.last_progress = None

    def observe(self, image, now):
        if now < self.next_probe:
            return self.last_detected
        self.next_probe = now + _RESOURCE_UPDATE_PROBE_INTERVAL
        info = _detect_resource_updating(image)
        if info is None:
            self.last_detected = False
            return False
        self.hits += 1
        self.last_detected = True
        self.last_progress = info.get("progress")
        if self.hits == 1 or now >= self.next_log_at:
            self.next_log_at = now + 30.0
            progress_text = f"（进度 {self.last_progress}）" if self.last_progress else ""
            log.info(f"检测到游戏正在下载或校验更新资源{progress_text}，继续等待更新完成")
        return True

    def timed_out_updating(self):
        return self.last_detected or self.hits >= 2


def _is_black_frame(image):
    """快速判断整帧是否纯黑/近黑，避免在黑屏过渡帧上空跑模板匹配和 OCR。"""
    getextrema = getattr(image, "getextrema", None)
    if getextrema is None:
        return False
    try:
        extrema = getextrema()
    except Exception:
        return False
    if not extrema:
        return False
    if isinstance(extrema[0], tuple):
        return all(hi <= 16 for _, hi in extrema)
    return extrema[1] <= 16


class ProcessFreezeTracker:
    """轻量双时钟守护心跳：区分「进程被系统后台冻结」与「正常慢请求」。"""

    def __init__(
        self,
        *,
        stage="startup",
        was_in_background=None,
        interval=_FREEZE_HEARTBEAT_INTERVAL,
        gap_threshold=_FREEZE_GAP_THRESHOLD,
        mono_clock=None,
        wall_clock=None,
    ):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._stage = stage
        self._was_in_background = was_in_background
        self.interval = float(interval)
        self.gap_threshold = float(gap_threshold)
        self._mono_clock = mono_clock or _REAL_MONOTONIC
        self._wall_clock = wall_clock or _REAL_TIME
        self._last_mono = None
        self._last_wall = None
        self.freeze_count = 0
        self.total_freeze_seconds = 0.0
        self.max_freeze_seconds = 0.0
        self.background_freeze_seconds = 0.0
        self.foreground_freeze_seconds = 0.0
        self.unknown_bg_freeze_seconds = 0.0
        self.events = []

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._last_mono = self._mono_clock()
            self._last_wall = self._wall_clock()
            self._thread = threading.Thread(target=self._run, name="m7a-freeze-watch", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._thread = None

    def set_stage(self, stage):
        with self._lock:
            self._stage = stage

    def _check_background(self):
        probe = self._was_in_background
        if not callable(probe):
            return None
        try:
            value = probe()
            return bool(value) if value is not None else None
        except Exception:
            return None

    def poll_now(self):
        """在主线程关键检查点同步补测一次心跳差值，避免解冻瞬间早于守护线程调度而漏记。"""
        with self._lock:
            if self._last_mono is None:
                return False
            cur_mono = self._mono_clock()
            cur_wall = self._wall_clock()
            mono_gap = max(0.0, cur_mono - self._last_mono)
            wall_gap = max(0.0, cur_wall - self._last_wall)
            gap = max(mono_gap, wall_gap)
            self._last_mono = cur_mono
            self._last_wall = cur_wall
        if gap >= self.gap_threshold:
            return self.record_gap(gap)
        return False

    def _run(self):
        while not self._stop.wait(self.interval):
            self.poll_now()

    def record_gap(self, gap_seconds, *, in_background=None, stage=None):
        gap = float(gap_seconds)
        if gap < self.gap_threshold:
            return False
        if in_background is None:
            in_background = self._check_background()
        with self._lock:
            self.freeze_count += 1
            self.total_freeze_seconds += gap
            if gap > self.max_freeze_seconds:
                self.max_freeze_seconds = gap
            if in_background is True:
                self.background_freeze_seconds += gap
            elif in_background is False:
                self.foreground_freeze_seconds += gap
            else:
                self.unknown_bg_freeze_seconds += gap
            current_stage = stage or self._stage
            if len(self.events) < 20:
                self.events.append({
                    "stage": current_stage,
                    "gap": round(gap, 1),
                    "in_background": in_background,
                })
        bg_label = "后台" if in_background is True else ("前台" if in_background is False else "未知前后台")
        log.warning(
            f"检测到小助手进程停顿约 {gap:.1f} 秒（阶段={current_stage}，应用状态={bg_label}），"
            "疑似在后台被系统省电策略冻结"
        )
        return True

    def is_severe_background_freeze(self, total_budget):
        with self._lock:
            total = self.total_freeze_seconds
            bg = self.background_freeze_seconds
            unknown = self.unknown_bg_freeze_seconds
        if total < _FREEZE_GRACE_MIN_SECONDS:
            return False
        budget = max(float(total_budget or 0.0), _FREEZE_GRACE_MIN_SECONDS)
        if total < budget * 0.5:
            return False
        return bg > 0.0 or unknown >= _FREEZE_GRACE_MIN_SECONDS

    def summary(self):
        with self._lock:
            return {
                "freeze_count": self.freeze_count,
                "total_freeze_seconds": round(self.total_freeze_seconds, 1),
                "max_freeze_seconds": round(self.max_freeze_seconds, 1),
                "background_freeze_seconds": round(self.background_freeze_seconds, 1),
                "foreground_freeze_seconds": round(self.foreground_freeze_seconds, 1),
                "events": list(self.events),
            }


def _rescue_ready_screen_after_freeze(controller, cloud):
    """确认曾发生后台长停顿且超时前，补采 1 帧复核游戏是否已处于可操作界面。"""
    rescue_deadline = time.monotonic() + _FREEZE_RESCUE_CAPTURE_SECONDS
    try:
        frame = controller.capture_frame(fresh=True, health_deadline=rescue_deadline)
    except AdbError as error:
        if not error.frame_only:
            raise
        log.debug(f"ADB 解冻就绪复核取帧暂时不可用：{error}")
        return None
    except RunStopRequested:
        raise
    except Exception as error:
        log.debug(f"ADB 解冻就绪复核取帧失败：{error}")
        return None
    pause_ctl.check_stop()
    if not frame:
        return None
    image = frame[0]
    if _is_black_frame(image):
        return None
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = frame
    with limit_input_deadline(rescue_deadline):
        if screen.get_current_screen(
            autotry=False,
            max_retries=1,
            take_screenshot=False,
            allow_text_fallback=True,
        ):
            if screen.current_screen != "monthly_card":
                if cloud:
                    cloud.game_frame_seen()
                return screen.current_screen
    return None


def wait_for_game(
    controller,
    timeout,
    *,
    recover=None,
    recover_without_frame=None,
    freeze_tracker=None,
    total_budget=None,
    describe_error=None,
    on_login_retry=None,
    on_title_frame=None,
    cloud_account=None,
):
    """点按标题进入，处理列车补给弹窗，等待游戏可操作。

    describe_error 供其他触屏设备后端把安卓专有的排查说明换成本平台的，错误代码不变。
    on_title_frame 供多账号切号在标题阶段介入：返回 "acted" 表示本帧已由切号处理，
    返回 "done" 表示切号完成并交回原流程，返回 "wait" 表示切号状态机等待游戏加载完成，
    本帧不做启动点按和界面扫描，返回 None 表示不做处理。
    cloud_account 为云游戏 App 账号信息（login_hint/uid/on_start）：大厅先切账号，再点开始游戏。
    """
    if describe_error is None:
        def describe_error(error):
            return error
    effective_budget = float(total_budget) if total_budget is not None else max(float(timeout), 0.0)
    deadline = time.monotonic() + timeout
    cloud = None
    if getattr(getattr(controller, "game_client", None), "cloud", False) is True:
        from module.game.adb_cloud import CloudAppStartup
        cloud = CloudAppStartup(
            controller.cfg,
            max(effective_budget, 0.0),
            deadline,
            notify=getattr(controller, "report_cloud_state", None),
            rebuild_lobby=getattr(controller, "cold_restart_cloud_lobby", None),
            account=cloud_account,
        )
    templates = {name: _load_template(name) for name in _TEMPLATES}
    inputs = controller.get_input_handler()
    monthly_card = _MonthlyCard()
    enter_watch = _EnterTapWatch()
    render_watch = _TitleRenderWatch()
    login_prompt_watch = _LoginErrorPromptWatch(on_login_retry)
    bilibili_privacy_watch = (
        _BilibiliPrivacyPromptWatch()
        if getattr(getattr(controller, "game_client", None), "id", None) == "bilibili"
        else None
    )
    clone_picker_watch = _AppClonePickerWatch()
    resource_watch = _ResourceUpdateWatch()
    next_enter = 0.0
    next_recovery = 0.0
    next_full_screen_scan = 0.0
    active_poll_seconds = 0.0
    grace_granted = False
    # 云游戏要等大厅/排队结束、真正进入串流游戏画面后，切号状态机才能接管；
    # 否则会不等进入云游戏界面就在大厅或排队页按切号坐标乱点。
    cloud_switch_ready = cloud is None
    next_cloud_switch_check = 0.0

    def startup_exception_handled(image, now):
        """判断并处理原启动流程的异常状态，避免切号状态机在异常画面上按登录坐标点按或下滑。"""
        if _is_black_frame(image):
            return True
        with limit_input_deadline(deadline):
            if monthly_card.handle(image, templates, controller, inputs, deadline):
                enter_watch.reset()
                render_watch.reset()
                return True
            login_handled = login_prompt_watch.handle(image, now, controller, inputs, deadline)
            if login_handled or login_prompt_watch.retry_at > now:
                enter_watch.reset()
                render_watch.reset()
                clone_picker_watch.reset()
                resource_watch.reset()
                return True
            privacy_handled = (bilibili_privacy_watch is not None and enter_watch.taps == 0
                               and bilibili_privacy_watch.handle(image, now, controller, inputs, deadline))
            if privacy_handled or (bilibili_privacy_watch is not None and bilibili_privacy_watch.retry_at > now):
                enter_watch.reset()
                render_watch.reset()
                clone_picker_watch.reset()
                resource_watch.reset()
                return True
            if enter_watch.taps == 0 and now >= next_enter:
                if resource_watch.observe(image, now):
                    render_watch.reset()
                    clone_picker_watch.reset()
                    return True
                if render_watch.observe(image, templates, now, controller, deadline, describe_error=describe_error):
                    return True
                clone_picker_watch.observe(image, now)
        return False

    while True:
        while time.monotonic() < (cloud.deadline if cloud else deadline):
            iter_started = time.monotonic()
            if cloud:
                deadline = cloud.deadline
                # 云游戏大厅切号时，确认切换账号弹窗和登录记录都在 SDK 窗口里，由切号状态机读图点按；
                # 切号期间放开 SDK 窗口拦截与自动恢复，避免恢复逻辑把确认弹窗当成未知窗口中止任务。
                controller.account_switching = bool(
                    cloud.switcher is not None and cloud.switcher.begun and not cloud.switcher.done)
            pause_ctl.checkpoint()
            try:
                frame = controller.capture_frame(fresh=monthly_card.seen, health_deadline=deadline)
            except AdbError as error:
                if not cloud or not error.frame_only:
                    raise
                log.debug(f"ADB 云 App 取帧暂时不可用，等待新画面：{error}")
                frame = False
            pause_ctl.check_stop()
            if cloud:
                cloud.check_queue_exit(controller)
                deadline = cloud.deadline
            if time.monotonic() >= deadline:
                break
            if frame:
                image = frame[0]
                auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = frame
                now = time.monotonic()
                if on_title_frame is not None:
                    if cloud is not None and not cloud_switch_ready:
                        if cloud.state == "game":
                            cloud_switch_ready = True
                        else:
                            # 云 App 还没点「开始游戏」时肯定不在游戏里；点过开始后（排队或进入串流）
                            # 再定时检查是否已进入串流画面，避免在大厅或排队页就按切号坐标点击。
                            started = (cloud.state == "queue"
                                       or cloud.attempts.get("start", 0) > 0)
                            if started and now >= next_cloud_switch_check:
                                next_cloud_switch_check = now + 0.5
                                check = getattr(controller, "is_cloud_streaming", None)
                                try:
                                    cloud_switch_ready = bool(check and check(min(deadline, now + 4)))
                                except AdbError as error:
                                    if error.code != "timeout":
                                        raise
                                    cloud_switch_ready = False
                        if cloud_switch_ready:
                            log.info("云游戏已进入游戏画面，开始切换账号")
                    if cloud is None or cloud_switch_ready:
                        if startup_exception_handled(image, now):
                            time.sleep(0.35)
                            active_poll_seconds += min(max(0.0, time.monotonic() - iter_started), 5.0)
                            continue
                        with limit_input_deadline(deadline):
                            action = on_title_frame(image, frame, inputs, deadline)
                        if action == "done":
                            on_title_frame = None
                            enter_watch.reset()
                            render_watch.reset()
                        if action in ("acted", "done", "wait"):
                            time.sleep(0.35)
                            active_poll_seconds += min(max(0.0, time.monotonic() - iter_started), 5.0)
                            continue
                if _is_black_frame(image):
                    enter_watch.observe_frame(False)
                elif monthly_card.handle(image, templates, controller, inputs, deadline):
                    enter_watch.reset()
                    render_watch.reset()
                else:
                    with limit_input_deadline(deadline):
                        if screen.get_current_screen(
                            autotry=False,
                            max_retries=1,
                            take_screenshot=False,
                            allow_text_fallback=False,
                            candidate_screens=("main",),
                        ):
                            return screen.current_screen
                    point = None
                    if now >= next_enter:
                        point = _match(image, "click_enter", templates["click_enter"])
                        if point is None:
                            point = _match(image, "start_game", templates["start_game"])
                        enter_watch.observe_frame(point is not None)
                    if point is not None:
                        render_watch.reset()
                        clone_picker_watch.reset()
                        resource_watch.reset()
                        if cloud:
                            cloud.game_frame_seen()
                            deadline = cloud.deadline
                        with limit_input_deadline(deadline):
                            if time.monotonic() < deadline and inputs.mouse_click(*point):
                                controller.log_info("ADB 已点按标题进入")
                                now = time.monotonic()
                                next_enter = now + 4
                                enter_watch.record_tap(now, controller)
                                if enter_watch.should_fail(now):
                                    enter_watch.log_evidence(controller, deadline)
                                    raise describe_error(enter_watch.error())
                    elif cloud and cloud.handle(image, inputs):
                        render_watch.reset()
                        clone_picker_watch.reset()
                    else:
                        if now >= next_full_screen_scan:
                            next_full_screen_scan = now + _FULL_SCREEN_SCAN_INTERVAL
                            with limit_input_deadline(deadline):
                                if screen.get_current_screen(
                                    autotry=False,
                                    max_retries=1,
                                    take_screenshot=False,
                                    allow_text_fallback=True,
                                ):
                                    return screen.current_screen
                        if login_prompt_watch.handle(image, now, controller, inputs, deadline):
                            enter_watch.reset()
                            render_watch.reset()
                            clone_picker_watch.reset()
                            resource_watch.reset()
                        elif (bilibili_privacy_watch is not None and enter_watch.taps == 0
                              and bilibili_privacy_watch.handle(image, now, controller, inputs, deadline)):
                            enter_watch.reset()
                            render_watch.reset()
                            clone_picker_watch.reset()
                            resource_watch.reset()
                        else:
                            if enter_watch.taps == 0 and now >= next_enter:
                                if resource_watch.observe(image, now):
                                    render_watch.reset()
                                    clone_picker_watch.reset()
                                elif not render_watch.observe(image, templates, now, controller, deadline,
                                                              describe_error=describe_error):
                                    clone_picker_watch.observe(image, now)
                            elif enter_watch.taps > 0:
                                render_watch.reset()
                                clone_picker_watch.reset()
                                resource_watch.reset()
                            if recover is not None and max(next_enter, next_recovery) <= time.monotonic() < deadline:
                                with limit_input_deadline(deadline):
                                    recover()
                                next_recovery = time.monotonic() + 4
            else:
                if getattr(controller, "_sdk_window", False):
                    enter_watch.reset()
                    render_watch.reset()
                else:
                    enter_watch.observe_frame(False)
                if recover_without_frame is not None:
                    recover_without_frame(deadline)
            time.sleep(0.35)
            active_poll_seconds += min(max(0.0, time.monotonic() - iter_started), 5.0)

        pause_ctl.check_stop()
        if freeze_tracker is not None:
            freeze_tracker.poll_now()
            if freeze_tracker.total_freeze_seconds >= _FREEZE_RESCUE_MIN_SECONDS:
                rescued = _rescue_ready_screen_after_freeze(controller, cloud)
                if rescued:
                    log.info(f"检测到应用从后台停顿恢复，当前游戏已就绪（{rescued}），继续执行任务")
                    return rescued
            if (
                not grace_granted
                and not enter_watch.timed_out_unresponsive()
                and not render_watch.timed_out_degraded()
                and freeze_tracker.total_freeze_seconds >= _FREEZE_GRACE_MIN_SECONDS
                and active_poll_seconds < _FREEZE_ACTIVE_POLL_MAX
            ):
                grace_granted = True
                grace_seconds = min(_FREEZE_GRACE_SECONDS, max(30.0, effective_budget))
                deadline = time.monotonic() + grace_seconds
                if cloud:
                    cloud.deadline = max(cloud.deadline, deadline)
                log.warning(
                    f"检测到小助手在后台停顿累计约 {freeze_tracker.total_freeze_seconds:.0f} 秒，"
                    f"实际有效等待仅 {active_poll_seconds:.0f} 秒，已追加一次 {grace_seconds:.0f} 秒解冻恢复窗口"
                )
                continue
        break

    if monthly_card.seen:
        raise AdbError("game_start_timeout", tr("等待列车补给弹窗关闭并返回主界面超时，请在游戏中检查领取状态"))
    if enter_watch.timed_out_unresponsive():
        raise describe_error(enter_watch.error())
    if render_watch.timed_out_degraded():
        raise describe_error(render_watch.error())
    if resource_watch.timed_out_updating():
        raise AdbError("game_updating", tr("游戏正在下载或校验更新资源，未能在时限内进入主界面，请待游戏更新完成后重试"))
    if freeze_tracker is not None and freeze_tracker.is_severe_background_freeze(effective_budget):
        log.warning(f"ADB 启动超时归因为后台进程冻结：{freeze_tracker.summary()}")
        raise AdbError(
            "app_background_frozen",
            tr("小助手在后台运行时疑似被系统省电策略冻结（累计停顿约 {seconds} 秒），导致未能在时限内完成启动。"
               "请将小助手电池策略设为「无限制」并允许后台高耗电，或在启动游戏期间保持小助手在前台").format(
                seconds=int(round(freeze_tracker.total_freeze_seconds))
            ),
        )
    if cloud:
        raise cloud.timeout_error()
    raise describe_error(AdbError("game_start_timeout", tr("ADB 启动超时，请在安卓设备上检查是否需要登录或更新游戏")))
