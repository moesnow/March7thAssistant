"""Windows 前台默认凝滞虚影的每日实训补充，仅使用已开启的来源。"""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from math import ceil
from pathlib import Path
import sys
from time import monotonic, time
from uuid import uuid4

from module.automation.input_base import guard_input_dispatch
from module.config.platform import get_control_backend
from module.instance_limits import INSTANCE_LIMITS, STAGNANT_SHADOW
from module.logger import log
from module.overview.readings import SECONDS_PER_POWER
from module.screen import screen
from tasks.daily.training import needs_action
from tasks.power.policy import PowerError, batch_limit
from utils.pause import pause_ctl
from utils import runs

COST = INSTANCE_LIMITS[STAGNANT_SHADOW][0]
TARGET = 120
RECEIPT = "daily_power_refill"


def _progress():
    from tasks.reward.quest import Quest

    activity, cards, _ = Quest.scan(collect=False)
    if not needs_action(activity, cards):
        return None
    used = getattr(cards, "power_used", None)
    if type(used) is not int or not 0 <= used <= TARGET:
        log.info("没有确认到每日实训开拓力任务，只使用现有余额")
        return None
    return used


def _day(config, at=None):
    now = datetime.now() if at is None else datetime.fromtimestamp(at)
    return (now - timedelta(hours=config.refresh_hour)).date().isoformat()


class DailyRefill:
    """每轮绑定一个前台窗口、当前角色和游戏日，沿用运行记录处理未确认的消耗。"""

    def __init__(self, config, name, api, window, watch):
        from utils.registry.gameaccount import gamereg_uid

        self.config, self.name = config, name
        self.sources = (config.use_reserved_trailblaze_power, config.use_fuel)
        self.game_path = config.game_path
        self.api, self.window, self.watch = api, window, watch
        self.day = _day(config)
        self.paused_seconds = pause_ctl.paused_seconds
        self.session = runs._current_session
        self.uid = str(gamereg_uid(config.game_path))
        if (not self.session or not self.uid.isdecimal() or not Path(config.game_path).samefile(
                api.psutil.Process(window.pid).exe())):
            raise PowerError("未确认当前客户端或账号，跳过补充")
        account = self.session.record.get("account") or {}
        if not isinstance(account, dict) or (account.get("uid") and str(account["uid"]) != self.uid):
            raise PowerError("登录账号与本次任务不一致，跳过补充")
        self.role = sha256(self.uid.encode()).hexdigest()
        self.check()
        self.meter = None
        self.recovered = None
        self.minimum_used = 0
        self.pending = self.previous_order()

    def previous_order(self):
        self.credits = []
        orders = {}
        resolved = set()
        for row in (self.session.record, *runs.recent_runs(runs.KEEP_RUNS)):
            ticket = row.get(RECEIPT)
            if not ticket or ticket.get("role") != self.role:
                continue
            if ticket.get("day") == self.day:
                floor = ticket.get("minimum_used", ticket.get("used"))
                if type(floor) is int and 0 <= floor <= TARGET:
                    self.minimum_used = max(self.minimum_used, floor)
                if ticket.get("state") == "settled" and ticket.get("source"):
                    self.credits.append((ticket.get("used"), ticket.get("after")))
            if ticket.get("recovered"):
                prior = ticket["recovered"]
                resolved.add((prior.get("day", ticket["day"]), prior["id"]))
            # 只重置实训进度，跨日不能证明旧挑战已经结算或补给已经到账。
            for order in (ticket, ticket.get("unresolved_refill"), ticket.get("unresolved_challenge")):
                if not order or order.get("role") != self.role or order.get("state") != "pending":
                    continue
                if not order.get("id"):
                    raise PowerError("补充记录不完整，跳过本轮")
                key = (order.get("day"), order["id"])
                if key in orders and orders[key] != order:
                    raise PowerError("同一笔补充记录不一致，本轮不重复操作")
                orders[key] = order
        unresolved = [order for key, order in orders.items() if key not in resolved]
        if len(unresolved) > 1:
            raise PowerError("上次挑战或多笔补充尚未核实，本轮不重复操作")
        if unresolved and not unresolved[0].get("source"):
            # 将原单带入本轮，避免历史轮转后丢失。不能用今日的任务或余额倒推结算。
            self.pending = unresolved[0]
            self.record("waiting")
            raise PowerError("上次挑战尚未核实，本轮不重复操作")
        return unresolved[0] if unresolved else None

    def check(self):
        from utils.registry.gameaccount import gamereg_uid

        cfg = self.config
        pause_ctl.check_stop()
        if (pause_ctl.is_paused() or pause_ctl.paused_seconds != self.paused_seconds
                or getattr(cfg, "power_enable", True) is not True):
            raise PowerError("本轮开拓力任务已暂停或停用，丢弃暂停前的操作")
        self.watch.sync()
        if (self.watch.lost or not self.api.usable(self.window) or self.api.foreground() != self.window.hwnd
                or self.session is not runs._current_session or _day(cfg) != self.day
                or self.session.record.get("task") not in ("main", "routine")
                or cfg.game_path != self.game_path or get_control_backend(cfg) != "local"
                or cfg.local_control_mode != "foreground" or cfg.build_target_enable or cfg.power_plan
                or str(gamereg_uid(cfg.game_path)) != self.uid or (getattr(cfg, "bound_account", None) or self.uid) != self.uid
                or cfg.instance_type != STAGNANT_SHADOW or cfg.instance_names.get(STAGNANT_SHADOW) != self.name
                or self.sources != (cfg.use_reserved_trailblaze_power, cfg.use_fuel)
                or not all(type(enabled) is bool for enabled in self.sources)
                or cfg.daily_refill_only is not True or cfg.prefer_fuel_tickets):
            raise PowerError("游戏窗口、账号、日期或副本设置已变化，本轮停止补充")

    def record(self, state, **detail):
        self.check()
        value = dict(day=self.day, role=self.role, state=state, recovered=self.recovered,
                     minimum_used=self.minimum_used, **detail)
        if self.pending and self.recovered is None:
            key = "unresolved_refill" if self.pending.get("source") else "unresolved_challenge"
            value[key] = self.pending
        if state == "pending":
            value.update(at=time(), id=uuid4().hex)
        self.session.update_record(**{RECEIPT: value})
        saved = runs.load_run(self.session.run_id)
        if not saved or saved.get("run_id") != self.session.run_id or saved.get(RECEIPT) != value:
            raise PowerError("无法保存开拓力核对记录，本轮停止")
        self.check()

    def reconcile(self, power, used, balance):
        """只核上一份补充回执和现有库存，不使用到账余额倒推来源。"""
        from tasks.power.refill_amount import InventoryMismatch, verify_stock

        order = self.pending
        source = order["source"]
        before, count, stock = order.get("balance"), order.get("count"), order.get("stock")
        at = order.get("at")
        if type(at) not in (int, float) or not 0 < at <= time() or _day(self.config, at) != order.get("day"):
            raise PowerError("上次补充时间不明，本轮不重复操作")
        elapsed = time() - at
        if (source not in ("燃料", "后备开拓力")
                or not all(type(v) is int for v in (before, count, stock, order.get("used")))
                or not 0 <= before < COST or not 0 <= order["used"] < TARGET or count > stock
                or count != (1 if source == "燃料" else COST - before)):
            raise PowerError("上次补充记录无法核实，本轮不重复操作")
        expected = before + (60 if source == "燃料" else count)
        crossed = order["day"] != self.day
        if not expected <= balance <= expected + ceil(elapsed / SECONDS_PER_POWER):
            if crossed:
                return
            raise PowerError("上次补充与当前余额不符，本轮不重复操作")
        if not crossed and used not in (None, order["used"]):
            raise PowerError("上次补充与实训进度不符，本轮不重复操作")
        try:
            verify_stock(self, source, before, stock, count)
        except InventoryMismatch:
            if not crossed or (used, balance) != self.read(power):
                raise
            return
        if (used, balance) != self.read(power):
            raise PowerError("核对库存时余额或任务有变，保留原回执")
        self.recovered = dict(id=order["id"], day=order["day"], source=source, stock=stock - count, balance=balance)
        self.record("settled", source=source, used=used, after=balance)
        self.pending = None
        log.info("已核对上一笔补充的库存和到账余额，继续剩余挑战")

    def before_confirm(self, source, balance, count, stock, recheck, *, neighbors=None):
        if self.pending or type(self.meter) is not int or not self.minimum_used <= self.meter < TARGET:
            raise PowerError("实训或上一笔补充状态不明")
        previous = self.session.record.get(RECEIPT)
        try:
            self.record("pending", source=source, balance=balance, count=count, stock=stock,
                        used=self.meter, neighbors=neighbors)
            recheck()
        except BaseException:
            # 此处还在本线程的派发前回调里，尚未调用输入 API。
            if self.session.record.get(RECEIPT) is not previous:
                self.session.update_record(**{RECEIPT: previous})
            raise

    def read(self, power):
        values = []
        for _ in range(2):
            self.check()
            used = _progress()
            if used is not None and (type(used) is not int or not 0 <= used <= TARGET):
                raise PowerError("实训进度数值不正确")
            self.check()
            balance = power.get()
            if type(balance) is not int or balance < 0:
                raise PowerError("开拓力余额不明，跳过补充")
            values.append((used, balance))
        self.check()
        if values[0] != values[1]:
            raise PowerError("每日实训或开拓力读数不一致，停止补充")
        used, balance = values[-1]
        # 已结算的消耗不会在同一游戏日倒退。卡片滞后时仍可用自然余额，不能据此补充。
        if used is not None and used < self.minimum_used:
            return None, balance
        if used is not None and used < TARGET:
            # 已到账却没有本轮战斗结算时，另行消耗至少应反映在同日实训增量中。
            # 自然回复只会减小差额。每次重新核对，不锁定后续读数或新游戏日。
            for earlier, credited in self.credits:
                if (type(credited) is not int or not 0 <= credited
                        or type(earlier) is not int or not 0 <= earlier <= TARGET
                        or used - earlier < max(0, credited - balance)):
                    log.warning("已到账余额与实训进度不符，本轮只用现有开拓力")
                    return None, balance
        return used, balance

    def run(self, power, support):
        from tasks.power.instance import Instance

        # 开始时已有的余额仍按原副本计划执行。只有补充带来的额外场次受实训进度限制。
        used, balance = self.read(power)
        available_runs = balance // COST
        if self.pending:
            self.reconcile(power, used, balance)
            if self.pending:
                self.record("waiting")
                log.warning("跨日补充仍待核实，只使用当前已有的开拓力")
            else:
                available_runs = 0
        limit = min(batch_limit(self.config, STAGNANT_SHADOW), TARGET // COST)
        while available_runs or (not self.pending and used is not None and used < TARGET):
            if balance < COST:
                if not Instance.prepare_instance(STAGNANT_SHADOW, self.name):
                    raise PowerError("未确认默认副本已解锁，跳过补充")
                # 在返回地图后重新读任务和余额，以免转场期间已恢复到足够挑战。
                screen.change_to("main")
                if (used, balance) != self.read(power):
                    raise PowerError("副本核对期间进度或余额已变化，跳过补充")
                balance = self.refill(power, used, balance)
                if balance < COST:
                    log.info("没有足够的可用补给，跳过剩余实训挑战")
                    return
            left = available_runs or (TARGET - used + COST - 1) // COST
            count = min(balance // COST, left, limit)
            started = monotonic()
            self.record("pending", used=used, balance=balance, waves=count)
            done = power.process(STAGNANT_SHADOW, self.name, planned_attempts=count, support=support)
            if type(done) is not int or done != count:
                raise PowerError("实训挑战未确认结算，本轮不再补充")
            current, after = self.read(power)
            ticks = max(1, ceil((monotonic() - started) / SECONDS_PER_POWER))
            expected = min(TARGET, max(used or 0, self.minimum_used) + COST * done)
            if ((used is not None and current is not None and current > expected)
                    or not 0 <= after - (balance - COST * done) <= ticks):
                raise PowerError("挑战结算和实训进度不一致，本轮不再补充")
            self.minimum_used = max(expected, current or 0)
            pending_progress = used is not None and current != expected
            if pending_progress:
                current = None
            self.record("progress_pending" if pending_progress else "settled", used=current, waves=done)
            available_runs = max(0, available_runs - done)
            used, balance = current if used is not None else None, after

    def refill(self, power, used, balance):
        from tasks.power.refill_amount import withdraw

        if self.pending or type(used) is not int or not self.minimum_used <= used < TARGET or not 0 <= balance < COST:
            raise PowerError("当前无需补充开拓力")
        self.meter = used
        for source, enabled in (("后备开拓力", self.config.use_reserved_trailblaze_power),
                                ("燃料", self.config.use_fuel)):
            if not enabled or balance >= COST:
                continue
            self.check()
            amount = withdraw(self, power, source, balance)
            current, after = self.read(power)
            if not amount:
                if (current, after) != (used, balance):
                    raise PowerError("查看补给期间每日实训或余额已变化，本轮不再补充")
                continue
            expected = amount == COST - balance if source == "后备开拓力" else amount == 60
            if not expected or current != used or after not in (balance + amount, balance + amount + 1):
                raise PowerError("未核实补充后的开拓力和每日进度，停止补充")
            self.record("settled", source=source, amount=amount, before=balance, after=after, used=used)
            log.info(f"已核实{source}补充，开拓力由 {balance} 增至 {after}")
            balance = after
        return balance


def run_daily_shadow(config, power, name, support):
    if (sys.platform != "win32" or get_control_backend(config) != "local"
            or config.local_control_mode != "foreground" or config.prefer_fuel_tickets
            or not runs._current_session or runs._current_session.record.get("task") not in ("main", "routine")):
        log.info("每日实训补充仅支持 Windows 前台普通挑战，按已有开拓力执行")
        return power.process(STAGNANT_SHADOW, name, support=support)

    from module.automation.windows_input import WindowsInputApi

    api = WindowsInputApi()
    window = api.resolve(config.game_title_name, config.game_process_name)
    with closing(api.watch_foreground(window)) as watch:
        watch.arm()
        guard = DailyRefill(config, name, api, window, watch)
        with guard_input_dispatch(guard.check):
            guard.run(power, support)
