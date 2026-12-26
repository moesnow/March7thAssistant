import time
from tasks.base.base import Base
from module.notification.notification import NotificationLevel
from .basechallenge import BaseChallenge
from .stellar import StellarChallenge
from module.automation.screenshot import Screenshot
from module.screen import screen
from module.automation import auto
from module.config import cfg
from module.logger import log
from tasks.base.task_steps import optional_reward


class PureFiction(BaseChallenge):
    def __init__(self, team1, team2, level_range=(1, 4), hotkey_technique="e", auto_battle_detect_enable=True, *, team3=None, stellar_enable=False) -> None:
        super().__init__("虚构叙事", 12, hotkey_technique, auto_battle_detect_enable)
        self.team1 = team1
        self.team2 = team2
        self.level_range = level_range
        self.stellar = StellarChallenge(self, 4, team3, stellar_enable)

    def run(self):
        '''执行挑战'''
        self.regular_full_stars = False
        self.regular_completed = False
        self.stellar.validate_teams()
        log.hr(f"准备{self.name}", 0)
        self._prepare_skipped = False
        success = True
        if self.prepare():
            if self.stellar.enabled:
                success = self.stellar.run_selected_levels() is not False
            else:
                self.stellar.ensure_mode(False)
                regular_ok = self.start_challenges()
                self.regular_completed = bool(regular_ok)
                success = regular_ok is not False
                self.collect_rewards()
        else:
            success = bool(self._prepare_skipped)
        log.hr("完成", 2)
        return success

    def prepare(self):
        '''切换场景并判断是否刷新'''
        screen.change_to('guide4')

        if not auto.click_element(self.name, "text", max_retries=10, crop=(231.0 / 1920, 420.0 / 1080, 450.0 / 1920, 536.0 / 1080)):
            return False
        time.sleep(1)

        if not auto.find_element(self.name, "text", max_retries=10, crop=(689.0 / 1920, 285.0 / 1080, 970.0 / 1920, 474.0 / 1080), include=True):
            return False
        # 星启模式改在关卡页判断最高关星数（StellarChallenge._open_highest_level），未确认需开打前不提前刷新 Box。
        if not self.stellar.enabled and self.check_star_in_ocr_results(auto.ocr_result):
            self.save_timestamp_into_config()
            self._prepare_skipped = True
            return False

        if not self.stellar.enabled and self.ensure_auto_team_box_fresh():
            return self.prepare()

        if not auto.click_element("传送", "text", max_retries=10, need_ocr=False):
            return False

        if not auto.click_element(self.name, "text", max_retries=20, include=True, action="move", crop=(0.0 / 1920, 1.0 / 1080, 552.0 / 1920, 212.0 / 1080)):
            return False

        # 刷新后打开会出现本期buff的弹窗
        time.sleep(2)
        if auto.click_element("./assets/images/purefiction/start_story.png", "image", 0.7):
            auto.click_element(self.name, "text", max_retries=10, include=True, action="move", crop=(0.0 / 1920, 1.0 / 1080, 552.0 / 1920, 212.0 / 1080))

        # 刷新后打开会出现快速解锁弹窗
        time.sleep(2)
        if auto.find_element("选择最高解锁关卡", "text", include=True):
            result = auto.find_element("03", "text")
            auto.click_element_with_pos((result[0], result[0]))

        return True

    def save_timestamp_into_config(self):
        cfg.save_timestamp("purefiction_timestamp")

    def start_challenges(self):
        '''查找关卡并判断星数'''
        for level in range(self.level_range[0], self.level_range[1] + 1):
            # 查找关卡
            top_left = self.find_level(level)
            if not top_left:
                log.error(f"查找第{level}层失败")
                return False

            # 判断星数
            stars = self.judge_stars(top_left)
            log.info(f"第{level}层星数{stars}")
            if stars == self.max_star:
                continue

            if self.ensure_auto_team_box_fresh():
                if not self.prepare():
                    return False
                self.stellar.ensure_mode(False)

            if not self.start_challenge(level):
                log.error(f"第{level}层挑战失败")
                return False

            time.sleep(2)
            self.return_to_stage_list()
        return True

    def find_level(self, level, max_retries=4):
        '''查找关卡'''
        crop = (331.0 / 1920, 97.0 / 1080, 1562.0 / 1920, 798.0 / 1080)
        window = Screenshot.get_window(cfg.game_title_name)
        _, _, width, height = Screenshot.get_window_region(window)

        for _ in range(max_retries):
            result = auto.find_element(f"{level:02}", "text", max_retries=4, crop=crop, relative=True)
            if result:
                return (result[0][0] + width * crop[0], result[0][1] + height * crop[1])

        return False

    def judge_stars(self, top_left):
        '''判断星数'''
        window = Screenshot.get_window(cfg.game_title_name)
        _, _, width, height = Screenshot.get_window_region(window)
        crop = (top_left[0] / width, top_left[1] / height, 120 / 1920, 120 / 1080)
        count = auto.find_element("./assets/images/purefiction/star.png", "image_count", 0.6, crop=crop, pixel_bgr=[95, 198, 255])
        return count if count is not None and 0 <= count <= 3 else None

    def start_challenge(self, level):
        from utils.runs import DETAIL_TEXT, publish_detail
        publish_detail(DETAIL_TEXT["challenge"], level=level)
        '''开始挑战'''
        # 每个关卡挑战2次，status 用于判断是否交换配队
        for status in [True, False]:
            log.info(f"开始挑战第{level:02}层")

            if not auto.click_element(f"{level:02}", "text", max_retries=20, crop=(331.0 / 1920, 97.0 / 1080, 1562.0 / 1920, 798.0 / 1080)):
                log.error("点击关卡失败")
                return False

            # 准备关卡
            if not self.prepare_level(status):
                log.error("配置队伍失败")
                return False

            if not self.start_level():
                log.error("开始关卡失败")
                return False

            # 开始战斗
            if self.start_battle(status):
                self.max_level = level
                return True
            else:
                log.error("战斗失败")

        return False

    def prepare_level(self, status):
        '''配置队伍'''
        if auto.find_element("./assets/images/forgottenhall/team1.png", "image", 0.8, max_retries=10, crop=(592.0 / 1920, 556.0 / 1080, 256.0 / 1920, 424.0 / 1080)):
            if status:
                self.apply_stage_auto_teams(team_count=2)
                auto.click_element("./assets/images/forgottenhall/reset.png", "image", 0.8, max_retries=10, crop=(617.0 / 1920, 432.0 / 1080, 1294.0 / 1920, 510.0 / 1080))
                time.sleep(0.5)
                self.character_list.begin(self.team1, self.team2)
                if not self.select_characters(self.team1, "./assets/images/forgottenhall/team1.png"):
                    return False
                if not self.select_characters(self.team2, "./assets/images/forgottenhall/team2.png"):
                    return False
                if not self.select_buff():
                    return False
                return True
            else:
                auto.click_element("./assets/images/forgottenhall/switch.png", "image", 0.8, max_retries=10, crop=(617.0 / 1920, 432.0 / 1080, 1294.0 / 1920, 510.0 / 1080))
                time.sleep(0.5)
                return True
        return False

    def select_buff(self):
        '''选择增益效果'''
        for crop in ((1661 / 1920, 522 / 1080, 218 / 1920, 274 / 1080),
                     (1659 / 1920, 808 / 1080, 238 / 1920, 140 / 1080)):
            if not auto.click_element("./assets/images/purefiction/plus.png", "image", 0.8,
                                      max_retries=10, crop=crop):
                return False
            if not self.select_buff_effect():
                return False
        return True

    def start_level(self):
        '''开始关卡'''
        if auto.click_element("./assets/images/purefiction/start.png", "image", 0.8, max_retries=10, crop=(1546 / 1920, 962 / 1080, 343 / 1920, 62 / 1080)):
            self.click_message_box()
            return True
        return False

    def start_battle(self, status=True):
        '''开始战斗'''
        for i in [1, 2]:
            log.info(f"进入第{i}间")
            self.use_technique_and_attack_monster(getattr(self, f"team{i if status else 3 - i}"))

            if self.check_fight(30 * 60, final=(i == 2)):
                continue
            else:
                return False

        return True

    def is_battle_active(self):
        '''通过右上角暂停、倍速图标确认仍在战斗，不触发全局界面恢复'''
        return bool(
            auto.find_element("./assets/images/purefiction/battle_pause.png", "image", 0.9,
                              crop=(0.95, 0, 0.05, 0.08), scale_range=(0.65, 1.05))
            or auto.find_element("./assets/images/purefiction/battle_speed.png", "image", 0.9,
                                 crop=(0.83, 0, 0.07, 0.08), scale_range=(0.65, 1.05))
        )

    def check_fight(self, timeout, *, final=False):
        '''检查战斗是否结束'''
        log.info("进入战斗")
        time.sleep(5)

        start_time = time.monotonic()
        ready_frames = 0
        while time.monotonic() - start_time < timeout:
            if self.is_battle_active():
                ready_frames = 0
            else:
                # 新版普通关结算的返回按钮带有图标，优先识别文字并兼容原图片。
                if (auto.find_element("返回虚构叙事", "text", crop=(0.25, 0.75, 0.5, 0.25), include=True)
                        or auto.find_element("./assets/images/purefiction/back.png", "image", 0.9)):
                    failed = bool(
                        auto.find_element("失败", "text", crop=(0.3, 0.15, 0.4, 0.3), include=True)
                        or auto.find_element("./assets/images/purefiction/fail.png", "image", 0.9))
                    self.return_to_stage_list()
                    return not failed
                # 仅前一间可以等待下一间准备画面；最后一间必须等到结算返回按钮。
                if not final and auto.find_element("./assets/images/purefiction/prepare_fight.png", "image", 200000,
                                                   crop=(0, 0, 300 / 1920, 300 / 1080)):
                    ready_frames += 1
                    if ready_frames >= 2:
                        return True
                else:
                    ready_frames = 0
            if self.auto_battle_detect_enable and auto.find_element("./assets/images/share/base/not_auto.png", "image", 0.9, crop=(0.0 / 1920, 903.0 / 1080, 144.0 / 1920, 120.0 / 1080)):
                log.info("尝试开启自动战斗")
                auto.press_key(cfg.get_game_hotkey("hotkey_auto_battle", "v"))

            time.sleep(2)

        log.error("战斗超时")
        return False

    def return_to_stage_list(self):
        '''退出结算并确认已回到关卡列表'''
        for _ in range(5):
            if self.is_battle_active():
                time.sleep(2)
                continue
            if screen.check_screen('purefiction'):
                return
            # 点击可能只跳过结算动画，不能以点击成功代替界面确认。
            if not auto.click_element("返回虚构叙事", "text", crop=(0.25, 0.75, 0.5, 0.25), include=True):
                auto.click_element("./assets/images/purefiction/back.png", "image", 0.9)
            time.sleep(2)

        if not self.is_battle_active() and screen.check_screen('purefiction'):
            return
        log.error("结算后返回虚构叙事失败")
        raise RuntimeError("结算后返回虚构叙事失败")

    @optional_reward("虚构叙事奖励")
    def collect_rewards(self):
        '''领取奖励'''
        if self.max_level > 0:
            self.save_timestamp_into_config()
            time.sleep(2)
            self.return_to_stage_list()
            # 领取星琼
            if auto.click_element("./assets/images/share/base/RedExclamationMark.png", "image", 0.9, max_retries=5, crop=(1775.0 / 1920, 902.0 / 1080, 116.0 / 1920, 110.0 / 1080)):
                time.sleep(1)

                while auto.click_element("./assets/images/forgottenhall/receive.png", "image", 0.9, crop=(1081.0 / 1920, 171.0 / 1080, 500.0 / 1920, 736.0 / 1080)):
                    auto.click_element("./assets/images/zh_CN/base/click_close.png", "image", 0.9, max_retries=10)
                    time.sleep(1)

                Base.send_notification_with_screenshot(cfg.notify_template['LevelCleared'].format(name=self.name, level=self.max_level), NotificationLevel.ALL)

                auto.press_key("esc")
                time.sleep(1)
            else:
                log.error("领取星琼失败")
                Base.send_notification_with_screenshot(cfg.notify_template['LevelClearedWithIssue'].format(name=self.name, level=self.max_level), NotificationLevel.ERROR)
