from abc import ABC, abstractmethod
from typing import Optional
from module.automation import auto
from module.logger import log
from .character_list import CharacterList
from tasks.base.list_drag import changed_ratio, drag_list
from tasks.challenge.presets import PresetTeam, normalize_preset_ocr_text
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
        self.regular_full_stars = False
        self.regular_completed = False
        self._auto_team_refresh_box = None
        self._auto_team_stage_resolver = None
        self._auto_team_box_refreshed = False
        self.character_list = CharacterList(auto)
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
        status = getattr(auto, "last_click_status", None)
        if isinstance(status, str) and status != "not_found":
            return False
        target_norm = normalize_preset_ocr_text(preset_name)
        ocr_result = getattr(auto, "ocr_result", None)
        if not target_norm or not isinstance(ocr_result, (list, tuple)):
            return False
        raw_candidates = []
        for item in ocr_result:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            box, text_info = item
            if not box or not isinstance(text_info, (list, tuple)) or not text_info:
                continue
            raw_text = text_info[0]
            if not isinstance(raw_text, str) or not raw_text.strip() or raw_text == preset_name:
                continue
            if normalize_preset_ocr_text(raw_text) == target_norm and raw_text not in raw_candidates:
                raw_candidates.append(raw_text)
        if not raw_candidates:
            return False
        fallback_target = raw_candidates[0] if len(raw_candidates) == 1 else tuple(raw_candidates)
        return bool(
            auto.click_element(fallback_target, "text", crop=crop, max_retries=2, retry_delay=0.3, include=False)
        )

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
        if not found and getattr(auto, "last_click_status", None) not in ("deadline_reached", "dispatch_failed"):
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
                    if getattr(auto, "last_click_status", None) in ("deadline_reached", "dispatch_failed"):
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

        # 先靠近怪物进入妨害/领域类秘技作用范围（如藿藿/昔涟/椒丘/瓦尔特等），再依次施放非开怪秘技并切开怪位开怪
        auto.press_key("w", 4)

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

        # 切换到开怪角色并施放开怪秘技与普攻
        if last_index is not None:
            auto.press_key(str(last_index))
            time.sleep(0.8)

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
