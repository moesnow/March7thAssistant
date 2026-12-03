from unittest.mock import Mock

import pytest

from app.tools import check_update
from app.tools.check_update import _parse_release_body, UpdateStatus
from module.update import version_check


class TestParseReleaseBody:
    def test_empty_string(self):
        assert _parse_release_body("") == ""

    def test_no_images(self):
        body = "## What's New\n- Feature 1\n- Feature 2"
        result = _parse_release_body(body)
        assert "Feature 1" in result
        assert "Feature 2" in result

    def test_removes_markdown_images(self):
        body = "![screenshot](https://example.com/img.png)\nSome text"
        result = _parse_release_body(body)
        assert "screenshot" not in result
        assert "Some text" in result

    def test_removes_multiple_images(self):
        body = "![img1](url1)\nText\n![img2](url2)"
        result = _parse_release_body(body)
        assert "img1" not in result
        assert "img2" not in result
        assert "Text" in result

    def test_removes_hidden_block(self):
        body = (
            "前言\n"
            "<!-- m7a:hide -->\n"
            "[推广内容](https://example.com)\n"
            "<!-- /m7a:hide -->\n"
            "后记"
        )
        result = _parse_release_body(body)
        assert "推广内容" not in result
        assert "m7a:hide" not in result
        assert "前言" in result
        assert "后记" in result

    def test_removes_multiple_hidden_blocks(self):
        body = (
            "A\n<!-- m7a:hide -->\n隐藏一\n<!-- /m7a:hide -->\n"
            "B\n<!-- m7a:hide -->\n隐藏二\n<!-- /m7a:hide -->\nC"
        )
        result = _parse_release_body(body)
        assert "隐藏" not in result
        assert "A" in result
        assert "B" in result
        assert "C" in result

    def test_hidden_block_tolerates_whitespace_variants(self):
        body = "<!--m7a:hide-->隐藏<!--/m7a:hide-->"
        assert "隐藏" not in _parse_release_body(body)

    def test_hidden_block_glued_to_previous_line(self):
        # build.py 的双兼容布局：开头标记紧贴上一行行尾
        body = "- [文档](https://x)<!-- m7a:hide -->\n\n[推广](https://example.com)\n<!-- /m7a:hide -->"
        result = _parse_release_body(body)
        assert "推广" not in result
        assert "m7a:hide" not in result
        assert "[文档](https://x)" in result

    def test_removes_mirror_link_inside_hidden_block(self):
        body = (
            "<!-- m7a:hide -->\r\n"
            "[Mirror酱CDK下载](https://www.mirrorchyan.com/test)\r\n"
            "<!-- /m7a:hide -->"
        )
        result = _parse_release_body(body)
        assert "Mirror酱" not in result
        assert "mirrorchyan" not in result

    def test_keeps_content_outside_hidden_block(self):
        # 不再按文案清洗：标记之外的内容一律保留
        body = "\r\n\r\n[Mirror酱CDK下载](https://www.mirrorchyan.com/test)"
        result = _parse_release_body(body)
        assert "Mirror酱" in result

    def test_preserves_normal_content(self):
        body = "## v1.0.0\n- Bug fixes\n- Performance improvements"
        result = _parse_release_body(body)
        assert "Bug fixes" in result
        assert "Performance" in result

    def test_image_with_complex_url(self):
        body = "![alt text](https://github.com/user/repo/assets/abc123/def456.png)"
        result = _parse_release_body(body)
        assert "alt text" not in result
        assert "github.com" not in result


class TestUpdateStatus:
    def test_success_value(self):
        assert UpdateStatus.SUCCESS.value == 1

    def test_update_available_value(self):
        assert UpdateStatus.UPDATE_AVAILABLE.value == 2

    def test_failure_value(self):
        assert UpdateStatus.FAILURE.value == 0

    def test_all_members(self):
        assert len(UpdateStatus) == 3


@pytest.mark.parametrize("recovered", [True, False])
def test_public_beta_empty_response_reports_correct_gui_status(monkeypatch, recovered):
    config = Mock(update_source="GitHub", mirrorchyan_cdk="test",
                  update_prerelease_enable=True, update_full_enable=True,
                  custom_update_source="", version="v2026.10.16")
    monkeypatch.setattr(check_update, "cfg", config)
    monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
    monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
    monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
    monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[1])
    release = {"tag_name": "v2026.10.23-beta1", "body": "- 公测更新说明",
               "assets": [{"browser_download_url": "https://example.com/app_full.zip"}]}
    get = Mock(side_effect=[Mock(status_code=200, json=Mock(return_value=[])),
                            Mock(status_code=200, json=Mock(return_value=[release] if recovered else []))])
    monkeypatch.setattr(version_check.requests, "get", get)
    mirror = Mock()
    monkeypatch.setattr(version_check, "_check_mirrorchyan", mirror)
    thread = check_update.UpdateThread(5, False)
    statuses = []
    thread.updateSignal.connect(statuses.append)

    thread.run()

    assert get.call_count == 2
    mirror.assert_not_called()
    if recovered:
        assert statuses == [UpdateStatus.UPDATE_AVAILABLE]
        assert thread.version == release["tag_name"]
        assert thread.title == check_update.tr("发现新版本")
        assert thread.github_assert_url == "https://example.com/app_full.zip"
    else:
        assert statuses == [UpdateStatus.FAILURE]
        assert "更新接口未返回有效版本信息" in thread.error_msg


def test_gui_reports_api_403_when_releases_page_is_unavailable(monkeypatch):
    config = Mock(update_source="GitHub", mirrorchyan_cdk="", update_prerelease_enable=False,
                  update_full_enable=True, custom_update_source="", version="v2026.11.8")
    monkeypatch.setattr(check_update, "cfg", config)
    monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
    monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
    monkeypatch.setattr(version_check, "get_github_api_auth_headers", lambda: {})
    monkeypatch.setattr(version_check, "_find_fastest_api", lambda urls, **kwargs: urls[0])
    get = Mock(side_effect=[Mock(status_code=403), Mock(status_code=503)])
    monkeypatch.setattr(version_check.requests, "get", get)

    thread = check_update.UpdateThread(5, False)
    statuses = []
    thread.updateSignal.connect(statuses.append)
    thread.run()

    assert statuses == [UpdateStatus.FAILURE]
    assert "HTTP 403" in thread.error_msg
    assert "HTTP 503" in thread.error_msg
    assert get.call_count == 2


def test_gui_mirrorchyan_source_does_not_call_github(monkeypatch):
    config = Mock(update_source="MirrorChyan", mirrorchyan_cdk="my-cdk",
                  update_prerelease_enable=False, update_full_enable=False,
                  custom_update_source="", version="v2026.10.16")
    monkeypatch.setattr(check_update, "cfg", config)
    monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
    monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
    github_mock = Mock(side_effect=AssertionError("unexpected GitHub check"))
    monkeypatch.setattr(version_check, "_check_github", github_mock)
    mirror_info = version_check.UpdateInfo(
        "MirrorChyan", "https://mirrorchyan.com/dl/app.zip", "app.zip", "v2026.12.2",
        release_note="Mirror 更新说明",
    )
    mirror_mock = Mock(return_value=mirror_info)
    monkeypatch.setattr(version_check, "_check_mirrorchyan", mirror_mock)

    thread = check_update.UpdateThread(5, False)
    statuses = []
    thread.updateSignal.connect(statuses.append)
    thread.run()

    assert statuses == [UpdateStatus.UPDATE_AVAILABLE]
    assert thread.source == "MirrorChyan"
    assert thread.mirrorchyan_assert_url == "https://mirrorchyan.com/dl/app.zip"
    assert thread.github_assert_url == ""
    assert thread.html_url == "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.2"
    github_mock.assert_not_called()
    mirror_mock.assert_called_once()


@pytest.mark.parametrize("source, custom_url, expected_mirror", [
    ("GhFast", "", "https://ghfast.top"),
    ("Custom", "https://my-mirror.example.com", "https://my-mirror.example.com/"),
])
def test_gui_ghfast_and_custom_source_only_query_configured_source(monkeypatch, source, custom_url, expected_mirror):
    config = Mock(update_source=source, mirrorchyan_cdk="", update_prerelease_enable=False,
                  update_full_enable=True, custom_update_source=custom_url, version="v2026.10.16")
    monkeypatch.setattr(check_update, "cfg", config)
    monkeypatch.setattr(version_check, "get_local_version", lambda: config.version)
    monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")
    monkeypatch.setattr(version_check, "_check_github", Mock(side_effect=AssertionError("unexpected GitHub check")))

    seen_calls = []

    def fake_mirror(mirror_base, prerelease, current_version, full, proxies, *, source_name):
        seen_calls.append((mirror_base, source_name))
        return version_check.UpdateInfo(
            source_name,
            f"{mirror_base}/https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.2/March7thAssistant_full.7z",
            "March7thAssistant_full.7z",
            "v2026.12.2",
            html_url="https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.2",
            api_base=None,
            mirror_base=mirror_base,
        )

    monkeypatch.setattr(version_check, "_check_github_mirror", fake_mirror)
    thread = check_update.UpdateThread(5, False)
    statuses = []
    thread.updateSignal.connect(statuses.append)
    thread.run()

    assert statuses == [UpdateStatus.UPDATE_AVAILABLE]
    assert seen_calls == [(expected_mirror, source)]
    assert thread.source == source
    assert thread.mirror_base == expected_mirror
    assert thread.github_assert_url.startswith(expected_mirror + "/")
