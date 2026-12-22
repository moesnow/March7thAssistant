import time

from module.automation import auto
from module.logger import log
from module.screen import screen
from tasks.base.task_steps import FATAL_GAME_ERRORS
from .receipt import RewardError, close_item_reward, confirm_item_reward
from .rewardtemplate import RewardTemplate


GIFT = "./assets/images/share/reward/assist/gift.png"
# 支援角色栏占据右侧半屏：礼盒按钮在栏内右侧，随窗口尺寸变化会上下浮动，不能只搜顶部标题带。
SUPPORT = (0.50, 0.05, 0.50, 0.72)
TAB = (0.38, 0.03, 0.25, 0.10)
# 素材尺寸与游戏内实际渲染尺寸会因窗口分辨率、UI 缩放而不一致，单尺度匹配会直接漏掉礼盒。
GIFT_SCALES = (0.7, 1.5)
# 支援礼盒到账是「支援奖励」面板，普通奖励是「获得物品」弹窗。
REWARD_TITLES = ("支援奖励", "获得物品")


class Assist(RewardTemplate):
    def run(self):
        gift = self.find_gift()
        if not gift and not auto.find_element("支援角色", "text", crop=SUPPORT):
            if not auto.click_element("角色展示", "text", crop=TAB, max_retries=3, retry_delay=0.3):
                raise RewardError("未找到支援角色展示页")
            gift = self.find_gift()
            if not gift and not auto.find_element("支援角色", "text", crop=SUPPORT):
                raise RewardError("未确认支援角色展示页")
        if not gift:
            log.info("暂无支援礼盒")
            return False
        if not auto.click_element_with_pos(gift):
            raise RewardError("支援礼盒无法点击")
        confirm_item_reward("支援礼盒", titles=REWARD_TITLES)
        if not close_item_reward(warn=False):
            self.close_support_panel()
        return True

    @classmethod
    def support_panel_closed(cls):
        """完整帧上判断面板是否已收起：标题消失且回到漫游签证页。"""
        # 覆盖层下面的漫游签证页仍然可识别，只看到背景页不能算面板已收起；
        # 标题判定和页面判定都基于同一张完整截图，避免拿到被 crop 过的局部帧。
        auto.take_screenshot()
        if Assist.panel_title_visible():
            return False
        return screen.check_screen("visa", take_screenshot=False)

    @classmethod
    def close_support_panel(cls):
        """「支援奖励」面板没有关闭按钮：ESC 收起后要确认标题消失且已回到漫游签证页。"""
        for attempt in range(2):
            # 先复核再按键：慢速 OCR 上一轮可能已把面板收好，再按一次 ESC 会把签证页退回菜单。
            if attempt:
                try:
                    if cls.support_panel_closed():
                        return
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as error:
                    log.warning(f"复核支援奖励面板状态失败，准备重试：{error}")
            if not auto.press_key("esc"):
                log.warning(f"收起支援奖励面板的 ESC 未派发（{attempt + 1}/2）")
            # 单次完整帧 OCR 在弱机或回退引擎上可能接近 4 秒，限期要能容纳一次。
            deadline = time.monotonic() + 6
            clean_frames = 0
            while time.monotonic() < deadline:
                try:
                    closed = cls.support_panel_closed()
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as error:
                    # OCR 失败不等于标题消失，本轮作废、继续重试。
                    clean_frames = 0
                    log.warning(f"支援奖励面板标题识别失败，准备重试：{error}")
                    time.sleep(0.5)
                    continue
                if closed:
                    clean_frames += 1
                    # 单帧漏识别也可能是假阴性，连续两帧干净才认。
                    if clean_frames >= 2:
                        return
                else:
                    clean_frames = 0
                time.sleep(0.5)
        raise RewardError("支援奖励面板未能关闭")

    @staticmethod
    def panel_title_visible():
        """在完整帧上检查到账面板标题；OCR 异常直接上抛，由调用方重试。"""
        auto.perform_ocr(raise_on_error=True)
        return any(text in REWARD_TITLES for _, (text, _) in auto.ocr_result)

    @staticmethod
    def find_gift():
        return auto.find_element(GIFT, "image", 0.9, crop=SUPPORT, scale_range=GIFT_SCALES,
                                 max_retries=3, retry_delay=0.3)
