from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml

import build
from module.update import changelog, release_manifest, version_check


REPO_ROOT = Path(__file__).resolve().parents[3]
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "1.build_release.yml"
MANIFEST_SCRIPT = REPO_ROOT / "module" / "update" / "release_manifest.py"

_LEGACY_PROMO_RE = re.compile(
    r"\r\n\r\n\[.*?Mirror酱.*?CDK.*?下载\]\(https?://.*?mirrorchyan\.com[^\)]*\)",
    flags=re.IGNORECASE,
)


def _create_fake_assets(directory: Path, names: tuple[str, ...]) -> dict[str, tuple[Path, int, str]]:
    directory.mkdir(parents=True, exist_ok=True)
    created: dict[str, tuple[Path, int, str]] = {}
    for index, name in enumerate(names, start=1):
        payload = f"artifact-{index}-{name}-payload".encode("utf-8") * (index * 17)
        path = directory / name
        path.write_bytes(payload)
        created[name] = (path, len(payload), hashlib.sha256(payload).hexdigest())
    return created


class TestReleaseManifestBuildAndFormat:
    def test_build_manifest_all_platforms_is_compact_ordered_and_html5_safe(self, tmp_path: Path):
        names = (
            "March7thAssistant_full_android.apk",
            "March7thAssistant_full.zip",
            "March7thAssistant_full_macos_arm64.dmg",
            "update.7z",
            "March7thAssistant_full.7z",
        )
        created = _create_fake_assets(tmp_path, names)

        manifest = release_manifest.build_release_manifest(
            "v2026.12.26",
            [created[name][0] for name in names],
        )

        assert manifest.version == 1
        assert manifest.tag == "v2026.12.26"
        assert [asset.name for asset in manifest.assets] == [
            "March7thAssistant_full.7z",
            "March7thAssistant_full.zip",
            "update.7z",
            "March7thAssistant_full_macos_arm64.dmg",
            "March7thAssistant_full_android.apk",
        ]

        by_name = {asset.name: asset for asset in manifest.assets}
        assert (by_name["March7thAssistant_full.7z"].platform, by_name["March7thAssistant_full.7z"].arch, by_name["March7thAssistant_full.7z"].type) == ("windows", "x64", "full")
        assert (by_name["March7thAssistant_full.zip"].platform, by_name["March7thAssistant_full.zip"].arch, by_name["March7thAssistant_full.zip"].type) == ("windows", "x64", "full")
        assert (by_name["update.7z"].platform, by_name["update.7z"].arch, by_name["update.7z"].type) == ("windows", "x64", "update")
        assert (by_name["March7thAssistant_full_macos_arm64.dmg"].platform, by_name["March7thAssistant_full_macos_arm64.dmg"].arch, by_name["March7thAssistant_full_macos_arm64.dmg"].type) == ("macos", "arm64", "full")
        assert (by_name["March7thAssistant_full_android.apk"].platform, by_name["March7thAssistant_full_android.apk"].arch, by_name["March7thAssistant_full_android.apk"].type) == ("android", "universal", "full")

        for name, (_, expected_size, expected_sha) in created.items():
            assert by_name[name].size == expected_size
            assert by_name[name].sha256 == expected_sha

        comment = release_manifest.format_manifest_comment(manifest)
        assert comment.startswith("<!-- m7a:release-manifest ")
        assert comment.endswith(" -->")
        assert "\n" not in comment and "\r" not in comment
        inner = comment[len("<!-- "):-len(" -->")]
        assert "--" not in inner
        assert "<" not in inner and ">" not in inner
        assert comment.isascii()
        # 5 个产物的清单应紧凑，避免明显拉长更新日志（不含冗余 URL 与时间戳）
        assert len(comment.encode("utf-8")) < 1024
        assert "https://" not in comment
        assert "mirrorchyan" not in comment.lower()

    def test_build_manifest_rejects_unknown_duplicate_or_missing_assets(self, tmp_path: Path):
        valid = tmp_path / "update.7z"
        valid.write_bytes(b"ok")
        unknown = tmp_path / "extra.tar.gz"
        unknown.write_bytes(b"extra")
        empty = tmp_path / "March7thAssistant_full.7z"
        empty.write_bytes(b"")

        with pytest.raises(ValueError, match="未知的发布产物"):
            release_manifest.build_release_manifest("v2026.12.26", [unknown])
        with pytest.raises(ValueError, match="重复传入"):
            release_manifest.build_release_manifest("v2026.12.26", [valid, valid])
        with pytest.raises(FileNotFoundError):
            release_manifest.build_release_manifest("v2026.12.26", [tmp_path / "missing.7z"])
        with pytest.raises(ValueError, match="无效的安装包大小"):
            release_manifest.build_release_manifest("v2026.12.26", [empty])


class TestReleaseManifestEmbeddingAndRendering:
    def test_embed_into_build_changelog_preserves_legacy_and_current_hiding(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(build, "get_changelog", lambda version: "- 新增特性\n- 修复问题")
        raw_path = tmp_path / "changelog.md"
        build.generate_changelog("v2026.12.26", raw_path)
        raw_body = raw_path.read_text(encoding="utf-8")

        created = _create_fake_assets(
            tmp_path / "dist",
            ("March7thAssistant_full.7z", "March7thAssistant_full.zip", "update.7z"),
        )
        manifest = release_manifest.build_release_manifest("v2026.12.26", [item[0] for item in created.values()])

        embedded = release_manifest.embed_manifest_comment(raw_body, manifest)
        # 幂等：重复写入结果字节级一致
        assert release_manifest.embed_manifest_comment(embedded, manifest) == embedded

        # 模拟 GitHub API 的 CRLF 归一化与 Mirror酱 原样透传
        transported = embedded.replace("\n", "\r\n")

        # 1. 隐藏清单可完整往返解析
        assert release_manifest.parse_release_manifest(transported, expected_tag="v2026.12.26") == manifest

        # 2. 置于 m7a:hide 闭合标记前：已发布旧版客户端（仅剥离 m7a:hide）即可完整过滤，不留任何注释
        legacy_hide_only = re.sub(r"<!--\s*m7a:hide\s*-->.*?<!--\s*/m7a:hide\s*-->", "", transported, flags=re.DOTALL)
        assert "m7a:release-manifest" not in legacy_hide_only
        assert created["update.7z"][2] not in legacy_hide_only
        assert legacy_hide_only == "- 新增特性\r\n- 修复问题"

        # 3. 更早的 pre-m7a:hide 客户端正则仍可完整清理推广块
        assert _LEGACY_PROMO_RE.search(transported)
        legacy_regex_cleaned = _LEGACY_PROMO_RE.sub("", transported)
        assert "mirrorchyan" not in legacy_regex_cleaned.lower()

        # 4. 当前桌面端 clean_release_body 与 render_update_markdown 不展示任何隐藏注释或摘要
        cleaned = changelog.clean_release_body(transported)
        assert cleaned == "- 新增特性\r\n- 修复问题"
        rendered = changelog.render_update_markdown(cleaned)
        assert "m7a:release-manifest" not in rendered
        assert "<!--" not in rendered
        assert "新增特性" in rendered and "修复问题" in rendered

    def test_manifest_outside_hide_block_is_also_invisible_in_desktop_rendering(self, tmp_path: Path):
        created = _create_fake_assets(tmp_path, ("update.7z",))
        manifest = release_manifest.build_release_manifest("v2026.12.26", [created["update.7z"][0]])

        body_without_hide = "## 更新说明\n\n- 修复问题\n\n```html\n<!-- 示例注释保持原样 -->\n```"
        embedded = release_manifest.embed_manifest_comment(body_without_hide, manifest)
        assert release_manifest.embed_manifest_comment(embedded, manifest) == embedded
        assert release_manifest.parse_release_manifest(embedded, expected_tag="v2026.12.26") == manifest

        cleaned = changelog.clean_release_body(embedded)
        assert "m7a:release-manifest" not in cleaned
        assert created["update.7z"][2] not in cleaned
        assert "<!-- 示例注释保持原样 -->" in cleaned

        # 即使绕过 clean_release_body 直接渲染，render_update_markdown 也不会输出原始 HTML 注释
        rendered_direct = changelog.render_update_markdown(embedded)
        assert "m7a:release-manifest" not in rendered_direct
        assert "<!--" not in rendered_direct
        assert "&lt;!-- 示例注释保持原样 --&gt;" in rendered_direct

    def test_qt_document_renders_zero_visible_text_from_hidden_comment(self, tmp_path: Path):
        PySide6_QtGui = pytest.importorskip("PySide6.QtGui")
        created = _create_fake_assets(tmp_path, ("March7thAssistant_full.7z", "update.7z"))
        manifest = release_manifest.build_release_manifest("v2026.12.26", [item[0] for item in created.values()])
        raw = release_manifest.embed_manifest_comment("- 修复启动崩溃", manifest)

        # 验证新版渲染与旧版保留 HTML 注释两种路径在 Qt 中均不出现可见清单文字
        for html_output in (
            changelog.render_update_markdown(changelog.clean_release_body(raw)),
            f"<ul><li>修复启动崩溃</li></ul>\n{release_manifest.format_manifest_comment(manifest)}",
        ):
            doc = PySide6_QtGui.QTextDocument()
            doc.setHtml(html_output)
            plain = doc.toPlainText().strip()
            assert plain == "修复启动崩溃"
            assert "m7a:release-manifest" not in plain
            assert created["update.7z"][2] not in plain


class TestReleaseManifestParsingAndRecovery:
    def test_recovers_github_update_info_for_windows_and_macos(self, tmp_path: Path, monkeypatch):
        created = _create_fake_assets(
            tmp_path,
            (
                "March7thAssistant_full.7z",
                "March7thAssistant_full.zip",
                "update.7z",
                "March7thAssistant_full_macos_arm64.dmg",
                "March7thAssistant_full_android.apk",
            ),
        )
        manifest = release_manifest.build_release_manifest("v2026.12.26", [item[0] for item in created.values()])
        mirror_release_note = release_manifest.embed_manifest_comment("- 新版本说明", manifest).replace("\n", "\r\n")

        parsed = release_manifest.parse_release_manifest(mirror_release_note, expected_tag="v2026.12.26")
        assert parsed == manifest

        # Windows 完整包与核心更新包恢复
        monkeypatch.setattr(version_check, "is_macos_bundle_update_supported", lambda **kwargs: False)
        win_full = version_check._github_update_info(
            parsed.tag,
            parsed.to_github_assets(),
            full=True,
            html_url=parsed.html_url(),
            release_note=mirror_release_note,
            api_base=None,
        )
        assert win_full.version == "v2026.12.26"
        assert win_full.file_name == "March7thAssistant_full.7z"
        assert win_full.url == "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.26/March7thAssistant_full.7z"
        assert win_full.sha256 == created["March7thAssistant_full.7z"][2]
        assert win_full.html_url == "https://github.com/moesnow/March7thAssistant/releases/tag/v2026.12.26"

        win_core = version_check._github_update_info(
            parsed.tag,
            parsed.to_github_assets(),
            full=False,
            html_url=parsed.html_url(),
            release_note=mirror_release_note,
            api_base=None,
        )
        assert win_core.file_name == "update.7z"
        assert win_core.url == "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.26/update.7z"
        assert win_core.sha256 == created["update.7z"][2]

        # macOS arm64 安装包恢复
        monkeypatch.setattr(version_check, "is_macos_bundle_update_supported", lambda **kwargs: True)
        monkeypatch.setattr(version_check, "is_compatible_macos_dmg_host", lambda **kwargs: True)
        mac_info = version_check._github_update_info(
            parsed.tag,
            parsed.to_github_assets(),
            full=True,
            html_url=parsed.html_url(),
            release_note=mirror_release_note,
            api_base=None,
        )
        assert mac_info.file_name == "March7thAssistant_full_macos_arm64.dmg"
        assert mac_info.url == "https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.26/March7thAssistant_full_macos_arm64.dmg"
        assert mac_info.sha256 == created["March7thAssistant_full_macos_arm64.dmg"][2]
        assert mac_info.has_compatible_macos_dmg is True

        # 结构化按平台/架构/包类型检索
        assert parsed.select_asset(platform="windows", arch="x64", package_type="full").name == "March7thAssistant_full.7z"
        assert parsed.select_asset(platform="windows", arch="x64", package_type="full", suffix=".zip").name == "March7thAssistant_full.zip"
        assert parsed.select_asset(platform="windows", arch="x64", package_type="update").name == "update.7z"
        assert parsed.select_asset(platform="macos", arch="arm64", package_type="full").name == "March7thAssistant_full_macos_arm64.dmg"
        assert parsed.select_asset(platform="android", arch="universal", package_type="full").name == "March7thAssistant_full_android.apk"

    def test_windows_only_manifest_reports_missing_macos_and_android_cleanly(self, tmp_path: Path, monkeypatch):
        created = _create_fake_assets(tmp_path, ("March7thAssistant_full.7z", "update.7z"))
        manifest = release_manifest.build_release_manifest("v2026.12.26", [item[0] for item in created.values()])
        body = release_manifest.embed_manifest_comment("- 仅 Windows 更新", manifest)
        parsed = release_manifest.parse_release_manifest(body, expected_tag="v2026.12.26")
        assert parsed is not None
        assert parsed.select_asset(platform="macos") is None
        assert parsed.select_asset(platform="android") is None

        monkeypatch.setattr(version_check, "is_macos_bundle_update_supported", lambda **kwargs: True)
        monkeypatch.setattr(version_check, "is_compatible_macos_dmg_host", lambda **kwargs: True)
        mac_info = version_check._github_update_info(
            parsed.tag,
            parsed.to_github_assets(),
            full=True,
            html_url=parsed.html_url(),
            release_note=body,
            allow_missing_asset=True,
        )
        assert mac_info.has_compatible_macos_dmg is False
        assert mac_info.url == ""

    def test_parse_accepts_forward_compatible_extra_fields_and_new_platforms(self):
        payload = {
            "v": 1,
            "tag": "v2027.1.1-beta1",
            "extra_root": "ignored",
            "assets": [
                {
                    "name": "March7thAssistant_full_linux_x64.tar.gz",
                    "platform": "linux",
                    "arch": "x64",
                    "type": "full",
                    "size": 123456,
                    "sha256": "a" * 64,
                    "future_field": True,
                }
            ],
        }
        body = f"- 测试\n<!-- m7a:release-manifest {json.dumps(payload, separators=(',', ':'))} -->"
        parsed = release_manifest.parse_release_manifest(body, expected_tag="v2027.1.1-beta1")
        assert parsed is not None
        assert parsed.select_asset(platform="linux", arch="x64", package_type="full").size == 123456

    @pytest.mark.parametrize(
        "body, expected_tag",
        [
            ("- 无清单注释", None),
            ("<!-- m7a:release-manifest not-json -->", None),
            ("<!-- m7a:release-manifest [] -->", None),
            (
                '<!-- m7a:release-manifest {"v":2,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":1,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":true,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":1,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.25","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":1,"sha256":"' + "a" * 64 + '"}]} -->',
                "v2026.12.26",
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"../evil.7z","platform":"windows","arch":"x64","type":"update","size":1,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":0,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":true,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"sha256:' + "a" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"' + "A" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"' + "a" * 64 + '"},{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"' + "b" * 64 + '"}]} -->',
                None,
            ),
            (
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"' + "a" * 64 + '"}]} -->\n'
                '<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":10,"sha256":"' + "a" * 64 + '"}]} -->',
                None,
            ),
        ],
    )
    def test_parse_rejects_malformed_or_untrusted_manifests(self, body: str, expected_tag: str | None):
        assert release_manifest.parse_release_manifest(body, expected_tag=expected_tag) is None


class TestReleaseManifestCliAndWorkflow:
    def test_cli_attach_and_verify_end_to_end_with_draft_release(self, tmp_path: Path, monkeypatch):
        # 与管道读写使用的 UTF-8 一致，避免 Windows 子进程以 cp1252 输出中文。
        monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
        dist = tmp_path / "dist"
        names = (
            "March7thAssistant_full.7z",
            "March7thAssistant_full.zip",
            "update.7z",
            "March7thAssistant_full_macos_arm64.dmg",
            "March7thAssistant_full_android.apk",
        )
        created = _create_fake_assets(dist, names)
        changelog_in = dist / "changelog_temp.md"
        changelog_in.write_text(
            "- 修复若干问题<!-- m7a:hide -->\n\n"
            "[已有 Mirror酱 CDK？前往 Mirror酱 高速下载](https://mirrorchyan.com/zh/download?rid=March7thAssistant&os=&arch=&channel=stable&source=m7a-release)\n"
            "<!-- /m7a:hide -->",
            encoding="utf-8",
        )
        release_body_out = dist / "release_body.md"

        attach = subprocess.run(
            [
                sys.executable,
                str(MANIFEST_SCRIPT),
                "attach",
                "--tag",
                "v2026.12.26",
                "--body",
                str(changelog_in),
                "--output",
                str(release_body_out),
                *(str(created[name][0]) for name in names),
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert attach.returncode == 0, attach.stderr
        assert "已写入隐藏更新清单：v2026.12.26（共 5 个安装包" in attach.stdout

        # 模拟 GitHub Draft Release API 响应（草稿态 browser_download_url 含 untagged- 前缀，正文 CRLF）
        draft_release = {
            "draft": True,
            "tag_name": "v2026.12.26",
            "body": release_body_out.read_text(encoding="utf-8").replace("\n", "\r\n"),
            "assets": [
                {
                    "name": name,
                    "state": "uploaded",
                    "size": size,
                    "digest": f"sha256:{digest}",
                    "browser_download_url": f"https://github.com/moesnow/March7thAssistant/releases/download/untagged-deadbeef/{name}",
                }
                for name, (_, size, digest) in created.items()
            ],
        }
        verify_ok = subprocess.run(
            [sys.executable, str(MANIFEST_SCRIPT), "verify", "--tag", "v2026.12.26"],
            input=json.dumps(draft_release),
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert verify_ok.returncode == 0, verify_ok.stderr
        assert "5 个安装包全部匹配" in verify_ok.stdout

        # 篡改任一资产 digest 时 verify 必须失败并阻止公开
        tampered = json.loads(json.dumps(draft_release))
        tampered["assets"][0]["digest"] = "sha256:" + "0" * 64
        verify_bad = subprocess.run(
            [sys.executable, str(MANIFEST_SCRIPT), "verify", "--tag", "v2026.12.26"],
            input=json.dumps(tampered),
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert verify_bad.returncode != 0

        # 清单若不慎落到 m7a:hide 外部，verify 必须拒放，避免旧版客户端残留注释
        leaked = json.loads(json.dumps(draft_release))
        manifest = release_manifest.parse_release_manifest(leaked["body"], expected_tag="v2026.12.26")
        assert manifest is not None
        stripped = release_manifest.strip_manifest_comments(leaked["body"])
        leaked["body"] = stripped + "\r\n" + release_manifest.format_manifest_comment(manifest)
        with pytest.raises(ValueError, match="旧版仅剥离 m7a:hide 块后"):
            release_manifest.verify_release_payload(leaked, expected_tag="v2026.12.26")

    def test_build_release_workflow_attaches_and_verifies_release_manifest(self):
        data = yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
        publish_steps = data["jobs"]["publish"]["steps"]
        step_names = [step.get("name", "") for step in publish_steps]

        checkout_idx = next(i for i, s in enumerate(publish_steps) if str(s.get("uses", "")).startswith("actions/checkout@"))
        download_idx = next(i for i, s in enumerate(publish_steps) if str(s.get("uses", "")).startswith("actions/download-artifact@"))
        attach_idx = step_names.index("Attach release manifest to changelog")
        draft_idx = next(i for i, s in enumerate(publish_steps) if str(s.get("uses", "")).startswith("softprops/action-gh-release@"))
        verify_idx = next(i for i, s in enumerate(publish_steps) if s.get("id") == "publish_draft")

        assert checkout_idx < download_idx < attach_idx < draft_idx < verify_idx

        attach_run = publish_steps[attach_idx]["run"]
        assert "module/update/release_manifest.py attach" in attach_run
        assert "--body dist/changelog_temp.md" in attach_run
        assert "--output dist/release_body.md" in attach_run
        for name in (
            "March7thAssistant_full.7z",
            "March7thAssistant_full.zip",
            "update.7z",
            "March7thAssistant_full_macos_arm64.dmg",
            "March7thAssistant_full_android.apk",
        ):
            assert name in attach_run

        assert publish_steps[draft_idx]["with"]["body_path"] == "./dist/release_body.md"

        verify_run = publish_steps[verify_idx]["run"]
        assert "module/update/release_manifest.py verify" in verify_run
        assert verify_run.index("release_manifest.py verify") < verify_run.index("draft=false")
