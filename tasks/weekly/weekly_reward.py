"""周期积分奖励共用的「一键领取」与助燃券满额清理。"""

import time

from module.automation import auto
from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from utils.pause import pause_ctl
from utils.screenshot_util import save_error_screenshot


WEEKLY_TITLE = (55, 302, 260, 364)
WEEKLY_SCORE = (135, 710, 415, 780)
REWARD_DISMISS = (535, 625, 1390, 1065)

REWARD_CLOSE = "./assets/images/zh_CN/base/click_close.png"
ONE_KEY_RECEIVE = "./assets/images/zh_CN/universe/one_key_receive.png"
ONE_KEY_RECEIVE_THRESHOLD = 0.85

# 助燃券满额提示、清理按钮与二次销毁确认弹窗，使用窗口相对坐标 (x, y, w, h)。
LIMIT_MESSAGE_CROP = (0.20, 0.30, 0.60, 0.30)
CLEANUP_BUTTON_CROP = (0.28, 0.61, 0.22, 0.09)
CLEANUP_CONFIRM_DIALOG_CROP = (520 / 1920, 360 / 1080, 880 / 1920, 450 / 1080)
CLEANUP_CONFIRM_BUTTON_CROP = (990 / 1920, 720 / 1080, 370 / 1920, 75 / 1080)
REWARD_DISMISS_CROP = (535 / 1920, 625 / 1080, 855 / 1920, 440 / 1080)


def fuel_ticket_limit(frame):
    """供 S2 页面识别判断当前是否停留助燃券满额弹窗。"""
    return "背包内助燃券持有数量已达上限" in "".join(
        label.text for label in frame.texts((385, 323, 1540, 650)))


def reward_close(frame):
    """供 S2 页面识别判断当前是否停留奖励展示弹窗。"""
    if label := frame.find("点击空白处关闭", area=REWARD_DISMISS, contains=True):
        return label.point
    if frame.has("获得物品", "获得奖励", "获得道具", area=(570, 105, 1350, 610)):
        return frame.match("zh_CN/base/click_close.png", REWARD_DISMISS, 0.80)
    return None


def _ocr_text(crop):
    if not auto.take_screenshot(crop):
        return ""
    auto.perform_ocr()
    return "".join("".join(value.split()) for _, (value, _) in (auto.ocr_result or ()))


def _fuel_ticket_limit_visible():
    return "背包内助燃券持有数量已达上限" in _ocr_text(LIMIT_MESSAGE_CROP)


def _cleanup_confirm_visible():
    text = _ocr_text(CLEANUP_CONFIRM_DIALOG_CROP)
    return ("此次销毁将无物品返还" in text
            and "已销毁的物品无法复原" in text
            and "取消" in text
            and "确认" in text)


def _start_fuel_ticket_cleanup():
    log.info("助燃券持有数量已达上限，尝试清理后继续领取周期奖励")
    return bool(auto.click_element("清理", "text", crop=CLEANUP_BUTTON_CROP, include=True))


def _wait_follow_up_limit(checks=2, delay=0.5):
    for index in range(checks):
        pause_ctl.checkpoint()
        if _fuel_ticket_limit_visible():
            return True
        if index + 1 < checks:
            time.sleep(delay)
    return False


def _close_reward_receipt(on_receipt, notified):
    time.sleep(2)
    if not notified and on_receipt is not None:
        notified = True
        image = auto.screenshot if auto.take_screenshot() else None
        on_receipt(image)
    if not (auto.click_element(REWARD_CLOSE, "image", 0.8, max_retries=10)
            or auto.click_element("点击空白处关闭", "text", crop=REWARD_DISMISS_CROP, include=True)):
        log.warning("未能点击关闭周期奖励展示")
    time.sleep(1)
    return notified


def claim_weekly_reward(*, on_receipt=None):
    """积分奖励页打开后调用；使用游戏自带「一键领取」，支持助燃券满额自动清理。"""
    pause_ctl.checkpoint()
    if not auto.click_element(ONE_KEY_RECEIVE, "image", ONE_KEY_RECEIVE_THRESHOLD, max_retries=10):
        return False

    claimed = False
    notified = False
    cleaned = False
    confirmed = False
    retried = False
    reason = "等待周期奖励展示超时"
    remaining_checks = 10
    post_cleanup_quiet = 0

    while remaining_checks > 0:
        pause_ctl.checkpoint()
        remaining_checks -= 1

        if auto.find_element(REWARD_CLOSE, "image", 0.8):
            claimed = True
            notified = _close_reward_receipt(on_receipt, notified)
            if cleaned:
                return True
            # 普通奖励先展示时，关闭后可能紧接着弹出助燃券满额提示。
            if _wait_follow_up_limit():
                if not _start_fuel_ticket_cleanup():
                    reason = "助燃券满额提示中未找到或无法点击清理按钮"
                    break
                cleaned = True
                remaining_checks = 10
                reason = "清理助燃券后满额提示仍未消失"
                time.sleep(1)
                continue
            return True

        if _fuel_ticket_limit_visible():
            post_cleanup_quiet = 0
            if not cleaned:
                if not _start_fuel_ticket_cleanup():
                    reason = "助燃券满额提示中未找到或无法点击清理按钮"
                    break
                cleaned = True
                remaining_checks = 10
            reason = "清理助燃券后满额提示仍未消失"
        elif cleaned and not confirmed and _cleanup_confirm_visible():
            post_cleanup_quiet = 0
            log.info("确认清理超额助燃券")
            if not auto.click_element("确认", "text", crop=CLEANUP_CONFIRM_BUTTON_CROP, include=True):
                reason = "助燃券销毁确认弹窗中未找到或无法点击确认按钮"
                break
            confirmed = True
            remaining_checks = 10
            reason = "清理助燃券后未出现周期奖励展示"
        elif cleaned:
            reason = "清理助燃券后未出现周期奖励展示"
            # 清理可能自动完成领取；只有退回积分页仍可见一键领取时重试一次。
            if not retried and auto.click_element(ONE_KEY_RECEIVE, "image", ONE_KEY_RECEIVE_THRESHOLD):
                retried = True
                post_cleanup_quiet = 0
                remaining_checks = 10
            elif claimed:
                # 先领普通奖励并完成清理后若不再出现第二份展示或一键领取，说明已处理完毕。
                post_cleanup_quiet += 1
                if post_cleanup_quiet >= 3:
                    return True

        time.sleep(1)

    log.warning(reason)
    save_error_screenshot(log, propagate_errors=FATAL_GAME_ERRORS, error=reason)
    return claimed
