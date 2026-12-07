import time

from module.automation import auto
from module.logger import log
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
            # 「支援奖励」面板没有关闭按钮，按 ESC 收起后回到漫游签证页。
            auto.press_key("esc")
            time.sleep(0.6)
        return True

    @staticmethod
    def find_gift():
        return auto.find_element(GIFT, "image", 0.9, crop=SUPPORT, scale_range=GIFT_SCALES,
                                 max_retries=3, retry_delay=0.3)
