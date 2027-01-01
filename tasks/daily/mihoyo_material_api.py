"""米游社官方养成计算器（rpgcalc）公开接口客户端：免登录动态获取新老角色升级与行迹材料。"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from module.logger import log

RPGCALC_BASE_URL = "https://api-takumi.mihoyo.com/event/rpgcalc"
WIKI_CONTENT_INFO_URL = "https://api-static.mihoyo.com/common/blackboard/sr_wiki/v1/content/info"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://act.mihoyo.com/",
}

# 米游社 rpgcalc avatar_base_type -> 游戏内中文命途名
MIHOYO_PATH_ID_MAP: dict[str, str] = {
    "1": "毁灭",
    "2": "巡猎",
    "3": "智识",
    "4": "同谐",
    "5": "虚无",
    "6": "存护",
    "7": "丰饶",
    "8": "记忆",
    "9": "欢愉",
}

# 米游社 rpgcalc 技能锚点 -> character_export 技能类型名
ANCHOR_TO_SKILL_TYPE: dict[str, str] = {
    "Point01": "普攻",
    "Point02": "战技",
    "Point03": "终结技",
    "Point04": "天赋",
    "Point19": "忆灵技",
    "Point20": "忆灵天赋",
    "Point22": "欢愉技",
}

# 经验书 ID -> 单本经验值
EXP_BOOK_VALUES: dict[str, int] = {
    "211": 1_000,   # 旅情见闻
    "212": 5_000,   # 冒险记录
    "213": 20_000,  # 漫游指南
}

# 行迹花萼材料 5 位前缀（11011x ~ 11031x，不含 11010x 梦之珠泪）-> instance_names.json 拟造花萼（赤）副本名
CALYX_ITEM_PREFIX_TO_INSTANCE: dict[str, str] = {
    "11011": "收容舱段",
    "11012": "城郊雪原",
    "11013": "铆钉镇",
    "11014": "支援舱段",
    "11015": "大矿区",
    "11016": "机械聚落",
    "11017": "边缘通路",
    "11018": "鳞渊境",
    "11019": "苏乐达™热砂海选会场",
    "11020": "匹诺康尼大剧院",
    "11021": "克劳克影视乐园",
    "11022": "丹鼎司",
    "11023": "「白日梦」酒店-梦境",
    "11024": "绥园",
    "11025": "「纷争荒墟」悬锋城",
    "11026": "「世界尽头」酒馆",
    "11027": "「葬忆彼岸」时光归墟",
    "11028": "渡画泉隐",
    "11029": "海原电视塔",
    "11031": "「辉痕圣林」神悟树庭",
}

# 历战余响周本材料 ID -> instance_names.json 历战余响副本名
ECHO_ITEM_TO_INSTANCE: dict[str, str] = {
    "110501": "毁灭的开端",
    "110502": "寒潮的落幕",
    "110503": "不死的神实",
    "110504": "蛀星的旧魇",
    "110505": "尘梦的赞礼",
    "110506": "心兽的战场",
    "110507": "晨昏的回眸",
    "110508": "铁骸的锈冢",
    "110509": "坏灭的喜剧",
    "110510": "贪欢的月亮",
}

# 各突破上限节点已包含在 cur_level -> target_level 计算中的单次晋阶消耗（用于已突破但未升级如 60/70 去重）
_ASCENSION_TIER_5STAR: dict[int, tuple[int, int]] = {
    20: (0, 4_000),
    30: (0, 8_000),
    40: (3, 16_000),
    50: (7, 40_000),
    60: (20, 80_000),
    70: (35, 160_000),
}
_ASCENSION_TIER_4STAR: dict[int, tuple[int, int]] = {
    20: (0, 3_200),
    30: (0, 6_400),
    40: (2, 12_800),
    50: (5, 32_000),
    60: (15, 64_000),
    70: (28, 128_000),
}

_RARITY_GREEN_MULT: dict[int, int] = {2: 1, 3: 3, 4: 9}
_TRAILBLAZER_SHADOW_ITEM_ID = "110400"
_UNIVERSAL_TRACE_ITEM_PREFIX = "11010"


def _normalize_name(name: str) -> str:
    return (
        (name or "")
        .strip()
        .replace("•", "·")
        .replace("・", "·")
        .replace("．", "·")
        .replace(" ", "")
    )


def _is_stale(timestamp_text: str | None, refresh_days: int) -> bool:
    if refresh_days <= 0:
        return False
    if not timestamp_text:
        return True
    try:
        raw = str(timestamp_text)
        ts = datetime.fromisoformat(raw if "T" in raw else f"{raw}T00:00:00+00:00")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() / 86400.0
        return age_days >= refresh_days
    except ValueError:
        return True


def _default_requester(url: str, payload: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any]:
    headers = dict(DEFAULT_HEADERS)
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class MihoyoMaterialClient:
    """米游社官方养成计算器客户端：自动拉取全量角色目录、技能树与精确材料消耗，带本地 TTL 缓存与熔断回退。"""

    def __init__(
        self,
        *,
        cache_path: Path | str | None = None,
        refresh_days: int = 7,
        timeout: float = 8.0,
        requester: Callable[[str, dict[str, Any] | None, float], dict[str, Any]] | None = None,
        max_consecutive_errors: int = 2,
    ) -> None:
        self.cache_path = Path(cache_path) if cache_path is not None else None
        self.refresh_days = max(0, int(refresh_days or 0))
        self.timeout = float(timeout)
        self._requester = requester or _default_requester
        self._max_consecutive_errors = max(1, int(max_consecutive_errors))
        self._consecutive_errors = 0
        self._circuit_open = False
        self._dirty = False
        self._cache: dict[str, Any] = self._load_cache()
        self._avatars_loaded = False

    def _load_cache(self) -> dict[str, Any]:
        default: dict[str, Any] = {
            "schema_version": 1,
            "avatars_fetched_at": None,
            "avatars": [],
            "details": {},
            "calyx_prefix_instances": {},
            "shadow_item_instances": {},
        }
        if self.cache_path is None or not self.cache_path.is_file():
            return default
        try:
            loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("schema_version") == 1:
                for key, val in default.items():
                    if key not in loaded or type(loaded[key]) is not type(val):
                        if not (key == "avatars_fetched_at" and isinstance(loaded.get(key), str)):
                            loaded[key] = val
                return loaded
        except (OSError, json.JSONDecodeError) as error:
            log.warning(f"读取米游社养成计算器缓存失败，将重新拉取：{error}")
        return default

    def save_cache(self) -> None:
        if not self._dirty or self.cache_path is None:
            return
        try:
            os.makedirs(self.cache_path.parent, exist_ok=True)
            tmp = self.cache_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.cache_path)
            self._dirty = False
        except OSError as error:
            log.warning(f"保存米游社养成计算器缓存失败：{error}")

    def _call(
        self,
        url: str,
        payload: dict[str, Any] | None = None,
        *,
        count_business_error: bool = False,
        reset_errors_on_success: bool = True,
    ) -> dict[str, Any] | None:
        if self._circuit_open:
            return None
        try:
            resp = self._requester(url, payload, self.timeout)
        except Exception as error:
            self._consecutive_errors += 1
            log.warning(f"米游社养成接口请求失败（{self._consecutive_errors}/{self._max_consecutive_errors}）：{error}")
            if self._consecutive_errors >= self._max_consecutive_errors:
                self._circuit_open = True
                log.warning("米游社养成接口连续异常，本次规划其余角色将直接回退本地材料估算")
            return None
        if not isinstance(resp, dict):
            self._consecutive_errors += 1
            if self._consecutive_errors >= self._max_consecutive_errors:
                self._circuit_open = True
            return None
        retcode = resp.get("retcode")
        if retcode != 0:
            if count_business_error:
                self._consecutive_errors += 1
                log.warning(
                    f"米游社养成目录接口返回业务异常（{self._consecutive_errors}/{self._max_consecutive_errors}）"
                    f"retcode={retcode} message={resp.get('message')}"
                )
                if self._consecutive_errors >= self._max_consecutive_errors:
                    self._circuit_open = True
                    log.warning("米游社养成目录接口连续返回异常，本次规划其余角色将直接回退本地材料估算")
            else:
                log.warning(f"米游社养成接口返回异常 retcode={retcode} message={resp.get('message')}")
            return None
        if reset_errors_on_success:
            self._consecutive_errors = 0
        data = resp.get("data")
        return data if isinstance(data, dict) else None

    def _ensure_avatars(self) -> list[dict[str, Any]]:
        cached = self._cache.get("avatars")
        if (
            isinstance(cached, list)
            and cached
            and (self._avatars_loaded or not _is_stale(self._cache.get("avatars_fetched_at"), self.refresh_days))
        ):
            self._avatars_loaded = True
            return cached

        if self._circuit_open:
            return cached if isinstance(cached, list) else []

        fetched: list[dict[str, Any]] = []
        completed = False
        for page in range(1, 10):
            url = (
                f"{RPGCALC_BASE_URL}/avatar/list?game=hkrpg&lang=zh-cn"
                f"&tab_from=TabAll&page={page}&size=100"
            )
            data = self._call(url, count_business_error=True, reset_errors_on_success=False)
            if data is None:
                if isinstance(cached, list) and cached:
                    # 过期目录刷新失败时，本轮固定复用旧目录，避免后续每名角色被 /compute 清零计数后反复重抓目录
                    self._avatars_loaded = True
                    return cached
                return []
            items = data.get("list")
            if not isinstance(items, list):
                completed = True
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_id = str(item.get("item_id") or "").strip()
                item_name = str(item.get("item_name") or "").strip()
                if not item_id or not item_name:
                    continue
                path_name = MIHOYO_PATH_ID_MAP.get(str(item.get("avatar_base_type") or "").strip(), "")
                try:
                    rarity = int(item.get("rarity") or 5)
                except (TypeError, ValueError):
                    rarity = 5
                fetched.append(
                    {
                        "item_id": item_id,
                        "item_name": item_name,
                        "norm_name": _normalize_name(item_name),
                        "path": path_name,
                        "rarity": rarity,
                    }
                )
            if len(items) < 100:
                completed = True
                break

        if fetched:
            if completed:
                self._consecutive_errors = 0
            self._cache["avatars"] = fetched
            self._cache["avatars_fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._dirty = True
            self._avatars_loaded = True
            return fetched
        return cached if isinstance(cached, list) else []

    def resolve_avatar(self, char: dict[str, Any]) -> dict[str, Any] | None:
        """按导出角色信息（含开拓者/多命途区分）解析米游社官方角色条目。"""
        avatars = self._ensure_avatars()
        if not avatars:
            return None
        path = str(char.get("path") or "").strip()
        is_tb = bool(char.get("is_trailblazer"))
        if is_tb:
            if not path:
                return None
            for av in avatars:
                if av.get("norm_name") == "开拓者" and av.get("path") == path:
                    return av
            return None

        norm_name = _normalize_name(str(char.get("name") or ""))
        if not norm_name:
            return None
        same_name = [av for av in avatars if av.get("norm_name") == norm_name]
        if not same_name:
            return None
        if path:
            for av in same_name:
                if av.get("path") == path:
                    return av
        if len(same_name) == 1:
            return same_name[0]
        return None

    def _get_avatar_detail(self, item_id: str) -> dict[str, Any] | None:
        details = self._cache.setdefault("details", {})
        cached = details.get(item_id)
        if isinstance(cached, dict) and not _is_stale(cached.get("fetched_at"), self.refresh_days):
            return cached

        url = (
            f"{RPGCALC_BASE_URL}/avatar/detail?game=hkrpg&lang=zh-cn"
            f"&item_id={urllib.parse.quote(str(item_id))}&tab_from=TabAll&change_target_level=0"
        )
        data = self._call(url)
        if data is None:
            return cached if isinstance(cached, dict) else None

        def _compact_nodes(raw_nodes: Any) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            for node in raw_nodes or []:
                if not isinstance(node, dict):
                    continue
                pid = str(node.get("point_id") or "").strip()
                if not pid:
                    continue
                try:
                    max_lv = int(node.get("max_level") or 1)
                except (TypeError, ValueError):
                    max_lv = 1
                try:
                    min_lv = int(node.get("min_level_limit") or 0)
                except (TypeError, ValueError):
                    min_lv = 0
                result.append(
                    {
                        "point_id": pid,
                        "anchor": str(node.get("anchor") or "").strip(),
                        "max_level": max_lv,
                        "min_level_limit": min_lv,
                    }
                )
            return result

        compact = {
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "skills": _compact_nodes(data.get("skills")),
            "skills_servant": _compact_nodes(data.get("skills_servant")),
            "skills_other": _compact_nodes(data.get("skills_other")),
        }
        details[item_id] = compact
        self._dirty = True
        return compact

    def _resolve_calyx_instance_from_wiki(
        self,
        item_prefix: str,
        wiki_url: str,
        valid_calyxes: set[str],
    ) -> str | None:
        cached_map = self._cache.setdefault("calyx_prefix_instances", {})
        cached = cached_map.get(item_prefix)
        if isinstance(cached, str) and cached in valid_calyxes:
            return cached
        match = re.search(r"/content/(\d+)/", str(wiki_url or ""))
        if not match:
            return None
        content_id = match.group(1)
        data = self._call(f"{WIKI_CONTENT_INFO_URL}?app_sn=sr_wiki&content_id={content_id}")
        if not data:
            return None
        content = data.get("content") or {}
        raw_text = "".join(str(sec.get("text") or "") for sec in (content.get("contents") or []))
        for encoded in re.findall(r'data-data="([^"]+)"', raw_text):
            decoded = urllib.parse.unquote(encoded)
            for found in re.findall(r"拟造花萼【(.+?)】", decoded):
                if found in valid_calyxes:
                    cached_map[item_prefix] = found
                    self._dirty = True
                    return found
        return None

    def _resolve_calyx_instance(
        self,
        item_id: str,
        wiki_url: str,
        valid_calyxes: set[str],
    ) -> str | None:
        prefix = item_id[:5]
        known = CALYX_ITEM_PREFIX_TO_INSTANCE.get(prefix)
        if known and known in valid_calyxes:
            return known
        return self._resolve_calyx_instance_from_wiki(prefix, wiki_url, valid_calyxes)

    def calculate_character_materials(
        self,
        char: dict[str, Any],
        *,
        target_level: int = 80,
        target_basic_level: int = 6,
        target_main_level: int = 10,
        include_bonus_traces: bool = True,
        char_to_shadow: dict[str, str] | None = None,
        valid_calyxes: set[str] | None = None,
    ) -> dict[str, Any] | None:
        """通过米游社官方 rpgcalc/compute 计算单个角色从当前状态到目标状态的准确材料消耗。

        返回 None 表示官方接口不可用或该角色暂未收录，调用方应无缝回退至本地估算。
        """
        level = max(1, min(int(char["level"]), target_level))
        raw_max = char.get("max_level")
        max_level = raw_max if isinstance(raw_max, int) and not isinstance(raw_max, bool) else max(level, 20)

        # 将导出技能列表先做本地快速预判：已满级且所有导出技能均达标时零网络请求直接返回 0
        exported_skills: dict[str, int] = {}
        for sk in char.get("skills") or []:
            if isinstance(sk, dict):
                stype = str(sk.get("type") or "").strip()
                slv = sk.get("level")
                if stype and isinstance(slv, int) and not isinstance(slv, bool):
                    exported_skills[stype] = slv

        has_level_gap = level < target_level
        has_exported_skill_gap = any(
            slv < (target_basic_level if stype in ("普攻", "忆灵技", "忆灵天赋") else target_main_level)
            for stype, slv in exported_skills.items()
        )
        if not has_level_gap and not has_exported_skill_gap:
            return {
                "rarity": 5,
                "exp_needed": 0,
                "credits_needed": 0,
                "shadow_drops_needed": 0,
                "shadow_instance": None,
                "trace_green_equiv_needed": 0,
                "calyx_instance": None,
                "echo_drops_needed": 0,
                "echo_instance": None,
                "echo_material": None,
                "material_source": "mihoyo_rpgcalc",
            }

        avatar = self.resolve_avatar(char)
        if avatar is None:
            return None

        item_id = str(avatar["item_id"])
        rarity = int(avatar.get("rarity") or 5)
        is_four_star = rarity == 4
        is_tb = bool(char.get("is_trailblazer"))

        detail = self._get_avatar_detail(item_id)
        if detail is None:
            return None

        skill_requests: list[dict[str, Any]] = []
        all_active_nodes = list(detail.get("skills") or []) + list(detail.get("skills_servant") or [])
        for node in all_active_nodes:
            anchor = node.get("anchor") or ""
            max_lv = int(node.get("max_level") or 1)
            if max_lv <= 1:
                continue
            skill_type = ANCHOR_TO_SKILL_TYPE.get(anchor)
            if not skill_type or skill_type not in exported_skills:
                continue
            cur_lv = exported_skills[skill_type]
            if skill_type in ("普攻", "忆灵技", "忆灵天赋"):
                target_lv = min(max_lv, target_basic_level)
            else:
                target_lv = min(max_lv, target_main_level)
            clamped_cur = max(1, min(cur_lv, max_lv))
            if target_lv > clamped_cur:
                skill_requests.append(
                    {
                        "item_id": str(node["point_id"]),
                        "cur_level": clamped_cur,
                        "target_level": target_lv,
                    }
                )

        has_level_gap = level < target_level
        has_skill_gap = bool(skill_requests)

        # 已满级且无主动技能缺口时直接返回 0，无需再请求 compute
        if not has_level_gap and not has_skill_gap:
            return {
                "rarity": rarity,
                "exp_needed": 0,
                "credits_needed": 0,
                "shadow_drops_needed": 0,
                "shadow_instance": None,
                "trace_green_equiv_needed": 0,
                "calyx_instance": None,
                "echo_drops_needed": 0,
                "echo_instance": None,
                "echo_material": None,
                "material_source": "mihoyo_rpgcalc",
            }

        # 额外能力与属性小行迹（排除 Point05 秘技，秘技天生解锁）
        bonus_nodes = [
            node for node in (detail.get("skills_other") or [])
            if (node.get("anchor") or "") != "Point05" and int(node.get("max_level") or 1) == 1
        ]
        locked_bonus_requests: list[dict[str, Any]] = []
        partial_bonus_requests: list[dict[str, Any]] = []
        if include_bonus_traces and exported_skills and (has_level_gap or has_skill_gap):
            for node in bonus_nodes:
                min_lv = int(node.get("min_level_limit") or 0)
                req_item = {"item_id": str(node["point_id"]), "cur_level": 1, "target_level": 1}
                # 低于 70 级或节点解锁等级高于当前等级时，该节点确定尚未点亮
                if level < 70 or min_lv > level:
                    locked_bonus_requests.append(req_item)
                elif has_skill_gap:
                    partial_bonus_requests.append(req_item)

        payload = {
            "avatar": {
                "item_id": int(item_id),
                "cur_level": level,
                "target_level": target_level,
            },
            "skill_list": skill_requests + locked_bonus_requests,
            "lang": "zh-cn",
        }
        comp = self._call(f"{RPGCALC_BASE_URL}/compute?game=hkrpg", payload)
        if comp is None:
            return None

        exp_needed = 0
        credits_needed = 0
        shadow_drops = 0
        shadow_item_id: str | None = None
        calyx_green = 0
        calyx_item_id: str | None = None
        calyx_wiki_url = ""
        echo_drops = 0
        echo_item_id: str | None = None
        echo_material: str | None = None

        for item in comp.get("avatar_consume") or []:
            if not isinstance(item, dict):
                continue
            iid = str(item.get("item_id") or "").strip()
            try:
                num = int(item.get("num") or 0)
            except (TypeError, ValueError):
                continue
            if num <= 0:
                continue
            if iid == "2":
                credits_needed += num
            elif iid in EXP_BOOK_VALUES:
                exp_needed += num * EXP_BOOK_VALUES[iid]
            elif iid.startswith("1104") and iid != _TRAILBLAZER_SHADOW_ITEM_ID and not is_tb:
                shadow_drops += num
                shadow_item_id = iid

        # 若角色正处于突破边界且已完成当前突破（例如 60/70 -> 80），扣除该档已突破的凝滞虚影与信用点；
        # 开拓者虽标记为 5★，但官方晋阶信用点采用与 4★ 相同的费用表（70/80 为 128,000 而非 160,000）
        asc_table = _ASCENSION_TIER_4STAR if (is_four_star or is_tb) else _ASCENSION_TIER_5STAR
        if has_level_gap and level in asc_table and max_level > level:
            already_drops, already_credits = asc_table[level]
            if not is_tb:
                shadow_drops = max(0, shadow_drops - already_drops)
            credits_needed = max(0, credits_needed - already_credits)

        def _accumulate_skill_consume(items: list[Any], scale: float = 1.0) -> None:
            nonlocal credits_needed, calyx_green, calyx_item_id, calyx_wiki_url
            nonlocal echo_drops, echo_item_id, echo_material
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                iid = str(item.get("item_id") or "").strip()
                try:
                    raw_num = int(item.get("num") or 0)
                except (TypeError, ValueError):
                    continue
                if raw_num <= 0:
                    continue
                num = raw_num if scale == 1.0 else int(math.ceil(raw_num * scale))
                if iid == "2":
                    credits_needed += num
                elif (
                    len(iid) == 6
                    and iid.startswith(("1101", "1102", "1103"))
                    and not iid.startswith(_UNIVERSAL_TRACE_ITEM_PREFIX)
                ):
                    try:
                        item_rarity = int(item.get("rarity") or 2)
                    except (TypeError, ValueError):
                        item_rarity = 2
                    calyx_green += num * _RARITY_GREEN_MULT.get(item_rarity, 1)
                    if calyx_item_id is None:
                        calyx_item_id = iid
                        calyx_wiki_url = str(item.get("wiki_url") or "")
                elif iid.startswith("1105"):
                    echo_drops += num
                    if echo_item_id is None:
                        echo_item_id = iid
                        echo_material = str(item.get("item_name") or "").strip() or None

        _accumulate_skill_consume(comp.get("skill_consume") or [], scale=1.0)

        # 70 级以上且主动技能未满时，对可解锁但导出器未记录勾选状态的额外节点按 50% 保守折算
        if partial_bonus_requests:
            partial_comp = self._call(
                f"{RPGCALC_BASE_URL}/compute?game=hkrpg",
                {
                    "avatar": {"item_id": int(item_id), "cur_level": target_level, "target_level": target_level},
                    "skill_list": partial_bonus_requests,
                    "lang": "zh-cn",
                },
            )
            if partial_comp is None:
                return None
            _accumulate_skill_consume(partial_comp.get("skill_consume") or [], scale=0.5)

        norm_name = _normalize_name(str(char.get("name") or ""))
        shadow_map = char_to_shadow or {}
        shadow_cache = self._cache.setdefault("shadow_item_instances", {})
        shadow_instance: str | None = None
        if not is_tb:
            shadow_instance = shadow_map.get(norm_name)
            if shadow_instance and shadow_item_id:
                if shadow_cache.get(shadow_item_id) != shadow_instance:
                    shadow_cache[shadow_item_id] = shadow_instance
                    self._dirty = True
            elif not shadow_instance and shadow_item_id:
                cached_shadow = shadow_cache.get(shadow_item_id)
                if isinstance(cached_shadow, str) and cached_shadow in set(shadow_map.values()):
                    shadow_instance = cached_shadow

        calyx_instance: str | None = None
        calyx_known_unavailable = False
        if calyx_item_id and valid_calyxes:
            calyx_instance = self._resolve_calyx_instance(calyx_item_id, calyx_wiki_url, valid_calyxes)
            if calyx_instance is None and calyx_item_id[:5] in CALYX_ITEM_PREFIX_TO_INSTANCE:
                calyx_known_unavailable = True

        echo_instance = ECHO_ITEM_TO_INSTANCE.get(echo_item_id) if echo_item_id else None

        return {
            "rarity": rarity,
            "exp_needed": exp_needed,
            "credits_needed": credits_needed,
            "shadow_drops_needed": shadow_drops,
            "shadow_instance": shadow_instance,
            "trace_green_equiv_needed": calyx_green,
            "calyx_instance": calyx_instance,
            "calyx_known_unavailable": calyx_known_unavailable,
            "echo_drops_needed": echo_drops,
            "echo_instance": echo_instance,
            "echo_material": echo_material,
            "material_source": "mihoyo_rpgcalc",
        }
