"""SDK 窗口的退出确认恢复；诊断帧不交给普通任务识别，也不放开普通输入。"""
import time

import numpy as np

from module.automation.input_base import begin_input_dispatch, input_deadline, observe_input_dispatch
from module.game.adb_transport import AdbError, RESOLUTION
from utils.pause import pause_ctl


def exit_cancel_point(image):
    from module.ocr import ocr

    left, top, right, bottom = 256, 144, 1024, 576
    lines = ocr.recognize_multi_lines(np.asarray(image.crop((left, top, right, bottom)))) or ()
    texts = {}
    for box, (text, confidence) in lines:
        if confidence < 0.65:
            continue
        name = "".join(text.split()).strip("？?！!。")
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


class SdkExitRecovery:
    def __init__(self):
        self.window = None
        self.deadline = 0.0
        self.next_probe = 0.0
        self.attempts = 0
        self.last_seq = -1
        self.recognized = False
        self.pending = False

    def recover(self, controller, deadline):
        window = controller._sdk_window_event
        if window is None:
            return
        key = window.get("event_seq")
        now = time.monotonic()
        if key != self.window:
            self.window, self.deadline = key, now + 15
            self.next_probe, self.attempts, self.last_seq = 0.0, 0, -1
            self.recognized, self.pending = False, False
        deadline = min(deadline, self.deadline, input_deadline.get() or float("inf"))
        while controller._sdk_window and time.monotonic() < deadline:
            pause_ctl.checkpoint()
            controller._poll_events(force=True, timeout=min(2, max(0.01, deadline - time.monotonic())))
            if not controller._sdk_window or controller._sdk_window_event.get("event_seq") != key:
                return
            if time.monotonic() < self.next_probe or self.attempts >= 3:
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
                continue
            self.next_probe = time.monotonic() + 1
            try:
                status, _ = controller._call("status", timeout=min(2, max(0.01, deadline - time.monotonic())))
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
                captured = controller._capture_virtual((0, 0, *RESOLUTION), False, deadline=deadline,
                                                        min_seq=minimum, after_input=False)
                if not captured:
                    return
                seq, image = captured
                self.last_seq = seq
                point = exit_cancel_point(image)
                pause_ctl.checkpoint()
                if point is None:
                    return  # 允许短暂漏读；下一次取帧沿用同一轮次数和时限。
                self.recognized = True
                controller._poll_events(force=True, timeout=min(2, max(0.01, deadline - time.monotonic())))
                pause_ctl.checkpoint()
                if not controller._sdk_window or controller._sdk_window_event.get("event_seq") != key:
                    return
                if time.monotonic() >= deadline:
                    break
                self.attempts += 1
                # 设备端在输入锁内复核原 Activity、任务、弹窗轮次和同一截止时间。
                with observe_input_dispatch(lambda _: None, deadline=deadline):
                    pause_ctl.checkpoint()
                    if not begin_input_dispatch(time.monotonic()):
                        break
                    self.pending = True
                    response, _ = controller._call("cancel_sdk_exit", timeout=min(4, max(0.01, deadline - time.monotonic())),
                        display_id=controller.display_id, task_id=task["task_id"], activity=activity,
                        sdk_window_since_ms=since, frame_seq=seq, attempt_id=self.attempts, x=point[0], y=point[1],
                        deadline_ms=device_ms + int(max(0, deadline - received_at) * 1000))
                report = response.get("recovery") or {}
                if report.get("attempted"):
                    controller._input_ns = response["input_ns"]
                    controller._min_seq = max(controller._min_seq, seq + 1)
                    controller.log_info(f"检测到游戏退出确认，已尝试取消（{self.attempts}/3）")
                else:
                    controller.log_debug(f"游戏退出确认暂不取消：{report.get('status')}")
            except AdbError as error:
                if controller._failure is not None or error.code not in ("timeout", "frame_timeout", "frame_clock_unavailable"):
                    raise
                controller.log_debug(f"游戏退出确认画面暂不可用：{error}")
            except Exception as error:
                controller.log_debug(f"游戏退出确认暂未识别：{error}")
            finally:
                # 回执迟到或缺失时也先等待；重新 OCR 确认弹窗仍在后才允许补点。
                self.next_probe = time.monotonic() + 1
        pause_ctl.checkpoint()
        if controller._sdk_window and self.recognized and time.monotonic() >= deadline:
            raise AdbError("manual_action_required", "游戏退出确认未能自动取消，任务已中断，请取消退出后重新运行")

    def confirm_frame(self, controller):
        if self.pending:
            self.pending = False
            controller.log_info("游戏退出确认已关闭，游戏画面恢复，继续运行")
