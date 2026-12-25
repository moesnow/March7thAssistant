"""设置作用域和单个账号的内存视图。配置读热路径只查合并好的字典。"""

import copy
import hashlib
import hmac
import math
import secrets
import sys

from module.connection_values import configured_backend, resolve_effective_backend
from module.instance_limits import normalize_renamed_instance_value
from module.settings_registry import SETTINGS, Scope
from utils.registry.gameaccount import server_for_path
from .files import read_yaml, write_yaml

SCOPES = {key: item.key_scope(key) for item in SETTINGS for key in item.keys}
_EXTRA = {
    Scope.STATE: "weekly_relic_cleanup_timestamp already_used_codes",
    Scope.PLAN: (
        "calyx_golden_preference fuel_ticket_batch_enable daily_tasks "
        "divergent_team_type currencywars_remembrance_trailblazer_name full_run_order "
        "relic_bag_cleanup_smart_discard_enable weekly_relic_smart_discard_mode "
        "weekly_relic_smart_discard_match_rule weekly_relic_smart_discard_substat_rule "
        "relic_salvage_five_star_material "
        "build_target_all_box_enable build_target_all_box_target_level "
        "build_target_all_box_basic_level build_target_all_box_skill_level "
        "build_target_all_box_include_bonus_traces build_target_all_box_sync_power_plan "
        "build_target_all_box_meta_url build_target_all_box_meta_refresh_days "
        "build_target_all_box_mihoyo_api_enable "
        "cultivate_enable cultivate_level_enable cultivate_traces_enable "
        "cultivate_relic_smart_equip_enable cultivate_relic_enhance_enable "
        "cultivate_max_characters_per_run cultivate_relic_target_level "
        "cultivate_relic_min_good_substats cultivate_relic_max_enhances_per_run "
        "cultivate_relic_discard_on_bad_roll"
    ),
    Scope.SECRET: "telemetry_secret",
    Scope.GLOBAL: (
        "no_run_immediately ocr_slow_threshold window_y universe_requirements python_exe_path "
        "scheduled_chain_continue_on_failure setup_wizard_pending redemption_code window_maximized log_overlay_enable "
        "launcher_process_name autoplot_click_enable autoplot_battle_detect_enable pypi_mirror_urls locales "
        "scheduled_time scheduled_run_time autoplot_skip_enable genshin_starRail_fps_unlocker_allow "
        "overview_shortcuts loop_mode telemetry_id fight_requirements autoplot_remember_enable "
        "browser_debug_port browser_mirror_urls cloud_game_compatible_mode hotkey_toggle_autoplot_enable genshin_starRail_fps_unlocker_path "
        "scheduled_run_enable autoplot_phone_detect_enable window_x adb_service_jar autoplot_enable "
        "window_height auto_update browser_dump_cookies_enable log_retention_days autoplot_hero_chronicle_enable "
        "window_width window_sidebar_width evernight_unlocked evernight_theme_button_used scheduled_on_conflict game_title_name fight_path "
        "game_process_name universe_path unknowable_debug shared_state_claim"
    ),
}
for scope, names in _EXTRA.items():
    SCOPES.update(dict.fromkeys(names.split(), scope))
STATE_KEYS = frozenset(k for k, v in SCOPES.items() if v == Scope.STATE)


def supported(config, index, *, switching=True):
    return bool(
        sys.platform == "win32"
        and configured_backend(config) == "local"
        and index["enabled"]
        and index["accounts"]
    )


def _timestamp(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else 0


def merge_state(destination, source):
    """只合并完成证据，计数与自己的时间戳、读数与自己的采样时间一同移动。"""
    for key in STATE_KEYS:
        if key not in source:
            continue
        value = source[key]
        previous = destination.get(key)
        if key == "already_used_codes":
            destination[key] = list(dict.fromkeys((previous or []) + (value or [])))
        elif key.endswith("_timestamp") and _timestamp(value) > _timestamp(previous):
            destination[key] = value
            count = key.removesuffix("_timestamp") + "_count"
            if count in STATE_KEYS:
                destination[count] = source.get(count, 0)
        elif isinstance(value, dict) and _timestamp(value.get("timestamp")) > _timestamp(
            previous.get("timestamp") if isinstance(previous, dict) else None
        ):
            destination[key] = copy.deepcopy(value)


def bind_desktop(config, store):
    index = store.index()
    if not supported(config, index, switching=False):
        return
    config.bind_account(index["current"], store=store)


def _shared_backend(config):
    """返回主端实际生效的运行方式：排除桌面分身临时覆盖，保留显式后端与旧开关环境变量优先级。"""
    if hasattr(config, "shared_value"):
        return resolve_effective_backend(
            config.shared_value("control_backend"),
            config.shared_value("cloud_game_enable", False),
            include_desktop_twin=False,
        )
    return configured_backend(config)


def _apply_account_state(destination, source, *, defaults=None):
    """按最新所属状态同步，保留显式重置为 0 的结果。"""
    keys = STATE_KEYS if defaults is not None else (STATE_KEYS & set(source))
    for key in keys:
        value = source[key] if key in source else defaults.get(key)
        if key == "already_used_codes":
            if defaults is not None:
                destination[key] = copy.deepcopy(value or [])
            else:
                destination[key] = list(dict.fromkeys((destination.get(key) or []) + (value or [])))
            continue
        destination[key] = copy.deepcopy(value)
        if key.endswith("_timestamp") and _timestamp(value) == 0:
            count = key.removesuffix("_timestamp") + "_count"
            if count in STATE_KEYS and count not in source:
                destination[count] = 0


def _claim_digest(nonce, uid):
    return hashlib.sha256(f"{nonce}:{uid}".encode("utf-8")).hexdigest()[:32]


def make_shared_state_claim(uid, server):
    """生成不含明文 UID 的单账号共享进度归属令牌，写入共享配置与账号索引两端。"""
    if not uid or server not in ("cn", "global"):
        return None
    nonce = secrets.token_hex(8)
    return f"{nonce}:{server}:{_claim_digest(nonce, str(uid))}"


def parse_shared_state_claim(claim):
    if not isinstance(claim, str):
        return None
    parts = claim.split(":")
    if len(parts) != 3:
        return None
    nonce, server, digest = parts
    if not nonce or server not in ("cn", "global") or len(digest) != 32:
        return None
    return nonce, server, digest


def claim_matches(claim, uid, *, game_path=""):
    parsed = parse_shared_state_claim(claim)
    if parsed is None or uid is None:
        return False
    nonce, server, digest = parsed
    if not hmac.compare_digest(_claim_digest(nonce, str(uid)), digest):
        return False
    if game_path:
        path_server = server_for_path(game_path)
        if path_server is not None and path_server != server:
            return False
    return True


def verify_shared_state_claim(claim, game_path=""):
    """在单账号共享进度写入时核实当前登录身份，不符或无法确认时返回 False。"""
    if sys.platform != "win32" or parse_shared_state_claim(claim) is None:
        return False
    from . import runtime

    try:
        if runtime.current_login is runtime._DEFAULT_CURRENT_LOGIN:
            logged_uid = runtime.current_login(game_path, strict=True)
        else:
            try:
                logged_uid = runtime.current_login(game_path, strict=True)
            except TypeError:
                logged_uid = runtime.current_login(game_path)
    except Exception:
        return False
    if logged_uid is None:
        return False
    return claim_matches(claim, str(logged_uid), game_path=game_path)


def set_enabled(store, config, enabled, *, logged_uid=None):
    from .runtime import current_login

    config._load_config(save=False)
    if logged_uid is None and sys.platform == "win32" and configured_backend(config) == "local":
        logged_uid = current_login(config.shared_value("game_path"))
    config._account_store_ref = store
    migrate_shared = _shared_backend(config) == "local"

    def change(index):
        ids = [a["uid"] for a in index["accounts"]]
        if bool(enabled) == index["enabled"]:
            return
        if enabled and (
            not ids
            or sys.platform != "win32"
            or configured_backend(config) != "local"
        ):
            raise ValueError("多账号需要在 Windows 上使用「本地客户端」运行方式，并至少添加一个账号")
        confirmed_uid = str(logged_uid) if logged_uid is not None and str(logged_uid) in ids else None
        uid = confirmed_uid or (ids[0] if enabled else index["current"])
        initial_import_done = bool(
            index.get("initial_import_done")
            or index.get("inherited")
            or index.get("shared_state_owner") is not None
            or index.get("shared_state_claim") is not None
        )
        if uid and migrate_shared:
            path = store.path(uid, "state.yaml")
            state = read_yaml(path, repair=True, issue=store.issue, writing=True)
            if enabled:
                config_claim = config.shared_value("shared_state_claim")
                index_claim = index.get("shared_state_claim")
                if not initial_import_done:
                    merge_state(state, config.config)
                    write_yaml(path, state)
                    index["inherited"] = uid
                elif (
                    confirmed_uid is not None
                    and index.get("shared_state_owner") == confirmed_uid
                    and isinstance(config_claim, str)
                    and config_claim == index_claim
                    and claim_matches(config_claim, confirmed_uid, game_path=config.shared_value("game_path", ""))
                ):
                    _apply_account_state(state, config.config)
                    write_yaml(path, state)
                if config_claim is not None:
                    config._write_shared_values({"shared_state_claim": None})
                index["shared_state_owner"] = None
                index["shared_state_claim"] = None
            else:
                row = next((a for a in index["accounts"] if a["uid"] == uid), None)
                claim = make_shared_state_claim(confirmed_uid, row["server"]) if confirmed_uid and row else None
                merged = {k: copy.deepcopy(v) for k, v in config.config.items() if k in STATE_KEYS}
                defaults = getattr(config, "_account_defaults", None)
                _apply_account_state(merged, state, defaults=defaults)
                merged["shared_state_claim"] = claim
                config._write_shared_values(merged)
                index["shared_state_owner"] = confirmed_uid
                index["shared_state_claim"] = claim
        else:
            index["shared_state_owner"] = None
            index["shared_state_claim"] = None
        index.update(enabled=bool(enabled), current=uid, initial_import_done=True)

    result = store.edit_index(change)
    config.bind_account(result["current"] if result["enabled"] else None, store=store)
    return result


def own_game_path(row, state):
    own = row["game_path"]
    detected = state.get("detected_game_path")
    if isinstance(detected, dict) and detected.get("base") == own:
        return detected.get("path") or own
    return own


class AccountLayer:
    def __init__(self, store, row, runtime, defaults):
        self.store, self.row, self.runtime = store, row, runtime
        self.uid = row["uid"]
        self.defaults = {k: defaults.get(k) for k in STATE_KEYS}
        self.plan = store.read(self.uid, "plan.yaml")
        self.state = store.read(self.uid, "state.yaml")
        self.verify_identity = None
        self.login_prompt_seen = False
        self.select_client_at_launch = False
        self.switch_method = "snapshot"
        # 在游戏登录框里切换：None 不处理，"logout" 要登出换号，"keep" 只在出现登录框时选回本账号，"done" 已核对。
        self.login_switch = None
        self.previous_uid = None
        self.renewed = False
        self.values = {}

    def rebuild(self, shared):
        values = {k: self.state.get(k, v) for k, v in self.defaults.items()}
        if self.row["plan"] == "independent":
            for key, value in self.plan.items():
                if SCOPES.get(key) == Scope.PLAN:
                    base = normalize_renamed_instance_value(key, shared.get(key))
                    own = normalize_renamed_instance_value(key, value)
                    values[key] = (
                        {**base, **own} if isinstance(base, dict) and isinstance(own, dict) else own
                    )
        if self.row["refresh_hour"] is not None:
            values["refresh_hour"] = self.row["refresh_hour"]
        if self.runtime:
            own = own_game_path(self.row, self.state)
            if own:
                values["game_path"] = own
                if server_for_path(shared.get("game_path") or "") != self.row["server"]:
                    values["update_via_launcher"] = False
        self.values = values

    def guard_state(self):
        if self.runtime:
            if self.verify_identity is None:
                from .runtime import AccountError

                raise AccountError("account_mismatch", "尚未核对登录账号，无法写入完成状态")
            self.verify_identity()

    def split_write(self, values, shared):
        common, state, plan = {}, {}, {}
        for key, value in values.items():
            scope = SCOPES.get(key)
            if scope == Scope.STATE:
                state[key] = value
            elif self.runtime and key == "game_path":
                if server_for_path(value) != self.row["server"]:
                    raise ValueError("检测到的游戏路径与账号服务器不符")
                state["detected_game_path"] = {"base": self.row["game_path"], "path": value}
            elif scope == Scope.PLAN and self.row["plan"] == "independent":
                plan[key] = value
            else:
                common[key] = value
        if state:
            if STATE_KEYS.intersection(state):
                self.guard_state()
            self.state = self.store.modify(self.uid, "state.yaml", lambda data: data.update(state))
        if plan:

            def update(data):
                for key, value in plan.items():
                    base = normalize_renamed_instance_value(key, shared.get(key))
                    value = normalize_renamed_instance_value(key, value)
                    if isinstance(value, dict) and isinstance(base, dict):
                        effective = normalize_renamed_instance_value(key, self.values.get(key, base))
                        saved = dict(data[key]) if isinstance(data.get(key), dict) else {}
                        for name in set(effective) | set(value):
                            if name in value and name in effective and effective[name] == value[name]:
                                continue
                            if name in value and (name not in base or value[name] != base[name]):
                                saved[name] = value[name]
                            else:
                                saved.pop(name, None)
                        if saved:
                            data[key] = saved
                        else:
                            data.pop(key, None)
                        continue
                    if value == base:
                        data.pop(key, None)
                    else:
                        data[key] = value

            self.plan = self.store.modify(self.uid, "plan.yaml", update)
        self.rebuild(shared)
        return common

    def remaining(self, base):
        progress = self.state.get("power_progress")
        if (
            isinstance(progress, dict)
            and normalize_renamed_instance_value("power_plan", progress.get("base")) == base
            and isinstance(progress.get("remaining"), list)
        ):
            return normalize_renamed_instance_value("power_plan", copy.deepcopy(progress["remaining"]))
        return copy.deepcopy(base)
