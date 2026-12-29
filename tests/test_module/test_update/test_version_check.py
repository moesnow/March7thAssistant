from unittest.mock import Mock, call

import pytest
import requests

from module.config import cfg
from module.update import release_manifest, version_check
from module.update.version_check import (
    is_update_available,
    normalize_sha256,
    pick_asset,
)


def _manifest_note(tag: str, assets: tuple[release_manifest.ReleaseAssetMeta, ...], text: str = "- 更新说明") -> str:
    manifest = release_manifest.ReleaseManifest(version=1, tag=tag, assets=assets)
    return release_manifest.embed_manifest_comment(
        f"{text}<!-- m7a:hide -->\n\n"
        f"[已有 Mirror酱 CDK？前往 Mirror酱 高速下载](https://mirrorchyan.com/zh/download?rid=March7thAssistant&os=&arch=&channel=stable&source=m7a-release)\n"
        f"<!-- /m7a:hide -->",
        manifest,
    )


SAMPLE_MANIFEST_ASSETS = (
    release_manifest.ReleaseAssetMeta("March7thAssistant_full.7z", "windows", "x64", "full", 493746442, "a" * 64),
    release_manifest.ReleaseAssetMeta("March7thAssistant_full.zip", "windows", "x64", "full", 749062868, "b" * 64),
    release_manifest.ReleaseAssetMeta("update.7z", "windows", "x64", "update", 186202828, "c" * 64),
    release_manifest.ReleaseAssetMeta("March7thAssistant_full_macos_arm64.dmg", "macos", "arm64", "full", 223092224, "d" * 64),
    release_manifest.ReleaseAssetMeta("March7thAssistant_full_android.apk", "android", "universal", "full", 178010485, "e" * 64),
)


class TestIsUpdateAvailable:
    def test_newer_version_available(self):
        assert is_update_available("1.1.0", "1.0.0") is True

    def test_same_version(self):
        assert is_update_available("1.0.0", "1.0.0") is False

    def test_older_version(self):
        assert is_update_available("0.9.0", "1.0.0") is False

    def test_with_v_prefix(self):
        assert is_update_available("v1.1.0", "v1.0.0") is True

    def test_empty_local(self):
        assert is_update_available("1.0.0", "") is True

    def test_invalid_version_returns_true(self):
        assert is_update_available("invalid", "also_invalid") is True


class TestNormalizeSha256:
    def test_valid_sha256(self):
        sha = "a" * 64
        assert normalize_sha256(sha) == sha

    def test_uppercase(self):
        sha = "A" * 64
        assert normalize_sha256(sha) == "a" * 64

    def test_with_prefix(self):
        sha = f"sha256:{'a' * 64}"
        assert normalize_sha256(sha) == "a" * 64

    def test_empty_string(self):
        assert normalize_sha256("") == ""

    def test_none(self):
        assert normalize_sha256(None) == ""

    def test_invalid_algorithm(self):
        assert normalize_sha256(f"md5:{'a' * 64}") == ""

    def test_too_short(self):
        assert normalize_sha256("abc123") == ""

    def test_too_long(self):
        assert normalize_sha256("a" * 65) == ""

    def test_with_whitespace(self):
        sha = f"  {'a' * 64}  "
        assert normalize_sha256(sha) == "a" * 64


class TestPickAsset:
    def test_pick_full(self):
        assets = [
            {"browser_download_url": "https://example.com/app.zip"},
            {"browser_download_url": "https://example.com/app-full.zip"},
        ]
        result = pick_asset(assets, full=True)
        assert result is not None
        assert "full" in result["browser_download_url"]

    def test_pick_not_full(self):
        assets = [
            {"browser_download_url": "https://example.com/app-full.zip"},
            {"browser_download_url": "https://example.com/app.zip"},
        ]
        result = pick_asset(assets, full=False)
        assert result is not None
        assert "full" not in result["browser_download_url"]

    def test_empty_assets(self):
        assert pick_asset([], full=True) is None

    def test_no_match(self):
        assets = [
            {"browser_download_url": "https://example.com/app.zip"},
        ]
        assert pick_asset(assets, full=True) is None

    @pytest.mark.parametrize("full, expected", [(False, "update.7z"), (True, "March7thAssistant_full.7z")])
    def test_mixed_android_and_desktop_release(self, full, expected):
        names = [
            "March7thAssistant_full_android.apk",
            "March7thAssistant-android.apk",
            "March7thAssistant_full.7z",
            "March7thAssistant_full.zip",
            "update.7z",
        ]
        assets = [
            {"name": name, "browser_download_url": f"https://example.com/download/v2026.11.14/{name}"}
            for name in names
        ]
        assert pick_asset(assets, full=full)["name"] == expected


@pytest.fixture
def github_release():
    return {
        "tag_name": "v2026.10.23-beta1",
        "body": "- 公测更新说明",
        "html_url": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.10.23-beta1",
        "assets": [
            {"name": "update.7z", "browser_download_url": "https://example.com/update.7z"},
            {"name": "app_full.zip", "browser_download_url": "https://example.com/app_full.zip",
             "digest": "sha256:" + "a" * 64},
        ],
    }


def github_response(data):
    return Mock(status_code=200, json=Mock(return_value=data))


def mirror_response(version_name: str, release_note: str, **extra):
    data = {"version_name": version_name, "release_note": release_note, **extra}
    return Mock(status_code=200, json=Mock(return_value={"code": 0, "msg": "ok", "data": data}))


@pytest.fixture
def github_api(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setitem(cfg.config, "github_token", "")
    monkeypatch.setattr(version_check, "is_macos_bundle_update_supported", lambda **kwargs: False)
    fastest = Mock(side_effect=lambda urls, **kwargs: urls[0])
    get = Mock()
    monkeypatch.setattr(version_check, "_find_fastest_api", fastest)
    monkeypatch.setattr(version_check.requests, "get", get)
    # 单测不连接网络，包括测速请求。
    monkeypatch.setattr(version_check.requests, "head", Mock(side_effect=AssertionError("unexpected HEAD")))
    return fastest, get


class TestCheckGithub:
    def test_only_official_github_api_base_is_configured(self):
        assert version_check.GITHUB_API_BASES == (
            "https://api.github.com/repos/moesnow/March7thAssistant",
        )

    @pytest.mark.parametrize("full", [True, False])
    def test_official_api_success_skips_fastest_ping_and_mirrorchyan(self, github_api, github_release, full):
        fastest, get = github_api
        get.return_value = github_response([github_release])
        proxies = {"https": "http://127.0.0.1:7890"}

        result = version_check._check_github(True, "v2026.10.16", full, proxies)

        urls = version_check._GITHUB_API_PRERELEASE_URLS
        assert urls == [f"{version_check.GITHUB_API_BASE}/releases?per_page=1"]
        fastest.assert_not_called()
        assert get.call_args_list == [call(urls[0], timeout=10, proxies=proxies)]
        assert result.version == github_release["tag_name"]
        assert result.release_note == github_release["body"]
        assert result.html_url == github_release["html_url"]
        assert result.api_base == version_check.GITHUB_API_BASE
        assert result.file_name == ("app_full.zip" if full else "update.7z")
        assert result.sha256 == ("a" * 64 if full else "")

    @pytest.mark.parametrize("invalid", [[], {}, None, "bad response", [None], [{}],
                                         [{"tag_name": None}], [{"tag_name": 123}],
                                         [{"tag_name": ""}], [{"tag_name": "not-a-version"}]])
    def test_invalid_data_from_github_and_failed_mirror_is_a_clear_failure(self, github_api, invalid):
        _, get = github_api
        get.side_effect = [github_response(invalid), requests.ConnectionError("mirror offline")]

        with pytest.raises(version_check.VersionCheckError, match="更新接口未返回有效版本信息") as error:
            version_check._check_github(True, "v2026.10.16")

        assert get.call_count == 2
        assert error.value.__cause__ is not None
        assert str(error.value) == "检测更新失败: 更新接口未返回有效版本信息，请稍后重试"
        assert error.value.reason == "更新接口未返回有效版本信息"

    def test_failed_check_preserves_http_status_when_mirror_fallback_also_fails(self, github_api):
        _, get = github_api
        get.side_effect = [Mock(status_code=502), requests.Timeout("mirror timed out")]

        with pytest.raises(version_check.VersionCheckError) as error:
            version_check._check_github(False, "v2026.10.16")

        assert error.value.reason == "更新接口未返回有效版本信息 (HTTP 502)"
        assert str(error.value).endswith("请稍后重试 (HTTP 502)")

    @pytest.mark.parametrize("failure", [requests.Timeout("timed out"),
                                         requests.ConnectionError("offline"),
                                         ValueError("invalid JSON"), 502])
    @pytest.mark.parametrize("full, expected_name, expected_sha", [
        (True, "March7thAssistant_full.7z", "a" * 64),
        (False, "update.7z", "c" * 64),
    ])
    def test_github_failure_falls_back_to_mirrorchyan_without_cdk_and_recovers_manifest(
        self, github_api, failure, full, expected_name, expected_sha,
    ):
        _, get = github_api
        tag = "v2026.12.26"
        note = _manifest_note(tag, SAMPLE_MANIFEST_ASSETS, "- 无 CDK 恢复说明")
        gh_resp = Mock(status_code=failure) if isinstance(failure, int) else failure
        if isinstance(failure, ValueError):
            gh_resp = Mock(status_code=200, json=Mock(side_effect=failure))
        get.side_effect = [gh_resp, mirror_response(tag, note)]

        result = version_check._check_github(False, "v2026.12.25", full=full)

        assert get.call_count == 2
        mirror_url = get.call_args_list[1].args[0]
        assert mirror_url.startswith("https://mirrorchyan.com/api/resources/March7thAssistant/latest?")
        assert "cdk=" not in mirror_url
        assert "channel=beta" not in mirror_url
        assert result is not None
        assert result.source == "GitHub"
        assert result.version == tag
        assert result.file_name == expected_name
        assert result.url == f"https://github.com/moesnow/March7thAssistant/releases/download/{tag}/{expected_name}"
        assert result.sha256 == expected_sha
        assert result.html_url == f"https://github.com/moesnow/March7thAssistant/releases/tag/{tag}"
        assert result.release_note == note
        assert result.api_base is None

    def test_github_failure_on_prerelease_queries_mirrorchyan_beta_without_cdk(self, github_api):
        _, get = github_api
        tag = "v2026.12.27-beta1"
        note = _manifest_note(tag, SAMPLE_MANIFEST_ASSETS)
        get.side_effect = [requests.ConnectionError("offline"), mirror_response(tag, note)]

        result = version_check._check_github(True, "v2026.12.26", full=True)

        assert result is not None
        assert result.version == tag
        mirror_url = get.call_args_list[1].args[0]
        assert "channel=beta" in mirror_url
        assert "cdk=" not in mirror_url

    def test_github_failure_mirrorchyan_confirms_up_to_date(self, github_api):
        _, get = github_api
        get.side_effect = [requests.Timeout("offline"), mirror_response("v2026.12.26", "placeholder")]

        assert version_check._check_github(False, "v2026.12.26") is None
        assert get.call_count == 2

    def test_github_failure_mirrorchyan_missing_manifest_keeps_github_error(self, github_api):
        _, get = github_api
        get.side_effect = [Mock(status_code=502), mirror_response("v2026.12.26", "- 没有清单的旧日志")]

        with pytest.raises(version_check.VersionCheckError) as error:
            version_check._check_github(False, "v2026.12.25")

        assert "HTTP 502" in error.value.reason

    def test_github_failure_mirrorchyan_rejects_prerelease_on_stable_channel(self, github_api):
        _, get = github_api
        note = _manifest_note("v2026.12.27-beta1", SAMPLE_MANIFEST_ASSETS)
        get.side_effect = [Mock(status_code=502), mirror_response("v2026.12.27-beta1", note)]

        with pytest.raises(version_check.VersionCheckError) as error:
            version_check._check_github(False, "v2026.12.25")

        assert "HTTP 502" in error.value.reason

    def test_github_failure_require_asset_false_recovers_without_manifest(self, github_api):
        _, get = github_api
        get.side_effect = [requests.ConnectionError("offline"), mirror_response("v2026.12.26", "- 旧日志")]

        result = version_check._check_github(False, "v2026.12.25", require_asset=False)

        assert result is not None
        assert result.version == "v2026.12.26"
        assert result.url == ""
        assert result.html_url == "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.26"
        assert result.release_note == "- 旧日志"
        assert result.api_base is None

    @pytest.mark.parametrize("prerelease", [True, False])
    @pytest.mark.parametrize("current_version", ["v2026.10.23-beta1", "v2026.10.24"])
    def test_valid_current_or_older_release_is_up_to_date(
        self, github_api, github_release, prerelease, current_version,
    ):
        _, get = github_api
        # 判断已是最新版本不依赖下载资源是否存在。
        github_release.pop("assets")
        get.return_value = github_response([github_release] if prerelease else github_release)

        assert version_check._check_github(prerelease, current_version) is None
        get.assert_called_once()

    def test_stable_release_uses_official_latest_endpoint(self, github_api, github_release):
        _, get = github_api
        github_release["tag_name"] = "v2026.10.23"
        get.return_value = github_response(github_release)

        result = version_check._check_github(False, "v2026.10.16")

        assert result.version == "v2026.10.23"
        assert result.api_base == version_check.GITHUB_API_BASE
        get.assert_called_once_with(version_check._GITHUB_API_URLS[0], timeout=10, proxies=None)

    @pytest.mark.parametrize("configured, expected", [("", "env-token"), ("  gui-token  ", "gui-token")])
    def test_token_attaches_auth_header_to_official_api(self, github_api, github_release, monkeypatch, configured, expected):
        fastest, get = github_api
        monkeypatch.setenv("GITHUB_TOKEN", " env-token ")
        monkeypatch.setitem(cfg.config, "github_token", configured)
        get.return_value = github_response([github_release])

        assert version_check._check_github(True, "v2026.10.16").version == github_release["tag_name"]
        fastest.assert_not_called()
        get.assert_called_once_with(
            version_check._GITHUB_API_PRERELEASE_URLS[0], timeout=10, proxies=None,
            headers={"Authorization": f"Bearer {expected}"}, allow_redirects=False,
        )

    def test_token_is_never_sent_to_mirrorchyan_fallback(self, github_api, monkeypatch):
        _, get = github_api
        monkeypatch.setenv("GITHUB_TOKEN", "env-token")
        tag = "v2026.12.26"
        note = _manifest_note(tag, SAMPLE_MANIFEST_ASSETS)
        get.side_effect = [Mock(status_code=401), mirror_response(tag, note)]

        result = version_check._check_github(False, "v2026.12.25")
        assert result is not None and result.version == tag
        assert get.call_count == 2
        assert "headers" not in get.call_args_list[1].kwargs


class TestCheckForUpdateRouting:
    def test_mirrorchyan_source_with_cdk_queries_mirrorchyan_directly_without_github(self, github_api, monkeypatch):
        _, get = github_api
        monkeypatch.setattr(version_check, "supports_in_app_update", lambda platform_name=None: True)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.25")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")

        note = _manifest_note("v2026.12.26", SAMPLE_MANIFEST_ASSETS)
        get.return_value = mirror_response(
            "v2026.12.26",
            note,
            url="https://cdn.mirrorchyan.com/dl/March7thAssistant.zip",
            sha256="f" * 64,
        )

        info = version_check.check_for_update("MirrorChyan", "MY-CDK", prerelease=False)

        assert get.call_count == 1
        called_url = get.call_args.args[0]
        assert called_url.startswith("https://mirrorchyan.com/api/resources/March7thAssistant/latest?")
        assert "cdk=MY-CDK" in called_url
        assert info is not None
        assert info.source == "MirrorChyan"
        assert info.version == "v2026.12.26"
        assert info.html_url == "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.26"
        assert info.api_base is None

    @pytest.mark.parametrize("source, cdk", [
        ("MirrorChyan", ""),
        ("MirrorChyan", "   "),
        ("GitHub", "UNUSED-CDK"),
        ("GitHub", ""),
    ])
    def test_other_sources_or_empty_cdk_try_github_first_then_mirrorchyan_without_cdk(
        self, github_api, monkeypatch, source, cdk,
    ):
        _, get = github_api
        monkeypatch.setattr(version_check, "supports_in_app_update", lambda platform_name=None: True)
        monkeypatch.setattr(version_check, "get_local_version", lambda: "v2026.12.25")
        monkeypatch.setattr(version_check, "get_update_download_requests_proxies", lambda: None)
        monkeypatch.setattr(version_check, "get_update_requests_proxy_description", lambda: "")

        note = _manifest_note("v2026.12.26", SAMPLE_MANIFEST_ASSETS)
        get.side_effect = [requests.ConnectionError("github blocked"), mirror_response("v2026.12.26", note)]

        info = version_check.check_for_update(source, cdk, prerelease=False, full=True)

        assert get.call_count == 2
        assert get.call_args_list[0].args[0] == version_check._GITHUB_API_URLS[0]
        mirror_url = get.call_args_list[1].args[0]
        assert mirror_url.startswith("https://mirrorchyan.com/api/resources/March7thAssistant/latest?")
        assert "cdk=" not in mirror_url
        assert info is not None
        assert info.source == "GitHub"
        assert info.file_name == "March7thAssistant_full.7z"
        assert info.sha256 == "a" * 64


@pytest.mark.parametrize("prerelease, full", [(False, True), (True, False)])
def test_403_uses_official_release_page_and_tag_assets(github_api, monkeypatch, prerelease, full):
    fastest, get = github_api
    releases = "https://github.com/moesnow/March7thAssistant/releases"
    tag = "v2026.12.1-beta" if prerelease else "v2026.12.1"
    if prerelease:
        api_url = version_check._GITHUB_API_PRERELEASE_URLS[0]
        expected_api_call = call(api_url, timeout=10, proxies=None)
        page_url = releases
        page = Mock(status_code=200, text=(
            f'<include-fragment src="{releases}/expanded_assets/{tag}"></include-fragment>'
            f'<include-fragment src="{releases}/expanded_assets/v2026.11.17"></include-fragment>'
        ))
    else:
        monkeypatch.setenv("GITHUB_TOKEN", "env-token")
        api_url = version_check._GITHUB_API_URLS[0]
        expected_api_call = call(api_url, timeout=10, proxies=None, allow_redirects=False,
                                 headers={"Authorization": "Bearer env-token"})
        page_url = releases + "/latest"
        page = Mock(status_code=302, headers={"Location": f"/moesnow/March7thAssistant/releases/tag/{tag}"})

    assets = Mock(status_code=200, text=f'''
        <li><a href="https://example.com/moesnow/March7thAssistant/releases/download/{tag}/fake_full.7z">镜像</a></li>
        <li><a href="{releases}/download/v2026.11.17/old_full.7z">旧版</a></li>
        <li><a href="{releases}/download/{tag}/March7thAssistant_full_android.apk">APK</a></li>
        <li><a href="/moesnow/March7thAssistant/releases/download/{tag}/March7thAssistant_full.7z">完整包</a>
            <clipboard-copy value="sha256:{'a' * 64}"></clipboard-copy></li>
        <li><a href="{releases}/download/{tag}/update.7z">更新包</a>
            <clipboard-copy value="sha256:{'b' * 64}"></clipboard-copy></li>
    ''')
    get.side_effect = [Mock(status_code=403), page, assets]
    result = version_check._check_github(prerelease, "v2026.11.17", full)

    name = "March7thAssistant_full.7z" if full else "update.7z"
    assert result.version == tag
    assert result.html_url == f"{releases}/tag/{tag}"
    assert result.url == f"{releases}/download/{tag}/{name}"
    assert result.file_name == name
    assert result.sha256 == ("a" if full else "b") * 64
    assert result.api_base is None
    assert get.call_args_list == [
        expected_api_call,
        call(page_url, timeout=10, proxies=None, allow_redirects=False),
        call(f"{releases}/expanded_assets/{tag}", timeout=10, proxies=None, allow_redirects=False),
    ]
    fastest.assert_not_called()


def test_403_and_releases_page_failure_falls_back_to_mirrorchyan_without_cdk(github_api):
    _, get = github_api
    tag = "v2026.12.26"
    note = _manifest_note(tag, SAMPLE_MANIFEST_ASSETS)
    get.side_effect = [Mock(status_code=403), Mock(status_code=503), mirror_response(tag, note)]

    result = version_check._check_github(False, "v2026.12.25", full=True)

    assert result is not None
    assert result.source == "GitHub"
    assert result.version == tag
    assert result.file_name == "March7thAssistant_full.7z"
    assert result.sha256 == "a" * 64
    assert get.call_count == 3


def test_403_does_not_fetch_assets_when_up_to_date(github_api):
    _, get = github_api
    get.side_effect = [Mock(status_code=403), Mock(status_code=302, headers={
        "Location": "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.11.17",
    })]

    assert version_check._check_github(False, "v2026.11.17") is None
    assert get.call_count == 2


def test_403_rejects_unofficial_latest_redirect_and_reports_error_when_mirror_fails(github_api):
    _, get = github_api
    get.side_effect = [
        Mock(status_code=403),
        Mock(status_code=302, headers={
            "Location": "https://example.com/moesnow/March7thAssistant/releases/tag/v2026.11.17",
        }),
        requests.ConnectionError("mirror offline"),
    ]

    with pytest.raises(version_check.VersionCheckError, match="GitHub API 返回 HTTP 403") as error:
        version_check._check_github(False, "v2026.11.8")
    assert "HTTP 403" in error.value.reason
    assert "更新接口未返回有效版本信息" in error.value.reason
    assert "请稍后重试" not in error.value.reason
    assert "请稍后重试" in str(error.value)
    assert get.call_count == 3


def test_get_local_version_uses_windows_long_path(tmp_path, monkeypatch):
    import os
    import shutil
    import sys
    from module.update.extractor import to_windows_long_path

    if sys.platform != "win32":
        pytest.skip("Windows 扩展路径")
    deep_install = tmp_path.joinpath(*["v" + "b" * 50 for _ in range(5)])
    version_file = deep_install / "assets" / "config" / "version.txt"
    os.makedirs(to_windows_long_path(str(version_file.parent)), exist_ok=True)
    try:
        assert len(str(version_file)) >= 260
        with open(to_windows_long_path(str(version_file)), "w", encoding="utf-8") as stream:
            stream.write("v2026.12.8\n")
        orig_to_long = version_check.to_windows_long_path
        monkeypatch.setattr(
            version_check,
            "to_windows_long_path",
            lambda p: to_windows_long_path(str(version_file)) if p == "./assets/config/version.txt" else orig_to_long(p),
        )
        assert version_check.get_local_version() == "v2026.12.8"
    finally:
        shutil.rmtree(to_windows_long_path(str(tmp_path / ("v" + "b" * 50))), ignore_errors=True)
