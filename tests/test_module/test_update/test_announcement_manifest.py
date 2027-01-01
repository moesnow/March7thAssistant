from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

import build
from module.update import announcement_manifest, changelog, redemption_manifest, release_manifest


REPO_ROOT = Path(__file__).resolve().parents[3]
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "1.build_release.yml"
PAGES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "14.deploy_pages.yml"
REDEMPTION_SYNC_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "17.sync_redemption_codes_release.yml"
ANNOUNCEMENT_SYNC_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "18.sync_announcements_release.yml"
ANNOUNCEMENT_SCRIPT = REPO_ROOT / "module" / "update" / "announcement_manifest.py"
REPO_ANNOUNCEMENTS_FILE = REPO_ROOT / "assets" / "config" / "announcements.json"


class TestAnnouncementTargetingAndSelection:
    def test_update_blocked_version_range_only_hits_affected_windows_frozen_users(self):
        raw = [
            {
                "id": "2026-12-update-blocked",
                "title": "旧版本自动更新兼容性提示",
                "content": "请双击安装目录中的 March7th Updater.exe 完成升级。",
                "level": "warning",
                "priority": 100,
                "dismiss": "once",
                "action": {
                    "label": "查看处理办法",
                    "url": "https://m7a.top/docs/#/assets/docs/UpdateBlocked",
                },
                "target": {
                    "platforms": ["windows"],
                    "packages": ["frozen"],
                    "versions": {"min": "v2026.12.5", "max": "v2026.12.7"},
                },
                "starts_at": "2026-12-08T00:00:00+08:00",
                "expires_at": "2027-03-01T00:00:00+08:00",
            }
        ]
        items = announcement_manifest.parse_announcements_list(raw, strict_keys=True)
        now = datetime.datetime(2026, 12, 20, 0, 0, 0, tzinfo=datetime.timezone.utc)

        for ver in ("v2026.12.5", "v2026.12.6", "v2026.12.7"):
            ctx = announcement_manifest.AnnouncementContext(ver, "windows", "frozen", now=now)
            picked = announcement_manifest.select_announcement(items, ctx)
            assert picked is not None and picked.id == "2026-12-update-blocked"

        for ver, plat, pkg in (
            ("v2026.12.4", "windows", "frozen"),
            ("v2026.12.8", "windows", "frozen"),
            ("v2026.12.6", "windows", "source"),
            ("v2026.12.6", "macos", "macos_bundle"),
            ("v2026.12.6", "linux", "source"),
        ):
            ctx = announcement_manifest.AnnouncementContext(ver, plat, pkg, now=now)
            assert announcement_manifest.select_announcement(items, ctx) is None

        before_start = announcement_manifest.AnnouncementContext(
            "v2026.12.6", "windows", "frozen",
            now=datetime.datetime(2026, 12, 7, 15, 0, 0, tzinfo=datetime.timezone.utc),
        )
        after_expiry = announcement_manifest.AnnouncementContext(
            "v2026.12.6", "windows", "frozen",
            now=datetime.datetime(2027, 3, 2, 0, 0, 0, tzinfo=datetime.timezone.utc),
        )
        assert announcement_manifest.select_announcement(items, before_start) is None
        assert announcement_manifest.select_announcement(items, after_expiry) is None

    def test_global_exact_exclude_channel_priority_and_fail_closed_unknown_target(self):
        raw = [
            {"id": "global-low", "title": "全员通知", "content": "常规", "priority": 10},
            {
                "id": "future-android-only",
                "title": "未来新定向条件",
                "content": "旧客户端不应误弹",
                "priority": 999,
                "target": {"platforms": ["windows"], "future_flag": True},
            },
            {
                "id": "beta-specific",
                "title": "公测专享",
                "content": "公测通知",
                "priority": 50,
                "target": {"versions": {"channel": "beta", "exclude": ["v2026.12.9-beta.2"]}},
            },
            {
                "id": "exact-hit",
                "title": "精确版本",
                "content": "仅限指定版本",
                "priority": 80,
                "target": {"versions": {"exact": ["v2026.12.9"]}},
            },
        ]
        items = announcement_manifest.parse_announcements_list(raw, strict_keys=False)
        now = datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)

        picked = announcement_manifest.select_announcement(
            items, announcement_manifest.AnnouncementContext("v2026.12.9", "windows", "frozen", now=now)
        )
        assert picked is not None and picked.id == "exact-hit"

        picked_beta1 = announcement_manifest.select_announcement(
            items, announcement_manifest.AnnouncementContext("v2026.12.9-beta.1", "windows", "frozen", now=now)
        )
        picked_beta2 = announcement_manifest.select_announcement(
            items, announcement_manifest.AnnouncementContext("v2026.12.9-beta.2", "windows", "frozen", now=now)
        )
        assert picked_beta1 is not None and picked_beta1.id == "beta-specific"
        assert picked_beta2 is not None and picked_beta2.id == "global-low"

    def test_dismiss_modes_once_daily_and_always(self):
        items = announcement_manifest.parse_announcements_list(
            [
                {"id": "once-id", "title": "once", "content": "c", "dismiss": "once", "priority": 30},
                {"id": "daily-id", "title": "daily", "content": "c", "dismiss": "daily", "priority": 20},
                {"id": "always-id", "title": "always", "content": "c", "dismiss": "always", "priority": 10},
            ]
        )
        t0 = datetime.datetime(2026, 12, 29, 10, 0, 0, tzinfo=datetime.timezone.utc)
        t_plus_12h = t0 + datetime.timedelta(hours=12)
        t_plus_25h = t0 + datetime.timedelta(hours=25)

        ctx0 = announcement_manifest.AnnouncementContext("v2026.12.26", "windows", "frozen", now=t0)
        assert announcement_manifest.select_announcement(items, ctx0, {}).id == "once-id"

        dismissed = {"once-id": t0.timestamp(), "daily-id": t0.timestamp(), "always-id": t0.timestamp()}
        ctx12 = announcement_manifest.AnnouncementContext("v2026.12.26", "windows", "frozen", now=t_plus_12h)
        assert announcement_manifest.select_announcement(items, ctx12, dismissed).id == "always-id"

        ctx25 = announcement_manifest.AnnouncementContext("v2026.12.26", "windows", "frozen", now=t_plus_25h)
        assert announcement_manifest.select_announcement(items, ctx25, dismissed).id == "daily-id"


class TestAnnouncementCommentAndCoexistence:
    def test_empty_manifest_adds_zero_bytes_and_cleans_stale_comment(self):
        base = "### 更新日志\n- 改进\n<!-- m7a:hide -->\n推广\n<!-- /m7a:hide -->\n"
        active = announcement_manifest.build_announcements_manifest(
            [{"id": "a1", "title": "提示", "content": "内容--<测试>"}]
        )
        embedded = announcement_manifest.embed_announcements_comment(base, active)
        assert "<!-- m7a:announcements " in embedded
        assert "--" not in embedded.split("<!-- m7a:announcements ", 1)[1].split(" -->", 1)[0]

        empty = announcement_manifest.build_announcements_manifest([])
        cleaned = announcement_manifest.embed_announcements_comment(embedded, empty)
        assert cleaned == base
        assert "m7a:announcements" not in cleaned
        assert announcement_manifest.parse_announcements_comment(cleaned) == []

    def test_coexists_with_release_manifest_and_redemption_codes_and_strips_cleanly(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(build, "get_changelog", lambda version: "- 主线更新")
        raw_path = tmp_path / "changelog.md"
        build.generate_changelog("v2026.12.26", raw_path)
        raw_body = raw_path.read_text(encoding="utf-8")

        asset = tmp_path / "March7thAssistant_full.7z"
        payload = b"dummy-7z" * 16
        asset.write_bytes(payload)

        rel_m = release_manifest.build_release_manifest("v2026.12.26", [asset])
        code_m = redemption_manifest.build_redemption_codes_manifest(
            [{"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "SR8888"}]
        )
        ann_m = announcement_manifest.build_announcements_manifest(
            [
                {
                    "id": "2026-12-notice",
                    "title": "公告标题",
                    "content": "正文内容",
                    "action": {"label": "详情", "url": "https://m7a.top/docs/#/assets/docs/UpdateBlocked"},
                    "image": {"type": "qrCode", "url": "https://m7a.top"},
                }
            ]
        )

        body = release_manifest.embed_manifest_comment(raw_body, rel_m)
        body = redemption_manifest.embed_redemption_codes_comment(body, code_m)
        body = announcement_manifest.embed_announcements_comment(body, ann_m)
        assert announcement_manifest.embed_announcements_comment(body, ann_m) == body

        fake_release = {
            "tag_name": "v2026.12.26",
            "body": body,
            "assets": [
                {
                    "name": "March7thAssistant_full.7z",
                    "size": len(payload),
                    "state": "uploaded",
                    "digest": f"sha256:{hashlib.sha256(payload).hexdigest()}",
                }
            ],
        }
        release_manifest.verify_release_payload(fake_release, expected_tag="v2026.12.26")
        redemption_manifest.verify_release_redemption_payload(fake_release, code_m)
        announcement_manifest.verify_release_announcements_payload(fake_release, ann_m)

        cleaned = changelog.clean_release_body(body)
        assert "m7a:announcements" not in cleaned
        assert "m7a:redemption-codes" not in cleaned
        assert "m7a:release-manifest" not in cleaned
        assert "2026-12-notice" not in cleaned
        assert "主线更新" in cleaned

        outside = f"- 正常说明\n\n{announcement_manifest.format_announcements_comment(ann_m)}\n"
        cleaned_outside = changelog.clean_release_body(outside)
        assert "m7a:announcements" not in cleaned_outside
        assert "2026-12-notice" not in cleaned_outside

    def test_embed_rejects_body_exceeding_mirrorchyan_rune_safety_limit(self):
        ann_m = announcement_manifest.build_announcements_manifest(
            [{"id": "a1", "title": "t", "content": "c"}]
        )
        huge_body = "正" * announcement_manifest.MAX_RELEASE_BODY_RUNES
        with pytest.raises(ValueError, match="超出安全上限"):
            announcement_manifest.embed_announcements_comment(huge_body, ann_m)

    def test_cli_validate_attach_and_verify_empty_repo_config(self, tmp_path: Path, monkeypatch):
        # 与管道读写使用的 UTF-8 一致，避免 Windows 子进程以 cp1252 输出中文。
        monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
        res = subprocess.run(
            [sys.executable, str(ANNOUNCEMENT_SCRIPT), "validate", "--announcements", str(REPO_ANNOUNCEMENTS_FILE)],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        assert res.returncode == 0, res.stderr

        body_in = tmp_path / "in.md"
        body_out = tmp_path / "out.md"
        body_in.write_text("### 日志\n<!-- m7a:hide -->\n推广\n<!-- /m7a:hide -->\n", encoding="utf-8")
        attach = subprocess.run(
            [
                sys.executable, str(ANNOUNCEMENT_SCRIPT), "attach",
                "--announcements", str(REPO_ANNOUNCEMENTS_FILE),
                "--body", str(body_in), "--output", str(body_out),
            ],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        assert attach.returncode == 0, attach.stderr
        assert body_out.read_text(encoding="utf-8") == body_in.read_text(encoding="utf-8")

        verify = subprocess.run(
            [sys.executable, str(ANNOUNCEMENT_SCRIPT), "verify", "--announcements", str(REPO_ANNOUNCEMENTS_FILE)],
            input=json.dumps({"body": body_out.read_text(encoding="utf-8")}),
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        assert verify.returncode == 0, verify.stderr

    def test_workflows_wire_announcements_and_share_concurrency_group(self):
        pages_wf = yaml.safe_load(PAGES_WORKFLOW.read_text(encoding="utf-8"))
        pages_triggers = pages_wf.get("on", pages_wf.get(True))
        assert "assets/config/announcements.json" in pages_triggers["push"]["paths"]

        build_wf = yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
        publish_runs = "\n".join(str(s.get("run", "")) for s in build_wf["jobs"]["publish"]["steps"])
        assert "module/update/announcement_manifest.py attach" in publish_runs
        assert "module/update/announcement_manifest.py verify" in publish_runs

        sync_redeem = yaml.safe_load(REDEMPTION_SYNC_WORKFLOW.read_text(encoding="utf-8"))
        sync_ann = yaml.safe_load(ANNOUNCEMENT_SYNC_WORKFLOW.read_text(encoding="utf-8"))
        assert "build" not in str(sync_ann["name"]).lower()
        assert sync_redeem["concurrency"]["group"] == sync_ann["concurrency"]["group"]
        assert sync_ann["jobs"]["sync-mirrorchyan"]["uses"] == "./.github/workflows/5.upload_mirrorchyan_release_note.yml"
