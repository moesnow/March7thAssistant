import os
from datetime import datetime

from utils import paths


def save_error_screenshot(logger, *, propagate_errors=()):
    """
    保存错误截图到日志目录。
    尝试捕获当前游戏窗口的截图并保存为错误截图。

    :param logger: Logger实例，用于记录日志
    :param propagate_errors: 需要向调用方传播的异常类型
    :return: 截图保存路径，如果失败则返回None。
    """
    try:
        # 延迟导入以避免循环依赖
        from module.automation import auto

        # 云游戏模式下，若浏览器已关闭则跳过截图
        from module.config import cfg
        from module.config.platform import get_control_backend
        if get_control_backend(cfg) == 'cloud':
            from module.game import cloud_game
            if not cloud_game.driver:
                logger.debug("云游戏浏览器未运行，跳过错误截图")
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
        if getattr(auto.input_handler, 'is_background', False) is True:
            # 后台模式出错时窗口往往已不可用（最小化、游戏退出），只尝试一次，不再等待窗口恢复
            from module.automation.automation import screenshot_retry_timeout
            with screenshot_retry_timeout(0):
                auto.take_screenshot()
        else:
            auto.take_screenshot()
        if auto.screenshot is not None:
            auto.screenshot.save(filepath)
            from utils.runs import register_failure_screenshot
            register_failure_screenshot(filepath)
            logger.info(f"错误截图已保存: {filepath}")
            logger.info(f"当前软件版本: {cfg.version}")
            logger.info("反馈问题时请附上此截图以协助诊断")
            return filepath
        logger.debug("截图对象为空，无法保存")

    except Exception as e:
        if isinstance(e, propagate_errors) and not getattr(e, "frame_only", False):
            raise
        # 静默处理截图保存失败，不影响错误处理流程
        logger.debug(f"保存错误截图失败: {e}")

    return None
