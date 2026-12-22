from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import Signal
from ..card.messagebox_custom import MessageBoxAnnouncement
from .network_check import NetworkCheckThread
from module.config import cfg
from io import BytesIO
from enum import Enum
import requests
import qrcode


def download_image(image_url, http=requests):
    response = http.get(image_url, timeout=10)
    if response.status_code == 200:
        return QImage.fromData(response.content)
    else:
        raise IOError("Failed to download image.")


def generate_qr_code(url):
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


class AnnouncementStatus(Enum):
    SUCCESS = 1
    UPDATE_AVAILABLE = 2
    FAILURE = 0


class AnnouncementThread(NetworkCheckThread):
    announcementSignal = Signal(AnnouncementStatus)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title = ""
        self.content = ""
        self.image = None

    def check(self):
        try:
            url = "https://api.kotori.top/moesnow/March7thAssistant/announcement.json"
            response = self.http.get(url, headers=cfg.useragent, timeout=10)
            response.raise_for_status()

            data = response.json()
            if not data['hasAnnouncement']:
                return

            announcement = data['announcement']

            self.title = announcement['title']
            self.content = announcement['content']
            if 'image' in announcement and announcement['image']:
                image = announcement['image']
                image_type = image['type']
                image_url = image['url']

                if image_type == "qrCode":
                    qimage = generate_qr_code(image_url)
                elif image_type == "normal":
                    qimage = download_image(image_url, self.http)
                else:
                    raise ValueError("Invalid image type.")
                self.image = qimage

            self.announcementSignal.emit(AnnouncementStatus.SUCCESS)
        except Exception:
            return


def checkAnnouncement(self):
    if getattr(self, "_quitting", False):
        return
    previous = getattr(self, "announcement_thread", None)
    if previous is not None:
        if previous.isRunning():
            return
        previous.deleteLater()

    def handle_announcement(status):
        if status == AnnouncementStatus.SUCCESS and not thread.cancelled and self.announcement_thread is thread:
            message_box = MessageBoxAnnouncement(
                thread.title,
                thread.content,
                QPixmap.fromImage(thread.image) if thread.image is not None else None,
                self.window()
            )
            message_box.exec()

    thread = AnnouncementThread(self)
    thread.announcementSignal.connect(handle_announcement)
    self.announcement_thread = thread
    thread.start()
