"""Windows 原生通知，沿用 winotify 渠道 ID 和配置。"""
from .notifier import Notifier
from .results import SendFailure
from utils.windows_toast import ToastError, send_toast


class WindowsNotifier(Notifier):
    def send(self, title: str, content: str):
        try:
            send_toast(title, content)
        except ToastError as error:
            self.logger.warning(f"Windows 通知发送失败：{error}")
            return SendFailure(error.code)
        except Exception as error:
            self.logger.warning(f"Windows 通知发送失败：{type(error).__name__}")
            return SendFailure("windows_failed")
        return True
