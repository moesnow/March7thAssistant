"""模拟宇宙·不可知域。局部失败先复核，生产运行可结算重开。"""

from contextlib import contextmanager
from difflib import SequenceMatcher
import math
import sys
import time

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.input_base import GameWindowLost, InputInterrupted, limit_input_deadline
from module.config import cfg
from module.config.platform import get_control_backend, get_ui_profile
from module.game import get_game_controller
from module.logger import log
from module.screen import screen
from tasks.base.list_drag import drag_to_edge
from tasks.base.task_steps import GameRecoveryError
from tasks.base.universe_expansion import ExpansionSelectionError, select_expansion, selected_expansion
from tasks.weekly import unknowable_ui as ui
from utils.pause import pause_ctl
from utils.runs import publish_progress

if sys.platform == "win32":
    from utils.desktop_twin import SessionContext
else:
    SessionContext = None


class UnknowableError(RuntimeError):
    pass


class UnknowableUnavailable(GameRecoveryError):
    reason = "unknowable_unavailable"


class UnknowableTimeout(UnknowableUnavailable):
    reason = "unknowable_timeout"


class UnknowableReviewRequired(UnknowableUnavailable):
    reason = "unknowable_review_required"


class UnknowableStoryRequired(UnknowableUnavailable):
    reason = "unknowable_story_required"
    notification_message = "不可知域已停止：请手动完成「混沌涟漪」后再运行。"


class UnknowableTombLocked(UnknowableUnavailable):
    reason = "unknowable_tomb_locked"
    notification_message = "不可知域已停止：主界面尚未解锁「谁人的陵寝」，请先手动通关前置剧情关卡后再运行。"


def _is_android():
    return sys.platform == "android" or hasattr(sys, "getandroidapilevel")


def _takeover_note(text):
    """「中途接管」只有电脑版有，安卓的提示里不写。"""
    return "" if _is_android() else text


def _story_required_error():
    return UnknowableStoryRequired(
        "检测到「混沌涟漪」剧情关卡，该剧情尚未适配，任务已停止。"
        "请自行完成剧情关卡及后续对话，再重新运行不可知域任务"
        + _takeover_note("。请勿在剧情关卡中强行使用「中途接管」（unknowabletemp），可能出现未预期的问题"))


def _android_operation_budget(seconds):
    """安卓端 CPU 全屏 1080p OCR 单次可达数秒，适当放宽单步时限且保持桌面端完全不变。"""
    if _is_android():
        return max(seconds * 3, seconds + 30)
    return seconds


class UnknowableDomain:
    def __init__(self, *, preserve_run=None):
        self.preserve_run = cfg.get_value("unknowable_debug", False) if preserve_run is None else preserve_run
        self.mode = cfg.get_value("unknowable_mode", "分形档案")
        collection = self.mode == "庸众集"
        self.collection_current = None
        self.collection_done = set()
        self.collection_defeat_streak = 0
        self.collection_last_defeat = 0
        self.configured_tendency = cfg.get_value("unknowable_tendency", "终结技")
        self.tendency = self.configured_tendency
        self.difficulty = 0 if collection else int(cfg.get_value("unknowable_difficulty", 0))
        self.team_number = int(cfg.get_value("unknowable_team_number", 1))
        self.actual_difficulty = None
        self.fourth_plane = False if collection else bool(cfg.get_value("unknowable_fourth_plane", False))
        self.retry_defeat = True if collection else bool(cfg.get_value("unknowable_retry_defeat", True))
        self.defeats = 0
        self.fourth_won = False
        # 造物调试台两种玩法共用：庸众集同样按开关和覆写次数执行。
        self.workbench_enabled = bool(cfg.get_value("unknowable_workbench", True))
        self.rewrite_limit = max(0, int(cfg.get_value("unknowable_rewrite_limit", 20)))
        self.workbench_done = set()
        self.workbench_counts = dict(upgraded=0, synthesized=0, rewritten=0)
        self.deadline = None
        self.match_minutes = None
        self.operation_deadline = None
        self.stage = None
        self.finished_stage = None
        self.reward_finished = False  # 接管战斗时尚不知道区域，只在战斗结束后补记一次。
        self.final_won = False
        self.battle_lost = False
        self.held = set()
        self.frame = None
        self.completed = 0
        self.restarts = 0
        self._approach_kind = None
        self._lock_seen_at = None
        self._opener_sent = False
        self._visible_event_count = 0
        self._event_count_at_start = 0
        self.event_battle_finished = None
        self._fourth_entry_sent = False
        self.fourth_skipped = False
        self._hud_collapse_failed_stage = None
        self._workbench_switched_slot = False
        self.session = SessionContext.from_environment() if SessionContext is not None else None
        pause_ctl.register_input(self)

    def release_all(self):
        self._release()

    def _check(self, *, ignore_operation=False):
        pause_ctl.checkpoint()
        if self.session:
            self.session.check()
        now = time.monotonic()
        if self.deadline is not None and now >= self.deadline:
            raise UnknowableTimeout("不可知域已到达单局时限，当前对局已保留")
        if not ignore_operation and self.operation_deadline is not None and now >= self.operation_deadline:
            raise UnknowableError("当前步骤超时")

    @contextmanager
    def _operation(self, seconds):
        old = self.operation_deadline
        budget = _android_operation_budget(seconds)
        self.operation_deadline = min(value for value in (
            time.monotonic() + budget, old, self.deadline) if value is not None)
        try:
            with limit_input_deadline(self.operation_deadline):
                yield
        finally:
            self._release()
            self.operation_deadline = old

    def _sleep(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self._check()
            time.sleep(max(0, min(.1, until - time.monotonic())))
        self._check()

    def _send(self, function, *args, **kwargs):
        self._check()
        deadline = self.operation_deadline or self.deadline
        with limit_input_deadline(deadline):
            if function(*args, **kwargs) is False:
                raise UnknowableError("输入未能下发，重新核对当前画面")
        self._check()

    def _key(self, key, seconds=.12):
        if seconds <= .2:
            self._send(auto.press_key, key, wait_time=seconds)
        else:
            try:
                self._hold(key)
                self._sleep(seconds)
            finally:
                self._release()

    def _hold(self, *keys):
        for key in keys:
            # 在下发前登记，异常时也能释放可能已按下的键。
            self.held.add(key)
            self._send(auto.press_key_down, key)

    def _release(self, *keys):
        for key in keys or tuple(self.held):
            if key not in self.held:
                continue
            try:
                auto.input_handler.press_key_up(key)
            except Exception as exc:
                log.warning(f"释放移动键 {key} 失败：{exc}")
            finally:
                self.held.discard(key)

    def _click(self, frame, point):
        # 用当前客户区原点与缩放换算；不重新找控件，避免内部重试另开预算。
        self._check()
        x, y = point
        sx, sy = auto.screenshot.width / 1920, auto.screenshot.height / 1080
        scale = auto.screenshot_scale_factor
        point = (auto.screenshot_pos[0] + x*sx/scale, auto.screenshot_pos[1] + y*sy/scale)
        self._send(auto.click_element_with_pos, (point, point))

    def _observe(self):
        error = None
        for _ in range(3):
            self._check()
            remaining = min(value for value in (3, (self.deadline or float('inf'))-time.monotonic(),
                                                (self.operation_deadline or float('inf'))-time.monotonic()))
            deadlines = [value for value in (self.deadline, self.operation_deadline) if value is not None]
            hard_deadline = min(deadlines) if deadlines else None
            try:
                from module.automation.input_base import limit_input_deadline
                with limit_input_deadline(hard_deadline), screenshot_retry_timeout(max(0, remaining)):
                    if auto.take_screenshot() is False:
                        raise UnknowableError("截图未返回新画面")
                self._check()
                image = auto.screenshot.copy()
                fast = ui.Frame(image)
                if self._approach_kind and fast.target_locked:
                    if self._lock_seen_at is None:
                        self._lock_seen_at = time.monotonic()
                    if self._approach_kind == "battle":
                        self._release("shift")
                        self._sleep(max(0, .2-(time.monotonic()-self._lock_seen_at)))
                        self._opening_attack()
                if self.held and fast.interaction_ready:
                    self._release()
                frame = ui.Frame.read(image)
                self._check(ignore_operation=_is_android())
                self.frame = frame
                if frame.page == "story_required":
                    raise _story_required_error()
                return frame
            except (GameWindowLost, InputInterrupted):
                raise
            except UnknowableUnavailable:
                self._release()
                raise
            except Exception as exc:
                self._release()
                error = exc
                self._sleep(.25)
        raise UnknowableError(f"连续无法读取不可知域画面：{error}")

    def _wait(self, predicate, seconds, *, frame=None):
        with self._operation(seconds):
            while True:
                frame = frame or self._observe()
                if predicate(frame):
                    return frame
                self._sleep(.25)
                frame = None

    def _escape_page(self, page, seconds=10, *, settle=.4):
        """按 Esc 切换页面后等待离开原页且跨过过渡帧，避免动画或慢 OCR 期间重复按 Esc。"""
        with self._operation(seconds):
            self._key("esc")
            self._sleep(settle)
            return self._wait(lambda f: f.page not in (page, "unknown"), seconds)

    def _action(self, frame, locate, done, message, *, seconds=15, attempts=3, receipt_seconds=3,
                wait_on_input_error=False):
        """一个操作共用发送、等待和重试预算，先等迟到回执再考虑重发。"""
        if _is_android():
            receipt_seconds = max(receipt_seconds, 12)
        with self._operation(seconds):
            sent_count = 0
            while sent_count < attempts:
                self._check()
                if done(frame):
                    return frame
                point = locate(frame)
                if point is None:
                    self._sleep(.4)
                    frame = self._observe()
                    continue
                try:
                    self._click(frame, point)
                except UnknowableError:
                    if not wait_on_input_error:
                        raise
                    self._check()
                    log.warning("选队输入回执缺失，等待实际画面确认")
                sent_count += 1
                until = min(time.monotonic()+receipt_seconds, self.operation_deadline)
                while time.monotonic() < until:
                    self._sleep(.3)
                    frame = self._observe()
                    if done(frame):
                        return frame
                # 最后一帧仍需满足原前提；动画期间不点击未知位置。
            raise UnknowableError(message)

    def _text_action(self, frame, text, done, message, *, area=ui.WHOLE, contains=False, **kwargs):
        options = dict(area=area)
        if contains:
            options['contains'] = True
        return self._action(frame, lambda current: label.point if (label := current.find(text, **options)) else None,
                            done, message, **kwargs)

    def _terminal(self, error, kind=UnknowableUnavailable):
        self._release()
        message = str(error)
        log.error(f"不可知域任务已中断：{message}；当前对局已保留")
        publish_progress(phase="interrupted", unknowable_completed=self.completed,
                         unknowable_restarts=self.restarts, interruption_reason=kind.reason)
        terminal = kind(message)
        if self.frame and not _is_android():
            try:
                from pathlib import Path
                from utils import paths
                path = Path(paths.error_screenshots_dir()) / f"unknowable_{time.time_ns()}.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                self.frame.image.save(path)
                terminal.screenshot = str(path)
            except Exception as exc:
                log.warning(f"保存不可知域诊断截图失败：{exc}")
        return terminal

    def _time_limit(self):
        value = cfg.get_value("unknowable_time_limit")
        try:
            minutes = 240 if value is None else float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("不可知域单局时限须为不小于 0 的有限分钟数，0 表示不限时") from exc
        if not math.isfinite(minutes) or minutes < 0:
            raise ValueError("不可知域单局时限须为不小于 0 的有限分钟数，0 表示不限时")
        return minutes

    def _start_match_timer(self):
        """仅在开始或接管一局、结算后新开一局时建立时限。"""
        self.deadline = time.monotonic()+self.match_minutes*60 if self.match_minutes else None

    def start(self, *, resume=False):
        if self.mode not in ui.MODES:
            raise ValueError(f"unknowable_mode 必须为 {'、'.join(ui.MODES)}")
        if self.configured_tendency not in ui.TENDENCIES:
            raise ValueError(f"unknowable_tendency 必须为 {'、'.join(ui.TENDENCIES)}")
        if self.mode == "庸众集":
            from tasks.weekly.unknowable_collection import CollectionRun
            return CollectionRun(self).start(resume=resume)
        if get_control_backend(cfg) not in ("local", "cloud") or get_ui_profile(cfg).name != "pc_1080":
            raise UnknowableUnavailable("不可知域需要 PC 游戏画面，请使用 Windows 本地客户端或云游戏的 PC 界面")
        if not 0 <= self.difficulty <= 6:
            raise ValueError("unknowable_difficulty 必须为 0–6")
        if not 1 <= self.team_number <= 19:
            raise ValueError("unknowable_team_number 必须为 1–19")
        count = int(cfg.get_value("unknowable_count", 1))
        minutes = self._time_limit()
        max_restarts = int(cfg.get_value("unknowable_max_restarts", 3))
        if count < 1 or max_restarts < 0:
            raise ValueError("不可知域次数须大于 0，最大重开次数不能小于 0")
        self.match_minutes = minutes
        self._start_match_timer()
        log.hr("开始模拟宇宙·不可知域", 0)
        log.info(f"演算倾向：{self.tendency}；目标通关 {count} 次")
        log.info("不可知域单局时限：不限" if minutes == 0 else f"不可知域单局时限：{minutes:g} 分钟，每局重新计时")
        if self.retry_defeat:
            log.info("战败后自动重开已开启，新一局重新计时")
        needs_entry = not resume
        try:
            while self.completed < count:
                self._check()
                try:
                    if needs_entry:
                        self._enter()
                        needs_entry = False
                    self._run_one()
                    if self.battle_lost:
                        if self._continue_after_defeat():
                            needs_entry = True
                            continue
                        return True
                    if self.fourth_skipped:
                        publish_progress(unknowable_fourth_skipped="rounds_insufficient",
                                         unknowable_outcome="fourth_skipped",
                                         unknowable_completed=self.completed, unknowable_restarts=self.restarts)
                        log.info("第三位面已通关，额外轮次不足，已正常退出；第四位面未挑战，未计入第四位面通关目标")
                        return True
                    self.completed += 1
                    publish_progress(unknowable_outcome="victory", unknowable_defeats=self.defeats,
                                     unknowable_completed=self.completed, unknowable_restarts=self.restarts)
                    log.info(f"不可知域已通关 {self.completed}/{count} 次")
                    if self.completed < count:
                        self._reset_match()
                        needs_entry = True
                except (UnknowableStoryRequired, UnknowableTombLocked, UnknowableReviewRequired, UnknowableTimeout,
                        GameWindowLost, InputInterrupted):
                    raise
                except Exception as exc:
                    self._release()
                    if self.battle_lost:
                        kind = UnknowableReviewRequired if self.preserve_run else UnknowableUnavailable
                        raise self._terminal(f"本轮战斗已失败，但返回主界面未完成：{exc}", kind) from exc
                    if self.preserve_run:
                        raise self._terminal(exc, UnknowableReviewRequired) from exc
                    if self.restarts >= max_restarts:
                        raise self._terminal(f"已用完 {max_restarts} 次重开：{exc}") from exc
                    next_restart = self.restarts + 1
                    log.warning(f"当前对局无法继续，准备结算并重开（{next_restart}/{max_restarts}）：{exc}")
                    try:
                        self._restart()
                    except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                        raise
                    except Exception as restart_error:
                        raise self._terminal(f"无法结算并重开：{restart_error}") from restart_error
                    if self.battle_lost:
                        if self._continue_after_defeat():
                            needs_entry = True
                            continue
                        return True
                    self.restarts = next_restart
                    needs_entry = False
            log.hr("不可知域完成", 2)
            return True
        except UnknowableStoryRequired as exc:
            raise self._terminal(exc, UnknowableStoryRequired) from exc
        except UnknowableTombLocked as exc:
            raise self._terminal(exc, UnknowableTombLocked) from exc
        except UnknowableTimeout as exc:
            raise self._terminal(exc, UnknowableTimeout) from exc
        finally:
            self._release()

    def _reset_match(self):
        self.stage = self.finished_stage = None
        self.reward_finished = self.final_won = False
        self.battle_lost = False
        self.fourth_won = False
        self.actual_difficulty = None
        self.workbench_done.clear()
        self.event_battle_finished = None
        self._fourth_entry_sent = False
        self.fourth_skipped = False
        self._hud_collapse_failed_stage = None
        self._workbench_switched_slot = False
        if self.match_minutes is not None:
            self._start_match_timer()

    def _continue_after_defeat(self):
        if not self.retry_defeat:
            return False
        self._check()
        log.warning(f"本次已战败 {self.defeats} 次，按配置重新开始不可知域；新一局重新计时")
        self._reset_match()
        publish_progress(phase="execute", unknowable_outcome="retrying", unknowable_defeats=self.defeats,
                         unknowable_completed=self.completed, unknowable_restarts=self.restarts)
        return True

    @property
    def goal_won(self):
        return not self.battle_lost and self.final_won and (not self.fourth_plane or self.fourth_won)

    @property
    def settlement_ready(self):
        return self.goal_won or self.final_won and self.fourth_skipped

    def _record_victory(self):
        self.reward_finished = self.stage is None
        if self.stage:
            if self.stage.kind in ("遭遇", "事件", "奖励"):
                self.event_battle_finished = self.stage.key
                return  # 事件触发的战斗结束后仍可能有其他画框，统一由事件区域流程确认。
            self.finished_stage = self.stage.key
            if self.stage.final:
                self.final_won = True
            elif self.stage.plane == 4:
                self.final_won = True  # 能进入第四位面即已通过第三位面，接管时恢复这部分进度。
                self.fourth_won = True
                publish_progress(unknowable_fourth_won=True)
                log.info("已确认第四位面战斗胜利")

    def _configure_difficulty(self, frame):
        with self._operation(35):
            frame = self._wait(lambda f: f.page == "setup" and f.difficulty is not None, 8, frame=frame)
            for _ in range(7):
                current = frame.difficulty
                if current == self.difficulty:
                    break
                increase = current < self.difficulty
                if not frame.difficulty_button_enabled(increase):
                    if increase:
                        log.warning(f"难题等级 {self.difficulty} 尚未解锁，本轮使用已解锁的最高等级 {current}")
                        break
                    raise UnknowableError("难题等级减号不可用，无法确认配置等级")
                target = current + (1 if increase else -1)
                frame = self._action(frame, lambda f: ((824, 547) if increase else (247, 547))
                                     if f.page == "setup" and f.difficulty == current and f.difficulty_button_enabled(increase) else None,
                                     lambda f: f.page == "setup" and f.difficulty == target,
                                     "难题等级切换后未确认变化", seconds=8, attempts=2)
            else:
                raise UnknowableError("难题等级切换未在允许次数内完成")
            self.actual_difficulty = frame.difficulty
            publish_progress(unknowable_difficulty=self.actual_difficulty)
            log.info(f"本轮难题等级：{self.actual_difficulty}")
            return frame

    def _choose_team(self, frame):
        """与差分宇宙、饰品提取一样，空队伍时从预设编队下载角色。"""
        if frame.team_size:
            log.info(f"不可知域已有 {frame.team_size} 名角色，沿用当前编队")
            if frame.team_panel:
                self._key("esc")
                return self._wait(lambda f: f.page == "setup" and not f.team_panel and f.team_size > 0, 10)
            return frame
        if not frame.empty_team:
            return frame
        return self._download_team(frame)

    def _download_team(self, frame):
        with self._operation(90):
            log.info(f"不可知域当前编队为空，尝试预设队伍 {self.team_number}")
            if not frame.team_panel:
                frame = self._action(frame, lambda f: (1150, 969) if f.page == "setup" and f.empty_team else None,
                                     lambda f: f.team_panel, "未能打开下载角色列表", attempts=2)
            frame = self._text_action(frame, "预设编队", lambda f: f.preset_panel,
                "未能打开预设编队", area=(0, 0, 580, 170), attempts=2)
            team = self.team_number
            if team != 1:
                for _ in range(8):
                    if frame.has(f"队伍{team}", area=(0, 115, 350, 1015)):
                        break
                    self._send(auto.drag_mouse, (430/1920, 850/1080), (430/1920, 350/1080), duration=.6)
                    self._sleep(.6)
                    frame = self._observe()
                else:
                    log.warning(f"未找到不可知域预设队伍 {team}，尝试固定位置选择第一队")
                    team = 1
            if team == 1:
                self._check()
                at_top = drag_to_edge(auto, (430/1920, 350/1080), (430/1920, 850/1080),
                                      crop=(20/1920, 130/1080, 540/1920, 870/1080),
                                      max_drags=12, duration=.6, end_pause=.2, settle=.4)
                self._check()
                if not at_top:
                    log.warning("未能确认不可知域预设编队列表已到顶部，按已到顶继续选择第一队")
                else:
                    log.info("不可知域预设编队列表已回到顶部，按固定位置选择第一队")
                frame = self._observe()
                locate = lambda f: ui.FIRST_TEAM if f.preset_panel else None
            else:
                locate = lambda f: label.point if f.preset_panel and (
                    label := f.find(f"队伍{team}", area=(0, 115, 350, 1015))) else None
            frame = self._action(
                frame, locate,
                lambda f: f.page == "path_switch" or f.page == "setup" and f.team_size > 0,
                f"预设队伍 {team} 未确认下载角色", seconds=15, attempts=2,
                wait_on_input_error=True)
            if frame.page == "path_switch":
                log.info("检测到预设编队命途切换提示，确认切换命途")
                frame = self._action(
                    frame,
                    lambda f: label.point if f.page == "path_switch" and (
                        label := f.find("确认", "确认启用", area=(960, 660, 1450, 880))) else None,
                    lambda f: f.page == "setup" and f.team_size > 0,
                    f"预设队伍 {team} 确认切换命途后未确认下载角色", seconds=15, attempts=3,
                    wait_on_input_error=True)
            if frame.team_panel:
                self._key("esc")
                frame = self._wait(lambda f: f.page == "setup" and not f.team_panel and f.team_size > 0, 10)
            log.info(f"已下载预设队伍 {team}，确认 {frame.team_size} 名角色可用")
            return frame

    def _quick_office_entry(self, frame):
        if not (frame.has("黑塔的办公室", area=(0, 0, 700, 160), contains=True)
                and frame.has("模拟宇宙", area=(1130, 550, 1650, 720), contains=True)
                and (self._prompt(frame) or frame.match("./assets/images/share/base/F.png", (998, 473, 1390, 769), .9))):
            return frame
        with self._operation(12):
            log.info("检测到办公室的模拟宇宙交互提示，按交互键快速进入")
            self._key(cfg.get_game_hotkey("hotkey_interact", "f"))
            while True:
                self._sleep(.3)
                frame = self._observe()
                if (frame.page in ("expansion", "home", "setup", "tendency", "resume")
                        or frame.match("./assets/images/screen/universe/universe_main.png", threshold=.9)):
                    return frame

    def _open_home(self, frame):
        if frame.page not in ("expansion", "home", "setup", "tendency", "resume"):
            with self._operation(90):
                try:
                    frame = self._quick_office_entry(frame)
                except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                    raise
                except Exception as exc:
                    log.info(f"办公室快速入口暂未收到回执，继续使用界面导航：{exc}")
                self._check()
                if frame.page not in ("expansion", "home", "setup", "tendency", "resume"):
                    screen.change_to("universe_expansion")
                    self._check()
                    frame = self._observe()
        if frame.page == "expansion":
            with self._operation(35):
                try:
                    frame = select_expansion(
                        frame, "不可知域", observe=self._observe, sleep=self._sleep, check=self._check,
                        swipe=lambda start, end: self._send(
                            auto.drag_mouse, start, end, duration=.8, take_screenshot=False))
                except ExpansionSelectionError as exc:
                    raise UnknowableError(str(exc)) from exc
                frame = self._action(frame, lambda f: (1270, 570) if selected_expansion(f) == "不可知域" else None,
                                     lambda f: f.page == "home", "进入不可知域失败", seconds=20)
        return frame

    def _tomb_locked_error(self, frame, *, resume_only=False):
        chapters = "、".join(ui.FRACTAL_STORY_LEVELS)
        in_progress = frame.has("进行中", area=(300, 150, 1700, 950))
        if resume_only:
            reason = f"「{ui.TOMB_LEVEL}」与「庸众集」均尚未解锁" if self.mode == "庸众集" else f"暂离重进仅支持「{ui.TOMB_LEVEL}」"
            return UnknowableTombLocked(
                f"暂离后回到不可知域主界面，未检测到「{ui.TOMB_LEVEL}」（该关卡尚未解锁），"
                f"{reason}，无法自动继续前置剧情关卡（{chapters}）的进度。"
                f"请先在游戏内手动点击主界面「进行中」关卡的「继续进度」完成当前对局，"
                f"并手动通关前置剧情关卡解锁「{ui.TOMB_LEVEL}」后再运行"
                + _takeover_note("；若希望继续辅助当前剧情关卡，请手动继续进度进入区域后再使用「中途接管」（unknowabletemp），"
                                 "遇到剧情或暂离回主界面时需人工处理"))
        if self.mode == "庸众集":
            return UnknowableTombLocked(
                f"在不可知域主界面未检测到「{ui.TOMB_LEVEL}」（该关卡尚未解锁），「庸众集」也尚未解锁。"
                f"请先在游戏内手动通关前置剧情关卡（{chapters}），解锁并完成「{ui.TOMB_LEVEL}」及后续「混沌涟漪」剧情，"
                f"开启「庸众集」后再运行不可知域任务")
        if in_progress:
            return UnknowableTombLocked(
                f"在不可知域主界面未检测到「{ui.TOMB_LEVEL}」（该关卡尚未解锁），前置剧情关卡（{chapters}）尚未适配，无法自动进入或继续。"
                f"主界面存在「进行中」的剧情关卡进度，请先在游戏内手动点击该关卡继续并通关前置剧情关卡，"
                f"解锁「{ui.TOMB_LEVEL}」后再运行"
                + _takeover_note("；若希望辅助当前剧情关卡，请先手动进入关卡区域后再使用「中途接管」（unknowabletemp），"
                                 "遇到剧情或暂离回主界面时需人工处理"))
        return UnknowableTombLocked(
            f"在不可知域主界面未检测到「{ui.TOMB_LEVEL}」（该关卡尚未解锁），前置剧情关卡（{chapters}）尚未适配，无法自动进入。"
            f"请先在游戏内手动通关前置剧情关卡解锁「{ui.TOMB_LEVEL}」后再运行不可知域任务"
            + _takeover_note("；若希望辅助剧情关卡，请先手动进入关卡区域后再使用「中途接管」（unknowabletemp），"
                             "但遇到剧情或暂离回主界面时需人工处理"))

    def _ensure_tomb_unlocked(self, frame, *, resume_only=False, wait_for_tomb=True):
        """确认主界面已出现「谁人的陵寝」；仅见前置剧情关卡时连续多帧复核后停止。"""
        def unlocked(current):
            if current.page != "home" or getattr(current, "home_mode", None) == "庸众集":
                return True
            if not hasattr(current, "has"):
                return True
            return (current.has(ui.TOMB_LEVEL, area=(300, 150, 1700, 950))
                    or self.mode == "庸众集" and current.has("庸众集", area=(1550, 860, 1910, 1040), contains=True))

        if unlocked(frame) or not wait_for_tomb and not getattr(frame, "tomb_missing_on_home", False):
            return frame
        with self._operation(15):
            missing_streak = 0
            while True:
                if unlocked(frame):
                    return frame
                if getattr(frame, "tomb_missing_on_home", False):
                    missing_streak += 1
                    if missing_streak >= 3:
                        raise self._tomb_locked_error(frame, resume_only=resume_only)
                else:
                    if not wait_for_tomb:
                        return frame
                    missing_streak = 0
                self._sleep(.4)
                frame = self._observe()

    def _enter(self, *, resume_only=False):
        if self.mode == "庸众集":
            from tasks.weekly.unknowable_collection import CollectionRun
            return CollectionRun(self).enter(resume_only=resume_only)
        frame = self._observe()
        if resume_only and frame.page in ("field", "battle", "scepter", "component", "curio", "event", "close", "domain_tutorial"):
            return frame
        if frame.page in ("setup", "resume") and (getattr(frame, "story_chapter", None) or getattr(frame, "collection_level", None)):
            self._key("esc")
            frame = self._wait(lambda f: f.page == "home", 15)
        frame = self._open_home(frame)
        if frame.page == "home" and frame.home_mode == "庸众集":
            frame = self._text_action(frame, "分形档案", lambda f: f.page == "home" and f.home_mode == "分形档案",
                                      "未能切换到分形档案", area=(1550, 860, 1910, 1040), contains=True, seconds=20)
        if frame.page == "home":
            frame = self._ensure_tomb_unlocked(frame, resume_only=resume_only, wait_for_tomb=True)
        if frame.page == "home":
            frame = self._text_action(frame, ui.TOMB_LEVEL, lambda f: f.page in ("setup", "resume"),
                                      "无法进入谁人的陵寝", area=(300, 150, 1700, 950))
        if frame.page == "resume":
            self.actual_difficulty = frame.difficulty
            return self._text_action(frame, "继续进度", lambda f: f.page in ("field", "battle", "scepter", "component", "curio", "event", "close"),
                                     "未能继续当前对局", area=(1400, 900, 1910, 1040), seconds=40, attempts=2)
        if resume_only:
            raise UnknowableError("未找到可继续的对局进度，已停在当前页面，未启动新一轮")
        if frame.page == "setup":
            frame = self._configure_difficulty(frame)
        if frame.page in ("setup", "tendency"):
            frame = self._configure_tendency(frame)
        frame = self._choose_team(frame)
        frame = self._text_action(frame, "启动「模拟宇宙」", lambda f: f.page in ("scepter", "field", "close", "event", "domain_tutorial"),
                                  "不可知域启动后未确认进场", seconds=45)
        return frame

    def _configure_tendency(self, frame):
        desired = self.configured_tendency
        level = frame.collection_level
        with self._operation(35):
            if frame.page == "setup":
                frame = self._action(
                    frame, lambda f: label.point if f.page == "setup" and not f.team_panel
                    and (label := f.find(*ui.TENDENCIES, area=(1100, 790, 1550, 880))) else None,
                    lambda f: f.page == "tendency", "无法打开演算倾向")
            # 图标下方的名称不响应选择，点击图标；下方队伍说明作为选中回执。
            frame = self._action(
                frame, lambda f: (label.point[0], label.point[1]-145) if f.page == "tendency"
                and (label := f.find(desired, area=(300, 650, 1600, 760))) else None,
                lambda f: f.page == "tendency" and f.selected_tendency == desired,
                "未能选中配置的演算倾向", attempts=2)
            frame = self._action(
                frame, lambda f: label.point if f.page == "tendency" and f.selected_tendency == desired
                and (label := f.find("确认", area=(700, 930, 1220, 1040))) else None,
                lambda f: f.page == "setup" and f.collection_level == level and f.selected_tendency == desired,
                "演算倾向未确认，已保留当前页面，未启动对局", seconds=15, attempts=2, receipt_seconds=6)
            self.tendency = desired
            # 等演算倾向弹窗关闭动画散去后再读后续画面，避免残影影响角色槽识别。
            self._sleep(.35)
            return self._wait(
                lambda f: f.page == "setup" and f.collection_level == level and f.selected_tendency == desired,
                5)

    def _select(self, frame):
        with self._operation(35):
            kind = frame.page
            frame = self._wait(lambda f: f.page != kind or bool(f.choices(self.tendency)), 8, frame=frame)
            if frame.page != kind:
                return frame
            options = frame.choices(self.tendency)
            if len(options) == 1:
                # 单卡还需用新画面复核，避免翻牌途中其他卡片尚未出现。
                self._sleep(.35)
                frame = self._wait(lambda f: f.page != kind or bool(f.choices(self.tendency)), 8)
                if frame.page != kind:
                    return frame
                options = frame.choices(self.tendency)
            choice = ui.choose_option(options, kind)
            names = tuple(option.name for option in options)
            log.info(f"选择{ {'scepter':'权杖','component':'组件','curio':'奇物'}[kind]}：{choice.name}，优先级 {choice.rank}")
            self._click(frame, choice.point)
            self._sleep(.4)
            frame = self._observe()
            synthesize = frame.has("可合成", area=(1430, 850, 1890, 950))
            sent = False
            def confirm(current):
                nonlocal sent
                label = current.find("确认", area=(1500, 920, 1900, 1040))
                if current.page == kind and label:
                    sent = True
                    return label.point
                return None
            def advanced(current):
                if current.page != kind:
                    return True
                after = current.choices(self.tendency)
                return sent and bool(after) and (len(after) != len(names) or any(
                    SequenceMatcher(None, before, option.name).ratio() < .60
                    for before, option in zip(names, after)))
            frame = self._action(frame, confirm, advanced, "选择奖励后未收到回执")
            if synthesize:
                for _ in range(6):
                    if frame.page != "unknown":
                        break
                    self._key("esc")
                    self._sleep(.2)
                    frame = self._observe()
            return frame

    def _enter_fourth(self, frame):
        with self._operation(50):
            frame = self._wait(lambda f: f.page != "fourth_entry" or f.fourth_rounds is not None
                               and f.fourth_cost is not None, 8, frame=frame)
            if frame.page != "fourth_entry":
                return frame
            self.final_won = True  # 此确认页只会在第三位面首领获胜后开放。
            if not self._fourth_entry_sent:
                remaining, cost = frame.fourth_rounds, frame.fourth_cost
                if remaining < cost:
                    message = f"第四位面需要 {cost} 次额外轮次，当前仅剩 {remaining} 次，本局无法继续第四位面"
                    log.info(message+"；取消进入并正常结算退出")
                    self.fourth_skipped = True
                    self.stage = ui.Stage(3, 6, "首领")
                    self.finished_stage = self.stage.key
                    publish_progress(unknowable_fourth_skipped="rounds_insufficient")
                    return self._text_action(frame, "取消", lambda f: f.page == "field", "第四位面取消后未返回当前区域",
                                             area=(580, 690, 980, 810), attempts=2)
                label = frame.find("确认前往", area=(980, 690, 1450, 810))
                if not label:
                    raise UnknowableError("未找到第四位面确认前往按钮")
                # 额外轮次只扣一次。回执迟到或截图失败时继续等，不重新确认进入。
                self._fourth_entry_sent = True
                self._click(frame, label.point)
            return self._wait(lambda f: f.page == "field" and f.stage and f.stage.plane == 4
                              or f.page in ("component", "close", "domain_tutorial"), 40)

    def _replace_scepter(self, frame):
        with self._operation(60):
            done_pages = ("field", "close", "component", "scepter", "curio", "event", "domain_tutorial")
            choices = []
            for index, y in enumerate((532, 669, 807)):
                self._click(frame, (230, y))
                self._sleep(.2)
                frame = self._wait(
                    lambda f, index=index: f.page == "scepter_replace"
                    and (ui.replacement_selected(f, index) or ui.replacement_focused(f, index))
                    and bool(f.texts((1260, 450, 1690, 530))),
                    8)
                if not ui.replacement_selected(frame, index):
                    # 仅移动了详情金框而未出现替换绿框：再点并复核一次，区分二次选中与锁定槽位（如同名权杖）。
                    self._sleep(.2)
                    self._click(frame, (230, y))
                    self._sleep(.3)
                    frame = self._observe()
                    if frame.page != "scepter_replace":
                        return frame
                    if not ui.replacement_selected(frame, index):
                        continue
                titles = frame.texts((1260, 450, 1690, 530))
                if not titles:
                    frame = self._wait(
                        lambda f: f.page != "scepter_replace" or bool(f.texts((1260, 450, 1690, 530))), 4)
                    if frame.page != "scepter_replace":
                        return frame
                    titles = frame.texts((1260, 450, 1690, 530))
                name = titles[0].text
                tendency, green = ui.green_tag_rank(frame, (1280, 790, 1690, 870), self.tendency)
                choices.append(ui.Choice(index, (230, y), name, tendency=tendency, green=green))
            if not choices:
                locked = next((index for index in range(3) if ui.replacement_selected(frame, index)), None)
                if locked is not None and frame.light_button((980, 955, 1360, 1015)):
                    choice = ui.Choice(locked, (230, (532, 669, 807)[locked]), f"第{locked+1}号权杖")
                else:
                    label = frame.find("放弃", area=(560, 930, 930, 1030))
                    if not label:
                        raise UnknowableError("未找到可替换权杖槽位，且未找到放弃按钮")
                    self._click(frame, label.point)
                    frame = self._wait(lambda f: f.page in done_pages or f.page.startswith("bench_"), 18)
                    log.info("无可替换权杖槽位，已放弃新权杖")
                    return frame
            else:
                # 旧权杖都已持有，图鉴相同；替换词条优先级最低的一件，并沿用三选中的平局规则。
                choice = min(choices, key=lambda item: (item.rank, item.index != 1, item.index))
                if not (ui.replacement_selected(frame, choice.index) and frame.light_button((980, 955, 1360, 1015))):
                    self._click(frame, choice.point)
                    self._sleep(.2)
                    frame = self._wait(lambda f: f.page == "scepter_replace" and ui.replacement_selected(f, choice.index)
                                       and f.light_button((980, 955, 1360, 1015)), 8)
            label = frame.find("确认", area=(970, 930, 1370, 1030))
            if not label:
                raise UnknowableError("未找到权杖替换确认按钮")
            self._click(frame, label.point)
            frame = self._wait(lambda f: f.page in done_pages or f.page.startswith("bench_"), 18)
            log.info(f"已替换权杖：{choice.name}，原组件由游戏继承")
            return frame

    def _collapse_hud(self, frame):
        """左上角信息栏展开时按 Alt 点击收起，避免遮挡场景识别。"""
        with self._operation(15):
            for _ in range(2):
                point = getattr(frame, "hud_collapse_button", None)
                if frame.page != "field" or not point:
                    return frame
                try:
                    self._hold("alt")
                    self._sleep(.4)
                    self._click(frame, point)
                    self._sleep(.2)
                except UnknowableError as exc:
                    log.warning(f"收起不可知域左上角信息栏输入未确认：{exc}")
                finally:
                    self._release("alt")
                until = min(time.monotonic() + 2, self.operation_deadline)
                while time.monotonic() < until:
                    self._sleep(.25)
                    frame = self._observe()
                    if frame.page != "field" or not getattr(frame, "hud_collapse_button", None):
                        log.info("已收起不可知域左上角信息栏")
                        return frame
            self._hud_collapse_failed_stage = self.stage.key if self.stage else None
            log.warning("未能确认收起不可知域左上角信息栏，继续当前区域流程")
            return frame

    def _run_one(self):
        frame = self._observe()
        if self.battle_lost:
            return self._finish_defeat(frame)
        failures = 0
        unknown_since = time.monotonic()
        while True:
            self._check()
            try:
                page = frame.page
                if page in ("scepter", "component", "curio"):
                    frame = self._select(frame)
                elif page == "scepter_replace":
                    frame = self._replace_scepter(frame)
                elif page == "domain_tutorial":
                    frame = self._close_domain_tutorial(frame)
                elif page == "fourth_entry":
                    frame = self._enter_fourth(frame)
                elif page.startswith("bench_"):
                    if self.workbench_enabled:
                        frame = self._use_workbench(frame)
                    else:
                        frame = self._escape_page(page, 8)
                elif page == "close":
                    label = frame.find("点击空白处关闭", "点击领取今日补给", area=(700, 740, 1220, 1080))
                    frame = self._text_action(frame, label.text, lambda f: f.page != "close", "奖励弹窗未关闭")
                elif page == "unlock":
                    frame = self._text_action(frame, "确认", lambda f: f.page != "unlock", "权限解锁弹窗未关闭")
                elif page in ("weekly_reward", "score_update"):
                    if self.settlement_ready:
                        return self._finish_home(frame)
                    frame = self._escape_page(page, 8)
                elif page == "field":
                    if self.stage is None or self.stage.key != frame.stage.key:
                        self.stage = frame.stage
                        self._hud_collapse_failed_stage = None
                        if self.event_battle_finished != self.stage.key:
                            self.event_battle_finished = None
                        if self.stage.plane == 4:
                            self.final_won = True
                        publish_progress(unknowable_plane=self.stage.plane, unknowable_area=self.stage.area)
                        log.info(f"第{self.stage.plane}位面 {self.stage.area}/{self.stage.total}：{self.stage.kind}")
                        if self.reward_finished:
                            self._record_victory()
                            self.reward_finished = False
                    if (getattr(frame, "hud_collapse_button", None)
                            and self._hud_collapse_failed_stage != self.stage.key):
                        frame = self._collapse_hud(frame)
                        if frame.page != "field":
                            failures = 0
                            unknown_since = time.monotonic()
                            continue
                    if self.finished_stage == self.stage.key and (not self.stage.final or self.final_won):
                        if self.workbench_enabled and self.stage.key in ((1, 4), (2, 8)) and self.stage.key not in self.workbench_done:
                            frame = self._use_workbench(frame)
                            unknown_since = time.monotonic()
                            failures = 0
                            continue
                        if self.stage.final and self.fourth_plane and not self.fourth_won and not self.fourth_skipped:
                            frame = self._next_region(frame, preferred="purple")
                        elif self.stage.final or self.stage.plane == 4 and self.fourth_won:
                            frame = self._escape_page("field", 10, settle=.5)
                        else:
                            frame = self._next_region(frame)
                    elif self.stage.kind in ("遭遇", "事件", "奖励"):
                        frame = (self._resume_event_area(frame) if self.event_battle_finished == self.stage.key
                                 else self._event_area(frame))
                    elif self.stage.kind == "休整":
                        if self.workbench_enabled and self.stage.key not in self.workbench_done:
                            frame = self._use_workbench(frame)
                            unknown_since = time.monotonic()
                            failures = 0
                            continue
                        frame = self._rest(frame)
                    else:
                        if self.workbench_enabled and self.stage.plane == 4 and self.stage.key not in self.workbench_done:
                            frame = self._use_workbench(frame)
                            unknown_since = time.monotonic()
                            failures = 0
                            continue
                        frame = self._fight(frame)
                elif page == "battle":
                    frame = self._battle(frame)
                elif page == "event":
                    frame = self._process_event()
                elif page == "exit":
                    frame = self._exit_menu(frame, finish=self.settlement_ready)
                elif page == "result":
                    won = self.settlement_ready
                    if not won:
                        raise UnknowableError("对局已结算，但没有确认目标位面首领胜利")
                    frame = self._text_action(frame, "返回主界面", lambda f: f.page in ("home", "close", "unlock"),
                                              "返回不可知域主界面失败", area=(450, 880, 1500, 1050), seconds=30)
                    return self._finish_home(frame)
                elif page == "defeat":
                    return self._finish_defeat(frame)
                elif page == "home":
                    if self.settlement_ready:
                        return self._finish_home(frame)
                    if self.stage is not None:
                        frame = self._enter(resume_only=True)
                        continue
                    self._ensure_tomb_unlocked(frame, resume_only=False, wait_for_tomb=False)
                    raise UnknowableError("当前对局已结束，未确认通关")
                else:
                    if time.monotonic() - unknown_since > 35:
                        raise UnknowableError("持续无法确认当前页面")
                    self._sleep(.5)
                    frame = self._observe()
                    continue
                failures = 0
                unknown_since = time.monotonic()
            except (UnknowableStoryRequired, UnknowableTombLocked, UnknowableReviewRequired, UnknowableTimeout,
                    GameWindowLost, InputInterrupted):
                raise
            except Exception as exc:
                self._release()
                if self.battle_lost:
                    raise
                failures += 1
                log.warning(f"不可知域当前步骤复核 {failures}/3：{exc}")
                if self.preserve_run:
                    raise self._terminal(exc, UnknowableReviewRequired) from exc
                if failures >= 3:
                    raise UnknowableError(f"当前步骤多次恢复未推进：{exc}") from exc
                self._sleep(1)
                frame = self._observe()

    def _finish_defeat(self, frame):
        if not self.battle_lost:
            self.defeats += 1
        self.battle_lost = True
        self._release()
        log.warning("本轮战斗失败，正在结算并返回不可知域主界面")
        publish_progress(unknowable_outcome="defeat", unknowable_defeats=self.defeats, unknowable_completed=self.completed,
                         unknowable_restarts=self.restarts)
        with self._operation(100):
            while True:
                self._check()
                page = frame.page
                if page == "defeat":
                    frame = self._text_action(frame, "终止战斗并结算", lambda f: f.page != "defeat",
                                              "终止战斗并结算未收到回执", area=(400, 920, 950, 1040),
                                              seconds=20, attempts=1, receipt_seconds=20)
                elif page == "result":
                    # 结算按钮会先显示文字，再变为可点击的亮色；等待后用新画面定位。
                    frame = self._wait(lambda f: f.page != "result" or f.light_button((800, 940, 1120, 985)),
                                       10, frame=frame)
                    self._sleep(.4)
                    frame = self._observe()
                    if frame.page != "result":
                        continue
                    frame = self._text_action(frame, "返回主界面",
                                              lambda f: f.page in ("home", "close", "unlock", "weekly_reward", "score_update"),
                                              "战败结算后未能返回主界面", area=(450, 880, 1500, 1050),
                                              seconds=30, attempts=2, receipt_seconds=12)
                elif page == "exit":
                    if frame.has("结束本场战斗并重置", area=(500, 450, 1450, 570), contains=True):
                        frame = self._text_action(frame, "确认", lambda f: f.page != "exit",
                                                  "战败结算确认后未收到回执", area=(1000, 610, 1450, 750),
                                                  seconds=25, attempts=1, receipt_seconds=20)
                    else:
                        frame = self._exit_menu(frame, finish=True)
                elif page == "field":
                    self._key("esc")
                    frame = self._wait(lambda f: f.page == "exit", 10)
                elif page in ("component", "scepter", "curio"):
                    frame = self._select(frame)
                elif page in ("home", "close", "unlock", "weekly_reward", "score_update"):
                    self._finish_home(frame)
                    ending = "未增加通关次数" if self.retry_defeat else "任务正常结束，未增加通关次数"
                    log.info(f"本轮战斗失败，已返回不可知域主界面；{ending}")
                    publish_progress(phase="execute" if self.retry_defeat else "finish", unknowable_outcome="defeat",
                                     unknowable_defeats=self.defeats,
                                     unknowable_completed=self.completed, unknowable_restarts=self.restarts)
                    return True
                else:
                    frame = self._wait(lambda f: f.page != "unknown", 12, frame=frame)
                    if frame.page == page:
                        raise UnknowableError("战败结算出现未支持的页面，已停止后续操作")

    def _finish_home(self, frame):
        with self._operation(45):
            home_since = None
            while True:
                if frame.page == "home":
                    if home_since is None:
                        home_since = time.monotonic()
                    if time.monotonic()-home_since >= 3:
                        return True
                    self._sleep(.5)
                    frame = self._observe()
                    continue
                home_since = None
                if frame.page in ("weekly_reward", "score_update"):
                    old_page = frame.page
                    self._key("esc")
                    frame = self._wait(lambda f: f.page != old_page, 8)
                    continue
                if frame.page not in ("close", "unlock"):
                    frame = self._wait(lambda f: f.page in ("home", "close", "unlock", "score_update", "weekly_reward"), 20, frame=frame)
                    continue
                text = "确认" if frame.page == "unlock" else frame.find("点击空白处关闭", "点击领取今日补给").text
                old_page = frame.page
                frame = self._text_action(frame, text, lambda f: f.page != old_page, "结算弹窗未关闭")

    def _blind_advance_stage(self):
        return bool(self.stage and not self.stage.boss and self.stage.kind in ("战斗", "精英"))

    def _opening_attack(self):
        if self._opener_sent:
            return
        self._opener_sent = True
        try:
            self._send(auto.press_mouse, wait_time=.08)
        finally:
            self._release()
        if self._blind_advance_stage():
            for _ in range(4):
                self._sleep(.25)
                try:
                    self._hold("w")
                    self._sleep(.5)
                    self._send(auto.press_mouse, wait_time=.08)
                finally:
                    self._release()

    def _fight(self, frame):
        old = self.stage.key
        with self._operation(260):
            frame, missing = self._engage_battle(frame)
            if missing:
                frame = self._reenter_area(frame, reason="普通战斗区未出现战斗画面，重进当前区域复核剩余目标")
                if frame.page == "field" and frame.stage.key == old:
                    frame, missing = self._engage_battle(frame)
                    if missing:
                        if self._opener_sent:
                            raise UnknowableError("重进后已发现目标，但攻击仍未进入战斗，当前对局已保留")
                        log.info("重进复核后未发现目标提示，尝试下一区域入口，以实际转场确认区域进度")
                        frame = self._next_region(frame)
                        if frame.page == "field":
                            if frame.stage.key == old:
                                raise UnknowableError("普通战斗区未进入战斗，出口也未确认转场，当前对局已保留")
                            self.finished_stage = old
        return self._battle(frame) if frame.page == "battle" else frame

    def _engage_battle(self, frame):
        with self._operation(75):
            self._key("1")
            boss = self.stage.boss
            self._approach_kind = "boss" if boss else "battle"
            self._lock_seen_at = None
            self._opener_sent = False
            try:
                self._hold("w", *( () if boss else ("shift",)))
                approach_until = time.monotonic()+20
                while time.monotonic() < approach_until:
                    frame = self._observe()
                    if frame.page == "unknown":
                        self._release()
                        frame = self._wait(lambda current: current.page != "unknown", 4, frame=frame)
                    if frame.page != "field":
                        break
                    if frame.stage.key != self.stage.key:
                        return frame, False
                    # if self._lock_seen_at is not None or frame.target_locked or frame.has("Z", area=(550, 20, 1400, 160)):
                    if self._lock_seen_at is not None or frame.target_locked:
                        if not boss:
                            self._release("shift")
                        extra = 2 if boss else .2
                        self._sleep(max(0, extra - (time.monotonic() - (self._lock_seen_at or time.monotonic()))))
                        self._opening_attack()
                        break
                    if "w" not in self.held:
                        self._hold("w", *( () if boss else ("shift",)))
                    self._sleep(.06)
            finally:
                self._approach_kind = None
                self._release()
            if frame.page == "field":
                if self._opener_sent:
                    self._sleep(.25)
                blind_w = self._blind_advance_stage()
                followups_left = 11 if (self._opener_sent and blind_w) else 15
                while followups_left > 0:
                    frame = self._observe()
                    if frame.page != "field":
                        break
                    if frame.stage.key != self.stage.key:
                        return frame, False
                    if not self._opener_sent and frame.target_locked:
                        self._opening_attack()
                        followups_left = min(followups_left - 1, 11) if blind_w else followups_left - 1
                    else:
                        self._send(auto.press_mouse, wait_time=.08)
                        followups_left -= 1
                    self._sleep(.25)
            try:
                frame = self._wait(lambda f: f.page in ("battle", "component", "curio", "scepter", "close", "defeat"), 25)
            except UnknowableError as exc:
                if not (str(exc) == "当前步骤超时" and self.stage.kind == "战斗"
                        and self.frame and self.frame.page == "field" and self.frame.stage.key == self.stage.key):
                    raise
                return self.frame, True
        return frame, False

    def _battle(self, frame):
        seconds = 3600 if self.stage and self.stage.plane == 4 else 1800 if self.stage and self.stage.boss else 600
        with self._operation(seconds):
            disabled = attempts = 0
            last_toggle = 0
            while frame.page in ("battle", "unknown"):
                if frame.match("./assets/images/share/base/not_auto.png", (0, 900, 160, 1040), .9):
                    disabled += 1
                    if disabled >= 2 and attempts < 2 and time.monotonic() - last_toggle > 10:
                        self._key(cfg.get_game_hotkey("hotkey_auto_battle", "v"))
                        attempts += 1
                        last_toggle = time.monotonic()
                        disabled = 0
                else:
                    disabled = 0
                self._sleep(1)
                frame = self._observe()
            if frame.page in ("component", "curio", "scepter", "close", "field", "event"):
                self._record_victory()
            return frame

    @staticmethod
    def _rotation_delta(offset):
        return round(max(-240, min(240, offset * .42)))

    def _rotate(self, offset):
        self._check()
        dx = self._rotation_delta(offset)
        if get_control_backend(cfg) == "cloud" or getattr(auto.input_handler, "is_background", False) is True:
            try:
                self._send(auto.input_handler.mouse_move_relative, dx)
            except InputInterrupted:
                self._check()  # 输入等待到期时，保留本局或步骤超时的结束原因。
                raise
        else:
            import ctypes

            # 本地沿用 ASU 的相对位移；转一小段后，用新画面闭环校正。
            get_game_controller().switch_to_game(force=True)
            self._check()
            self._send(ctypes.windll.user32.mouse_event, 0x0001, dx, 0, 0, 0)
        self._sleep(.12)

    def _switch_to_slot2_for_rotation(self, frame, *, settle=.4, state=None):
        """1 号位为星神★阿哈时，转圈前先切到 2 号位，避免待机动作遮挡视野。"""
        if not ui.first_slot_is_aha(frame):
            return False
        log.info("检测到 1 号位为星神★阿哈，转圈前先尝试切换至 2 号位避免待机动作遮挡视野")
        self._key("2")
        if state is not None:
            state["switched"] = True
            state["frame"] = frame
        if settle > 0:
            self._sleep(settle)
        return True

    def _restore_slot1_after_rotation(self, frame=None, *, exc=None):
        """转圈结束且确认仍在区域内大世界画面时切回 1 号位；致命中断不补发键，也不掩盖原异常。"""
        if isinstance(exc, (UnknowableUnavailable, GameWindowLost, InputInterrupted)) or (
                exc is not None and not isinstance(exc, Exception)):
            return False
        current = frame if frame is not None else self.frame
        if current is None:
            return False
        try:
            self._release()
            with self._operation(8):
                self._check()
                if not getattr(current, "ocr_read", True):
                    if getattr(current, "battle", False):
                        return False
                    current = self._read_portal_frame(current)
                if current.page != "field":
                    return False
                self._key("1")
                self._sleep(.3)
            log.info("转圈结束，已切回 1 号位")
            return True
        except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
            if exc is None:
                raise
            return False
        except Exception as restore_exc:
            if exc is None:
                log.warning(f"转圈结束后切回 1 号位未完成，继续后续流程：{restore_exc}")
            return False

    def _prompt(self, frame):
        key = cfg.get_game_hotkey("hotkey_interact", "f")
        path = f"./assets/images/share/base/key_prompts/{key}.png"
        if key == "f":
            path = "./assets/images/share/unknowable/interact.png"
        return (frame.interaction_ready or frame.match(path, (1020, 550, 1150, 700), .86)
                or key == "f" and frame.match("./assets/images/screen/divergent_universe/f.png", (1050, 560, 1135, 665), .9)
                or frame.has(key.upper(), area=(1050, 560, 1135, 665)))

    def _portal_key(self, budget, seconds):
        self._check()
        if budget["left"] <= 0:
            raise UnknowableError("下一区域交互已用完输入次数")
        budget["left"] -= 1
        self._key(cfg.get_game_hotkey("hotkey_interact", "f"), seconds)
        budget["last_sent"] = time.monotonic()

    def _portal_prompt_visible(self):
        """只取新画面检测交互键，不调用 OCR、区域判定或入口图案识别。"""
        error = None
        for _ in range(3):
            self._check()
            remaining = min(value for value in (3, (self.deadline or float('inf'))-time.monotonic(),
                                                (self.operation_deadline or float('inf'))-time.monotonic()))
            try:
                with screenshot_retry_timeout(max(0, remaining)):
                    if auto.take_screenshot() is False:
                        raise UnknowableError("交互键检测未取得新画面")
                self._check()
                visible = bool(self._prompt(ui.Frame(auto.screenshot.copy())))
                self._check()
                return visible
            except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                raise
            except Exception as exc:
                self._release()
                error = exc
                self._sleep(.1)
        raise UnknowableError(f"连续无法读取交互键提示，已停止前进：{error}")

    def _capture_portal_frame(self):
        """转向后只取新画面用于纯视觉入口与交互键检测，不调用全图 OCR。"""
        error = None
        for _ in range(3):
            self._check()
            remaining = min(value for value in (3, (self.deadline or float('inf'))-time.monotonic(),
                                                (self.operation_deadline or float('inf'))-time.monotonic()))
            try:
                with screenshot_retry_timeout(max(0, remaining)):
                    if auto.take_screenshot() is False:
                        raise UnknowableError("转向后截图未返回新画面")
                self._check()
                frame = ui.Frame(auto.screenshot.copy(), ocr_read=False)
                self._check()
                self.frame = frame
                return frame
            except (GameWindowLost, InputInterrupted):
                raise
            except UnknowableUnavailable:
                self._release()
                raise
            except Exception as exc:
                self._release()
                error = exc
                self._sleep(.1)
        raise UnknowableError(f"连续无法取得转向后画面：{error}")

    def _read_portal_frame(self, frame):
        """仅在需要核对页面、交互面板或悬浮文字时，对当前截图补跑一次完整 OCR。"""
        if getattr(frame, "ocr_read", True):
            return frame
        self._check()
        try:
            full = ui.Frame.read(frame.image)
            self._check()
            self.frame = full
            if full.page == "story_required":
                raise _story_required_error()
            return full
        except (GameWindowLost, InputInterrupted):
            raise
        except UnknowableUnavailable:
            self._release()
            raise
        except Exception:
            self._release()
            self._sleep(.25)
            return self._observe()

    @staticmethod
    def _portal_targets(frame, *, colors=None, stop_on_match=False):
        if ui.portal_targets is ui._BASE_PORTAL_TARGETS:
            return ui.portal_targets(frame, colors=colors, stop_on_match=stop_on_match)
        result = ui.portal_targets(frame)
        if colors is not None:
            allowed = set(colors)
            result = tuple(item for item in result if item.color in allowed)
        return result

    def _walk_portal(self, frame, old, color, budget):
        """视角确定后每步只检测 F；满十步或出现 F 才结束靠近并完整复核。"""
        self._release()
        self._check()
        if frame.page != "field" or frame.stage.key != old:
            return frame
        initial = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
        if initial and ui.portal_color(initial.text) == color and self._prompt(frame):
            return self._interact_portal(frame, old, budget)
        for _ in range(10):
            self._key("w", .15)
            if get_control_backend(cfg) == "cloud":
                self._sleep(.2)
            if self._portal_prompt_visible():
                break
        frame = self._observe()
        if frame.page == "field" and frame.stage.key == old:
            label = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
            if label and ui.portal_color(label.text) == color and self._prompt(frame):
                return self._interact_portal(frame, old, budget)
        return frame

    def _interact_portal(self, frame, old, budget=None):
        self._release()
        initial = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
        expected_color = ui.portal_color(initial.text) if initial else None
        budget = budget if budget is not None else {"left": 3, "last_sent": 0}
        with self._operation(25):
            sent = 1 if budget["last_sent"] else 0
            if (not sent and frame is self.frame and frame.page == "field" and frame.stage.key == old
                    and expected_color and self._prompt(frame)):
                # 最新截图中的 F 提示可能只出现一帧，先响应，再等新画面确认转场。
                self._portal_key(budget, .5)
                sent = 1
            self._sleep(.3)
            frame = self._observe()
            backsteps = 0
            receipt_until = budget["last_sent"]+3 if budget["last_sent"] else 0
            while True:
                if frame.page == "field" and frame.stage.key != old or frame.page not in ("field", "unknown"):
                    self.reward_finished = False
                    return frame
                # 转场和迟到回执期间只等待，禁止退回原区域或重复交互。
                if frame.page == "unknown" or time.monotonic() < receipt_until:
                    self._sleep(.25)
                    frame = self._observe()
                    continue
                label = frame.find(*ui.PORTAL_LABELS,
                                   area=(1130, 550, 1650, 720))
                if label and self._prompt(frame):
                    if expected_color and ui.portal_color(label.text) != expected_color:
                        raise UnknowableError("交互提示已变为其他区域，需要重新对准已选入口")
                    if sent >= 3:
                        raise UnknowableError("下一区域交互未收到转场回执")
                    self._portal_key(budget, .5)
                    sent += 1
                    receipt_until = time.monotonic()+3
                elif backsteps < 3 and not self._prompt(frame):
                    # 截图到停步存在延迟，可能已经越过窄小的交互范围。
                    self._key("s", .08)
                    backsteps += 1
                    self._sleep(.3)
                else:
                    raise UnknowableError("停步后未能重新靠近下一区域交互点")
                frame = self._observe()

    def _next_region(self, frame, *, preferred="red", _budget=None):
        old = self.stage.key
        budget = _budget if _budget is not None else {"left": 60, "last_sent": 0}
        with self._operation(140):
            while True:
                self._check()
                try:
                    return self._navigate_portal(frame, preferred=preferred, budget=budget)
                except UnknowableError as exc:
                    self._check()
                    # 先用新画面接收迟到的转场，不能把已推进的区域再次暂离。
                    if budget["last_sent"]:
                        self._sleep(max(0, budget["last_sent"]+3-time.monotonic()))
                    frame = self._wait(lambda f: f.page != "unknown", 6)
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                    if budget.get("reentered"):
                        raise UnknowableError(f"暂离重进后仍无法前往下一区域：{exc}") from exc
                    if budget["left"] <= 0:
                        raise
                    budget["reentered"] = True
                    frame = self._reenter_area(
                        frame, reason=f"前往下一区域未成功（{exc}），暂离并继续原对局后重试（1/1）")
                    self._check()
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                    # 暂离重进后回到出生点通常离出口较远，先沿初始朝向前进 2 秒再开始后续流程。
                    self._key("w", 2)
                    frame = self._wait(lambda f: f.page != "unknown", 6)
                    if frame.page != "field" or frame.stage.key != old:
                        return frame

    def _navigate_portal(self, frame, *, preferred, budget):
        old = self.stage.key
        # 首轮扫描跳过每步全图 OCR，仅靠纯视觉快速筛门；若触发暂离重进，二轮恢复全量 OCR 兜底悬浮文字。
        fast_scan = not budget.get("reentered")
        rotation_state = {"switched": False, "frame": None}
        result = None
        caught = None
        with self._operation(140):
            try:
                result = self._navigate_portal_loop(
                    frame, old=old, preferred=preferred, budget=budget,
                    fast_scan=fast_scan, rotation_state=rotation_state)
                return result
            except BaseException as exc:
                caught = exc
                raise
            finally:
                if rotation_state["switched"]:
                    restore_frame = result if result is not None else (self.frame or rotation_state["frame"])
                    self._restore_slot1_after_rotation(restore_frame, exc=caught)

    def _navigate_portal_loop(self, frame, *, old, preferred, budget, fast_scan, rotation_state):
        panel = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
        if panel and ui.portal_color(panel.text) == preferred and self._prompt(frame):
            return self._interact_portal(frame, old, budget)
        # 一圈扫描优先找红色；只有扫描完仍没有红色才使用蓝色。
        fallback = None
        fallback_offset = 0
        cached_targets = None
        waited_before_rotate = False
        scan = 0
        while scan < 36:
            if scan > 0 or waited_before_rotate:
                if not getattr(frame, "ocr_read", True):
                    if frame.battle:
                        frame = self._read_portal_frame(frame)
                        if frame.page != "field" or frame.stage.key != old:
                            return frame
                    elif self._prompt(frame):
                        frame = self._read_portal_frame(frame)
                if getattr(frame, "ocr_read", True):
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                    if self._prompt(frame):
                        panel = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
                        if panel:
                            panel_color = ui.portal_color(panel.text)
                            if panel_color == preferred:
                                return self._interact_portal(frame, old, budget)
                            if panel_color == "green":
                                fallback = scan, "green"
                                fallback_offset = 0
                                if old == (3, 4):
                                    red = None
                                    break
                            elif panel_color == "blue" and (fallback is None or fallback[1] != "green"):
                                fallback = scan, "blue"
                                fallback_offset = 0
            if preferred == "purple":
                scan_colors = ("purple",)
            elif fallback is not None and fallback[1] == "green":
                scan_colors = (preferred, "green")
            else:
                scan_colors = (preferred, "green", "blue")
            targets = self._portal_targets(frame, colors=scan_colors, stop_on_match=True)
            red = next((target for target in targets if target.color == preferred), None)
            if red:
                cached_targets = [target for target in targets if target.color == preferred]
                break
            green = next((target for target in targets if target.color == "green"), None)
            blue = next((target for target in targets if target.color == "blue"), None)
            if green:
                fallback = scan, "green"
                fallback_offset = green.point[0]-960
                if old == (3, 4):
                    cached_targets = [target for target in targets if target.color == "green"]
                    break
            elif blue and (fallback is None or fallback[1] != "green"):
                fallback = scan, "blue"
                fallback_offset = blue.point[0]-960
            if not waited_before_rotate:
                # 战斗或事件刚结束时出口可能尚未加载完成，首次旋转前先等待 2 秒并复查当前视野。
                waited_before_rotate = True
                if not rotation_state["switched"]:
                    self._switch_to_slot2_for_rotation(frame, settle=0, state=rotation_state)
                self._sleep(2)
                frame = self._capture_portal_frame() if fast_scan else self._observe()
                if getattr(frame, "ocr_read", True) and (frame.page != "field" or frame.stage.key != old):
                    return frame
                continue
            self._rotate(-570)
            scan += 1
            frame = self._capture_portal_frame() if fast_scan else self._observe()
            if getattr(frame, "ocr_read", True) and (frame.page != "field" or frame.stage.key != old):
                return frame
        else:
            red = None
            if fallback is None or preferred == "purple":
                if not getattr(frame, "ocr_read", True):
                    frame = self._read_portal_frame(frame)
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                raise UnknowableError("未找到下一区域交互点")
            # 回看备用入口时逐步取新画面，见到目标即停，不能按次数连续转过头。
            fb_color = fallback[1]
            for _ in range(36-fallback[0]):
                self._rotate(570)
                frame = self._capture_portal_frame() if fast_scan else self._observe()
                if getattr(frame, "ocr_read", True):
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                elif frame.battle:
                    frame = self._read_portal_frame(frame)
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                fb_targets = [target for target in self._portal_targets(frame, colors=(fb_color,))
                              if target.color == fb_color]
                if fb_targets:
                    cached_targets = fb_targets
                    break
                if self._prompt(frame):
                    frame = self._read_portal_frame(frame)
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                    panel = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
                    if panel and ui.portal_color(panel.text) == fb_color:
                        break
        color = preferred if red else fallback[1]
        last_offset = red.point[0]-960 if red else fallback_offset
        lost = 0
        lost_probe_done = False
        turning_since = None
        best_offset = None
        last_target = red
        expected_point = red.point if red else None
        tracking_reads = 0

        def turn(offset):
            nonlocal expected_point
            self._rotate(offset)
            if expected_point is not None:
                expected_point = (expected_point[0]-self._rotation_delta(offset), expected_point[1])

        def bypass(reason):
            nonlocal turning_since, best_offset, lost, lost_probe_done, last_offset, last_target, expected_point, tracking_reads
            used = budget.get("bypasses", 0)
            if used >= 2:
                raise UnknowableError("已尝试两次侧移绕行，仍无法对准出口")
            budget["bypasses"] = used+1
            self._release()
            log.info(f"{reason}，尝试 A 0.5 秒、W 0.5 秒绕行（{used+1}/2）")
            self._key("a", .5)
            self._key("w", .5)
            turning_since = None
            best_offset = None
            lost = 0
            lost_probe_done = False
            last_offset = None  # 侧移后目标位置改变，重新定位前不能沿旧视角盲目前进。
            last_target = expected_point = None
            tracking_reads = 0
            current = self._observe()
            return self._wait(lambda f: f.page != "unknown", 6, frame=current)

        while True:
            if getattr(frame, "ocr_read", True):
                if frame.page != "field" or frame.stage.key != old:
                    self.reward_finished = False
                    return frame
            elif frame.battle:
                frame = self._read_portal_frame(frame)
                if frame.page != "field" or frame.stage.key != old:
                    self.reward_finished = False
                    return frame
            # 到达交互范围后图案可能超出画面。先核对交互面板，立即松开 W。
            if self._prompt(frame):
                frame = self._read_portal_frame(frame)
                if frame.page != "field" or frame.stage.key != old:
                    self.reward_finished = False
                    return frame
                label = frame.find(*ui.PORTAL_LABELS,
                                   area=(1130, 550, 1650, 720))
                if label and ui.portal_color(label.text) == color:
                    return self._interact_portal(frame, old, budget)
            if cached_targets is not None:
                targets, cached_targets = cached_targets, None
            else:
                targets = [target for target in self._portal_targets(frame, colors=(color,)) if target.color == color]
            if targets:
                tracking_reads = 0
            elif tracking_reads < 8 and (tracked := ui.track_portal(frame, last_target, expected_point)):
                if not tracking_reads:
                    log.info("出口图案暂被遮挡，沿已确认入口的位置继续对准")
                tracking_reads += 1
                targets = [tracked]
            if not targets and not getattr(frame, "ocr_read", True):
                # 图案与红块跟踪均未命中时，对同一张截图补跑 OCR，核对悬浮文字、调试台遮挡与当前页面。
                frame = self._read_portal_frame(frame)
                if frame.page != "field" or frame.stage.key != old:
                    self.reward_finished = False
                    return frame
                if self._prompt(frame):
                    label = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
                    if label and ui.portal_color(label.text) == color:
                        return self._interact_portal(frame, old, budget)
                if ui.portal_targets is ui._BASE_PORTAL_TARGETS:
                    targets = list(ui.portal_text_targets(frame, colors=(color,)))
                else:
                    targets = [target for target in self._portal_targets(frame, colors=(color,)) if target.color == color]
                if targets:
                    tracking_reads = 0
            need_full_check = not targets or any(abs(item.point[0]-960) <= 65 for item in targets)
            if need_full_check and not getattr(frame, "ocr_read", True):
                # 对准完毕、准备前进或检查挡路前，先用当前截图补跑完整 OCR 确认状态。
                frame = self._read_portal_frame(frame)
                if frame.page != "field" or frame.stage.key != old:
                    self.reward_finished = False
                    return frame
                if self._prompt(frame):
                    label = frame.find(*ui.PORTAL_LABELS, area=(1130, 550, 1650, 720))
                    if label and ui.portal_color(label.text) == color:
                        return self._interact_portal(frame, old, budget)
            if need_full_check:
                # 转向一次就可能从画面边缘来到中央，挡路判定使用当前名称位置，不沿用旧偏移。
                world_table = next((item for item in frame.texts((100, 90, 1920, 850))
                                    if "调试台" in item.text and not (
                                        1020 <= item.point[0] < 1620 and 550 <= item.point[1] < 720)), None)
                table_in_route = bool(world_table and 740 <= world_table.point[0] < 1180
                                      and 160 <= world_table.point[1] < 650)
                obscures_exit = bool(world_table and 860 <= world_table.point[0] < 1060
                                     and 160 <= world_table.point[1] < 650)
                blocked_prompt = (frame.has("调试台", contains=True, area=(1130, 550, 1650, 720))
                                  and (world_table is None or table_in_route))
                if (self.stage.key == (3, 5) or self.stage.key in self.workbench_done) and (
                        blocked_prompt or not targets and obscures_exit):
                    frame = bypass("出口路线被造物调试台挡住")
                    continue
            if not targets:
                self._release()
                lost += 1
                if lost > (18 if last_offset is None else 6):
                    if turning_since is not None and time.monotonic()-turning_since >= 10:
                        frame = bypass("转向后持续未能重新确认出口")
                        continue
                    raise UnknowableError("传送点离开视野，无法继续靠近")
                if lost <= 2:
                    self._sleep(.15)
                elif last_offset is None:
                    # A 侧移后入口向右偏移，先转向找回图案或 F 提示，不重复旧的前进探测。
                    turn(160)
                elif abs(last_offset) <= 65 and not lost_probe_done:
                    # 靠近后图案可能超出视野，再探一组；仍未恢复则停止盲目前进。
                    lost_probe_done = True
                    frame = self._walk_portal(frame, old, color, budget)
                    continue
                elif abs(last_offset) > 65:
                    turn(160 if last_offset > 0 else -160)
                else:
                    self._sleep(.15)
                frame = self._capture_portal_frame() if last_offset is None or abs(last_offset) > 65 else self._observe()
                continue
            lost = 0
            lost_probe_done = False
            target = min(targets, key=lambda item: abs(item.point[0]-960))
            last_target = target
            expected_point = target.point
            offset = target.point[0]-960
            last_offset = offset
            if abs(offset) > 65:
                self._release()
                if (turning_since is None or best_offset is None
                        or abs(offset) <= best_offset-max(8, best_offset*.12)):
                    turning_since = time.monotonic()
                    best_offset = abs(offset)
                elif time.monotonic()-turning_since >= 10:
                    frame = bypass("连续调整视角 10 秒仍无对准进展")
                    continue
                turn(offset)
                frame = self._capture_portal_frame()
            elif self._prompt(frame):
                turning_since = None
                best_offset = None
                self._release()
                label = frame.find(*ui.PORTAL_LABELS,
                                   area=(1130, 550, 1650, 720))
                if label and ui.portal_color(label.text) == color:
                    return self._interact_portal(frame, old, budget)
                frame = self._walk_portal(frame, old, color, budget)
            else:
                turning_since = None
                best_offset = None
                frame = self._walk_portal(frame, old, color, budget)

    def _detect_event(self, *, all_targets=False):
        self._check()
        remaining = min(value for value in (3, (self.operation_deadline or float('inf'))-time.monotonic(),
                                            (self.deadline or float('inf'))-time.monotonic()))
        with screenshot_retry_timeout(max(0, remaining)):
            if auto.take_screenshot() is False:
                raise UnknowableError("画框识别未取得新画面")
        image = auto.screenshot
        target = {"model_path": "./assets/model/divergent.onnx", "names": ["door", "event"], "target_class": "event"}
        results = []
        try:
            self._check()
            results = auto.find_element(target, "yolo_with_multiple_targets", .2, relative=True, take_screenshot=False) or []
            if not results or all_targets:
                # 绿色画框在全图缩小后置信度偏低，复用同一帧的重叠局部，不降低识别阈值。
                sx, sy = image.width/1920, image.height/1080
                for left in (0, 400, 800, 1200):
                    self._check()
                    x, y = round(left*sx), round(120*sy)
                    patch = image.crop((x, y, round((left+720)*sx), round(840*sy)))
                    auto.screenshot = patch
                    boxes = auto.find_element(target, "yolo_with_multiple_targets", .2, relative=True, take_screenshot=False) or []
                    for (x1, y1), (x2, y2) in boxes:
                        # 截断在局部边缘的框留给相邻重叠区域复核。
                        if x1 <= 3 or y1 <= 3 or x2 >= patch.width-3 or y2 >= patch.height-3:
                            continue
                        box = ((x+x1, y+y1), (x+x2, y+y2))
                        results.append(box)
        finally:
            auto.screenshot = image
        self._check()
        results = ui.distinct_event_boxes(results, (30*image.width/1920, 30*image.height/1080))
        self._visible_event_count = len(results)
        return min(results, key=lambda box: abs((box[0][0]+box[1][0])/2-auto.screenshot.width/2)) if results else None

    def _wait_after_leave(self):
        """暂离可能触发剧情，复用自动对话后再继续原对局。"""
        from utils.autoplot_detector import SceneDetector

        def detect(function, *args, **kwargs):
            self._check()
            remaining = max(0, min(3, self.operation_deadline-time.monotonic()))
            with screenshot_retry_timeout(remaining):
                result = function(*args, **kwargs)
            self._check()
            return result

        with self._operation(120):
            skip_pending_until = 0
            dialog_seen = False
            while True:
                frame = self._observe()
                if (frame.has("黑塔的办公室", area=(0, 0, 700, 160))
                        or frame.page in ("expansion", "home", "resume")):
                    return frame
                if time.monotonic() < skip_pending_until:
                    if detect(SceneDetector.click_confirm, max_retries=1):
                        skip_pending_until = 0
                    self._sleep(.3)
                    continue
                # 跳过按钮可单独出现在过场中，无须先命中普通对话图标。
                if detect(SceneDetector.detect_skip_button):
                    if not dialog_seen:
                        log.info("暂离后触发剧情，正在自动跳过或推进对话")
                        dialog_seen = True
                    skip_pending_until = time.monotonic()+3
                elif detect(SceneDetector.is_dialog_scene):
                    if not dialog_seen:
                        log.info("暂离后触发剧情，正在自动跳过或推进对话")
                        dialog_seen = True
                    if not detect(SceneDetector.click_dialog_option):
                        detect(SceneDetector.click_continue)
                self._sleep(.3)

    def _reenter_area(self, frame, *, reason="剩余事件不在视野内，暂离后继续当前对局以恢复视角"):
        """暂离保留当前区域进度，继续原对局以恢复初始视角。"""
        old = self.stage.key
        with self._operation(180):
            log.info(reason)
            if frame.page == "field":
                self._key("esc")
                frame = self._wait(lambda f: f.page == "exit", 10)
            frame = self._text_action(frame, "暂离", lambda f: f.page != "exit", "暂离未收到回执",
                                      area=(1000, 800, 1840, 960), attempts=2)
            try:
                self._wait_after_leave()
            except UnknowableUnavailable:
                raise
            except UnknowableError as exc:
                raise UnknowableError(f"暂离后未能处理完剧情并返回办公室或不可知域主页：{exc}") from exc
            frame = self._enter(resume_only=True)
            if frame.page == "field" and frame.stage.key != old:
                raise UnknowableError("暂离继续后区域发生变化，停止沿用旧区域目标")
            return frame

    def _event_area(self, frame):
        with self._operation(1800):
            old = self.stage.key
            remaining = 0
            for index in range(5):
                if index == 0 and frame.page == "event":
                    self._event_count_at_start = max(1, self._event_count_at_start)  # 接管已打开的内容，不再次按 F。
                else:
                    frame = self._event(frame)
                remaining = max(0, max(remaining, self._event_count_at_start)-1)
                # 先完成当前事件产生的奖励，再重新识别剩余画框。
                with self._operation(780):
                    unknown_since = None
                    while frame.page != "field":
                        if frame.page != "unknown":
                            unknown_since = None
                        if frame.page in ("scepter", "component", "curio"):
                            frame = self._select(frame)
                        elif frame.page == "close":
                            label = frame.find("点击空白处关闭", "点击领取今日补给")
                            frame = self._text_action(frame, label.text, lambda f: f.page != "close", "事件奖励弹窗未关闭")
                        elif frame.page == "event":
                            frame = self._process_event()
                        elif frame.page == "battle":
                            frame = self._battle(frame)
                        elif frame.page == "unknown":
                            if unknown_since is None:
                                unknown_since = time.monotonic()
                            if time.monotonic()-unknown_since > 35:
                                raise UnknowableError("事件结果持续无法识别，已保留当前对局")
                            self._sleep(.5)
                            frame = self._observe()
                        else:
                            return frame
                if frame.stage.key != old:
                    return frame
                if self.event_battle_finished == old:
                    # 战斗胜利已确认，交回主循环走暂离复核，避免把残留画框当成新事件。
                    return frame
                self._sleep(1)
                if not self._detect_event(all_targets=True):
                    if remaining == 0:
                        self.finished_stage = old
                        self.event_battle_finished = None
                        return self._observe()
                    frame = self._reenter_area(self._observe())
                    if frame.page != "field" or frame.stage.key != old:
                        return frame
                    if not self._remaining_events_visible():
                        if remaining > 0:
                            continue
                        self.finished_stage = old
                        self.event_battle_finished = None
                        return self._observe()
                log.info(f"继续处理本区域剩余事件（已完成 {index+1} 个）")
            raise UnknowableError("事件区域处理达到 5 次上限，保留对局等待检查")

    def _resume_event_area(self, frame):
        old = self.stage.key
        with self._operation(120):
            frame = self._reenter_area(frame, reason="事件战斗已确认获胜，重进当前区域核对剩余画框")
            if frame.page != "field" or frame.stage.key != old:
                return frame
            if not self._remaining_events_visible():
                self.finished_stage = old
                self.event_battle_finished = None
                return self._observe()
        # 后续事件可能再次引发战斗，沿用事件区域自己的完整预算。
        self.event_battle_finished = None
        return self._event_area(frame)

    def _remaining_events_visible(self):
        # 初次计数只是线索。重进后以两次一致的新识别为准，兼容已完成画框短暂重现。
        with self._operation(30):
            self._sleep(1.2)
            previous = None
            stable = 0
            error = None
            for _ in range(4):
                try:
                    found = bool(self._detect_event(all_targets=True))
                except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                    raise
                except Exception as exc:
                    previous = None
                    stable = 0
                    error = exc
                    log.info(f"重进后画框暂时无法读取，继续复核：{exc}")
                else:
                    stable = stable+1 if found == previous else 1
                    previous = found
                    if stable >= 2:
                        return found
                self._sleep(.6)
            detail = f"：{error}" if error else ""
            raise UnknowableError(f"重进后画框仍在变化或持续无法识别，保留当前区域等待复核{detail}")

    def _event(self, frame):
        with self._operation(80):
            event = None
            self._event_count_at_start = 0
            for attempt in range(2):
                try:
                    event = self._detect_event(all_targets=True)
                except Exception as exc:
                    log.warning(f"画框识别失败（{attempt+1}/2）：{exc}")
                if event:
                    self._event_count_at_start = max(1, self._visible_event_count)
                    break
                if attempt == 0:
                    self._key("w", 2)
            if not event:
                message = "画框前进 2 秒复核后仍未识别；需评估现有模型阈值、截图和替代识别方案"
                if self.preserve_run:
                    raise self._terminal(message, UnknowableReviewRequired)
                raise UnknowableError(message)
            misses = 0
            old = self.stage.key if self.stage else None
            area_started = area_baseline = None
            obstacle_attacks = 0
            strafe_started = None
            forward_probes = 0
            while True:
                self._check()
                prompt = self._prompt(frame)
                if prompt:
                    area_started = area_baseline = None
                    strafe_started = None
                if prompt and frame.has("事件", area=(1130, 550, 1650, 720)):
                    self._key(cfg.get_game_hotkey("hotkey_interact", "f"))
                    self._sleep(.8)
                    frame = self._observe()
                    if frame.page != "field":
                        break
                elif event:
                    (left, top), (right, bottom) = event
                    offset = (left+right)/2 * 1920/auto.screenshot.width - 960
                    if abs(offset) > 90:
                        area_started = area_baseline = None
                        now = time.monotonic()
                        if strafe_started is None:
                            strafe_started = now
                        if now-strafe_started >= 10:
                            if forward_probes >= 2:
                                raise UnknowableError("左右调整画框位置并前进复核两次后仍未对准，已停止移动并保留现场")
                            forward_probes += 1
                            log.info(f"左右调整画框位置 10 秒仍未对准，前进 1 秒后继续识别（{forward_probes}/2）")
                            self._key("w", 1)
                            strafe_started = None
                        else:
                            self._key("a" if offset < 0 else "d", .2)
                    else:
                        strafe_started = None
                        area = max(0, right-left)*max(0, bottom-top)/(auto.screenshot.width*auto.screenshot.height)
                        now = time.monotonic()
                        blocked = False
                        if not prompt:
                            if area_baseline is None:
                                area_started, area_baseline = now, area
                            elif now-area_started >= 2:
                                # 与差分宇宙一致，前进 2 秒后画框面积应至少增长 8%。
                                blocked = area < area_baseline*1.08
                                area_started, area_baseline = now, area
                        if blocked:
                            if obstacle_attacks >= 3:
                                raise UnknowableError("已尝试普攻清障 3 次，画框仍未靠近，已停止移动并保留现场")
                            self._check()
                            self._release()
                            obstacle_attacks += 1
                            log.info(f"靠近画框暂未前进，普攻一次尝试清除障碍（{obstacle_attacks}/3）")
                            self._send(auto.press_mouse, wait_time=.08)
                            self._sleep(.5)
                            area_started = area_baseline = None
                        else:
                            self._key("w", .35)
                else:
                    strafe_started = None
                    area_started = area_baseline = None
                    self._sleep(.3)
                frame = self._observe()
                if frame.page != "field":
                    break
                if old is not None and frame.stage and frame.stage.key != old:
                    break
                if self._prompt(frame) and frame.has("事件", area=(1130, 550, 1650, 720)):
                    continue
                try:
                    event = self._detect_event()
                except (GameWindowLost, InputInterrupted, UnknowableTimeout):
                    raise
                except Exception as exc:
                    event = None
                    log.warning(f"靠近画框时识别暂时不可用：{exc}")
                misses = 0 if event else misses+1
                if not event:
                    area_started = area_baseline = None
                    strafe_started = None
                if misses >= 2:
                    raise UnknowableError("靠近画框时连续丢失目标，已停止沿旧位置移动")
            return self._process_event() if frame.page == "event" else frame

    def _process_event(self):
        from tasks.weekly.divergent_universe import DivergentUniverse

        with self._operation(125):
            while True:
                self._check()
                DivergentUniverse().process_event()
                self._check()
                frame = self._observe()
                if frame.page != "event":
                    return frame
                self._sleep(.3)

    def _rest(self, frame):
        # 调试台会改变当前位置与视角，先定位出口；绕台由出口导航按实际阻挡情况处理。
        self.finished_stage = self.stage.key
        return self._next_region(frame)

    def _use_workbench(self, frame):
        from tasks.weekly.unknowable_workbench import Workbench, number

        key = self.stage.key if self.stage else None
        bench = None
        result = None
        caught = None
        try:
            with self._operation(450):
                if frame.page == "bench_preview":
                    # 接管未确认的预览时先返回详情，那里才显示可用碎片预算。
                    self._key("esc")
                    frame = self._wait(lambda f: f.page in ("bench_upgrade", "bench_menu"), 10)
                if frame.page == "field":
                    frame = self._open_workbench(frame)
                if frame.page == "field":
                    if key:
                        self.workbench_done.add(key)
                    result = frame
                    return result
                if not frame.page.startswith("bench_"):
                    raise UnknowableError("未确认造物调试台界面")
                budget = number(frame, (1660, 25, 1810, 95))
                if budget is None:
                    raise UnknowableError("无法读取本次调试台宇宙碎片预算")
                bench = Workbench(self, budget=budget)
                frame = bench.run(frame, rewrite_limit=max(0, self.rewrite_limit-self.workbench_counts['rewritten']))
                if key:
                    self.workbench_done.add(key)
                if key == (4, 1) and frame.page == "field":
                    # 第四位面只有一场战斗；调试台改变了方向，重进后从已验证的出生方向开战。
                    frame = self._reenter_area(frame, reason="第四位面调试完成，暂离并继续进度以恢复面向首领的方向")
                result = frame
                return result
        except (UnknowableUnavailable, GameWindowLost, InputInterrupted) as exc:
            caught = exc
            raise
        except Exception as exc:
            log.warning(f"本次调试台流程暂未完成，尝试按 Esc 退出，保留已确认的操作并继续挑战：{exc}")
            try:
                result = self._recover_workbench(key)
                return result
            except BaseException as recover_exc:
                caught = recover_exc
                raise
        except BaseException as exc:
            caught = exc
            raise
        finally:
            if bench:
                for name in self.workbench_counts:
                    self.workbench_counts[name] += getattr(bench, name)
                publish_progress(unknowable_workbench=dict(self.workbench_counts))
            if self._workbench_switched_slot:
                self._workbench_switched_slot = False
                self._restore_slot1_after_rotation(result, exc=caught)

    def _recover_workbench(self, key):
        self._release()
        with self._operation(60):
            frame = self._observe()
            escapes = 0
            handled = 0
            unknown_since = None
            while True:
                if frame.page == "field":
                    if key:
                        self.workbench_done.add(key)
                    return frame
                if handled >= 20:
                    break
                if frame.page == "unknown":
                    if unknown_since is None:
                        unknown_since = time.monotonic()
                    if time.monotonic()-unknown_since < 3:
                        self._sleep(.3)
                        frame = self._observe()
                        continue
                else:
                    unknown_since = None
                try:
                    if frame.page in ("component", "scepter", "curio"):
                        handled += 1
                        frame = self._select(frame)
                        continue
                    if frame.page == "scepter_replace":
                        handled += 1
                        frame = self._replace_scepter(frame)
                        continue
                    if frame.page == "domain_tutorial":
                        handled += 1
                        frame = self._close_domain_tutorial(frame)
                        continue
                except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                    raise
                except Exception as exc:
                    log.warning(f"调试台弹窗暂时无法处理，改用 Esc 尝试退出：{exc}")
                    frame = self._observe()
                    if frame.page == "field":
                        continue
                if escapes >= 8 or handled >= 20:
                    break
                previous = frame.page
                escapes += 1
                handled += 1
                log.info(f"尝试按 Esc 关闭调试台相关界面（{escapes}/8）")
                try:
                    self._key("esc")
                except (UnknowableUnavailable, GameWindowLost, InputInterrupted):
                    raise
                except Exception as exc:
                    log.warning(f"Esc 输入回执暂时缺失，先检查游戏画面：{exc}")
                until = min(time.monotonic()+4, self.operation_deadline)
                while True:
                    self._sleep(.3)
                    frame = self._observe()
                    if (frame.page == "field" or frame.page != "unknown" and frame.page != previous
                            or time.monotonic() >= until):
                        break
            raise UnknowableError("已尝试 Esc 退出调试台，仍无法回到可继续的区域，当前对局已保留")

    def _close_domain_tutorial(self, frame):
        with self._operation(45):
            for _ in range(6):
                if frame.page == "unknown":
                    frame = self._wait(lambda f: f.page != "unknown", 6)
                if frame.page != "domain_tutorial":
                    return frame
                if frame.has("关闭", area=(600, 800, 1300, 1000)):
                    return self._text_action(frame, "关闭", lambda f: f.page not in ("domain_tutorial", "unknown"),
                                             "不可知域教程未关闭", area=(600, 800, 1300, 1000))
                caption = tuple(label.text for label in frame.texts((500, 650, 1450, 790)))
                def advanced(current):
                    if current.page not in ("domain_tutorial", "unknown"):
                        return True
                    after = tuple(label.text for label in current.texts((500, 650, 1450, 790)))
                    return current.page == "domain_tutorial" and (current.has("关闭", area=(600, 800, 1300, 1000))
                            or bool(after) and after != caption)
                frame = self._action(frame, lambda f: f.match("./assets/images/share/unknowable/tutorial_next.png",
                                     (1750, 400, 1910, 620), .9) if f.page == "domain_tutorial" else None,
                                     advanced, "教程未能翻到下一页", seconds=10, attempts=2)
            raise UnknowableError("不可知域教程超过允许页数，已保留当前画面")

    def _open_workbench(self, frame):
        self._workbench_switched_slot = False
        rotation_state = {"switched": False, "frame": None}
        result = None
        caught = None
        with self._operation(75):
            try:
                result = self._open_workbench_loop(frame, rotation_state=rotation_state)
                return result
            except BaseException as exc:
                caught = exc
                raise
            finally:
                if rotation_state["switched"]:
                    if caught is None and result is not None and result.page.startswith("bench_"):
                        self._workbench_switched_slot = True
                    else:
                        restore_frame = result if result is not None else (self.frame or rotation_state["frame"])
                        restored = self._restore_slot1_after_rotation(restore_frame, exc=caught)
                        if (not restored and isinstance(caught, Exception)
                                and not isinstance(caught, (UnknowableUnavailable, GameWindowLost, InputInterrupted))):
                            self._workbench_switched_slot = True

    def _open_workbench_loop(self, frame, *, rotation_state):
        old = self.stage.key
        def observe():
            # 转向、短步后区域标题可能短暂漏读；停步等新画面，沿用当前操作预算。
            return self._wait(lambda f: f.page != "unknown", 6)

        def abandon(reason):
            self._release()
            log.info(f"{reason}，放弃本次造物调试台，继续挑战")
            return frame

        if self.stage.kind == "休整" and not frame.has("调试台", contains=True):
            # 休整区出生点看不到调试台文字，先沿初始朝向接近，再按文字短步交互。
            self._key("w", 2)
            frame = observe()
            if frame.page != "field" or frame.stage.key != old:
                return frame
        for scan in range(36):
            panel = frame.find("调试台", area=(1130, 550, 1650, 720), contains=True)
            if panel:
                self._key(cfg.get_game_hotkey("hotkey_interact", "f"))
                return self._wait(lambda f: f.page.startswith("bench_"), 15)
            label = next((label for label in frame.texts((100, 90, 1620, 850))
                          if "调试台" in label.text and not (1020 <= label.point[0] < 1620 and 550 <= label.point[1] < 720)), None)
            if label:
                break
            if scan == 0:
                self._switch_to_slot2_for_rotation(frame, settle=.4, state=rotation_state)
            self._rotate(570)
            frame = observe()
            if frame.page != "field" or frame.stage.key != old:
                return frame
        else:
            # 后续休整区按初始朝向直行，搜索失败也必须恢复搜索前的视角。
            for _ in range(36):
                self._rotate(-570)
            frame = observe()
            return abandon("当前视野未找到造物调试台")
        misses = forward_steps = 0
        for _ in range(50):
            if frame.page != "field" or frame.stage.key != old:
                return frame
            if frame.has("调试台", area=(1130, 550, 1650, 720), contains=True):
                self._key(cfg.get_game_hotkey("hotkey_interact", "f"))
                return self._wait(lambda f: f.page.startswith("bench_"), 15)
            label = next((label for label in frame.texts((100, 90, 1620, 850))
                          if "调试台" in label.text and not (1020 <= label.point[0] < 1620 and 550 <= label.point[1] < 720)), None)
            if label is None:
                misses += 1
                if misses >= 3:
                    return abandon("靠近时连续丢失调试台文字")
                self._sleep(.2)
                frame = observe()
                continue
            misses = 0
            if forward_steps >= 20:
                return abandon("短步前进后仍无法靠近调试台，可能被障碍物挡住")
            offset = label.point[0]-960
            if abs(offset) > 65:
                self._rotate(offset)
            else:
                self._key("w", .15)
                forward_steps += 1
            frame = observe()
        return abandon("靠近调试台达到本次尝试上限")

    def _exit_menu(self, frame, *, finish):
        if not finish:
            with self._operation(20):
                if frame.has("确认结束进程", "结算并重置进度", contains=True):
                    label = frame.find("取消", area=(400, 650, 950, 920))
                    if not label:
                        raise UnknowableError("尚未确认首领胜利，无法找到取消结算按钮")
                    self._click(frame, label.point)
                    frame = self._wait(lambda f: not f.has("确认结束进程", "结算并重置进度", contains=True), 8)
                if frame.page != "exit":
                    return frame
                self._key("esc")
                return self._wait(lambda f: f.page != "exit", 10)
        targets = ("结束并结算", "结束探索", "确认结算") if finish else ("继续挑战", "继续探索", "继续")
        def locate(current):
            if current.page != "exit":
                return None
            label = current.find(*targets, area=(100, 600, 1840, 1050))
            if label is None and finish:
                label = current.find("确认", "确定", area=(600, 600, 1600, 1050))
            return label.point if label else None
        return self._action(frame, locate, lambda f: f.page != "exit", "退出或继续探索未收到回执", seconds=20)

    def _restart(self):
        self._release()
        with self._operation(100):
            frame = self._observe()
            for _ in range(18):
                if frame.page == "defeat":
                    self._finish_defeat(frame)
                    return
                if frame.page == "home":
                    break
                retreat = frame.match("./assets/images/zh_CN/fight/retreat.png", threshold=.9)
                if frame.page == "result":
                    label = frame.find("返回主界面", area=(450, 880, 1500, 1050))
                elif frame.page in ("close", "unlock"):
                    label = frame.find("点击空白处关闭", "点击领取今日补给", "确认")
                elif frame.page == "path_switch":
                    label = frame.find("取消", "取消启用", area=(500, 660, 960, 880))
                elif frame.page == "scepter_replace":
                    label = frame.find("放弃", area=(560, 930, 930, 1030))
                elif frame.page == "fourth_entry":
                    label = frame.find("取消", area=(580, 690, 980, 810))
                elif frame.page in ("exit", "defeat") or frame.has("是否结束", "是否退出", "是否撤退", "确认撤退", "撤退后", "是否放弃", "确认放弃", contains=True):
                    # 弹窗正文也有“您确认结束进程吗”，只在按钮区域精确匹配。
                    label = (frame.find("确认", "确定", area=(600, 600, 1600, 1050))
                             or frame.find("结束并结算", "结束探索", "确认结算", area=(100, 600, 1840, 1050)))
                else:
                    label = None
                if label:
                    self._click(frame, label.point)
                elif retreat:
                    self._click(frame, retreat)
                else:
                    self._key("esc")
                self._sleep(1)
                frame = self._observe()
            else:
                raise self._terminal("无法安全结束当前对局并回到不可知域主界面")
        self._reset_match()
        self._enter()
