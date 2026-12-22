import os
import sys
from datetime import datetime

from utils import paths


_notified_runs = set()


def save_error_screenshot(logger, *, propagate_errors=(), error=None, kind="task", since=None):
    """
    保存错误截图到日志目录。
    尝试捕获当前游戏窗口的截图并保存为错误截图。

    :param logger: Logger实例，用于记录日志
    :param propagate_errors: 需要向调用方传播的异常类型
    :param since: 步骤开始前的截图标记，期间已留图则跳过
    :return: 截图保存路径，如果失败则返回None。
    """
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return None
    from utils import runs
    from utils.pause import RunStopRequested, pause_ctl

    if since is not None and runs.failure_screenshot_marker() != since:
        return None
    try:
        pause_ctl.check_stop()
        # 延迟导入以避免循环依赖
        from module.automation import auto

        # 云游戏模式下，若浏览器已关闭则跳过截图
        from module.config import cfg
        from module.config.platform import get_control_backend, is_touch_device
        backend = get_control_backend(cfg)
        if backend == 'cloud':
            from module.game import cloud_game
            if not cloud_game.driver and not getattr(cloud_game, "is_session_active", lambda: False)():
                logger.debug("云游戏浏览器未运行，跳过错误截图")
                return None

        if backend == 'local' and getattr(auto.input_handler, 'is_background', False) is not True:
            from module.automation.screenshot import Screenshot
            if not Screenshot.get_window(auto.window_title):
                logger.debug("游戏窗口已关闭，跳过错误截图")
                return None

        # 确保截图目录存在
        screenshot_dir = paths.error_screenshots_dir()
        if not os.path.exists(screenshot_dir):
            os.makedirs(screenshot_dir)

        # 生成带时间戳的文件名
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
        filename = f"error_{timestamp}.png"
        filepath = os.path.join(screenshot_dir, filename)

        # 尝试捕获截图
        if is_touch_device(backend):
            from module.game import get_game_controller
            result = get_game_controller(backend).capture_error_frame(timeout=2.0)
            image = result[0] if result else None
        else:
            # 错误现场只试一次，不等待窗口恢复，也不沿用之前裁剪的画面。
            from module.automation.automation import screenshot_retry_timeout
            with screenshot_retry_timeout(0):
                auto.take_screenshot()
            image = auto.screenshot
        pause_ctl.check_stop()
        if image is not None:
            extrema = image.convert("RGB").getextrema()
            if all(high - low <= 4 for low, high in extrema):
                logger.debug("错误画面接近纯色，跳过保存")
                return None
            image.save(filepath)
            runs.register_failure_screenshot(filepath, error=error, kind=kind)
            logger.info(f"错误截图已保存: {filepath}")
            notice_key = runs._current_session.run_id if runs._current_session else None
            if notice_key not in _notified_runs:
                _notified_runs.add(notice_key)
                logger.info(f"当前软件版本: {cfg.version}")
                logger.info("可以在「运行 → 运行记录」里选中这次运行，点「上报问题」把日志和截图发给开发者")
            return filepath
        logger.debug("截图对象为空，无法保存")

    except RunStopRequested:
        logger.debug("任务已收到停止指令，跳过错误截图")
    except Exception as e:
        if isinstance(e, propagate_errors) and not getattr(e, "frame_only", False):
            raise
        # 静默处理截图保存失败，不影响错误处理流程
        logger.debug(f"保存错误截图失败: {e}")

    return None
