"""校验 Windows 发行依赖脚本与帧率解锁器更新器对 .exe / .7z / .zip 附件的兼容。"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[2]
DEPS_SCRIPT = ROOT / ".github/scripts/windows_release_dependencies.py"


def _load_deps_module():
    spec = importlib.util.spec_from_file_location("windows_release_dependencies_under_test", DEPS_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_release(tag, *asset_names):
    return json.dumps({
        "tag_name": tag,
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "size": 1024,
                "digest": "sha256:" + ("a" * 64),
            }
            for name in asset_names
        ],
    })


@pytest.mark.parametrize(
    ("unlocker_assets", "expected_name"),
    [
        (("Unlocker_295.7z",), "Unlocker_295.7z"),
        (("Unlocker_294.exe",), "Unlocker_294.exe"),
        (("Unlocker_296.exe", "Unlocker_296.7z"), "Unlocker_296.exe"),
        (("Unlocker_292_p3.exe", "input_hot_switch.dll"), "Unlocker_292_p3.exe"),
    ],
)
def test_resolve_supports_unlocker_exe_and_archives(monkeypatch, tmp_path, unlocker_assets, expected_name):
    deps = _load_deps_module()
    payloads = {
        "repos/moesnow/Auto_Simulated_Universe/releases/latest": _fake_release("v8.044", "Auto_Simulated_Universe.zip"),
        "repos/linruowuyin/Fhoe-Rail/releases/latest": _fake_release("4.6.0", "Fhoe-Rail.zip"),
        "repos/winTEuser/Genshin_StarRail_fps_unlocker/releases/latest": _fake_release("v2.9.5", *unlocker_assets),
    }

    def fake_check_output(cmd, **kwargs):
        return payloads[cmd[2]]

    monkeypatch.setattr(deps.subprocess, "check_output", fake_check_output)
    manifest = tmp_path / "deps.json"
    deps.resolve(manifest)

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["winTEuser/Genshin_StarRail_fps_unlocker"]["name"] == expected_name


@pytest.mark.parametrize(
    "unlocker_assets",
    [
        ("README.txt",),
        ("Unlocker_295_x64.7z", "Unlocker_295_arm64.7z"),
    ],
)
def test_resolve_rejects_missing_or_ambiguous_unlocker_assets(monkeypatch, tmp_path, unlocker_assets):
    deps = _load_deps_module()
    payloads = {
        "repos/moesnow/Auto_Simulated_Universe/releases/latest": _fake_release("v8.044", "Auto_Simulated_Universe.zip"),
        "repos/linruowuyin/Fhoe-Rail/releases/latest": _fake_release("4.6.0", "Fhoe-Rail.zip"),
        "repos/winTEuser/Genshin_StarRail_fps_unlocker/releases/latest": _fake_release("v2.9.5", *unlocker_assets),
    }
    monkeypatch.setattr(deps.subprocess, "check_output", lambda cmd, **kwargs: payloads[cmd[2]])
    with pytest.raises(ValueError, match="Genshin_StarRail_fps_unlocker"):
        deps.resolve(tmp_path / "deps.json")


@pytest.mark.parametrize("archive_name", ["Unlocker_295.7z", "Unlocker_294.exe"])
def test_stage_extracts_unlocker_archive_or_copies_exe(monkeypatch, tmp_path, archive_name):
    deps = _load_deps_module()
    fake_root = tmp_path / "repo"
    (fake_root / "3rdparty").mkdir(parents=True)
    monkeypatch.setattr(deps, "ROOT", fake_root)

    manifest = tmp_path / "deps.json"
    manifest.write_text(json.dumps({
        "moesnow/Auto_Simulated_Universe": {"tag": "v8", "name": "Auto_Simulated_Universe.zip", "size": 1, "digest": "a" * 64},
        "linruowuyin/Fhoe-Rail": {"tag": "v4", "name": "Fhoe-Rail.zip", "size": 1, "digest": "a" * 64},
        "winTEuser/Genshin_StarRail_fps_unlocker": {"tag": "v2.9.5", "name": archive_name, "size": 1, "digest": "a" * 64},
    }), encoding="utf-8")

    def fake_download(repo, release, directory):
        file_path = directory / release["name"]
        file_path.write_bytes(b"unlocker-binary")
        return file_path

    def fake_run(cmd, check=True, **kwargs):
        out_arg = next(arg for arg in cmd if arg.startswith("-o"))
        out_dir = Path(out_arg[2:])
        archive = Path(cmd[3])
        if archive.name == "Auto_Simulated_Universe.zip":
            (out_dir / "Auto_Simulated_Universe").mkdir(parents=True, exist_ok=True)
            (out_dir / "Auto_Simulated_Universe/diver.exe").write_bytes(b"diver")
            (out_dir / "Auto_Simulated_Universe/simul.exe").write_bytes(b"simul")
        elif archive.name == "Fhoe-Rail.zip":
            (out_dir / "Fhoe-Rail").mkdir(parents=True, exist_ok=True)
            (out_dir / "Fhoe-Rail/Fhoe-Rail.exe").write_bytes(b"fhoe")
        elif archive.name == "Unlocker_295.7z":
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "Unlocker_295.exe").write_bytes(b"unlocker-from-7z")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(deps, "download", fake_download)
    monkeypatch.setattr(deps.subprocess, "run", fake_run)

    deps.stage(manifest)

    staged = fake_root / "3rdparty/Genshin_StarRail_fps_unlocker/unlocker.exe"
    assert staged.is_file()
    expected = b"unlocker-from-7z" if archive_name.endswith(".7z") else b"unlocker-binary"
    assert staged.read_bytes() == expected


@pytest.mark.skipif(sys.platform != "win32", reason="7za.exe 仅可在 Windows 运行")
def test_stage_and_updater_extract_real_7z_archive(monkeypatch, tmp_path):
    seven_zip = ROOT / "assets/binary/7za.exe"
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_exe = src_dir / "Unlocker_295.exe"
    src_exe.write_bytes(b"MZ-real-7z-payload")
    archive_7z = tmp_path / "Unlocker_295.7z"
    subprocess.run([str(seven_zip), "a", "-t7z", str(archive_7z), str(src_exe)], check=True, capture_output=True)

    # 校验 Genshin_StarRail_fps_unlocker.update() 真实解压 .7z 并清理临时文件
    import requests
    import tasks.base.genshin_starRail_fps_unlocker as mod
    import tasks.base.fastest_mirror as fastest_mirror
    import module.update.update_handler as update_handler_mod

    target_dir = tmp_path / "target_unlocker"
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    fake_resp = SimpleNamespace(
        status_code=200,
        text=json.dumps({
            "assets": [{
                "name": "Unlocker_295.7z",
                "browser_download_url": "https://example.invalid/Unlocker_295.7z",
            }]
        }),
    )
    monkeypatch.setattr(requests, "get", Mock(return_value=fake_resp))
    monkeypatch.setattr(fastest_mirror.FastestMirror, "get_github_api_mirror", staticmethod(lambda *a: "https://example.invalid/api"))
    monkeypatch.setattr(fastest_mirror.FastestMirror, "get_github_mirror", staticmethod(lambda url: url))
    monkeypatch.setattr(mod.cfg, "config", {**mod.cfg.config, "genshin_starRail_fps_unlocker_path": str(target_dir)})

    class FakeHandler:
        def __init__(self, url, cover_folder_path, extract_file_name):
            self.exe_path = str(seven_zip)
            self.temp_path = str(cache_dir)
            self.extract_folder_path = str(cache_dir / extract_file_name)
            self.download_file_path = ""

        def download_file(self):
            Path(self.download_file_path).write_bytes(archive_7z.read_bytes())

    monkeypatch.setattr(update_handler_mod, "UpdateHandler", FakeHandler)

    mod.Genshin_StarRail_fps_unlocker.update()

    installed = target_dir / "unlocker.exe"
    assert installed.is_file()
    assert installed.read_bytes() == b"MZ-real-7z-payload"
    assert not (cache_dir / "Genshin_StarRail_fps_unlocker.7z").exists()
    assert not (cache_dir / "Genshin_StarRail_fps_unlocker").exists()


def test_fastest_mirror_uses_official_github_endpoints():
    from tasks.base.fastest_mirror import FastestMirror

    assert (
        FastestMirror.get_github_api_mirror("winTEuser", "Genshin_StarRail_fps_unlocker")
        == "https://api.github.com/repos/winTEuser/Genshin_StarRail_fps_unlocker/releases/latest"
    )
    assert (
        FastestMirror.get_github_api_mirror("moesnow", "Auto_Simulated_Universe", latest=False)
        == "https://api.github.com/repos/moesnow/Auto_Simulated_Universe/releases"
    )
    url = "https://github.com/moesnow/March7thAssistant/releases/download/v1.0.0/update.7z"
    assert FastestMirror.get_github_mirror(url) == url
