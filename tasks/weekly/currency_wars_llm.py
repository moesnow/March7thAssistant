"""货币战争 LLM 策略叠加层（本地独立分支，可选）。

只负责把当前可见候选与策略语料发给 OpenAI 兼容接口，返回可校验的优先顺序。
这里不操作游戏输入，也不改变原有安全过滤；网络异常、超时、限流或格式错误一律
返回 None，由调用方沿用内置策略。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from module.logger import log
from tasks.weekly import currency_wars_strategy as strategy

ADVICE_FIELDS = (
    "prefer_characters",
    "prefer_choices",
    "prefer_supplies",
    "prefer_halos",
    "prefer_emblems",
    "prefer_equip",
)
FIELD_LIMIT = 8
CANDIDATE_LIMIT = 12
REASON_LIMIT = 160
DEFAULT_TIMEOUT = 6.0
DEFAULT_MIN_INTERVAL = 8.0
DEFAULT_COOLDOWN = 30.0
DEFAULT_CACHE_TTL = 45.0

_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, "Advice"]] = {}
_LAST_CALL_AT: float | None = None
_COOLDOWN_UNTIL: float = 0.0
_ENV_CACHE: dict[str, tuple[int, int, tuple[tuple[str, str], ...]]] = {}
_NOW = time.monotonic

SYSTEM_PROMPT = """你是《崩坏：星穹铁道》货币战争模式的辅助决策器。
根据用户给出的当前状态、可见候选列表和策略语料，给出“叠加在现有策略之上的优先顺序”。
你只做排序建议，不执行操作，不创造候选列表之外的名称，不给出绕过安全规则的选项。
只输出一个严格 JSON 对象，不要输出 Markdown 或解释文字。
字段固定为：
{"prefer_characters":[],"prefer_choices":[],"prefer_supplies":[],"prefer_halos":[],"prefer_emblems":[],"prefer_equip":[],"reason":""}
每个字段都是按优先级从高到低的字符串数组，只能从对应的可见候选中选择。
没有偏好时返回空数组；reason 用一句话说明主要理由（不超过80字）。"""


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout: float = DEFAULT_TIMEOUT
    min_interval: float = DEFAULT_MIN_INTERVAL
    cooldown: float = DEFAULT_COOLDOWN
    cache_ttl: float = DEFAULT_CACHE_TTL
    temperature: float = 0.1
    max_tokens: int = 400
    goal: str = ""


@dataclass(frozen=True)
class Advice:
    prefer_characters: tuple[str, ...] = ()
    prefer_choices: tuple[str, ...] = ()
    prefer_supplies: tuple[str, ...] = ()
    prefer_halos: tuple[str, ...] = ()
    prefer_emblems: tuple[str, ...] = ()
    prefer_equip: tuple[str, ...] = ()
    reason: str = ""

    def __bool__(self) -> bool:
        return any(getattr(self, field) for field in ADVICE_FIELDS)

    def as_dict(self) -> dict[str, Any]:
        data = {field: list(getattr(self, field)) for field in ADVICE_FIELDS}
        data["reason"] = self.reason
        return data


def reset_runtime() -> None:
    """清空缓存与限流状态（测试或开新局时使用）。"""
    global _LAST_CALL_AT, _COOLDOWN_UNTIL
    with _LOCK:
        _CACHE.clear()
        _LAST_CALL_AT = None
        _COOLDOWN_UNTIL = 0.0
    _ENV_CACHE.clear()


def redact(text: Any, api_key: str = "") -> str:
    result = str(text)
    if api_key:
        result = result.replace(api_key, "***")
    result = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{4,}", r"\1***", result)
    result = re.sub(r"\bsk-[A-Za-z0-9_\-]{4,}", "sk-***", result)
    result = re.sub(r"(?i)((?:api[_-]?key|authorization|access[_-]?token)\s*[:=]\s*)[^\s,;\"']+", r"\1***", result)
    result = re.sub(r"(?i)([?&](?:api_?key|key|token)=)[^&\s]+", r"\1***", result)
    return result


def _dotenv_path() -> Path | None:
    configured = os.environ.get("M7A_CW_LLM_ENV_FILE")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_file() else None
    candidates = (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env")
    seen: set[str] = set()
    for path in candidates:
        key = str(path.resolve(strict=False)).lower()
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return path
    return None


def load_env_file(path: str | Path | None = None, *, use_cache: bool = True) -> dict[str, str]:
    target = Path(path).expanduser() if path is not None else _dotenv_path()
    if target is None or not target.is_file():
        return {}
    stat = target.stat()
    key = str(target.resolve(strict=False)).lower()
    if use_cache:
        cached = _ENV_CACHE.get(key)
        if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            return dict(cached[2])
    values: dict[str, str] = {}
    try:
        lines = target.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    if use_cache:
        _ENV_CACHE[key] = (stat.st_mtime_ns, stat.st_size, tuple(values.items()))
    return values


def _read(name: str, default: str = "") -> str:
    if name in os.environ:
        return os.environ[name]
    return load_env_file().get(name, default)


def _flag(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def _number(name: str, default: float, low: float, high: float) -> float:
    raw = _read(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    if value != value or value in (float("inf"), float("-inf")):
        return default
    return max(low, min(high, value))


def _integer(name: str, default: int, low: int, high: int) -> int:
    return int(_number(name, float(default), float(low), float(high)))


def get_settings() -> Settings:
    return Settings(
        enabled=_flag(_read("M7A_CW_LLM_ENABLED", "0")),
        base_url=_read("M7A_CW_LLM_BASE_URL", "").strip(),
        api_key=_read("M7A_CW_LLM_API_KEY", "").strip(),
        model=_read("M7A_CW_LLM_MODEL", "").strip(),
        timeout=_number("M7A_CW_LLM_TIMEOUT", DEFAULT_TIMEOUT, 2.0, 30.0),
        min_interval=_number("M7A_CW_LLM_MIN_INTERVAL", DEFAULT_MIN_INTERVAL, 0.0, 300.0),
        cooldown=_number("M7A_CW_LLM_COOLDOWN", DEFAULT_COOLDOWN, 1.0, 600.0),
        cache_ttl=_number("M7A_CW_LLM_CACHE_TTL", DEFAULT_CACHE_TTL, 0.0, 600.0),
        temperature=_number("M7A_CW_LLM_TEMPERATURE", 0.1, 0.0, 2.0),
        max_tokens=_integer("M7A_CW_LLM_MAX_TOKENS", 400, 64, 2000),
        goal=_read("M7A_CW_LLM_GOAL", "").strip(),
    )


def is_enabled(settings: Settings | None = None) -> bool:
    current = settings or get_settings()
    return bool(current.enabled and current.base_url and current.model
                and current.base_url.lower().startswith(("http://", "https://")))


def chat_completions_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return f"{url}/chat/completions"
    if "/v1/" in url:
        return f"{url}/chat/completions"
    return f"{url}/v1/chat/completions"


def merge_preferences(*groups: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(name).strip() for group in groups for name in group if str(name).strip()))


def preference_rank(name: str, preferred: tuple[str, ...] | list[str]) -> int | None:
    try:
        return list(preferred).index(name)
    except ValueError:
        return None


def reorder_by_preference(items, preferred, *, name_of=lambda item: item):
    """把 preferred 中出现的条目按 LLM 顺序提到前面，其余条目保持原顺序。"""
    entries = list(items)
    preferred = tuple(preferred or ())
    if not entries or not preferred:
        return entries
    lookup: dict[str, int] = {}
    for index, item in enumerate(entries):
        lookup.setdefault(name_of(item), index)
    used: set[int] = set()
    ordered = []
    for name in preferred:
        index = lookup.get(name)
        if index is not None and index not in used:
            used.add(index)
            ordered.append(entries[index])
    ordered.extend(item for index, item in enumerate(entries) if index not in used)
    return ordered


def build_corpus(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    corpus: dict[str, Any] = {
        "core": strategy.CORE,
        "back_lead": strategy.BACK_LEAD,
        "costs": strategy.COSTS,
        "a820_costs": strategy.A820_COSTS,
        "healers": sorted(strategy.HEALERS),
        "sustain": sorted(strategy.SUSTAIN),
        "special": sorted(strategy.SPECIAL),
        "a820_endgame": sorted(strategy.A820_ENDGAME),
        "a820_unsafe_halos": sorted(strategy.A820_UNSAFE_HALOS),
        "a820_environments": strategy.A820_ENVIRONMENT_SCORES,
        "a820_late_recruits": {name: list(value) for name, value in strategy.A820_LATE_RECRUITS.items()},
        "strategy_names": strategy.STRATEGY_NAMES,
        "lineups": {
            name: {
                "cores": list(lineup.cores),
                "front": list(lineup.front),
                "back": list(lineup.back),
                "halos": list(lineup.halos),
                "emblems": list(lineup.emblems),
                "a820": lineup.a820,
            }
            for name, lineup in strategy.LINEUPS.items()
        },
    }
    if extra:
        corpus.update(extra)
    return corpus


def _normalize_candidates(candidates) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates or ():
        if isinstance(candidate, str):
            name = candidate.strip()
            detail: dict[str, Any] = {"name": name}
        elif isinstance(candidate, dict):
            name = str(candidate.get("name", "")).strip()
            detail = dict(candidate)
            detail["name"] = name
        else:
            continue
        if not name or name in seen or len(name) > 60 or "\n" in name or "\r" in name:
            continue
        seen.add(name)
        result.append(detail)
        if len(result) >= CANDIDATE_LIMIT:
            break
    return result


def _normalize_allowed(allowed, candidates: list[dict[str, Any]]) -> dict[str, tuple[str, ...]]:
    names = tuple(item["name"] for item in candidates)
    visible = set(names)
    if allowed is None:
        return {"prefer_choices": names}
    result: dict[str, tuple[str, ...]] = {}
    for field in ADVICE_FIELDS:
        raw = allowed.get(field) if isinstance(allowed, dict) else None
        if raw is None:
            result[field] = ()
            continue
        if isinstance(raw, str):
            raw = (raw,)
        result[field] = tuple(
            name for name in merge_preferences(
                [entry.strip() for entry in raw if isinstance(entry, str) and entry.strip()]
            ) if name in visible
        )
    return result


def parse_advice(payload: Any, allowed: dict[str, tuple[str, ...]] | None = None, *,
                 api_key: str = "") -> Advice:
    if not isinstance(payload, dict):
        raise ValueError("根节点不是 JSON 对象")
    result: dict[str, tuple[str, ...]] = {}
    for field in ADVICE_FIELDS:
        raw = payload.get(field)
        allowed_names = allowed.get(field, ()) if isinstance(allowed, dict) else None
        values: list[str] = []
        if isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, str):
                    continue
                name = entry.strip()
                if not name or len(name) > 60 or "\n" in name or "\r" in name:
                    continue
                if allowed_names is not None and name not in allowed_names:
                    continue
                if name not in values:
                    values.append(name)
                if len(values) >= FIELD_LIMIT:
                    break
        result[field] = tuple(values)
    reason = payload.get("reason", "")
    if not isinstance(reason, str):
        reason = ""
    reason = re.sub(r"\s+", " ", redact(reason, api_key)).strip()[:REASON_LIMIT]
    return Advice(reason=reason, **result)


def _extract_content(response: Any) -> str:
    if isinstance(response, str):
        if not response.strip():
            raise ValueError("接口返回空内容")
        return response
    if not isinstance(response, dict):
        raise ValueError("接口返回不是 JSON 对象")
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("接口返回缺少 choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("接口返回缺少 message.content")
    return content


def _extract_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("接口输出不是 JSON")
        data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("接口输出根节点不是 JSON 对象")
    return data


def _http_post_json(url: str, payload: dict[str, Any], *, api_key: str, timeout: float) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(2_000_000)
    return json.loads(raw.decode("utf-8"))


def _build_payload(decision: str, state: dict[str, Any], candidates: list[dict[str, Any]],
                   allowed: dict[str, tuple[str, ...]], corpus: dict[str, Any],
                   settings: Settings) -> dict[str, Any]:
    user_data = {
        "decision": decision,
        "goal": settings.goal or "在保证阵容成型和生存的前提下，选择当前最有价值的选项。",
        "allowed": {field: list(values) for field, values in allowed.items() if values},
        "candidates": candidates,
        "state": state,
        "corpus": corpus,
        "rules": [
            "只能返回 allowed 中对应字段出现的候选名称。",
            "prefer_choices 用于投资/环境/综合选择；prefer_characters 用于招募、商店和主角；"
            "prefer_supplies 用于补给与装备物品；prefer_halos 用于主角光环；prefer_emblems 用于星徽。",
            "已有安全过滤和禁用规则不可被覆盖，不要推荐不在候选中的名称。",
        ],
    }
    return {
        "model": settings.model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_data, ensure_ascii=False, separators=(",", ":"))},
        ],
        "temperature": settings.temperature,
        "max_tokens": settings.max_tokens,
        "stream": False,
    }


def advise(decision: str, *, state: dict[str, Any] | None, candidates,
           allowed: dict[str, tuple[str, ...]] | None = None,
           corpus: dict[str, Any] | None = None) -> Advice | None:
    """请求一次 LLM 叠加建议；失败、冷却或未启用时返回 None。"""
    global _LAST_CALL_AT, _COOLDOWN_UNTIL
    settings = get_settings()
    if not is_enabled(settings):
        return None
    normalized = _normalize_candidates(candidates)
    if not normalized:
        return None
    allowed_map = _normalize_allowed(allowed, normalized)
    if not any(allowed_map.values()):
        return None
    corpus_data = corpus if corpus is not None else build_corpus()
    key_source = json.dumps(
        {"decision": decision, "state": state or {}, "candidates": normalized,
         "allowed": allowed_map, "model": settings.model, "goal": settings.goal},
        ensure_ascii=False, sort_keys=True, default=str,
    )
    cache_key = hashlib.sha256(key_source.encode("utf-8")).hexdigest()
    now = _NOW()
    with _LOCK:
        cached = _CACHE.get(cache_key)
        if cached is not None and now < cached[0]:
            return cached[1]
        if now < _COOLDOWN_UNTIL:
            return None
        if _LAST_CALL_AT is not None and now - _LAST_CALL_AT < settings.min_interval:
            return None
        _LAST_CALL_AT = now
    try:
        payload = _build_payload(decision, state or {}, normalized, allowed_map, corpus_data, settings)
        response = _http_post_json(
            chat_completions_url(settings.base_url), payload,
            api_key=settings.api_key, timeout=settings.timeout,
        )
        content = _extract_content(response)
        data = _extract_json(content)
        advice = parse_advice(data, allowed_map, api_key=settings.api_key)
    except Exception as error:  # noqa: BLE001 - 叠加层不能中断游戏流程
        with _LOCK:
            _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, _NOW() + settings.cooldown)
        message = redact(f"{type(error).__name__}: {error}", settings.api_key)
        log.warning(f"货币战争LLM决策已跳过（{decision}）：{message[:200]}")
        return None
    with _LOCK:
        if settings.cache_ttl > 0:
            if len(_CACHE) > 512:
                expired = [key for key, (expires, _) in _CACHE.items() if expires <= now]
                for key in expired:
                    _CACHE.pop(key, None)
                if len(_CACHE) > 512:
                    _CACHE.clear()
            _CACHE[cache_key] = (now + settings.cache_ttl, advice)
    log.debug(f"货币战争LLM决策[{decision}]：{advice.as_dict()}")
    return advice
