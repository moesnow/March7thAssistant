"""云游戏控制器共用异常定义（Selenium 与 macOS WebKit 共用）。"""


class CloudGameLoginTimeoutError(RuntimeError):
    """云游戏登录等待超时，不应按启动失败重试。"""


class CloudGamePageNotReadyError(RuntimeError):
    """浏览器已连接，等待页面登录标志超时。"""


class CloudGameZeroDurationError(RuntimeError):
    """云游戏剩余时长为 0。"""


class CloudGameQueueTimeoutError(RuntimeError):
    """当前云游戏队列已达到配置的等待时限。"""


class CloudGameDisconnectedError(ConnectionError):
    """正在运行的浏览器显示云游戏连接中断。"""


class CloudGameProbeUnready(ConnectionError):
    """读取云游戏会话时页面节点已更新，需要从新页面重新确认。"""


class CloudGamePaidTimeExhaustedError(SystemExit):
    """对局中的付费时长已耗尽，由 CLI 记录为明确的结束原因。"""
