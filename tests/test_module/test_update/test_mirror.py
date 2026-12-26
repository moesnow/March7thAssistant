from threading import Barrier
from unittest.mock import Mock

import pytest
import requests

from module.update import mirror
from module.update.mirror import MirrorHealth, ProbeResult, probe_api, probe_download, rank_download_mirrors


API_URL = "https://api.github.com/repos/o/r/releases/latest"
URL = "https://github.com/o/r/releases/download/v1/app.zip"
PREFIX = "https://mirror.test/"


@pytest.mark.parametrize("total, end", [(4096, 1023), (500, 499)])
def test_partial_request(total, end):
    http = Mock()
    response = http.get.return_value
    response.status_code = 206
    response.headers = {"Content-Range": f"bytes 0-{end}/{total}"}
    result = probe_download(PREFIX, URL, expected_size=total, timeout=2, http=http)
    assert result.ok and result.total_size == total and result.error is None
    assert result.latency >= 0
    assert http.get.call_args.args == (PREFIX + URL,)
    kwargs = http.get.call_args.kwargs
    assert kwargs["headers"]["Range"] == "bytes=0-1023"
    assert kwargs["timeout"] == 2 and kwargs["stream"] is True
    response.close.assert_called_once()


@pytest.mark.parametrize("status, content_range, mime", [
    (200, "bytes 0-1023/4096", ""),
    (206, "bytes 0-1023/4096", "Text/HTML; charset=utf-8"),
    (206, "bytes 0-1023/5000", ""),
    (206, "bytes 1-1024/4096", ""),
    (206, "bytes 0-1023/*", ""),
    (206, "", ""),
])
def test_rejected_responses_are_closed(status, content_range, mime):
    http = Mock()
    response = http.get.return_value
    response.status_code = status
    response.headers = {"Content-Range": content_range, "Content-Type": mime}
    result = probe_download(None, URL, expected_size=4096, http=http)
    assert not result.ok and result.error
    assert http.get.call_args.args == (URL,)
    response.close.assert_called_once()


@pytest.mark.parametrize("probe, url", [(probe_download, URL), (probe_api, API_URL)])
def test_timeout(probe, url):
    http = Mock()
    http.get.side_effect = requests.Timeout()
    result = probe(PREFIX, url, http=http)
    assert not result.ok and result.error == "Timeout"


@pytest.mark.parametrize("status, payload, ok", [
    (200, {"tag_name": "v1"}, True),
    (200, {"tag_name": " "}, False),
    (200, [{"tag_name": "v1"}], False),
    (200, {}, False),
    (302, {"tag_name": "v1"}, False),
])
def test_api_requires_release(status, payload, ok):
    http = Mock()
    http.get.return_value.status_code = status
    http.get.return_value.json.return_value = payload
    assert probe_api(PREFIX, API_URL, http=http).ok is ok
    assert http.get.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("probe, url", [(probe_download, URL), (probe_api, API_URL)])
def test_mirror_receives_no_session_auth(probe, url, monkeypatch):
    session = requests.Session()
    session.headers["Authorization"] = "Bearer test-only"
    session.auth = ("example", "test-only")
    send = Mock(return_value=Mock(status_code=403))
    monkeypatch.setattr(session, "send", send)
    probe(PREFIX, url, http=session)
    prepared = send.call_args.args[0]
    assert prepared.url == PREFIX + url
    assert "Authorization" not in prepared.headers
    assert session.headers["Authorization"] == "Bearer test-only"


def test_concurrent_ranking_and_cooldown(monkeypatch):
    now = 0
    health = MirrorHealth(clock=lambda: now)
    barrier = Barrier(3, timeout=5)
    outcomes = {None: ProbeResult(True, 0.8), PREFIX: ProbeResult(False, 0.1), "other": ProbeResult(True, 0.2)}

    def probe(prefix, *args, **kwargs):
        barrier.wait()
        return outcomes[prefix]

    monkeypatch.setattr(mirror, "probe_download", probe)
    assert rank_download_mirrors(URL, outcomes, health=health) == ["other", None]
    skipped = Mock()
    monkeypatch.setattr(mirror, "probe_download", skipped)
    now = 599
    assert rank_download_mirrors(URL, [PREFIX], health=health) == []
    skipped.assert_not_called()
    now = 600
    assert health.is_available(PREFIX)
    health.mark_failure(None)
    assert not health.is_available(None)
    health.mark_success(None)
    assert health.is_available(None)
