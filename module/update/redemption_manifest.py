"""基于 GitHub Release 更新日志隐藏注释传递与解析兑换码列表。

仅依赖 Python 标准库，既可供发版与同步 CI（ubuntu-latest 系统 python3）直接执行，
也可供桌面端更新日志清洗与兑换码回退模块安全导入，确保生成端与解析端使用同一套契约。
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


REDEMPTION_CODES_SCHEMA_VERSION = 1
REDEMPTION_CODES_MARKER = "m7a:redemption-codes"

MAX_REDEMPTION_JSON_BYTES = 16 * 1024
MAX_REDEMPTION_ENTRIES = 128
MAX_CODE_CHARS = 128
# Mirror酱后端对 release_note 上限为 25,000 runes（超限静默截断），留出安全余量。
MAX_RELEASE_BODY_RUNES = 24_000

_SERVER_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(REDEMPTION_CODES_MARKER) + r"(?:\s+(.*?))?\s*-->",
    re.DOTALL,
)
_STANDALONE_LINE_RE = re.compile(
    r"(?:(?P<leading>\r?\n)[ \t]*<!--\s*" + re.escape(REDEMPTION_CODES_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?=\r?\n|$)"
    r"|^[ \t]*<!--\s*" + re.escape(REDEMPTION_CODES_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?:\r?\n|$))",
    re.DOTALL | re.MULTILINE,
)
_INLINE_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(REDEMPTION_CODES_MARKER) + r"(?:\s+.*?)?\s*-->",
    re.DOTALL,
)
_HIDDEN_BLOCK_RE = re.compile(r"<!--\s*m7a:hide\s*-->.*?<!--\s*/m7a:hide\s*-->", re.DOTALL)
_HIDE_CLOSE_RE = re.compile(r"<!--\s*/m7a:hide\s*-->")


@dataclass(frozen=True)
class RedemptionCodeEntry:
    """单条兑换码元数据。"""

    server: str
    code: str
    expires_at: str | None = None

    def to_compact_dict(self) -> dict[str, object]:
        item: dict[str, object] = {"s": self.server, "c": self.code}
        if self.expires_at is not None:
            item["e"] = self.expires_at
        return item

    def to_standard_dict(self) -> dict[str, str | None]:
        return {
            "server": self.server,
            "expires_at": self.expires_at,
            "code": self.code,
        }


@dataclass(frozen=True)
class RedemptionCodesManifest:
    """附加在 GitHub Release 更新日志中的机器可读兑换码清单。"""

    version: int
    codes: tuple[RedemptionCodeEntry, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "v": self.version,
            "codes": [entry.to_compact_dict() for entry in self.codes],
        }

    def to_standard_entries(self) -> list[dict[str, str | None]]:
        return [entry.to_standard_dict() for entry in self.codes]


def parse_iso_datetime(value: str) -> datetime.datetime:
    """解析 ISO-8601 时间字符串，缺省时区按 UTC 处理。"""
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _validate_server(value: object) -> str:
    if not isinstance(value, str) or not _SERVER_RE.fullmatch(value) or "--" in value:
        raise ValueError(f"无效的区服标识：{value!r}")
    return value


def _validate_code(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"无效的兑换码：{value!r}")
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_CODE_CHARS
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        raise ValueError(f"无效的兑换码：{value!r}")
    return cleaned


def _validate_expires_at(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"无效的过期时间：{value!r}")
    cleaned = value.strip()
    if not cleaned:
        return None
    parse_iso_datetime(cleaned)
    return cleaned


def _validate_manifest(manifest: RedemptionCodesManifest) -> RedemptionCodesManifest:
    if isinstance(manifest.version, bool) or manifest.version != REDEMPTION_CODES_SCHEMA_VERSION:
        raise ValueError(f"不支持的兑换码清单版本：{manifest.version!r}")
    if len(manifest.codes) > MAX_REDEMPTION_ENTRIES:
        raise ValueError(f"兑换码数量超出上限：{len(manifest.codes)}")
    seen: set[tuple[str, str]] = set()
    for entry in manifest.codes:
        _validate_server(entry.server)
        _validate_code(entry.code)
        _validate_expires_at(entry.expires_at)
        key = (entry.server, entry.code)
        if key in seen:
            raise ValueError(f"存在重复的兑换码条目：{key!r}")
        seen.add(key)
    return manifest


def build_redemption_codes_manifest(
    raw_entries: Iterable[dict[str, object]],
    *,
    now: datetime.datetime | None = None,
    include_expired: bool = False,
) -> RedemptionCodesManifest:
    """根据标准兑换码 JSON 列表构造紧凑清单（默认过滤已过期条目并按区服+兑换码去重）。"""
    ref_now = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=datetime.timezone.utc)

    entries: list[RedemptionCodeEntry] = []
    seen: set[tuple[str, str]] = set()
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise ValueError(f"兑换码条目不是对象：{raw!r}")
        server = _validate_server(raw.get("server"))
        code = _validate_code(raw.get("code"))
        expires_at = _validate_expires_at(raw.get("expires_at"))
        if not include_expired and expires_at is not None:
            if parse_iso_datetime(expires_at) <= ref_now:
                continue
        key = (server, code)
        if key in seen:
            continue
        seen.add(key)
        entries.append(RedemptionCodeEntry(server=server, code=code, expires_at=expires_at))

    return _validate_manifest(
        RedemptionCodesManifest(version=REDEMPTION_CODES_SCHEMA_VERSION, codes=tuple(entries))
    )


def load_redemption_codes_manifest(
    codes_path: Path | str,
    *,
    now: datetime.datetime | None = None,
    include_expired: bool = False,
) -> RedemptionCodesManifest:
    """从兑换码 JSON 文件读取并构造紧凑清单。"""
    path = Path(codes_path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到兑换码文件：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("兑换码 JSON 根节点必须为数组")
    return build_redemption_codes_manifest(data, now=now, include_expired=include_expired)


def format_redemption_codes_comment(manifest: RedemptionCodesManifest) -> str:
    """将兑换码清单序列化为单行、符合 HTML5 注释语法的隐藏注释。"""
    _validate_manifest(manifest)
    encoded = json.dumps(manifest.to_dict(), ensure_ascii=True, separators=(",", ":"))
    encoded = encoded.replace("<", r"\u003c").replace(">", r"\u003e").replace("--", r"\u002d\u002d")
    if len(encoded.encode("ascii")) > MAX_REDEMPTION_JSON_BYTES:
        raise ValueError("兑换码隐藏清单超出最大字节限制")
    if "--" in encoded or "\n" in encoded or "\r" in encoded:
        raise ValueError("兑换码隐藏清单包含非法的 HTML 注释序列")
    return f"<!-- {REDEMPTION_CODES_MARKER} {encoded} -->"


def strip_redemption_codes_comments(text: str) -> str:
    """移除更新日志中的隐藏兑换码注释，保留其余 Markdown 与其他隐藏注释。"""
    if not text or REDEMPTION_CODES_MARKER not in text:
        return text
    cleaned = _STANDALONE_LINE_RE.sub("", text)
    cleaned = _INLINE_COMMENT_RE.sub("", cleaned)
    return cleaned


def embed_redemption_codes_comment(
    body: str,
    manifest: RedemptionCodesManifest,
    *,
    max_body_runes: int = MAX_RELEASE_BODY_RUNES,
) -> str:
    """将兑换码隐藏注释幂等地附加到 GitHub Release 更新日志中。

    当日志包含 ``<!-- m7a:hide --> ... <!-- /m7a:hide -->`` 时，将注释置于闭合标记之前，
    不影响同块内的 ``m7a:release-manifest`` 注释；若正文超过 ``max_body_runes`` 则报错，
    防止同步到 Mirror酱 时被静默截断。
    """
    comment = format_redemption_codes_comment(manifest)
    eol = "\r\n" if "\r\n" in body else "\n"
    cleaned = strip_redemption_codes_comments(body)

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
            f"附加兑换码注释后更新日志长度为 {len(result)} 字符，超出安全上限 {max_body_runes} 字符"
        )
    return result


def parse_redemption_codes_manifest(body: str) -> RedemptionCodesManifest | None:
    """从原始 Release / Mirror酱 更新日志中解析隐藏兑换码清单。"""
    if not isinstance(body, str) or REDEMPTION_CODES_MARKER not in body:
        return None

    matches = list(_COMMENT_RE.finditer(body))
    if len(matches) != 1:
        return None

    raw_payload = (matches[0].group(1) or "").strip()
    if not raw_payload or len(raw_payload.encode("utf-8")) > MAX_REDEMPTION_JSON_BYTES:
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
    if isinstance(version, bool) or version != REDEMPTION_CODES_SCHEMA_VERSION:
        return None

    raw_codes = data.get("codes")
    if not isinstance(raw_codes, list) or len(raw_codes) > MAX_REDEMPTION_ENTRIES:
        return None

    entries: list[RedemptionCodeEntry] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_codes:
        if not isinstance(item, dict):
            return None
        try:
            server = _validate_server(item.get("s"))
            code = _validate_code(item.get("c"))
            expires_at = _validate_expires_at(item.get("e"))
        except ValueError:
            return None
        key = (server, code)
        if key in seen:
            return None
        seen.add(key)
        entries.append(RedemptionCodeEntry(server=server, code=code, expires_at=expires_at))

    return RedemptionCodesManifest(version=version, codes=tuple(entries))


def parse_redemption_codes_comment(body: str) -> list[dict[str, str | None]] | None:
    """解析更新日志中的隐藏兑换码注释，返回与 redemption_codes.json 结构一致的条目列表。"""
    manifest = parse_redemption_codes_manifest(body)
    if manifest is None:
        return None
    return manifest.to_standard_entries()


def verify_release_redemption_payload(
    release: dict[str, object],
    expected_manifest: RedemptionCodesManifest,
    *,
    max_body_runes: int = MAX_RELEASE_BODY_RUNES,
) -> RedemptionCodesManifest:
    """校验 GitHub Release 载荷中的隐藏兑换码注释与期望清单完全一致且不会泄露到展示文案。"""
    if not isinstance(release, dict):
        raise ValueError("Release 响应不是 JSON 对象")

    body = release.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("Release 更新日志为空，缺少隐藏兑换码注释")

    if len(body) > max_body_runes:
        raise ValueError(
            f"Release 更新日志长度为 {len(body)} 字符，超出 Mirror酱 同步安全上限 {max_body_runes}"
        )

    raw_matches = list(_COMMENT_RE.finditer(body))
    if len(raw_matches) != 1:
        raise ValueError(f"Release 更新日志中的兑换码注释数量异常：{len(raw_matches)}")
    raw_comment = raw_matches[0].group(0)
    if "\n" in raw_comment or "\r" in raw_comment:
        raise ValueError("隐藏兑换码注释必须为单行，避免被 Markdown 渲染器拆断")

    manifest = parse_redemption_codes_manifest(body)
    if manifest is None:
        raise ValueError("Release 更新日志中的隐藏兑换码注释解析失败或字段不合法")

    if manifest != expected_manifest:
        raise ValueError(
            f"Release 中的隐藏兑换码清单与期望不一致"
            f"（实际 {len(manifest.codes)} 条，期望 {len(expected_manifest.codes)} 条）"
        )

    cleaned_hide = _HIDDEN_BLOCK_RE.sub("", body)
    cleaned_full = strip_redemption_codes_comments(cleaned_hide)
    checks = [("剥离隐藏块与兑换码注释后", cleaned_full)]
    if _HIDDEN_BLOCK_RE.search(body):
        checks.append(("旧版仅剥离 m7a:hide 块后", cleaned_hide))
    for label, text in checks:
        if REDEMPTION_CODES_MARKER in text:
            raise ValueError(f"{label}仍残留兑换码注释标记")

    return manifest


def _parse_now_arg(raw: str | None) -> datetime.datetime | None:
    if not raw:
        return None
    return parse_iso_datetime(raw)


def _cmd_attach(args: argparse.Namespace) -> int:
    body_path = Path(args.body)
    output_path = Path(args.output)
    body = body_path.read_text(encoding="utf-8")
    manifest = load_redemption_codes_manifest(args.codes, now=_parse_now_arg(args.now))
    comment = format_redemption_codes_comment(manifest)
    updated = embed_redemption_codes_comment(body, manifest)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(updated, encoding="utf-8")

    parsed = parse_redemption_codes_manifest(output_path.read_text(encoding="utf-8"))
    if parsed != manifest:
        raise RuntimeError("附加兑换码注释后的往返解析结果不一致")

    print(
        f"已写入隐藏兑换码注释：共 {len(manifest.codes)} 条有效兑换码，"
        f"注释长度 {len(comment)} 字符，正文总长度 {len(updated)} 字符"
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    if args.release_json == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.release_json).read_text(encoding="utf-8")
    release = json.loads(raw)
    expected = load_redemption_codes_manifest(args.codes, now=_parse_now_arg(args.now))
    manifest = verify_release_redemption_payload(release, expected)
    print(f"已校验 Release 隐藏兑换码注释：共 {len(manifest.codes)} 条有效兑换码全部匹配")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成与校验 GitHub Release 隐藏兑换码注释")
    subparsers = parser.add_subparsers(dest="command", required=True)

    attach_parser = subparsers.add_parser("attach", help="将未过期兑换码以隐藏注释附加到更新日志")
    attach_parser.add_argument("--codes", required=True, help="兑换码 JSON 文件路径")
    attach_parser.add_argument("--body", required=True, help="原始更新日志 Markdown 文件路径")
    attach_parser.add_argument("--output", required=True, help="附加注释后的输出文件路径")
    attach_parser.add_argument("--now", default="", help="可选 ISO-8601 参考时间（默认当前 UTC）")
    attach_parser.set_defaults(handler=_cmd_attach)

    verify_parser = subparsers.add_parser("verify", help="校验 GitHub Release JSON 中的隐藏兑换码注释")
    verify_parser.add_argument("--codes", required=True, help="兑换码 JSON 文件路径")
    verify_parser.add_argument(
        "--release-json",
        default="-",
        help="GitHub Release API JSON 文件路径，默认从标准输入读取",
    )
    verify_parser.add_argument("--now", default="", help="可选 ISO-8601 参考时间（默认当前 UTC）")
    verify_parser.set_defaults(handler=_cmd_verify)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    # Windows 的管道默认用系统代码页：英文系统写不出中文提示，中文系统会读错 UTF-8 的 Release JSON。
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
