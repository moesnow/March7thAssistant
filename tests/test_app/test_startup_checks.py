import json
from functools import partial
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from PySide6.QtWidgets import QWidget

from app.tools import announcement, check_update


@pytest.mark.parametrize("pending", ["mirror_head", "version", "announcement", "image"])
def test_quit_during_network_check(qtbot, monkeypatch, pending):
    entered, release, returned = Event(), Event(), Event()
    requests_after_cancel = []
    owner = QWidget()
    qtbot.addWidget(owner)
    owner.setDetectedUpdateVersion = Mock()
    dialog = Mock()
    monkeypatch.setattr(announcement, "MessageBoxAnnouncement", dialog)
    # fetch_announcements 的默认参数已绑定原始源列表；显式传参才能限制为单源，
    # 避免并发备用源中已启动的 HTTP 线程在取消后才进入 mock，造成误报。
    monkeypatch.setattr(announcement, "fetch_announcements", partial(
        announcement.fetch_announcements,
        urls=("https://m7a.top/assets/config/announcements.json",),
    ))
    monkeypatch.setattr(announcement, "load_dismissed_announcements", lambda: {})
    monkeypatch.setattr(announcement, "mark_announcement_dismissed", Mock())
    monkeypatch.setattr(check_update, "cfg", SimpleNamespace(
        update_source="GitHub", mirrorchyan_cdk="", update_prerelease_enable=False,
        update_full_enable=False, version="v1.0", check_update=False,
    ))
    monkeypatch.setattr("module.update.version_check.get_github_api_auth_headers", lambda: {})
    if pending == "mirror_head":
        # 构造多个测速地址以触发 _find_fastest_api 的并发 HEAD 测速路径，验证退出时可即时取消。
        monkeypatch.setattr(
            "module.update.version_check._GITHUB_API_URLS",
            ["https://example.com/mirror1/releases/latest", "https://example.com/mirror2/releases/latest"],
        )
    elif pending == "version":
        # 只测速一个地址，让测试在版本请求处取消，避免其他测速线程尚未发出请求。
        monkeypatch.setattr("module.update.version_check._GITHUB_API_URLS", ["https://example.com/releases/latest"])

    def request(session, method, url, **kwargs):
        if method.upper() == "HEAD":
            stage = "mirror_head"
        elif url.endswith("announcements.json"):
            stage = "announcement"
        elif url.endswith("test.png"):
            stage = "image"
        else:
            stage = "version"
        if stage != pending and getattr(owner, "_quitting", False):
            requests_after_cancel.append(stage)
        if stage == pending:
            assert kwargs["timeout"] > 0
            entered.set()
            release.wait(3)
            returned.set()
        response = requests.Response()
        response.status_code = 200
        if stage == "announcement":
            response._content = json.dumps([
                {
                    "id": "test-ann",
                    "title": "test",
                    "content": "test",
                    "dismiss": "always",
                    "image": {"type": "normal", "url": "https://example.com/test.png"},
                }
            ]).encode("utf-8")
        else:
            response._content = json.dumps({"tag_name": "v1.0"}).encode("utf-8")
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    if pending in ("mirror_head", "version"):
        check_update.checkUpdate(owner, flag=True)
        worker = owner.update_thread
    else:
        announcement.checkAnnouncement(owner)
        worker = owner.announcement_thread
    try:
        assert entered.wait(3)
        owner._quitting = True
        worker.cancelAndWait()
        assert not worker.isRunning()
        assert not returned.is_set(), "退出不应等待阻塞的 HTTP 调用"
        qtbot.wait(10)
        owner.setDetectedUpdateVersion.assert_not_called()
        dialog.assert_not_called()
    finally:
        release.set()
        worker.cancelAndWait()
    assert requests_after_cancel == []


@pytest.mark.parametrize("cancel", [False, True])
def test_queued_check_results_respect_quit(qtbot, monkeypatch, cancel):
    owner = QWidget()
    qtbot.addWidget(owner)
    owner.setDetectedUpdateVersion = Mock()
    dialog = Mock()
    monkeypatch.setattr(announcement, "MessageBoxAnnouncement", dialog)
    monkeypatch.setattr(announcement, "load_dismissed_announcements", lambda: {})
    monkeypatch.setattr(announcement, "mark_announcement_dismissed", Mock())
    monkeypatch.setattr(check_update, "check_for_update", Mock(return_value=None))
    monkeypatch.setattr(announcement.requests, "get", Mock(return_value=Mock(json=lambda: [
        {
            "id": "queued-ann",
            "title": "标题",
            "content": "内容",
            "image": {"type": "qrCode", "url": "https://example.com"},
        }
    ])))
    check_update.checkUpdate(owner, silent=True)
    announcement.checkAnnouncement(owner)
    for worker in (owner.update_thread, owner.announcement_thread):
        assert worker.wait(3000)
        if cancel:
            worker.cancelAndWait()
    if cancel:
        qtbot.wait(20)
        owner.setDetectedUpdateVersion.assert_not_called()
        dialog.assert_not_called()
    else:
        qtbot.waitUntil(lambda: owner.setDetectedUpdateVersion.called and dialog.called)
        owner.setDetectedUpdateVersion.assert_called_once_with(None)
        title, content, image, parent = dialog.call_args.args
        assert (title, content, parent) == ("标题", "内容", owner)
        assert not image.isNull()
