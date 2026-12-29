from __future__ import annotations

from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
import datetime
from enum import Enum
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import threading

from PySide6.QtCore import Signal, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
import qrcode
import requests

from module.config import cfg
from module.logger import log
from module.update.announcement_manifest import (
    AnnouncementContext,
    AnnouncementItem,
    is_allowed_https_url,
    parse_announcements_comment,
    parse_announcements_list,
    select_announcement,
)
from module.update.download_proxy import get_update_download_requests_proxies
from module.update.version_check import get_local_version
from utils import paths
from utils.desktop_twin import in_desktop_twin

from ..card.messagebox_custom import MessageBoxAnnouncement
from .network_check import NetworkCheckThread


ANNOUNCEMENT_URLS = (
    "https://m7a.top/assets/config/announcements.json",
    "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/announcements.json",
)
MIRRORCHYAN_ANNOUNCEMENT_API_URL = (
    "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
    "?user_agent=m7a_app&channel=stable"
)

MAX_IMAGE_BYTES = 5 * 1024 * 1024
DISMISSED_STATE_FILENAME = "announcements_state.json"
DISMISSED_RETENTION_SECONDS = 180 * 86_400
MAX_DISMISSED_RECORDS = 100


def _dismissed_state_path() -> Path:
    return Path(paths.data_dir()) / DISMISSED_STATE_FILENAME


def load_dismissed_announcements() -> dict[str, float]:
    """读取已确认公告的时间戳记录。"""
    path = _dismissed_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    records = raw.get("dismissed")
    if not isinstance(records, dict):
        return {}
    cleaned: dict[str, float] = {}
    for key, value in records.items():
        if isinstance(key, str) and key and isinstance(value, (int, float)) and not isinstance(value, bool):
            cleaned[key] = float(value)
    return cleaned


def mark_announcement_dismissed(
    announcement_id: str,
    *,
    now: datetime.datetime | None = None,
) -> None:
    """持久化单条公告的已确认时间，并自动清理过期旧记录。"""
    if not announcement_id or paths.readonly_role():
        return
    ref_now = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=datetime.timezone.utc)
    now_ts = ref_now.timestamp()
    cutoff = now_ts - DISMISSED_RETENTION_SECONDS

    records = load_dismissed_announcements()
    records[announcement_id] = now_ts
    fresh = {k: v for k, v in records.items() if v >= cutoff}
    if len(fresh) > MAX_DISMISSED_RECORDS:
        top_keys = sorted(fresh, key=fresh.get, reverse=True)[:MAX_DISMISSED_RECORDS]
        fresh = {k: fresh[k] for k in top_keys}

    path = _dismissed_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"dismissed": fresh}, ensure_ascii=True, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except Exception as exc:
        log.debug(f"保存公告已读状态失败：{exc}")


def current_desktop_context(now: datetime.datetime | None = None) -> AnnouncementContext:
    """构造当前桌面端运行环境，用于匹配定向公告。"""
    version = get_local_version() or str(getattr(cfg, "version", "") or "").strip()
    if sys.platform == "win32":
        platform_name = "windows"
    elif sys.platform == "darwin":
        platform_name = "macos"
    else:
        platform_name = "linux"

    if paths.is_macos_app_bundle():
        package = "macos_bundle"
    elif getattr(sys, "frozen", False):
        package = "frozen"
    else:
        package = "source"

    return AnnouncementContext(
        version=version,
        platform=platform_name,
        package=package,
        now=now,
    )


def download_image(image_url: str, http=requests, proxies: dict[str, str] | None = None) -> QImage:
    if not is_allowed_https_url(image_url):
        raise ValueError("Invalid image URL.")
    kwargs: dict[str, object] = {"timeout": 10}
    if proxies is not None:
        kwargs["proxies"] = proxies
    response = http.get(image_url, **kwargs)
    if response.status_code != 200:
        raise IOError("Failed to download image.")
    content = response.content
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise IOError("Image content empty or too large.")
    qimage = QImage.fromData(content)
    if qimage.isNull():
        raise IOError("Failed to decode image.")
    return qimage


def generate_qr_code(url: str) -> QImage:
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=7,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    img_byte_arr = BytesIO()
    img.save(img_byte_arr, format='PNG')
    img_byte_arr = img_byte_arr.getvalue()
    return QImage.fromData(img_byte_arr)


def _fetch_primary_announcements(
    urls: tuple[str, ...] | list[str],
    *,
    http=requests,
    proxies: dict[str, str] | None = None,
) -> list[AnnouncementItem] | None:
    if not urls:
        return None
    stop_event = threading.Event()
    cancelled = threading.Event()

    def _get(url: str) -> list[AnnouncementItem] | None:
        if stop_event.is_set():
            return None
        try:
            kwargs: dict[str, object] = {"headers": cfg.useragent, "timeout": 10}
            if proxies is not None:
                kwargs["proxies"] = proxies
            resp = http.get(url, **kwargs)
            if stop_event.is_set():
                return None
            resp.raise_for_status()
            data = resp.json()
            return parse_announcements_list(data, strict_keys=False)
        except CancelledError:
            cancelled.set()
            stop_event.set()
            raise
        except Exception as exc:
            if not stop_event.is_set():
                log.debug(f"[公告主源] {url} 获取失败：{exc}")
            return None

    executor = ThreadPoolExecutor(max_workers=min(4, len(urls)))
    futures = {executor.submit(_get, url): url for url in urls}
    try:
        for future in as_completed(futures):
            result = future.result()
            if result is not None:
                stop_event.set()
                executor.shutdown(wait=False, cancel_futures=True)
                return result
    except CancelledError:
        stop_event.set()
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    except Exception:
        stop_event.set()
        executor.shutdown(wait=False, cancel_futures=True)
        if cancelled.is_set():
            raise CancelledError
    executor.shutdown(wait=False)
    if cancelled.is_set():
        raise CancelledError
    return None


def _fetch_mirrorchyan_announcements(
    *,
    http=requests,
    proxies: dict[str, str] | None = None,
) -> list[AnnouncementItem] | None:
    try:
        kwargs: dict[str, object] = {"headers": cfg.useragent, "timeout": 10}
        if proxies is not None:
            kwargs["proxies"] = proxies
        resp = http.get(MIRRORCHYAN_ANNOUNCEMENT_API_URL, **kwargs)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict) or data.get("code") != 0:
            return None
        payload = data.get("data")
        if not isinstance(payload, dict):
            return None
        release_note = payload.get("release_note")
        if not isinstance(release_note, str):
            return None
        return parse_announcements_comment(release_note)
    except CancelledError:
        raise
    except Exception as exc:
        log.debug(f"[公告 Mirror酱兜底] 获取失败：{exc}")
        return None


def fetch_announcements(
    *,
    urls: tuple[str, ...] | list[str] = ANNOUNCEMENT_URLS,
    http=requests,
    proxies: dict[str, str] | None = None,
    mirrorchyan_fallback: bool = True,
) -> list[AnnouncementItem] | None:
    """并发请求主公告源，全部失败时可选无 CDK 回退至 Mirror酱隐藏注释。"""
    primary = _fetch_primary_announcements(urls, http=http, proxies=proxies)
    if primary is not None:
        return primary
    if not mirrorchyan_fallback:
        return None
    return _fetch_mirrorchyan_announcements(http=http, proxies=proxies)


class AnnouncementStatus(Enum):
    SUCCESS = 1
    UPDATE_AVAILABLE = 2
    FAILURE = 0


class AnnouncementThread(NetworkCheckThread):
    announcementSignal = Signal(AnnouncementStatus)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.announcement_id = ""
        self.dismiss_mode = "once"
        self.title = ""
        self.content = ""
        self.action_label = ""
        self.action_url = ""
        self.image: QImage | None = None

    def check(self):
        try:
            proxies = get_update_download_requests_proxies()
            items = fetch_announcements(http=self.http, proxies=proxies)
            if not items:
                return

            ctx = current_desktop_context()
            dismissed = load_dismissed_announcements()
            matched = select_announcement(items, ctx, dismissed)
            if matched is None:
                return

            self.announcement_id = matched.id
            self.dismiss_mode = matched.dismiss
            self.title = matched.title
            self.content = matched.content
            if matched.action is not None:
                self.action_label = matched.action.label
                self.action_url = matched.action.url

            if matched.image is not None:
                if matched.image.type == "qrCode":
                    self.image = generate_qr_code(matched.image.url)
                elif matched.image.type == "normal":
                    try:
                        self.image = download_image(matched.image.url, self.http, proxies=proxies)
                    except CancelledError:
                        raise
                    except Exception as img_exc:
                        log.warning(f"公告外链图片加载失败，仅显示正文：{img_exc}")
                        self.image = None

            self.announcementSignal.emit(AnnouncementStatus.SUCCESS)
        except CancelledError:
            raise
        except Exception as exc:
            log.debug(f"检查公告失败：{exc}")
            return


def _should_suppress_announcement(owner) -> bool:
    if getattr(owner, "_quitting", False) or in_desktop_twin():
        return True
    if getattr(owner, "start_minimized_to_tray", False):
        return True
    if getattr(owner, "startup_task", None):
        return True
    return False


def _is_task_running(owner) -> bool:
    controller = getattr(owner, "runController", None)
    check_fn = getattr(controller, "isTaskRunning", None)
    if callable(check_fn):
        try:
            return bool(check_fn())
        except Exception:
            return False
    return False


def checkAnnouncement(self):
    if _should_suppress_announcement(self):
        return
    previous = getattr(self, "announcement_thread", None)
    if previous is not None:
        if previous.isRunning():
            return
        previous.deleteLater()

    def handle_announcement(status):
        if (
            status != AnnouncementStatus.SUCCESS
            or thread.cancelled
            or self.announcement_thread is not thread
            or getattr(self, "_quitting", False)
            or _is_task_running(self)
        ):
            return
        message_box = MessageBoxAnnouncement(
            thread.title,
            thread.content,
            QPixmap.fromImage(thread.image) if thread.image is not None else None,
            self.window(),
            action_label=thread.action_label,
            action_url=thread.action_url,
        )
        accepted = bool(message_box.exec())
        if accepted and thread.action_url:
            QDesktopServices.openUrl(QUrl(thread.action_url))
        if not getattr(self, "_quitting", False) and thread.announcement_id and thread.dismiss_mode != "always":
            mark_announcement_dismissed(thread.announcement_id)

    thread = AnnouncementThread(self)
    thread.announcementSignal.connect(handle_announcement)
    self.announcement_thread = thread
    thread.start()
