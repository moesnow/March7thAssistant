"""进游戏时或手动触发时，自动扫描游戏内「编队」页面的全部预设编队名称与 1~4 号位成员。"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import re
import time
from typing import Mapping, Sequence

from module.automation import auto
from module.config import cfg
from module.config.platform import get_ui_profile
from module.localization import get_raw_character_names
from module.logger import log
from module.screen import screen
from tasks.base.list_drag import drag_list
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.challenge.presets import (
    _NAME_DOT_RE,
    build_synced_config_updates,
    has_duplicate_preset_members,
    normalize_preset_ocr_text,
    validate_preset_library_detail,
)
from tasks.power.team import (
    MAX_TEAM_DRAGS,
    PATHS,
    TEAM_ACTIONS,
    TEAM_NUMBER,
    TEAM_TABS,
    _choose_tab,
    _read_tabs,
    restore_main,
)
from utils.pause import pause_ctl


# 1920x1080 编队页（configure_team）识别区域
TEAM_NAME_TOP_LEFT = (95 / 1920, 20 / 1080, 395 / 1920, 100 / 1080)
TEAM_NAME_BOTTOM_LEFT = (55 / 1920, 935 / 1080, 620 / 1920, 100 / 1080)
ROSTER_SCAN = (60 / 1920, 660 / 1080, 1800 / 1920, 260 / 1080)
SLOT_BOUNDARIES_X = (540.0, 960.0, 1380.0)

SCAN_TIMEOUT_SECONDS = 60.0
TAB_SETTLE_SECONDS = 0.25

_LEVEL_RE = re.compile(r"^(?:等级\s*\d+|lv\.?\s*\d+|\d{1,3})$", re.IGNORECASE)

IGNORED_TEAM_NAME_LABELS = frozenset({
    "编队", "队伍", "编队总览", "快速编队", "启用队伍", "已启用",
    "清空编队", "编队推荐", "配队", "配队方案", "角色详情", "队伍详情",
    "属性", "详情", "预设编队", "命途", "当前队伍", "当前编队",
    "支援", "道具", "消耗品", "食物", "角色", "排序", "筛选",
    "队伍配置", "切换队伍", "解散队伍", "阵容推荐", "推荐配队",
})

IGNORED_ROSTER_TOKENS = frozenset({
    "支援", "试用", "当前出战", "点击添加", "点击上阵", "添加角色",
    "上阵", "空位", "出战", "队伍", "编队", "等级", "lv", "点击更换",
})

TRAILBLAZER_PATHS = {
    "存护": ("StellePreservation", "CaelumPreservation"),
    "毁灭": ("StelleDestruction", "CaelumDestruction"),
    "同谐": ("StelleImaginary", "CaelumImaginary"),
    "记忆": ("StelleRemembrance", "CaelumRemembrance"),
    "欢愉": ("StelleElation", "CaelumElation"),
}


def _clean_text(text: str) -> str:
    return normalize_preset_ocr_text(text)


def _extract_ocr_lines(ocr_result, origin: tuple[float, float]) -> list[tuple[str, float, float]]:
    lines: list[tuple[str, float, float]] = []
    ox, oy = origin
    for box, (text, _score) in ocr_result or []:
        if not box:
            continue
        cx = sum(point[0] for point in box) / len(box) + ox
        cy = sum(point[1] for point in box) / len(box) + oy
        cleaned = str(text or "").strip()
        if cleaned:
            lines.append((cleaned, cx, cy))
    lines.sort(key=lambda item: (item[2], item[1]))
    return lines


def _match_path_token(text: str) -> str | None:
    compact = re.sub(r"[\s:：]", "", text)
    if compact in PATHS:
        return compact
    trimmed = re.sub(r"^[^\u4e00-\u9fff]+|[^\u4e00-\u9fff]+$", "", compact)
    if trimmed in PATHS:
        return trimmed
    # 命途图标偶尔会被 OCR 误读为开头 1 个字
    if len(trimmed) == 3 and trimmed[1:] in PATHS:
        return trimmed[1:]
    return None


def _extract_team_name_from_ocr(ocr_result, origin: tuple[float, float]) -> str | None:
    for raw, _cx, _cy in _extract_ocr_lines(ocr_result, origin):
        cleaned = _clean_text(raw)
        if not cleaned:
            continue
        compact = re.sub(r"\s+", "", cleaned)
        if compact in IGNORED_TEAM_NAME_LABELS:
            continue
        if _LEVEL_RE.fullmatch(compact):
            continue
        if re.fullmatch(TEAM_NUMBER, compact):
            continue
        return cleaned
    return None


def extract_team_name(
    top_left_ocr,
    bottom_left_ocr,
    *,
    top_left_origin: tuple[float, float] = (95.0, 20.0),
    bottom_left_origin: tuple[float, float] = (55.0, 935.0),
) -> str | None:
    """从编队页左上角与左下角 OCR 结果提取已确认的编队名称；两处均未读到时返回 None。"""
    for ocr_result, origin in (
        (top_left_ocr, top_left_origin),
        (bottom_left_ocr, bottom_left_origin),
    ):
        found = _extract_team_name_from_ocr(ocr_result, origin)
        if found:
            return found
    return None


def parse_team_name(
    top_left_ocr,
    bottom_left_ocr,
    tab_number: int,
    *,
    top_left_origin: tuple[float, float] = (95.0, 20.0),
    bottom_left_origin: tuple[float, float] = (55.0, 935.0),
) -> str:
    """从编队页左上角与左下角 OCR 结果提取当前预设编队名称，识别不到时回退为「队伍N」。"""
    found = extract_team_name(
        top_left_ocr,
        bottom_left_ocr,
        top_left_origin=top_left_origin,
        bottom_left_origin=bottom_left_origin,
    )
    return found if found else f"队伍{int(tab_number)}"


def _configured_trailblazer_info(config) -> tuple[str, bool]:
    """读取用户已配置的自定义开拓者名称，并结合已有配队判断偏好的开拓者性别。"""
    raw_name = config.get_value("currencywars_remembrance_trailblazer_name", "")
    tb_name = raw_name.strip() if isinstance(raw_name, str) else ""

    caelum_count = 0
    stelle_count = 0
    existing = config.get_value("challenge_preset_teams", [])
    if isinstance(existing, (list, tuple)):
        for entry in existing:
            if not isinstance(entry, Mapping):
                continue
            for slot in entry.get("members", ()) or ():
                if isinstance(slot, (list, tuple)) and len(slot) == 2 and isinstance(slot[0], str):
                    if slot[0].startswith("Caelum"):
                        caelum_count += 1
                    elif slot[0].startswith("Stelle"):
                        stelle_count += 1
    for prefix in ("forgottenhall", "purefiction", "apocalyptic"):
        for index in (1, 2, 3):
            team = config.get_value(f"{prefix}_team{index}", [])
            if not isinstance(team, (list, tuple)):
                continue
            for slot in team:
                if isinstance(slot, (list, tuple)) and len(slot) == 2 and isinstance(slot[0], str):
                    if slot[0].startswith("Caelum"):
                        caelum_count += 1
                    elif slot[0].startswith("Stelle"):
                        stelle_count += 1
    return tb_name, caelum_count > stelle_count


def resolve_character_identifier(
    raw_name: str,
    path: str | None,
    character_names: Mapping[str, str],
    *,
    trailblazer_name: str = "",
    prefer_caelum: bool = False,
) -> str:
    """将 OCR 读到的中文角色名映射为配置中的规范角色 ID；未收录新角色保留原名。"""
    cleaned = _clean_text(raw_name)
    if not cleaned:
        return ""

    # 去除括号内皮肤或备注前的核心名称，同时保留精确匹配能力
    reverse_exact: dict[str, str] = {}
    reverse_nodot: dict[str, str] = {}
    for char_id, display in character_names.items():
        norm_display = _NAME_DOT_RE.sub("·", str(display).strip())
        reverse_exact.setdefault(norm_display, char_id)
        reverse_nodot.setdefault(norm_display.replace("·", ""), char_id)

    # 三月七双命途区分
    if cleaned in ("三月七", "三月七（冰）", "三月七（虚数）", "三月七·巡猎", "三月七·存护"):
        if path == "巡猎" or "虚数" in cleaned or "巡猎" in cleaned:
            return "March7thImaginary"
        return "March7th"

    # 开拓者标准名 + 命途区分
    if cleaned in ("星", "穹", "开拓者") and path in TRAILBLAZER_PATHS:
        stelle_id, caelum_id = TRAILBLAZER_PATHS[path]
        if cleaned == "穹" or (cleaned == "开拓者" and prefer_caelum):
            return caelum_id
        return stelle_id

    if cleaned in reverse_exact:
        return reverse_exact[cleaned]
    no_dot = cleaned.replace("·", "")
    if no_dot in reverse_nodot:
        return reverse_nodot[no_dot]

    # 玩家自定义开拓者名称（如 currencywars_remembrance_trailblazer_name）+ 命途映射
    cleaned_tb = _clean_text(trailblazer_name)
    if (
        cleaned_tb
        and path in TRAILBLAZER_PATHS
        and (cleaned == cleaned_tb or no_dot == cleaned_tb.replace("·", ""))
    ):
        stelle_id, caelum_id = TRAILBLAZER_PATHS[path]
        return caelum_id if prefer_caelum else stelle_id

    # 对长度 >= 4 的角色名仅允许等长形近字容错（如“布洛妮亚”->“布洛妮娅”），
    # 避免跨长度误吞 2～3 字角色名（如自定义昵称“流萤厨”或未收录新角色“大佩拉”）。
    if len(no_dot) >= 4:
        candidates = [name for name in reverse_nodot if len(name) == len(no_dot)]
        matches = difflib.get_close_matches(no_dot, candidates, n=1, cutoff=0.75)
        if matches:
            return reverse_nodot[matches[0]]

    # 图标被误读成前缀 1 个非汉字字符时再试一次精确匹配（不剥离中文首字，避免误吞如“大佩拉”“小停云”）
    if len(cleaned) >= 3 and not ("\u4e00" <= cleaned[0] <= "\u9fff"):
        tail = cleaned[1:]
        if tail in reverse_exact:
            return reverse_exact[tail]
        if tail.replace("·", "") in reverse_nodot:
            return reverse_nodot[tail.replace("·", "")]

    return cleaned


def _slot_index_for_x(x: float) -> int:
    for idx, boundary in enumerate(SLOT_BOUNDARIES_X):
        if x < boundary:
            return idx
    return 3


def parse_roster_members(
    roster_ocr,
    *,
    roster_origin: tuple[float, float] = (60.0, 660.0),
    character_names: Mapping[str, str] | None = None,
    trailblazer_name: str = "",
    prefer_caelum: bool = False,
) -> list[str]:
    """将编队页中部 4 个角色槽的 OCR 结果解析为 ``[1号位, 2号位, 3号位, 4号位]``。"""
    names_map = get_raw_character_names() if character_names is None else character_names
    buckets: list[list[tuple[str, float, float]]] = [[], [], [], []]
    for text, cx, cy in _extract_ocr_lines(roster_ocr, roster_origin):
        buckets[_slot_index_for_x(cx)].append((text, cx, cy))

    members: list[str] = []
    for slot_lines in buckets:
        detected_path = None
        candidate_names: list[tuple[float, str]] = []
        for raw, _cx, cy in slot_lines:
            compact = re.sub(r"\s+", "", raw)
            if not compact or _LEVEL_RE.fullmatch(compact):
                continue
            if compact.lower() in IGNORED_ROSTER_TOKENS:
                continue
            path_match = _match_path_token(compact)
            if path_match is not None:
                detected_path = path_match
                continue
            cleaned = _clean_text(raw)
            if not cleaned or cleaned.lower() in IGNORED_ROSTER_TOKENS or _LEVEL_RE.fullmatch(cleaned):
                continue
            # 过滤纯数字或含“等级”前缀的残留文本
            if "等级" in cleaned or re.fullmatch(r"lv\.?\s*\d+", cleaned, re.IGNORECASE):
                continue
            candidate_names.append((cy, cleaned))

        if not candidate_names:
            members.append("")
            continue
        # 角色名通常位于命途与等级之上（y 最小）
        candidate_names.sort(key=lambda item: item[0])
        chosen = candidate_names[0][1]
        members.append(resolve_character_identifier(
            chosen,
            detected_path,
            names_map,
            trailblazer_name=trailblazer_name,
            prefer_caelum=prefer_caelum,
        ))

    # 仅裁去尾部空位，保留中间空位索引，确保 1~4 号位与游戏内按键完全一致
    while len(members) > 1 and not members[-1]:
        members.pop()
    if not any(members):
        return []
    return members


def _ocr_crop(crop: tuple[float, float, float, float]):
    auto.take_screenshot(crop=crop)
    auto.perform_ocr(raise_on_error=True)
    return list(auto.ocr_result or [])


def _read_current_team_card(
    tab_number: int,
    character_names: Mapping[str, str],
    *,
    trailblazer_name: str = "",
    prefer_caelum: bool = False,
) -> dict | None:
    # 先识别 4 个角色槽位：空编队直接跳过队名 OCR，大幅缩短扫描耗时。
    roster_ocr = _ocr_crop(ROSTER_SCAN)
    members = parse_roster_members(
        roster_ocr,
        character_names=character_names,
        trailblazer_name=trailblazer_name,
        prefer_caelum=prefer_caelum,
    )
    if not members:
        return None
    top_left_ocr = _ocr_crop(TEAM_NAME_TOP_LEFT)
    found_top = _extract_team_name_from_ocr(top_left_ocr, (95.0, 20.0))
    bottom_left_ocr = [] if found_top else _ocr_crop(TEAM_NAME_BOTTOM_LEFT)
    confirmed_name = found_top or extract_team_name([], bottom_left_ocr)
    log.debug(
        f"编队 {tab_number:02} 原始识别：name={confirmed_name!r}, members={members!r}, "
        f"top={[t for _, (t, _) in top_left_ocr]}, bottom={[t for _, (t, _) in bottom_left_ocr]}"
    )
    return {
        "slot": int(tab_number),
        "name": confirmed_name or "",
        "name_confirmed": bool(confirmed_name),
        "members": members,
    }


@dataclass(frozen=True)
class PresetScanResult:
    """一次游戏内编队页扫描的结果与完整性标记。"""

    teams: list[dict]
    complete: bool
    issues: tuple[str, ...] = ()


def scan_in_game_preset_teams(*, max_drags: int = MAX_TEAM_DRAGS) -> PresetScanResult:
    """进入游戏内「编队」界面，只读预览所有编号页签并识别编队名称与 1~4 号位角色。"""
    # OCR 识别的是游戏内中文角色名，不能使用受 ui_language 影响的译名表。
    character_names = get_raw_character_names()
    trailblazer_name, prefer_caelum = _configured_trailblazer_info(cfg)
    deadline = time.monotonic() + SCAN_TIMEOUT_SECONDS
    left_pt, right_pt = (675 / 1920, 66 / 1080), (1270 / 1920, 66 / 1080)
    issues: list[str] = []

    def _record_issue(reason: str) -> None:
        if reason not in issues:
            issues.append(reason)

    skip_restore = False
    try:
        screen.change_to("configure_team")
        tabs, selected = {}, None
        for _ in range(5):
            pause_ctl.checkpoint()
            tabs, selected = _read_tabs(auto, TEAM_TABS)
            if tabs:
                break
            time.sleep(0.35)
        if not tabs:
            raise RuntimeError("未在编队界面识别到预设编队页签")

        # 先向左侧滑回 01，避免初始焦点靠右时漏扫前面的编队
        for _ in range(max_drags):
            if "01" in tabs:
                break
            if time.monotonic() >= deadline:
                _record_issue("扫描达到时间上限")
                break
            pause_ctl.checkpoint()
            before_keys = set(tabs.keys())
            if not drag_list(auto, left_pt, right_pt, crop=TEAM_TABS, settle=0.35, text_pattern=TEAM_NUMBER):
                _record_issue("向左拖动编队页签未稳定")
                break
            tabs, selected = _read_tabs(auto, TEAM_TABS)
            if not tabs:
                _record_issue("向左拖动后未识别到编队页签")
                break
            if set(tabs.keys()) == before_keys:
                break
        if "01" not in tabs:
            _record_issue("未回到 01 号编队页签")

        scanned: list[dict] = []
        seen_names: dict[str, str] = {}
        visited: set[str] = set()
        reached_end = False

        for _ in range(max_drags + 2):
            if time.monotonic() >= deadline:
                _record_issue("扫描达到时间上限")
                log.warning("扫描游戏内预设编队达到时间上限，保留已识别结果")
                break
            pause_ctl.checkpoint()
            unvisited = [label for label in sorted(tabs.keys()) if label not in visited]
            for label in unvisited:
                if time.monotonic() >= deadline:
                    _record_issue("扫描达到时间上限")
                    break
                pause_ctl.checkpoint()
                if selected != label:
                    if not _choose_tab(auto, label, tabs, selected, deadline, TEAM_TABS):
                        log.warning(f"未能选中编队页签 {label}，跳过该页签")
                        _record_issue(f"未能选中编队页签 {label}")
                        visited.add(label)
                        # 点击超时后画面可能已切到未知页签，必须清空 selected，禁止后续页签据此跳过切页
                        selected = None
                        continue
                    selected = label
                    time.sleep(TAB_SETTLE_SECONDS)
                try:
                    entry = _read_current_team_card(
                        int(label),
                        character_names,
                        trailblazer_name=trailblazer_name,
                        prefer_caelum=prefer_caelum,
                    )
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as error:
                    log.warning(f"读取编队页签 {label} 失败，已跳过：{error}")
                    _record_issue(f"读取编队页签 {label} 失败")
                    visited.add(label)
                    continue
                visited.add(label)
                if entry is not None:
                    if not entry.get("name_confirmed", True):
                        log.warning(f"编队 {label} 识别到成员 {entry['members']}，但未识别到编队名称，已跳过以免误改原队名")
                        _record_issue(f"未识别到编队页签 {label} 的编队名称")
                    elif has_duplicate_preset_members(entry.get("members", ())):
                        log.warning(f"编队 {label}（「{entry['name']}」）识别到重复角色 {entry['members']}，已跳过以免写入非法预设")
                        _record_issue(f"编队页签 {label} 识别到重复角色")
                    else:
                        team_name = entry["name"]
                        if team_name in seen_names:
                            prev_label = seen_names[team_name]
                            log.warning(
                                f"编队 {label} 的名称「{team_name}」与编队 {prev_label} 归一化后重名，"
                                "本次将按不完整扫描处理并保留无法明确匹配的旧编队"
                            )
                            _record_issue(f"编队页签 {label} 与 {prev_label} 名称归一化后重名")
                        else:
                            seen_names[team_name] = label
                        scanned.append(entry)
                        log.info(f"已识别编队 {label}：「{team_name}」-> {entry['members']}")
                else:
                    log.debug(f"编队 {label} 为空，已忽略")

            if time.monotonic() >= deadline:
                _record_issue("扫描达到时间上限")
                break

            before_keys = set(tabs.keys())
            if not drag_list(auto, right_pt, left_pt, crop=TEAM_TABS, settle=0.35, text_pattern=TEAM_NUMBER):
                _record_issue("向右拖动编队页签未稳定")
                break
            next_tabs, selected = _read_tabs(auto, TEAM_TABS)
            if not next_tabs:
                _record_issue("翻页后未识别到编队页签")
                break
            new_labels = set(next_tabs.keys()) - visited
            tabs = next_tabs
            if not new_labels and set(next_tabs.keys()) == before_keys:
                reached_end = True
                break

        if not reached_end and not issues:
            _record_issue("编队页翻页达到次数上限，可能存在未扫描编队")

        # 确认仍在编队页（不点击启用队伍，保持玩家原大世界编队不变）
        if not auto.find_element(("快速编队", "启用队伍", "已启用"), "text", crop=TEAM_ACTIONS):
            _record_issue("扫描结束时未能确认停留在编队界面")

        return PresetScanResult(teams=scanned, complete=not issues, issues=tuple(issues))
    except BaseException as error:
        if isinstance(error, FATAL_GAME_ERRORS) or not isinstance(error, Exception):
            skip_restore = True
        raise
    finally:
        if not skip_restore:
            pause_ctl.check_stop()
            restore_main(screen, "同步游戏内预设编队")


def _uses_shared_account_plan(config) -> bool:
    """多账号模式下存在多个账号且当前绑定账号使用「共享方案」时返回 True。"""
    if not isinstance(getattr(config, "bound_account", None), str):
        return False
    layer = getattr(config, "_account_layer", None)
    row = getattr(layer, "row", None)
    if not isinstance(row, Mapping) or row.get("plan", "shared") == "independent":
        return False
    store = getattr(layer, "store", None)
    if store is None:
        return True
    try:
        accounts = store.index().get("accounts", ())
    except Exception:
        return True
    return len(accounts) > 1


def _warn_skip_shared_plan_auto_sync() -> None:
    log.warning(
        "当前账号在多账号模式下使用「共享方案」，已跳过自动同步预设编队以免覆盖其他账号配置；"
        "如需按账号自动同步，请在「账号」页将该账号切换为「独立方案」"
    )


def sync_preset_teams(*, allow_skip_on_error: bool = False) -> bool:
    """执行一次游戏内预设编队扫描并写回配置。"""
    if allow_skip_on_error and _uses_shared_account_plan(cfg):
        _warn_skip_shared_plan_auto_sync()
        return False
    log.hr("同步游戏内预设编队", 0)
    try:
        known_ids = frozenset(get_raw_character_names().keys())
        result = scan_in_game_preset_teams()
        if not result.teams:
            log.warning("未识别到任何非空的游戏内预设编队，保留原配置不变")
            return False

        valid_teams: list[dict] = []
        extra_issues: list[str] = []
        seen_valid_names: set[str] = set()
        for team in result.teams:
            members = team.get("members", ()) if isinstance(team, Mapping) else ()
            if has_duplicate_preset_members(members):
                label = str(team.get("name") or team.get("slot") or "未知编队")
                log.warning(f"预设编队「{label}」包含重复角色 {members}，已跳过以免写入非法配置")
                extra_issues.append(f"编队「{label}」存在重复角色")
                continue
            raw_name = str(team.get("name", "") or "").strip() if isinstance(team, Mapping) else ""
            name_confirmed = bool(team.get("name_confirmed", bool(raw_name))) if isinstance(team, Mapping) else False
            if name_confirmed and raw_name:
                if raw_name in seen_valid_names:
                    extra_issues.append(f"编队名称「{raw_name}」归一化后重名")
                else:
                    seen_valid_names.add(raw_name)
            valid_teams.append(team)

        if not valid_teams:
            log.warning("扫描结果均未通过成员唯一性校验，保留原配置不变")
            return False

        all_issues = list(result.issues)
        for issue in extra_issues:
            if issue not in all_issues:
                all_issues.append(issue)
        effective_complete = bool(result.complete and not extra_issues)

        if not effective_complete:
            updates, _merged = build_synced_config_updates(
                cfg,
                valid_teams,
                timestamp=None,
                complete=False,
                known_character_ids=known_ids,
            )
            cfg.set_values(updates)
            reason = "；".join(all_issues) or "部分编队未完成扫描"
            log.warning(
                f"游戏内预设编队扫描不完整（{reason}），已保留原有未扫描编队并仅更新已确认的 {len(valid_teams)} 个编队"
            )
            return False
        updates, merged = build_synced_config_updates(
            cfg,
            valid_teams,
            timestamp=int(time.time()),
            complete=True,
            known_character_ids=known_ids,
        )
        invalid_detail = validate_preset_library_detail(merged)
        if invalid_detail is not None:
            log.warning(f"同步结果未通过预设编队库校验（{invalid_detail[0]}），保留原配置不变")
            return False
        cfg.set_values(updates)
        names = "、".join(entry["name"] for entry in merged)
        log.info(f"已同步 {len(merged)} 个游戏内预设编队：{names}")
        return True
    except FATAL_GAME_ERRORS:
        raise
    except Exception as error:
        if allow_skip_on_error:
            log.warning(f"进入游戏后自动同步预设编队失败，已跳过并继续主流程：{error}")
            return False
        log.error(f"同步游戏内预设编队失败：{error}")
        raise
    finally:
        log.hr("完成", 2)


def auto_sync_on_game_entry() -> bool:
    """每次进入游戏时按开关自动同步游戏内预设编队（默认关闭；失败不阻塞主任务）。"""
    if not bool(cfg.get_value("challenge_preset_auto_sync_enable", False)):
        return False
    if _uses_shared_account_plan(cfg):
        _warn_skip_shared_plan_auto_sync()
        return False
    try:
        if get_ui_profile(cfg).name == "touch_720":
            return False
    except Exception:
        return False
    return sync_preset_teams(allow_skip_on_error=True)
