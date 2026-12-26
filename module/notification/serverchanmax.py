import io
import re
from typing import Any, Dict, Optional

import requests
from utils.logger.logger import Logger
from .notifier import Notifier

_MAX_SENDKEY_PATTERN = re.compile(r"^scx-([1-9][0-9]{0,19})-(.+)$")


def build_serverchanmax_url(sendkey: str) -> str:
    """
    根据 SendKey 构建 Server酱 Max 新版推送接口 URL。

    :param sendkey: Server酱 Max 的 SendKey（scx-<uid>-<token>）。
    :return: https://<uid>.max.ft07.com/v1/send
    """
    if not isinstance(sendkey, str):
        raise ValueError("Sendkey is required")
    key = sendkey.strip()
    if not key:
        raise ValueError("Sendkey is required")
    match = _MAX_SENDKEY_PATTERN.fullmatch(key)
    if not match:
        raise ValueError("Invalid sendkey format for ServerChan Max")
    return f"https://{match.group(1)}.max.ft07.com/v1/send"


class ServerChanMaxNotifier(Notifier):
    """Server酱 Max 通知器，使用新版 POST /v1/send 接口。"""

    def __init__(self, params: Dict[str, Any], logger: Logger):
        """
        初始化 Server酱 Max 通知器。

        :param params: 发送通知所需的参数字典。
        :param logger: 日志记录器实例。
        """
        super().__init__(params, logger)
        sendkey = params.get("sendkey")
        self.sendkey = sendkey.strip() if isinstance(sendkey, str) else sendkey
        if not self.sendkey:
            raise ValueError("Sendkey is required for ServerChanMaxNotifier")

    def send(self, title: str, content: str, image_io: Optional[io.BytesIO] = None):
        """
        发送 Server酱 Max 通知。

        :param title: 通知标题。
        :param content: 通知内容。
        :param image_io: 可选，发送的图片，为 io.BytesIO 对象。（Server酱 Max 不支持直接发送图片，可在正文中发送 Markdown 图片链接）
        """
        url = build_serverchanmax_url(self.sendkey)
        data: Dict[str, Any] = {"title": title, "desp": content}
        short = str(self.params.get("short") or "").strip()
        if short:
            data["short"] = short
        tags = str(self.params.get("tags") or "").strip()
        if tags:
            data["tags"] = tags
        if self.params.get("noip"):
            data["noip"] = True
        headers = {
            "Authorization": f"Bearer {self.sendkey}",
            "Content-Type": "application/json",
        }

        try:
            response = requests.post(url, json=data, headers=headers, timeout=30)
            response.raise_for_status()
        except requests.RequestException as e:
            self.logger.error("Server酱 Max 通知发送失败")
            return self.failed(e)
