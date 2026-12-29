"""按升级区间获取、筛选更新记录，不依赖 GUI。"""
from __future__ import annotations

import base64
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
import html
import json
import re
import threading
import time
from urllib.parse import quote, parse_qs, urljoin, urlsplit
import xml.etree.ElementTree as ET

import requests

from module.update.announcement_manifest import strip_announcements_comments
from module.update.download_proxy import get_update_download_requests_proxies
from module.update.redemption_manifest import strip_redemption_codes_comments
from module.update.release_manifest import strip_manifest_comments
from module.update.version_check import GITHUB_API_BASE, GITHUB_API_BASES, GITHUB_REPO, get_github_api_auth_headers
from utils.version import Version


_HIDDEN_BLOCK_RE = re.compile(r"<!--\s*m7a:hide\s*-->.*?<!--\s*/m7a:hide\s*-->", re.DOTALL)
_IMAGE_RE = re.compile(r"!\[.*?\]\(.*?\)")
_HEADING_RE = re.compile(r"^##[ \t]+([^ \t#]+)(?:[ \t]+#+)?[ \t]*$")
_CACHE = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 600
_MAX_BYTES = 2 * 1024 * 1024
_MD_LOCAL = threading.local()
_BARE_HTTPS_PATTERN = r"(?<![A-Za-z0-9/.\-_])(https://[^\s<>\"'\u0080-\uffff]+)"
_RAW_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_RAW_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_RAW_LINK_OPEN_RE = re.compile(
    r"<a\b[^>]*\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))[^>]*>",
    re.IGNORECASE,
)
_ALERT_KINDS = frozenset(("note", "tip", "important", "warning", "caution"))
_ALERT_LINE_RE = re.compile(r"^[ \t]*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][ \t]*$", re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(r"<(/?)(blockquote|ul|ol|table|pre|div)\b([^>]*)>", re.IGNORECASE)
_DATA_ALERT_RE = re.compile(r'\bdata-alert\s*=\s*"(note|tip|important|warning|caution)"', re.IGNORECASE)


@dataclass(frozen=True)
class UpdateHtmlBlock:
    html: str
    alert: str | None = None


@dataclass(frozen=True)
class VersionNote:
    version: str
    markdown: str


@dataclass(frozen=True)
class UpdateNotes:
    sections: tuple[VersionNote, ...]
    partial: bool = False


class ChangelogCancelled(Exception):
    """弹窗关闭或应用退出，不再需要历史记录。"""


def clean_release_body(body: str) -> str:
    cleaned = strip_announcements_comments(
        strip_redemption_codes_comments(
            strip_manifest_comments(_HIDDEN_BLOCK_RE.sub("", body))
        )
    )
    return _IMAGE_RE.sub("", cleaned)


def changelog_url(target_version: str) -> str:
    return ("https://github.com/moesnow/March7thAssistant/blob/"
            + quote(target_version, safe="") + "/assets/docs/Changelog.md")


def parse_changelog(document: str) -> dict[Version, VersionNote]:
    """只读取版本二级标题，忽略代码块中的假标题；重复版本保留首次记录。"""
    sections = {}
    current = None
    lines = []
    fence = None

    def flush():
        if current is not None:
            version, label = current
            sections.setdefault(version, VersionNote(label, clean_release_body("\n".join(lines)).strip()))

    for line in clean_release_body(document).splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
        elif marker:
            fence = marker[1]
        elif line.startswith("## ") or line.startswith("##\t"):
            flush()
            current = None
            lines = []
            heading = _HEADING_RE.fullmatch(line)
            if heading:
                try:
                    current = (Version(heading[1], strict=True), heading[1])
                except ValueError:
                    pass
            continue
        if current is not None:
            lines.append(line)
    flush()
    return sections


def collect_update_notes(document: str, current_version: str, target_version: str,
                         latest_note: str, include_prerelease: bool = False) -> UpdateNotes:
    current = Version(current_version, strict=True)
    target = Version(target_version, strict=True)
    if current >= target:
        raise ValueError("更新记录区间无效")
    parsed = parse_changelog(document)
    if target not in parsed and not target.is_prerelease:
        raise ValueError("累计更新日志未包含目标版本")
    target_note = clean_release_body(latest_note).strip()
    if not target_note and target in parsed:
        target_note = parsed[target].markdown
    result = [VersionNote(target_version, target_note)]
    for version in sorted(parsed, reverse=True):
        if current < version < target and (include_prerelease or not version.is_prerelease):
            result.append(parsed[version])
    partial = not parsed or min(parsed) > current or target not in parsed
    return UpdateNotes(tuple(result), partial)


def fetch_changelog(target_version: str, *, preferred_base: str | None = "", timeout: float = 5,
                    cancelled=lambda: False) -> str:
    """读取目标 tag 的更新记录。来自 Releases 页面时使用 GitHub 原始文件。"""
    Version(target_version, strict=True)
    if cancelled():
        raise ChangelogCancelled()
    with _CACHE_LOCK:
        cached = _CACHE.get(target_version)
        if cached and time.monotonic() - cached[0] < _CACHE_TTL:
            _CACHE.move_to_end(target_version)
            return cached[1]

    bases = [None] if preferred_base is None else list(GITHUB_API_BASES)
    if preferred_base in bases:
        bases.remove(preferred_base)
        bases.insert(0, preferred_base)
    deadline = time.monotonic() + max(0, min(timeout, 5))
    proxies = get_update_download_requests_proxies()
    last_error = None
    for base in bases:
        if cancelled():
            raise ChangelogCancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            if base is None:
                tag = quote(target_version, safe="")
                url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{tag}/assets/docs/Changelog.md"
                params, headers = None, {}
            else:
                url = base + "/contents/assets/docs/Changelog.md"
                params = {"ref": target_version}
                headers = {"Accept": "application/vnd.github+json"}
                if base == GITHUB_API_BASE:
                    headers.update(get_github_api_auth_headers())
            for _ in range(3):
                remaining = deadline - time.monotonic()
                if cancelled():
                    raise ChangelogCancelled()
                if remaining <= 0:
                    raise TimeoutError("获取历史更新记录超时")
                with requests.get(
                    url, params=params,
                    headers=headers,
                    timeout=(min(1, remaining), min(1, remaining)),
                    proxies=proxies, stream=True, allow_redirects=False,
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        redirected = urljoin(url, response.headers.get("Location", ""))
                        parts = urlsplit(redirected)
                        if (base is None or parts.scheme != "https" or parts.netloc != "api.github.com"
                                or parts.path != f"/repos/{GITHUB_REPO}/contents/assets/docs/Changelog.md"
                                or parse_qs(parts.query).get("ref") != [target_version]):
                            raise ValueError("历史更新记录重定向丢失目标版本或地址无效")
                        url, params = redirected, None
                        continue
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=16384):
                        if cancelled():
                            raise ChangelogCancelled()
                        if time.monotonic() >= deadline:
                            raise TimeoutError("获取历史更新记录超时")
                        body.extend(chunk)
                        if len(body) > _MAX_BYTES:
                            raise ValueError("累计更新日志响应过大")
                    if base is not None:
                        data = json.loads(body)
                        if data.get("type") != "file" or data.get("encoding") != "base64":
                            raise ValueError("累计更新日志响应格式无效")
                        encoded = "".join(data["content"].split())
                        body = base64.b64decode(encoded, validate=True)
                    document = body.decode("utf-8-sig")
                    parsed = parse_changelog(document)
                    target = Version(target_version, strict=True)
                    if (not parsed or any(version > target for version in parsed)
                            or (target not in parsed and not target.is_prerelease)):
                        raise ValueError("累计更新日志与目标版本不一致")
                    if cancelled():
                        raise ChangelogCancelled()
                    with _CACHE_LOCK:
                        _CACHE[target_version] = (time.monotonic(), document)
                        _CACHE.move_to_end(target_version)
                        while len(_CACHE) > 4:
                            _CACHE.popitem(last=False)
                    return document
            raise ValueError("历史更新记录重定向次数过多")
        except ChangelogCancelled:
            raise
        except Exception as error:
            last_error = error
    raise RuntimeError("无法获取历史更新记录") from last_error


def is_allowed_note_url(url: str) -> bool:
    """更新公告只允许打开 https 网页链接。"""
    parts = urlsplit(url.strip())
    return parts.scheme.lower() == "https" and bool(parts.netloc) and not any(ch.isspace() for ch in parts.netloc)


def _trim_bare_url(url: str) -> str:
    while url:
        if url[-1] in ".,;:!?]":
            url = url[:-1]
        elif url[-1] == ")" and url.count(")") > url.count("("):
            url = url[:-1]
        else:
            break
    return url


def _build_markdown_renderer(*, demote_headings: bool):
    from markdown import Markdown
    from markdown.blockprocessors import BlockQuoteProcessor
    from markdown.extensions import Extension
    from markdown.extensions.fenced_code import FencedCodeExtension
    from markdown.extensions.sane_lists import SaneListExtension
    from markdown.extensions.tables import TableExtension
    from markdown.inlinepatterns import InlineProcessor
    from markdown.treeprocessors import Treeprocessor

    from module.docs.markup import _Strike

    class _SeparateBlockQuoteProcessor(BlockQuoteProcessor):
        """对齐 CommonMark/GFM：空行隔开的引用块独立分段，并识别 GFM Alerts（[!WARNING] 等）。"""

        def run(self, parent, blocks):
            block = blocks.pop(0)
            m = self.RE.search(block)
            if m:
                before = block[:m.start()]
                if before:
                    self.parser.parseBlocks(parent, [before])
                quoted = block[m.start():]
                if quoted.startswith("\n"):
                    quoted = quoted[1:]
                block = "\n".join(self.clean(line) for line in quoted.split("\n"))
            lines = block.split("\n")
            alert_match = _ALERT_LINE_RE.fullmatch(lines[0]) if lines else None
            alert_body = "\n".join(lines[1:]).lstrip("\n") if alert_match else ""
            quote = ET.SubElement(parent, "blockquote")
            if alert_match and alert_body.strip():
                quote.attrib["data-alert"] = alert_match.group(1).lower()
                chunk = alert_body
            else:
                chunk = block
            self.parser.state.set("blockquote")
            self.parser.parseChunk(quote, chunk)
            self.parser.state.reset()

    class _BareHttpsLink(InlineProcessor):
        def handleMatch(self, match, data):
            url = _trim_bare_url(match.group(1))
            if not is_allowed_note_url(url):
                return None, None, None
            el = ET.Element("a", {"href": url})
            el.text = url
            return el, match.start(1), match.start(1) + len(url)

    class _SanitizeUpdateTree(Treeprocessor):
        def run(self, root):
            self._walk(root)
            return root

        def _walk(self, parent):
            children = list(parent)
            prev = None
            for child in children:
                if child.tag == "img":
                    tail = child.tail or ""
                    if tail:
                        if prev is not None:
                            prev.tail = (prev.tail or "") + tail
                        else:
                            parent.text = (parent.text or "") + tail
                    parent.remove(child)
                    continue
                if child.tag == "a":
                    href = child.attrib.get("href", "")
                    if not is_allowed_note_url(href):
                        child.tag = "span"
                        child.attrib.clear()
                elif demote_headings and child.tag in ("h1", "h2"):
                    child.tag = "h3"
                self._walk(child)
                prev = child

    class _UpdateMarkup(Extension):
        def extendMarkdown(self, md):
            md.parser.blockprocessors.register(_SeparateBlockQuoteProcessor(md.parser), "quote", 20)
            md.inlinePatterns.register(_BareHttpsLink(_BARE_HTTPS_PATTERN, md), "bare_https", 110)
            md.inlinePatterns.register(_Strike(r"~~(?!\s)(.+?)(?<!\s)~~", md), "strike", 75)
            md.treeprocessors.register(_SanitizeUpdateTree(md), "sanitize_update_html", 5)

    return Markdown(extensions=[
        FencedCodeExtension(),
        SaneListExtension(),
        TableExtension(),
        _UpdateMarkup(),
    ])


def _get_markdown_renderer(*, demote_headings: bool):
    attr = "md_demoted" if demote_headings else "md_plain"
    renderer = getattr(_MD_LOCAL, attr, None)
    if renderer is None:
        renderer = _build_markdown_renderer(demote_headings=demote_headings)
        setattr(_MD_LOCAL, attr, renderer)
    return renderer


def _sanitize_raw_html(rendered: str) -> str:
    rendered = _RAW_HTML_COMMENT_RE.sub("", rendered)
    rendered = _RAW_IMG_RE.sub("", rendered)

    def _check_link(match):
        href = html.unescape(match.group(1) or match.group(2) or match.group(3) or "")
        if is_allowed_note_url(href):
            return match.group(0)
        return "<span>"

    # 若出现被降级为 <span> 的原始 <a>，同步配对收口标签以免破坏后续结构。
    out = []
    pos = 0
    downgraded = 0
    for match in re.finditer(r"<a\b[^>]*>|</a>", rendered, re.IGNORECASE):
        token = match.group(0)
        out.append(rendered[pos:match.start()])
        if token.lower() == "</a>":
            if downgraded > 0:
                out.append("</span>")
                downgraded -= 1
            else:
                out.append(token)
        else:
            open_match = _RAW_LINK_OPEN_RE.fullmatch(token)
            if open_match is None:
                out.append("<span>")
                downgraded += 1
            else:
                replaced = _check_link(open_match)
                if replaced == "<span>":
                    downgraded += 1
                out.append(replaced)
        pos = match.end()
    out.append(rendered[pos:])
    return "".join(out).strip()


def render_update_markdown(text: str, *, demote_headings: bool = False) -> str:
    """将更新公告 Markdown 转为语义 HTML，支持 GFM Alerts、围栏代码块、删除线、表格、2 空格嵌套列表与裸 https 链接。"""
    from module.docs.markup import list_indentation

    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ""
    renderer = _get_markdown_renderer(demote_headings=demote_headings)
    rendered = renderer.reset().convert(list_indentation(normalized))
    return _sanitize_raw_html(rendered)


def split_update_html_blocks(body_html: str) -> tuple[UpdateHtmlBlock, ...]:
    """拆分顶层 GFM Alert 块，供桌面端弹窗以原生圆角提示条混排，嵌套块保留在普通 HTML 中。"""
    if not body_html or "data-alert" not in body_html:
        return (UpdateHtmlBlock(body_html),) if body_html.strip() else ()

    blocks: list[UpdateHtmlBlock] = []
    depth = 0
    cursor = 0
    alert_kind: str | None = None
    alert_open_start = 0
    alert_inner_start = 0

    for match in _BLOCK_TAG_RE.finditer(body_html):
        is_close = bool(match.group(1))
        tag = match.group(2).lower()
        attrs = match.group(3)
        if not is_close:
            if depth == 0 and tag == "blockquote":
                alert_match = _DATA_ALERT_RE.search(attrs)
                if alert_match:
                    alert_kind = alert_match.group(1).lower()
                    alert_open_start = match.start()
                    alert_inner_start = match.end()
            depth += 1
        else:
            if depth > 0:
                depth -= 1
            if depth == 0 and alert_kind is not None and tag == "blockquote":
                before = body_html[cursor:alert_open_start].strip()
                if before:
                    blocks.append(UpdateHtmlBlock(before))
                inner = body_html[alert_inner_start:match.start()].strip()
                if inner:
                    blocks.append(UpdateHtmlBlock(inner, alert=alert_kind))
                cursor = match.end()
                alert_kind = None

    tail = body_html[cursor:].strip()
    if tail:
        blocks.append(UpdateHtmlBlock(tail))
    return tuple(blocks)


def render_update_sections(sections: Sequence[VersionNote]) -> str:
    """逐版本渲染更新记录，隔离各版本的 Markdown 状态并区分版本号标题层级。"""
    parts = []
    for index, section in enumerate(sections):
        cls = "version-first" if index == 0 else "version"
        parts.append(f'<h2 class="{cls}">{html.escape(section.version)}</h2>')
        body = render_update_markdown(section.markdown, demote_headings=True)
        if body:
            parts.append(body)
    return "\n".join(parts)
