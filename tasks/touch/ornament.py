"""触屏位面饰品提取。"""
import time

from module.automation import auto
from module.automation.input_base import input_deadline_reached, limit_input_deadline
from module.config import cfg
from module.logger import log
from module.screen import screen
from tasks.base.list_drag import drag_list, drag_to_edge
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.power.instance import Instance
from tasks.power.policy import plan_paid_batch
from tasks.power.readout import read_immersifier_stock
from tasks.touch import power, support
from utils.pause import pause_ctl
from utils.wait import wait_until


INDEX_POWER = (1320 / 1920, 26 / 1080, 215 / 1920, 60 / 1080)
INDEX_IMMERSIFIERS = (1605 / 1920, 26 / 1080, 144 / 1920, 60 / 1080)
PRESETS = (448 / 1920, 61 / 1080, 166 / 1920, 49 / 1080)
TEAM_NAMES = (47 / 1920, 140 / 1080, 169 / 1920, 862 / 1080)
FIRST_TEAM = (60 / 1920, 147 / 1080, 624 / 1920, 36 / 1080)
TEAM_SLOTS = (510 / 1280, 488 / 720, 302 / 1280, 65 / 720)
ARENA_TITLE = (60 / 1920, 7 / 1080, 131 / 1920, 51 / 1080)
BOSS_NAME = (756 / 1920, 45 / 1080, 462 / 1920, 61 / 1080)


def _start_challenge():
    if not power._click_text("开始挑战", power.START_CHALLENGE):
        raise power.PowerError("无法开始饰品提取")
    if auto.find_element("仍有角色位空缺", "text", include=True, crop=power.DIALOG,
                         max_retries=4, retry_delay=0.3):
        if not power._click_text("确认", power.DIALOG_CONFIRM):
            raise power.PowerError("无法确认饰品提取的空位提示")
    if auto.find_element("当前不存在任何存档", "text", include=True, crop=power.DIALOG,
                         max_retries=3, retry_delay=0.35):
        if not power._click_text("确认", power.DIALOG_CONFIRM):
            raise power.PowerError("无法确认无存档直接挑战")
    if auto.find_element(("请配置出战队伍", "未上阵角色"), "text", include=True):
        return False
    _engage_boss()
    return True


def _arena_visible():
    return auto.find_element("差分宇宙", "text", crop=ARENA_TITLE)


def _engage_boss():
    def ready():
        power._check_popup()
        return _arena_visible() and auto.find_element("等级", "text", include=True, crop=BOSS_NAME)

    if not wait_until(ready, 45, 0.5):
        raise power.PowerError("未进入饰品提取首领场地")
    for _ in range(3):
        if not auto.drag_mouse((369 / 1920, 840 / 1080), (369 / 1920, 698 / 1080), 0.6, 0.45):
            raise power.PowerError("无法操作摇杆接近饰品提取首领")
        if not _arena_visible():
            return
        power._tap(1598, 821)
        time.sleep(2)
        if not _arena_visible():
            return
    raise power.PowerError("接近并攻击首领后仍未进入战斗")


def _check_team_input():
    pause_ctl.check_stop()
    if input_deadline_reached(time.monotonic()):
        raise power.PowerError("饰品提取选队超时")


def _select_team(name, *, first=False):
    team = 1 if first else Instance.get_target_team(power.ORNAMENT, name)
    team = str(team)
    if not team.isascii() or not team.isdecimal() or not 1 <= int(team) <= 19:
        raise power.PowerError(f"队伍编号 {team} 格式错误")
    label = f"队伍{int(team)}"
    selected = False
    with limit_input_deadline(time.monotonic() + 90):
        _check_team_input()
        power._tap(822, 775)
        if not power._click_text("预设编队", PRESETS):
            raise power.PowerError("未找到饰品提取的预设编队")
        time.sleep(0.5)
        try:
            if first:
                _check_team_input()
                at_top = drag_to_edge(auto, (544 / 1920, 366 / 1080), (544 / 1920, 815 / 1080),
                                      crop=TEAM_NAMES, max_drags=12, end_pause=0.2, settle=0.4)
                _check_team_input()
                if not at_top:
                    log.warning("未能确认饰品提取预设编队列表已到顶部，按已到顶继续选择第一队")
                selected = auto.click_element(FIRST_TEAM, "crop")
            else:
                for _ in range(9):
                    _check_team_input()
                    if power._click_text(label, TEAM_NAMES, retries=2):
                        selected = True
                        break
                    _check_team_input()
                    if not drag_list(auto, (544 / 1920, 815 / 1080), (544 / 1920, 366 / 1080),
                                     crop=TEAM_NAMES, end_pause=0.2, settle=0.4):
                        break
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            if first:
                raise
            _check_team_input()
            log.warning(f"饰品提取查找{label}失败：{error}，检查当前编队")
        if selected or first:
            time.sleep(0.45)
        _check_team_input()
        power._tap(1848, 55)
        screen.wait_for_screen_change("ornament", max_recursion=0)
        _check_team_input()
    if selected:
        log.info("已按固定位置点选饰品提取第一队" if first else f"已点选饰品提取的{label}")
    else:
        log.warning("饰品提取第一队点选回执缺失，继续核对当前编队" if first
                    else f"饰品提取未找到{label}，检查当前编队")
    return selected


def run_instance(name, planned, batch_limit, borrow_for_daily, on_settlement, balance=None):
    instance_screen, cost_per_wave, _ = power.INSTANCES[power.ORNAMENT]
    demand = (borrow_for_daily if isinstance(borrow_for_daily, power.SupportDemand)
              else power.SupportDemand(borrow_for_daily))

    def enter():
        power._reenter_instance(power.ORNAMENT, name)

    power._select_category(power.ORNAMENT)
    immersifiers = read_immersifier_stock(auto, INDEX_IMMERSIFIERS)
    available = power.read_power(INDEX_POWER)
    reselect_after_supplement = False
    if cfg.use_reserved_trailblaze_power or cfg.use_fuel:
        available = power._supplement(available, plus=(1510, 55), power_crop=INDEX_POWER)
        reselect_after_supplement = (
            not getattr(available, "recovered", True) or getattr(available, "failure", None) is not None
        )
        available = int(available)
    if not immersifiers and available < cost_per_wave:
        log.info("饰品提取资源不足，结束本副本项")
        if on_settlement is not None:
            on_settlement(0, available)
        screen.change_to("main", max_recursion=1)
        return
    if reselect_after_supplement:
        enter()
    else:
        power._enter_instance(power.ORNAMENT, name)
    remaining = planned
    previous = 0
    borrowed = False
    retries = 0
    cleaned = False
    while remaining is None or remaining > 0:
        requested = batch_limit if remaining is None else min(batch_limit, remaining)
        waves, cost, used_immersifiers = plan_paid_batch(requested, available, cost_per_wave, immersifiers=immersifiers)
        if not waves:
            log.info("饰品提取资源不足，结束本副本项")
            break
        repeated = previous == waves and (not demand.pending or borrowed)
        try:
            if repeated:
                if not power._click_text("再来一次", power.REPEAT):
                    power._check_popup()
                    raise power.PowerError("无法点击饰品提取再来一次")
            else:
                if previous:
                    power._exit_result(instance_screen)
                    previous = 0
                    enter()
                power._set_challenge_waves(waves, y=875)
                if cfg.instance_team_enable:
                    _select_team(name)
                if auto.find_element("./assets/images/share/universe/empty_character_slot.png", "image_count", 0.8,
                                     crop=TEAM_SLOTS, pixel_bgr=[233, 233, 233]) == 4:
                    log.info("饰品提取角色槽全空，尝试队伍 1")
                    _select_team(name, first=True)
                borrowed = demand.should_borrow(cfg) and support.borrow(ornament=True)
                if _start_challenge() is False:
                    log.info("饰品提取未配置出战队伍，尝试队伍 1")
                    _select_team(name, first=True)
                    borrowed = demand.should_borrow(cfg) and support.borrow(ornament=True)
                    if _start_challenge() is False:
                        raise power.PowerError("无法为饰品提取配置队伍 1")
            log.info(f"饰品提取 · {name}，挑战 {waves} 次，使用沉浸器 {used_immersifiers} 个和开拓力 {cost} 点")
            power._wait_battle(repeated=repeated, instance_screen=instance_screen)
        except power.BattleDefeat:
            if retries >= power.DEFEAT_RETRIES:
                raise
            retries += 1
            log.warning(f"已确认饰品提取战败，重试 {retries}/{power.DEFEAT_RETRIES}")
            enter()
            previous = 0
            continue
        except power.RelicBagFull:
            if cleaned or not power._clean_full_bag():
                raise
            cleaned = True
            enter()
            previous = 0
            continue

        demand.won(borrowed)
        available -= cost
        if cost and balance is not None:
            balance.append(available)
        immersifiers -= used_immersifiers
        yield waves
        log.info(f"饰品提取已结算 {waves} 次")
        if remaining is not None:
            remaining -= waves
        previous, retries = waves, 0
        if on_settlement is not None:
            on_settlement(waves, None)

    exit_screen = power._exit_result(instance_screen) if previous else None
    if exit_screen != "main":
        screen.change_to("main", max_recursion=1)
