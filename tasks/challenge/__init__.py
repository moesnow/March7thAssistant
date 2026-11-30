from utils.game_options import game_option_enabled
from .memoryofchaos import MemoryOfChaos
from .memoryone import MemoryOne
from .purefiction import PureFiction
from .apocalyptic import Apocalyptic
from typing import Literal
from module.config import cfg
from tasks.challenge.presets import build_preset_team


class ChallengeManager:
    @staticmethod
    def _resolve_teams(prefix: str):
        if bool(cfg.get_value(f"{prefix}_preset_enable", False)):
            library = cfg.get_value("challenge_preset_teams", []) or []
            return (
                build_preset_team(library, cfg.get_value(f"{prefix}_preset_team1", "")),
                build_preset_team(library, cfg.get_value(f"{prefix}_preset_team2", "")),
                build_preset_team(library, cfg.get_value(f"{prefix}_preset_team3", "")),
            )
        return (
            getattr(cfg, f"{prefix}_team1"),
            getattr(cfg, f"{prefix}_team2"),
            cfg.get_value(f"{prefix}_team3", [["DanHeng", -1]]) or [["DanHeng", -1]],
        )

    def __init__(self):
        technique_key = cfg.get_game_hotkey("hotkey_technique", "e")
        auto_battle = game_option_enabled(cfg, "auto_battle_detect_enable")
        fh_team1, fh_team2, fh_team3 = self._resolve_teams("forgottenhall")
        pf_team1, pf_team2, pf_team3 = self._resolve_teams("purefiction")
        ap_team1, ap_team2, ap_team3 = self._resolve_teams("apocalyptic")
        self.game_modes = {
            "memoryofchaos": MemoryOfChaos(fh_team1, fh_team2, cfg.forgottenhall_level, technique_key, auto_battle,
                                           team3=fh_team3,
                                           stellar_enable=bool(cfg.get_value("forgottenhall_stellar_enable", False))),
            "purefiction": PureFiction(pf_team1, pf_team2, cfg.purefiction_level, technique_key, auto_battle,
                                       team3=pf_team3,
                                       stellar_enable=bool(cfg.get_value("purefiction_stellar_enable", False))),
            "memoryone": MemoryOne(cfg.daily_memory_one_team, technique_key, auto_battle),
            "apocalyptic": Apocalyptic(ap_team1, ap_team2, cfg.apocalyptic_level, technique_key, auto_battle,
                                       team3=ap_team3,
                                       stellar_enable=bool(cfg.get_value("apocalyptic_stellar_enable", False))),
        }

    def run(self, mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
        game_mode = self.game_modes.get(mode)
        if mode == "memoryone":
            return game_mode.run(count)
        else:
            game_mode.run()


def start(mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
    challenge_manager = ChallengeManager()
    challenge_manager.run(mode, count)


def start_memory_one(count=1):
    if cfg.daily_memory_one_enable:
        challenge_manager = ChallengeManager()
        return challenge_manager.run("memoryone", count)


def sync_presets():
    from tasks.challenge.preset_sync import sync_preset_teams
    return sync_preset_teams(allow_skip_on_error=False)


def auto_sync_presets():
    from tasks.challenge.preset_sync import auto_sync_on_game_entry
    return auto_sync_on_game_entry()
