"""云游戏共享异常模块（零桌面依赖，可供电脑版、macOS WebKit 与安卓 WebView 云游戏共用）。"""

from __future__ import annotations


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


WEBCLOUD_ERROR_CODES = frozenset({
    # 复用的现有云游戏错误码
    "cloud_time_exhausted",
    "cloud_paid_time_disabled",
    "cloud_time_unreadable",
    "cloud_queue_timeout",
    "cloud_mobile_data_disabled",
    # 网页云游戏专属错误码（方案 §2.4）
    "webview_version_low",
    "webview_unsupported",
    "webview_not_logged_in",
    "webview_page_not_ready",
    "webview_no_frame",
    "webview_frame_failed",
    "webview_input_unresponsive",
    "webview_disconnected",
    "webview_compatible_mode_required",
    "webview_render_failed",
    "webview_render_gone",
    "webview_bridge_mismatch",
    "webview_pause_timeout",
})

_DEFAULT_WEBCLOUD_MESSAGES: dict[str, str] = {
    "webview_version_low": "系统 WebView 版本过低，请更新系统 WebView 后重试",
    "webview_unsupported": "当前系统 WebView 不支持运行云·星穹铁道，请更新系统 WebView",
    "webview_not_logged_in": "尚未登录云·星穹铁道账号，请先完成登录",
    "webview_page_not_ready": "云游戏网页加载超时或未就绪，请检查网络后重试",
    "webview_no_frame": "云游戏未输出有效画面，请检查网络或更新系统 WebView",
    "webview_frame_failed": "无法获取云游戏画面，请查看日志或稍后重试",
    "webview_input_unresponsive": "云游戏网页输入无响应，请稍后重试",
    "webview_disconnected": "云游戏连接已中断，请重新开始",
    "webview_compatible_mode_required": "云游戏画面渲染异常，请开启「兼容模式」后重新开始",
    "webview_render_failed": "云游戏画面渲染失败，即使已开启兼容模式仍无法正常播放",
    "webview_render_gone": "WebView 渲染进程已退出，可能是内存不足，请清理后台后重试",
    "webview_bridge_mismatch": "云游戏网页结构已更新，请更新小助手或上报日志",
    "webview_pause_timeout": "离开前台过久，已自动结束任务并退出云游戏",
    "cloud_time_exhausted": "云游戏剩余时长不足，请检查时长或开启使用付费时长",
    "cloud_paid_time_disabled": "进入游戏需要消耗星云币时长，但未开启「使用付费时长」",
    "cloud_time_unreadable": "未能读取云游戏剩余时长，请检查网络或页面后重试",
    "cloud_queue_timeout": "云游戏排队已达到设定的最长等待时间",
    "cloud_mobile_data_disabled": "当前使用移动数据网络，请连接 Wi-Fi 或在设置中开启「允许使用移动数据」",
}


class WebCloudError(RuntimeError):
    """安卓系统 WebView 网页云游戏统一结构化异常。"""

    def __init__(self, code: str, message: str | None = None, *, detail: str | None = None):
        self.code = str(code or "runtime_error")
        self.detail = str(detail) if detail is not None else None
        text = str(message).strip() if message is not None else ""
        if not text:
            text = _DEFAULT_WEBCLOUD_MESSAGES.get(self.code, f"网页云游戏运行失败（{self.code}）")
        super().__init__(text)
