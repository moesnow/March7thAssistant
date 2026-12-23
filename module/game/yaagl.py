"""YaaGL 控制器：在 macOS 上通过 YaaGL（Wine）运行 PC 版星穹铁道的后端。

截图用 Quartz 窗口抓取（黑屏时全屏区域兜底），键鼠复用 PC 逻辑（pyautogui/CGEvent）。
与 local 后端的差别仅在窗口定位与应用激活走 macOS 接口；任务流使用 pc_1080 素材。
"""
import io
import subprocess
import time
from threading import RLock

from PIL import Image

from module.config.platform import get_ui_profile
from module.game.base import FrameCapture, GameControllerBase
from module.game.yaagl_transport import (
    YaaGLError, accessibility_allowed, ensure_supported_platform, find_game_pids, find_game_window,
    focus_game_window, core, launcher_running, launch_yaagl, screen_recording_allowed, terminate_process_tree,
    title_bar_pixels,
)
from module.localization import tr
from utils.pause import pause_ctl


RESOLUTION = (1920, 1080)
_WINDOW_POLL_SECONDS = 1.0
_CAPTURE_TIMEOUT_SECONDS = 4.0
_STILL_WARN_SECONDS = 30.0
# 游戏窗口失焦后 Wine 会丢弃键鼠事件，截图时顺手把它带回前台；限频避免反复抢焦点。
_FOCUS_GUARD_SECONDS = 2.0
_FOCUS_WARN_SECONDS = 60.0
# Retina 抓图为物理像素（如 2564×1440 对应窗口 1282×720 点），边框可能带来几像素偏差，按 16:9 近似判定。
_ASPECT_TOLERANCE = 0.02


def _image_is_black(image) -> bool:
    try:
        _, high = image.convert("L").getextrema()
        return high is not None and high < 8
    except Exception:
        return False


class YaaGLGameController(GameControllerBase):
    def __init__(self, cfg, logger=None):
        super().__init__(logger=logger)
        self.cfg = cfg
        self._lock = RLock()
        self._input = None
        self._window = None          # 最近一次成功定位的 GameWindow
        self.launched_new_process = None
        self._last_frame_digest = None
        self._still_since = None
        self._aspect_warned = None
        self._focus_at = 0.0
        self._focus_warn_at = 0.0

    def reload_config(self, cfg) -> None:
        self.cfg = cfg

    # ------------------------------------------------------------------ #
    # 会话与窗口
    # ------------------------------------------------------------------ #

    def _validate_profile(self):
        if get_ui_profile(self.cfg).name != "pc_1080":
            raise YaaGLError("ui_profile", tr("YaaGL 后端需要设置 ui_profile: pc_1080"))

    def _refresh_window(self):
        window = find_game_window()
        self._window = window
        return window

    def get_window_handle(self) -> int:
        with self._lock:
            window = self._refresh_window()
            return window.number if window else 0

    def is_game_running(self) -> bool:
        with self._lock:
            return bool(self._refresh_window() or find_game_pids())

    def start_game_process(self, *, deadline=None) -> bool:
        """确保 YaaGL 已启动、星铁窗口出现。已在运行则直接接管。"""
        with self._lock:
            ensure_supported_platform()
            self._validate_profile()
            if screen_recording_allowed() is False:
                raise YaaGLError("screen_capture_denied", tr(
                    "还没有「屏幕录制」权限，截不到游戏画面。请在 系统设置 › 隐私与安全性 › 屏幕录制 里勾选小助手，"
                    "然后完全退出并重新打开小助手"))
            if accessibility_allowed() is False:
                raise YaaGLError("accessibility_denied", tr(
                    "还没有「辅助功能」权限，无法把游戏窗口切到前台或发送键鼠操作。请在 系统设置 › 隐私与安全性 › "
                    "辅助功能 里勾选小助手，然后完全退出并重新打开小助手"))
            if self._refresh_window():
                self.launched_new_process = False
                self.log_info("已找到 YaaGL 中的星穹铁道窗口")
                return True
            if not launcher_running() and not find_game_pids():
                launch_yaagl(getattr(self.cfg, "yaagl_app_path", None))
                self.launched_new_process = True
                self.log_info("已在后台启动 YaaGL，请在其中确认开始游戏")
            else:
                self.launched_new_process = False
            if deadline is None:
                timeout = max(60.0, float(getattr(self.cfg, "start_game_timeout", 10)) * 60)
                deadline = time.monotonic() + timeout
            process_seen_at = None
            while True:
                pause_ctl.checkpoint()
                if self._refresh_window():
                    self.log_info("YaaGL 游戏窗口已就绪")
                    return True
                pids = find_game_pids()
                now = time.monotonic()
                if pids:
                    if process_seen_at is None:
                        process_seen_at = now
                elif process_seen_at is not None and now - process_seen_at > 10:
                    raise YaaGLError("game_exited", tr(
                        "YaaGL 中的星穹铁道进程已退出，请先手动启动一次游戏，确认能正常进入"))
                if now >= deadline:
                    raise YaaGLError("game_start_timeout", tr(
                        "等待 YaaGL 中的星穹铁道窗口超时。请确认 YaaGL 里已安装并启动游戏，且窗口未最小化"))
                time.sleep(min(_WINDOW_POLL_SECONDS, max(0.0, deadline - now)))

    def switch_to_game(self, force=False) -> bool:
        with self._lock:
            window = self._refresh_window()
            if not window:
                self.log_debug("YaaGL 游戏窗口未找到")
                return False
            if focus_game_window(window):
                self.log_debug("已将 YaaGL 游戏窗口切到前台")
                return True
            self.log_warning("无法把 YaaGL 游戏窗口切到前台，请在 系统设置 › 隐私与安全性 › 辅助功能 里勾选小助手后重启")
            return False

    # ------------------------------------------------------------------ #
    # 截图
    # ------------------------------------------------------------------ #

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True, fresh=False,
                      health_deadline=None, capture_deadline=None, keep_focus=True) -> FrameCapture:
        with self._lock:
            graphics = core()
            window = self._window
            windows = graphics.onscreen_windows()
            front = graphics.frontmost_number(windows)
            if window is None or not any(w["num"] == window.number for w in windows):
                window = self._refresh_window()
            if window is None:
                raise YaaGLError("window_missing", tr(
                    "找不到 YaaGL 的游戏窗口，游戏可能已退出或被最小化"))
            if keep_focus and front != window.number:
                self._restore_focus(window)
            png = graphics.capture_window_png(window.number)
            image = self._decode(png)
            if image is None or _image_is_black(image):
                # 兜底方案 1：单窗口抓取黑屏时按窗口边界截全屏区域，要求游戏在前台无遮挡。
                png = graphics.capture_region_png(window.bounds)
                image = self._decode(png)
            if image is None:
                raise YaaGLError("screenshot_failed", tr(
                    "YaaGL 游戏截图失败。请确认已开启「屏幕录制」权限，且游戏窗口未最小化"))

            # YAAGL 窗口带 macOS 标题栏，游戏画面 16:9 贴窗口底部。先裁掉顶部标题栏，
            # 否则整帧缩放到 1920×1080 后画面下移变形，界面识别永远失败、任务不会发出任何操作。
            width, height = image.size
            title_bar_px = title_bar_pixels(width, height)
            if title_bar_px:
                image = image.crop((0, title_bar_px, width, height))
            self._check_still(image, window)

            width, height = image.size
            target_ratio = RESOLUTION[0] / RESOLUTION[1]
            if not height or abs(width / height - target_ratio) > _ASPECT_TOLERANCE:
                if self._aspect_warned != (width, height):
                    self._aspect_warned = (width, height)
                    self.log_warning(f"YaaGL 游戏画面为 {width}×{height}，建议在游戏内设置为 1920×1080 窗口模式")
            else:
                self._aspect_warned = None
            image = image.resize(RESOLUTION, Image.Resampling.BILINEAR)

            # 截图为物理像素，点击与窗口边界使用 macOS 逻辑点；比例换算避免 Retina 偏移。
            scale = RESOLUTION[0] / window.width if window.width else 1.0
            x1 = int(RESOLUTION[0] * crop[0])
            y1 = int(RESOLUTION[1] * crop[1])
            x2 = int(RESOLUTION[0] * (crop[0] + crop[2]))
            y2 = int(RESOLUTION[1] * (crop[1] + crop[3]))
            image = image.crop((x1, y1, x2, y2))
            # 点击坐标同样要跳过标题栏：窗口原点在标题栏左上角，游戏内容从标题栏下方开始。
            title_bar = title_bar_pixels(window.width, window.height)
            content_h_pt = window.height - title_bar
            pos = (window.x + window.width * crop[0], window.y + title_bar + content_h_pt * crop[1],
                   x2 - x1, y2 - y1)
            return image, pos, scale

    def _restore_focus(self, window):
        now = time.monotonic()
        if now - self._focus_at < _FOCUS_GUARD_SECONDS:
            return False
        self._focus_at = now
        if focus_game_window(window):
            self.log_debug("已将 YaaGL 游戏窗口带回前台")
            return True
        if now - self._focus_warn_at > _FOCUS_WARN_SECONDS:
            self._focus_warn_at = now
            self.log_warning("无法把游戏窗口切到前台，请在 系统设置 › 隐私与安全性 › 辅助功能 里勾选小助手后重启")
        return False

    @staticmethod
    def _decode(png):
        if not png:
            return None
        try:
            image = Image.open(io.BytesIO(png))
            image.load()
            return image
        except Exception:
            return None

    def _check_still(self, image, window):
        """画面长时间纹丝不动多半是窗口被最小化后系统只回缓存帧，提醒检查权限与窗口状态。"""
        digest = image.resize((32, 18)).tobytes()
        now = time.monotonic()
        if digest != self._last_frame_digest:
            self._last_frame_digest, self._still_since = digest, now
        elif self._still_since is not None and now - self._still_since > _STILL_WARN_SECONDS:
            self.log_warning("YaaGL 游戏画面长时间没有变化，请确认窗口可见、屏幕录制权限已开启")

    def capture_error_frame(self, timeout=2.0) -> FrameCapture:
        if not self._lock.acquire(timeout=max(0.0, timeout)):
            return False
        try:
            # 失败留证不该打断用户正在用的其他窗口。
            return self.capture_frame(keep_focus=False)
        except YaaGLError:
            return False
        finally:
            self._lock.release()

    # ------------------------------------------------------------------ #
    # 生命周期与杂项
    # ------------------------------------------------------------------ #

    def stop_game(self) -> bool:
        with self._lock:
            pids = [self._window.pid] if self._window else []
            pids += [pid for pid in find_game_pids() if pid not in pids]
            if not pids:
                return True
            try:
                for pid in pids:
                    terminate_process_tree(pid)
            except YaaGLError as error:
                self.log_error(str(error))
                return False
            self.log_info("已结束 YaaGL 中的星穹铁道进程")
            self._window = None
            return True

    def finish_run(self, *, graceful=True) -> bool:
        """一轮任务结束只清缓存，不关游戏，下次直接接管。"""
        with self._lock:
            self.close()
        return True

    def close(self):
        with self._lock:
            if self._input is not None:
                try:
                    self._input.close()
                finally:
                    self._input = None
            self._window = None
            self._last_frame_digest = None
            self._still_since = None
            self._focus_at = self._focus_warn_at = 0.0

    def get_resolution(self):
        with self._lock:
            return RESOLUTION

    def get_input_handler(self):
        from module.automation.yaagl_input import YaaglInput
        with self._lock:
            if self._input is None:
                self._input = YaaglInput(self.logger)
            return self._input

    def copy(self, text: str):
        process = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
        process.communicate(text.encode("utf-8"))

    def describe_startup_error(self, error):
        code = getattr(error, "code", None)
        if code == "game_start_timeout":
            return YaaGLError(code, tr(
                "等待 YaaGL 中的星穹铁道启动超时，请检查 YaaGL 是否需要登录、更新或弹窗确认"))
        return error
