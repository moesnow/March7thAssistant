"""Manual task details run inside the existing exclusive routine process."""
from module.overview import plan
from module.task_catalog import BY_ID
from utils.runs import observe_step


def run_page(page_id, config, *, touch=False, retry_step=None):
    from tasks.base.task_steps import run_steps

    if retry_step is not None and retry_step not in plan.PAGE_RETRY_STEPS.get(page_id, ()):
        return False
    switches = BY_ID[page_id].switches
    enabled_before = frozenset(switch for switch in switches if config.get_value(switch, False))
    if page_id == "echo":
        switches += ("power_enable",)
    with config.standalone_switches(switches):
        if page_id == "reward":
            from tasks.daily.redemption import Redemption
            if touch:
                from tasks.touch.rewards import run as collect
            else:
                from tasks.reward import start as collect
            actions = {"redemption": Redemption.get, "reward": collect}
            if not touch:
                from tasks.reward.quest import Quest
                actions["reward_quest"] = Quest.settle
            steps = plan.select_steps(tuple(actions), config, actions, full_run=False, touch=touch, only=retry_step)
            return bool(steps) and run_steps(steps)
        if touch:
            from tasks.touch import rewards
            if page_id == "daily":
                return observe_step("daily", rewards.run_daily_training)()
            if page_id == "echo":
                return rewards.routine(only="echo")
            return False
        from tasks.daily.daily import Daily
        if page_id in ("echo", "activity"):
            return Daily.prepare_daily(ignore_refresh=True, only=page_id)
        if page_id == "daily":
            return observe_step("daily", Daily.run_standalone)()
        if page_id == "assets":
            from tasks.daily.synthesis import Synthesis
            from tasks.daily.ember_exchange import EmberExchange
            from tasks.power.power import Power
            actions = {"relic_cleanup": Power.run_weekly_relic_cleanup, "resin": Synthesis.self_molding_resin,
                       "ember": EmberExchange.start, "lc3": Synthesis.lc3star_superimpose}
            steps = plan.select_steps(tuple(actions), config, actions, only=retry_step)
            if retry_step is not None:
                if not steps:
                    return False
                # 已停用或还没刷新时，项目本身会直接返回，不能算作重试成功。
                state = plan.detail_state(retry_step, config)
                if state != "pending":
                    plan.report_unavailable_step(retry_step, state)
                    return False
            return run_steps(steps)
        if page_id == "challenge":
            import tasks.challenge as challenge
            from module.logger import log
            all_modes = (
                ("forgottenhall_enable", "forgottenhall", "混沌回忆", "memoryofchaos"),
                ("purefiction_enable", "purefiction", "虚构叙事", "purefiction"),
                ("apocalyptic_enable", "apocalyptic", "末日幻影", "apocalyptic"),
            )
            steps = [
                (label, observe_step(step_id, lambda m=mode: challenge.start(m)))
                for switch, step_id, label, mode in all_modes
                if switch in enabled_before
            ]
            if not steps:
                log.warning("逐光捡金未启用任何模式，请至少启用混沌回忆、虚构叙事或末日幻影中的一个模式")
                return False
            return run_steps(steps)
    return False
