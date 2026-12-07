import time

from module.automation import auto
from module.logger import log
from module.screen import screen
from .receipt import ITEM_POPUP, RewardError, close_item_reward, confirm_item_reward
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

    @staticmethod
    def close_support_panel():
        """「支援奖励」面板没有关闭按钮：ESC 收起后要确认标题消失且已回到漫游签证页。"""
        for attempt in range(2):
            if not auto.press_key("esc"):
                log.warning(f"收起支援奖励面板的 ESC 未派发（{attempt + 1}/2）")
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                # 覆盖层下面的漫游签证页仍然可识别，只看到背景页不能算面板已收起；
                # 两个判断都基于同一张完整截图，避免拿到被 crop 过的局部帧。
                auto.take_screenshot()
                title_gone = not auto.find_element(REWARD_TITLES, "text", crop=ITEM_POPUP,
                                                  take_screenshot=False)
                if title_gone and screen.check_screen("visa", take_screenshot=False):
                    return
                time.sleep(0.5)
        raise RewardError("支援奖励面板未能关闭")

    @staticmethod
    def find_gift():
        return auto.find_element(GIFT, "image", 0.9, crop=SUPPORT, scale_range=GIFT_SCALES,
                                 max_retries=3, retry_delay=0.3)
