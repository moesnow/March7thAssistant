# coding:utf-8
"""macOS PyInstaller 打包配置、资源裁剪、Mach-O 校验与 CI/发版工作流测试。"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from ruamel.yaml import YAML

from tools.macos import build_macos, verify_macos_bundle

REPO = Path(__file__).resolve().parents[2]
MACOS_SPEC = REPO / "tools" / "macos" / "March7th Assistant.spec"
STAGE_ADB_SH = REPO / ".github" / "scripts" / "stage-adb-service.sh"
MACOS_WORKFLOW = REPO / ".github" / "workflows" / "15.macos.yml"
MIRROR_MACOS_WORKFLOW = REPO / ".github" / "workflows" / "16.upload_mirrorchyan_macos.yml"
RELEASE_WORKFLOW = REPO / ".github" / "workflows" / "1.build_release.yml"


def _load_yaml(path: Path) -> dict:
    yaml = YAML(typ="safe")
    return yaml.load(path.read_text(encoding="utf-8"))


def _normalize_needs(value) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        return {value}
    return set(value)


def _legacy_pick(asset_names: list[str], full: bool) -> str | None:
    """复现旧版桌面端按 browser_download_url 是否含 'full' 选取首个附件的行为。"""
    for name in asset_names:
        url = f"https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.12/{name}"
        if ("full" in url) == full:
            return name
    return None


# ---------- 1. 版本解析与 Info.plist ----------

@pytest.mark.parametrize(
    "raw, expected_short, expected_bundle",
    [
        ("v2026.12.12", "2026.12.12", "20261212.9.0"),
        ("v2026.12.12-beta.1", "2026.12.12", "20261212.2.1"),
        ("v2026.12.12-alpha.2", "2026.12.12", "20261212.1.2"),
        ("v2026.12.12-rc.3", "2026.12.12", "20261212.3.3"),
        ("2026.12.12", "2026.12.12", "20261212.9.0"),
        ("  V2026.12.12-beta.4\n", "2026.12.12", "20261212.2.4"),
        ("v2026.12.12+build.9", "2026.12.12", "20261212.9.9"),
    ],
)
def test_parse_bundle_versions_valid(raw: str, expected_short: str, expected_bundle: str):
    short, bundle = build_macos.parse_bundle_versions(raw)
    assert (short, bundle) == (expected_short, expected_bundle)
    assert re.fullmatch(r"\d+(?:\.\d+){0,2}", short)
    assert re.fullmatch(r"\d+(?:\.\d+){0,2}", bundle)


def test_parse_bundle_versions_monotonic_order():
    def _tuple(raw: str) -> tuple[int, ...]:
        _, bundle = build_macos.parse_bundle_versions(raw)
        return tuple(int(part) for part in bundle.split("."))

    ordered = [
        "v2026.12.11",
        "v2026.12.12-alpha.1",
        "v2026.12.12-alpha.2",
        "v2026.12.12-beta.1",
        "v2026.12.12-rc.1",
        "v2026.12.12",
        "v2026.12.12+build.1",
        "v2026.12.13-alpha.1",
    ]
    tuples = [_tuple(v) for v in ordered]
    assert tuples == sorted(tuples) and len(set(tuples)) == len(tuples)


@pytest.mark.parametrize("raw", ["", "   ", "v", "beta.1", "vbeta", "dev-snapshot"])
def test_parse_bundle_versions_invalid(raw: str):
    with pytest.raises(ValueError):
        build_macos.parse_bundle_versions(raw)


def test_build_info_plist_contract():
    plist = build_macos.build_info_plist("v2026.12.12-beta.1")
    assert plist["CFBundleName"] == "March7th Assistant"
    assert plist["CFBundleDisplayName"] == "March7th Assistant"
    assert plist["CFBundleDevelopmentRegion"] == "en"
    assert plist["CFBundleIdentifier"] == "top.m7a.March7thAssistant"
    assert plist["CFBundleExecutable"] == "March7th Assistant"
    assert plist["CFBundleIconFile"] == "March7th.icns"
    assert plist["CFBundleShortVersionString"] == "2026.12.12"
    assert plist["CFBundleVersion"] == "20261212.2.1"
    assert plist["LSHasLocalizedDisplayName"] is True
    assert plist["LSMinimumSystemVersion"] == "15.0"
    assert plist["NSHighResolutionCapable"] is True
    assert "existing Desktop aliases" in plist["NSDesktopFolderUsageDescription"]
    assert "LSBackgroundOnly" not in plist


def test_stage_bundle_localizations_chinese_only_display_name(tmp_path):
    app_path = tmp_path / "March7th Assistant.app"
    resources = app_path / "Contents" / "Resources"
    # 预先放入非预期语言目录，确认会被清理，避免非中文系统误匹配。
    (resources / "ja.lproj").mkdir(parents=True)
    (resources / "ja.lproj" / "InfoPlist.strings").write_text('"CFBundleDisplayName" = "dummy";\n', encoding="utf-8")

    written = build_macos.stage_bundle_localizations(app_path)
    assert written == 3

    lprojs = sorted(p.name for p in resources.glob("*.lproj"))
    assert lprojs == ["en.lproj", "zh-Hans.lproj", "zh-Hant.lproj"]

    expected = {
        "en.lproj": "March7th Assistant",
        "zh-Hans.lproj": "三月七小助手",
        "zh-Hant.lproj": "三月七小助手",
    }
    plutil = shutil.which("plutil")
    for lproj_name, expected_name in expected.items():
        strings_file = resources / lproj_name / "InfoPlist.strings"
        content = strings_file.read_text(encoding="utf-8")
        assert f'"CFBundleDisplayName" = "{expected_name}";' in content
        assert f'"CFBundleName" = "{expected_name}";' in content
        if lproj_name.startswith("zh-"):
            assert '"NSDesktopFolderUsageDescription"' in content and '替身' in content
        if plutil:
            res = subprocess.run(
                [plutil, "-convert", "json", "-o", "-", str(strings_file)],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            parsed = json.loads(res.stdout)
            if lproj_name.startswith("zh-"):
                assert '替身' in parsed.pop("NSDesktopFolderUsageDescription")
            assert parsed == {"CFBundleDisplayName": expected_name, "CFBundleName": expected_name}


def test_repo_version_txt_parses_cleanly():
    raw = build_macos.read_repo_version(REPO)
    short, bundle = build_macos.parse_bundle_versions(raw)
    assert re.fullmatch(r"\d+(?:\.\d+){0,2}", short)
    assert re.fullmatch(r"\d+(?:\.\d+){0,2}", bundle)


# ---------- 2. PyInstaller Spec 语法、裁剪规则与 TOC 断言 ----------

@pytest.mark.parametrize(
    "dest",
    [
        "rapidocr/models/ch_PP-OCRv4_det_infer.onnx",
        "rapidocr/models/ch_PP-OCRv4_rec_infer.onnx",
        "selenium/webdriver/common/windows/selenium-manager.exe",
        "selenium/webdriver/common/linux/selenium-manager",
        "opencc/clib/bin/opencc",
        "opencc/clib/lib/libopencc.a",
        "opencc/clib/include/opencc/opencc.h",
        "openvino/libs/libopenvino_tensorflow_frontend.2620.dylib",
        "openvino/libs/libopenvino_tensorflow_lite_frontend.2620.dylib",
        "openvino/libs/libopenvino_pytorch_frontend.2620.dylib",
        "openvino/libs/libopenvino_paddle_frontend.2620.dylib",
        "openvino/libs/libopenvino_jax_frontend.2620.dylib",
        "openvino/libs/libopenvino_ir_frontend.2620.dylib",
        "openvino/libs/libopenvino_auto_plugin.so",
        "openvino/libs/libopenvino_auto_batch_plugin.so",
        "openvino/libs/libopenvino_hetero_plugin.so",
        "openvino/libs/tbb.pc",
        "openvino/cmake/OpenVINOConfig.cmake",
        "openvino/include/openvino/core/core.hpp",
        "PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/QtWebEngineCore",
        "PySide6/Qt/lib/QtPdf.framework/Versions/A/QtPdf",
        "PySide6/Qt/plugins/sqldrivers/libqsqlodbc.dylib",
        "PySide6/Qt/plugins/imageformats/libqpdf.dylib",
        "PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.dylib",
        "QtQuick",
        "QtQml",
        "QtPdf",
        "openvino/libs/libhwloc.dylib",
        "openvino/libs/libtbbbind_2_5.3.dylib",
        "some_pkg/foo.lib",
        "some_pkg/bar.dll",
        "assets/.DS_Store",
    ],
)
def test_spec_entry_exclusions(dest: str):
    assert build_macos.is_excluded_spec_entry(dest) is True


@pytest.mark.parametrize(
    "dest",
    [
        # OpenCV macOS cv2.abi3.so 硬链接 ffmpeg 与 libavif，严禁裁剪
        "cv2/.dylibs/libavcodec.61.19.101.dylib",
        "cv2/.dylibs/libavformat.61.7.100.dylib",
        "cv2/.dylibs/libswscale.8.3.100.dylib",
        "cv2/.dylibs/libavutil.59.39.100.dylib",
        "cv2/.dylibs/libavif.16.3.0.dylib",
        "PIL/.dylibs/libavif.16.4.2.dylib",
        # OpenVINO arm64 核心插件与库
        "openvino/libs/libopenvino_arm_cpu_plugin.so",
        "openvino/libs/libopenvino_onnx_frontend.2620.dylib",
        "openvino/libs/libopenvino.2620.dylib",
        "openvino/libs/libtbb.12.dylib",
        # RapidOCR MOBILE 模型与词典
        "rapidocr/models/ch_PP-OCRv4_det_mobile.onnx",
        "rapidocr/models/ch_PP-OCRv4_rec_mobile.onnx",
        "rapidocr/models/ppocr_keys_v1.txt",
        "rapidocr/config.yaml",
        "rapidocr/default_models.yaml",
        # OpenCC 运行时词库与扩展
        "opencc/clib/share/opencc/t2s.json",
        "opencc/clib/share/opencc/STPhrases.ocd2",
        "opencc/clib/opencc_clib.cpython-314-darwin.so",
        # Selenium macOS manager
        "selenium/webdriver/common/macos/selenium-manager",
        # 必需 Qt 框架
        "PySide6/Qt/lib/QtCore.framework/Versions/A/QtCore",
        "PySide6/Qt/lib/QtGui.framework/Versions/A/QtGui",
        "PySide6/Qt/lib/QtWidgets.framework/Versions/A/QtWidgets",
        "PySide6/Qt/lib/QtSvg.framework/Versions/A/QtSvg",
        "PySide6/Qt/lib/QtDBus.framework/Versions/A/QtDBus",
    ],
)
def test_spec_entry_retentions(dest: str):
    assert build_macos.is_excluded_spec_entry(dest) is False


def _minimal_valid_toc():
    binaries = [
        ("openvino/libs/libopenvino_arm_cpu_plugin.so", "/fake/libopenvino_arm_cpu_plugin.so", "BINARY"),
        ("openvino/libs/libopenvino_onnx_frontend.2620.dylib", "/fake/libopenvino_onnx_frontend.2620.dylib", "BINARY"),
        ("openvino/libs/libopenvino.2620.dylib", "/fake/libopenvino.2620.dylib", "BINARY"),
        ("openvino/libs/libtbb.12.dylib", "/fake/libtbb.12.dylib", "BINARY"),
        ("selenium/webdriver/common/macos/selenium-manager", "/fake/selenium-manager", "BINARY"),
    ]
    datas = [
        ("rapidocr/models/ch_PP-OCRv4_det_mobile.onnx", "/fake/det.onnx", "DATA"),
        ("rapidocr/models/ch_PP-OCRv4_rec_mobile.onnx", "/fake/rec.onnx", "DATA"),
        ("rapidocr/models/ppocr_keys_v1.txt", "/fake/keys.txt", "DATA"),
        ("opencc/clib/share/opencc/t2s.json", "/fake/t2s.json", "DATA"),
        ("opencc/clib/share/opencc/TSCharacters.ocd2", "/fake/TSCharacters.ocd2", "DATA"),
    ]
    return binaries, datas


def test_validate_spec_toc_accepts_valid_and_rejects_regressions():
    binaries, datas = _minimal_valid_toc()
    build_macos.validate_spec_toc(binaries, datas)

    # 缺失 OpenVINO arm64 插件必须失败
    without_plugin = [b for b in binaries if "arm_cpu_plugin" not in b[0]]
    with pytest.raises(RuntimeError, match="libopenvino_arm_cpu_plugin.so"):
        build_macos.validate_spec_toc(without_plugin, datas)

    # 混入 QtWebEngineCore 必须失败
    with_webengine = binaries + [("PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/QtWebEngineCore", "/fake/we", "BINARY")]
    with pytest.raises(RuntimeError, match="QtWebEngineCore|重型 Qt"):
        build_macos.validate_spec_toc(with_webengine, datas)

    # 混入 _infer 模型必须失败
    with_infer = datas + [("rapidocr/models/ch_PP-OCRv4_det_infer.onnx", "/fake/infer.onnx", "DATA")]
    with pytest.raises(RuntimeError, match="_infer"):
        build_macos.validate_spec_toc(binaries, with_infer)


def test_reclassify_selenium_manager_and_deduplicate_toc():
    binaries = [("foo.dylib", "/a/foo.dylib", "DATA")]
    datas = [
        ("selenium/webdriver/common/macos/selenium-manager", "/a/selenium-manager", "DATA"),
        ("rapidocr/config.yaml", "/a/config.yaml", "DATA"),
    ]
    new_bins, new_datas = build_macos.reclassify_selenium_manager(binaries, datas)
    assert ("selenium/webdriver/common/macos/selenium-manager", "/a/selenium-manager", "BINARY") in new_bins
    assert all("selenium-manager" not in d[0] for d in new_datas)

    deduped = build_macos.deduplicate_toc(
        [
            ("QtCore.framework/QtCore", "/a/file", "DATA"),
            ("QtCore.framework/QtCore", "Versions/Current/QtCore", "SYMLINK"),
        ]
    )
    assert deduped == [("QtCore.framework/QtCore", "Versions/Current/QtCore", "SYMLINK")]


def test_macos_spec_syntax_and_design_invariants():
    text = MACOS_SPEC.read_text(encoding="utf-8")
    tree = ast.parse(text, str(MACOS_SPEC))

    # 不使用 Windows OpenSSL DLL 逻辑，复用 runtime hook
    assert "pyi_rth_openssl_env.py" in text
    assert "python_openssl_binaries" not in text
    assert "MERGE(" not in text
    assert 'target_arch="arm64"' in text or "target_arch='arm64'" in text

    # 验证 COLLECT 中 cli_exe 排在 gui_exe 之前（确保 BUNDLE 继承 console=False，不写入 LSBackgroundOnly）
    collect_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "COLLECT"
    ]
    assert len(collect_calls) == 1
    arg_names = [a.id for a in collect_calls[0].args if isinstance(a, ast.Name)]
    assert arg_names.index("cli_exe") < arg_names.index("gui_exe")


# ---------- 3. 只读资源裁剪与打包落地 ----------

@pytest.mark.parametrize(
    "rel, expected",
    [
        ("binary/7za.exe", False),
        ("binary/aria2c.exe", False),
        ("binary/m7a-device-service.jar", True),
        ("logo/March7th.ico", True),
        ("logo/evernight/icon.ico", True),
        ("logo/Terminal.ico", False),
        ("logo/Updater.ico", False),
        ("logo/christmas.ico", True),
        ("logo/evernight/christmas.ico", True),
        ("app/images/christmas/hat.webp", True),
        ("app/images/christmas/notification.png", True),
        ("docsify/index.html", False),
        ("docsify/css/theme.css", False),
        ("screenshot/March7th.png", True),  # main.py 运行时测试通知图片引用
        ("screenshot/README.png", False),
        ("screenshot/README_Android.png", False),
        ("screenshot/sponsor.jpg", False),
        ("screenshot/star.gif", False),
        ("locales/zh_CN/LC_MESSAGES/march7th.mo", True),
        ("locales/zh_TW/LC_MESSAGES/march7th.mo", True),
        ("locales/.DS_Store", False),
        ("locales/zh-TW/.DS_Store", False),
        ("config/version.txt", True),
        ("agent/skills/march7th-assistant/SKILL.md", True),
    ],
)
def test_should_include_asset(rel: str, expected: bool):
    assert build_macos.should_include_asset(rel) is expected


def test_stage_bundle_resources_prunes_and_links(tmp_path: Path):
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir(parents=True)
    (fake_repo / "README.md").write_text("# README\n", encoding="utf-8")
    (fake_repo / "assets" / "agent").mkdir(parents=True)
    (fake_repo / "assets" / "agent" / "AGENTS.md").write_text("# AGENTS\n", encoding="utf-8")
    (fake_repo / "assets" / "binary").mkdir(parents=True)
    (fake_repo / "assets" / "binary" / "7za.exe").write_bytes(b"MZ")
    (fake_repo / "assets" / "binary" / "aria2c.exe").write_bytes(b"MZ")
    (fake_repo / "assets" / "logo" / "evernight").mkdir(parents=True)
    (fake_repo / "assets" / "logo" / "March7th.ico").write_bytes(b"ico")
    (fake_repo / "assets" / "logo" / "evernight" / "icon.ico").write_bytes(b"ico")
    (fake_repo / "assets" / "logo" / "Terminal.ico").write_bytes(b"ico")
    (fake_repo / "assets" / "logo" / "Updater.ico").write_bytes(b"ico")
    (fake_repo / "assets" / "docsify").mkdir(parents=True)
    (fake_repo / "assets" / "docsify" / "index.html").write_text("<html/>", encoding="utf-8")
    (fake_repo / "assets" / "screenshot").mkdir(parents=True)
    (fake_repo / "assets" / "screenshot" / "March7th.png").write_bytes(b"png")
    (fake_repo / "assets" / "screenshot" / "README.png").write_bytes(b"png")
    (fake_repo / "assets" / "locales" / "zh_CN" / "LC_MESSAGES").mkdir(parents=True)
    (fake_repo / "assets" / "locales" / "zh_CN" / "LC_MESSAGES" / "march7th.mo").write_bytes(b"mo")
    (fake_repo / "assets" / ".DS_Store").write_bytes(b"ds")

    fake_jar = tmp_path / "m7a-device-service.jar"
    fake_jar.write_bytes(b"PK\x03\x04jar")

    fake_app = tmp_path / "March7th Assistant.app"
    (fake_app / "Contents" / "MacOS").mkdir(parents=True)
    (fake_app / "Contents" / "Frameworks").mkdir(parents=True)
    (fake_app / "Contents" / "Resources").mkdir(parents=True)

    stats = build_macos.stage_bundle_resources(fake_app, fake_repo, adb_jar_path=fake_jar)
    assert stats["copied"] >= 6
    assert stats["skipped"] >= 7

    res = fake_app / "Contents" / "Resources"
    assert (res / "README.md").is_file()
    assert (res / "AGENTS.md").is_file()
    assert (res / "assets" / "binary" / "m7a-device-service.jar").is_file()
    assert (res / "assets" / "logo" / "March7th.ico").is_file()
    assert (res / "assets" / "logo" / "evernight" / "icon.ico").is_file()
    assert (res / "assets" / "screenshot" / "March7th.png").is_file()
    assert (res / "assets" / "locales" / "zh_CN" / "LC_MESSAGES" / "march7th.mo").is_file()

    assert not (res / "assets" / "binary" / "7za.exe").exists()
    assert not (res / "assets" / "binary" / "aria2c.exe").exists()
    assert not (res / "assets" / "logo" / "Terminal.ico").exists()
    assert not (res / "assets" / "logo" / "Updater.ico").exists()
    assert not (res / "assets" / "docsify").exists()
    assert not (res / "assets" / "screenshot" / "README.png").exists()
    assert list(fake_app.rglob(".DS_Store")) == []

    fw_assets = fake_app / "Contents" / "Frameworks" / "assets"
    assert fw_assets.is_symlink()
    assert os.readlink(fw_assets) == "../Resources/assets"


# ---------- 4. Mach-O 检测、minos 与动态库依赖解析 ----------

def test_parse_macho_minos_and_dylib_refs(tmp_path: Path):
    otool_build = """
Load command 9
      cmd LC_BUILD_VERSION
  cmdsize 32
 platform 1
    minos 27.0
      sdk 27.0
"""
    assert build_macos.parse_macho_minos(otool_build) == (27, 0)
    assert build_macos.compare_versions_le((15, 0), (15, 0)) is True
    assert build_macos.compare_versions_le((14, 5), (15, 0)) is True
    assert build_macos.compare_versions_le((27, 0), (15, 0)) is False

    otool_legacy = """
Load command 8
      cmd LC_VERSION_MIN_MACOSX
  cmdsize 16
  version 10.15
      sdk 11.0
"""
    assert build_macos.parse_macho_minos(otool_legacy) == (10, 15)

    otool_l = """
/tmp/app/libfoo.dylib:
\t@rpath/libfoo.dylib (compatibility version 1.0.0, current version 1.0.0)
\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1336.0.0)
\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation (compatibility version 150.0.0)
\t/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14/Python (compatibility version 3.14.0)
\t/usr/local/lib/libhwloc.15.dylib (compatibility version 22.0.0)
\t/Users/builder/libsecret.dylib (compatibility version 1.0.0)
"""
    bad = verify_macos_bundle.find_forbidden_dylib_refs(otool_l)
    assert bad == [
        "/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14/Python",
        "/usr/local/lib/libhwloc.15.dylib",
        "/Users/builder/libsecret.dylib",
    ]

    # Mach-O 64-bit vs Java .class (0xCAFEBABE + major version 65)
    macho_bin = tmp_path / "dummy_bin"
    macho_bin.write_bytes(b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01")
    assert build_macos.is_macho_file(macho_bin) is True

    fat_bin = tmp_path / "dummy_fat"
    fat_bin.write_bytes(b"\xca\xfe\xba\xbe\x00\x00\x00\x02")
    assert build_macos.is_macho_file(fat_bin) is True

    java_class = tmp_path / "Dummy.bin"
    java_class.write_bytes(b"\xca\xfe\xba\xbe\x00\x00\x00\x41")  # major version 65
    assert build_macos.is_macho_file(java_class) is False


def test_build_isolated_env_strips_python_and_uses_temp_home(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/fake/venv")
    monkeypatch.setenv("PYTHONPATH", "/fake/repo")
    monkeypatch.setenv("CONDA_PREFIX", "/fake/conda")

    temp_home = tmp_path / "三月七 HOME"
    env = verify_macos_bundle.build_isolated_env(temp_home)
    assert env["HOME"] == str(temp_home)
    assert env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin"
    assert env["M7A_DISABLE_TELEMETRY"] == "1"
    assert "VIRTUAL_ENV" not in env
    assert "PYTHONPATH" not in env
    assert "CONDA_PREFIX" not in env


def test_assert_telemetry_not_initialized(tmp_path: Path):
    cfg = tmp_path / "config.yaml"
    verify_macos_bundle._assert_telemetry_not_initialized(cfg)

    cfg.write_text("telemetry_enable: true\ntelemetry_id: ''\ntelemetry_secret: ''\n", encoding="utf-8")
    verify_macos_bundle._assert_telemetry_not_initialized(cfg)

    cfg.write_text("telemetry_id: '0123456789abcdef0123456789abcdef'\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="遥测身份"):
        verify_macos_bundle._assert_telemetry_not_initialized(cfg)


# ---------- 5. ADB staging 脚本、CI 与发版工作流结构 ----------

def test_stage_adb_service_sh_exists_executable_and_valid_bash():
    assert STAGE_ADB_SH.is_file()
    if os.name != "nt":
        mode = STAGE_ADB_SH.stat().st_mode
        assert mode & stat.S_IXUSR, "stage-adb-service.sh 必须具备可执行权限"
    elif shutil.which("git") and (REPO / ".git").exists():
        staged = subprocess.run(
            ["git", "ls-files", "--stage", "--", ".github/scripts/stage-adb-service.sh"],
            cwd=REPO,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=True,
        ).stdout.strip()
        if staged:
            assert staged.startswith("100755 "), f"Git 索引中的 stage-adb-service.sh 应为 100755，实际：{staged!r}"
    text = STAGE_ADB_SH.read_text(encoding="utf-8")
    assert ":device-service:assemble" in text
    assert "m7a.androidPlatform" in text
    assert "m7a.buildTools" in text

    if os.name != "nt" and shutil.which("bash"):
        proc = subprocess.run(
            ["bash", "-n", str(STAGE_ADB_SH)],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert proc.returncode == 0, proc.stderr


def test_verify_macos_bundle_keep_temp_passes_delete_false():
    src = (REPO / "tools" / "macos" / "verify_macos_bundle.py").read_text(encoding="utf-8")
    assert "delete=not args.keep_temp" in src


def test_macos_ci_workflow_structure():
    data = _load_yaml(MACOS_WORKFLOW)
    on_block = data.get("on", data.get(True))
    assert "workflow_dispatch" in on_block
    assert "pull_request" in on_block
    assert "workflow_call" in on_block
    assert on_block["workflow_call"]["inputs"]["release"]["type"] == "boolean"

    build_job = data["jobs"]["build"]
    assert build_job["runs-on"] == "macos-15"
    assert build_job["timeout-minutes"] == 45
    assert build_job["env"]["M7A_DISABLE_TELEMETRY"] == "1"

    steps = build_job["steps"]
    run_scripts = "\n".join(step.get("run", "") for step in steps)
    assert "uv sync --group build" in run_scripts
    assert "python -m tools.i18n compile" in run_scripts
    assert "build.py --task ocr" in run_scripts
    assert "stage-adb-service.sh" in run_scripts
    assert "tools/macos/build_macos.py" in run_scripts
    assert "tools/macos/verify_macos_bundle.py" in run_scripts

    uploaded_names = {
        step["with"]["name"]
        for step in steps
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    }
    assert {"macos-ci", "macos-release"}.issubset(uploaded_names)


def test_build_release_workflow_parallel_build_and_unified_publish():
    data = _load_yaml(RELEASE_WORKFLOW)
    jobs = data["jobs"]

    # 1. 三端并行构建：build / android / macos 彼此不串行依赖
    for parallel_job in ("build", "android", "macos"):
        assert parallel_job in jobs
        assert _normalize_needs(jobs[parallel_job].get("needs")) == set(), (
            f"{parallel_job} 不应串行依赖其他构建 job"
        )

    # 2. macOS 逃生开关与可复用工作流调用
    macos_job = jobs["macos"]
    assert "vars.MACOS_RELEASE_ENABLED == 'true'" in macos_job["if"]
    assert "startsWith(github.ref, 'refs/tags/')" in macos_job["if"]
    assert macos_job["uses"] == "./.github/workflows/15.macos.yml"
    assert macos_job["with"]["release"] is True

    # 3. Windows build 仅负责构建并上传 windows-release（含 7z/zip/update.7z/changelog）
    build_steps = jobs["build"]["steps"]
    win_upload_steps = [
        s for s in build_steps
        if str(s.get("uses", "")).startswith("actions/upload-artifact@")
        and s.get("with", {}).get("name") == "windows-release"
    ]
    assert len(win_upload_steps) == 1
    win_upload_with = win_upload_steps[0]["with"]
    assert win_upload_with["compression-level"] == 0
    for expected_file in (
        "March7thAssistant_full.zip",
        "March7thAssistant_full.7z",
        "update.7z",
        "changelog_temp.md",
    ):
        assert expected_file in win_upload_with["path"]

    # 4. 统一收口 publish job 依赖三端并在草稿态校验全部 SHA-256 与 legacy_pick 后一次性公开
    publish_job = jobs["publish"]
    assert publish_job["runs-on"] == "ubuntu-latest"
    assert _normalize_needs(publish_job.get("needs")) == {"build", "android", "macos"}
    pub_if = publish_job["if"]
    assert "needs.build.result == 'success'" in pub_if
    assert "needs.android.result == 'success' || needs.android.result == 'skipped'" in pub_if
    assert "needs.macos.result == 'success' || needs.macos.result == 'skipped'" in pub_if

    pub_steps = publish_job["steps"]
    downloaded_artifacts = {
        s["with"]["name"]
        for s in pub_steps
        if str(s.get("uses", "")).startswith("actions/download-artifact@")
    }
    assert downloaded_artifacts == {"windows-release", "android-release", "macos-release"}

    draft_release_steps = [
        s for s in pub_steps if str(s.get("uses", "")).startswith("softprops/action-gh-release@")
    ]
    assert len(draft_release_steps) == 1
    draft_with = draft_release_steps[0]["with"]
    assert draft_with["draft"] is True
    assert draft_with["preserve_order"] is True
    assert draft_with["fail_on_unmatched_files"] is True
    files_text = draft_with["files"]
    assert files_text.index("March7thAssistant_full.zip") < files_text.index("March7thAssistant_full_macos_arm64.dmg")
    assert files_text.index("March7thAssistant_full.7z") < files_text.index("March7thAssistant_full_macos_arm64.dmg")
    assert files_text.index("update.7z") < files_text.index("March7thAssistant_full_macos_arm64.dmg")

    verify_step = next(s for s in pub_steps if s.get("id") == "publish_draft")
    verify_run = verify_step["run"]
    for token in (
        "March7thAssistant_full.zip",
        "March7thAssistant_full.7z",
        "update.7z",
        "March7thAssistant_full_android.apk",
        "March7thAssistant_full_macos_arm64.dmg",
        "legacy_pick(true)",
        "legacy_pick(false)",
        "draft=false",
    ):
        assert token in verify_run

    # MirrorChyan 改为通过 workflow_call 统一并入主发版流程，publish 不再外部 gh workflow run 也不再需要 actions: write
    assert publish_job["permissions"] == {"contents": "write"}
    assert all("MirrorChyan Uploading" not in s.get("run", "") for s in pub_steps)
    assert all("MirrorChyan Uploading" not in s.get("run", "") for s in build_steps)

    # 5. 下游 mirror-windows、mirror-release-note、mirror-android、mirror-macos 与 notify-mirror 仅在 publish 成功后单次执行
    mirror_windows = jobs["mirror-windows"]
    assert _normalize_needs(mirror_windows.get("needs")) == {"build", "publish"}
    assert "needs.build.result == 'success'" in mirror_windows["if"]
    assert "needs.publish.outputs.mirror_release_ready == 'true'" in mirror_windows["if"]
    assert mirror_windows["uses"] == "./.github/workflows/4.upload_mirrorchyan.yml"
    assert mirror_windows["permissions"] == {"contents": "read"}
    assert mirror_windows["with"] == {"tag": "${{ github.ref_name }}"}
    assert mirror_windows["secrets"] == {"MirrorChyanUploadToken": "${{ secrets.MirrorChyanUploadToken }}"}

    mirror_note = jobs["mirror-release-note"]
    assert _normalize_needs(mirror_note.get("needs")) == {"publish"}
    assert "needs.publish.outputs.mirror_release_ready == 'true'" in mirror_note["if"]
    assert mirror_note["uses"] == "./.github/workflows/5.upload_mirrorchyan_release_note.yml"
    assert mirror_note["permissions"] == {"contents": "read"}
    assert mirror_note["with"] == {"tag": "${{ github.ref_name }}"}
    assert mirror_note["secrets"] == {"MirrorChyanUploadToken": "${{ secrets.MirrorChyanUploadToken }}"}

    assert _normalize_needs(jobs["mirror-android"].get("needs")) == {"android", "publish"}
    assert "needs.publish.outputs.mirror_release_ready == 'true'" in jobs["mirror-android"]["if"]
    assert "mirror-macos" in jobs
    mirror_macos = jobs["mirror-macos"]
    assert _normalize_needs(mirror_macos.get("needs")) == {"macos", "publish"}
    assert "needs.macos.result == 'success'" in mirror_macos["if"]
    assert "needs.publish.outputs.mirror_release_ready == 'true'" in mirror_macos["if"]
    assert mirror_macos["uses"] == "./.github/workflows/16.upload_mirrorchyan_macos.yml"
    assert mirror_macos["permissions"] == {"contents": "read"}
    assert mirror_macos["with"] == {"tag": "${{ github.ref_name }}"}
    assert mirror_macos["secrets"] == {"MirrorChyanUploadToken": "${{ secrets.MirrorChyanUploadToken }}"}
    assert _normalize_needs(jobs["notify-mirror"].get("needs")) == {"publish"}
    assert "needs.publish.outputs.mirror_release_ready == 'true'" in jobs["notify-mirror"]["if"]
    assert "publish-macos" not in jobs

    # 校验 4/5 均声明 workflow_call 且保留原有独立触发入口
    for wf_name, extra_triggers in (
        ("4.upload_mirrorchyan.yml", ("workflow_dispatch",)),
        ("5.upload_mirrorchyan_release_note.yml", ("workflow_dispatch", "release")),
    ):
        wf_data = _load_yaml(REPO / ".github" / "workflows" / wf_name)
        wf_on = wf_data.get("on") or wf_data.get(True)
        for trigger in (*extra_triggers, "workflow_call"):
            assert trigger in wf_on, f"{wf_name} 缺少触发器 {trigger}"
        assert wf_on["workflow_call"]["inputs"]["tag"]["required"] is True
        assert wf_on["workflow_call"]["secrets"]["MirrorChyanUploadToken"]["required"] is True
        assert wf_data["permissions"] == {"contents": "read"}


def test_legacy_pick_compatibility_with_macos_dmg():
    upload_order = [
        "March7thAssistant_full.zip",
        "March7thAssistant_full.7z",
        "update.7z",
        "March7thAssistant_full_android.apk",
        "March7thAssistant_full_macos_arm64.dmg",
    ]
    alpha_order = sorted(upload_order)

    for order in (upload_order, alpha_order):
        assert _legacy_pick(order, True) in {"March7thAssistant_full.7z", "March7thAssistant_full.zip"}
        assert _legacy_pick(order, False) == "update.7z"

    # 若环境装有 jq，直接用真实 jq 校验 publish_draft 的草稿校验逻辑（覆盖全开/单开与异常拒放）
    jq_bin = shutil.which("jq")
    if not jq_bin:
        return

    jq_filter = """
        def legacy_pick($full):
          [.assets[] | select((.browser_download_url | contains("full")) == $full) | .name][0];
        .draft and
        (.tag_name == env.GITHUB_REF_NAME) and
        (
          [.assets[] | select(.state == "uploaded") | {key: .name, value: .digest}]
          | from_entries as $actual
          | ($actual | keys | sort) == ($expected | keys | sort)
          and ($expected | to_entries | all($actual[.key] == .value))
        ) and
        (legacy_pick(true) | . == "March7thAssistant_full.7z" or . == "March7thAssistant_full.zip") and
        (legacy_pick(false) == "update.7z")
    """
    expected = {
        "March7thAssistant_full.zip": "sha256:" + "1" * 64,
        "March7thAssistant_full.7z": "sha256:" + "2" * 64,
        "update.7z": "sha256:" + "3" * 64,
        "March7thAssistant_full_android.apk": "sha256:" + "4" * 64,
        "March7thAssistant_full_macos_arm64.dmg": "sha256:" + "5" * 64,
    }
    release_payload = {
        "draft": True,
        "tag_name": "v2026.12.12",
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "digest": digest,
                "browser_download_url": f"https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.12/{name}",
            }
            for name, digest in expected.items()
        ],
    }
    env = os.environ.copy()
    env["GITHUB_REF_NAME"] = "v2026.12.12"

    ok = subprocess.run(
        [jq_bin, "-e", "--argjson", "expected", json.dumps(expected), jq_filter],
        input=json.dumps(release_payload),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
    )
    assert ok.returncode == 0, ok.stderr

    # 篡改 DMG 摘要时必须拒绝公开
    tampered = json.loads(json.dumps(release_payload))
    tampered["assets"][-1]["digest"] = "sha256:" + "0" * 64
    bad = subprocess.run(
        [jq_bin, "-e", "--argjson", "expected", json.dumps(expected), jq_filter],
        input=json.dumps(tampered),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
    )
    assert bad.returncode != 0


def test_sanitize_macho_code_signature_repairs_misaligned_linkedit_only(tmp_path):
    import struct

    def _build_fake_macho(trailing_pad: int) -> bytes:
        # 构造最小 64 位 Mach-O：header(32) + LC_SEGMENT_64 __LINKEDIT(72) + LC_CODE_SIGNATURE(16)
        le_cmdsize = 72
        cs_cmdsize = 16
        sizeofcmds = le_cmdsize + cs_cmdsize
        le_fileoff = 128
        cs_dataoff = 192
        cs_datasize = 64
        le_filesize = (cs_dataoff - le_fileoff) + cs_datasize + trailing_pad

        buf = bytearray(le_fileoff + le_filesize)
        struct.pack_into("<8I", buf, 0, 0xFEEDFACF, 0x0100000C, 0, 6, 2, sizeofcmds, 0, 0)
        struct.pack_into("<2I", buf, 32, 0x19, le_cmdsize)
        buf[40:50] = b"__LINKEDIT"
        struct.pack_into("<4Q", buf, 56, 0x4000, 0x4000, le_fileoff, le_filesize)
        struct.pack_into("<4I", buf, 32 + le_cmdsize, 0x1D, cs_cmdsize, cs_dataoff, cs_datasize)
        return bytes(buf)

    # 正常对齐的二进制原样返回
    healthy = tmp_path / "healthy.dylib"
    healthy.write_bytes(_build_fake_macho(trailing_pad=0))
    out_dir = tmp_path / "sanitized"
    assert build_macos.sanitize_macho_code_signature(healthy, out_dir) == healthy

    # 模拟 Intel OpenVINO TBB 尾部多出 16 字节错位的二进制：生成剥离坏签名并截断对齐的副本
    broken = tmp_path / "libtbb.12.dylib"
    broken.write_bytes(_build_fake_macho(trailing_pad=16))
    repaired = build_macos.sanitize_macho_code_signature(broken, out_dir)
    assert repaired != broken
    assert repaired.parent.parent == out_dir
    repaired_bytes = repaired.read_bytes()
    assert len(repaired_bytes) == 192
    _magic, _cpu, _sub, _ft, ncmds, sizeofcmds, _fl, _res = struct.unpack_from("<8I", repaired_bytes, 0)
    assert ncmds == 1
    assert sizeofcmds == 72
    _vmaddr, _vmsize, le_fileoff, le_filesize = struct.unpack_from("<4Q", repaired_bytes, 56)
    assert le_fileoff == 128 and le_filesize == 64


def test_macos_icon_master_follows_apple_hig_and_avoids_double_padding():
    from PIL import Image

    # 1. 满幅不透明原画 -> 824/1024 连续圆角 + 透明留白 + 柔光阴影
    full_bleed = Image.new("RGBA", (1254, 1254), (255, 160, 200, 255))
    master = build_macos.render_macos_icon_master(full_bleed, target_size=512, supersample=2)
    assert master.size == (512, 512)
    alpha = master.getchannel("A")
    assert alpha.getpixel((0, 0)) == 0
    body = alpha.point(lambda v: 255 if v >= 200 else 0).getbbox()
    assert body is not None
    ratio = max(body[2] - body[0], body[3] - body[1]) / 512.0
    assert 0.79 <= ratio <= 0.82
    # 底部存在柔光阴影（主体下方有半透明像素）
    assert alpha.getpixel((256, min(511, body[3] + 8))) > 0

    # 2. Windows 满格圆角 ICO（不透明主体约 96%）-> 规范缩放到 824/1024
    with Image.open(build_macos.DEFAULT_ICO_PATH) as ico:
        ico_rgba = ico.convert("RGBA")
    from_ico = build_macos.render_macos_icon_master(ico_rgba, target_size=512, supersample=2)
    ico_body = from_ico.getchannel("A").point(lambda v: 255 if v >= 200 else 0).getbbox()
    assert ico_body is not None
    ico_ratio = max(ico_body[2] - ico_body[0], ico_body[3] - ico_body[1]) / 512.0
    assert 0.79 <= ico_ratio <= 0.82

    # 3. 已经具备 80.5% 留白的母图再次传入，不会二次缩小
    repadded = build_macos.render_macos_icon_master(master, target_size=512, supersample=2)
    re_body = repadded.getchannel("A").point(lambda v: 255 if v >= 200 else 0).getbbox()
    assert re_body == body


def test_prebuilt_macos_icns_exists_and_uses_hig_padding():
    for icns in (build_macos.DEFAULT_MACOS_ICNS_PATH, build_macos.DEFAULT_EVERNIGHT_ICNS_PATH):
        assert icns.is_file(), f"缺少预生成的规范 macOS 图标：{icns}"
        with icns.open("rb") as fh:
            assert fh.read(4) == b"icns"


def test_macos_dock_icon_padding_and_bundle_reset(monkeypatch, tmp_path):
    from PySide6.QtGui import QColor, QImage
    from app.common import window_icon

    # 1. 满格 256x256 图标在 Dock 渲染时缩放到 824/1024 安全边距
    src = QImage(256, 256, QImage.Format.Format_RGBA8888)
    src.fill(QColor(220, 120, 180, 255))
    padded = window_icon._render_padded_macos_dock_image(src, canvas_size=256)
    assert padded.size().width() == 256 and padded.size().height() == 256
    assert padded.pixelColor(0, 0).alpha() == 0
    assert padded.pixelColor(128, 128).alpha() == 255
    # 边缘 20px 内应为透明留白（(256 - 206) / 2 = 25px）
    assert padded.pixelColor(128, 10).alpha() == 0
    assert padded.pixelColor(128, 245).alpha() == 0

    # 2. 长夜月图标路径优先解析为打包态或源码态的 Evernight.icns
    fake_res = tmp_path / "Resources"
    fake_res.mkdir()
    bundle_evernight = fake_res / "Evernight.icns"
    bundle_evernight.write_bytes(b"icns")
    monkeypatch.setattr(window_icon, "is_macos_app_bundle", lambda: True)
    monkeypatch.setattr(window_icon, "resource_dir", lambda: fake_res)
    assert window_icon._resolve_macos_icns_path(Path("./assets/logo/evernight/icon.ico").resolve()) == bundle_evernight

    monkeypatch.setattr(window_icon, "is_macos_app_bundle", lambda: False)
    assert (
        window_icon._resolve_macos_icns_path(Path("./assets/logo/evernight/icon.ico").resolve())
        == build_macos.DEFAULT_EVERNIGHT_ICNS_PATH
    )

    # 3. .app 打包态 + 默认 March7th.ico 时调用 setApplicationIconImage_(None) 恢复原生 .icns
    calls = []

    class FakeNSApp:
        def setApplicationIconImage_(self, img):
            calls.append(img)

    class FakeNSApplication:
        @staticmethod
        def sharedApplication():
            return FakeNSApp()

    fake_appkit = type("AppKit", (), {"NSApplication": FakeNSApplication})
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setattr(window_icon, "is_macos_app_bundle", lambda: True)

    window_icon._sync_macos_dock_icon("./assets/logo/March7th.ico")
    assert calls == [None]

    # 4. 切换到 Evernight 图标时，传给 AppKit 的是带安全边距的自定义图标，而不是 None
    sentinel = object()
    monkeypatch.setattr(window_icon, "_build_macos_dock_nsimage", lambda path: sentinel)
    window_icon._sync_macos_dock_icon("./assets/logo/evernight/icon.ico")
    assert calls == [None, sentinel]


# ---------- 8. 冻结版 OCR 自检引擎与状态一致性校验 ----------

def _load_main_run_ocr_self_check():
    """从 main.py AST 抽取 _run_ocr_self_check，避免触发模块顶层工作目录切换。"""
    source = (REPO / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(REPO / "main.py"))
    fn_node = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_run_ocr_self_check"
    )
    mod = ast.Module(body=[fn_node], type_ignores=[])
    namespace: dict = {}
    exec(compile(mod, str(REPO / "main.py"), "exec"), namespace)
    return namespace["_run_ocr_self_check"]


def test_ocr_self_check_rejects_openvino_init_failure_fallback_to_onnx(monkeypatch, tmp_path):
    """OpenVINO 初始化抛错并自动回退 ONNX 成功时，验收必须识别模式/标志不一致并失败。"""
    import importlib.util
    from types import SimpleNamespace
    from PIL import Image
    from module.ocr.ocr import OCR

    run_ocr_self_check = _load_main_run_ocr_self_check()
    sample_png = tmp_path / "ocr_sample.png"
    Image.new("RGB", (120, 40), "white").save(sample_png, format="PNG")

    class FakeEngineType:
        OPENVINO = "openvino"
        ONNXRUNTIME = "onnxruntime"

    class FakeLangDet:
        CH = "ch"

    class FakeModelType:
        MOBILE = "mobile"

    class FakeOCRVersion:
        PPOCRV4 = "PP-OCRv4"

    class FakeOCRResult:
        def to_json(self):
            return [{"box": [[0, 0], [80, 0], [80, 20], [0, 20]], "txt": "三月七小助手 星穹铁道", "score": 0.99}]

    fail_openvino = {"value": True}
    init_rec_engines: list[str] = []

    class FakeRapidOCR:
        def __init__(self, params=None):
            rec_engine = (params or {}).get("Rec.engine_type")
            init_rec_engines.append(rec_engine)
            if fail_openvino["value"] and rec_engine == FakeEngineType.OPENVINO:
                raise RuntimeError("simulated OpenVINO init failure")

        def __call__(self, img):
            return FakeOCRResult()

    fake_rapidocr = SimpleNamespace(
        EngineType=FakeEngineType,
        LangDet=FakeLangDet,
        ModelType=FakeModelType,
        OCRVersion=FakeOCRVersion,
        RapidOCR=FakeRapidOCR,
    )
    monkeypatch.setitem(sys.modules, "rapidocr", fake_rapidocr)
    monkeypatch.setattr(sys, "platform", "darwin")
    real_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, package=None: (
            object() if name in ("onnxruntime", "openvino") else real_find_spec(name, package)
        ),
    )
    monkeypatch.setattr(OCR, "_check_windows_version", lambda self: False)
    monkeypatch.setattr(OCR, "_can_use_openvino_fallback", lambda self: (True, ""))
    monkeypatch.setattr(OCR, "_normalize_machine", lambda self: "arm64")
    monkeypatch.setattr(OCR, "_get_selected_mode", lambda self: "auto")
    monkeypatch.setattr(OCR, "_disable_openvino_telemetry", lambda self: None)
    monkeypatch.setattr(OCR, "_disable_openvino_runtime_cache", lambda self: None)
    monkeypatch.setattr(OCR, "_disable_kleidiai_for_rapidocr", lambda self: None)
    monkeypatch.setattr(OCR, "_is_memory_low", lambda self: False)

    # 场景 1：OpenVINO 初始化抛错、自动回退 ONNX 成功，打包自检仍拒绝默认轮回退。
    payload_fallback = run_ocr_self_check(str(sample_png))
    by_label = {entry["label"]: entry for entry in payload_fallback["engines"]}
    assert init_rec_engines == [FakeEngineType.OPENVINO, FakeEngineType.ONNXRUNTIME, FakeEngineType.ONNXRUNTIME]
    assert by_label["default"]["resolved_mode"] == "onnx_cpu"
    assert by_label["default"]["using_openvino"] is False
    assert by_label["onnx_cpu"]["resolved_mode"] == "onnx_cpu"
    assert by_label["onnx_cpu"]["using_openvino"] is False

    with pytest.raises(RuntimeError, match="实际引擎与预期不符"):
        verify_macos_bundle.validate_ocr_self_check_payload(payload_fallback)

    # 场景 2：OpenVINO 与强制 ONNX 均真正初始化并识别成功 -> 校验通过
    init_rec_engines.clear()
    fail_openvino["value"] = False
    payload_ok = run_ocr_self_check(str(sample_png))
    validated = verify_macos_bundle.validate_ocr_self_check_payload(payload_ok)
    assert init_rec_engines == [FakeEngineType.OPENVINO, FakeEngineType.ONNXRUNTIME]
    assert validated["default"]["resolved_mode"] == "openvino_cpu"
    assert validated["default"]["using_openvino"] is True
    assert validated["onnx_cpu"]["resolved_mode"] == "onnx_cpu"
    assert validated["onnx_cpu"]["using_openvino"] is False


@pytest.mark.parametrize(
    "default_state, onnx_state",
    [
        (("onnx_cpu", True), ("onnx_cpu", False)),       # OpenVINO 回退 ONNX 导致标志残留
        (("onnx_cpu", False), ("onnx_cpu", False)),      # 默认轮未启用 OpenVINO
        (("openvino_cpu", False), ("onnx_cpu", False)),  # 默认轮模式与标志矛盾
        (("openvino_cpu", True), ("openvino_cpu", True)),   # 强制回退轮未落到 ONNX
        (("openvino_cpu", True), ("onnx_cpu", True)),       # 强制回退轮模式与标志矛盾
        (("openvino_cpu", True), ("openvino_cpu", False)),  # 强制回退轮模式与标志矛盾
    ],
)
def test_validate_ocr_self_check_payload_rejects_mismatched_engines(default_state, onnx_state):
    payload = {
        "opencc": "崩坏：星穹铁道",
        "engines": [
            {
                "label": "default",
                "resolved_mode": default_state[0],
                "using_openvino": default_state[1],
                "text": "三月七小助手 星穹铁道",
            },
            {
                "label": "onnx_cpu",
                "resolved_mode": onnx_state[0],
                "using_openvino": onnx_state[1],
                "text": "三月七小助手 星穹铁道",
            },
        ],
    }
    with pytest.raises(RuntimeError):
        verify_macos_bundle.validate_ocr_self_check_payload(payload)


# ---------- 8. Mirror 酱 macOS DMG 上传工作流校验 ----------

def _extract_heredoc_python(run_script: str) -> str:
    match = re.search(r"<<'PY'\n(.*?)\nPY(?:\n|$)", run_script, flags=re.DOTALL)
    assert match is not None, f"未找到内联 Python heredoc：\n{run_script}"
    return match.group(1)


def test_mirrorchyan_macos_workflow_structure_and_security():
    data = _load_yaml(MIRROR_MACOS_WORKFLOW)
    on_cfg = data.get("on") or data.get(True)
    assert on_cfg is not None
    assert "workflow_dispatch" in on_cfg
    assert "workflow_call" in on_cfg
    assert on_cfg["workflow_dispatch"]["inputs"]["tag"]["required"] is True
    assert on_cfg["workflow_call"]["inputs"]["tag"]["required"] is True
    assert on_cfg["workflow_call"]["secrets"]["MirrorChyanUploadToken"]["required"] is True
    assert data["permissions"] == {"contents": "read"}

    job = data["jobs"]["mirrorchyan"]
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["concurrency"]["group"] == "mirrorchyan-macos-${{ inputs.tag }}"
    assert job["concurrency"]["cancel-in-progress"] is False

    steps = job["steps"]
    step_by_name = {step["name"]: step for step in steps}

    # 1. 下载与校验已公开 Release 的 DMG（SHA-256 + UDIF koly + 通道判定）
    verify_step = step_by_name["Download and verify the published DMG"]
    verify_run = verify_step["run"]
    for token in (
        "March7thAssistant_full_macos_arm64.dmg",
        "select(.draft == false)",
        'select(.name == $dmg and .state == "uploaded")',
        "sha256sum --check",
        'b"koly"',
        "channel=alpha",
        "channel=beta",
        "channel=stable",
    ):
        assert token in verify_run

    # 2. 固定官方上传脚本 commit + SHA-256、启用 TLS 验证、保留原始文件名并启用流式上传依赖
    prep_step = step_by_name["Prepare MirrorChyan uploader"]
    prep_run = prep_step["run"]
    assert "MirrorChyan/uploading-action/65d6a715a242c8c37216347e238b99a4928717f4/python/upload.py" in prep_run
    assert "efda2a3940abe26b801b9b29a2207a04c9ae8c4552dae769d7b62a0d138bd98e" in prep_run
    assert "sha256sum --check" in prep_run
    assert "verify=False" in prep_run
    assert "ospkg.path.basename(file)" in prep_run
    assert "requests==2.34.2" in prep_run
    assert "requests-toolbelt==1.0.0" in prep_run

    # 3. 上传命令使用规范平台参数 darwin / arm64，直接分发原始 .dmg（不外包 .zip）
    upload_step = step_by_name["Upload DMG to MirrorChyan"]
    upload_run = upload_step["run"]
    assert 'March7thAssistant "$TAG" darwin arm64 "$CHANNEL" "$UPLOAD_TOKEN" "$RUNNER_TEMP/March7thAssistant_full_macos_arm64.dmg"' in upload_run
    assert "extra_zip" not in upload_run


def test_mirrorchyan_macos_workflow_inline_scripts(tmp_path: Path):
    data = _load_yaml(MIRROR_MACOS_WORKFLOW)
    steps = {step["name"]: step for step in data["jobs"]["mirrorchyan"]["steps"]}

    # 1. 验证 DMG UDIF koly 校验脚本（该工作流运行在 ubuntu-latest，需按 UTF-8 输出避免 Windows cp1252 编码报错）
    utf8_env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    dmg_check_code = _extract_heredoc_python(steps["Download and verify the published DMG"]["run"])

    valid_dmg = tmp_path / "valid.dmg"
    valid_dmg.write_bytes(b"\x00" * 1024 + b"koly" + b"\x00" * 508)
    ok = subprocess.run(
        [sys.executable, "-", str(valid_dmg)],
        input=dmg_check_code,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=utf8_env,
    )
    assert ok.returncode == 0, ok.stderr

    truncated = tmp_path / "tiny.dmg"
    truncated.write_bytes(b"koly")
    bad_tiny = subprocess.run(
        [sys.executable, "-", str(truncated)],
        input=dmg_check_code,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=utf8_env,
    )
    assert bad_tiny.returncode != 0

    not_dmg = tmp_path / "html.dmg"
    not_dmg.write_bytes(b"<html>error</html>" + b"\x00" * 600)
    bad_magic = subprocess.run(
        [sys.executable, "-", str(not_dmg)],
        input=dmg_check_code,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=utf8_env,
    )
    assert bad_magic.returncode != 0

    # 2. 验证官方 upload.py 安全加固脚本（同时处理多行与行内 verify=False，且替换 download_name）
    patch_code = _extract_heredoc_python(steps["Prepare MirrorChyan uploader"]["run"])
    sample_uploader = tmp_path / "mirrorchyan_upload.py"
    sample_uploader.write_text(
        (
            "import os as ospkg\r\n"
            "import requests\r\n"
            "\r\n"
            "def upload(url, data, upload_args):\r\n"
            "    r1 = requests.post(\r\n"
            "        url,\r\n"
            "        data=data,\r\n"
            "        verify=False,\r\n"
            "    )\r\n"
            "    r2 = requests.post(url, verify=False, **upload_args)\r\n"
            "    r3 = requests.get(\r\n"
            "            url,\r\n"
            "            verify=False,\r\n"
            "    )\r\n"
            "    return r1, r2, r3\r\n"
            "\r\n"
            "def pick_name(rid, version, os_name, arch, file, file_ext):\r\n"
            '    download_name = "-".join(filter(bool, [rid, version, os_name, arch])) + file_ext\r\n'
            "    return download_name\r\n"
        ),
        encoding="utf-8",
    )
    patched = subprocess.run(
        [sys.executable, "-", str(sample_uploader)],
        input=patch_code,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=utf8_env,
    )
    assert patched.returncode == 0, patched.stderr
    result_text = sample_uploader.read_text(encoding="utf-8")
    assert "verify=False" not in result_text
    assert "r2 = requests.post(url, **upload_args)" in result_text
    assert "    download_name = ospkg.path.basename(file)" in result_text


# ---------- 9. macOS 系统内置 WebKit 云游戏宿主打包与 CI 校验 ----------

def test_macos_webkit_host_packaging_and_ci_wiring():
    assert build_macos.WEBKIT_HOST_EXECUTABLE_NAME == "m7a-webview-host"
    assert build_macos.WEBKIT_HOST_SOURCE.is_file()
    assert (REPO / build_macos.WEBKIT_BRIDGE_REL).is_file()
    assert build_macos.should_include_asset("cloud/webkit_bridge.js") is True

    spec_text = MACOS_SPEC.read_text(encoding="utf-8")
    for hidden in (
        "module.game.cloud_errors",
        "module.game.cloud_webkit",
        "module.automation.webkit_input",
    ):
        assert f'"{hidden}"' in spec_text

    ci_data = _load_yaml(MACOS_WORKFLOW)
    on_cfg = ci_data.get("on") or ci_data.get(True)
    pr_paths = on_cfg["pull_request"]["paths"]
    assert "assets/cloud/**" in pr_paths
    assert "tools/macos/**" in pr_paths


# ---------- 10. DMG 打开后的窗口：背景图、图标位置与 dmgbuild 设置 ----------

def test_dmg_background_matches_window_layout():
    from PIL import Image

    background = build_macos.DMG_BACKGROUND_PATH
    width, height = build_macos.DMG_BACKGROUND_SIZE
    with Image.open(background) as base, Image.open(background.with_name("background@2x.png")) as hidpi:
        assert base.size == (width, height)
        assert hidpi.size == (width * 2, height * 2)
    # dmgbuild 会把同目录下所有 background@Nx.png 合成一张 TIFF，不能混进别的倍率
    assert sorted(p.name for p in background.parent.glob("background@*")) == ["background@2x.png"]

    # 窗口高度按 28 点标题栏算；macOS 27 的标题栏高 32 点，内容区要少 4 点，图标和文字都得在这个范围里
    assert build_macos.DMG_WINDOW_RECT[1] == (width, height + build_macos.DMG_TITLEBAR_HEIGHT)
    visible_height = height - 4
    half = build_macos.DMG_ICON_SIZE / 2
    label = build_macos.DMG_TEXT_SIZE * 2  # 图标下方一行文字的大致高度
    spans = []
    for name, (x, y) in build_macos.DMG_ICON_LOCATIONS.items():
        assert half <= x <= width - half, name
        assert half <= y and y + half + label <= visible_height, name
        spans.append((x - half, x + half))
    (_, first_right), (second_left, _) = sorted(spans)
    assert first_right < second_left


def test_build_dmg_settings_contract(tmp_path: Path):
    app = tmp_path / "dist" / "Some.app"
    icon = tmp_path / "March7th.icns"
    settings = build_macos.build_dmg_settings(app, volume_icon=icon)
    assert settings["files"] == [(str(app), "March7th Assistant.app")]
    assert settings["symlinks"] == {"Applications": "/Applications"}
    assert settings["icon_locations"] == build_macos.DMG_ICON_LOCATIONS
    assert set(settings["icon_locations"]) == {"March7th Assistant.app", "Applications"}
    # SetFile -a E 会给 .app 写入 com.apple.FinderInfo，导致 codesign --verify --deep --strict 失败。
    assert "hide_extensions" not in settings
    assert settings["background"] == str(build_macos.DMG_BACKGROUND_PATH)
    assert settings["window_rect"] == build_macos.DMG_WINDOW_RECT == ((200, 120), (760, 452))
    assert (settings["format"], settings["filesystem"]) == ("UDZO", "HFS+")
    assert (settings["icon_size"], settings["text_size"]) == (128, 14)
    assert settings["icon"] == str(icon)
    for key in ("show_status_bar", "show_tab_view", "show_toolbar", "show_pathbar", "show_sidebar"):
        assert settings[key] is False
    assert "icon" not in build_macos.build_dmg_settings(app)


def test_create_dmg_uses_dmgbuild_and_writes_sha256(tmp_path: Path, monkeypatch):
    calls = []

    def fake_build_dmg(filename, volume_name, settings=None, **kwargs):
        assert not Path(filename).exists()  # 旧产物要先删掉
        calls.append((filename, volume_name, settings, kwargs))
        Path(filename).write_bytes(b"\x00" * 1024 + b"koly" + b"\x00" * 508)

    monkeypatch.setitem(sys.modules, "dmgbuild", SimpleNamespace(build_dmg=fake_build_dmg))
    app = tmp_path / "March7th Assistant.app"
    icon = tmp_path / "March7th.icns"
    output = tmp_path / "out" / build_macos.DMG_FILENAME
    output.parent.mkdir()
    output.write_bytes(b"stale")

    dmg_path, digest = build_macos.create_dmg(app, output, volume_icon=icon)

    assert calls == [(str(output), "March7th Assistant", build_macos.build_dmg_settings(app, volume_icon=icon), {})]
    assert dmg_path == output
    assert digest == hashlib.sha256(output.read_bytes()).hexdigest()
    sha_file = output.with_name(f"{output.name}.sha256")
    assert sha_file.read_text(encoding="utf-8") == f"{digest}  {output.name}\n"


def test_build_group_installs_dmgbuild_on_macos_only():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [req for req in pyproject["dependency-groups"]["build"] if isinstance(req, str) and req.startswith("dmgbuild")]
    assert len(pins) == 1 and re.fullmatch(r"dmgbuild==[\d.]+; sys_platform == 'darwin'", pins[0])
    assert 'name = "dmgbuild"' in (REPO / "uv.lock").read_text(encoding="utf-8")


def _write_multires_tiff(path: Path, size: tuple[int, int]) -> None:
    from PIL import Image

    base = Image.new("RGB", size, (255, 240, 246))
    hidpi = Image.new("RGB", (size[0] * 2, size[1] * 2), (255, 240, 246))
    base.save(path, save_all=True, append_images=[hidpi])


def test_verify_dmg_layout_rejects_missing_or_single_resolution_background(tmp_path: Path):
    from PIL import Image

    with pytest.raises(RuntimeError, match="背景图"):
        verify_macos_bundle.verify_dmg_layout(tmp_path)

    Image.new("RGB", build_macos.DMG_BACKGROUND_SIZE).save(tmp_path / ".background.tiff")
    with pytest.raises(RuntimeError, match="2 倍图"):
        verify_macos_bundle.verify_dmg_layout(tmp_path)

    _write_multires_tiff(tmp_path / ".background.tiff", build_macos.DMG_BACKGROUND_SIZE)
    with pytest.raises(RuntimeError, match="磁盘图标"):
        verify_macos_bundle.verify_dmg_layout(tmp_path)


def test_verify_dmg_layout_reads_window_and_icon_positions(tmp_path: Path):
    ds_store = pytest.importorskip("ds_store")  # 只在 macOS 的 build 依赖组里
    _write_multires_tiff(tmp_path / ".background.tiff", build_macos.DMG_BACKGROUND_SIZE)
    (tmp_path / ".VolumeIcon.icns").write_bytes(b"icns")
    (x, y), (width, height) = build_macos.DMG_WINDOW_RECT

    def write_store(positions):
        with ds_store.DSStore.open(str(tmp_path / ".DS_Store"), "w+") as store:
            store["."]["bwsp"] = {"WindowBounds": f"{{{{{x}, {y}}}, {{{width}, {height}}}}}", "ShowToolbar": False}
            store["."]["icvp"] = {"backgroundType": 2, "iconSize": 128.0, "textSize": 14.0}
            for name, point in positions.items():
                store[name]["Iloc"] = point

    write_store(build_macos.DMG_ICON_LOCATIONS)
    verify_macos_bundle.verify_dmg_layout(tmp_path)

    write_store({**build_macos.DMG_ICON_LOCATIONS, "Applications": (100, 100)})
    with pytest.raises(RuntimeError, match="图标位置"):
        verify_macos_bundle.verify_dmg_layout(tmp_path)

