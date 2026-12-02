"""云 App 排队的只读进度日志；不解析费用，也不参与输入和等待期限。"""
import re
import time

from module.logger import log
from utils.pause import RunStopRequested, pause_ctl


_CHANGE_INTERVAL = 10
_HEARTBEAT_INTERVAL = 60
_FRESH_SECONDS = 5
_ADVERTISING = ("购买", "充值", "礼包", "去加速", "开通", "边排边看")
_LABELS = {"预计等待时间", "预估排队时间", "排队人数", "当前排队人数", "排队中", "正在排队"}


def _progress_text(rows):
    """按已见过的队列面板定位文字，未知格式保留原文，不将格式作为成功条件。"""
    parts = []
    for row in sorted(rows, key=lambda item: (item.top, item.left)):
        if not isinstance(row.text, str):
            continue
        text = re.sub(r"\s+", "", row.text).strip(".。·…")
        if not text or any(word in text for word in _ADVERTISING):
            continue
        x, _ = row.point
        in_details = 360 <= x <= 880 and 235 <= row.top <= 440
        # 部分布局把排队人数放在上方，带明确名称时也保留。
        position = (300 <= x <= 980 and 120 <= row.top <= 440
                    and any(word in text for word in ("前方", "前面", "排队人数", "排队位置")))
        if in_details or position:
            parts.append(re.sub(r"(?<=\d)[~～－—–-](?=\d)", "～", text))
    parts = list(dict.fromkeys(parts))
    if not parts or all(part in _LABELS for part in parts):
        return None
    return "，".join(parts)[:160]


class CloudQueueProgress:
    def __init__(self, on_progress=None):
        # on_progress(progress)：播报新进度时同时交给界面，例如安卓 App 首页。
        self.on_progress = on_progress
        self.last_progress = None
        self.last_seen = None
        self.seen_at = None
        self.reported_at = time.monotonic()
        self.pending = None
        self.pending_reads = 0

    def _report(self, progress, now):
        self.last_progress = progress
        self.reported_at = now
        self.pending = None
        self.pending_reads = 0
        log.info(f"ADB 云 App 排队进度：{progress}")
        if self.on_progress is not None:
            self.on_progress(progress)

    def _heartbeat(self, now):
        if now - self.reported_at < _HEARTBEAT_INTERVAL:
            return
        self.reported_at = now
        if (self.last_progress and self.last_seen == self.last_progress
                and self.seen_at is not None and now - self.seen_at <= _FRESH_SECONDS):
            log.info(f"ADB 云 App 仍在排队：{self.last_progress}")
        else:
            log.info("ADB 云 App 仍在排队，等待进度更新")

    def observe(self, rows):
        try:
            pause_ctl.check_stop()
            now = time.monotonic()
            progress = _progress_text(rows)
            self.last_seen, self.seen_at = progress, now
            if progress is None or progress == self.last_progress:
                self.pending, self.pending_reads = None, 0
            elif self.last_progress is None:
                self._report(progress, now)
            else:
                if progress == self.pending:
                    self.pending_reads += 1
                else:
                    self.pending, self.pending_reads = progress, 1
                # 连续两次读到相同变化再播报，避免转圈图标或单帧 OCR 抖动刷屏。
                if self.pending_reads >= 2 and now - self.reported_at >= _CHANGE_INTERVAL:
                    self._report(progress, now)
            self._heartbeat(now)
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 云 App 暂未记录本次排队进度，后续继续识别：{error}")

    def heartbeat(self):
        try:
            pause_ctl.check_stop()
            self._heartbeat(time.monotonic())
        except RunStopRequested:
            raise
        except Exception as error:
            log.debug(f"ADB 云 App 暂未记录本次排队状态，后续继续识别：{error}")
