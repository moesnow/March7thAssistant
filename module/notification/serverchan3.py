import requests
import re
import io
from typing import Dict, Any, Optional
from utils.logger.logger import Logger
from .notifier import Notifier


_MAX_SENDKEY_PATTERN = re.compile(r'^scx-([1-9][0-9]{0,19})-(.+)$')
_SC3_SENDKEY_PATTERN = re.compile(r'^sctp([0-9]+)t')


def build_serverchan_url(sendkey: str) -> str:
    """
    根据 SendKey 构建 ServerChan 请求 URL。
    兼容 Server酱 Max（scx-）、Server酱³（sctp）和 Server酱·Turbo。
    """
    if not isinstance(sendkey, str):
        raise ValueError("Sendkey is required")
    key = sendkey.strip()
    if not key:
        raise ValueError("Sendkey is required")

    if key.startswith('scx-'):
        match = _MAX_SENDKEY_PATTERN.fullmatch(key)
        if match:
            uid = match.group(1)
            return f'https://{uid}.max.ft07.com/{key}.send'
        raise ValueError('Invalid sendkey format for ServerChan Max')

    if key.startswith('sctp'):
        match = _SC3_SENDKEY_PATTERN.match(key)
        if match:
            uid = match.group(1)
            return f'https://{uid}.push.ft07.com/send/{key}.send'
        raise ValueError('Invalid sendkey format for Server酱3')

    return f'https://sctapi.ftqq.com/{key}.send'


class ServerChanNotifier(Notifier):
    def __init__(self, params: Dict[str, Any], logger: Logger):
        """
        初始化 ServerChan 通知器。

        :param params: 初始化通知发送者所需的参数字典。
        :param logger: 用于记录日志的 Logger 实例。
        """
        super().__init__(params, logger)
        sendkey = params.get('sendkey')
        self.sendkey = sendkey.strip() if isinstance(sendkey, str) else sendkey

        if not self.sendkey:
            raise ValueError("Sendkey is required for ServerChanNotifier")

    def send(self, title: str, content: str, image_io: Optional[io.BytesIO] = None):
        """
        使用 ServerChan 发送通知。
        兼容 ServerChan·Max、ServerChan·3 和 ServerChan·Turbo。

        :param title: 通知标题。
        :param content: 通知内容。
        :param image_io: 可选，发送的图片，为 io.BytesIO 对象。（ServerChan 暂时不支持直接发送图片。但支持 markdown 格式的图片链接）
        """
        url = build_serverchan_url(self.sendkey)

        params = {
            'title': title,
            'desp': content,
        }
        headers = {
            'Content-Type': 'application/json;charset=utf-8'
        }

        # 发送请求
        try:
            response = requests.post(url, json=params, headers=headers, timeout=30)
            response.raise_for_status()  # 检查请求是否成功
            result = response.json()
            if result.get("code") != 0:
                self.logger.error("ServerChan3 通知发送失败")
                return False
        except requests.RequestException as e:
            self.logger.error("ServerChan3 通知发送失败")
            return self.failed(e)
