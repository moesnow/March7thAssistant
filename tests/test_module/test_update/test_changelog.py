import base64
import json
from unittest.mock import Mock

import pytest

from module.update import changelog
from utils.version import Version


DOCUMENT = """# 更新日志
## v2026.10.16
- 文档中的最新说明
## v2026.9.30
- 九月更新
## v2026.10.3
- 十月更新
## v2026.9.25
- 已安装的版本
## v2026.10.17
- 未来版本
"""


def test_range_sort_and_release_note_precedence():
    result = changelog.collect_update_notes(DOCUMENT, 'v2026.9.25', 'v2026.10.16', '- 发布后的补充')
    assert [s.version for s in result.sections] == ['v2026.10.16', 'v2026.10.3', 'v2026.9.30']
    assert result.sections[0].markdown == '- 发布后的补充'
    assert not result.partial


def test_unlisted_current_version_and_empty_release_body():
    result = changelog.collect_update_notes(DOCUMENT, 'v2026.9.28', 'v2026.10.16', '')
    assert len(result.sections) == 3
    assert result.sections[0].markdown == '- 文档中的最新说明'


def test_parser_skips_fences_hidden_headings_and_invalid_versions():
    document = """## v2.0
- 保留
```
## v9.0
```
<!-- m7a:hide -->
## v8.0
<!-- /m7a:hide -->
## v2.0
- 重复版本不覆盖
## v1.5-garbage
- 不收录
## 其他内容
- 不属于 v2.0
## v1.0 ##
- 历史
"""
    parsed = changelog.parse_changelog(document)
    assert set(parsed) == {Version('2.0'), Version('1.0')}
    assert '保留' in parsed[Version('2.0')].markdown
    assert '不属于' not in parsed[Version('2.0')].markdown
    assert '不覆盖' not in parsed[Version('2.0')].markdown


@pytest.mark.parametrize('current,target', [('', 'v2.0'), ('broken', 'v2.0'), ('v2.0', 'v2.0'), ('v3.0', 'v2.0')])
def test_invalid_range_does_not_invent_history(current, target):
    with pytest.raises(ValueError):
        changelog.collect_update_notes('## v2.0\n- 新版', current, target, '- 新版')


def test_prerelease_filter_and_missing_beta_section():
    document = '## v2.0\n- 正式版\n## v2.0-beta\n- 公测\n## v1.0\n- 旧版'
    stable = changelog.collect_update_notes(document, 'v1.0', 'v2.0', '')
    assert len(stable.sections) == 1
    beta = changelog.collect_update_notes(document, 'v1.0', 'v2.0', '', True)
    assert [s.version for s in beta.sections] == ['v2.0', 'v2.0-beta']
    missing = changelog.collect_update_notes(document, 'v1.0', 'v3.0-beta', '- 新公测', True)
    assert missing.sections[0].version == 'v3.0-beta'
    assert missing.partial


def test_partial_history_and_missing_target():
    assert changelog.collect_update_notes('## v2.0\n- 新版', 'v1.0', 'v2.0', '').partial
    with pytest.raises(ValueError, match='目标版本'):
        changelog.collect_update_notes('## v1.0\n- 旧版', 'v1.0', 'v2.0', '- 新版')


@pytest.fixture
def network(monkeypatch):
    changelog._CACHE.clear()
    monkeypatch.setattr(changelog, 'get_update_download_requests_proxies', lambda: {'https': 'http://proxy:1234'})
    monkeypatch.setattr(changelog, 'get_github_api_auth_headers', lambda: {'Authorization': 'Bearer test-token'})
    get = Mock()
    monkeypatch.setattr(changelog.requests, 'get', get)
    yield get
    changelog._CACHE.clear()


NETWORK_DOCUMENT = DOCUMENT.split('## v2026.10.17')[0]


def response(document=NETWORK_DOCUMENT, **overrides):
    data = {'type': 'file', 'encoding': 'base64', 'content': base64.b64encode(document.encode()).decode()}
    data.update(overrides)
    obj = Mock()
    obj.__enter__ = Mock(return_value=obj)
    obj.__exit__ = Mock(return_value=False)
    obj.status_code = 200
    obj.iter_content.return_value = [json.dumps(data).encode()]
    return obj


def test_fetch_pinned_ref_official_api_auth_proxy_and_cache(network):
    network.return_value = response()
    assert changelog.GITHUB_API_BASES == (changelog.GITHUB_API_BASE,)
    assert changelog.fetch_changelog('v2026.10.16', preferred_base=changelog.GITHUB_API_BASE) == NETWORK_DOCUMENT
    args, kwargs = network.call_args
    assert args[0] == changelog.GITHUB_API_BASE + '/contents/assets/docs/Changelog.md'
    assert kwargs['params'] == {'ref': 'v2026.10.16'}
    assert kwargs['proxies'] == {'https': 'http://proxy:1234'}
    assert kwargs['headers']['Accept'] == 'application/vnd.github+json'
    assert kwargs['headers']['Authorization'] == 'Bearer test-token'
    assert changelog.fetch_changelog('v2026.10.16') == NETWORK_DOCUMENT
    assert network.call_count == 1


def test_releases_page_uses_official_raw_changelog(network):
    raw = response()
    raw.iter_content.return_value = [NETWORK_DOCUMENT.encode()]
    network.return_value = raw

    assert changelog.fetch_changelog('v2026.10.16', preferred_base=None) == NETWORK_DOCUMENT
    url = 'https://raw.githubusercontent.com/moesnow/March7thAssistant/v2026.10.16/assets/docs/Changelog.md'
    assert network.call_args.args == (url,)
    assert network.call_args.kwargs['headers'] == {}
    assert network.call_args.kwargs['allow_redirects'] is False


def test_bad_response_does_not_cache_failure(network):
    network.return_value = response(encoding='none')
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16')
    assert network.call_count == 1
    assert not changelog._CACHE
    network.return_value = response()
    assert changelog.fetch_changelog('v2026.10.16') == NETWORK_DOCUMENT
    changelog._CACHE.clear()
    network.side_effect = OSError('offline')
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16')
    assert not changelog._CACHE


def test_total_budget_stops_next_mirror(network, monkeypatch):
    clock = [0]
    monkeypatch.setattr(changelog.time, 'monotonic', lambda: clock[0])
    def timed_out(*args, **kwargs):
        clock[0] = 6
        raise TimeoutError()
    network.side_effect = timed_out
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16', timeout=5)
    assert network.call_count == 1


def test_stream_size_and_cancellation_are_bounded(network, monkeypatch):
    oversized = response()
    oversized.iter_content.return_value = [b'x' * (changelog._MAX_BYTES + 1)]
    network.return_value = oversized
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16')
    assert not changelog._CACHE
    network.reset_mock()
    with pytest.raises(changelog.ChangelogCancelled):
        changelog.fetch_changelog('v2026.10.16', cancelled=lambda: True)
    network.assert_not_called()


def test_strict_version_is_opt_in():
    assert Version('v1.0-garbage') == Version('v1.0')
    with pytest.raises(ValueError):
        Version('v1.0-garbage', strict=True)
    assert Version('v2.0-rc1').is_prerelease
    assert Version('v2.0.dev1').is_prerelease
    assert not Version('v2.0-1').is_prerelease


def test_redirect_keeps_tag_and_uses_shared_budget(network):
    redirected = response()
    redirected.status_code = 302
    url = changelog.GITHUB_API_BASES[0] + '/contents/assets/docs/Changelog.md?ref=v2026.10.16'
    redirected.headers = {'Location': url}
    network.side_effect = [redirected, response()]
    assert changelog.fetch_changelog('v2026.10.16') == NETWORK_DOCUMENT
    assert network.call_args.args == (url,)
    assert network.call_args.kwargs['params'] is None
    assert network.call_args.kwargs['allow_redirects'] is False


def test_redirect_without_ref_and_wrong_tag_document_are_rejected(network):
    redirected = response()
    redirected.status_code = 302
    redirected.headers = {'Location': changelog.GITHUB_API_BASES[0] + '/contents/assets/docs/Changelog.md'}
    network.return_value = redirected
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16')
    assert not changelog._CACHE
    network.return_value = response(DOCUMENT)
    with pytest.raises(RuntimeError):
        changelog.fetch_changelog('v2026.10.16')
    assert not changelog._CACHE


def test_render_update_markdown_supports_extended_gfm_and_bare_https_links():
    source = (
        "使用 **v2026.12.5 ～ v2026.12.7**，详见https://m7a.top/docs/。（参考 https://example.com/a_(b)）\n\n"
        "***\n\n"
        "- 无序项\n"
        "  - 二空格子项\n"
        "- 父项二\n"
        "  1. 第一步\n\n"
        "1. 有序一\n"
        "2. 有序二\n\n"
        "~~旧行为~~ 与 ~~[旧链接](https://m7a.top/old)~~ 及 `~~代码内原样~~ https://no.link`\n\n"
        "> **提示：** 引用说明\n\n"
        "```bash\n"
        "m7a --report\n"
        "```\n\n"
        "| 端 | 状态 |\n"
        "| --- | --- |\n"
        "| 桌面端 | 支持 |\n"
    )
    rendered = changelog.render_update_markdown(source)

    assert '<strong>v2026.12.5 ～ v2026.12.7</strong>' in rendered
    assert '<a href="https://m7a.top/docs/">https://m7a.top/docs/</a>。' in rendered
    assert '（参考 <a href="https://example.com/a_(b)">https://example.com/a_(b)</a>）' in rendered
    assert '<hr />' in rendered
    assert '<ul>\n<li>二空格子项</li>\n</ul>' in rendered
    assert '<ol>\n<li>第一步</li>\n</ol>' in rendered
    assert '</ul>\n<ol>\n<li>有序一</li>' in rendered
    assert '<del>旧行为</del>' in rendered
    assert '<del><a href="https://m7a.top/old">旧链接</a></del>' in rendered
    assert '<code>~~代码内原样~~ https://no.link</code>' in rendered
    assert '<blockquote>' in rendered
    assert '<pre><code class="language-bash">m7a --report\n</code></pre>' in rendered
    assert '<table>' in rendered and '<th>端</th>' in rendered and '<td>桌面端</td>' in rendered


def test_render_update_markdown_sanitizes_unsafe_links_and_images():
    source = (
        "[安全](https://m7a.top) "
        "[脚本](javascript:alert(1)) "
        "[本地](file:///etc/passwd) "
        "[明文](http://example.com) "
        '<a href="javascript:void(0)">原始危险</a> '
        '<img src="https://example.com/banner.png" alt="banner">'
    )
    rendered = changelog.render_update_markdown(source)
    assert '<a href="https://m7a.top">安全</a>' in rendered
    assert 'javascript:' not in rendered
    assert 'file:///' not in rendered
    assert 'http://example.com' not in rendered
    assert '<img' not in rendered
    assert '<span>脚本</span>' in rendered
    assert '<span>原始危险</span>' in rendered


def test_render_update_markdown_strips_html_comments_but_keeps_code_examples():
    source = (
        "正文第一段\n\n"
        "<!-- 普通隐藏注释 -->\n\n"
        "```html\n"
        "<!-- 代码示例注释 -->\n"
        "```\n\n"
        "行内<!-- 内联注释 -->保留\n"
    )
    rendered = changelog.render_update_markdown(source)
    assert "普通隐藏注释" not in rendered
    assert "内联注释" not in rendered
    assert "<!--" not in rendered
    assert "&lt;!-- 代码示例注释 --&gt;" in rendered
    assert "<p>行内保留</p>" in rendered


def test_render_update_sections_isolates_sections_and_demotes_inner_headings():
    sections = (
        changelog.VersionNote('v2026.12.12', '```bash\n未闭合代码块'),
        changelog.VersionNote('v2026.12.9', '# 一级标题\n\n## 二级标题\n\n### 三级标题'),
    )
    rendered = changelog.render_update_sections(sections)
    assert '<h2 class="version-first">v2026.12.12</h2>' in rendered
    assert '<h2 class="version">v2026.12.9</h2>' in rendered
    assert '<h1>' not in rendered
    assert '<h2>' not in rendered
    assert '<h3>一级标题</h3>' in rendered
    assert '<h3>二级标题</h3>' in rendered
    assert '<h3>三级标题</h3>' in rendered


def test_render_update_markdown_supports_gfm_alerts_and_separates_quotes():
    source = (
        "> [!WARNING]\n"
        "> 使用 **v2026.12.5 ～ v2026.12.7**，请参阅 [处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。\n\n"
        "> [!tip]\n"
        "> - 第一步\n"
        "> - 第二步\n\n"
        "> [!IMPORTANT]\n"
        ">\n"
        "> 第一段\n"
        ">\n"
        "> 第二段\n\n"
        "> [!CAUTION]\n"
        "> 勿删 `userdata`\n\n"
        "> [!NOTE]\n"
        "> 补充说明\n\n"
        "> 普通引用块\n\n"
        "> [!WARNING] 同行文字不算告警\n\n"
        "> [!WARNING]\n"
    )
    rendered = changelog.render_update_markdown(source)

    assert '<blockquote data-alert="warning">' in rendered
    assert '<blockquote data-alert="tip">\n<ul>\n<li>第一步</li>\n<li>第二步</li>\n</ul>\n</blockquote>' in rendered
    assert '<blockquote data-alert="important">\n<p>第一段</p>\n<p>第二段</p>\n</blockquote>' in rendered
    assert '<blockquote data-alert="caution">\n<p>勿删 <code>userdata</code></p>\n</blockquote>' in rendered
    assert '<blockquote data-alert="note">\n<p>补充说明</p>\n</blockquote>' in rendered
    assert '<blockquote>\n<p>普通引用块</p>\n</blockquote>' in rendered
    assert '<blockquote>\n<p>[!WARNING] 同行文字不算告警</p>\n</blockquote>' in rendered
    assert '<blockquote>\n<p>[!WARNING]</p>\n</blockquote>' in rendered

    blocks = changelog.split_update_html_blocks(rendered)
    alerts = [b.alert for b in blocks if b.alert is not None]
    assert alerts == ['warning', 'tip', 'important', 'caution', 'note']
    normal_html = "\n".join(b.html for b in blocks if b.alert is None)
    assert '普通引用块' in normal_html
    assert '同行文字不算告警' in normal_html


def test_split_update_html_blocks_keeps_nested_alerts_inline():
    source = "- 列表项\n\n    > [!WARNING]\n    > 嵌套警告\n"
    rendered = changelog.render_update_markdown(source)
    assert '<blockquote data-alert="warning">' in rendered
    blocks = changelog.split_update_html_blocks(rendered)
    assert len(blocks) == 1
    assert blocks[0].alert is None
    assert '<blockquote data-alert="warning">' in blocks[0].html


def test_render_entire_repository_changelog_without_leaked_markers():
    from pathlib import Path

    doc = Path('assets/docs/Changelog.md').read_text(encoding='utf-8')
    parsed = changelog.parse_changelog(doc)
    assert parsed
    for note in parsed.values():
        rendered = changelog.render_update_markdown(note.markdown, demote_headings=True)
        assert '**' not in rendered, f'{note.version} 残留加粗标记'
        assert '### ' not in rendered, f'{note.version} 残留标题标记'
        assert '<em>' not in rendered, f'{note.version} 误触发斜体: {rendered}'
