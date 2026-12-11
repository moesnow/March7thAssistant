"""逐光捡金游戏内「预设编队」的数据模型、校验与解析。"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Iterable, Mapping, Sequence


VALID_TECHNIQUE_COUNTS = (-1, 0, 1, 2)
MAX_TEAM_SLOTS = 4
TRAILBLAZER_PREFIXES = ("Stelle", "Caelum")

_NAME_DOT_RE = re.compile(r"(?<=[\u4e00-\u9fff])[?？.．・•‧∙](?=[\u4e00-\u9fff])")
_NOISE_EDGES_RE = re.compile(
    r"^[\s✦✧★☆•·.,:;!?/\\|<>()\[\]{}✎✏️+\-：，、。；！？（）【】《》“”‘’]+|"
    r"[\s✦✧★☆•·.,:;!?/\\|<>()\[\]{}✎✏️+\-：，、。；！？（）【】《》“”‘’]+$"
)


def normalize_preset_ocr_text(text: str) -> str:
    """统一清洗预设编队扫描与运行时选队的 OCR 文本（去首尾标点/图标并规范汉字间中点）。"""
    cleaned = _NOISE_EDGES_RE.sub("", str(text or "").strip())
    return _NAME_DOT_RE.sub("·", cleaned).strip()


def is_trailblazer_id(character_id: str) -> bool:
    return isinstance(character_id, str) and character_id.startswith(TRAILBLAZER_PREFIXES)


def _default_known_character_ids() -> frozenset[str]:
    try:
        from module.localization import get_raw_character_names
        return frozenset(get_raw_character_names().keys())
    except Exception:
        return frozenset()


class PresetTeam(list):
    """已解析的游戏内预设编队，保持与 ``[[角色, 秘技次数], ...]`` 列表兼容。"""

    def __init__(self, name: str, members: Sequence[Sequence] = (), *, missing: bool = False):
        super().__init__([[str(slot[0]).strip(), slot[1]] for slot in members])
        self.name = str(name or "").strip()
        self.missing = bool(missing)

    def __repr__(self) -> str:
        return f"PresetTeam(name={self.name!r}, members={list.__repr__(self)}, missing={self.missing!r})"


def compact_preset_members(raw_slots: Sequence[Sequence]) -> list[list]:
    """保留 1~4 号位真实站位顺序，仅裁去尾部完全未配置（空名且不放秘技）的槽位。"""
    slots: list[list] = []
    for item in list(raw_slots)[:MAX_TEAM_SLOTS]:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        character = str(item[0] or "").strip()
        technique = item[1]
        slots.append([character, technique])
    while len(slots) > 1 and not slots[-1][0] and slots[-1][1] == 0:
        slots.pop()
    if not slots:
        slots.append(["", 0])
    return slots


def normalize_preset_library(raw) -> list[dict]:
    """宽容读取配置中的预设编队库，供界面展示与编辑。"""
    if not isinstance(raw, (list, tuple)):
        return []
    result: list[dict] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name", "") or "").strip()
        raw_members = entry.get("members", ())
        members: list[list] = []
        if isinstance(raw_members, (list, tuple)):
            for slot in raw_members[:MAX_TEAM_SLOTS]:
                if isinstance(slot, (list, tuple)) and len(slot) == 2:
                    character = str(slot[0] or "").strip()
                    technique = slot[1] if isinstance(slot[1], int) and not isinstance(slot[1], bool) and slot[1] in VALID_TECHNIQUE_COUNTS else 0
                    members.append([character, technique])
        item = {"name": name, "members": compact_preset_members(members)}
        slot_num = entry.get("slot")
        if isinstance(slot_num, int) and not isinstance(slot_num, bool) and slot_num > 0:
            item["slot"] = slot_num
        result.append(item)
    return result


_ERROR_TEMPLATES = {
    "invalid_entry": "预设编队格式无效。",
    "empty_name": "预设编队名称不能为空。",
    "invalid_slots_count": "预设编队「{name}」需要包含 1 至 4 个槽位。",
    "invalid_slot_format": "预设编队「{name}」的槽位格式无效。",
    "invalid_member_or_technique": "预设编队「{name}」的成员或秘技配置无效。",
    "duplicate_member_in_preset": "预设编队「{name}」内不能重复配置同一角色。",
    "too_many_starters": "预设编队「{name}」只允许一名角色配置为“秘技 / 开怪”。",
    "duplicate_preset_name": "预设编队名称「{name}」重复，请保持与游戏内唯一的名称。",
    "team_unselected": "{prefix}队伍{index}未选择预设编队。",
    "team_missing": "{prefix}队伍{index}指定的预设编队「{name}」不存在，请先在预设编队库中添加。",
    "team_duplicate_preset": "{prefix}出战队伍不能重复选择同一预设编队「{name}」。",
    "team_duplicate_character": "{prefix}出战预设编队之间存在重复角色：{character}。",
}


def format_preset_error(code: str, params: Mapping | None = None) -> str:
    """将结构化校验错误码格式化为中文说明。"""
    return _ERROR_TEMPLATES[code].format(**(params or {}))


def validate_preset_entry_detail(entry: Mapping) -> tuple[str, dict] | None:
    """校验单条预设编队定义，合法返回 None，否则返回 ``(错误码, 参数字典)``。"""
    if not isinstance(entry, Mapping):
        return ("invalid_entry", {})
    name = str(entry.get("name", "") or "").strip()
    if not name:
        return ("empty_name", {})
    members = entry.get("members")
    if not isinstance(members, (list, tuple)) or not 1 <= len(members) <= MAX_TEAM_SLOTS:
        return ("invalid_slots_count", {"name": name})
    seen_characters: set[str] = set()
    starters = 0
    for slot in members:
        if not isinstance(slot, (list, tuple)) or len(slot) != 2:
            return ("invalid_slot_format", {"name": name})
        character, technique = slot
        if not isinstance(character, str) or isinstance(technique, bool) or technique not in VALID_TECHNIQUE_COUNTS:
            return ("invalid_member_or_technique", {"name": name})
        cleaned = character.strip()
        if cleaned:
            if cleaned in seen_characters:
                return ("duplicate_member_in_preset", {"name": name})
            seen_characters.add(cleaned)
        starters += technique == -1
    if starters > 1:
        return ("too_many_starters", {"name": name})
    return None


def validate_preset_entry(entry: Mapping) -> str | None:
    """校验单条预设编队定义，合法返回 None，否则返回中文错误原因。"""
    detail = validate_preset_entry_detail(entry)
    return None if detail is None else format_preset_error(*detail)


def validate_preset_library_detail(entries: Sequence[Mapping]) -> tuple[str, dict] | None:
    """校验整份预设编队库，返回 ``(错误码, 参数字典)`` 或 None。"""
    seen_names: set[str] = set()
    for entry in entries:
        detail = validate_preset_entry_detail(entry)
        if detail is not None:
            return detail
        name = str(entry["name"]).strip()
        if name in seen_names:
            return ("duplicate_preset_name", {"name": name})
        seen_names.add(name)
    return None


def validate_preset_library(entries: Sequence[Mapping]) -> str | None:
    """校验整份预设编队库，确保名称唯一且每条配置有效。"""
    detail = validate_preset_library_detail(entries)
    return None if detail is None else format_preset_error(*detail)


def find_preset_entry(library: Sequence[Mapping], name: str) -> dict | None:
    """按精确名称查找预设编队。"""
    target = str(name or "").strip()
    if not target:
        return None
    for entry in library:
        if isinstance(entry, Mapping) and str(entry.get("name", "") or "").strip() == target:
            return deepcopy(dict(entry))
    return None


def build_preset_team(library: Sequence[Mapping], name: str) -> PresetTeam:
    """将配置中的预设名称解析为运行时 ``PresetTeam`` 对象。"""
    target = str(name or "").strip()
    entry = find_preset_entry(library, target)
    if entry is None:
        return PresetTeam(target, (), missing=True)
    raw_members = entry.get("members", ())
    members = []
    if isinstance(raw_members, (list, tuple)):
        for slot in raw_members[:MAX_TEAM_SLOTS]:
            if isinstance(slot, (list, tuple)) and len(slot) == 2:
                members.append([str(slot[0] or "").strip(), slot[1]])
    return PresetTeam(target, members, missing=False)


def validate_preset_selection_detail(
    library: Sequence[Mapping],
    selected_names: Sequence[str],
    *,
    active_count: int,
    challenge_name: str = "",
) -> tuple[str, dict] | None:
    """校验某项挑战当前生效队伍（2 队或星启 3 队）所选的预设编队，返回 ``(错误码, 参数字典)``。"""
    prefix = f"{challenge_name}" if challenge_name else ""
    seen_presets: set[str] = set()
    seen_characters: set[str] = set()
    for index, raw_name in enumerate(selected_names[:active_count], 1):
        name = str(raw_name or "").strip()
        if not name:
            return ("team_unselected", {"prefix": prefix, "index": index})
        entry = find_preset_entry(library, name)
        if entry is None:
            return ("team_missing", {"prefix": prefix, "index": index, "name": name})
        entry_detail = validate_preset_entry_detail(entry)
        if entry_detail is not None:
            return entry_detail
        if name in seen_presets:
            return ("team_duplicate_preset", {"prefix": prefix, "name": name})
        seen_presets.add(name)
        for character, _ in entry.get("members", ()):
            cleaned = str(character or "").strip()
            if not cleaned:
                continue
            if cleaned in seen_characters:
                return ("team_duplicate_character", {"prefix": prefix, "character": cleaned})
            seen_characters.add(cleaned)
    return None


def validate_preset_selection(
    library: Sequence[Mapping],
    selected_names: Sequence[str],
    *,
    active_count: int,
    challenge_name: str = "",
) -> str | None:
    """校验某项挑战当前生效队伍（2 队或星启 3 队）所选的预设编队。"""
    detail = validate_preset_selection_detail(
        library, selected_names, active_count=active_count, challenge_name=challenge_name,
    )
    return None if detail is None else format_preset_error(*detail)


def validate_runtime_preset_teams(
    teams: Sequence[PresetTeam],
    *,
    challenge_name: str = "",
) -> None:
    """运行时校验已解析的 ``PresetTeam`` 列表，不合法直接抛出 ``ValueError``。"""
    prefix = f"{challenge_name}" if challenge_name else ""
    seen_presets: set[str] = set()
    seen_characters: set[str] = set()
    for index, team in enumerate(teams, 1):
        if not isinstance(team, PresetTeam):
            raise ValueError(f"{prefix}队伍{index}不是有效的预设编队配置")
        if not team.name:
            raise ValueError(f"{prefix}队伍{index}未选择预设编队")
        if team.missing:
            raise ValueError(f"{prefix}队伍{index}指定的预设编队「{team.name}」不存在")
        error = validate_preset_entry({"name": team.name, "members": list(team)})
        if error:
            raise ValueError(f"{prefix}队伍{index}：{error}")
        if team.name in seen_presets:
            raise ValueError(f"{prefix}不能重复使用同一预设编队「{team.name}」")
        seen_presets.add(team.name)
        for character, _ in team:
            cleaned = str(character or "").strip()
            if not cleaned:
                continue
            if cleaned in seen_characters:
                raise ValueError(f"{prefix}预设编队不能重复使用角色：{cleaned}")
            seen_characters.add(cleaned)


def format_preset_members_summary(
    members: Sequence[Sequence],
    character_names: Mapping[str, str] | None = None,
    *,
    empty_label: str = "{count} 槽位（仅按站位放秘技）",
) -> str:
    """生成预设编队的简洁人员摘要（供下拉框和设置卡展示）。"""
    mapping = character_names or {}
    labels = [
        mapping.get(str(slot[0]).strip(), str(slot[0]).strip())
        for slot in members
        if isinstance(slot, (list, tuple)) and len(slot) == 2 and str(slot[0] or "").strip()
    ]
    if labels:
        return " / ".join(labels)
    return empty_label.format(count=len(members))


def next_default_preset_name(existing_names: Iterable[str]) -> str:
    """返回下一个未占用的游戏默认编队名（队伍1、队伍2……）。"""
    taken = {str(name or "").strip() for name in existing_names}
    index = 1
    while f"队伍{index}" in taken:
        index += 1
    return f"队伍{index}"


def collect_existing_challenge_teams(config) -> list[list[list]]:
    """从现有三模式配队中提取去重后的有效队伍列表，便于一键导入预设库。"""
    unique: list[list[list]] = []
    seen: set[tuple[tuple[str, int], ...]] = set()
    for prefix in ("forgottenhall", "purefiction", "apocalyptic"):
        for index in (1, 2, 3):
            raw = config.get_value(f"{prefix}_team{index}", []) or []
            if not isinstance(raw, (list, tuple)) or not raw:
                continue
            members = []
            for slot in raw[:MAX_TEAM_SLOTS]:
                if isinstance(slot, (list, tuple)) and len(slot) == 2:
                    char = str(slot[0] or "").strip()
                    tech = slot[1]
                    if char and not isinstance(tech, bool) and tech in VALID_TECHNIQUE_COUNTS:
                        members.append([char, tech])
            if not members:
                continue
            signature = tuple((char, tech) for char, tech in members)
            if signature in seen:
                continue
            seen.add(signature)
            unique.append(members)
    return unique


def merge_synced_presets(
    existing_library: Sequence[Mapping],
    scanned_teams: Sequence[Mapping],
    *,
    complete: bool = True,
    known_character_ids: Iterable[str] | None = None,
) -> tuple[list[dict], dict[str, str]]:
    """将游戏内扫描出的编队合并进预设库，尽量保留既有秘技配置并追踪改名映射。

    scanned_teams 每项格式: ``{"name": str, "members": list[str], "slot": int (可选)}``
    或 ``members`` 为 ``[[char, tech], ...]``。
    当 ``complete=False``（不完整扫描）时，保留未被本次扫描覆盖的旧编队，避免漏扫误删配置。
    返回 ``(merged_library, renamed_map)``，其中 ``renamed_map`` 为 ``{旧编队名: 新编队名}``。
    """
    existing = normalize_preset_library(existing_library)
    known_ids = (
        frozenset(known_character_ids)
        if known_character_ids is not None
        else _default_known_character_ids()
    )
    by_name = {entry["name"]: (idx, entry) for idx, entry in enumerate(existing) if entry.get("name")}
    by_slot = {
        entry["slot"]: (idx, entry)
        for idx, entry in enumerate(existing)
        if isinstance(entry.get("slot"), int) and entry.get("name")
    }

    merged: list[dict] = []
    seen_names: set[str] = set()
    consumed_existing: set[int] = set()
    renamed: dict[str, str] = {}

    for raw in scanned_teams:
        if not isinstance(raw, Mapping):
            continue
        raw_name = str(raw.get("name", "") or "").strip()
        name_confirmed = bool(raw.get("name_confirmed", bool(raw_name)))
        slot_num = raw.get("slot")
        if not isinstance(slot_num, int) or isinstance(slot_num, bool) or slot_num <= 0:
            slot_num = None
        if not raw_name:
            if slot_num is None:
                continue
            existing_slot = by_slot.get(slot_num)
            if existing_slot is not None and existing_slot[0] not in consumed_existing:
                raw_name = existing_slot[1]["name"]
            else:
                raw_name = f"队伍{slot_num}"
            name_confirmed = False

        # 若游戏内存在重名编队，跳过重复项以免违反名称唯一约束
        if raw_name in seen_names:
            continue

        raw_members = raw.get("members", ())
        member_names: list[str] = []
        if isinstance(raw_members, (list, tuple)):
            for item in raw_members[:MAX_TEAM_SLOTS]:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    member_names.append(str(item[0] or "").strip())
                elif isinstance(item, str):
                    member_names.append(item.strip())
        if not any(member_names):
            continue

        previous = None
        prev_idx = None
        matched_name = by_name.get(raw_name)
        if matched_name is not None and matched_name[0] not in consumed_existing:
            prev_idx, previous = matched_name
        elif slot_num is not None:
            matched_slot = by_slot.get(slot_num)
            if matched_slot is not None and matched_slot[0] not in consumed_existing:
                prev_idx, previous = matched_slot
                old_name = previous["name"]
                if name_confirmed and old_name and old_name != raw_name:
                    renamed[old_name] = raw_name
                elif not name_confirmed and old_name:
                    raw_name = old_name
        if raw_name in seen_names:
            continue
        if prev_idx is not None:
            consumed_existing.add(prev_idx)

        # 优先按角色 ID 继承已配置的秘技次数；
        # 若旧配置该号位留空（仅按号位配秘技），或旧号位为开拓者 ID 而新识别为自定义昵称，按同号位继承
        prev_by_char: dict[str, int] = {}
        prev_by_index: dict[int, int] = {}
        prev_trailblazer_by_index: dict[int, tuple[str, int]] = {}
        if previous is not None:
            for idx, (prev_char, prev_tech) in enumerate(previous.get("members", ())):
                if prev_tech in VALID_TECHNIQUE_COUNTS:
                    if prev_char:
                        prev_by_char.setdefault(prev_char, prev_tech)
                        if is_trailblazer_id(prev_char):
                            prev_trailblazer_by_index[idx] = (prev_char, prev_tech)
                    else:
                        prev_by_index[idx] = prev_tech

        scanned_member_set = {char for char in member_names if char}
        slots: list[list] = []
        has_starter = False
        for idx, char in enumerate(member_names):
            if char and char in prev_by_char:
                tech = prev_by_char[char]
            elif idx in prev_by_index:
                tech = prev_by_index[idx]
            elif (
                char
                and idx in prev_trailblazer_by_index
                and char not in known_ids
                and prev_trailblazer_by_index[idx][0] not in scanned_member_set
            ):
                tech = prev_trailblazer_by_index[idx][1]
            else:
                tech = 0
            if tech == -1:
                if has_starter:
                    tech = 0
                else:
                    has_starter = True
            slots.append([char, tech])

        # 新发现的编队默认将首位非空角色设为开怪位 (-1)，开箱即可使用
        if previous is None and not has_starter:
            for slot in slots:
                if slot[0]:
                    slot[1] = -1
                    break

        entry: dict = {"name": raw_name, "members": compact_preset_members(slots)}
        if slot_num is not None:
            entry["slot"] = slot_num
        merged.append(entry)
        seen_names.add(raw_name)

    if not complete:
        for idx, old_entry in enumerate(existing):
            if idx in consumed_existing:
                continue
            old_name = old_entry.get("name", "")
            if not old_name or old_name in seen_names:
                continue
            merged.append(deepcopy(old_entry))
            seen_names.add(old_name)

    # 仅保留真实被改名且旧名已不存在的映射
    final_renamed = {old: new for old, new in renamed.items() if old not in seen_names}
    return merged, final_renamed


def build_preset_rename_updates(config, renamed: Mapping[str, str]) -> dict:
    """根据 ``{旧编队名: 新编队名}`` 生成需要同步更新的三模式预设引用配置。"""
    if not renamed:
        return {}
    updates: dict = {}
    for prefix in ("forgottenhall", "purefiction", "apocalyptic"):
        for index in (1, 2, 3):
            key = f"{prefix}_preset_team{index}"
            current = str(config.get_value(key, "") or "").strip()
            if current in renamed:
                updates[key] = renamed[current]
    return updates


def build_manual_preset_updates(
    config,
    updated_library: Sequence[Mapping],
    renamed: Mapping[str, str] | None = None,
) -> dict:
    """构造手动编辑预设编队库后的待写入配置（含三模式改名引用同步）。"""
    updates: dict = {"challenge_preset_teams": deepcopy(list(updated_library))}
    if renamed:
        updates.update(build_preset_rename_updates(config, renamed))
    return updates


def build_synced_config_updates(
    config,
    scanned_teams: Sequence[Mapping],
    *,
    timestamp: int | None = None,
    complete: bool = True,
    known_character_ids: Iterable[str] | None = None,
) -> tuple[dict, list[dict]]:
    """根据扫描结果构造待写入配置字典（含改名同步与同步时间戳）。"""
    existing = config.get_value("challenge_preset_teams", [])
    merged, renamed = merge_synced_presets(
        existing,
        scanned_teams,
        complete=complete,
        known_character_ids=known_character_ids,
    )
    updates: dict = {"challenge_preset_teams": merged}
    if timestamp is not None:
        updates["challenge_preset_sync_timestamp"] = int(timestamp)
    if renamed:
        updates.update(build_preset_rename_updates(config, renamed))
    return updates, merged

