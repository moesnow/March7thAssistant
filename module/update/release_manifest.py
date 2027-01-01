"""基于 GitHub Release 更新日志隐藏注释传递与解析更新元数据。

仅依赖 Python 标准库，既可供发版 CI（ubuntu-latest 系统 python3）直接执行，
也可供桌面端更新与更新日志模块安全导入，确保生成端与解析端使用同一套契约。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Iterable, Sequence
from urllib.parse import quote


MANIFEST_SCHEMA_VERSION = 1
MANIFEST_MARKER = "m7a:release-manifest"
GITHUB_REPO = "moesnow/March7thAssistant"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"

MAX_MANIFEST_JSON_BYTES = 32 * 1024
MAX_MANIFEST_ASSETS = 32
MAX_ASSET_BYTES = 10 * 1024 * 1024 * 1024  # 10 GiB

_TAG_RE = re.compile(r"^v[0-9]+(?:\.[0-9]+)+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?$")
_ASSET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_ARCH_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# 匹配隐藏注释中的清单负载；不要求必须处于 m7a:hide 内部。
_MANIFEST_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(MANIFEST_MARKER) + r"(?:\s+(.*?))?\s*-->",
    re.DOTALL,
)
_STANDALONE_MANIFEST_LINE_RE = re.compile(
    r"(?:(?P<leading>\r?\n)[ \t]*<!--\s*" + re.escape(MANIFEST_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?=\r?\n|$)"
    r"|^[ \t]*<!--\s*" + re.escape(MANIFEST_MARKER) + r"(?:\s+.*?)?\s*-->[ \t]*(?:\r?\n|$))",
    re.DOTALL | re.MULTILINE,
)
_INLINE_MANIFEST_COMMENT_RE = re.compile(
    r"<!--\s*" + re.escape(MANIFEST_MARKER) + r"(?:\s+.*?)?\s*-->",
    re.DOTALL,
)
_HIDDEN_BLOCK_RE = re.compile(r"<!--\s*m7a:hide\s*-->.*?<!--\s*/m7a:hide\s*-->", re.DOTALL)
_HIDE_CLOSE_RE = re.compile(r"<!--\s*/m7a:hide\s*-->")


@dataclass(frozen=True)
class ReleaseAssetSpec:
    """发版产物的标准元数据定义。"""

    name: str
    platform: str
    arch: str
    type: str


# 规范产物顺序：Windows 完整包中 .7z 在 .zip 前，与 GitHub API 字典序一致，
# 保证桌面端按顺序选包时优先选择体积更小的 .7z。
RELEASE_ASSET_SPECS: tuple[ReleaseAssetSpec, ...] = (
    ReleaseAssetSpec("March7thAssistant_full.7z", "windows", "x64", "full"),
    ReleaseAssetSpec("March7thAssistant_full.zip", "windows", "x64", "full"),
    ReleaseAssetSpec("update.7z", "windows", "x64", "update"),
    ReleaseAssetSpec("March7thAssistant_full_macos_arm64.dmg", "macos", "arm64", "full"),
    ReleaseAssetSpec("March7thAssistant_full_android.apk", "android", "universal", "full"),
)
_ASSET_SPEC_BY_NAME: dict[str, ReleaseAssetSpec] = {spec.name: spec for spec in RELEASE_ASSET_SPECS}
_ASSET_ORDER_BY_NAME: dict[str, int] = {spec.name: idx for idx, spec in enumerate(RELEASE_ASSET_SPECS)}


@dataclass(frozen=True)
class ReleaseAssetMeta:
    """单个可恢复 GitHub 下载信息的安装包条目。"""

    name: str
    platform: str
    arch: str
    type: str
    size: int
    sha256: str

    def download_url(self, tag: str, *, releases_url: str = GITHUB_RELEASES_URL) -> str:
        _validate_tag(tag)
        _validate_asset_name(self.name)
        return f"{releases_url}/download/{quote(tag, safe='')}/{quote(self.name, safe='')}"

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "platform": self.platform,
            "arch": self.arch,
            "type": self.type,
            "size": self.size,
            "sha256": self.sha256,
        }

    def to_github_asset(self, tag: str, *, releases_url: str = GITHUB_RELEASES_URL) -> dict[str, object]:
        """转换为与 GitHub Releases API 资产项兼容的字典结构。"""
        return {
            "name": self.name,
            "browser_download_url": self.download_url(tag, releases_url=releases_url),
            "size": self.size,
            "digest": f"sha256:{self.sha256}",
        }


@dataclass(frozen=True)
class ReleaseManifest:
    """附加在 GitHub Release 更新日志中的机器可读更新清单。"""

    version: int
    tag: str
    assets: tuple[ReleaseAssetMeta, ...]

    def html_url(self, *, releases_url: str = GITHUB_RELEASES_URL) -> str:
        _validate_tag(self.tag)
        return f"{releases_url}/tag/{quote(self.tag, safe='')}"

    def to_dict(self) -> dict[str, object]:
        return {
            "v": self.version,
            "tag": self.tag,
            "assets": [asset.to_dict() for asset in self.assets],
        }

    def to_github_assets(self, *, releases_url: str = GITHUB_RELEASES_URL) -> list[dict[str, object]]:
        """恢复与 GitHub Releases API 兼容的 assets 列表。"""
        return [asset.to_github_asset(self.tag, releases_url=releases_url) for asset in self.assets]

    def find_assets(
        self,
        *,
        platform: str | None = None,
        arch: str | None = None,
        package_type: str | None = None,
        suffix: str | None = None,
    ) -> list[ReleaseAssetMeta]:
        expected_suffix = suffix.lower() if suffix else None
        matched: list[ReleaseAssetMeta] = []
        for asset in self.assets:
            if platform is not None and asset.platform != platform:
                continue
            if arch is not None and asset.arch != arch:
                continue
            if package_type is not None and asset.type != package_type:
                continue
            if expected_suffix is not None and not asset.name.lower().endswith(expected_suffix):
                continue
            matched.append(asset)
        return matched

    def select_asset(
        self,
        *,
        platform: str,
        arch: str | None = None,
        package_type: str | None = None,
        suffix: str | None = None,
    ) -> ReleaseAssetMeta | None:
        matched = self.find_assets(
            platform=platform,
            arch=arch,
            package_type=package_type,
            suffix=suffix,
        )
        return matched[0] if matched else None


def _validate_tag(tag: object) -> str:
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag) or "--" in tag:
        raise ValueError(f"无效的发布标签：{tag!r}")
    return tag


def _validate_asset_name(name: object) -> str:
    if (
        not isinstance(name, str)
        or not _ASSET_NAME_RE.fullmatch(name)
        or ".." in name
        or "--" in name
    ):
        raise ValueError(f"无效的安装包文件名：{name!r}")
    return name


def _validate_size(size: object) -> int:
    if isinstance(size, bool) or not isinstance(size, int) or not (1 <= size <= MAX_ASSET_BYTES):
        raise ValueError(f"无效的安装包大小：{size!r}")
    return size


def _validate_sha256(digest: object) -> str:
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise ValueError(f"无效的 SHA-256 摘要：{digest!r}")
    return digest


def _validate_slug(value: object, *, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value) or "--" in value:
        raise ValueError(f"无效的 {label}：{value!r}")
    return value


def _validate_manifest(manifest: ReleaseManifest) -> ReleaseManifest:
    if isinstance(manifest.version, bool) or manifest.version != MANIFEST_SCHEMA_VERSION:
        raise ValueError(f"不支持的清单版本：{manifest.version!r}")
    _validate_tag(manifest.tag)
    if not manifest.assets or len(manifest.assets) > MAX_MANIFEST_ASSETS:
        raise ValueError(f"清单资产数量无效：{len(manifest.assets)}")
    seen_names: set[str] = set()
    for asset in manifest.assets:
        _validate_asset_name(asset.name)
        if asset.name in seen_names:
            raise ValueError(f"清单包含重复的安装包文件名：{asset.name}")
        seen_names.add(asset.name)
        _validate_slug(asset.platform, pattern=_SLUG_RE, label="platform")
        _validate_slug(asset.arch, pattern=_ARCH_RE, label="arch")
        _validate_slug(asset.type, pattern=_SLUG_RE, label="type")
        _validate_size(asset.size)
        _validate_sha256(asset.sha256)
    return manifest


def compute_sha256(path: Path) -> str:
    """以流式方式计算文件的 SHA-256 小写十六进制摘要。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def build_release_manifest(
    tag: str,
    asset_paths: Iterable[Path | str],
    *,
    specs: dict[str, ReleaseAssetSpec] | None = None,
) -> ReleaseManifest:
    """根据构建产物的真实文件生成更新清单（自动计算字节大小与 SHA-256）。"""
    _validate_tag(tag)
    spec_map = _ASSET_SPEC_BY_NAME if specs is None else specs
    entries: list[ReleaseAssetMeta] = []
    seen: set[str] = set()

    for raw_path in asset_paths:
        path = Path(raw_path)
        if not path.is_file():
            raise FileNotFoundError(f"找不到待纳入清单的发布产物：{path}")
        name = path.name
        if name in seen:
            raise ValueError(f"重复传入了同一个发布产物：{name}")
        spec = spec_map.get(name)
        if spec is None:
            raise ValueError(f"未知的发布产物文件名，请先登记元信息规范：{name}")
        size = path.stat().st_size
        _validate_size(size)
        sha256 = compute_sha256(path)
        entries.append(
            ReleaseAssetMeta(
                name=spec.name,
                platform=spec.platform,
                arch=spec.arch,
                type=spec.type,
                size=size,
                sha256=sha256,
            )
        )
        seen.add(name)

    entries.sort(key=lambda item: (_ASSET_ORDER_BY_NAME.get(item.name, len(_ASSET_ORDER_BY_NAME)), item.name))
    return _validate_manifest(ReleaseManifest(version=MANIFEST_SCHEMA_VERSION, tag=tag, assets=tuple(entries)))


def format_manifest_comment(manifest: ReleaseManifest) -> str:
    """将更新清单序列化为单行、符合 HTML5 注释语法的隐藏注释。"""
    _validate_manifest(manifest)
    encoded = json.dumps(manifest.to_dict(), ensure_ascii=True, separators=(",", ":"))
    # 防御性转义：避免 HTML 注释中出现 "<"、">" 或 "--" 破坏 HTML5 / CommonMark 解析。
    encoded = encoded.replace("<", r"\u003c").replace(">", r"\u003e").replace("--", r"\u002d\u002d")
    if len(encoded.encode("ascii")) > MAX_MANIFEST_JSON_BYTES:
        raise ValueError("更新清单超出最大字节限制")
    if "--" in encoded or "\n" in encoded or "\r" in encoded:
        raise ValueError("更新清单包含非法的 HTML 注释序列")
    return f"<!-- {MANIFEST_MARKER} {encoded} -->"


def strip_manifest_comments(text: str) -> str:
    """移除更新日志中的隐藏元数据注释，保留其余 Markdown 文本与换行结构。"""
    if not text or MANIFEST_MARKER not in text:
        return text
    cleaned = _STANDALONE_MANIFEST_LINE_RE.sub("", text)
    cleaned = _INLINE_MANIFEST_COMMENT_RE.sub("", cleaned)
    return cleaned


def embed_manifest_comment(body: str, manifest: ReleaseManifest) -> str:
    """将更新清单隐藏注释幂等地附加到 GitHub Release 更新日志中。

    当日志包含 ``<!-- m7a:hide --> ... <!-- /m7a:hide -->`` 时，将注释置于闭合标记之前，
    兼顾 GitHub 网页隐藏、Mirror酱 原文透传、旧版桌面/安卓客户端自动剥离以及更早版本兼容正则；
    若日志不含隐藏块，则以独立注释块追加到末尾。
    """
    comment = format_manifest_comment(manifest)
    eol = "\r\n" if "\r\n" in body else "\n"
    cleaned = strip_manifest_comments(body)

    # 仅在存在成对的 m7a:hide 块时插入其内部，避免不完整标记干扰。
    hide_blocks = list(_HIDDEN_BLOCK_RE.finditer(cleaned))
    if hide_blocks:
        last_block = hide_blocks[-1]
        close_match = _HIDE_CLOSE_RE.search(cleaned, last_block.start(), last_block.end())
        if close_match is not None:
            before = cleaned[:close_match.start()]
            after = cleaned[close_match.start():]
            prefix = "" if (not before or before.endswith("\n")) else eol
            return f"{before}{prefix}{comment}{eol}{after}"

    trimmed = cleaned.rstrip("\r\n")
    if not trimmed:
        return comment
    return f"{trimmed}{eol}{eol}{comment}"


def parse_release_manifest(
    body: str,
    *,
    expected_tag: str | None = None,
) -> ReleaseManifest | None:
    """从原始 GitHub Release / Mirror酱 更新日志中解析隐藏更新清单。

    找不到、出现多个冲突注释、版本不受支持、字段非法或与 ``expected_tag`` 不一致时返回 ``None``。
    """
    if not isinstance(body, str) or MANIFEST_MARKER not in body:
        return None

    matches = list(_MANIFEST_COMMENT_RE.finditer(body))
    if len(matches) != 1:
        return None

    raw_payload = (matches[0].group(1) or "").strip()
    if not raw_payload or len(raw_payload.encode("utf-8")) > MAX_MANIFEST_JSON_BYTES:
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
    if isinstance(version, bool) or version != MANIFEST_SCHEMA_VERSION:
        return None

    tag = data.get("tag")
    try:
        _validate_tag(tag)
    except ValueError:
        return None
    if expected_tag is not None and tag != expected_tag:
        return None

    raw_assets = data.get("assets")
    if not isinstance(raw_assets, list) or not raw_assets or len(raw_assets) > MAX_MANIFEST_ASSETS:
        return None

    assets: list[ReleaseAssetMeta] = []
    seen_names: set[str] = set()
    for entry in raw_assets:
        if not isinstance(entry, dict):
            return None
        try:
            name = _validate_asset_name(entry.get("name"))
            if name in seen_names:
                return None
            seen_names.add(name)
            platform_name = _validate_slug(entry.get("platform"), pattern=_SLUG_RE, label="platform")
            arch = _validate_slug(entry.get("arch"), pattern=_ARCH_RE, label="arch")
            package_type = _validate_slug(entry.get("type"), pattern=_SLUG_RE, label="type")
            size = _validate_size(entry.get("size"))
            sha256 = _validate_sha256(entry.get("sha256"))
        except ValueError:
            return None
        assets.append(
            ReleaseAssetMeta(
                name=name,
                platform=platform_name,
                arch=arch,
                type=package_type,
                size=size,
                sha256=sha256,
            )
        )

    return ReleaseManifest(version=version, tag=tag, assets=tuple(assets))


def verify_release_payload(release: dict[str, object], *, expected_tag: str) -> ReleaseManifest:
    """校验 GitHub API 返回的草稿/正式 Release 载荷与正文隐藏清单完全一致。"""
    _validate_tag(expected_tag)
    if not isinstance(release, dict):
        raise ValueError("Release 响应不是 JSON 对象")

    tag_name = release.get("tag_name")
    if tag_name != expected_tag:
        raise ValueError(f"Release tag_name 不匹配（期望 {expected_tag!r}，实际 {tag_name!r}）")

    body = release.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("Release 更新日志为空，缺少隐藏更新清单")

    raw_matches = list(_MANIFEST_COMMENT_RE.finditer(body))
    if len(raw_matches) != 1:
        raise ValueError(f"Release 更新日志中的清单注释数量异常：{len(raw_matches)}")
    raw_comment = raw_matches[0].group(0)
    if "\n" in raw_comment or "\r" in raw_comment:
        raise ValueError("隐藏清单注释必须为单行，避免被 Markdown 渲染器拆断")

    manifest = parse_release_manifest(body, expected_tag=expected_tag)
    if manifest is None:
        raise ValueError("Release 更新日志中的隐藏清单解析失败或字段不合法")

    raw_assets = release.get("assets")
    if not isinstance(raw_assets, list):
        raise ValueError("Release 缺少 assets 列表")

    uploaded: dict[str, tuple[int, str]] = {}
    for asset in raw_assets:
        if not isinstance(asset, dict) or asset.get("state") != "uploaded":
            continue
        name = asset.get("name")
        size = asset.get("size")
        digest = asset.get("digest")
        if not isinstance(name, str) or isinstance(size, bool) or not isinstance(size, int):
            raise ValueError(f"Release 资产信息不完整：{asset!r}")
        if not isinstance(digest, str) or not digest.startswith("sha256:"):
            raise ValueError(f"Release 资产 {name} 缺少有效的 sha256 digest：{digest!r}")
        uploaded[name] = (size, _validate_sha256(digest.removeprefix("sha256:").lower()))

    manifest_map = {asset.name: (asset.size, asset.sha256) for asset in manifest.assets}
    if set(manifest_map) != set(uploaded):
        missing = sorted(set(uploaded) - set(manifest_map))
        extra = sorted(set(manifest_map) - set(uploaded))
        raise ValueError(f"清单资产与 Release 附件集合不一致（缺少={missing}，多余={extra}）")

    for name, (manifest_size, manifest_sha) in manifest_map.items():
        actual_size, actual_sha = uploaded[name]
        if manifest_size != actual_size or manifest_sha != actual_sha:
            raise ValueError(
                f"资产 {name} 与清单不一致："
                f"size({manifest_size} vs {actual_size}), sha256({manifest_sha} vs {actual_sha})"
            )

    # 校验经旧版（仅剥离 m7a:hide）与新版（剥离 m7a:hide + 清单注释）清理后均不会泄露注释或哈希。
    cleaned_hide = _HIDDEN_BLOCK_RE.sub("", body)
    cleaned_full = strip_manifest_comments(cleaned_hide)
    checks = [("剥离隐藏块与清单后", cleaned_full)]
    if _HIDDEN_BLOCK_RE.search(body):
        checks.append(("旧版仅剥离 m7a:hide 块后", cleaned_hide))
    for label, text in checks:
        if MANIFEST_MARKER in text:
            raise ValueError(f"{label}仍残留清单标记")
        for asset in manifest.assets:
            if asset.sha256 in text:
                raise ValueError(f"{label}仍残留资产摘要：{asset.name}")

    return manifest


def _cmd_attach(args: argparse.Namespace) -> int:
    body_path = Path(args.body)
    output_path = Path(args.output)
    body = body_path.read_text(encoding="utf-8")
    manifest = build_release_manifest(args.tag, args.assets)
    comment = format_manifest_comment(manifest)
    updated = embed_manifest_comment(body, manifest)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(updated, encoding="utf-8")

    # 写回后立即自检往返解析，确保生成结果完全可恢复。
    parsed = parse_release_manifest(output_path.read_text(encoding="utf-8"), expected_tag=args.tag)
    if parsed != manifest:
        raise RuntimeError("附加清单后的往返解析结果不一致")

    print(
        f"已写入隐藏更新清单：{args.tag}（共 {len(manifest.assets)} 个安装包，"
        f"注释长度 {len(comment.encode('utf-8'))} 字节）"
    )
    for asset in manifest.assets:
        print(
            f"  - {asset.name} [{asset.platform}/{asset.arch}/{asset.type}] "
            f"size={asset.size} sha256={asset.sha256[:12]}..."
        )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    if args.release_json == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.release_json).read_text(encoding="utf-8")
    release = json.loads(raw)
    manifest = verify_release_payload(release, expected_tag=args.tag)
    print(f"已校验 Release 更新日志隐藏清单：{manifest.tag}（{len(manifest.assets)} 个安装包全部匹配）")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成与校验 GitHub Release 隐藏更新清单注释")
    subparsers = parser.add_subparsers(dest="command", required=True)

    attach_parser = subparsers.add_parser("attach", help="根据构建产物生成隐藏清单并附加到更新日志")
    attach_parser.add_argument("--tag", required=True, help="GitHub Release 标签名（如 v2026.12.26）")
    attach_parser.add_argument("--body", required=True, help="原始更新日志 Markdown 文件路径")
    attach_parser.add_argument("--output", required=True, help="附加清单后的输出文件路径")
    attach_parser.add_argument("assets", nargs="+", help="待纳入清单的安装包文件路径列表")
    attach_parser.set_defaults(handler=_cmd_attach)

    verify_parser = subparsers.add_parser("verify", help="校验 GitHub Release API 响应中的隐藏清单与附件一致性")
    verify_parser.add_argument("--tag", required=True, help="期望的 GitHub Release 标签名")
    verify_parser.add_argument(
        "--release-json",
        default="-",
        help="GitHub Release API JSON 文件路径，默认从标准输入读取",
    )
    verify_parser.set_defaults(handler=_cmd_verify)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    # Windows 的管道默认用系统代码页：英文系统写不出中文提示，中文系统会读错 UTF-8 的 Release JSON。
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
