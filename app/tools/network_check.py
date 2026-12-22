"""启动检查使用的可取消 HTTP 等待。只有阻塞的 HTTP 调用在普通守护线程中执行。"""

from concurrent.futures import CancelledError, Future
from threading import Condition, Thread

import requests
from PySide6.QtCore import QCoreApplication, QThread, Slot


class CheckRequests:
    def __init__(self):
        self._condition = Condition()
        self._cancelled = False

    def cancel(self):
        with self._condition:
            self._cancelled = True
            self._condition.notify_all()

    def _request(self, method, url, **kwargs):
        result = Future()
        condition = self._condition

        def fetch():
            # 这里只传递 HTTP 结果。退出时仍在阻塞的连接随进程关闭。
            try:
                result.set_result(method(url, **kwargs))
            except BaseException as error:
                result.set_exception(error)
            finally:
                with condition:
                    condition.notify_all()

        with condition:
            if self._cancelled:
                raise CancelledError
            Thread(target=fetch, daemon=True).start()
            condition.wait_for(lambda: self._cancelled or result.done())
            if self._cancelled:
                raise CancelledError
        return result.result()

    def get(self, url, **kwargs):
        return self._request(requests.get, url, **kwargs)

    def head(self, url, **kwargs):
        return self._request(requests.head, url, **kwargs)


class NetworkCheckThread(QThread):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cancelled = False
        self.http = CheckRequests()
        if parent is not None:
            parent.destroyed.connect(self.cancelAndWait)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.cancelAndWait)

    def run(self):
        try:
            self.check()
        except CancelledError:
            pass
        finally:
            # 最快镜像已返回时，其他测速线程也可能仍在等待。
            self.http.cancel()

    def check(self):
        raise NotImplementedError

    @Slot()
    def cancelAndWait(self):
        self.cancelled = True
        self.http.cancel()
        self.wait()
