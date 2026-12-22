from abc import ABC, abstractmethod
from typing import Optional
from module.automation import auto
from module.logger import log
from .character_list import CharacterList
import time


class BaseChallenge(ABC):
    def __init__(self, name: str, total_star: Optional[int], hotkey_technique: str, auto_battle_detect_enable: bool) -> None:
        self.name = name
        self.total_star = total_star
        self.hotkey_technique = hotkey_technique
        self.auto_battle_detect_enable = auto_battle_detect_enable
        self.max_level = 0
        self.max_star = 3
        self.regular_full_stars = False
        self.regular_completed = False
        self._auto_team_refresh_box = None
        self._auto_team_stage_resolver = None
        self._auto_team_box_refreshed = False
        self.character_list = CharacterList(auto)

    @abstractmethod
    def run(self):
        '''执行挑战'''
        pass

    def prepare(self):
        '''切换场景并判断是否刷新'''
        raise NotImplementedError

    def start_challenges(self):
        '''查找关卡并判断星数'''
        raise NotImplementedError

    def start_challenge(self):
        '''开始挑战'''
        raise NotImplementedError

    def prepare_level(self):
        '''配置队伍'''
        raise NotImplementedError

    def start_level(self):
        '''开始关卡'''
        raise NotImplementedError

    def start_battle(self):
        '''开始战斗'''
        raise NotImplementedError

    def check_fight(self):
        '''检查战斗是否结束'''
        raise NotImplementedError

    def collect_rewards(self):
        '''领取奖励'''
        raise NotImplementedError

    def check_star_in_ocr_results(self, ocr_results):
        '''根据星数判断是否刷新'''
        target_format = f"/{self.total_star}"
        for box in ocr_results:
            text = box[1][0]
            if target_format in text:
                text = text.replace("*", "")
                log.info(f"星数：{text}")
                current_star, _ = text.split('/')
                if current_star == str(self.total_star):
                    log.info(f"{self.name}未刷新")
                    self.regular_full_stars = True
                    return True
                else:
                    return False
        return False

    def verify_total_full_stars(self) -> bool:
        """在指南页核验本期常规总星数是否已达满星（如 36/36 或 12/12）。"""
        if self.regular_full_stars:
            return True
        from module.screen import screen
        screen.change_to("guide4")
        tab_text = "忘却之庭" if self.name == "混沌回忆" else ("日幻影" if self.name == "末日幻影" else self.name)
        tab_crop = (
            (274.0 / 1920, 419.0 / 1080, 670.0 / 1920, (419.0 + 322.0) / 1080)
            if self.name == "末日幻影"
            else (231.0 / 1920, 420.0 / 1080, 450.0 / 1920, 536.0 / 1080)
        )
        if not auto.click_element(tab_text, "text", max_retries=10, crop=tab_crop, include=(self.name == "末日幻影")):
            return False
        time.sleep(1)
        find_text = "日幻影" if self.name == "末日幻影" else self.name
        if not auto.find_element(find_text, "text", max_retries=10, crop=(689.0 / 1920, 285.0 / 1080, 970.0 / 1920, 474.0 / 1080), include=True):
            return False
        return bool(self.check_star_in_ocr_results(auto.ocr_result))

    def ensure_auto_team_box_fresh(self) -> bool:
        """确认深渊未满星即将进本前按需刷新角色 Box（单次运行最多触发一次）。"""
        if self._auto_team_box_refreshed or not callable(self._auto_team_refresh_box):
            return False
        self._auto_team_box_refreshed = True
        return bool(self._auto_team_refresh_box())

    def apply_stage_auto_teams(self, *, team_count: int = 2) -> None:
        """在编队界面实时读取当期 Buff、各节点弱点与污染等级并刷新自动配队，并在清空游戏编队前校验生效队伍。"""
        if not callable(self._auto_team_stage_resolver):
            return
        from tasks.challenge.auto_team import read_stage_context
        stage_context = read_stage_context(team_count=team_count)
        self._auto_team_stage_resolver(stage_context, team_count)
        stellar = getattr(self, "stellar", None)
        if stellar is not None and callable(getattr(stellar, "validate_teams", None)):
            stellar.validate_teams(check_teams=True, team_count=team_count)

    def select_characters(self, team_config, team_image_path, *, switch_team=True):
        '''选择角色'''
        # 切换队伍
        if not switch_team or auto.click_element(team_image_path, "image", 0.8, max_retries=10, crop=(592.0 / 1920, 556.0 / 1080, 256.0 / 1920, 424.0 / 1080)):
            time.sleep(1)
            if not self.character_list.select(team_config):
                return False
            time.sleep(0.5)
            # 尝试关闭命途切换窗口
            if auto.click_element("切换命途", "text", offset=(0, -68), crop=(804 / 1920, 8 / 1080, 154 / 1920, 294 / 1080)):
                time.sleep(0.5)
            return True
        return False

    def select_buff_effect(self):
        '''等待增益弹窗，选择效果并确认已装配'''
        confirm = "./assets/images/purefiction/confirm.png"
        button_crop = (1546 / 1920, 900 / 1080, 343 / 1920, 170 / 1080)
        # 以“装配效果”按钮确认弹窗已展开，避免点击编队背景中的相似箭头。
        if not auto.find_element(confirm, "image", 0.8, max_retries=10, crop=button_crop):
            log.error("未等到增益效果选择弹窗")
            return False
        for _ in range(3):
            if not auto.click_element("./assets/images/purefiction/choose.png", "image", 0.8,
                                      max_retries=10, crop=(0.25, 0.1, 0.25, 0.6)):
                log.error("未找到增益选项")
                return False
            time.sleep(0.5)
            if not auto.click_element(confirm, "image", 0.8, max_retries=5, crop=button_crop):
                return False
            for _ in range(5):
                time.sleep(0.5)
                if not auto.find_element(confirm, "image", 0.8, crop=button_crop):
                    return True
            log.warning("装配效果后弹窗未关闭，重新选择增益")
        log.error("增益效果装配失败")
        return False

    def click_message_box(self):
        '''等待游戏加载并点击弹窗'''
        if auto.find_element("空白", "text", max_retries=120, crop=(12.0 / 1920, 731.0 / 1080, 1904.0 / 1920, 280.0 / 1080), include=True):
            time.sleep(1)
            # 关闭弹窗
            auto.press_key("esc")
            time.sleep(1)

    def use_technique_and_attack_monster(self, team):
        '''使用秘技并攻击怪物'''
        # 靠近怪物
        auto.press_key("w", 4)

        # 使用秘技
        last_index = None
        for index, (_, count) in enumerate(team, 1):
            if count > 0:
                auto.press_key(str(index))
                time.sleep(1)
                for _ in range(count):
                    auto.press_key(self.hotkey_technique)
                    time.sleep(1)
            elif count == -1:
                last_index = index

        # 切换到开怪角色
        if last_index is not None:
            auto.press_key(str(last_index))
            time.sleep(1)

        # 开怪
        auto.press_key(self.hotkey_technique)
        for _ in range(3):
            auto.press_mouse()
            time.sleep(1)
