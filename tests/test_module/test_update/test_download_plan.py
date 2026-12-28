import logging
from types import SimpleNamespace

import pytest

from module.update.download_plan import DownloadPlan, build_download_plan


URL = "https://github.com/owner/repo/releases/download/v1/app.zip"
MIRRORS = tuple(f"https://{host}/{URL}" for host in ("gh-proxy.com", "ghfast.top", "ghproxy.net"))


@pytest.mark.parametrize("config", [None, SimpleNamespace(), SimpleNamespace(update_mirror_urls=[])])
def test_defaults_and_legacy_config(config):
    assert build_download_plan(URL, config) == DownloadPlan((URL, *MIRRORS), True, 8, 8)


@pytest.mark.parametrize("direct, mirrors, expected", [
    (True, True, (URL, *MIRRORS)),
    (False, True, MIRRORS),
    (True, False, (URL,)),
    (False, False, (URL,)),
])
def test_source_switches(direct, mirrors, expected, caplog):
    config = SimpleNamespace(update_github_direct_enable=direct, update_mirror_enable=mirrors)
    with caplog.at_level(logging.WARNING, logger="module.update.download_plan"):
        assert build_download_plan(URL, config).urls == expected
    assert ("仅使用直连" in caplog.text) == (not direct and not mirrors)


@pytest.mark.parametrize("priority, expected", [
    ("github_first", (URL, *MIRRORS)),
    ("mirror_first", (*MIRRORS, URL)),
    ("unknown", (URL, *MIRRORS)),
])
def test_priority(priority, expected):
    assert build_download_plan(URL, SimpleNamespace(update_download_priority=priority)).urls == expected


def test_custom_prefixes_and_slice_options():
    config = SimpleNamespace(
        update_mirror_urls=["https://first.test", "", "https://first.test/", "https://second.test/"],
        update_download_priority="mirror_first", update_slice_enable=False,
        update_parallel_connections=4, update_slice_min_size_mb=16,
    )
    assert build_download_plan(URL, config) == DownloadPlan(
        ("https://first.test/" + URL, "https://second.test/" + URL, URL), False, 4, 16,
    )


def test_invalid_sizes_and_empty_url():
    config = SimpleNamespace(update_parallel_connections=0, update_slice_min_size_mb="invalid")
    assert build_download_plan("", config) == DownloadPlan((), True, 8, 8)
