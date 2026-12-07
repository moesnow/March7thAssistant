"""触屏 720p 生存索引副本。"""
from datetime import date
from contextvars import ContextVar
import time

import numpy as np
import cv2

from module.automation import auto
from module.automation.automation import _STALE_CLICK_SCREENSHOT_AGE, screenshot_retry_timeout
from module.automation.input_base import (
    input_deadline, input_deadline_reached, limit_input_deadline, observe_input_dispatch,
)
from module.config import cfg
from module.connection_values import build_target_supported
from module.overview.plan import echo_day_due
from module.overview.readings import save_reading
from module.game.adb_transport import AdbError
from module.localization import get_raw_instance_names, tr
from module.logger import log
from module.ocr import ocr
from module.screen import screen
from module.screen.screen import TOUCH_POPUPS
from tasks.base.list_drag import changed_ratio, drag_list
from tasks.base.task_steps import FATAL_GAME_ERRORS, GameRecoveryError
from tasks.power.instance import Instance, TeamPresetUnavailable
from tasks.power.battle import (
    battle_speed_visible, ensure_double_speed, classify_combat_button as classify_auto_button,
)
from tasks.power.policy import (
    remaining_plan,
    BATTLE_TIMEOUT, ENTRY_TIMEOUT, DEFEAT_RETRIES, CAVERN, CRIMSON_CALYX, ECHO, GOLDEN_CALYX,
    INSTANCE_LIMITS, ORNAMENT, STAGNANT_SHADOW, BattleDefeat, InstanceTeamUnavailable, PowerError, RelicBagFull,
    SupportDemand, batch_limit, normalize as _normalize, normalize_instance_name,
    parse_echo_rewards, parse_power, run_plan,
)
from tasks.power.readout import read_number
from tasks.power.supplement import SupplementedPower, supplement
from tasks.power.team import TEAM_ACTIONS, find_current_team_start, restore_main, select_preset, warn_team_switch
from utils.game_options import game_option_enabled
from utils.image_utils import ImageUtils
from utils.pause import pause_ctl
from utils.wait import wait_until


_INSTANCE_SCREENS = {
    GOLDEN_CALYX: "calyx", CRIMSON_CALYX: "calyx", STAGNANT_SHADOW: "stagnant_shadow",
    CAVERN: "cavern", ECHO: "echo", ORNAMENT: "ornament",
}
INSTANCES = {kind: (_INSTANCE_SCREENS[kind], *limits) for kind, limits in INSTANCE_LIMITS.items()}
IMAGES = "./assets/touch_720/images/power"
INDEX_CATEGORY = (177 / 1920, 255 / 1080, 449 / 1920, 680 / 1080)
INDEX_ROWS = (658 / 1920, 256 / 1080, 1095 / 1920, 679 / 1080)
INSTANCE_ENTRY_LABELS = frozenset(("进入", "追踪", "传送"))
INSTANCE_LIST_READY_TIMEOUT = 15
INSTANCE_SEARCH_TIMEOUT = 180
# 超过看门狗 10 秒停帧阈值，允许短暂卡顿恢复并触发一次虚拟屏焦点恢复与诊断取证。
SCREENSHOT_TIMEOUT = 15
EXIT_RESULT_TIMEOUT = 60
ECHO_REWARDS = (884 / 1920, 327 / 1080, 101 / 1920, 60 / 1080)
ECHO_PRACTICE_NOTICE = (410 / 1920, 493 / 1080, 1100 / 1920, 69 / 1080)
DIALOG_CONFIRM = (990 / 1920, 665 / 1080, 460 / 1920, 80 / 1080)
POWER_VALUE = (1555 / 1920, 32 / 1080, 143 / 1920, 45 / 1080)
INSTANCE_TITLE = (1204 / 1920, 105 / 1080, 645 / 1920, 68 / 1080)
ORNAMENT_TITLE = (755 / 1920, 111 / 1080, 576 / 1920, 59 / 1080)
WAVE_COUNT = (1455 / 1920, 810 / 1080, 175 / 1920, 50 / 1080)
CHALLENGE = (1392 / 1920, 950 / 1080, 461 / 1920, 76 / 1080)
START_CHALLENGE = (1410 / 1920, 946 / 1080, 420 / 1920, 80 / 1080)
MENU_TEAM = (1120 / 1920, 389 / 1080, 645 / 1920, 633 / 1080)
BATTLE_CONTROLS = (1665 / 1920, 30 / 1080, 210 / 1920, 63 / 1080)
ACTION_TYPES = frozenset(("单攻", "群攻", "扩散", "弹射", "强化", "辅助", "妨害", "回复", "治疗", "防御", "支援", "召唤"))
RESULT_TITLE = (754 / 1920, 109 / 1080, 411 / 1920, 253 / 1080)
REPEAT = (1180 / 1920, 911 / 1080, 290 / 1920, 74 / 1080)
EXIT = (414 / 1920, 906 / 1080, 1075 / 1920, 87 / 1080)
DIALOG = (259 / 1920, 226 / 1080, 1399 / 1920, 505 / 1080)
SUPPLEMENT_CANCEL = (474 / 1920, 740 / 1080, 450 / 1920, 79 / 1080)
TRANSIENT_FRAME_ERRORS = ("frame_clock_unavailable", "frame_timeout")
DEFEAT_TITLES = ("挑战失败", "战斗失败")
DEFEAT_CONTINUE = (480 / 1280, 635 / 720, 320 / 1280, 65 / 720)
IRON_TOMB_TUTORIAL_1 = (600 / 1280, 15 / 720, 450 / 1280, 210 / 720)
IRON_TOMB_TUTORIAL_2 = (640 / 1280, 300 / 720, 490 / 1280, 260 / 720)


def _read_number(crop, parse, error):
    return read_number(auto, crop, parse, error)


def read_power(crop=POWER_VALUE):
    value = _read_number(crop, parse_power, "未能确认当前开拓力")
    save_reading(cfg, "overview_power", value)
    return value


def _read_echo_rewards():
    return _read_number(ECHO_REWARDS, parse_echo_rewards, "未能确认历战余响的剩余奖励次数")


def _tap(x, y):
    if not auto.click_element((x / 1920, y / 1080, 0, 0), "crop"):
        raise PowerError("触屏点按失败")


def _click_text(text, crop, *, retries=8):
    return auto.click_element(text, "text", crop=crop, max_retries=retries, retry_delay=0.3)


def _select_category(instance_type):
    order = ("培养目标", ORNAMENT, GOLDEN_CALYX, CRIMSON_CALYX, STAGNANT_SHADOW, CAVERN, ECHO)
    target = order.index(instance_type)
    visible = ()
    drags = unchanged = dispatch_failures = 0
    recovered = adjusted = False

    def check_budget():
        pause_ctl.checkpoint()
        if input_deadline_reached(time.monotonic()):
            raise PowerError(f"生存索引选择{instance_type}超时")

    def unavailable(reason):
        labels = "、".join(visible) or "未识别到已知分类"
        return PowerError(f"{reason}，未能选择{instance_type}；最后可见分类：{labels}")

    with limit_input_deadline(time.monotonic() + 60):
        check_budget()
        screen.change_to("guide3", max_recursion=1)
        while True:
            check_budget()
            clicked = auto.click_element(instance_type, "text", crop=INDEX_CATEGORY,
                                         max_retries=2, retry_delay=0.3)
            if clicked:
                pause_ctl.checkpoint()
                time.sleep(min(0.5, max(0, input_deadline.get() - time.monotonic())))
                pause_ctl.checkpoint()
                return
            check_budget()
            status = getattr(auto, "last_click_status", None)
            if status == "deadline_reached":
                raise PowerError(f"生存索引选择{instance_type}超时")
            if status == "stale_screenshot":
                raise PowerError("生存索引分类识别画面持续过期，无法安全点击")
            if status == "dispatch_failed":
                dispatch_failures += 1
                log.warning(f"生存索引分类点按未送达，重试 {dispatch_failures}/3")
                if dispatch_failures >= 3:
                    raise PowerError("生存索引分类多次点按失败")
                time.sleep(min(0.3, max(0, input_deadline.get() - time.monotonic())))
                continue
            if status not in (None, "not_found"):
                raise PowerError("无法确认生存索引分类点按结果")

            readings = {_normalize(text) for _, (text, _) in (getattr(auto, "ocr_result", None) or ())}
            visible = tuple(label for label in order if _normalize(label) in readings)
            # 页面自检可能更新为整屏截图，保留点击识别时的左栏截图供位移比较。
            if auto.screenshot is None:
                raise unavailable("未取得生存索引分类画面")
            before = auto.screenshot.copy()
            if not screen.check_screen("guide3"):
                check_budget()
                if recovered:
                    raise unavailable("生存索引页面再次离开")
                screen.change_to("guide3", max_recursion=1)
                recovered = True
                unchanged = 0
                continue
            check_budget()
            if drags >= 5:
                raise unavailable("分类拖动已达 5 次上限")

            indexes = [order.index(label) for label in visible]
            if indexes:
                down = target > max(indexes) or (target >= min(indexes) and target >= sum(indexes) / len(indexes))
            else:
                down = instance_type in (STAGNANT_SHADOW, CAVERN, ECHO)
            top = (535 / 1920, 389 / 1080)
            bottom = (535 / 1920, 834 / 1080)
            if unchanged and not adjusted:
                # 漏收手势时只调整一次起点和行程，避免在相同位置反复空拖。
                top = (460 / 1920, 340 / 1080)
                bottom = (460 / 1920, 890 / 1080)
                adjusted = True
            start, end = (bottom, top) if down else (top, bottom)
            moved = drag_list(auto, start, end, crop=INDEX_CATEGORY, end_pause=0.2, settle=0.4)
            check_budget()
            if not moved:
                raise unavailable("生存索引分类拖动未完成或画面未稳定")
            drags += 1
            ratio = changed_ratio(before, auto.screenshot)
            log.debug(f"生存索引分类拖动 {drags}/5，changed_ratio={ratio:.4f}")
            unchanged = unchanged + 1 if ratio <= 0.01 else 0
            at_boundary = (ECHO in visible) if down else (order[0] in visible)
            if unchanged >= 2 and at_boundary:
                raise unavailable("分类列表已到边界且连续拖动无位移")


def find_instance_entry(lines, name, instance_type=None):
    """只选与副本名称（赤萼为地区）属于同一行的按钮。"""
    name = normalize_instance_name(name)
    names = []
    buttons = []
    for box, (text, _) in lines:
        x, y = np.mean(box, axis=0)
        if x < 330 and normalize_instance_name(text) == name:
            names.append(y)
        elif text in INSTANCE_ENTRY_LABELS and x > 560:
            buttons.append((y, box, text))
    # 历战余响的进入按钮在掉落物一行，其余副本和标题同一行。
    button_offset = 73 if instance_type == ECHO else 0
    for name_y in sorted(names):
        matches = [button for button in buttons if abs(button[0] - name_y - button_offset) <= 35]
        if len(matches) == 1:
            return matches[0][1:]
    return None


_instance_search_timing = ContextVar("instance_search_timing", default=None)


def _check_instance_search_deadline():
    pause_ctl.check_stop()
    now = time.monotonic()
    timing = _instance_search_timing.get()
    if timing is not None:
        timing["max_step_elapsed"] = max(timing["max_step_elapsed"], now - timing["last_check"])
        timing["last_check"] = now
    if input_deadline_reached(now):
        if timing is not None:
            log.warning(
                f"生存索引查找副本超时：已耗时 {now - timing['started_at']:.1f}s，"
                f"最长检查间隔 {timing['max_step_elapsed']:.1f}s"
            )
        else:
            log.warning(f"生存索引查找副本超时：已超出等待预算 {now - input_deadline.get():.1f}s")
        raise PowerError("生存索引查找副本超时")


def _find_instance_entry_in_list(instance_type, name):
    catalog = get_raw_instance_names()[instance_type]
    titles = tuple(title for title in dict.fromkeys(
        _normalize(title) for title in (catalog.values() if instance_type == CRIMSON_CALYX else catalog)
    ) if title not in ("无", "跳过"))
    edge_titles = tuple(normalize_instance_name(entry) for entry in catalog if entry != "无")

    def read_entry(*, refresh=False):
        if refresh:
            auto.take_screenshot(crop=INDEX_ROWS)
            _check_instance_search_deadline()
        auto.perform_ocr()
        _check_instance_search_deadline()
        return find_instance_entry(auto.ocr_result, name, instance_type)

    def check_list_screen():
        on_list = screen.check_screen("guide3")
        _check_instance_search_deadline()
        if on_list is False:
            raise PowerError("已离开生存索引界面，停止查找副本")

    def list_ready():
        auto.take_screenshot(crop=INDEX_ROWS)
        auto.perform_ocr()
        texts = {_normalize(text) for _, (text, _) in auto.ocr_result}
        return (
            bool(texts & INSTANCE_ENTRY_LABELS)
            and not any("角色培养" in text or "培养设置" in text or "隧洞遗器推荐" in text for text in texts)
            and any(title in text for text in texts for title in titles)
        )

    # 低帧率设备点完分类后可能还在显示培养目标，等右栏出现当前分类的副本再翻页。
    _check_instance_search_deadline()
    wait_time = min(INSTANCE_LIST_READY_TIMEOUT, input_deadline.get() - time.monotonic())
    ready = wait_until(list_ready, wait_time, 0.5)
    _check_instance_search_deadline()
    if not ready:
        raise PowerError(f"未能确认{instance_type}列表")

    if entry := find_instance_entry(auto.ocr_result, name, instance_type):
        return entry

    # 历战余响和饰品提取有固定横幅，缩短手势以保留相邻页面的重叠。
    upper_y = 490 if instance_type in (ECHO, ORNAMENT) else 405
    bottom = (1100 / 1920, 814 / 1080)
    top = (1100 / 1920, upper_y / 1080)
    recoveries = 0
    for start, end in ((bottom, top), (top, bottom)):
        unchanged = 0
        boundary_retried = False
        for _ in range(12):
            _check_instance_search_deadline()
            before = auto.screenshot.copy()
            # 第一次无位移后错开右栏空白带，避免再次落入同一失效热区。
            drag_start, drag_end = ((1030 / 1920, start[1]), (1030 / 1920, end[1])) if unchanged else (start, end)
            while True:
                stable = drag_list(auto, drag_start, drag_end, crop=INDEX_ROWS, end_pause=0.2, settle=0.4,
                                   duration=1.0 if unchanged >= 2 else 0.8)
                _check_instance_search_deadline()
                if entry := read_entry():
                    return entry
                if stable:
                    break
                check_list_screen()
                if recoveries >= 2:
                    reason = "：拖动输入未完成" if getattr(auto, "last_drag_status", None) == "drag_incomplete" else ""
                    raise PowerError(f"生存索引列表未稳定{reason}")
                recoveries += 1
                log.debug(f"生存索引拖动恢复 {recoveries}/2：status={getattr(auto, 'last_drag_status', None)}")
                remaining = input_deadline.get() - time.monotonic()
                time.sleep(min(0.3, max(0, remaining)))
                _check_instance_search_deadline()
                check_list_screen()
                if entry := read_entry(refresh=True):
                    return entry
                before = auto.screenshot.copy()

            # 手势可能漏收，连续两次无位移才结束本方向查找。
            unchanged = unchanged + 1 if changed_ratio(before, auto.screenshot) <= 0.01 else 0
            if unchanged >= 2:
                texts = {normalize_instance_name(text) for _, (text, _) in auto.ocr_result}
                edge_visible = any(title in text for title in (edge_titles[0], edge_titles[-1]) for text in texts)
                if len(edge_titles) > 4 and not edge_visible and not boundary_retried:
                    check_list_screen()
                    boundary_retried = True
                    if entry := read_entry(refresh=True):
                        return entry
                    continue
                break
    return None


def _click_instance_entry(instance_type, name):
    started_at = time.monotonic()
    token = _instance_search_timing.set({"started_at": started_at, "last_check": started_at, "max_step_elapsed": 0.0})
    try:
        with limit_input_deadline(started_at + INSTANCE_SEARCH_TIMEOUT):
            entry = _find_instance_entry_in_list(instance_type, name)
            _check_instance_search_deadline()
            if not entry:
                raise PowerError(f"生存索引未找到 {name} 的进入按钮")
            box, label = entry
            if label == "追踪":
                raise PowerError(f"指定副本未解锁：{name}")
            if not auto.click_element_with_pos(auto.calculate_text_position(box, False)):
                _check_instance_search_deadline()
                raise PowerError(f"无法点击 {name} 的进入按钮")
    finally:
        _instance_search_timing.reset(token)


def _instance_entry_clock():
    # 等待循环与 wait_until 共用时钟，也允许调用方单独替换本模块的时钟。
    import time as system_time
    from utils.wait import time as wait_time
    return wait_time if time is system_time else time


def _enter_instance(instance_type, name):
    _click_instance_entry(instance_type, name)
    instance_screen, _, _ = INSTANCES[instance_type]
    title = get_raw_instance_names()[instance_type][name] if instance_type == CRIMSON_CALYX else name
    crop = ORNAMENT_TITLE if instance_type == ORNAMENT else INSTANCE_TITLE

    clock = _instance_entry_clock()
    deadline = clock.monotonic() + ENTRY_TIMEOUT
    max_step_elapsed = 0.0
    frame_error_since = None
    confirms = 0
    next_confirm_at = 0.0
    with limit_input_deadline(deadline):
        deadline = input_deadline.get()
        while not input_deadline_reached(clock.monotonic()):
            step_started = clock.monotonic()
            try:
                pause_ctl.checkpoint()
                if input_deadline_reached(clock.monotonic()):
                    break
                with screenshot_retry_timeout(min(5.0, max(0.0, deadline - clock.monotonic()))):
                    # 与桌面版一致，直接用副本名称确认进入，避开左上标题的动态背景。
                    if auto.find_element(title, "text", include=True, crop=crop):
                        screen.current_screen = instance_screen
                        return
                    if not input_deadline_reached(clock.monotonic()):
                        dialog = auto.find_element(("是否传送", "是否切换", "不再弹出"), "text", include=True, crop=DIALOG)
                        now = clock.monotonic()
                        if (dialog and not input_deadline_reached(now) and confirms < 2
                                and now >= next_confirm_at):
                            pause_ctl.checkpoint()
                            if (not input_deadline_reached(clock.monotonic())
                                    and _fresh_result_frame("副本进入确认")):
                                confirms += 1
                                _click_text("确认", DIALOG_CONFIRM)
                                next_confirm_at = clock.monotonic() + 2.0
                frame_error_since = None
            except AdbError as error:
                if error.code not in TRANSIENT_FRAME_ERRORS:
                    raise
                if frame_error_since is None:
                    frame_error_since = step_started
                log.warning(f"暂时无法取得副本进入画面，等待恢复：{error}")
                if clock.monotonic() - frame_error_since >= 15:
                    raise
            finally:
                max_step_elapsed = max(max_step_elapsed, clock.monotonic() - step_started)
            clock.sleep(min(0.6, max(0.0, deadline - clock.monotonic())))

        # 超预算后只读取一次新帧，接纳已完成的转场，绝不再发送确认点击。
        pause_ctl.check_stop()
        terminal_started = clock.monotonic()
        try:
            with screenshot_retry_timeout(3.0):
                arrived = auto.find_element(title, "text", include=True, crop=crop)
            pause_ctl.check_stop()
            if arrived:
                log.info(f"副本进入等待预算已到期，终态复核确认已到达目标副本 {name}")
                screen.current_screen = instance_screen
                return
        except AdbError as error:
            if error.code not in TRANSIENT_FRAME_ERRORS:
                raise
            log.warning(f"副本进入终态复核未能取得新画面：{error}")
        finally:
            max_step_elapsed = max(max_step_elapsed, clock.monotonic() - terminal_started)
    message = f"未能进入指定副本 {name}"
    if max_step_elapsed >= 15:
        message += f"（等待期间曾停顿 {max_step_elapsed:.0f}s）"
    log.warning(message)
    raise PowerError(message)


def _reenter_instance(instance_type, name):
    _select_category(instance_type)
    _enter_instance(instance_type, name)


def _supplement(power, *, plus=(1720, 55), power_crop=POWER_VALUE):
    def locate_entry():
        x, y = plus
        return auto.find_element((x / 1920, y / 1080, 0, 0), "crop")

    status = {"recovered": False, "failure": None}
    try:
        power = supplement(auto, screen, cfg, power, locate_entry, lambda: read_power(power_crop),
                           return_screen="guide3", status=status)
    except FATAL_GAME_ERRORS:
        raise
    except Exception as error:
        status["failure"] = error
        log.warning(f"补充开拓力出现异常，将重新进入生存索引：{error}")
    return SupplementedPower(power, status)


def _select_team(instance_type, name):
    team = Instance.get_target_team(instance_type, name)
    reason = select_preset(auto, team)
    if not reason:
        button = auto.find_element("开始挑战", "text", crop=START_CHALLENGE, max_retries=4, retry_delay=0.35)
        if not button:
            reason = "未确认目标队伍可出战"
    if reason:
        _check_popup(fatal_disconnect=True)
        raise TeamPresetUnavailable(f"副本未能使用队伍 {str(team).zfill(2)}（{reason}）")
    log.info(f"已确认副本选中队伍 {str(team).zfill(2)}")
    return button


def _select_world_team(instance_type, name):
    team = Instance.get_target_team(instance_type, name)
    screen.change_to("menu")
    opened = _click_text("编队", MENU_TEAM, retries=3)
    if not opened and screen.check_screen("menu"):
        drag_list(auto, (1690 / 1920, 949 / 1080), (1690 / 1920, 510 / 1080),
                  crop=MENU_TEAM, settle=0.45)
        opened = _click_text("编队", MENU_TEAM, retries=3)
    if (opened
            and auto.find_element("快速编队", "text", crop=TEAM_ACTIONS, max_retries=7, retry_delay=0.35)):
        reason = select_preset(auto, team, activate=True)
        _check_popup(fatal_disconnect=True)
        if auto.find_element("快速编队", "text", crop=TEAM_ACTIONS, max_retries=3, retry_delay=0.3):
            _tap(1848, 55)
            wait_until(lambda: screen.check_screen("main") or screen.check_screen("menu"), 6, 0.35)
    else:
        _check_popup(fatal_disconnect=True)
        reason = "未确认进入队伍页"
    if reason:
        warn_team_switch(name, team, "主世界编队", reason)
    else:
        log.info(f"已确认主世界启用队伍 {str(team).zfill(2)}")
    restore_main(screen, name)
    return reason


def _leave_challenge_team(instance_screen):
    if auto.find_element(("快速编队", "开始挑战"), "text", crop=TEAM_ACTIONS):
        _tap(1848, 55)
        wait_until(lambda: screen.check_screen(instance_screen) or screen.check_screen("main"), 6, 0.35)


def _set_challenge_waves(waves, *, y=866, allow_no_selector=False):
    # 生存索引发起的新挑战默认选择一场。
    if waves == 1:
        return 1
    if allow_no_selector and not auto.find_element("挑战次数", "text", include=True, crop=WAVE_COUNT):
        return 1
    for _ in range(waves - 1):
        _tap(1821, y)
        time.sleep(0.22)
    return waves


def _confirm_echo_practice(*, required):
    if not auto.find_element("次数已耗尽", "text", include=True, crop=ECHO_PRACTICE_NOTICE,
                             max_retries=8, retry_delay=0.3):
        if required:
            raise PowerError("未确认历战余响的无奖励挑战提示")
        return
    if not _click_text("确认", DIALOG_CONFIRM):
        raise PowerError("无法确认历战余响的无奖励挑战")
    log.info("已确认本场历战余响无挑战奖励")


def _start_challenge(instance_type, name, waves, *, borrow_for_daily=False, practice=False,
                     world_team=False, team_failure=None):
    if not practice:
        waves = _set_challenge_waves(waves, allow_no_selector=instance_type == ECHO)
    if not _click_text("挑战", CHALLENGE):
        if team_failure:
            _check_popup(fatal_disconnect=True)
            raise InstanceTeamUnavailable(f"{name}：未确认副本挑战按钮，已跳过本项")
        raise PowerError("未找到副本的挑战按钮")
    if practice:
        _confirm_echo_practice(required=True)
    start_button = auto.find_element("开始挑战", "text", crop=START_CHALLENGE, max_retries=18, retry_delay=0.4)
    if not start_button and not (cfg.instance_team_enable and auto.find_element("快速编队", "text", crop=TEAM_ACTIONS)):
        _check_popup(fatal_disconnect=bool(team_failure))
        if team_failure:
            raise InstanceTeamUnavailable(f"{name}：未确认进入副本编队，已跳过本项")
        raise PowerError("未进入副本编队页")
    if cfg.instance_team_enable and not world_team and team_failure is None:
        start_button = _select_team(instance_type, name)
    borrowed = False
    if cfg.borrow_enable and (cfg.borrow_character_enable or borrow_for_daily):
        from tasks.touch import support

        borrowed = support.borrow()
        start_button = None
    if team_failure:
        _check_popup(fatal_disconnect=True)
        start_button = find_current_team_start(auto, START_CHALLENGE)
        if not start_button:
            raise InstanceTeamUnavailable(f"{name}：无法确认当前副本有可出战的队伍，已跳过本项")
        log.info(f"{name}：已确认当前副本编队可出战，继续挑战")
    else:
        time.sleep(0.6)
    started = (auto.click_element_with_pos(start_button) if start_button is not None
               else _click_text("开始挑战", START_CHALLENGE))
    if not started:
        raise PowerError("无法开始挑战")
    return waves, borrowed


def _check_popup(*, fatal_disconnect=False):
    auto.take_screenshot(crop=DIALOG)
    auto.perform_ocr()
    text = "".join(text for _, (text, _) in auto.ocr_result)
    if any(message in text for message in ("网络连接", "连接断开", "重新登录", "网络错误", "连接超时", "连接中断")):
        if fatal_disconnect:
            raise GameRecoveryError("副本开打前检测到游戏连接中断")
        raise PowerError("检测到游戏掉线，停止当前清体力")
    if "开拓力补充" in text:
        if _click_text("取消", SUPPLEMENT_CANCEL):
            raise PowerError("已取消非预期的开拓力补充弹窗")
        raise PowerError("检测到非预期的开拓力补充弹窗")
    if "持有数量已达上限" in text:
        raise RelicBagFull("遗器背包已满")
    if any(message in text for message in ("无法战斗状态", "长时间未操作", "是否切换")):
        raise PowerError("检测到阻止挑战的弹窗，请检查游戏画面")


def _heal_teams():
    log.info("锚点恢复功能暂时禁用")
    return

    screen.change_to("main", max_recursion=1)
    _tap(170, 173)
    time.sleep(0.8)
    if not auto.find_element(("导航", "星轨航图", "地图"), "text", include=True, max_retries=4, retry_delay=0.3):
        raise PowerError("未确认已进入地图")
    for name in ("SpaceAnchor1", "SpaceAnchor2"):
        frame, _, _ = auto.take_screenshot()
        pixels = cv2.cvtColor(np.asarray(frame), cv2.COLOR_RGB2BGR)
        template = ImageUtils.read_image(f"./assets/images/share/power/space_anchor/{name}.png", cv2.IMREAD_UNCHANGED)
        if template is None:
            continue
        template = cv2.resize(template, None, fx=2 / 3, fy=2 / 3, interpolation=cv2.INTER_AREA)
        if template.shape[2] == 4:
            mask, template = template[:, :, 3], template[:, :, :3].copy()
        else:
            mask = None
        score, (x, y) = ImageUtils.scale_and_match_template(pixels, template, mask=mask)
        matched = score is not None and (score <= 3000000 if mask is not None else score >= 0.88)
        if matched:
            height, width = template.shape[:2]
            _tap((x + width / 2) * 1.5, (y + height / 2) * 1.5)
            if _click_text("传送", (0.70, 0.80, 0.28, 0.20), retries=4):
                screen.wait_for_screen_change("main", max_recursion=0)
                return
    # 地图已打开但找不到锚点时，从地图的关闭按钮返回。
    if auto.find_element(("导航", "星轨航图"), "text", include=True):
        _tap(1848, 55)
    raise PowerError("当前地图未找到可传送的恢复锚点")


def _clean_full_bag():
    if not getattr(cfg, "relic_bag_cleanup_enable", False):
        _click_text("取消", (0.25, 0.60, 0.24, 0.23), retries=3)
        return False
    if not _click_text("确认", DIALOG_CONFIRM):
        return False
    header = (0.025, 0.01, 0.30, 0.10)
    if not auto.find_element("遗器分解", "text", crop=header, max_retries=8, retry_delay=0.3):
        return False
    if not _click_text("筛选", (0.01, 0.84, 0.55, 0.16)):
        return False
    if not _click_text("4星及以下", (0.05, 0.13, 0.9, 0.73)):
        return False
    if not _click_text("确认", (0.51, 0.63, 0.48, 0.37)):
        return False
    if not auto.find_element("遗器分解", "text", crop=header, max_retries=8, retry_delay=0.3):
        return False
    if not _click_text("分解", (0.73, 0.85, 0.25, 0.15)):
        return False
    if not auto.find_element(("确认分解", "是否分解", "以下遗器"), "text", include=True, crop=DIALOG):
        return False
    if auto.find_element(("五星", "5星", "5 星", "高稀有度"), "text", include=True, crop=DIALOG):
        return False
    if not _click_text("确认", (0.51, 0.63, 0.32, 0.24)):
        return False
    if not auto.find_element("获得物品", "text", max_retries=8, retry_delay=0.3):
        return False
    _tap(960, 854)
    if auto.find_element("遗器分解", "text", crop=header, max_retries=6, retry_delay=0.3):
        _tap(1848, 55)
    if auto.find_element("遗器", "text", crop=header, max_retries=6, retry_delay=0.3):
        _tap(1848, 55)
    screen.change_to("main", max_recursion=1)
    return True


def _check_screen_on_frame(target):
    try:
        return screen.check_screen(target, take_screenshot=False)
    except TypeError:
        # 兼容只接受界面名的旧调用方替身。
        return screen.check_screen(target)


def _fresh_result_frame(label):
    age = getattr(auto, "screenshot_age", None)
    if isinstance(age, (int, float)) and age >= _STALE_CLICK_SCREENSHOT_AGE:
        log.warning(f"{label}画面已过期（{age:.2f}s >= {_STALE_CLICK_SCREENSHOT_AGE:.0f}s），等待新画面重新识别")
        return False
    return True


def _exit_result(instance_screen):
    """胜利进度已入账；退出、迟到的奖励展示和回执共用一个总预算。"""
    attempts = {name: 0 for name in ("result", *TOUCH_POPUPS)}
    retry_after = dict.fromkeys(attempts, 0.0)
    last_state = None
    saw_stale_exit = False
    frame_error_since = None
    with limit_input_deadline(time.monotonic() + EXIT_RESULT_TIMEOUT):
        deadline = input_deadline.get()
        while True:
            pause_ctl.check_stop()
            if input_deadline_reached(time.monotonic()):
                break
            frame_started = time.monotonic()
            try:
                with screenshot_retry_timeout(min(5.0, max(0.0, deadline - time.monotonic()))):
                    auto.take_screenshot()
                    frame_error_since = None
                    target = next((target for target in (instance_screen, "guide3", "main")
                                   if _check_screen_on_frame(target)), None)
                    popup = None
                    if target:
                        frame_error_since = None
                        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
                        pause_ctl.check_stop()
                        # 历战余响会先闪回副本页，再延迟弹出掉落的光锥。
                        if instance_screen != "echo" or input_deadline_reached(time.monotonic()):
                            screen.current_screen = target
                            return target
                        auto.take_screenshot()
                        if not _check_screen_on_frame("lightcone_reward"):
                            screen.current_screen = target
                            return target
                        popup = "lightcone_reward"

                    if popup is None:
                        popup = next((name for name in ("lightcone_reward", "item_reward")
                                      if _check_screen_on_frame(name)), None)
                    if popup:
                        last_state = popup
                        config = TOUCH_POPUPS[popup]
                        state, point = popup, config["point"]
                        max_attempts, cooldown = config["max_attempts"], config["cooldown"]
                        if attempts[state] >= max_attempts or time.monotonic() < retry_after[state]:
                            point = None
                    else:
                        state, max_attempts, cooldown = "result", 3, 5
                        point = None
                        if attempts[state] < max_attempts and time.monotonic() >= retry_after[state]:
                            point = auto.find_element("退出关卡", "text", crop=EXIT, max_retries=1)

                    pause_ctl.checkpoint()
                    if input_deadline_reached(time.monotonic()):
                        break
                    if point:
                        label = "退出关卡" if state == "result" else f"关闭{TOUCH_POPUPS[state]['label']}"
                        if not _fresh_result_frame(label):
                            saw_stale_exit |= state == "result"
                        else:
                            last_state = state
                            sent = False

                            def dispatched(sent_at):
                                nonlocal sent
                                if not sent:
                                    sent = True
                                    attempts[state] += 1
                                    retry_after[state] = sent_at + cooldown

                            delivered = None
                            try:
                                with observe_input_dispatch(dispatched):
                                    if getattr(getattr(auto, "input_handler", None), "reports_dispatch", False) is not True:
                                        dispatched(time.monotonic())
                                    delivered = (auto.click_element_with_pos(point) if state == "result"
                                                 else auto.click_element(point, "crop", take_screenshot=False))
                            finally:
                                log.info(f"{label} {attempts[state]}/{max_attempts}：坐标={point}，点按回执={delivered}")
            except AdbError as error:
                if error.code not in TRANSIENT_FRAME_ERRORS:
                    raise
                if frame_error_since is None:
                    frame_error_since = frame_started
                log.warning(f"暂时无法取得战后退出画面，等待恢复：{error}")
                if time.monotonic() - frame_error_since >= 15:
                    raise
            except FATAL_GAME_ERRORS:
                raise
            except Exception as error:
                log.warning(f"战后退出暂未确认，等待新画面：{error}")
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    if last_state == "lightcone_reward":
        raise PowerError("胜利已结算，光锥展示页未能关闭，退出待核对")
    if saw_stale_exit and not attempts["result"]:
        raise PowerError("胜利已结算，退出画面持续过期未能点击，退出待核对")
    raise PowerError("胜利已结算，退出关卡后未回到副本、生存索引或主界面，退出待核对")


def _defeat_title():
    point = auto.find_element(DEFEAT_TITLES, "text", crop=RESULT_TITLE)
    if point:
        # 教学正文也可能被裁成独立的“战斗失败”；英文装饰字不影响真实标题。
        lines = getattr(auto, "ocr_result", []) or []
        if any(text not in DEFEAT_TITLES and sum("\u4e00" <= char <= "\u9fff" for char in text) >= 2
               for _, (text, _) in lines):
            return None
    return point


def _exit_defeat(instance_screen, *, iron_tomb_tutorial=False):
    """战败页可能先显示点击继续，退出后保留战败结果交给上层处理。"""
    deadline = time.monotonic() + 30
    attempts = 0
    next_attempt = 0.0
    with limit_input_deadline(deadline):
        deadline = input_deadline.get()
        while not input_deadline_reached(time.monotonic()):
            pause_ctl.check_stop()
            try:
                with screenshot_retry_timeout(min(5.0, max(0.0, deadline - time.monotonic()))):
                    auto.take_screenshot()
                    for target in ("main", instance_screen, "guide3"):
                        if _check_screen_on_frame(target):
                            if target != "main":
                                screen.change_to("main", max_recursion=0)
                            return True
                    if _battle_active(iron_tomb_tutorial=iron_tomb_tutorial):
                        log.info("新画面仍在战斗或教学中，取消战败退出并继续观察")
                        return False
                    if attempts < 3 and time.monotonic() >= next_attempt:
                        point = auto.find_element("退出关卡", "text", crop=EXIT)
                        if not point:
                            point = auto.find_element("点击空白区域继续", "text", crop=DEFEAT_CONTINUE)
                        if not point:
                            point = _defeat_title()
                        pause_ctl.checkpoint()
                        if input_deadline_reached(time.monotonic()):
                            break
                        if point and _fresh_result_frame("战败退出"):
                            sent = False

                            def dispatched(sent_at):
                                nonlocal attempts, next_attempt, sent
                                if not sent:
                                    sent = True
                                    attempts += 1
                                    next_attempt = sent_at + 5

                            delivered = None
                            try:
                                with observe_input_dispatch(dispatched):
                                    if getattr(getattr(auto, "input_handler", None), "reports_dispatch", False) is not True:
                                        dispatched(time.monotonic())
                                    delivered = auto.click_element_with_pos(point)
                            finally:
                                log.info(f"战败退出 {attempts}/3：坐标={point}，点按回执={delivered}")
            except FATAL_GAME_ERRORS as error:
                if not isinstance(error, AdbError) or error.code not in TRANSIENT_FRAME_ERRORS:
                    raise
                log.warning(f"暂时无法确认战败退出画面，等待恢复：{error}")
            except Exception as error:
                log.warning(f"暂时无法确认战败退出画面，等待恢复：{error}")
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    raise PowerError("已确认战败，未能返回可操作界面")


def _manual_turn_snapshot():
    """同一帧内确认手动指令，并保留行动条和敌方血条用于核对进度。"""
    frame, _, _ = auto.take_screenshot()
    commands = frame.crop((1000, 485, 1250, 660))
    lines = ocr.recognize_multi_lines(np.asarray(commands)) or []
    basic = skill = False
    for box, (text, score) in lines:
        if text.strip() not in ACTION_TYPES or score < 0.85:
            continue
        x, y = np.mean(box, axis=0)
        basic |= 10 <= x <= 125 and 125 <= y <= 175
        skill |= 130 <= x <= 250 and 25 <= y <= 115
    if basic and skill:
        return _battle_progress(frame)
    return None


def _battle_progress(frame):
    # 头像和血条底色会闪光，只比较白色行动值及血条实心部分。
    queue = np.asarray(frame.crop((98, 130, 120, 440)), dtype=np.int16)
    white = (queue.min(axis=-1) > 220) & (np.ptp(queue, axis=-1) < 20)
    values = np.concatenate([white[y:y + 16].ravel() for y in range(0, 295, 49)])
    health = np.asarray(frame.crop((430, 62, 843, 69)), dtype=np.int16)
    red, green, blue = np.moveaxis(health, -1, 0)
    filled = ((red >= 150) & (red - green >= 50) & (red - blue >= 50)).mean(axis=0) >= 0.5
    # 百分比数字覆盖了血条中段，不能当成血量变化。
    filled[150:245] = False
    return values, filled


def _same_turn(before, after):
    return (np.mean(before[0] != after[0]) <= 0.004
            and np.count_nonzero(before[1] != after[1]) <= 3)


def _turn_progress_snapshot():
    frame, _, _ = auto.take_screenshot(crop=(0, 0, 850 / 1280, 500 / 720))
    return _battle_progress(frame)


def _iron_tomb_tutorial_step():
    frame, _, _ = auto.take_screenshot()
    for step, crop in ((1, IRON_TOMB_TUTORIAL_1), (2, IRON_TOMB_TUTORIAL_2)):
        x, y, width, height = (round(value * size) for value, size in zip(crop, frame.size * 2))
        lines = ocr.recognize_multi_lines(np.asarray(frame.crop((x, y, x + width, y + height)))) or []
        pause_ctl.checkpoint()
        if input_deadline_reached(time.monotonic()):
            return None
        text = "".join("".join(text.split()) for _, (text, _) in lines)
        if step == 1:
            matched = (("生命上限" in text and any(word in text for word in
                        ("战技点", "达到上限", "降低我方", "可回复", "战斗失败")))
                       or ("达到上限时" in text and "战斗失败" in text))
        else:
            matched = ("群星永燃" in text
                       or ("施放终结技" in text and any(word in text for word in ("充能", "大量伤害", "大幅降低")))
                       or ("敌方单体" in text and "大幅降低" in text))
        if matched:
            return step
    return None


def _battle_hud():
    if auto.find_element(f"{IMAGES}/pause.png", "image", 0.86, crop=BATTLE_CONTROLS):
        # 裁剪范围内原生 720p 图标的相对位置。
        pixels = np.asarray(auto.screenshot.convert("RGB"))[2:38, 3:73]
        return True, classify_auto_button(pixels)
    try:
        speed_visible = battle_speed_visible(auto)
    except FATAL_GAME_ERRORS:
        raise
    except Exception as error:
        log.debug(f"暂时无法识别战斗倍速控件：{error}")
        speed_visible = False
    if speed_visible:
        # 暂停图标也会被背景影响；倍速控件可以独立确认战斗 HUD。
        auto.take_screenshot(crop=BATTLE_CONTROLS)
        pixels = np.asarray(auto.screenshot.convert("RGB"))[2:38, 3:73]
        return True, classify_auto_button(pixels)
    return False, None


def _battle_active(*, iron_tomb_tutorial=False):
    if auto.find_element(f"{IMAGES}/victory.png", "image", 0.88, crop=RESULT_TITLE):
        return True
    if iron_tomb_tutorial and _iron_tomb_tutorial_step():
        return True
    return _battle_hud()[0]


def _observe_battle(*, allow_team, check_popups, iron_tomb_tutorial=False):
    if auto.find_element(f"{IMAGES}/victory.png", "image", 0.88, crop=RESULT_TITLE):
        return "victory", None
    if iron_tomb_tutorial and check_popups:
        if step := _iron_tomb_tutorial_step():
            return "tutorial", step
    visible, status = _battle_hud()
    if visible:
        return "battle", status
    if allow_team and auto.find_element("开始挑战", "text", crop=START_CHALLENGE):
        return "team", None
    if check_popups:
        if _defeat_title():
            return "defeat", None
        _check_popup()
    return None, None


def _handle_iron_tomb_tutorial(step, battle_deadline, budget):
    """分别确认两条教学的出现和消失，间隔期间只观察，不点击。"""
    phase, second_until = step, None
    with limit_input_deadline(min(battle_deadline, time.monotonic() + 25.0)):
        deadline = input_deadline.get()
        while True:
            pause_ctl.checkpoint()
            if input_deadline_reached(time.monotonic()):
                break
            try:
                with screenshot_retry_timeout(min(3.0, max(0.0, deadline - time.monotonic()))):
                    state, current = _observe_battle(allow_team=False, check_popups=True, iron_tomb_tutorial=True)
                    pause_ctl.checkpoint()
                    if input_deadline_reached(time.monotonic()):
                        break
                    if state in ("victory", "defeat"):
                        return state, current
                    if state == "tutorial":
                        phase = max(phase, current)
                        if current == 2:
                            second_until = None
                        if current in (1, 2) and time.monotonic() >= budget["retry_after"]:
                            if budget["attempts"] >= 6:
                                raise PowerError("反造物主战斗教学多次点按后仍未关闭，已停止本场挑战")
                            if _fresh_result_frame("反造物主战斗教学"):
                                sent = False

                                def dispatched(sent_at):
                                    nonlocal sent
                                    if not sent:
                                        sent = True
                                        budget["attempts"] += 1
                                        budget["retry_after"] = sent_at + 1.5

                                with observe_input_dispatch(dispatched):
                                    if getattr(getattr(auto, "input_handler", None), "reports_dispatch", False) is not True:
                                        dispatched(time.monotonic())
                                    delivered = auto.click_element((0.5, 0.5, 0, 0), "crop", take_screenshot=False)
                                log.info(f"关闭反造物主第 {current} 条教学 {budget['attempts']}/6：点按回执={delivered}")
                    elif phase == 2:
                        return state, current
                    else:
                        if second_until is None:
                            second_until = min(deadline, time.monotonic() + 3.5)
                        if time.monotonic() >= second_until:
                            return state, current
            except AdbError as error:
                if error.code not in TRANSIENT_FRAME_ERRORS:
                    raise
                log.warning(f"暂时无法确认反造物主战斗教学，等待新画面：{error}")
            except (PowerError, *FATAL_GAME_ERRORS):
                raise
            except Exception as error:
                log.warning(f"反造物主战斗教学暂未确认，等待恢复：{error}")
            time.sleep(min(0.3, max(0.0, deadline - time.monotonic())))
    raise PowerError("反造物主战斗教学处理超时，已停止本场挑战")


def _wait_battle(*, repeated=False, instance_screen="calyx", verify_team=False, iron_tomb_tutorial=False):
    deadline = time.monotonic() + ENTRY_TIMEOUT
    detect_auto = game_option_enabled(cfg, "auto_battle_detect_enable")
    speed_confirmed = False
    speed_clicks = 0
    next_speed_check = 0.0
    left_result = not repeated
    saw_battle = False
    confirmed_auto = False
    auto_clicks = 0
    off_frames = 0
    manual_frames = 0
    manual_reference = None
    manual_since = 0.0
    team_retries = 0
    next_team_click = time.monotonic() + 3
    next_auto_click = 0.0
    next_manual_check = time.monotonic() + 3
    next_popup_check = 0.0
    frame_error_since = None
    tutorial_budget = {"attempts": 0, "retry_after": 0.0}

    def auto_sent(sent_at):
        nonlocal auto_clicks, next_auto_click, next_manual_check
        auto_clicks += 1
        # 投递成功并不等于按钮已切换。给动画和迟到的回执留出时间。
        next_auto_click = sent_at + 5
        next_manual_check = next_auto_click

    def speed_sent(sent_at):
        nonlocal speed_clicks, next_speed_check
        speed_clicks += 1
        next_speed_check = sent_at + 8
        log.info("已点按触屏二倍速按钮")

    while time.monotonic() < deadline:
        pause_ctl.checkpoint()
        check_popups = time.monotonic() >= next_popup_check
        manual_off = False
        try:
            with limit_input_deadline(deadline), screenshot_retry_timeout(min(3, max(0, deadline - time.monotonic()))):
                options = {"iron_tomb_tutorial": True} if iron_tomb_tutorial and tutorial_budget["attempts"] < 6 else {}
                state, status = _observe_battle(allow_team=not saw_battle and instance_screen != "ornament",
                                                check_popups=check_popups, **options)
                if manual_reference is not None and state in (None, "battle") and status is not True:
                    # 两次 OCR 之间也核对进度，避免连续行动恰好在采样时回到相似画面。
                    if not _same_turn(manual_reference, _turn_progress_snapshot()):
                        manual_reference = None
                        manual_frames = 0
                if (detect_auto and state in (None, "battle") and status is not True
                        and (status is None or confirmed_auto or auto_clicks) and time.monotonic() >= next_manual_check):
                    try:
                        manual = _manual_turn_snapshot()
                    except FATAL_GAME_ERRORS:
                        raise
                    except Exception as error:
                        log.debug(f"暂时无法核对手动战斗指令：{error}")
                        manual = None
                    now = time.monotonic()
                    if manual is not None:
                        if manual_reference is None or not _same_turn(manual_reference, manual):
                            manual_reference = manual
                            manual_since = now
                            manual_frames = 0
                        manual_frames += 1
                        state = "battle"
                        manual_off = manual_frames >= 3 and now - manual_since >= 6
                    else:
                        manual_reference = None
                        manual_frames = 0
                    next_manual_check = now + 3
                elif status is True or state not in (None, "battle"):
                    manual_reference = None
                    manual_frames = 0
        except AdbError as error:
            if error.code not in TRANSIENT_FRAME_ERRORS:
                raise
            now = time.monotonic()
            if frame_error_since is None:
                frame_error_since = now
                log.warning(f"暂时无法取得可用的 ADB 战斗画面，等待恢复：{error}")
            if now - frame_error_since >= 15:
                raise
            off_frames = 0
            manual_frames = 0
            manual_reference = None
            time.sleep(0.45)
            continue
        frame_error_since = None
        pause_ctl.check_stop()
        if time.monotonic() >= deadline:
            break
        if check_popups:
            next_popup_check = time.monotonic() + 3

        if state == "tutorial":
            if not saw_battle:
                deadline = time.monotonic() + BATTLE_TIMEOUT
            saw_battle, left_result = True, True
            off_frames = manual_frames = 0
            manual_reference = None
            state, status = _handle_iron_tomb_tutorial(status, deadline, tutorial_budget)
            next_popup_check = 0.0
        if state == "victory" and left_result:
            if detect_auto and not confirmed_auto:
                log.warning("战斗已结算，未截到确认自动战斗开启的画面")
            return
        if state in ("battle", "team"):
            left_result = True
        if state == "defeat":
            options = {"iron_tomb_tutorial": True} if iron_tomb_tutorial else {}
            if _exit_defeat(instance_screen, **options) is not False:
                raise BattleDefeat("副本挑战失败，已退出关卡")
            next_popup_check = 0.0
            continue
        if state == "battle":
            if not saw_battle:
                saw_battle = True
                deadline = time.monotonic() + BATTLE_TIMEOUT
            if detect_auto and not speed_confirmed and speed_clicks < 3 and time.monotonic() >= next_speed_check:
                try:
                    with (observe_input_dispatch(speed_sent, deadline=deadline),
                          screenshot_retry_timeout(min(3, max(0, deadline - time.monotonic())))):
                        speed_confirmed = ensure_double_speed(auto, touch=True)
                    if speed_confirmed:
                        log.info("已确认触屏二倍速开启")
                except AdbError as error:
                    if error.code not in TRANSIENT_FRAME_ERRORS:
                        raise
                    log.warning("暂时无法检测战斗倍速，继续等待本场结算")
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as error:
                    log.warning(f"暂时无法检测战斗倍速，继续等待本场结算：{error}")
                next_speed_check = max(next_speed_check, time.monotonic() + 3)
                if speed_clicks == 3 and not speed_confirmed:
                    log.warning("二倍速点按已达 3 次上限，按当前速度继续战斗")
            if detect_auto:
                off_frames = off_frames + 1 if status is False else 0
                if status is True:
                    if not confirmed_auto:
                        log.info("已确认触屏自动战斗开启")
                    confirmed_auto = True
                elif ((off_frames >= 2 and not confirmed_auto and not auto_clicks) or manual_off) and time.monotonic() >= next_auto_click:
                    if auto_clicks >= 3:
                        raise PowerError("多次点按后仍确认自动战斗未开启，已中断本场挑战")
                    confirmed_auto = False
                    off_frames = 0
                    manual_frames = 0
                    manual_reference = None
                    try:
                        with (observe_input_dispatch(auto_sent, deadline=deadline),
                              screenshot_retry_timeout(min(3, max(0, deadline - time.monotonic())))):
                            _tap(1721, 60)
                        log.info("已点按触屏自动战斗按钮" if not manual_off else "检测到等待手动操作，尝试补开自动战斗")
                    except AdbError as error:
                        if error.code not in TRANSIENT_FRAME_ERRORS:
                            raise
                        log.warning(f"自动战斗点按回执待核对：{error}")
                    except PowerError as error:
                        log.warning(f"自动战斗点按待重试：{error}")
                    next_auto_click = max(next_auto_click, time.monotonic() + 3)
                    next_manual_check = max(next_manual_check, next_auto_click)
        else:
            off_frames = 0
            if state == "team" and time.monotonic() >= next_team_click:
                if team_retries >= 2:
                    raise PowerError("多次点按开始挑战后仍停在编队页")
                with limit_input_deadline(deadline):
                    if verify_team:
                        _check_popup(fatal_disconnect=True)
                        button = find_current_team_start(auto, START_CHALLENGE)
                        if not button or input_deadline_reached(time.monotonic()):
                            next_team_click = time.monotonic() + 3
                            continue
                        clicked = auto.click_element_with_pos(button)
                    else:
                        clicked = _click_text("开始挑战", START_CHALLENGE)
                    if not clicked:
                        raise PowerError("编队页开始挑战按钮无法点击")
                    log.info("确认仍在编队页，点按开始挑战")
                    team_retries += 1
                next_team_click = time.monotonic() + 3
        time.sleep(0.45)
    if repeated and not left_result:
        raise PowerError("等待进入新战斗超时，未确认再来一次的结算")
    raise PowerError("等待战斗结算超时" if saw_battle else "等待进入战斗超时")


def _run_instance(instance_type, name, planned, *, borrow_for_daily=False, on_settlement=None):
    """逐批挑战。结束时记下剩余的开拓力，总览从这个数估算恢复。"""
    balance = []
    try:
        yield from _run_batches(instance_type, name, planned, balance, borrow_for_daily=borrow_for_daily,
                                on_settlement=on_settlement)
    finally:
        if balance:
            save_reading(cfg, "overview_power", balance[-1])


def _run_batches(instance_type, name, planned, balance, *, borrow_for_daily=False, on_settlement=None):
    instance_screen, cost, _ = INSTANCES[instance_type]
    limit = batch_limit(cfg, instance_type)
    demand = borrow_for_daily if isinstance(borrow_for_daily, SupportDemand) else SupportDemand(borrow_for_daily)

    if instance_type == ORNAMENT:
        from tasks.touch import ornament

        yield from ornament.run_instance(name, planned, limit, demand, on_settlement, balance)
        return

    _select_category(instance_type)
    is_echo = instance_type == ECHO
    quota = _read_echo_rewards() if is_echo else None
    if quota == 0:
        cfg.save_timestamp("echo_of_war_timestamp")
        if planned is None:
            screen.change_to("main", max_recursion=1)
            return
    power = 0
    reselect_after_supplement = False
    if quota != 0:
        power = read_power()
        power = _supplement(power)
        reselect_after_supplement = (
            not getattr(power, "recovered", True) or getattr(power, "failure", None) is not None
        )
        power = int(power)
        if power < cost:
            log.info("开拓力不足，结束本副本项")
            screen.change_to("main", max_recursion=1)
            if on_settlement is not None:
                on_settlement(0, power)
            return
    team_failure = None
    world_team = False
    if getattr(cfg, "tp_before_instance", False):
        if cfg.instance_team_enable:
            team_failure = _select_world_team(instance_type, name)
            world_team = team_failure is None
        _heal_teams()
        _select_category(instance_type)
        reselect_after_supplement = False

    def enter(*, reselect=False):
        try:
            if reselect:
                _reenter_instance(instance_type, name)
            else:
                _enter_instance(instance_type, name)
        except PowerError as error:
            if team_failure:
                _check_popup(fatal_disconnect=True)
                restore_main(screen, name)
                raise InstanceTeamUnavailable(f"{name}：未确认进入原定副本，已跳过本项（{error}）") from error
            raise

    enter(reselect=reselect_after_supplement)
    remaining = planned
    previous = 0
    borrowed = False
    retries = 0
    cleaned = False
    completed = 0
    while remaining is None or remaining > 0:
        from utils.runs import DETAIL_TEXT, publish_detail
        practice = quota == 0
        total = planned or completed + (min(quota, power // cost) if is_echo else power // cost)
        if total > completed:
            publish_detail(DETAIL_TEXT["instance"], name=name, index=completed + 1, total=total)
        waves = limit if remaining is None else min(remaining, limit)
        if practice:
            waves = 1
        else:
            waves = min(waves, power // cost)
            if is_echo:
                waves = min(waves, quota)
        if not waves:
            break
        repeated = False
        try:
            if previous == waves and (not demand.pending or borrowed):
                if not _click_text("再来一次", REPEAT):
                    _check_popup()
                    raise PowerError("无法点击再来一次")
                if practice:
                    _confirm_echo_practice(required=True)
                repeated = True
            if not repeated:
                if previous:
                    _exit_result(instance_screen)
                    enter(reselect=True)
                waves, borrowed = _start_challenge(
                    instance_type, name, waves, borrow_for_daily=demand.pending, practice=practice,
                    world_team=world_team, team_failure=team_failure,
                )
            options = ({"iron_tomb_tutorial": True}
                       if instance_type == ECHO and _normalize(name) == _normalize("铁骸的锈冢") else {})
            _wait_battle(repeated=repeated, instance_screen=instance_screen, verify_team=bool(team_failure), **options)
        except TeamPresetUnavailable as error:
            log.info(f"{name}：{error}，改用主世界切队")
            restore_main(screen, name, leave_team=lambda: _leave_challenge_team(instance_screen))
            team_failure = _select_world_team(instance_type, name)
            world_team = team_failure is None
            previous = 0
            enter(reselect=True)
            continue
        except InstanceTeamUnavailable:
            restore_main(screen, name, leave_team=lambda: _leave_challenge_team(instance_screen))
            raise
        except BattleDefeat:
            if retries >= DEFEAT_RETRIES:
                raise
            retries += 1
            log.warning(f"已确认战败，重试 {retries}/{DEFEAT_RETRIES}")
            previous = 0
            enter(reselect=True)
            continue
        except RelicBagFull:
            if cleaned or not _clean_full_bag():
                raise
            cleaned = True
            previous = 0
            enter(reselect=True)
            continue

        demand.won(borrowed)
        completed += waves
        yield waves
        log.info(f"已结算 {waves} 次")
        previous, retries = waves, 0
        if remaining is not None:
            remaining -= waves
        if not practice:
            power -= waves * cost
            balance.append(power)
        if on_settlement is not None:
            on_settlement(waves, None)
        if is_echo and not practice:
            quota -= waves
            if quota == 0:
                cfg.save_timestamp("echo_of_war_timestamp")
            _exit_result(instance_screen)
            previous = 0
            if quota == 0 and planned is None:
                break
            if remaining != 0 and (quota == 0 or power >= cost):
                enter(reselect=True)

    exit_screen = _exit_result(instance_screen) if previous else None
    if exit_screen != "main":
        screen.change_to("main", max_recursion=3)


def run_weekly_echo(*, borrow_for_daily=False):
    if not echo_day_due(cfg, date.today()):
        log.info(f"历战余响设为周{cfg.echo_of_war_start_day_of_week}开始，跳过本次")
        return True
    name = cfg.instance_names.get(ECHO)
    if build_target_supported(cfg, touch=True) and getattr(cfg, "build_target_enable", False):
        from tasks.daily.buildtarget import BuildTarget

        try:
            if target := BuildTarget.get_target_echo_instance():
                name = target[1]
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            log.warning(f"获取培养目标副本失败，使用配置的副本：{error}")
    if name == "无":
        return True
    with screenshot_retry_timeout(SCREENSHOT_TIMEOUT):
        try:
            if name not in get_raw_instance_names()[ECHO]:
                raise PowerError("未配置有效的历战余响副本名称")
            for _ in _run_instance(ECHO, name, None, borrow_for_daily=borrow_for_daily):
                pass
        except PowerError as error:
            log.error(f"触屏历战余响：{error}")
            return False
    return True


def _run(borrow_for_daily, on_settlement=None):
    demand = borrow_for_daily if isinstance(borrow_for_daily, SupportDemand) else SupportDemand(borrow_for_daily)

    def run_instance(instance_type, name, planned):
        return _run_instance(instance_type, name, planned, borrow_for_daily=demand, on_settlement=on_settlement)

    plan = remaining_plan(cfg)
    if plan:
        complete = run_plan(cfg, plan, run_instance)
        if not complete or not getattr(cfg, "power_plan_continue", True):
            return True

    instance_type = cfg.instance_type
    name = cfg.instance_names.get(instance_type)
    if build_target_supported(cfg, touch=True) and getattr(cfg, "build_target_enable", False):
        from tasks.daily.buildtarget import BuildTarget

        try:
            if target := BuildTarget.get_target_instance():
                instance_type, name = target
                log.info(f"使用培养目标副本：{instance_type} · {name}")
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            log.warning(f"获取培养目标副本失败，使用配置的副本：{error}")
    if not isinstance(instance_type, str) or instance_type not in INSTANCES:
        raise PowerError(f"触屏清体力暂不支持 {instance_type}")
    if name == "无":
        log.info(f"{instance_type}未开启")
        return True
    if name not in get_raw_instance_names()[instance_type]:
        raise PowerError(f"未配置有效的{instance_type}副本名称")
    for _ in run_instance(instance_type, name, None):
        pass
    return True


def run(*, borrow_for_daily=False, on_summary=None):
    total = 0
    remaining = None

    def record_settlement(completed, power):
        nonlocal total, remaining
        total += completed
        remaining = power

    log.hr("开始触屏清体力", 0)
    with screenshot_retry_timeout(SCREENSHOT_TIMEOUT):
        try:
            succeeded = _run(borrow_for_daily, record_settlement if on_summary is not None else None)
        except PowerError as error:
            log.error(f"触屏清体力：{error}")
            return False
    if succeeded and on_summary is not None:
        if remaining is not None:
            on_summary(tr("已完成 {count} 次挑战，剩余开拓力 {power}/300").format(count=total, power=remaining))
        elif total:
            on_summary(tr("已完成 {count} 次挑战").format(count=total))
    return succeeded


def run_standalone(*, on_summary=None):
    from tasks.touch import daily

    return run(borrow_for_daily=daily.support_demand(), on_summary=on_summary)
