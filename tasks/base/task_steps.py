from contextlib import contextmanager
import sys

from module.accounts.errors import AccountError

from module.automation import auto
from module.automation.input_base import GameWindowLost, InputInterrupted
from module.config import cfg
from module.config.platform import ProfileAssetNotFoundError, TouchProfileInputError
from module.game.adb_cloud import raise_if_cloud_floating_ball
from module.game.adb_transport import AdbError
from module.game.cloud_errors import WebCloudError
from module.logger import log
from module.screen import screen
from utils.runs import failure_screenshot_marker
from utils.memory_diagnostics import reset_memory_context, task_error_message


class GameRecoveryError(RuntimeError):
    """当前游戏画面无法安全恢复，后续任务需要停止。"""

    reason = None
    screenshot = None
    preserve_game = True


FATAL_GAME_ERRORS = (AccountError, AdbError, WebCloudError, GameWindowLost, InputInterrupted,
                     ProfileAssetNotFoundError, TouchProfileInputError, GameRecoveryError)


def save_error_screenshot(logger, **kwargs):
    """步骤失败时当场保存出错画面。安卓 App 自己保存出错画面，安装包里也没有电脑版的截图工具。"""
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return None
    from utils.screenshot_util import save_error_screenshot as save
    return save(logger, **kwargs)


@contextmanager
def optional_reward(name):
    """局部领奖故障只记待核对，由下一项任务自行导航。"""
    try:
        yield
    except Exception as error:
        if isinstance(error, FATAL_GAME_ERRORS) and not (
            getattr(error, "frame_only", False)
            or (isinstance(error, AdbError) and error.code in ("frame_timeout", "frame_clock_unavailable"))
        ):
            raise
        raise_if_cloud_floating_ball(cfg, auto, logger=log, take_screenshot=True)
        try:
            log.warning(f"{name}待核对：{error}")
        except Exception:
            # 记录失败也不能使可选步骤中断后续任务。
            pass


def run_steps(steps, on_step=None):
    """逐项执行，保留失败结果；恢复主界面后继续独立任务。

    on_step(name, state) 在每步开始时收到 "started"，结束时收到 "succeeded" 或 "failed"。
    致命错误直接抛出，不报结束状态。
    """
    def report(name, state):
        if on_step is not None:
            on_step(name, state)

    success = True
    failed_step = None
    for name, action in steps:
        if failed_step is not None:
            try:
                screen.change_to("main", max_recursion=1)
            except FATAL_GAME_ERRORS:
                raise
            except Exception as error:
                raise GameRecoveryError(f"{failed_step}失败后无法回到可操作界面：{error}") from error
            failed_step = None
        reset_memory_context()
        report(name, "started")
        screenshot_marker = failure_screenshot_marker()
        try:
            done = action() is not False
            if not done:
                raise_if_cloud_floating_ball(cfg, auto, logger=log, take_screenshot=True)
                log.error(f"{name}未完成")
                save_error_screenshot(log, error=f"{name}未完成", kind="step", since=screenshot_marker)
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            raise_if_cloud_floating_ball(cfg, auto, logger=log, take_screenshot=True)
            done = False
            message = f"{name}失败：{task_error_message(error, log)}"
            log.error(message)
            save_error_screenshot(log, error=message, kind="step", since=screenshot_marker)
        if done:
            report(name, "succeeded")
            continue
        success = False
        # 先写错误日志再报失败，界面才能取到原因。
        report(name, "failed")
        failed_step = name
    return success
