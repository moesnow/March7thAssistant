from abc import ABC, abstractmethod
from typing import Optional
from module.automation import auto
from module.logger import log
from .character_list import CharacterList
import time
from time import monotonic as _real_monotonic


class BaseChallenge(ABC):
    def __init__(self, name: str, total_star: Optional[int], hotkey_technique: str, auto_battle_detect_enable: bool) -> None:
        self.name = name
        self.total_star = total_star
        self.hotkey_technique = hotkey_technique
        self.auto_battle_detect_enable = auto_battle_detect_enable
        self.max_level = 0
        self.max_star = 3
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
                    return True
                else:
                    return False
        return False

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
        # 仅在本地前台模式激活游戏窗口，绝不在后台模式或本轮已锁定为云游戏时抢占本地前台焦点
        if hasattr(auto, "find_element") and hasattr(auto, "input_handler"):
            try:
                from module.config import cfg
                from module.config.platform import get_control_backend
                from tasks.base.task_steps import FATAL_GAME_ERRORS
                is_bg = getattr(auto.input_handler, "is_background", False) is True
                if get_control_backend(cfg) == "local" and not is_bg:
                    from tasks import game
                    game.switch_to_game()
                    time.sleep(0.3)
            except FATAL_GAME_ERRORS:
                raise
            except Exception as err:
                log.debug(f"开怪前切换游戏窗口失败（继续尝试）：{err}")

        # 等待第 1/2 间过渡加载完成，确认已进入准备战斗场景后再走位与施放秘技（同时关闭末日幻影星启等首领特性弹窗）
        if hasattr(auto, "find_element"):
            monotonic_fn = getattr(time, "monotonic", _real_monotonic)
            wait_deadline = monotonic_fn() + 20.0
            dismissed_popups = 0
            for _ in range(40):
                if dismissed_popups < 3 and auto.click_element(
                    "点击空白处关闭", "text", crop=(0.30, 0.70, 0.40, 0.25), max_retries=1, include=True
                ):
                    dismissed_popups += 1
                    time.sleep(1.0)
                    continue
                if monotonic_fn() >= wait_deadline or self.is_on_prepare_screen(auto):
                    break
                time.sleep(0.5)

        # 先在安全距离施放所有增益/状态类秘技（count > 0），避免先贴脸被怪偷袭或触发提前进战而跳过后排秘技
        last_index = None
        for index, (_, count) in enumerate(team, 1):
            if count > 0:
                auto.press_key(str(index))
                time.sleep(0.8)
                for _ in range(count):
                    auto.press_key(self.hotkey_technique)
                    time.sleep(1.5)
            elif count == -1:
                last_index = index

        # 切换到开怪角色后再靠近怪物并开怪
        if last_index is not None:
            auto.press_key(str(last_index))
            time.sleep(0.8)

        # 靠近怪物并施放开怪秘技与普攻
        auto.press_key("w", 4)
        auto.press_key(self.hotkey_technique)
        time.sleep(1.2)
        for _ in range(3):
            auto.press_mouse()
            time.sleep(1)

        # 等待秘技演出/入战过渡，避免演出短暂隐藏 HUD 时误判为已入战
        time.sleep(2.5)

        # 若仍停留在准备战斗界面（如秘技带隐身/妨害/位移或距离略远未打到怪），切换其他角色并补近身普攻确保真正入战
        team_len = max(1, len(team))
        for attempt in range(8):
            if self.is_in_battle_hud(auto) or self.is_on_settlement_or_pause_screen(auto):
                break
            if hasattr(auto, "click_element") and auto.click_element(
                "点击空白处关闭", "text", crop=(0.30, 0.70, 0.40, 0.25), max_retries=1, include=True
            ):
                log.info("检测到入战前首领/提示弹窗，已关闭并重新开怪")
                time.sleep(1.0)
            if not self.is_on_prepare_screen(auto):
                time.sleep(1.5)
                if (
                    self.is_in_battle_hud(auto)
                    or self.is_on_settlement_or_pause_screen(auto)
                    or not self.is_on_prepare_screen(auto)
                ):
                    break
            slot = ((attempt + 1) % team_len) + 1
            log.info(f"检测到仍停留在准备战斗界面，切换 {slot} 号位补近身开怪（第 {attempt + 1}/8 次）")
            auto.press_key(str(slot))
            time.sleep(0.5)
            auto.press_key("w", 2.8)
            for _ in range(3):
                auto.press_mouse()
                time.sleep(0.4)
            time.sleep(2.0)

    @staticmethod
    def is_on_settlement_or_pause_screen(auto_client=None):
        client = auto if auto_client is None else auto_client
        if not hasattr(client, "find_element"):
            return False
        return bool(
            client.find_element("返回忘却之庭", "text", crop=(0.25, 0.75, 0.5, 0.25), include=True)
            or client.find_element("返回虚构叙事", "text", crop=(0.25, 0.75, 0.5, 0.25), include=True)
            or client.find_element("返回末日幻影", "text", crop=(0.25, 0.75, 0.5, 0.25), include=True)
            or client.find_element("./assets/images/forgottenhall/back.png", "image", 0.9)
            or client.find_element("./assets/images/forgottenhall/again.png", "image", 0.9)
            or client.find_element("./assets/images/forgottenhall/pause.png", "image", 0.9)
            or client.find_element("失败", "text", crop=(0.3, 0.15, 0.4, 0.3), include=True)
        )

    @staticmethod
    def is_in_battle_hud(auto_client=None):
        client = auto if auto_client is None else auto_client
        if not hasattr(client, "find_element"):
            return True
        return bool(
            client.find_element("./assets/images/purefiction/battle_pause.png", "image", 0.88,
                                crop=(0.94, 0, 0.06, 0.09), scale_range=(0.65, 1.05))
            or client.find_element("./assets/images/purefiction/battle_speed.png", "image", 0.88,
                                   crop=(0.82, 0, 0.08, 0.09), scale_range=(0.65, 1.05))
        )

    @staticmethod
    def is_on_prepare_screen(auto_client=None):
        client = auto if auto_client is None else auto_client
        if not hasattr(client, "find_element"):
            return False
        return bool(
            client.find_element("./assets/images/purefiction/prepare_fight.png", "image", 200000,
                                crop=(0, 0, 300 / 1920, 300 / 1080))
            or client.find_element("查看详情", "text", crop=(0.0, 0.24, 0.14, 0.08), max_retries=1, include=True)
            or client.find_element("剩余轮", "text", crop=(0.0, 0.28, 0.22, 0.20), max_retries=1, include=True)
        )
