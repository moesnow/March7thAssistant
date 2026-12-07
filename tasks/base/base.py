from module.logger import log
from module.automation import auto
from module.automation.automation import _screenshot_retry_timeout, screenshot_retry_timeout
from module.game.adb_transport import AdbError
from module.notification import notif
from module.notification.notification import NotificationLevel
from utils.pause import RunStopRequested


class Base:
    @staticmethod
    def send_notification_with_screenshot(message, level=NotificationLevel.ERROR, screenshot=None):
        # 日志显示的同时推送消息
        message_parts = message.split('\n')
        for part in message_parts:
            if part.strip():  # 确保非空字符串
                log.info(part.strip())
        # log.info(message)
        if screenshot is None:
            try:
                with screenshot_retry_timeout(min(_screenshot_retry_timeout.get(), 5.0)):
                    screenshot, _, _ = auto.take_screenshot()
            except RunStopRequested:
                raise
            except Exception as error:
                from tasks.base.task_steps import FATAL_GAME_ERRORS

                if isinstance(error, FATAL_GAME_ERRORS) and not (
                    getattr(error, "frame_only", False)
                    or (isinstance(error, AdbError) and error.code in ("frame_timeout", "frame_clock_unavailable"))
                ):
                    raise
                log.warning(f"通知附带截图失败，改为发送文字消息：{error}")
                screenshot = None
        notif.notify(content=message, image=screenshot, level=level)
