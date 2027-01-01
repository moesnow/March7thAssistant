from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from utils.game_options import game_option_enabled
from .auto_team import load_exported_characters, needs_box_refresh, resolve_teams_for_mode
from .memoryofchaos import MemoryOfChaos
from .memoryone import MemoryOne
from .purefiction import PureFiction
from .apocalyptic import Apocalyptic
from typing import Literal
from module.config import cfg
from tasks.challenge.presets import PresetTeam, build_preset_team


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
        self.technique_key = cfg.get_game_hotkey("hotkey_technique", "e")
        self.auto_battle_detect = game_option_enabled(cfg, "auto_battle_detect_enable")
        fh_team1, fh_team2, fh_team3 = self._resolve_teams("forgottenhall")
        pf_team1, pf_team2, pf_team3 = self._resolve_teams("purefiction")
        ap_team1, ap_team2, ap_team3 = self._resolve_teams("apocalyptic")
        self.game_modes = {
            "memoryofchaos": MemoryOfChaos(fh_team1, fh_team2, cfg.forgottenhall_level, self.technique_key, self.auto_battle_detect,
                                           team3=fh_team3,
                                           stellar_enable=bool(cfg.get_value("forgottenhall_stellar_enable", False))),
            "purefiction": PureFiction(pf_team1, pf_team2, cfg.purefiction_level, self.technique_key, self.auto_battle_detect,
                                       team3=pf_team3,
                                       stellar_enable=bool(cfg.get_value("purefiction_stellar_enable", False))),
            "memoryone": MemoryOne(cfg.daily_memory_one_team, self.technique_key, self.auto_battle_detect),
            "apocalyptic": Apocalyptic(ap_team1, ap_team2, cfg.apocalyptic_level, self.technique_key, self.auto_battle_detect,
                                       team3=ap_team3,
                                       stellar_enable=bool(cfg.get_value("apocalyptic_stellar_enable", False))),
        }

    @staticmethod
    def _range_includes_highest(game_mode) -> bool:
        level_range = getattr(game_mode, "level_range", None)
        highest = getattr(getattr(game_mode, "stellar", None), "highest_level", None)
        if not level_range or len(level_range) < 2 or highest is None:
            return False
        return int(level_range[0]) <= int(highest) <= int(level_range[1])

    def _apply_auto_team(self, mode: str, game_mode, *, manual_teams=None):
        if mode not in ("memoryofchaos", "purefiction", "apocalyptic"):
            return
        fb1, fb2, fb3 = manual_teams if manual_teams is not None else (
            game_mode.team1,
            game_mode.team2,
            game_mode.stellar.team3,
        )
        if not cfg.get_value("challenge_auto_team_enable", False):
            game_mode._auto_team_refresh_box = None
            game_mode._auto_team_stage_resolver = None
            return

        need_three_teams = bool(game_mode.stellar.enabled) and self._range_includes_highest(game_mode)
        # 进本前仅读本地已有缓存做初始占位，避免已满星跳过时白白执行角色导出；真正进本前再由钩子自动刷新。
        try:
            session_characters = load_exported_characters(cfg, allow_export=False)
        except FATAL_GAME_ERRORS:
            raise
        except Exception as err:
            log.warning(f"[{mode}] 读取本地角色面板缓存失败，暂以手动队伍占位：{err}")
            session_characters = []
        team1, team2, team3 = resolve_teams_for_mode(
            mode,
            cfg,
            fallback_team1=fb1,
            fallback_team2=fb2,
            fallback_team3=fb3,
            stellar_enable=need_three_teams,
            allow_export=False,
            characters=session_characters or None,
        )
        game_mode.team1 = team1
        game_mode.team2 = team2
        game_mode.stellar.team3 = team3
        game_mode._auto_team_box_refreshed = False

        def _refresh_box() -> bool:
            if not needs_box_refresh(cfg):
                return False
            refreshed = load_exported_characters(cfg, allow_export=True)
            if refreshed:
                session_characters[:] = refreshed
            t1, t2, t3 = resolve_teams_for_mode(
                mode,
                cfg,
                fallback_team1=fb1,
                fallback_team2=fb2,
                fallback_team3=fb3,
                stellar_enable=need_three_teams,
                allow_export=False,
                characters=session_characters or None,
            )
            game_mode.team1 = t1
            game_mode.team2 = t2
            game_mode.stellar.team3 = t3
            return True

        def _resolve_for_stage(stage_context, team_count: int) -> None:
            use_three = team_count == 3
            t1, t2, t3 = resolve_teams_for_mode(
                mode,
                cfg,
                fallback_team1=fb1,
                fallback_team2=fb2,
                fallback_team3=fb3,
                stellar_enable=use_three,
                stage_context=stage_context,
                allow_export=False,
                characters=session_characters or None,
            )
            game_mode.team1 = t1
            game_mode.team2 = t2
            if use_three:
                game_mode.stellar.team3 = t3

        game_mode._auto_team_refresh_box = _refresh_box
        game_mode._auto_team_stage_resolver = _resolve_for_stage

    @staticmethod
    def _recover_after_stellar_failure() -> bool:
        """星启追打失败后确认已回到可操作界面，避免把残留异常现场静默标成成功。"""
        try:
            from module.screen import screen
            if screen.check_screen("main") or screen.check_screen("guide4"):
                return True
            screen.change_to("main")
            return bool(screen.check_screen("main"))
        except FATAL_GAME_ERRORS:
            raise
        except Exception as rec_err:
            log.warning(f"星启追打失败后画面恢复未确认：{rec_err}")
            return False

    @staticmethod
    def _clone_team(team):
        if isinstance(team, PresetTeam):
            return PresetTeam(team.name, team, missing=team.missing)
        if isinstance(team, list):
            return [list(slot) if isinstance(slot, (list, tuple)) else slot for slot in team]
        return team

    def run(self, mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
        game_mode = self.game_modes.get(mode)
        if mode == "memoryone":
            return game_mode.run(count)
        # 在首次覆盖前快照完整原始手动/预设阵容（保留 PresetTeam 类型与名称），确保任何阶段回退都不会丢预设或混拼队伍
        manual_teams = (
            self._clone_team(game_mode.team1),
            self._clone_team(game_mode.team2),
            self._clone_team(game_mode.stellar.team3),
        )
        self._apply_auto_team(mode, game_mode, manual_teams=manual_teams)
        regular_result = game_mode.run()

        # 仅在确认本期常规总星已满且配置关卡范围包含最高关时，追打最高关星启模式（3 队）
        if (
            mode in ("memoryofchaos", "purefiction", "apocalyptic")
            and not game_mode.stellar.enabled
            and cfg.get_value("challenge_auto_stellar_after_full_stars", False) is True
            and self._range_includes_highest(game_mode)
        ):
            confirmed_full = getattr(game_mode, "regular_full_stars", False) is True
            if not confirmed_full and getattr(game_mode, "regular_completed", False) is True:
                verify_fn = getattr(game_mode, "verify_total_full_stars", None)
                if callable(verify_fn):
                    try:
                        confirmed_full = bool(verify_fn())
                    except FATAL_GAME_ERRORS:
                        raise
                    except Exception as err:
                        log.warning(f"[{mode}] 结算后复核常规总星失败，跳过星启追打（不影响已完成常规成绩）：{err}")
                        if not self._recover_after_stellar_failure():
                            raise
                        return regular_result
            if not confirmed_full:
                return regular_result
            highest = game_mode.stellar.highest_level
            orig_range = list(game_mode.level_range)
            log.info(f"[{mode}] 已确认常规模式总星满星，自动切换星启模式（3 队）追打第 {highest} 关")
            game_mode.stellar.enabled = True
            game_mode.level_range = [highest, highest]
            game_mode._auto_stellar_chase = True
            try:
                self._apply_auto_team(mode, game_mode, manual_teams=manual_teams)
                game_mode.run()
            except FATAL_GAME_ERRORS:
                raise
            except Exception as err:
                log.warning(f"[{mode}] 自动尝试星启模式失败（不影响已完成的常规模式成绩）：{err}")
                if not self._recover_after_stellar_failure():
                    raise
            finally:
                game_mode._auto_stellar_chase = False
                game_mode.stellar.enabled = False
                game_mode.level_range = orig_range
        return regular_result


def start(mode: Literal["memoryofchaos", "purefiction", "memoryone", "apocalyptic"], count=1):
    challenge_manager = ChallengeManager()
    return challenge_manager.run(mode, count)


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
