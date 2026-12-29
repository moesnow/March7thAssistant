from __future__ import annotations

from unittest.mock import Mock

import requests
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QWidget

from app.card.messagebox_custom import MessageBoxAnnouncement
from app.tools import announcement
from module.update import announcement_manifest


def _make_png_bytes(width: int = 16, height: int = 16) -> bytes:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0xFFFF66AA)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


class TestDesktopAnnouncementFetcherAndUI:
    def test_primary_urls_and_fallback_routing(self):
        assert announcement.ANNOUNCEMENT_URLS == (
            "https://m7a.top/assets/config/announcements.json",
            "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/announcements.json",
        )
        assert "cdk=" not in announcement.MIRRORCHYAN_ANNOUNCEMENT_API_URL
        assert "current_version=" not in announcement.MIRRORCHYAN_ANNOUNCEMENT_API_URL

        called = []

        class OkResp:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return [{"id": "p1", "title": "主源", "content": "正文"}]

        def fake_primary_ok(url, **kwargs):
            called.append(url)
            if "mirrorchyan.com" in url:
                raise AssertionError("主源成功时不应请求 Mirror酱")
            return OkResp()

        items = announcement.fetch_announcements(http=Mock(get=fake_primary_ok))
        assert [i.id for i in items] == ["p1"]
        assert all("mirrorchyan.com" not in u for u in called)

        ann_m = announcement_manifest.build_announcements_manifest(
            [{"id": "m1", "title": "兜底公告", "content": "来自 Mirror酱"}]
        )
        comment = announcement_manifest.format_announcements_comment(ann_m)

        class MirrorResp:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "code": 0,
                    "data": {
                        "version_name": "v2026.12.26",
                        "release_note": f"正文\n<!-- m7a:hide -->\n{comment}\n<!-- /m7a:hide -->",
                    },
                }

        called.clear()

        def fake_fallback(url, **kwargs):
            called.append(url)
            if "mirrorchyan.com" in url:
                return MirrorResp()
            raise requests.ConnectionError("blocked")

        items_fb = announcement.fetch_announcements(http=Mock(get=fake_fallback))
        assert [i.id for i in items_fb] == ["m1"]
        assert any("mirrorchyan.com" in u for u in called)

    def test_messagebox_announcement_action_button_and_image_scaling(self, qtbot):
        parent = QWidget()
        qtbot.addWidget(parent)
        big_pix = QPixmap.fromImage(QImage.fromData(_make_png_bytes(900, 600)))

        box = MessageBoxAnnouncement(
            "兼容性提示",
            "请使用更新程序升级",
            big_pix,
            parent,
            action_label="查看处理办法",
            action_url="https://m7a.top/docs/#/assets/docs/UpdateBlocked",
        )
        assert box.yesButton.text() == "查看处理办法"
        assert not box.cancelButton.isHidden()
        assert box.imageLabel.pixmap().width() <= 460
        assert box.imageLabel.pixmap().height() <= 320
        image_idx = box.vBoxLayout.indexOf(box.imageLabel)
        spacer_item = box.vBoxLayout.itemAt(image_idx + 1).spacerItem()
        assert spacer_item is not None
        assert spacer_item.sizeHint().height() == 24
        box.close()

        box_bad = MessageBoxAnnouncement(
            "提示",
            "正文",
            None,
            parent,
            action_label="点我",
            action_url="javascript:alert(1)",
        )
        assert box_bad.action_url == ""
        assert box_bad.cancelButton.isHidden()
        box_bad.close()

    def test_unattended_guards_and_dismissed_persistence(self, qtbot, monkeypatch, tmp_path):
        state_file = tmp_path / "announcements_state.json"
        monkeypatch.setattr(announcement, "_dismissed_state_path", lambda: state_file)
        monkeypatch.setattr(announcement.paths, "readonly_role", lambda: False)

        owner_tray = QWidget()
        qtbot.addWidget(owner_tray)
        owner_tray.start_minimized_to_tray = True
        announcement.checkAnnouncement(owner_tray)
        assert not hasattr(owner_tray, "announcement_thread")

        owner_task = QWidget()
        qtbot.addWidget(owner_task)
        owner_task.startup_task = "main"
        announcement.checkAnnouncement(owner_task)
        assert not hasattr(owner_task, "announcement_thread")

        owner = QWidget()
        qtbot.addWidget(owner)
        opened_urls = []
        monkeypatch.setattr(
            announcement.QDesktopServices,
            "openUrl",
            lambda qurl: opened_urls.append(qurl.toString()) or True,
        )
        monkeypatch.setattr(
            announcement,
            "current_desktop_context",
            lambda: announcement_manifest.AnnouncementContext("v2026.12.6", "windows", "frozen"),
        )
        png_bytes = _make_png_bytes(32, 32)

        def fake_get(url, **kwargs):
            resp = Mock(status_code=200)
            resp.raise_for_status = lambda: None
            if url.endswith("banner.png"):
                resp.content = png_bytes
            else:
                resp.json = lambda: [
                    {
                        "id": "update-blocked-test",
                        "title": "兼容性提示",
                        "content": "正文",
                        "action": {
                            "label": "查看处理办法",
                            "url": "https://m7a.top/docs/#/assets/docs/UpdateBlocked",
                        },
                        "image": {"type": "normal", "url": "https://m7a.top/banner.png"},
                        "target": {
                            "platforms": ["windows"],
                            "packages": ["frozen"],
                            "versions": {"min": "v2026.12.5", "max": "v2026.12.7"},
                        },
                    }
                ]
            return resp

        monkeypatch.setattr(announcement.requests, "get", fake_get)
        shown = []

        class FakeBox:
            def __init__(self, title, content, image, parent=None, *, action_label="", action_url=""):
                shown.append(
                    (title, content, image is not None and not image.isNull(), action_label, action_url)
                )

            def exec(self):
                return 1

        monkeypatch.setattr(announcement, "MessageBoxAnnouncement", FakeBox)
        announcement.checkAnnouncement(owner)
        qtbot.waitUntil(lambda: len(shown) == 1, timeout=5000)
        assert owner.announcement_thread.wait(3000)

        assert shown[0] == (
            "兼容性提示",
            "正文",
            True,
            "查看处理办法",
            "https://m7a.top/docs/#/assets/docs/UpdateBlocked",
        )
        assert opened_urls == ["https://m7a.top/docs/#/assets/docs/UpdateBlocked"]
        assert "update-blocked-test" in announcement.load_dismissed_announcements()

        # 第二次检查同一条 once 公告不再弹出
        announcement.checkAnnouncement(owner)
        assert owner.announcement_thread.wait(3000)
        qtbot.wait(50)
        assert len(shown) == 1
