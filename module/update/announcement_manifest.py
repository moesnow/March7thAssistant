"""面向全量或特定版本/平台用户的公告清单解析、定向匹配与 Release 隐藏注释工具。

仅依赖 Python 标准库（运行版本区间比较时复用 ``utils.version.Version``，未导入时退化为内置解析），
既可供发版与同步 CI（ubuntu-latest 系统 python3）直接执行，也可供桌面端公告与日志清洗模块导入。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import re
import sys
from typing import Iterable, Sequence
from urllib.parse import urlsplit


ANNOUNCEMENTS_SCHEMA_VERSION = 1
ANNOUNCEMENTS_MARKER = "m7a:announcements"

MAX_ANNOUNCEMENTS_JSON_BYTES = 16 * 1024
MAX_ANNOUNCEMENTS_ITEMS = 32
MAX_TITLE_CHARS = 120
MAX_CONTENT_CHARS = 4000
MAX_URL_CHARS = 1024
MAX_LABEL_CHARS = 64
# Mirror酱后端对 release_note 上限为 25,000 runes（超限静默截断），留出安全余量。
MAX_RELEASE_BODY_RUNES = 24_000

VALID_LEVELS = frozenset({"info", "warning", "critical"})
VALID_DISMISS_MODES = frozenset({"once", "daily", "always"})
VALID_PLATFORMS = frozenset({"windows", "macos", "linux", "android"})
VALID_PACKAGES = frozenset({"frozen", "source", "macos_bundle"})
VALID_CHANNELS = frozenset({"stable", "beta"})
VALID_IMAGE_TYPES = frozenset({"qrCode", "normal"})

KNOWN_TARGET_KEYS = frozenset({"platforms", "packages", "versions"})
KNOWN_VERSION_TARGET_KEYS = frozenset({"min", "max", "exact", "exclude", "channel"})

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_VERSION_RE = re.compile(
    r"^[vV]?(\d+(?:\.\d+)*)(?:[-.]?(alpha|beta|rc)[-.]?(\d+))?$",
    re.IGNORECASE,
)
_PRE_ORDER = {"alpha": 1, "beta": 2, "rc": 3}

_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(ANNOUNCEMENTS_MARKER) + r"(?:\s+(.*?))?\s*-->",
    re.DOTALL,
)
_STANDALONE_LINE_RE = re.compile(
    r"(?:(?P<leading>\r?\n)[ \t]*<!--\s*" + re.escape(ANNOUNCEMENTS_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?=\r?\n|$)"
    r"|^[ \t]*<!--\s*" + re.escape(ANNOUNCEMENTS_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?:\r?\n|$))",
    re.DOTALL | re.MULTILINE,
)
_INLINE_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(ANNOUNCEMENTS_MARKER) + r"(?:\s+.*?)?\s*-->",
    re.DOTALL,
)
_HIDDEN_BLOCK_RE = re.compile(r"<!--\s*m7a:hide\s*-->.*?<!--\s*/m7a:hide\s*-->", re.DOTALL)
_HIDE_CLOSE_RE = re.compile(r"<!--\s*/m7a:hide\s*-->")


@dataclass(frozen=True)
class ParsedVersion:
    """轻量语义版本比较，与 utils.version.Version 保持同一排序规则且不依赖外部库。"""

    numbers: tuple[int, ...]
    prerelease: tuple[int, int] | None = None  # (kind_rank, num); None 表示正式版

    @property
    def is_prerelease(self) -> bool:
        return self.prerelease is not None

    def _key(self, pad: int) -> tuple[tuple[int, ...], int, tuple[int, int]]:
        padded = self.numbers + (0,) * max(0, pad - len(self.numbers))
        if self.prerelease is None:
            return (padded, 1, (0, 0))
        return (padded, 0, self.prerelease)

    def _compare(self, other: ParsedVersion) -> int:
        pad = max(len(self.numbers), len(other.numbers))
        left = self._key(pad)
        right = other._key(pad)
        return (left > right) - (left < right)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self._compare(other) == 0

    def __lt__(self, other: ParsedVersion) -> bool:
        return self._compare(other) < 0

    def __le__(self, other: ParsedVersion) -> bool:
        return self._compare(other) <= 0

    def __gt__(self, other: ParsedVersion) -> bool:
        return self._compare(other) > 0

    def __ge__(self, other: ParsedVersion) -> bool:
        return self._compare(other) >= 0


def parse_version(raw: str) -> ParsedVersion:
    text = raw.strip()
    match = _VERSION_RE.fullmatch(text)
    if not match:
        raise ValueError(f"无效的版本号：{raw!r}")
    numbers = tuple(int(part) for part in match.group(1).split("."))
    pre_kind = match.group(2)
    pre_num = match.group(3)
    prerelease = (_PRE_ORDER[pre_kind.lower()], int(pre_num)) if pre_kind else None
    return ParsedVersion(numbers=numbers, prerelease=prerelease)


def parse_iso_datetime(value: str) -> datetime.datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def is_allowed_https_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or len(cleaned) > MAX_URL_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        return False
    parts = urlsplit(cleaned)
    return parts.scheme.lower() == "https" and bool(parts.netloc) and not any(c.isspace() for c in parts.netloc)


@dataclass(frozen=True)
class AnnouncementAction:
    label: str
    url: str

    def to_dict(self) -> dict[str, str]:
        return {"label": self.label, "url": self.url}


@dataclass(frozen=True)
class AnnouncementImage:
    type: str  # "qrCode" | "normal"
    url: str

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type, "url": self.url}


@dataclass(frozen=True)
class AnnouncementItem:
    """单条公告定义；``target`` 原样保留字典以便未知定向键按 fail-closed 安全跳过。"""

    id: str
    title: str
    content: str
    level: str = "info"
    priority: int = 0
    dismiss: str = "once"
    starts_at: str | None = None
    expires_at: str | None = None
    action: AnnouncementAction | None = None
    image: AnnouncementImage | None = None
    target: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "content": self.content,
        }
        if self.level != "info":
            out["level"] = self.level
        if self.priority != 0:
            out["priority"] = self.priority
        if self.dismiss != "once":
            out["dismiss"] = self.dismiss
        if self.starts_at is not None:
            out["starts_at"] = self.starts_at
        if self.expires_at is not None:
            out["expires_at"] = self.expires_at
        if self.action is not None:
            out["action"] = self.action.to_dict()
        if self.image is not None:
            out["image"] = self.image.to_dict()
        if self.target:
            out["target"] = self.target
        return out


@dataclass(frozen=True)
class AnnouncementsManifest:
    version: int
    items: tuple[AnnouncementItem, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "v": self.version,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class AnnouncementContext:
    """当前客户端运行环境，用于精准匹配定向公告。"""

    version: str
    platform: str          # "windows" | "macos" | "linux" | "android"
    package: str           # "frozen" | "source" | "macos_bundle"
    channel: str | None = None  # None 时自动按 version 是否预发布推断
    now: datetime.datetime | None = None


def _validate_id(value: object) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value) or "--" in value:
        raise ValueError(f"无效的公告 ID：{value!r}")
    return value


def _validate_text(value: object, *, label: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"无效的公告 {label}：{value!r}")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len:
        raise ValueError(f"无效的公告 {label} 长度")
    return cleaned


def _validate_optional_time(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"无效的 {label}：{value!r}")
    cleaned = value.strip()
    if not cleaned:
        return None
    parse_iso_datetime(cleaned)
    return cleaned


def _parse_action(raw: object) -> AnnouncementAction | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("公告 action 必须为对象")
    label = _validate_text(raw.get("label"), label="action.label", max_len=MAX_LABEL_CHARS)
    url = raw.get("url")
    if not isinstance(url, str) or not is_allowed_https_url(url):
        raise ValueError(f"公告 action.url 必须为合法的 https 链接：{url!r}")
    return AnnouncementAction(label=label, url=url.strip())


def _parse_image(raw: object) -> AnnouncementImage | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("公告 image 必须为对象")
    img_type = raw.get("type")
    if not isinstance(img_type, str) or img_type not in VALID_IMAGE_TYPES:
        raise ValueError(f"不支持的公告图片类型：{img_type!r}")
    url = raw.get("url")
    if not isinstance(url, str):
        raise ValueError("公告 image.url 必须为字符串")
    cleaned = url.strip()
    if img_type == "normal":
        if not is_allowed_https_url(cleaned):
            raise ValueError(f"外链公告图片必须为合法的 https 链接：{url!r}")
    else:
        if not cleaned or len(cleaned) > MAX_URL_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
            raise ValueError(f"无效的二维码内容：{url!r}")
    return AnnouncementImage(type=img_type, url=cleaned)


def _validate_target_dict(raw: object, *, strict_keys: bool) -> dict[str, object] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("公告 target 必须为对象")
    if not raw:
        return None

    normalized: dict[str, object] = {}
    for key, val in raw.items():
        if not isinstance(key, str):
            raise ValueError("公告 target 键必须为字符串")
        if key not in KNOWN_TARGET_KEYS:
            if strict_keys:
                raise ValueError(f"不支持的公告定向字段：{key!r}")
            # 消费端保留未知字段，后续匹配时按 fail-closed 返回不匹配。
            normalized[key] = val
            continue
        if key == "platforms":
            if not isinstance(val, list) or not val or not all(isinstance(p, str) and p in VALID_PLATFORMS for p in val):
                raise ValueError(f"无效的 target.platforms：{val!r}")
            normalized["platforms"] = list(dict.fromkeys(val))
        elif key == "packages":
            if not isinstance(val, list) or not val or not all(isinstance(p, str) and p in VALID_PACKAGES for p in val):
                raise ValueError(f"无效的 target.packages：{val!r}")
            normalized["packages"] = list(dict.fromkeys(val))
        elif key == "versions":
            if not isinstance(val, dict) or not val:
                raise ValueError(f"无效的 target.versions：{val!r}")
            ver_norm: dict[str, object] = {}
            for vkey, vval in val.items():
                if vkey not in KNOWN_VERSION_TARGET_KEYS:
                    if strict_keys:
                        raise ValueError(f"不支持的版本定向字段：{vkey!r}")
                    ver_norm[vkey] = vval
                    continue
                if vkey in ("min", "max"):
                    if not isinstance(vval, str):
                        raise ValueError(f"无效的 target.versions.{vkey}：{vval!r}")
                    parse_version(vval)
                    ver_norm[vkey] = vval.strip()
                elif vkey in ("exact", "exclude"):
                    if not isinstance(vval, list) or not vval or not all(isinstance(x, str) for x in vval):
                        raise ValueError(f"无效的 target.versions.{vkey}：{vval!r}")
                    for item in vval:
                        parse_version(item)
                    ver_norm[vkey] = [x.strip() for x in dict.fromkeys(vval)]
                elif vkey == "channel":
                    if not isinstance(vval, str) or vval not in VALID_CHANNELS:
                        raise ValueError(f"无效的 target.versions.channel：{vval!r}")
                    ver_norm["channel"] = vval
            if "min" in ver_norm and "max" in ver_norm:
                if parse_version(str(ver_norm["min"])) > parse_version(str(ver_norm["max"])):
                    raise ValueError("target.versions.min 不能大于 max")
            normalized["versions"] = ver_norm
    return normalized


def parse_announcement_item(raw: object, *, strict_keys: bool = False) -> AnnouncementItem:
    if not isinstance(raw, dict):
        raise ValueError("公告条目必须为对象")
    item_id = _validate_id(raw.get("id"))
    title = _validate_text(raw.get("title"), label="title", max_len=MAX_TITLE_CHARS)
    content = _validate_text(raw.get("content"), label="content", max_len=MAX_CONTENT_CHARS)

    raw_level = raw.get("level", "info")
    if not isinstance(raw_level, str) or raw_level not in VALID_LEVELS:
        raise ValueError(f"无效的公告级别：{raw_level!r}")

    raw_priority = raw.get("priority", 0)
    if isinstance(raw_priority, bool) or not isinstance(raw_priority, int):
        raise ValueError(f"无效的公告优先级：{raw_priority!r}")

    raw_dismiss = raw.get("dismiss", "once")
    if not isinstance(raw_dismiss, str) or raw_dismiss not in VALID_DISMISS_MODES:
        raise ValueError(f"无效的公告已读策略：{raw_dismiss!r}")

    starts_at = _validate_optional_time(raw.get("starts_at"), label="starts_at")
    expires_at = _validate_optional_time(raw.get("expires_at"), label="expires_at")
    if starts_at and expires_at and parse_iso_datetime(starts_at) >= parse_iso_datetime(expires_at):
        raise ValueError("公告 starts_at 必须早于 expires_at")

    action = _parse_action(raw.get("action"))
    image = _parse_image(raw.get("image"))
    target = _validate_target_dict(raw.get("target"), strict_keys=strict_keys)

    return AnnouncementItem(
        id=item_id,
        title=title,
        content=content,
        level=raw_level,
        priority=raw_priority,
        dismiss=raw_dismiss,
        starts_at=starts_at,
        expires_at=expires_at,
        action=action,
        image=image,
        target=target,
    )


def parse_announcements_list(raw: object, *, strict_keys: bool = False) -> list[AnnouncementItem]:
    """解析公告 JSON 列表（兼容消费端对单条未来扩展公告的容错）。"""
    if not isinstance(raw, list) or len(raw) > MAX_ANNOUNCEMENTS_ITEMS:
        raise ValueError("公告列表格式或数量无效")
    items: list[AnnouncementItem] = []
    seen_ids: set[str] = set()
    for entry in raw:
        try:
            item = parse_announcement_item(entry, strict_keys=strict_keys)
        except ValueError:
            if strict_keys:
                raise
            # 消费端忽略单条未知/格式不兼容条目，避免阻塞其他有效公告。
            continue
        if item.id in seen_ids:
            if strict_keys:
                raise ValueError(f"存在重复的公告 ID：{item.id}")
            continue
        seen_ids.add(item.id)
        items.append(item)
    return items


def build_announcements_manifest(
    raw_entries: Iterable[object],
    *,
    now: datetime.datetime | None = None,
    include_expired: bool = False,
) -> AnnouncementsManifest:
    """从仓库 announcements.json 构造用于嵌入 Release 的公告清单（默认剔除已过期条目）。"""
    ref_now = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=datetime.timezone.utc)

    parsed = parse_announcements_list(list(raw_entries), strict_keys=True)
    active: list[AnnouncementItem] = []
    for item in parsed:
        if not include_expired and item.expires_at is not None:
            if parse_iso_datetime(item.expires_at) <= ref_now:
                continue
        active.append(item)
    return AnnouncementsManifest(version=ANNOUNCEMENTS_SCHEMA_VERSION, items=tuple(active))


def load_announcements_manifest(
    announcements_path: Path | str,
    *,
    now: datetime.datetime | None = None,
    include_expired: bool = False,
) -> AnnouncementsManifest:
    path = Path(announcements_path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到公告配置文件：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("公告 JSON 根节点必须为数组")
    return build_announcements_manifest(data, now=now, include_expired=include_expired)


def format_announcements_comment(manifest: AnnouncementsManifest) -> str:
    if isinstance(manifest.version, bool) or manifest.version != ANNOUNCEMENTS_SCHEMA_VERSION:
        raise ValueError(f"不支持的公告清单版本：{manifest.version!r}")
    if len(manifest.items) > MAX_ANNOUNCEMENTS_ITEMS:
        raise ValueError("公告条目数量超出上限")
    encoded = json.dumps(manifest.to_dict(), ensure_ascii=True, separators=(",", ":"))
    encoded = encoded.replace("<", r"\u003c").replace(">", r"\u003e").replace("--", r"\u002d\u002d")
    if len(encoded.encode("ascii")) > MAX_ANNOUNCEMENTS_JSON_BYTES:
        raise ValueError("公告隐藏清单超出最大字节限制")
    if "--" in encoded or "\n" in encoded or "\r" in encoded:
        raise ValueError("公告隐藏清单包含非法的 HTML 注释序列")
    return f"<!-- {ANNOUNCEMENTS_MARKER} {encoded} -->"


def strip_announcements_comments(text: str) -> str:
    if not text or ANNOUNCEMENTS_MARKER not in text:
        return text
    cleaned = _STANDALONE_LINE_RE.sub("", text)
    cleaned = _INLINE_COMMENT_RE.sub("", cleaned)
    return cleaned


def embed_announcements_comment(
    body: str,
    manifest: AnnouncementsManifest,
    *,
    max_body_runes: int = MAX_RELEASE_BODY_RUNES,
) -> str:
    """将生效公告以隐藏注释幂等嵌入 Release 正文；无生效公告时自动清理旧注释并保持零字节开销。"""
    cleaned = strip_announcements_comments(body)
    if not manifest.items:
        return cleaned

    comment = format_announcements_comment(manifest)
    eol = "\r\n" if "\r\n" in cleaned else "\n"

    hide_blocks = list(_HIDDEN_BLOCK_RE.finditer(cleaned))
    if hide_blocks:
        last_block = hide_blocks[-1]
        close_match = _HIDE_CLOSE_RE.search(cleaned, last_block.start(), last_block.end())
        if close_match is not None:
            before = cleaned[:close_match.start()]
            after = cleaned[close_match.start():]
            prefix = "" if (not before or before.endswith("\n")) else eol
            result = f"{before}{prefix}{comment}{eol}{after}"
        else:
            trimmed = cleaned.rstrip("\r\n")
            result = f"{trimmed}{eol}{eol}{comment}" if trimmed else comment
    else:
        trimmed = cleaned.rstrip("\r\n")
        result = f"{trimmed}{eol}{eol}{comment}" if trimmed else comment

    if len(result) > max_body_runes:
        raise ValueError(
            f"附加公告注释后更新日志长度为 {len(result)} 字符，超出安全上限 {max_body_runes} 字符"
        )
    return result


def parse_announcements_comment(body: str) -> list[AnnouncementItem] | None:
    """从 Release / Mirror酱 更新日志解析隐藏公告注释。

    - 未包含公告注释时返回 ``[]``（表示当前无公告，属于正常状态）；
    - 包含注释但数量异常、超长或结构损坏时返回 ``None``。
    """
    if not isinstance(body, str):
        return None
    if ANNOUNCEMENTS_MARKER not in body:
        return []

    matches = list(_COMMENT_RE.finditer(body))
    if len(matches) != 1:
        return None

    raw_payload = (matches[0].group(1) or "").strip()
    if not raw_payload or len(raw_payload.encode("utf-8")) > MAX_ANNOUNCEMENTS_JSON_BYTES:
        return None
    if "--" in raw_payload:
        return None

    try:
        data = json.loads(raw_payload)
    except ValueError:
        return None

    if not isinstance(data, dict):
        return None

    version = data.get("v")
    if isinstance(version, bool) or version != ANNOUNCEMENTS_SCHEMA_VERSION:
        return None

    try:
        return parse_announcements_list(data.get("items"), strict_keys=False)
    except ValueError:
        return None


def matches_announcement_target(target: dict[str, object] | None, ctx: AnnouncementContext) -> bool:
    """按 fail-closed 原则判断当前环境是否命中公告定向规则。"""
    if not target:
        return True
    if not isinstance(target, dict):
        return False

    # 未知定向字段一律判定不匹配，避免旧客户端把未来定向公告误弹给无关用户。
    if any(key not in KNOWN_TARGET_KEYS for key in target):
        return False

    platforms = target.get("platforms")
    if platforms is not None:
        if not isinstance(platforms, list) or ctx.platform not in platforms:
            return False

    packages = target.get("packages")
    if packages is not None:
        if not isinstance(packages, list) or ctx.package not in packages:
            return False

    versions = target.get("versions")
    if versions is not None:
        if not isinstance(versions, dict) or not versions:
            return False
        if any(key not in KNOWN_VERSION_TARGET_KEYS for key in versions):
            return False
        try:
            current_ver = parse_version(ctx.version)
        except ValueError:
            return False

        expected_channel = versions.get("channel")
        if expected_channel is not None:
            actual_channel = ctx.channel or ("beta" if current_ver.is_prerelease else "stable")
            if actual_channel != expected_channel:
                return False

        min_ver = versions.get("min")
        if min_ver is not None:
            try:
                if current_ver < parse_version(str(min_ver)):
                    return False
            except ValueError:
                return False

        max_ver = versions.get("max")
        if max_ver is not None:
            try:
                if current_ver > parse_version(str(max_ver)):
                    return False
            except ValueError:
                return False

        exact = versions.get("exact")
        if exact is not None:
            if not isinstance(exact, list):
                return False
            try:
                if not any(current_ver == parse_version(str(v)) for v in exact):
                    return False
            except ValueError:
                return False

        exclude = versions.get("exclude")
        if exclude is not None:
            if not isinstance(exclude, list):
                return False
            try:
                if any(current_ver == parse_version(str(v)) for v in exclude):
                    return False
            except ValueError:
                return False

    return True


def is_announcement_dismissed(
    item: AnnouncementItem,
    dismissed_records: dict[str, float] | None,
    now: datetime.datetime,
) -> bool:
    if item.dismiss == "always" or not dismissed_records:
        return False
    seen_at = dismissed_records.get(item.id)
    if not isinstance(seen_at, (int, float)):
        return False
    if item.dismiss == "once":
        return True
    if item.dismiss == "daily":
        elapsed = now.timestamp() - float(seen_at)
        return 0 <= elapsed < 86_400
    return True


def select_announcement(
    items: Sequence[AnnouncementItem],
    ctx: AnnouncementContext,
    dismissed_records: dict[str, float] | None = None,
) -> AnnouncementItem | None:
    """筛选命中的生效未读公告，按 priority 降序返回最高优先级的一条。"""
    ref_now = ctx.now if ctx.now is not None else datetime.datetime.now(datetime.timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=datetime.timezone.utc)

    matched: list[tuple[int, int, AnnouncementItem]] = []
    for index, item in enumerate(items):
        if item.starts_at is not None and ref_now < parse_iso_datetime(item.starts_at):
            continue
        if item.expires_at is not None and ref_now >= parse_iso_datetime(item.expires_at):
            continue
        if not matches_announcement_target(item.target, ctx):
            continue
        if is_announcement_dismissed(item, dismissed_records, ref_now):
            continue
        matched.append((-item.priority, index, item))

    if not matched:
        return None
    matched.sort(key=lambda row: (row[0], row[1]))
    return matched[0][2]


def verify_release_announcements_payload(
    release: dict[str, object],
    expected_manifest: AnnouncementsManifest,
    *,
    max_body_runes: int = MAX_RELEASE_BODY_RUNES,
) -> AnnouncementsManifest:
    if not isinstance(release, dict):
        raise ValueError("Release 响应不是 JSON 对象")
    body = release.get("body")
    if not isinstance(body, str):
        raise ValueError("Release 更新日志字段缺失")
    if len(body) > max_body_runes:
        raise ValueError(
            f"Release 更新日志长度为 {len(body)} 字符，超出 Mirror酱 同步安全上限 {max_body_runes}"
        )

    raw_matches = list(_COMMENT_RE.finditer(body))
    if not expected_manifest.items:
        if raw_matches:
            raise ValueError("当前无生效公告，Release 正文中不应残留公告隐藏注释")
        return expected_manifest

    if len(raw_matches) != 1:
        raise ValueError(f"Release 更新日志中的公告注释数量异常：{len(raw_matches)}")
    raw_comment = raw_matches[0].group(0)
    if "\n" in raw_comment or "\r" in raw_comment:
        raise ValueError("隐藏公告注释必须为单行，避免被 Markdown 渲染器拆断")

    parsed = parse_announcements_comment(body)
    if parsed is None or tuple(parsed) != expected_manifest.items:
        raise ValueError("Release 中的隐藏公告注释与期望清单不一致")

    cleaned_hide = _HIDDEN_BLOCK_RE.sub("", body)
    cleaned_full = strip_announcements_comments(cleaned_hide)
    checks = [("剥离隐藏块与公告注释后", cleaned_full)]
    if _HIDDEN_BLOCK_RE.search(body):
        checks.append(("旧版仅剥离 m7a:hide 块后", cleaned_hide))
    for label, text in checks:
        if ANNOUNCEMENTS_MARKER in text:
            raise ValueError(f"{label}仍残留公告注释标记")

    return expected_manifest


def _parse_now_arg(raw: str | None) -> datetime.datetime | None:
    if not raw:
        return None
    return parse_iso_datetime(raw)


def _cmd_attach(args: argparse.Namespace) -> int:
    body_path = Path(args.body)
    output_path = Path(args.output)
    body = body_path.read_text(encoding="utf-8")
    manifest = load_announcements_manifest(args.announcements, now=_parse_now_arg(args.now))
    updated = embed_announcements_comment(body, manifest)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(updated, encoding="utf-8")

    parsed = parse_announcements_comment(output_path.read_text(encoding="utf-8"))
    if parsed is None or tuple(parsed) != manifest.items:
        raise RuntimeError("附加公告注释后的往返解析结果不一致")

    if manifest.items:
        print(f"已写入隐藏公告注释：共 {len(manifest.items)} 条生效公告，正文总长度 {len(updated)} 字符")
    else:
        print(f"当前无生效公告，已确保正文不含公告注释（正文总长度 {len(updated)} 字符）")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    if args.release_json == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.release_json).read_text(encoding="utf-8")
    release = json.loads(raw)
    expected = load_announcements_manifest(args.announcements, now=_parse_now_arg(args.now))
    verify_release_announcements_payload(release, expected)
    print(f"已校验 Release 隐藏公告注释：共 {len(expected.items)} 条生效公告全部匹配")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    manifest = load_announcements_manifest(args.announcements, include_expired=True)
    print(f"公告配置校验通过：共 {len(manifest.items)} 条记录")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验与同步 GitHub Release 隐藏公告注释")
    subparsers = parser.add_subparsers(dest="command", required=True)

    attach_parser = subparsers.add_parser("attach", help="将生效公告以隐藏注释附加到更新日志")
    attach_parser.add_argument("--announcements", required=True, help="公告 JSON 文件路径")
    attach_parser.add_argument("--body", required=True, help="原始更新日志 Markdown 文件路径")
    attach_parser.add_argument("--output", required=True, help="输出文件路径")
    attach_parser.add_argument("--now", default="", help="可选 ISO-8601 参考时间（默认当前 UTC）")
    attach_parser.set_defaults(handler=_cmd_attach)

    verify_parser = subparsers.add_parser("verify", help="校验 GitHub Release JSON 中的隐藏公告注释")
    verify_parser.add_argument("--announcements", required=True, help="公告 JSON 文件路径")
    verify_parser.add_argument("--release-json", default="-", help="Release JSON 文件路径，默认标准输入")
    verify_parser.add_argument("--now", default="", help="可选 ISO-8601 参考时间（默认当前 UTC）")
    verify_parser.set_defaults(handler=_cmd_verify)

    validate_parser = subparsers.add_parser("validate", help="静态校验公告 JSON 文件格式")
    validate_parser.add_argument("--announcements", required=True, help="公告 JSON 文件路径")
    validate_parser.set_defaults(handler=_cmd_validate)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    # Windows 的管道默认用系统代码页：英文系统写不出中文提示，中文系统会读错 UTF-8 的 Release JSON。
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
