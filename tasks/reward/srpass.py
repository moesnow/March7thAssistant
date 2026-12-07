from module.screen import screen
from module.automation import auto
from module.logger import log
from tasks.base.task_steps import optional_reward
from .receipt import RewardError, close_item_reward, confirm_item_reward
from .rewardtemplate import RewardTemplate
import time


RECEIVE = "./assets/images/zh_CN/reward/pass/one_key_receive.png"


class SRPass(RewardTemplate):
    def run(self):
        with optional_reward("无名勋礼任务经验"):
            if auto.click_element(RECEIVE, "image", 0.8):
                # 等待可能出现的升级动画
                time.sleep(3)

        # 等级奖励与「无名客的荣勋」是否解锁无关：未解锁时页面会出现 lock.png，
        # 购买后挂锁不再出现，但等级奖励依然可以一键领取，不能拿挂锁当作领取前置条件。
        screen.change_to('pass1')
        if not self.collect_level_rewards():
            log.info("无名勋礼暂无可领取的等级奖励")
        return True

    @staticmethod
    def collect_level_rewards():
        button = auto.find_element(RECEIVE, "image", 0.8, max_retries=4, retry_delay=0.3)
        if not button:
            return False
        if not auto.click_element_with_pos(button):
            raise RewardError("无名勋礼一键领取无法点击")
        confirm_item_reward("无名勋礼等级奖励")
        close_item_reward()
        return True
