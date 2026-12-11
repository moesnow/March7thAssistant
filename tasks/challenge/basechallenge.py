from abc import ABC, abstractmethod
from typing import Optional
from module.automation import auto
from module.logger import log
from tasks.base.list_drag import changed_ratio, drag_list
from tasks.challenge.presets import PresetTeam, normalize_preset_ocr_text
import time


class BaseChallenge(ABC):
    def __init__(self, name: str, total_star: Optional[int], hotkey_technique: str, auto_battle_detect_enable: bool) -> None:
        self.name = name
        self.total_star = total_star
        self.hotkey_technique = hotkey_technique
        self.auto_battle_detect_enable = auto_battle_detect_enable
        self.max_level = 0
        self.max_star = 3
        self._prepare_skipped = False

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

    def uses_preset_teams(self):
        '''是否使用游戏内「预设编队」配队'''
        teams = [getattr(self, "team1", None), getattr(self, "team2", None)]
        stellar = getattr(self, "stellar", None)
        if stellar is not None:
            teams.append(getattr(stellar, "team3", None))
        return any(isinstance(team, PresetTeam) for team in teams)

    @staticmethod
    def _snapshot_image(screenshot):
        if screenshot is not None and hasattr(screenshot, "convert") and hasattr(screenshot, "copy"):
            return screenshot.copy()
        return None

    @staticmethod
    def _click_preset_name(preset_name, crop):
        if auto.click_element(preset_name, "text", crop=crop, max_retries=2, retry_delay=0.3, include=False):
            return True
        target_norm = normalize_preset_ocr_text(preset_name)
        ocr_result = getattr(auto, "ocr_result", None)
        if not target_norm or not isinstance(ocr_result, (list, tuple)):
            return False
        for item in ocr_result:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            box, text_info = item
            if not box or not isinstance(text_info, (list, tuple)) or not text_info:
                continue
            if normalize_preset_ocr_text(text_info[0]) == target_norm:
                pos = auto.calculate_text_position(box, relative=False)
                if pos and auto.click_element_with_pos(pos):
                    return True
        return False

    def select_preset_team(self, preset_name, team_image_path, *, switch_team=True):
        '''通过游戏内「预设编队」标签选择队伍'''
        preset_name = str(preset_name or "").strip()
        if not preset_name:
            log.error("预设编队名称为空")
            return False
        if switch_team and not auto.click_element(
            team_image_path, "image", 0.8, max_retries=10,
            crop=(592.0 / 1920, 556.0 / 1080, 256.0 / 1920, 424.0 / 1080),
        ):
            return False
        time.sleep(0.8)

        preset_tab_crop = (6 / 1920, 8 / 1080, 578 / 1920, 168 / 1080)
        preset_list_crop = (6 / 1920, 116 / 1080, 520 / 1920, 880 / 1080)
        if not auto.click_element("预设编队", "text", crop=preset_tab_crop, max_retries=5, retry_delay=0.3, include=False):
            log.error("未找到「预设编队」标签页")
            return False
        time.sleep(0.8)

        found = self._click_preset_name(preset_name, preset_list_crop)
        if not found:
            # 依次向下、向上有限翻页查找，兼顾游戏记忆上次列表滚动位置的场景。
            for start, end in (
                ((300 / 1920, 840 / 1080), (300 / 1920, 350 / 1080)),
                ((300 / 1920, 350 / 1080), (300 / 1920, 840 / 1080)),
            ):
                unchanged = 0
                for _ in range(8):
                    before = self._snapshot_image(getattr(auto, "screenshot", None))
                    if not drag_list(auto, start, end, crop=preset_list_crop, duration=0.8):
                        break
                    after = self._snapshot_image(getattr(auto, "screenshot", None))
                    time.sleep(0.3)
                    if self._click_preset_name(preset_name, preset_list_crop):
                        found = True
                        break
                    if before is not None and after is not None:
                        unchanged = unchanged + 1 if changed_ratio(before, after) <= 0.01 else 0
                        if unchanged >= 2:
                            break
                if found:
                    break

        if not found:
            log.error(f"未找到预设编队「{preset_name}」")
            return False

        log.info(f"已选择预设编队：{preset_name}")
        time.sleep(0.6)
        # 仅在识别到居中双按钮弹窗（「取消」与「确认」同屏）时点击确认，避免误触末日幻影右下角「确认」。
        if (auto.find_element("取消", "text", crop=(0.24, 0.56, 0.28, 0.22), include=False)
                and auto.find_element("确认", "text", crop=(0.48, 0.56, 0.28, 0.22), include=False)):
            auto.click_element("确认", "text", crop=(0.48, 0.56, 0.28, 0.22), max_retries=3, retry_delay=0.3, include=False)
            time.sleep(0.6)
        # 尝试关闭命途切换窗口
        if auto.click_element("切换命途", "text", offset=(0, -68), crop=(804 / 1920, 8 / 1080, 154 / 1920, 294 / 1080)):
            time.sleep(0.5)
        return True

    def select_characters(self, team_config, team_image_path, *, switch_team=True):
        '''选择角色（预设编队模式下改为通过游戏内「预设编队」标签选择）'''
        if isinstance(team_config, PresetTeam):
            return self.select_preset_team(team_config.name, team_image_path, switch_team=switch_team)
        # 切换队伍
        if not switch_team or auto.click_element(team_image_path, "image", 0.8, max_retries=10, crop=(592.0 / 1920, 556.0 / 1080, 256.0 / 1920, 424.0 / 1080)):
            time.sleep(1)
            list_crop = (30 / 1920, 115 / 1080, 530 / 1920, 810 / 1080)
            auto.take_screenshot(crop=list_crop)
            # 选择角色
            for character in team_config:
                scrolling_counter = 0  # 统计滚动次数
                max_scroll_times = 4  # 最大滚动次数
                while (not auto.click_element(f"./assets/images/share/character/{character[0]}.png", "image", 0.7,
                                              max_retries=10, take_screenshot=True, crop=list_crop)):
                    if scrolling_counter > max_scroll_times:
                        # 滚动超过2页强制结束
                        log.info(f"{character[0]}未找到")
                        return False
                    if not drag_list(auto, (430 / 1920, 840 / 1080), (430 / 1920, 350 / 1080),
                                     crop=list_crop, duration=1.0):
                        return False
                    time.sleep(0.5)
                    scrolling_counter += 1
                for _ in range(scrolling_counter):
                    # 尝试向上滚动 恢复初始位置
                    if not drag_list(auto, (430 / 1920, 350 / 1080), (430 / 1920, 840 / 1080),
                                     crop=list_crop, duration=1.0):
                        return False
                    time.sleep(0.5)
                time.sleep(0.5)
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
