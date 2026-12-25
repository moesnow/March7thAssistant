"""PlayCover 控制器：在 Apple Silicon Mac 上通过 MaaTools 截图和触摸 iOS 版星铁，复用 touch_720 任务流。"""
from threading import RLock
import subprocess
import sys
import time
import zlib

from PIL import Image

from module.config.platform import get_ui_profile
from module.game.adb import _pixel_crop
from module.game.base import FrameCapture, GameControllerBase
from module.game.playcover_transport import (
    DEFAULT_PORT, GAME_BUNDLES, TOUCH_DOWN, TOUCH_MOVE, TOUCH_UP, MaaToolsClient, PlayCoverError,
    ensure_supported_platform, find_game_pid, game_window_onscreen, installed_game_bundles,
    launch_game, read_game_settings,
)
from module.localization import tr
from utils.pause import pause_ctl


RESOLUTION = (1280, 720)
PC_RESOLUTION = (1920, 1080)
_TAP_MS = 50
_SWIPE_STEP_MS = 16
_CONNECT_TIMEOUT = 3.0
_CAPTURE_TIMEOUT = 4.0
# 外层截图时限已到（例如 screenshot_retry_timeout(0) 只取一次）时，仍保留一次这么长的取帧。
_MIN_CAPTURE_SECONDS = 1.0
# 抬起触点不受操作时限限制，单独给一个短时限。
_RELEASE_TIMEOUT = 1.0
_PORT_POLL_SECONDS = 1.0
# 游戏进程出现后仍等不到 MaaTools 端口，多半是 PlayCover 版本或设置不对。
_PORT_AFTER_PROCESS_SECONDS = 90.0
# 进程出现后又消失这么久，判定为启动时闪退。
_PROCESS_LOST_SECONDS = 10.0
# 窗口最小化后 MaaTools 一直返回最后一帧，点击也会被丢弃；画面静止这么久才查询窗口状态，避免频繁调用系统接口。
_STILL_FRAME_SECONDS = 5.0
_WINDOW_CHECK_INTERVAL = 2.0
_STOP_WAIT_SECONDS = 10.0


def _crop_pixels(crop, resolution):
    if resolution == RESOLUTION:
        return _pixel_crop(crop)
    x, y, w, h = crop
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
        raise ValueError("无效的截图裁剪区域")
    width, height = resolution
    left, top = int(x * width), int(y * height)
    right, bottom = min(width, int((x + w) * width)), min(height, int((y + h) * height))
    if right <= left or bottom <= top:
        raise ValueError("截图裁剪区域不足一个像素")
    return left, top, right - left, bottom - top


def resolve_game_bundle():
    """自动判断要操作的星铁客户端：优先用正在运行的，否则用 PlayCover 中唯一安装的那个。"""
    running = [bundle for bundle in GAME_BUNDLES if find_game_pid(bundle) is not None]
    if len(running) == 1:
        return running[0]
    installed = installed_game_bundles()
    if not running and len(installed) == 1:
        return installed[0]
    if not running and not installed:
        raise PlayCoverError("game_not_installed", tr("PlayCover 中没有安装星穹铁道，请先在 PlayCover 中安装并运行一次游戏"))
    raise PlayCoverError("game_ambiguous", tr(
        "PlayCover 中同时安装了国服和国际服的星穹铁道，无法判断要运行哪一个。请先只打开要运行的那一个，再启动小助手"
    ))


def game_port(bundle_id):
    """PlayCover 为该游戏保存的 MaaTools 端口。读不到设置时按默认端口连接。"""
    settings = read_game_settings(bundle_id)
    if settings is not None and not settings.maa_tools:
        raise PlayCoverError("maatools_disabled", tr(
            "PlayCover 中没有为星穹铁道开启 MaaTools。请在 PlayCover 中打开游戏设置，开启 MaaTools 后重新启动游戏"
        ))
    return settings.port if settings is not None else DEFAULT_PORT


def open_game_client(port, bundle_id, *, deadline):
    """连接 MaaTools 并确认端口上是这个游戏、画面是 16:9。返回 (client, (width, height), version)。"""
    client = MaaToolsClient(port, timeout=_CONNECT_TIMEOUT)
    try:
        client.connect(deadline=deadline)
        running = client.bundle_id(deadline=deadline)
        if running != bundle_id:
            raise PlayCoverError("bundle_mismatch", tr(
                "MaaTools 端口 {port} 上运行的是 {running}，不是星穹铁道（{bundle}）。请先关闭该应用，或在 PlayCover 中为它设置其他 MaaTools 端口"
            ).format(port=port, running=running or "?", bundle=bundle_id))
        width, height = client.size(deadline=deadline)
        if width * 9 != height * 16:
            raise PlayCoverError("resolution", tr(
                "PlayCover 中的游戏分辨率为 {width}×{height}，需要 16:9。请在 PlayCover 的游戏设置中选择 1280×720 后重启游戏"
            ).format(width=width, height=height))
        version = client.version(deadline=deadline)
    except BaseException:
        client.close()
        raise
    return client, (width, height), version


class PlayCoverGameController(GameControllerBase):
    def __init__(self, cfg, logger=None):
        super().__init__(logger=logger)
        self.cfg = cfg
        self._lock = RLock()
        self._client = None
        self._input = None
        self._reset_session()

    def _reset_session(self):
        self._bundle_id = None
        self._size = None
        self._started = False
        self._pid = None
        self._pointer_down = False
        self._last_point = (0.0, 0.0)
        self._last_digest = None
        self._still_since = None
        self._next_window_check = 0.0

    @property
    def bundle_id(self):
        return self._bundle_id

    def _is_pc_ui(self) -> bool:
        return get_ui_profile(self.cfg).name == "pc_1080"

    def _target_resolution(self):
        return PC_RESOLUTION if self._is_pc_ui() else RESOLUTION

    def _connect(self, port, bundle_id, *, deadline=None):
        deadline = time.monotonic() + _CONNECT_TIMEOUT if deadline is None else deadline
        client, (width, height), version = open_game_client(port, bundle_id, deadline=deadline)
        target = self._target_resolution()
        if (width, height) != target:
            if target == RESOLUTION:
                self.log_warning(f"PlayCover 游戏分辨率为 {width}×{height}，截图会缩放到 1280×720，建议在 PlayCover 中设为 1280×720")
            else:
                self.log_warning(
                    f"PlayCover 游戏分辨率为 {width}×{height}，截图会缩放到 {target[0]}×{target[1]}，建议在 PlayCover 中设为 {target[0]}×{target[1]}"
                )
        self.log_debug(f"MaaTools 已连接：协议版本 {version}，端口 {port}，{bundle_id} {width}×{height}")
        return client, (width, height)

    def _validate_profile(self):
        if get_ui_profile(self.cfg).name not in ("touch_720", "pc_1080"):
            raise PlayCoverError("ui_profile", tr("PlayCover 后端需要设置 ui_profile: touch_720"))

    def start_game_process(self, *, deadline=None) -> bool:
        """连接正在运行的游戏，未运行时在后台启动并等待 MaaTools 端口就绪。"""
        with self._lock:
            ensure_supported_platform()
            self._validate_profile()
            if self._client is not None and self._client.connected:
                return True
            bundle_id = resolve_game_bundle()
            port = game_port(bundle_id)
            if deadline is None:
                deadline = time.monotonic() + max(60.0, float(getattr(self.cfg, "start_game_timeout", 10)) * 60)
            launched = False
            process_seen_at = None
            process_lost_at = None
            while True:
                pause_ctl.checkpoint()
                try:
                    self._client, self._size = self._connect(port, bundle_id)
                    break
                except PlayCoverError as error:
                    # 端口还没开，或游戏刚开端口、初始化较慢，没在单次时限内完成握手和查询：在启动时限内继续等待。
                    if error.code not in {"not_listening", "timeout"}:
                        raise
                    if error.code == "timeout":
                        self.log_debug(f"等待 MaaTools 就绪：{error}")
                now = time.monotonic()
                pid = find_game_pid(bundle_id)
                if pid is None:
                    if not launched:
                        launch_game(bundle_id)
                        launched = True
                        self.log_info("已在后台启动 PlayCover 中的星穹铁道，等待 MaaTools 就绪")
                    elif process_seen_at is not None:
                        if process_lost_at is None:
                            process_lost_at = now
                        if now - process_lost_at >= _PROCESS_LOST_SECONDS:
                            raise PlayCoverError("game_exited", tr(
                                "星穹铁道启动后又退出了。请先在 PlayCover 中手动启动一次游戏，确认可以正常进入"
                            ))
                else:
                    process_lost_at = None
                    if process_seen_at is None:
                        process_seen_at = now
                    if now - process_seen_at >= _PORT_AFTER_PROCESS_SECONDS:
                        raise PlayCoverError("maatools_unavailable", tr(
                            "游戏已经运行，但连不上 MaaTools 端口 {port}。请确认安装的是带 MaaTools 的 PlayCover 版本，并在游戏设置中开启了 MaaTools"
                        ).format(port=port))
                if now >= deadline:
                    raise PlayCoverError("game_start_timeout", tr("等待 PlayCover 中的星穹铁道启动超时"))
                time.sleep(min(_PORT_POLL_SECONDS, max(0.0, deadline - now)))
            self._bundle_id = bundle_id
            self._started = True
            self._pid = find_game_pid(bundle_id)
            return True

    def _ensure_client(self, deadline=None):
        # 游戏退出或闪退时系统会关闭连接，先确认对端仍在，避免向已关闭的连接写入。
        if self._client is not None and self._client.connected and not self._client.peer_closed():
            return self._client
        if not self._started:
            raise PlayCoverError("not_connected", tr("PlayCover 会话尚未启动，请先启动游戏"))
        # 单次读写失败后连接作废。游戏仍在时重连一次，端口关闭或握手不对就交给任务的错误处理；
        # 时限内没有完成的重连抛出 timeout，由调用方决定稍后重试还是按未送达处理。
        bundle_id = self._bundle_id
        try:
            self._client, self._size = self._connect(game_port(bundle_id), bundle_id, deadline=deadline)
        except PlayCoverError as error:
            if error.code in {"not_listening", "handshake"}:
                raise PlayCoverError("disconnected", tr(
                    "与 PlayCover 中游戏的连接已断开，游戏可能已退出或闪退"
                )) from error
            raise
        self._pid = find_game_pid(bundle_id) or self._pid
        self.log_info("已重新连接 PlayCover 中的游戏")
        return self._client

    def _check_window(self, digest, now):
        """画面持续静止时确认窗口仍在屏幕上；最小化或隐藏时 MaaTools 会一直返回旧画面。"""
        if digest != self._last_digest:
            self._last_digest, self._still_since = digest, now
            return
        if now - self._still_since < _STILL_FRAME_SECONDS or now < self._next_window_check:
            return
        self._next_window_check = now + _WINDOW_CHECK_INTERVAL
        if game_window_onscreen(self._pid) is False:
            raise PlayCoverError("window_hidden", tr(
                "星穹铁道的窗口被最小化或隐藏了，PlayCover 在这种状态下不会更新画面，也收不到点击。"
                "请还原游戏窗口后重试；运行时窗口可以被其他窗口挡住或放在其他屏幕上，但不要最小化"
            ))

    def _read_frame(self, client, deadline, target=None):
        target = self._target_resolution() if target is None else target
        width, height = self._size
        data = client.screencap(width, height, deadline=deadline)
        if data is None:
            return None, None
        image = Image.frombytes("RGB", (width, height), bytes(data), "raw", "RGBX")
        if (width, height) != target:
            image = image.resize(target, Image.Resampling.BILINEAR)
        return image, zlib.crc32(data)

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True, fresh=False, health_deadline=None,
                      capture_deadline=None) -> FrameCapture:
        """取一帧游戏画面。

        本次取帧（含断线后的一次重连和重取）共用一个截止时间。capture_deadline 是外层重试的截止时间，
        已到期时仍保留一次短时取帧，只是不再重试。暂时取不到画面，或连接、读取没在本次时限内完成时返回 False，
        交给外层在截图时限内重试；端口关闭等重连失败、窗口最小化等无法继续的情况抛出 PlayCoverError。
        """
        with self._lock:
            target = self._target_resolution()
            pixels = _crop_pixels(crop, target)
            now = time.monotonic()
            if health_deadline is not None and now >= health_deadline:
                return False
            limits = [value for value in (capture_deadline, health_deadline) if value is not None]
            attempt = _CAPTURE_TIMEOUT if not limits else min(
                _CAPTURE_TIMEOUT, max(_MIN_CAPTURE_SECONDS, min(limits) - now))
            deadline = now + attempt
            pause_ctl.check_stop()
            try:
                client = self._ensure_client(deadline)
                try:
                    image, digest = self._read_frame(client, deadline, target=target)
                except PlayCoverError as error:
                    if error.code != "disconnected":
                        raise
                    self.log_debug(f"MaaTools 取帧失败，尝试重新连接：{error}")
                    client = self._ensure_client(deadline)
                    image, digest = self._read_frame(client, deadline, target=target)
            except PlayCoverError as error:
                if error.code != "timeout":
                    raise
                # 游戏加载或卡顿时本次没能连上或读完，连接已作废；下次取帧会重新连接。
                # 持续无响应时由外层报告截图超时，端口确实关闭时由重连报告连接断开。
                self.log_debug(f"MaaTools 取帧超时：{error}")
                return False
            if image is None:
                return False
            self._check_window(digest, time.monotonic())
            x, y, w, h = pixels
            if pixels != (0, 0, *target):
                image = image.crop((x, y, x + w, y + h))
            return image, pixels, 1

    def screenshot_bgr(self):
        """截取完整画面并转为 OpenCV BGR 数组；取帧失败时返回 None。"""
        import cv2
        import numpy as np

        result = self.capture_frame(prefer_frame=False)
        if not result:
            return None
        image, _, _ = result
        return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)

    def capture_error_frame(self, timeout=2.0) -> FrameCapture:
        """限时读取报错现场整帧，不重连、不检查窗口，也不发送输入。"""
        deadline = time.monotonic() + max(0.1, timeout)
        if not self._lock.acquire(timeout=max(0.0, timeout)):
            return False
        try:
            if self._client is None or not self._client.connected or self._size is None:
                return False
            target = self._target_resolution()
            image, _ = self._read_frame(self._client, deadline, target=target)
            return (image, (0, 0, *target), 1) if image is not None else False
        except PlayCoverError:
            return False
        finally:
            self._lock.release()

    def _device_point(self, x, y):
        width, height = self._size
        target_w, target_h = self._target_resolution()
        if not (0 <= x <= target_w and 0 <= y <= target_h):
            raise ValueError(f"触摸坐标超出 {target_w}×{target_h} 画面")
        return x * width / target_w, y * height / target_h

    def send_touch(self, phase, x, y, contact=0, *, sync=False, timeout=4.0) -> bool:
        """发送单次触控事件（支持多指编号）；抬起触点在未连接时静默返回 False。"""
        from module.automation.input_base import begin_input_dispatch

        with self._lock:
            deadline = time.monotonic() + max(0.1, float(timeout))
            if phase == TOUCH_UP:
                client = self._client
                if client is None or not client.connected or self._size is None:
                    return False
                try:
                    tx, ty = self._device_point(x, y)
                    client.touch(phase, tx, ty, contact=contact, deadline=time.monotonic() + _RELEASE_TIMEOUT)
                    if sync:
                        client.sync(deadline=time.monotonic() + _RELEASE_TIMEOUT)
                    return True
                except PlayCoverError as error:
                    if error.code not in {"disconnected", "timeout"}:
                        raise
                    self.log_debug(f"PlayCover 抬起触点未确认送达：contact={contact} error={error}")
                    return False
            try:
                client = self._ensure_client(deadline)
            except PlayCoverError as error:
                if error.code != "timeout":
                    raise
                self.log_debug(f"PlayCover 重新连接超时，本次触摸未发送：phase={phase} contact={contact} error={error}")
                return False
            pause_ctl.check_stop()
            if not begin_input_dispatch(time.monotonic()):
                return False
            try:
                tx, ty = self._device_point(x, y)
                client.touch(phase, tx, ty, contact=contact, deadline=deadline)
                if sync:
                    client.sync(deadline=max(deadline, time.monotonic() + _RELEASE_TIMEOUT))
                return True
            except PlayCoverError as error:
                if error.code not in {"disconnected", "timeout"}:
                    raise
                self.log_debug(f"PlayCover 触摸未确认送达：phase={phase} contact={contact} error={error}")
                return False

    def _touch(self, client, phase, x, y, deadline):
        client.touch(phase, *self._device_point(x, y), deadline=deadline)

    def _swipe(self, client, points, duration_ms, hold_end_ms, deadline):
        """按下、分段移动、停留后抬起。每段移动前检查停止和操作时限，中断时只抬起触点并返回 False。"""
        from module.automation.input_base import input_deadline, input_deadline_reached

        lengths = [((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 for (x1, y1), (x2, y2) in zip(points, points[1:])]
        total = sum(lengths)

        def point_at(fraction):
            remaining = fraction * total
            for (start, end), length in zip(zip(points, points[1:]), lengths):
                if length > 0 and remaining <= length:
                    ratio = remaining / length
                    return start[0] + (end[0] - start[0]) * ratio, start[1] + (end[1] - start[1]) * ratio
                remaining -= length
            return points[-1]

        def interrupted():
            pause_ctl.check_stop()
            if input_deadline_reached(time.monotonic()):
                self.log_debug("PlayCover 滑动超过操作时限，已中止并抬起触点")
                return True
            return False

        steps = max(1, round(duration_ms / _SWIPE_STEP_MS))
        started = time.monotonic()
        current = points[0]
        self._touch(client, TOUCH_DOWN, *current, deadline)
        self._pointer_down, self._last_point = True, current
        try:
            for index in range(1, steps + 1):
                delay = started + duration_ms / 1000 * index / steps - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                if interrupted():
                    return False
                current = point_at(index / steps)
                self._touch(client, TOUCH_MOVE, *current, deadline)
                self._last_point = current
            if hold_end_ms > 0:
                hold_until = time.monotonic() + hold_end_ms / 1000
                operation_deadline = input_deadline.get()
                if operation_deadline is not None and operation_deadline < hold_until:
                    time.sleep(max(0.0, operation_deadline - time.monotonic()))
                    self.log_debug("PlayCover 滑动末尾停留超过操作时限，已中止并抬起触点")
                    return False
                time.sleep(hold_end_ms / 1000)
            return not interrupted()
        finally:
            self._release(client)

    def _release(self, client):
        """抬起已按下的触点。抬起不受操作时限限制，另给一个短时限。"""
        if not self._pointer_down:
            return
        self._pointer_down = False
        if client.connected:
            self._touch(client, TOUCH_UP, *self._last_point, time.monotonic() + _RELEASE_TIMEOUT)

    def send_input(self, command, *, timeout=4, **params):
        """与 AdbInput 共用的输入接口：tap、touch（down/move/up）、swipe。

        TUCH 没有应答。发送后用一次有应答的请求确认服务端已收到，确认后返回 True；
        发送或确认失败返回 False，不重发，是否生效交给上层通过后续画面确认。
        """
        from module.automation.input_base import begin_input_dispatch

        with self._lock:
            action = params.get("action")
            if command not in ("tap", "swipe") and not (command == "touch" and action in ("down", "move", "up")):
                raise PlayCoverError("unsupported", tr("PlayCover 后端不支持该操作：{command}").format(command=command))
            if action in ("up", "move") and not self._pointer_down:
                return False
            deadline = time.monotonic() + timeout
            if action == "up":
                # 触点已按下时总要尝试抬起，不受停止请求和操作时限限制。
                client = self._client
                try:
                    if client is None or not client.connected:
                        return False
                    self._release(client)
                    client.sync(deadline=time.monotonic() + _RELEASE_TIMEOUT)
                    return True
                except PlayCoverError as error:
                    if error.code not in {"disconnected", "timeout"}:
                        raise
                    self.log_debug(f"PlayCover 抬起触点未确认送达：{error}")
                    return False
                finally:
                    self._pointer_down = False
            # 端口关闭等重连失败说明游戏已退出，直接报告；重连超时，或已有连接上的发送、确认失败按未送达处理。
            try:
                client = self._ensure_client(deadline)
            except PlayCoverError as error:
                if error.code != "timeout":
                    raise
                self.log_debug(f"PlayCover 重新连接超时，本次输入未发送：command={command} action={action} error={error}")
                return False
            pause_ctl.check_stop()
            if not begin_input_dispatch(time.monotonic()):
                return False
            try:
                if command == "tap":
                    x, y = params["x"], params["y"]
                    self._touch(client, TOUCH_DOWN, x, y, deadline)
                    self._pointer_down, self._last_point = True, (x, y)
                    try:
                        time.sleep(_TAP_MS / 1000)
                    finally:
                        self._release(client)
                elif command == "touch":
                    x, y = params["x"], params["y"]
                    self._touch(client, TOUCH_DOWN if action == "down" else TOUCH_MOVE, x, y, deadline)
                    self._pointer_down, self._last_point = True, (x, y)
                else:
                    points = [tuple(map(float, point)) for point in params["points"]]
                    if len(points) < 2:
                        raise ValueError("滑动至少需要两个点")
                    for point in points:
                        self._device_point(*point)
                    if not self._swipe(client, points, params.get("duration_ms", 0), params.get("hold_end_ms", 0),
                                       deadline):
                        return False
                client.sync(deadline=max(deadline, time.monotonic() + _RELEASE_TIMEOUT))
                return True
            except PlayCoverError as error:
                if error.code not in {"disconnected", "timeout"}:
                    raise
                # 无法确认服务端收到。不重发，由上层重新截图后再决定；下次取帧会重连或报告游戏已退出。
                self._pointer_down = False
                self.log_debug(f"PlayCover 输入未确认送达：command={command} action={action} error={error}")
                return False

    def describe_startup_error(self, error):
        """启动等待复用安卓的标题页识别；把其中针对安卓设备的排查说明换成 PlayCover 的。"""
        code = getattr(error, "code", None)
        if code == "touch_unresponsive":
            message = tr("已连续多次点按标题界面仍无响应，请检查游戏是否有弹窗挡住画面，并确认 PlayCover 中该游戏的键位映射已关闭")
        elif code == "display_scale_abnormal":
            message = tr("检测到游戏已进入标题画面，但画面存在缩放或模糊，导致无法识别「点击进入」。"
                         "请在 PlayCover 的游戏设置中把分辨率设为 1280×720 后重启游戏")
        elif code == "game_start_timeout":
            message = tr("PlayCover 中的星穹铁道启动超时，请在游戏窗口中检查是否需要登录或更新游戏")
        else:
            return error
        return PlayCoverError(code, message)

    def is_game_running(self) -> bool:
        with self._lock:
            if self._client is not None and self._client.connected:
                return True
            return any(find_game_pid(bundle) is not None for bundle in GAME_BUNDLES)

    def switch_to_game(self) -> bool:
        # 触摸在游戏进程内完成，不需要也不应把窗口切到前台打扰用户。
        return self.is_game_running()

    def stop_game(self) -> bool:
        """让游戏自行退出，超时后结束进程。"""
        import psutil

        with self._lock:
            bundle_id = self._bundle_id
            requested = False
            try:
                if self._client is not None and self._client.connected:
                    try:
                        self._client.terminate()
                        requested = True
                    except PlayCoverError as error:
                        self.log_debug(f"MaaTools 结束游戏失败：{error}")
            finally:
                self.close()
            # 会话未建立时（例如完成后操作单独关闭游戏）关闭正在运行的那个星铁。
            pid = None
            for bundle in (bundle_id,) if bundle_id else GAME_BUNDLES:
                pid = find_game_pid(bundle)
                if pid is not None:
                    break
            if pid is None:
                return True
            try:
                process = psutil.Process(pid)
                try:
                    if not requested:
                        raise psutil.TimeoutExpired(0)
                    process.wait(_STOP_WAIT_SECONDS)
                except psutil.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(5)
                    except psutil.TimeoutExpired:
                        process.kill()
                        process.wait(5)
            except psutil.NoSuchProcess:
                pass
            except (psutil.Error, OSError) as error:
                self.log_error(f"结束 PlayCover 中的游戏失败：{error}")
                return False
            self.log_info("已关闭 PlayCover 中的星穹铁道")
            return True

    def finish_run(self, *, graceful=True) -> bool:
        """一轮任务结束时只断开 MaaTools，保留游戏，下次运行直接接管。"""
        self.close()
        return True

    def close(self):
        with self._lock:
            try:
                if self._client is not None:
                    self._client.close()
            finally:
                self._client = None
                self._reset_session()

    def get_resolution(self):
        return self._target_resolution()

    def get_window_handle(self) -> int:
        return 0

    def get_input_handler(self):
        from module.automation.playcover_input import PlayCoverInput, PlayCoverPCInput

        with self._lock:
            target_cls = PlayCoverPCInput if self._is_pc_ui() else PlayCoverInput
            if not isinstance(self._input, target_cls):
                if self._input is not None:
                    self._input.close()
                self._input = target_cls(self, self.logger) if target_cls is PlayCoverPCInput else target_cls(self)
            return self._input

    def copy(self, text: str):
        if self._is_pc_ui() and sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=str(text).encode("utf-8"), check=False)
            return
        raise PlayCoverError("unsupported", tr("PlayCover 后端暂不支持复制文本"))
