from email.message import Message
from io import BytesIO
from threading import Barrier
from types import SimpleNamespace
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


def _record_redirects(monkeypatch, *locations, cookie=None):
    # 保留 Session 的请求准备和重定向逻辑，只替换凭据查询和网络传输。
    monkeypatch.setattr(requests.sessions, "get_netrc_auth", lambda url: ("example", "test-only"))
    sent = []

    def send(adapter, request, **kwargs):
        sent.append(request)
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.raw = BytesIO()
        if len(sent) <= len(locations):
            response.status_code = 302
            response.headers["Location"] = locations[len(sent) - 1]
            if len(sent) == 1 and cookie:
                # requests 从底层 HTTP 响应提取 Cookie，而非从 Response.headers 提取。
                headers = Message()
                headers["Set-Cookie"] = cookie
                response.raw._original_response = SimpleNamespace(msg=headers)
        else:
            response.status_code = 206
            response.headers["Content-Range"] = "bytes 0-1023/4096"
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return sent


def test_download_redirects_stay_anonymous(monkeypatch):
    sent = _record_redirects(monkeypatch, "/redirect", "https://cdn.test/app.zip")
    with requests.Session() as session:
        close = Mock(wraps=session.close)
        monkeypatch.setattr(session, "close", close)
        session.headers["Authorization"] = "Bearer test-only"
        result = probe_download(PREFIX, URL, expected_size=4096, http=session)
        assert session.trust_env and session.headers["Authorization"] == "Bearer test-only"
        close.assert_not_called()

    assert result.ok
    assert [r.url for r in sent] == [PREFIX + URL, PREFIX + "redirect", "https://cdn.test/app.zip"]
    assert all("Authorization" not in r.headers for r in sent)
    assert all(r.headers["Range"] == "bytes=0-1023" for r in sent)


@pytest.mark.parametrize("location", [
    "/files/下载.zip".encode("utf-8").decode("latin-1"),
    "/files/%E4%B8%8B%E8%BD%BD.zip",
])
def test_download_redirect_location_utf8(monkeypatch, location):
    sent = _record_redirects(monkeypatch, location)
    assert probe_download(PREFIX, URL, expected_size=4096).ok
    assert sent[-1].path_url == "/files/%E4%B8%8B%E8%BD%BD.zip"
    assert "Authorization" not in sent[-1].headers


def test_default_download_redirect_cookie_scope(monkeypatch):
    sent = _record_redirects(monkeypatch, "/next", "https://cdn.test/final", cookie="sid=test-only; Path=/")
    assert probe_download(PREFIX, URL, expected_size=4096).ok
    assert [r.url for r in sent] == [PREFIX + URL, PREFIX + "next", "https://cdn.test/final"]
    assert sent[1].headers.get("Cookie") == "sid=test-only"
    assert "Cookie" not in sent[2].headers
    assert all("Authorization" not in r.headers for r in sent)

    # 同一个源的下一次独立探测不能复用上次的 Cookie。
    assert probe_download(PREFIX, URL, expected_size=4096).ok
    assert "Cookie" not in sent[-1].headers


def test_download_redirect_loop_closes_responses():
    http = Mock()
    response = http.get.return_value
    response.status_code = 307
    response.headers = {"Location": "/loop"}
    result = probe_download(PREFIX, URL, http=http)
    assert not result.ok and result.error
    assert 1 < http.get.call_count <= 6
    assert response.close.call_count == http.get.call_count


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
