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
from module.update import changelog, redemption_manifest, release_manifest


REPO_ROOT = Path(__file__).resolve().parents[3]
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "1.build_release.yml"
SYNC_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "17.sync_redemption_codes_release.yml"
REDEMPTION_SCRIPT = REPO_ROOT / "module" / "update" / "redemption_manifest.py"
REPO_CODES_FILE = REPO_ROOT / "assets" / "config" / "redemption_codes.json"


class TestRedemptionManifestBuildAndFormat:
    def test_build_filters_expired_deduplicates_and_formats_html5_safe(self):
        now = datetime.datetime(2026, 6, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
        raw_entries = [
            {"server": "cn", "expires_at": "2026-04-30T23:59:59+08:00", "code": "EXPIRED1"},
            {"server": "cn", "expires_at": "2026-12-14T00:00:00+08:00", "code": "LIVE2026"},
            {"server": "cn", "expires_at": "2026-12-14T00:00:00+08:00", "code": "LIVE2026"},
            {"server": "global", "expires_at": None, "code": "STARRAILGIFT"},
            {"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "恭喜发财--<好运>"},
        ]

        manifest = redemption_manifest.build_redemption_codes_manifest(raw_entries, now=now)
        assert [e.code for e in manifest.codes] == ["LIVE2026", "STARRAILGIFT", "恭喜发财--<好运>"]
        assert manifest.codes[1].expires_at is None

        comment = redemption_manifest.format_redemption_codes_comment(manifest)
        assert comment.startswith("<!-- m7a:redemption-codes ")
        assert comment.endswith(" -->")
        assert "\n" not in comment and "\r" not in comment
        inner = comment[len("<!-- "):-len(" -->")]
        assert "--" not in inner
        assert "<" not in inner and ">" not in inner
        assert comment.isascii()

        parsed = redemption_manifest.parse_redemption_codes_comment(f"更新内容\n\n{comment}")
        assert parsed == [
            {"server": "cn", "expires_at": "2026-12-14T00:00:00+08:00", "code": "LIVE2026"},
            {"server": "global", "expires_at": None, "code": "STARRAILGIFT"},
            {"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "恭喜发财--<好运>"},
        ]

    def test_empty_unexpired_list_is_valid(self):
        now = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
        manifest = redemption_manifest.build_redemption_codes_manifest(
            [{"server": "cn", "expires_at": "2026-01-01T00:00:00+08:00", "code": "OLD"}],
            now=now,
        )
        assert manifest.codes == ()
        comment = redemption_manifest.format_redemption_codes_comment(manifest)
        assert redemption_manifest.parse_redemption_codes_comment(comment) == []

    def test_parse_rejects_malformed_or_duplicate_comments(self):
        manifest = redemption_manifest.build_redemption_codes_manifest(
            [{"server": "cn", "expires_at": None, "code": "SR8888"}]
        )
        comment = redemption_manifest.format_redemption_codes_comment(manifest)
        assert redemption_manifest.parse_redemption_codes_comment("no comment") is None
        assert redemption_manifest.parse_redemption_codes_comment(f"{comment}\n{comment}") is None
        assert redemption_manifest.parse_redemption_codes_comment(
            '<!-- m7a:redemption-codes {"v":2,"codes":[]} -->'
        ) is None
        assert redemption_manifest.parse_redemption_codes_comment(
            '<!-- m7a:redemption-codes {"v":1,"codes":[{"s":"CN","c":"BAD"}]} -->'
        ) is None
        assert redemption_manifest.parse_redemption_codes_comment(
            '<!-- m7a:redemption-codes {"v":1,"codes":[{"s":"cn","c":"OK","e":"not-a-date"}]} -->'
        ) is None


class TestCoexistenceWithReleaseManifestAndRendering:
    def test_coexists_idempotently_with_release_manifest_and_strips_cleanly(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(build, "get_changelog", lambda version: "- 新增特性\n- 修复问题")
        raw_path = tmp_path / "changelog.md"
        build.generate_changelog("v2026.12.26", raw_path)
        raw_body = raw_path.read_text(encoding="utf-8")

        asset_path = tmp_path / "March7thAssistant_full.7z"
        payload = b"dummy-7z-payload" * 32
        asset_path.write_bytes(payload)
        rel_manifest = release_manifest.build_release_manifest("v2026.12.26", [asset_path])
        code_manifest_v1 = redemption_manifest.build_redemption_codes_manifest(
            [{"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "SR8888"}]
        )
        code_manifest_v2 = redemption_manifest.build_redemption_codes_manifest(
            [
                {"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "SR8888"},
                {"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "NEWCODE"},
            ]
        )

        with_rel = release_manifest.embed_manifest_comment(raw_body, rel_manifest)
        combined = redemption_manifest.embed_redemption_codes_comment(with_rel, code_manifest_v1)
        # 幂等
        assert redemption_manifest.embed_redemption_codes_comment(combined, code_manifest_v1) == combined

        # 更新兑换码不影响 release-manifest
        updated = redemption_manifest.embed_redemption_codes_comment(combined, code_manifest_v2)
        assert release_manifest.parse_release_manifest(updated, expected_tag="v2026.12.26") == rel_manifest
        assert redemption_manifest.parse_redemption_codes_manifest(updated) == code_manifest_v2

        # 反向：更新 release-manifest 不影响 redemption-codes
        re_embedded_rel = release_manifest.embed_manifest_comment(updated, rel_manifest)
        assert redemption_manifest.parse_redemption_codes_manifest(re_embedded_rel) == code_manifest_v2

        # 两个校验器均通过
        fake_release = {
            "tag_name": "v2026.12.26",
            "body": updated,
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
        redemption_manifest.verify_release_redemption_payload(fake_release, code_manifest_v2)

        # 桌面端清洗与渲染不泄露注释与兑换码
        cleaned = changelog.clean_release_body(updated)
        rendered = changelog.render_update_markdown(cleaned)
        assert "m7a:redemption-codes" not in cleaned
        assert "m7a:release-manifest" not in cleaned
        assert "NEWCODE" not in cleaned
        assert "NEWCODE" not in rendered
        assert "新增特性" in rendered

        # 即使注释落在 m7a:hide 之外也能被 clean_release_body 剥离
        outside = f"- 正文\n\n{redemption_manifest.format_redemption_codes_comment(code_manifest_v2)}\n"
        cleaned_outside = changelog.clean_release_body(outside)
        assert "m7a:redemption-codes" not in cleaned_outside
        assert "NEWCODE" not in cleaned_outside
        assert "正文" in cleaned_outside

    def test_embed_rejects_body_exceeding_mirrorchyan_rune_safety_limit(self):
        manifest = redemption_manifest.build_redemption_codes_manifest(
            [{"server": "cn", "expires_at": None, "code": "SR8888"}]
        )
        huge_body = "正" * redemption_manifest.MAX_RELEASE_BODY_RUNES
        with pytest.raises(ValueError, match="超出安全上限"):
            redemption_manifest.embed_redemption_codes_comment(huge_body, manifest)


class TestCliAndWorkflowContract:
    def test_cli_attach_and_verify_against_repo_codes_file(self, tmp_path: Path, monkeypatch):
        # 与管道读写使用的 UTF-8 一致，避免 Windows 子进程以 cp1252 输出中文。
        monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
        body_in = tmp_path / "in.md"
        body_out = tmp_path / "out.md"
        body_in.write_text(
            "### 更新内容\n- 示例\n\n<!-- m7a:hide -->\n推广\n<!-- /m7a:hide -->\n",
            encoding="utf-8",
        )
        now = "2026-12-29T10:00:00Z"

        res = subprocess.run(
            [
                sys.executable,
                str(REDEMPTION_SCRIPT),
                "attach",
                "--codes",
                str(REPO_CODES_FILE),
                "--body",
                str(body_in),
                "--output",
                str(body_out),
                "--now",
                now,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert res.returncode == 0, res.stderr

        release_json = json.dumps({"tag_name": "v2026.12.26", "body": body_out.read_text(encoding="utf-8")})
        verify_res = subprocess.run(
            [
                sys.executable,
                str(REDEMPTION_SCRIPT),
                "verify",
                "--codes",
                str(REPO_CODES_FILE),
                "--now",
                now,
            ],
            input=release_json,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert verify_res.returncode == 0, verify_res.stderr

    def test_workflows_wire_redemption_manifest_and_mirrorchyan_sync(self):
        build_wf = yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
        publish_steps = build_wf["jobs"]["publish"]["steps"]
        publish_runs = "\n".join(str(step.get("run", "")) for step in publish_steps)
        assert "module/update/redemption_manifest.py attach" in publish_runs
        assert "module/update/redemption_manifest.py verify" in publish_runs

        sync_wf = yaml.safe_load(SYNC_WORKFLOW.read_text(encoding="utf-8"))
        assert "build" not in str(sync_wf["name"]).lower()
        triggers = sync_wf.get("on", sync_wf.get(True))
        assert "assets/config/redemption_codes.json" in triggers["push"]["paths"]
        assert "workflow_dispatch" in triggers
        assert sync_wf["jobs"]["sync-mirrorchyan"]["uses"] == "./.github/workflows/5.upload_mirrorchyan_release_note.yml"


class TestDesktopRedemptionFetcher:
    def test_primary_urls_only_use_official_hosts(self):
        from tasks.daily import redemption as daily

        assert daily.REDEMPTION_CODE_URLS == (
            "https://m7a.top/assets/config/redemption_codes.json",
            "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/redemption_codes.json",
        )
        assert "cdk=" not in daily.MIRRORCHYAN_REDEMPTION_API_URL
        assert "current_version=" not in daily.MIRRORCHYAN_REDEMPTION_API_URL
        assert "channel=stable" in daily.MIRRORCHYAN_REDEMPTION_API_URL

    def test_primary_success_never_calls_mirrorchyan(self, monkeypatch):
        import requests
        from tasks.daily import redemption as daily

        called_urls: list[str] = []

        class FakeResp:
            status_code = 200
            headers = {"Content-Type": "application/json"}

            def raise_for_status(self):
                pass

            def json(self):
                return [{"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "PRIMARY_OK"}]

        def fake_get(url, **kwargs):
            called_urls.append(url)
            if "mirrorchyan.com" in url:
                raise AssertionError("主源成功时不应请求 Mirror酱")
            return FakeResp()

        monkeypatch.setattr(requests, "get", fake_get)
        codes, used_builtin = daily.query_valid_codes(
            "cn", now=datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)
        )
        assert codes == ["PRIMARY_OK"]
        assert used_builtin is False
        assert all("mirrorchyan.com" not in u for u in called_urls)

    def test_primary_failure_falls_back_to_mirrorchyan_hidden_comment(self, monkeypatch):
        import requests
        from tasks.daily import redemption as daily

        comment = redemption_manifest.format_redemption_codes_comment(
            redemption_manifest.build_redemption_codes_manifest(
                [
                    {"server": "cn", "expires_at": "2099-12-31T23:59:59+08:00", "code": "MIRROR_CN"},
                    {"server": "cn", "expires_at": "2026-01-01T00:00:00+08:00", "code": "EXPIRED_CN"},
                    {"server": "global", "expires_at": None, "code": "MIRROR_GL"},
                ],
                include_expired=True,
            )
        )
        called_urls: list[str] = []

        class MirrorResp:
            status_code = 200
            headers = {"Content-Type": "application/json"}

            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "code": 0,
                    "msg": "success",
                    "data": {
                        "version_name": "v2026.12.26",
                        "release_note": f"- 说明\n<!-- m7a:hide -->\n{comment}\n<!-- /m7a:hide -->",
                    },
                }

        def fake_get(url, **kwargs):
            called_urls.append(url)
            if "mirrorchyan.com" in url:
                return MirrorResp()
            raise requests.ConnectionError("blocked")

        monkeypatch.setattr(requests, "get", fake_get)
        ref_now = datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)
        cn_codes, cn_builtin = daily.query_valid_codes("cn", now=ref_now)
        gl_codes, gl_builtin = daily.query_valid_codes("global", now=ref_now)

        assert cn_codes == ["MIRROR_CN"]
        assert cn_builtin is False
        assert gl_codes == ["MIRROR_GL"]
        assert gl_builtin is False
        assert any("mirrorchyan.com" in u for u in called_urls)

    def test_all_online_and_mirror_fail_falls_back_to_local_bundled(self, monkeypatch):
        import requests
        from tasks.daily import redemption as daily

        class BrokenMirrorResp:
            status_code = 200
            headers = {"Content-Type": "application/json"}

            def raise_for_status(self):
                pass

            def json(self):
                return {"code": 0, "data": {"version_name": "v2026.12.26", "release_note": "no comment"}}

        def fake_get(url, **kwargs):
            if "mirrorchyan.com" in url:
                return BrokenMirrorResp()
            raise requests.ConnectionError("blocked")

        monkeypatch.setattr(requests, "get", fake_get)
        monkeypatch.setattr(
            daily,
            "load_codes",
            lambda _path: [{"server": "cn", "expires_at": None, "code": "LOCAL_ONLY"}],
        )
        codes, used_builtin = daily.query_valid_codes(
            "cn", now=datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)
        )
        assert codes == ["LOCAL_ONLY"]
        assert used_builtin is True
