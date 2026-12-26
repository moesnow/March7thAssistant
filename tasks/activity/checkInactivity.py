import time
from module.automation import auto
from module.logger import log
from tasks.base.task_steps import optional_reward
from .activitytemplate import ActivityTemplate


class CheckInActivity(ActivityTemplate):
    RECEIVE_PATH = "./assets/images/zh_CN/activity/double/receive.png"
    RECEIVE_FIN_PATH = "./assets/images/zh_CN/activity/double/receive_fin.png"
    RECEIVE2_PATH = "./assets/images/zh_CN/activity/double/receive2.png"
    RECEIVE_PATHS = (RECEIVE_PATH, RECEIVE_FIN_PATH, RECEIVE2_PATH)
    RECEIVE_TEXT = "领取"
    # 右侧活动内容区，避开左侧活动列表和顶部标题栏
    RECEIVE_TEXT_CROP = (260.0 / 1920, 260.0 / 1080, 1580.0 / 1920, 740.0 / 1080)
    CLOSE_PATH = "./assets/images/zh_CN/base/click_close.png"
    IMAGE_SIMILARITY_THRESHOLD = 0.8
    MAX_COLLECT_ATTEMPTS = 14

    def start(self):
        with optional_reward(f"{self.name}奖励"):
            return super().start()
        return True

    def _has_reward(self):
        for path in self.RECEIVE_PATHS:
            if pos := auto.find_element(path, "image", self.IMAGE_SIMILARITY_THRESHOLD):
                return pos
        return auto.find_element(
            self.RECEIVE_TEXT,
            "text",
            crop=self.RECEIVE_TEXT_CROP,
            include=False,
        )

    def _click_reward(self):
        for path in self.RECEIVE_PATHS:
            if auto.click_element(path, "image", self.IMAGE_SIMILARITY_THRESHOLD):
                return True
        return auto.click_element(
            self.RECEIVE_TEXT,
            "text",
            crop=self.RECEIVE_TEXT_CROP,
            include=False,
        )

    def _collect_rewards(self):
        collected = 0
        for _ in range(self.MAX_COLLECT_ATTEMPTS):
            if not self._click_reward():
                return collected, True
            collected += 1
            if not auto.click_element(
                self.CLOSE_PATH,
                "image",
                self.IMAGE_SIMILARITY_THRESHOLD,
                max_retries=10,
            ):
                log.warning(f"点击{self.name}领取后未检测到关闭提示，停止继续领取")
                return collected, False
            time.sleep(1)
        log.warning(f"{self.name}领取达到最大尝试次数（{self.MAX_COLLECT_ATTEMPTS}），停止继续领取")
        return collected, False

    def run(self):
        if self._has_reward():
            log.hr(f"检测到{self.name}奖励", 2)
            collected, completed = self._collect_rewards()
            if completed and collected > 0:
                log.info(f"领取{self.name}奖励完成")
            elif collected == 0:
                log.warning(f"检测到{self.name}奖励，但未能点击领取按钮")

        return True
