import io
from typing import Dict, Any, Optional
import requests
from utils.logger.logger import Logger
from .notifier import Notifier
from .serverchan3 import build_serverchan_url


class ServerChanTurboNotifier(Notifier):
    """Server酱·Turbo 版通知器（兼容 Server酱 Max 与 Server酱³ SendKey）。"""

    BASE_URL = "https://sctapi.ftqq.com/{}.send"

    def __init__(self, params: Dict[str, Any], logger: Logger):
        """
        初始化 Server酱·Turbo 通知器。

        :param params: 发送通知所需的参数字典。
        :param logger: 日志记录器实例。
        """
        super().__init__(params, logger)
        sctkey = params.get("sctkey")
        self.sctkey = sctkey.strip() if isinstance(sctkey, str) else sctkey
        if not self.sctkey:
            raise ValueError("Sctkey is required for ServerChanTurboNotifier")

    def send(self, title: str, content: str, image_io: Optional[io.BytesIO] = None):
        """
        发送 Server酱·Turbo 通知。
        兼容 Server酱 Max（scx-）、Server酱³（sctp）和 Server酱·Turbo 的 SendKey。

        :param title: 通知标题。
        :param content: 通知内容。
        :param image_io: 可选，发送的图片，为 io.BytesIO 对象。（Server酱 暂时不支持直接发送图片）
        """
        key = self.sctkey.strip() if isinstance(self.sctkey, str) else self.sctkey
        url = build_serverchan_url(key)
        if isinstance(key, str) and key.startswith("sctp"):
            data = {"title": title, "desp": content}
        else:
            data = {"text": title, "desp": content}
        for param_name in ("channel", "openid"):
            value = self.params.get(param_name)
            if value not in (None, ""):
                data[param_name] = value

        try:
            response = requests.post(url, data=data, timeout=30)
            response.raise_for_status()
            result = response.json()
            if result.get("code") != 0:
                self.logger.error("Server酱·Turbo 通知发送失败")
                return False
        except requests.RequestException as e:
            self.logger.error("Server酱·Turbo 通知发送失败")
            return self.failed(e)
