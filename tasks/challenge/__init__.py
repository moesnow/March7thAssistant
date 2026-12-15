from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from utils.game_options import game_option_enabled
from .auto_team import resolve_teams_for_mode
from .memoryofchaos import MemoryOfChaos
from .memoryone import MemoryOne
from .purefiction import PureFiction
from .apocalyptic import Apocalyptic
from typing import Literal
from module.config import cfg


class ChallengeManager:
    def __init__(self):
        self.technique_key = cfg.get_game_hotkey("hotkey_technique", "e")
        self.auto_battle_detect = game_option_enabled(cfg, "auto_battle_detect_enable")
        self.game_modes = {
            "memoryofchaos": MemoryOfChaos(cfg.forgottenhall_team1, cfg.forgottenhall_team2, cfg.forgottenhall_level, self.technique_key, self.auto_battle_detect,
                                          team3=cfg.get_value("forgottenhall_team3", [["DanHeng", -1]]) or [["DanHeng", -1]],
                                          stellar_enable=bool(cfg.get_value("forgottenhall_stellar_enable", False))),
            "purefiction": PureFiction(cfg.purefiction_team1, cfg.purefiction_team2, cfg.purefiction_level, self.technique_key, self.auto_battle_detect,
                                      team3=cfg.get_value("purefiction_team3", [["DanHeng", -1]]) or [["DanHeng", -1]],
                                      stellar_enable=bool(cfg.get_value("purefiction_stellar_enable", False))),
            "memoryone": MemoryOne(cfg.daily_memory_one_team, self.technique_key, self.auto_battle_detect),
            "apocalyptic": Apocalyptic(cfg.apocalyptic_team1, cfg.apocalyptic_team2, cfg.apocalyptic_level, self.technique_key, self.auto_battle_detect,
                                      team3=cfg.get_value("apocalyptic_team3", [["DanHeng", -1]]) or [["DanHeng", -1]],
                                      stellar_enable=bool(cfg.get_value("apocalyptic_stellar_enable", False))),
        }

    def _apply_auto_team(self, mode: str, game_mode):
        if mode not in ("memoryofchaos", "purefiction", "apocalyptic"):
            return
        team1, team2, team3 = resolve_teams_for_mode(
            mode,
            cfg,
            fallback_team1=game_mode.team1,
            fallback_team2=game_mode.team2,
            fallback_team3=game_mode.stellar.team3,
            stellar_enable=bool(game_mode.stellar.enabled),
        )
        game_mode.team1 = team1
        game_mode.team2 = team2
        game_mode.stellar.team3 = team3

    def run(self, mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
        game_mode = self.game_modes.get(mode)
        if mode == "memoryone":
            return game_mode.run(count)
        self._apply_auto_team(mode, game_mode)
        game_mode.run()

        # 常规模式满星保底后，若开启了自动追打星启模式，自动切 3 队尝试更高收益的星启最终关
        if (
            mode in ("memoryofchaos", "purefiction", "apocalyptic")
            and not game_mode.stellar.enabled
            and cfg.get_value("challenge_auto_stellar_after_full_stars", False) is True
        ):
            log.info(f"[{mode}] 常规模式已完成，自动尝试切换星启模式（3 队）挑战更高星启成绩")
            game_mode.stellar.enabled = True
            try:
                self._apply_auto_team(mode, game_mode)
                game_mode.run()
            except FATAL_GAME_ERRORS:
                raise
            except Exception as err:
                log.warning(f"[{mode}] 自动尝试星启模式失败（不影响已完成的常规模式成绩）：{err}")
            finally:
                game_mode.stellar.enabled = False


def start(mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
    challenge_manager = ChallengeManager()
    challenge_manager.run(mode, count)


def start_memory_one(count=1):
    if cfg.daily_memory_one_enable:
        challenge_manager = ChallengeManager()
        return challenge_manager.run("memoryone", count)
